"""An open PDF, its pending changes, undo history and saving."""
from __future__ import annotations

import gc
import hashlib
import io
import os
import re
import tempfile
import time
import zlib
from collections import Counter, OrderedDict
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cached_property, partial
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium

from . import drawn, edit, flow, rawpdf, render
from .content import Interpreter, PageText
from .edit import EditError
from .fonts import FontCache, find_installed
from .rawpdf import (
    Changes,
    DamagedPdf,
    RawFile,
    RawObject,
    parse_value,
    patch_dict,
    skip_ws,
    splice,
    write_in_place,
    write_incremental,
)
from .tags import Tags


class ReadOnly(Exception):
    pass


class _Stopped(Exception):
    """The user has seen enough."""


MOST_PAGES = 48     # pages that are kept taken apart; a full one takes a megabyte or more
CLASHES = 3             # answers of helpers that were out of date before they are asked anew
OFF_PAGE = "Part of this line would be cut off, as you can see on the page. Shorten the text."


@dataclass(frozen=True, order=True)
class Match:
    """Where a search found its words: in one line, or running on into the next."""
    page: int
    line: int
    start: int
    end: int
    next_line: int | None = None
    next_end: int = 0           # the match goes on from the start of the next line to here

    @property
    def pieces(self) -> list[tuple[int, int, int]]:
        """(line, start, end) of each part."""
        more = [] if self.next_line is None else [(self.next_line, 0, self.next_end)]
        return [(self.line, self.start, self.end), *more]


@dataclass(frozen=True)
class Step:
    """One change the user made, for the list of changes and for taking it back alone."""
    kind: str               # text, style or metadata
    label: str
    again: object = None    # does the change again on a document it is not in
    page: int | None = None
    place: tuple = ()       # what identifies the line in the file as it was opened
    before: str = ""
    after: str = ""
    align: str | None = None    # set when the change is one line's text and nothing else


# Doing a step again. These are plain functions, so that steps can go to another process.

def _type_again(doc, page, place, old, new, align, loose, exact):
    doc.edit_text(page, doc._find(page, place, old), new, align, loose, **exact)


def _flow_again(doc, page, place, old, new):
    doc.edit_flow(page, doc._find(page, place, old), new)


def _style_again(doc, page, place, text, start, end, bold, italic):
    doc.style_text(page, doc._find(page, place, text), start, end, bold, italic)


def _match_again(doc, spots, hit, new):
    i, j = (doc._find(hit.page, *spot) for spot in spots)
    doc.replace_match(replace(hit, line=i, next_line=j), new)


def _typed(page: int, place: tuple, old: str, new: str, align: str, loose=False, **exact) -> Step:
    """The step of replacing one line's text."""
    return Step("text", "Text", partial(_type_again, page=page, place=place, old=old, new=new,
                                        align=align, loose=loose, exact=exact),
                page, place, old, new, None if loose or exact else align)


@dataclass(frozen=True)
class Words:
    """The text of a page for searching. It is small, so it is kept for every page."""
    lines: tuple            # the text of each line
    after: dict             # line -> the one that continues it or None, where it was asked for
    streams: frozenset      # the content it was read from
    problem: str = ""       # why there is no text, see PageText


def to_say(notes) -> list[str]:
    """What is worth saying after many edits: added letters, and what did not move along."""
    return [n for n in notes if n.startswith("Added") or "where it was" in n]


class _Recent(OrderedDict):
    """Keeps the last few things that were used."""

    def __getitem__(self, key):
        self.move_to_end(key)
        return super().__getitem__(key)

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        while len(self) > MOST_PAGES:
            self.popitem(last=False)


def differ(a: Changes, b: Changes) -> set[int]:
    """Numbers of the objects that are not the same with these two sets of changes."""
    x, y = a.objects, b.objects
    return {n for n in x.keys() | y.keys() if x.get(n) is not y.get(n) and x.get(n) != y.get(n)}


def _drawn_by(lines: list, hit: Match) -> list[int]:
    """The content streams that the letters of a match come from, in reading order."""
    out = {}
    for i, start, end in hit.pieces:
        at = 0
        for c in lines[i].chars:
            if c.op and at < end and at + len(c.text) > start:
                out[c.op.stream] = True
            at += len(c.text)
    return list(out)


class _Together:
    """Edits to several lines of a page that are written with one rewrite of the page.

    Reading a full page again takes much longer than changing a line. Every edit is worked out
    on the page as it is, so only edits that replace different bytes can be made together.
    """

    def __init__(self, doc, page: int):
        self.doc, self.page = doc, page
        self.pieces, self.boxes, self.steps, self.moved = {}, {}, [], []
        self.notes: list = []       # about letters that were added to fonts, for example
        self.used = frozenset()     # content that the last edit changed

    def add(self, index: int, new: str, align: str = "auto", fitting=False,
            source: frozenset = frozenset()) -> bool:
        """Whether the edit could join the others. fitting: the text has to fit its paragraph.

        source: the content that the text to change comes from, see Document._whole().
        """
        doc, page = self.doc, self.page
        lines = doc.page_text(page).lines
        place = doc._place(page, index)
        if any(s.place == place for s in (*doc.steps, *self.steps)) or not new.strip():
            return False
        view, history, joins = doc._view(), doc._history(), False
        try:
            pt, line, notes = doc._with_letters(page, index, new)
            result = edit.edit_line(doc, pt, line, new, align, alone=False)
            doc._whole(page, source, result.edits.keys())
            joins = result.edits and not result.off_page \
                and not (fitting and flow.overflows(lines, result.line, index)) \
                and self.join(result)
        finally:
            if not joins:       # without letters that were added for nothing
                doc.undo_stack, doc.redo_stack = history
                doc._restore(view)
        if not joins:
            return False
        self.steps.append(_typed(page, place, line.text, new, align))
        self.notes += notes
        self.used = frozenset(result.edits)
        return True

    def join(self, result) -> bool:
        if result.off_page:
            raise EditError(OFF_PAGE)
        if not edit.separate(self.pieces, result.edits):
            return False
        for sid, edits in result.edits.items():
            self.pieces.setdefault(sid, []).extend(edits)
        self.moved.append(result.moved)
        for p in (self.page, *result.pages):
            self.boxes.setdefault(p, []).extend(result.boxes)
        return True

    def write(self):
        if self.pieces:
            objects, boxes, notes = edit.finish(self.doc, self.doc.page_text(self.page),
                                                self.pieces, self.moved)
            self.notes += notes
            for own in self.boxes.values():
                own.extend(boxes)
            self.doc.commit("Edit text", objects, touched=self.boxes, steps=self.steps)
        self.pieces, self.boxes, self.steps, self.moved = {}, {}, [], []


@dataclass(frozen=True)
class Snapshot:
    changes: Changes = field(default_factory=Changes)
    touched: dict = field(default_factory=dict)     # page -> boxes that may look different
    label: str = ""
    dates_set: bool = False     # the user chose the modified date themselves
    steps: tuple = ()


@dataclass
class Signature:
    name: str
    covers_all: bool


class Document:
    def __init__(self, data: bytes, path: str | None = None):
        self.path = Path(path) if path else None
        self.seen = None            # when the file was written and how long it is, as known here
        self.repaired = False
        self.signed_ok = False      # the user agreed to change a signed file
        self._words = None          # (page -> how often each word is used, the file for PDFium)
        try:
            probe = pikepdf.open(io.BytesIO(data))
        except pikepdf.PasswordError as exc:
            raise ReadOnly("This PDF needs a password to open. Password-protected files are not "
                           "supported yet.") from exc
        except pikepdf.PdfError as exc:
            raise DamagedPdf("This file is not a readable PDF.") from exc
        self.locked = ("This PDF is encrypted, so it opens for viewing only."
                       if probe.is_encrypted else "")
        self.raw = None
        try:
            self.raw = RawFile(data)
        except DamagedPdf:
            if not self.locked:
                # The file's index is wrong. Rebuild it once, keeping object numbers' order.
                out = io.BytesIO()
                probe.save(out, static_id=False, fix_metadata_version=False)
                data = out.getvalue()
                self.raw = RawFile(data)
                self.repaired = True
        self.base = data
        self.undo_stack: list[Snapshot] = []
        self.redo_stack: list[Snapshot] = []
        self.state = Snapshot()
        self.saved_state = self.state
        self.saved_meta = None      # metadata of the file as it was last saved
        self.saved_as = None        # how it was saved, and its contents
        self.stamped = None         # the modified date that saving has given the file
        self._opened = _Recent()    # lines of the pages as they were opened
        self._base = None           # the file as it was opened, when self.pdf has moved on
        # The open file with the changes it includes, and what has replaced its content since.
        # Opening a long file takes far longer than an edit, so that is not done for each one.
        self.pdf, self._has, self._swap = None, Changes(), {}
        if not self.repaired:
            self.pdf = probe
        self.fonts = FontCache()
        self.fonts.source = self.pdf
        self._at = self._has        # the changes that everything here belongs to
        self._text, self._known = _Recent(), {}
        self._drawn: dict = {}      # page -> the content it is made of, forms included
        self._queue: _Together | None = None
        self._opens = 0             # files opened since the last tidying up
        self._grown: dict = {}      # views with letters already added to a font, for typing
        self._refresh()
        self.page_count = len(self.pdf.pages)       # no edit adds or removes any

    @classmethod
    def open(cls, path) -> Document:
        seen = _stamp(Path(path))
        doc = cls(Path(path).read_bytes(), str(path))
        doc.seen = seen
        return doc

    def changed_elsewhere(self) -> bool:
        """Whether another program has written to the file since it was opened or saved here."""
        try:
            if self.seen is None or _stamp(self.path) == self.seen:
                return False
            return self.path.read_bytes() != (self.saved_as[1] if self.saved_as else self.base)
        except OSError:
            return False            # it is gone, and saving puts it back

    # -- current view

    def _refresh(self):
        """Go over to the changes of the current state, keeping what they leave as it was."""
        now, moved = self.state.changes, differ(self._at, self.state.changes)
        self._at, self._data = now, None
        self._known = {p: w for p, w in self._known.items() if w.streams.isdisjoint(moved)}
        self._swap = self._new_content(moved) if self.pdf else None
        if self._swap is None:
            self.pdf, self._has = pikepdf.open(io.BytesIO(self.data)), now
            self._opens += 1
            self._swap, self._text = {}, _Recent()
            self.fonts = FontCache()
            self.fonts.source = self.pdf
        else:
            kept = [(p, t) for p, t in self._text.items() if moved.isdisjoint(t.ops)]
            self._text = _Recent(kept)

    def tidy(self):
        """Free files that were opened for an edit and are not needed any more.

        Letters and what draws them refer to each other, so Python only notices now and then,
        and by then many edits in a row can have filled the memory.
        """
        if self._opens >= 4:
            self._opens = 0
            gc.collect()

    def _new_content(self, moved: set[int]) -> dict | None:
        """{stream: content} where the open file is out of date, or None if other things are too.

        moved: what is not as it was when this was last worked out.
        """
        now, out = self.state.changes, {}
        if now.trailer != self._has.trailer:
            return None
        for num in differ(self._has, now):
            if num in self._swap and num not in moved:
                out[num] = self._swap[num]
                continue
            old = self._has.objects.get(num)
            if num not in self.raw.entries:
                return None
            body, was = self.body(num), self.raw.object(num).body if old is None else old
            if body.strip().isdigit() and was.strip().isdigit():
                continue        # the length of a stream
            obj, before = self.obj(num), parse_value(was, 0)
            if not obj.stream or before.kind != "dict" or not (
                    num in self.drawn_by or _is_form(obj.node)):
                return None
            data = _content(obj, was, before)
            if data is None:
                return None
            out[num] = data
        return out

    @property
    def data(self) -> bytes:
        """The file with all changes, as an added revision."""
        if self._data is None:
            self._data = write_incremental(self.raw, self.state.changes) \
                if self.raw and self.state.changes else self.base
        return self._data

    @cached_property
    def drawn_by(self) -> dict[int, tuple]:
        """Which pages draw a content stream themselves. That never changes."""
        out: dict = {}
        for k, page in enumerate(self.pdf.pages):
            content = page.obj.get("/Contents")
            for s in content if isinstance(content, pikepdf.Array) else [content]:
                if isinstance(s, pikepdf.Object) and s.is_indirect:
                    out.setdefault(s.objgen[0], {})[k] = True
        return {n: tuple(pages) for n, pages in out.items()}

    def pages_between(self, a: Changes, b: Changes) -> set[int] | None:
        """Pages whose content is not the same with these changes, or None if any could be."""
        out: set = set()
        for num in differ(a, b):
            if num in self.drawn_by:
                out.update(self.drawn_by[num])
            elif num not in self.raw.entries or _is_form(self.raw.object(num).node):
                return None
        return out

    def shared_changes(self) -> frozenset:
        """Changed streams that more than one page may draw."""
        return frozenset(num for num in self.state.changes.objects
                         if len(self.drawn_by.get(num, ())) > 1 or self._in_form(num))

    def _in_form(self, num: int) -> bool:
        return num in self.raw.entries and _is_form(self.raw.object(num).node)

    def elsewhere(self, since: Snapshot, page: int) -> str:
        """Where else what was done on a page since then shows, or nothing if nowhere."""
        nums = differ(since.changes, self.state.changes)
        pages = {p for n in nums for p in self.drawn_by.get(n, ())} - {page}
        return " ".join(edit.elsewhere(sorted(pages), any(map(self._in_form, nums))))

    @property
    def modified(self) -> bool:
        """Whether the file differs from the saved one; taking everything back makes them alike."""
        now, saved = self.state, self.saved_state
        return now is not saved and (now.changes != saved.changes or now.dates_set != saved.dates_set)

    def page_text(self, index: int) -> PageText:
        if index not in self._text:
            text = Interpreter(self.fonts, self._swap).page(self.pdf.pages[index])
            text.source = self.pdf
            if self.state.changes.objects.keys().isdisjoint(text.ops):
                self._opened[index] = text.lines
            elif index not in self._opened:
                if self._base is None:
                    self._base = pikepdf.open(io.BytesIO(self.base)) if self._has else self.pdf
                fonts = FontCache()
                fonts.source = self._base
                self._opened[index] = Interpreter(fonts).page(self._base.pages[index]).lines
            text.first = self._opened[index]
            text.box = _visible(self.pdf.pages[index])
            text.number = index
            tags = Tags(self.pdf, self.pdf.pages[index])
            for line in text.lines:
                line.tags = tags
            self._text[index] = text
        return self._text[index]

    def body(self, num: int) -> bytes:
        new = self.state.changes.objects.get(num)
        return new if new is not None else self.raw.object(num).body

    def obj(self, num: int) -> RawObject:
        body = self.state.changes.objects.get(num)
        if body is None:
            return self.raw.object(num)
        node = parse_value(body, 0)
        k = skip_ws(body, node.end)
        if node.kind != "dict" or body[k:k + 6] != b"stream":
            return RawObject(body, node)
        s = rawpdf._stream_start(body, node.end)
        length = node.get(b"/Length")
        n = (int(length.value) if length.kind == "num"
             else int(parse_value(self.body(length.value), 0).value))
        return RawObject(body, node, (s, s + n))

    def stream_data(self, num: int) -> bytes:
        if num in self._swap:
            return self._swap[num]
        return self.pdf.get_object(num, self.gen(num)).read_bytes()

    def gen(self, num: int) -> int:
        e = self.raw.entries.get(num)
        return e[2] if e and e[0] == "n" else 0

    def next_number(self) -> int:
        return max([self.raw.size, *(n + 1 for n in self.state.changes.objects)])

    def trailer_value(self, key: bytes) -> bytes | None:
        if key in self.state.changes.trailer:
            return self.state.changes.trailer[key]
        t = self.raw.newest.trailer
        v = t.get(key)
        return self.raw.data[v.start:v.end] if v else None

    # -- changing

    def _require_editable(self):
        if self.locked:
            raise ReadOnly(self.locked)

    def commit(self, label: str, objects=None, trailer=None, touched=None, dates_set=False,
               steps=()):
        self._require_editable()
        boxes = {k: list(v) for k, v in self.state.touched.items()}
        for page, bs in (touched or {}).items():
            boxes.setdefault(page, []).extend(bs)
        old = self.state
        view = self._view()
        self.state = Snapshot(old.changes.with_(objects, trailer), boxes, label,
                              old.dates_set or dates_set, (*old.steps, *steps))
        try:
            self._refresh()
        except Exception:
            self._restore(view)
            raise
        self.undo_stack.append(old)
        self.redo_stack.clear()

    def adopt(self, state: Snapshot):
        """Go on from changes that an earlier session left. Undo leads back to the file."""
        self._require_editable()
        old, view = self.state, self._view()
        self.state = state
        try:
            self._refresh()
        except Exception:
            self._restore(view)
            raise
        self.undo_stack, self.redo_stack = [old], []

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append(self.state)
            self.state = self.undo_stack.pop()
            self._refresh()

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append(self.state)
            self.state = self.redo_stack.pop()
            self._refresh()

    def edit_text(self, page: int, line_index: int, new: str, align: str = "auto",
                  loose: bool = False, **exact):
        """Replace one line's text. Raises EditError without changing anything.

        loose: allow text that runs off the page, for a caller that will move it back.
        """
        self._require_editable()
        start, view, n_undo = self.state, self._view(), len(self.undo_stack)
        back = None if exact or loose else self._typed_back(page, line_index, new)
        if back:
            return back
        try:
            first = self._place(page, line_index)
            pt, line, note = self._with_letters(page, line_index, new)
            result = edit.edit_line(self, pt, line, new, align, **exact)
            if not result.objects:
                return result
            if result.off_page and not loose:
                raise edit.EditError(OFF_PAGE)
            self.commit("Edit text", result.objects,
                        touched={p: result.boxes for p in (page, *result.pages)},
                        steps=[_typed(page, first, line.text, new, align, loose, **exact)])
        except Exception:
            del self.undo_stack[n_undo:]
            self._restore(view)
            raise
        result.notes[:0] = note
        # One user action is one undo step, even when the font grew as well.
        del self.undo_stack[n_undo:]
        self.undo_stack.append(start)
        return result

    def queue(self, page: int, line, change: list, align: str, width: float | None):
        """Work out changes to a line of a page that are written together by write_queue."""
        def work_out():
            pt = self.page_text(page)
            # Writing some lines first can change how the others are counted.
            here = [o for o in pt.lines if o is line or o.text == line.text
                    and abs(o.base - line.base) < 0.5 and abs(o.x0 - line.x0) < 0.5]
            if len(here) != 1:
                raise EditError("The lines of this paragraph cannot be told apart safely.")
            return edit.edit_line(self, pt, here[0], None, align, change=change, width=width,
                                  alone=False)
        result = work_out()
        if self._queue and not self._queue.join(result):
            self.write_queue()          # this one needs the others to be in place
            result = work_out()
        if not self._queue:
            self._queue = _Together(self, page)
            self._queue.join(result)

    def write_queue(self):
        together, self._queue = self._queue, None
        if together:
            together.write()

    # -- the list of changes

    def _place(self, page: int, index: int) -> tuple:
        """What identifies a line however often it was edited: where it was at first."""
        pt = self.page_text(page)
        line, _ = edit.first_form(pt.lines[index], pt)
        return page, round(line.angle, 2), round(line.base, 1), round(line.x0, 1)

    def _find(self, page: int, place: tuple, text: str) -> int:
        for line in self.page_text(page).lines:
            if line.text == text and self._place(page, line.index) == place:
                return line.index
        raise edit.EditError("A later change builds on this one. Take that one back first.")

    @property
    def steps(self) -> tuple:
        return self.state.steps

    def locate(self, step: Step) -> int | None:
        """The line a change was made in, as the page is now."""
        if step.page is None:
            return None
        return next((line.index for line in self.page_text(step.page).lines
                     if self._place(step.page, line.index) == step.place), None)

    def trial(self, action):
        """What action(document) returns, with the document put back as it was."""
        view, (undo, redo) = self._view(), self._history()
        try:
            return action(self)
        finally:
            self.undo_stack, self.redo_stack = undo, redo
            self._restore(view)

    def take_back(self, steps):
        """Remove some changes and keep the others, as one undo step.

        The others are done again on the original, so what was only touched by the removed
        changes is byte for byte the original once more.
        """
        self._require_editable()
        gone = {id(s) for s in steps}
        kept = [s for s in self.state.steps if id(s) not in gone]
        old, view = self.state, self._view()
        undo, redo = self._history()
        try:
            self.state = Snapshot()
            self._refresh()
            together = None
            for s in kept:
                if together and (s.align is None or s.page != together.page):
                    together.write()
                    together = None
                if s.align is not None:
                    together = together or _Together(self, s.page)
                    if any(t.place == s.place for t in together.steps):
                        together.write()
                    if together.add(self._find(s.page, s.place, s.before), s.after, s.align):
                        continue
                    together.write()
                s.again(self)
            if together:
                together.write()
        except Exception:
            self.undo_stack, self.redo_stack = undo, redo
            self._restore(view)
            raise
        self.undo_stack, self.redo_stack = [*undo, old], []

    def _typed_back(self, page: int, index: int, new: str):
        """The result of typing a line's first text again: the original bytes, not a likeness."""
        place = self._place(page, index)
        mine = [s for s in self.steps if s.place == place]
        if not mine or new != mine[0].before or any(s.kind != "text" for s in mine) \
                or len(self.steps) - len(mine) > 12:        # doing many again would take a while
            return None
        boxes = list(self.state.touched.get(page, []))
        line = self.page_text(page).lines[index]
        try:
            self.take_back(mine)
        except edit.EditError:
            return None
        return edit.EditResult({}, boxes, "left", [], line)

    def one_step(self, since: Snapshot, step: Step):
        """List everything done since a state as one change."""
        self.state = replace(self.state, steps=(*since.steps, step))

    def _only_lines(self, page: int, before: list, since: Snapshot):
        """Narrow the areas that may look different to the lines that are, before and after.

        Moving words takes several edits; a line that was too wide on the way is not in the file.
        """
        def form(line):
            return line.text, [round(e, 2) for e in line.edges()], round(line.base, 2)
        after = self.page_text(page).lines
        old, new = ([(form(x), x) for x in lines if x.text.strip()] for lines in (before, after))
        boxes = [b for mine, others in ((old, new), (new, old))
                 for f, x in mine if f not in [g for g, _ in others] for b in edit.changed_area(x)]
        kept = {**self.state.touched, page: [*since.touched.get(page, []), *boxes]}
        self.state = replace(self.state, touched=kept)

    def _with_letters(self, page: int, line_index: int, new: str):
        """(page text, line, notes), after adding letters the font lacks for this text."""
        pt, notes = self.page_text(page), []
        edit._reject_complex("".join(t for *_, t in edit.changes(pt.lines[line_index], new)))
        for _ in range(9):      # each round is for one of the fonts that the line uses
            font, miss = edit.missing_characters(pt.lines[line_index], new)
            if not miss:
                break
            notes += self._grow(font, miss)
            pt = self.page_text(page)
        return pt, pt.lines[line_index], notes

    def _grow(self, font, miss: list) -> list[str]:
        """Add letters to a font of the file, and say which ones came from this computer."""
        borrowed = [ch for ch in miss if not font.unlisted(ch)]
        key = id(self.state), font.num, "".join(sorted(miss))
        if key in self._grown and self._grown[key][0] is self.state:
            self._restore(self._grown[key][1])
        else:
            before = self.state
            self.commit("font", edit.complete_font(self, font, miss))
            self._grown[key] = before, self._view()
            while len(self._grown) > 4:
                self._grown.pop(next(iter(self._grown)))
        return [self._added(font, borrowed)] if borrowed else []

    @staticmethod
    def _added(font, letters) -> str:
        copy, what = find_installed(font)[0], f"Added “{'”, “'.join(letters)}” to {font.typeface}"
        if copy and not copy.exact:
            n = f"All {copy.of}" if copy.same == copy.of else f"{copy.same} of the {copy.of}"
            return (f"{what} from another version of the font. {n} letters that could be compared "
                    "are the same in both.")
        return f"{what} from the same version of the font."

    def style_text(self, page: int, line_index: int, start: int, end: int,
                   bold: bool | None = None, italic: bool | None = None) -> list[str]:
        """Make part of a line bold or italic, or not, with a font the file already has.

        One undo step. Raises EditError without changing anything.
        """
        self._require_editable()
        first, view = self.state, self._view()
        undo, redo = self._history()
        text, notes = self.page_text(page).lines[line_index].text, []
        place = self._place(page, line_index)
        try:
            for _ in range(200):        # one piece of text per round
                pt = self.page_text(page)
                line = pt.lines[line_index] if line_index < len(pt.lines) else None
                if line is None or line.text != text:
                    raise EditError("This line cannot be restyled without splitting it.")
                self._not_drawn(page, line, start, end)
                piece = edit.next_to_style(line, start, end, bold, italic)
                if piece is None:
                    break
                i, j, op, face = piece
                font, name = self._styled_font(page, op, face)
                letters = "".join(c.text for c in line.chars[i:j] if c.op)
                miss = [c for c in dict.fromkeys(letters) if c != " " and font.encode(c) is None]
                if miss:
                    borrowed = [ch for ch in miss if not font.unlisted(ch)]
                    self.commit("font", edit.complete_font(self, font, miss))
                    notes += [self._added(font, borrowed)] if borrowed else []
                    continue
                result = edit.edit_line(self, pt, line, text, change=(i, j, ""),
                                        font=(font, name))
                if result.off_page:
                    raise EditError("In this style part of the line would be cut off.")
                notes += [n for n in result.notes if n not in notes]
                self.commit("Style", result.objects,
                            touched={p: result.boxes for p in (page, *result.pages)})
        except Exception:
            self.undo_stack, self.redo_stack = undo, redo
            self._restore(view)
            raise
        if self.state is first:
            self.undo_stack, self.redo_stack = undo, redo
        else:
            self.undo_stack = [*undo, first]
            which, on = ("Bold", bold) if bold is not None else ("Italic", italic)
            self.one_step(first, Step(
                "style", which if on else f"Not {which.lower()}",
                partial(_style_again, page=page, place=place, text=text, start=start, end=end,
                        bold=bold, italic=italic), page, place, text[start:end], text[start:end]))
        return notes

    def _not_drawn(self, page: int, line, start: int, end: int):
        """Refuse to restyle letters whose look does not come from a font."""
        known, pos = drawn.drawings(self, self.page_text(page)), 0
        for c in line.chars if known else ():
            if start < pos + len(c.text) and pos < end and known.get(c):
                raise EditError("These letters are drawn as shapes to look bold, without a bold "
                                "font, so their style cannot be changed. New letters are drawn "
                                "the same way.")
            pos += len(c.text)

    def can_style(self, page: int, line_index: int, start: int, end: int, bold=None,
                  italic=None) -> str:
        """Why text cannot get this style, or an empty string if a font for it is in the file."""
        line = self.page_text(page).lines[line_index]
        try:
            self._not_drawn(page, line, start, end)
            piece = edit.next_to_style(line, start, end, bold, italic)
            if piece:
                self._styled_font(page, piece[2], piece[3], add=False)
        except EditError as exc:
            return str(exc)
        return ""

    def _styled_font(self, page: int, op, face: tuple, add=True):
        """(font, resource name) of the file's own font with this typeface and style."""
        if not op.tf:
            raise EditError("This text takes its font from a shared graphics setting, so its "
                            "style cannot be changed on its own.")
        here = op.res.get("/Font", {})
        options = [(str(k).encode("latin-1"), here[k]) for k in here.keys()]
        elsewhere = []
        for p in self.pdf.pages:
            try:
                fonts = p.resources.get("/Font", {})
                elsewhere += [(None, fonts[k]) for k in fonts.keys() if fonts[k].is_indirect]
            except (AttributeError, KeyError):
                continue
        seen = set()
        for name, obj in [*options, *elsewhere]:
            if obj.objgen in seen and obj.is_indirect:
                continue
            seen.add(obj.objgen)
            try:
                font = self.fonts.get(obj)
            except DamagedPdf:
                continue
            if (font and font.supported and not font.type3 and not font.vertical
                    and font.style == face):
                if name is None and add:
                    name = self._add_font(page, op, obj.objgen[0])
                return self.fonts.get(self.pdf.get_object(obj.objgen)
                                      if obj.is_indirect else obj), name
        if face[1] and not op.font.style[1] and self.thickened(page):
            raise EditError("The bold text on this page is drawn as shapes, so the file has no bold "
                            f"letters in {op.font.typeface} to use for other words.")
        kind = {(0, 0): "regular", (1, 0): "bold", (0, 1): "italic", (1, 1): "bold italic"}
        raise EditError(f"This PDF has no {kind[face[1], face[2]]} letters in {op.font.typeface}. "
                        "Adding them would put a new font in the file, so its look stays.")

    def _add_font(self, page: int, op, num: int) -> bytes:
        """Give the page a name for a font that other pages use already."""
        # Read the file's own bytes: the library fills in inherited resources in memory, and
        # writing those to the page would hide the ones it really uses.
        holder = self.pdf.pages[page].obj.objgen[0]
        if op.in_form and self.obj(op.stream).node.get(b"/Resources"):
            holder = op.stream
        been = {holder}
        while not self.obj(holder).node.get(b"/Resources"):
            parent = self.obj(holder).node.get(b"/Parent")
            if parent is None or parent.kind != "ref" or parent.value in been:
                raise EditError("This page does not list its fonts, so none can be added.")
            holder = parent.value
            been.add(holder)
        used = {str(k) for k in op.res.get("/Font", {}).keys()}
        k = 1
        while f"/F{k}" in used:
            k += 1
        name = b"/F%d" % k
        self.commit("font name", self._insert(holder, [b"/Resources", b"/Font"], name,
                                              b"%d %d R" % (num, self.gen(num))))
        return name

    def _insert(self, num: int, path: list, key: bytes, value: bytes) -> dict:
        """Add an entry to a dictionary nested in an object, following references."""
        body = self.body(num)
        node = parse_value(body, 0)
        for k, step in enumerate(path):
            child = node.get(step)
            if child is None:
                for name in reversed(path[k + 1:]):
                    key, value = name, b"<<" + key + b" " + value + b">>"
                key, value = step, b"<<" + key + b" " + value + b">>"
                break
            if child.kind == "ref":
                return self._insert(child.value, path[k + 1:], key, value)
            node = child
        new = patch_dict(body[node.start:node.end], {key: value})
        return {num: splice(body, [(node.start, node.end, new)])}

    def edit_flow(self, page: int, line_index: int, new: str) -> list[str]:
        """Replace one line's text and let words move into the paragraph's next lines.

        One undo step. Raises EditError without changing anything.
        """
        self._require_editable()
        start, view = self.state, self._view()
        undo, redo = self._history()
        lines = self.page_text(page).lines
        old, place = lines[line_index].text, self._place(page, line_index)
        for squeeze in flow.SQUEEZE:
            try:
                notes = flow.apply(self, page, line_index, new, squeeze)
                self._only_lines(page, lines, start)
                break
            except Exception as exc:
                self._queue = None
                self.undo_stack, self.redo_stack = list(undo), list(redo)
                self._restore(view)
                if squeeze == flow.SQUEEZE[-1] or not isinstance(exc, flow.NoRoom):
                    raise
        self.undo_stack = [*undo, start]
        self.one_step(start, Step(
            "text", "Text and the lines after it",
            partial(_flow_again, page=page, place=place, old=old, new=new),
            page, place, old, new))
        return notes

    def vocabulary(self, page: int) -> Counter:
        """How often each word is used around a page, without those broken over two lines."""
        if self._words is None:
            self._words = {}, render.open_pdf(self.base)
        known, pdf = self._words
        total: Counter = Counter()
        for p in range(max(page - 8, 0), min(page + 9, len(pdf))):
            if p not in known:
                known[p] = Counter()
                try:
                    text = pdf[p].get_textpage().get_text_range()[:500_000]
                except pdfium.PdfiumError:
                    continue
                text = re.sub(r"\b\w++(?:[\x02\ufffe]\s*+|[-\u00ad\u2010]\s++)\w++", " ", text)
                known[p].update(re.findall(r"\w+(?:-\w+)*", text.lower()))
            total += known[p]
        return total

    def _view(self):
        return (self.state, self._at, self._data, self.pdf, self._has, self._swap, self.fonts,
                self._text, self._known)

    def _restore(self, view):
        (self.state, self._at, self._data, self.pdf, self._has, self._swap, self.fonts,
         self._text, self._known) = view

    # -- searching

    def words(self, page: int) -> Words:
        """The text of a page, which is kept long after the page itself."""
        found = self._known.get(page)
        if found is None:
            pt = self.page_text(page)
            found = self._known[page] = Words(
                tuple(line.text for line in pt.lines), {}, frozenset(pt.ops), pt.problem)
        return found

    def not_read(self) -> list[int]:
        """Pages that were looked at and whose text cannot be read, so nothing is found there."""
        return sorted(p for p, w in self._known.items() if w.problem)

    def streams(self, page: int) -> frozenset:
        """The content that a page draws, forms included. No edit changes which that is."""
        if page not in self._drawn:
            words = self.words(page)
            if words.problem:       # what it draws by itself is known even then
                return frozenset(n for n, pages in self.drawn_by.items() if page in pages)
            self._drawn[page] = words.streams
        return self._drawn[page]

    def _whole(self, page: int, source: frozenset, changed):
        """Refuse an edit that would reach another page only in part.

        source, changed: the content that the text comes from, and that would be changed.
        A line can be put together from a block that many pages draw and words of the page itself.
        Changing the block changes all these pages, and their own words stay as they are.
        """
        used = source.union(changed) if source else ()
        shared = [n for n in changed if len(self.drawn_by.get(n, ())) > 1 or self._in_form(n)]
        if len(used) < 2 or not shared:
            return
        for p in range(self.page_count):
            there = self.streams(p) if p != page else frozenset()
            if not there.isdisjoint(shared) and not used <= there:
                raise EditError(f"A part of this line is also used on page {p + 1}, which would "
                                "come out wrong. Edit the line by hand.")

    def unread(self) -> list[int]:
        """Pages whose words are not known, or no longer since something they draw changed."""
        return [p for p in range(self.page_count) if p not in self._known]

    def learn(self, page: int, words: Words):
        """Take over what another process read from the same state of the file."""
        self._known[page] = words

    def preview_text(self, page: int, line_index: int, new: str, align: str = "auto"):
        """(file bytes, result) as edited, without changing the document."""
        self._require_editable()
        view, undo, redo = self._view(), list(self.undo_stack), list(self.redo_stack)
        try:
            pt, line, notes = self._with_letters(page, line_index, new)
            result = edit.edit_line(self, pt, line, new, align)
            result.notes[:0] = notes
            changes = self.state.changes.with_(result.objects)
            return (write_incremental(self.raw, changes) if changes else self.base), result
        finally:
            self.undo_stack, self.redo_stack = undo, redo
            self._restore(view)

    def find(self, query: str, match_case: bool = False) -> list[tuple[int, int, int]]:
        """(page, line, position) of every match within a line."""
        return [h for page in range(self.page_count)
                for h in self.find_on(page, query, match_case)]

    def find_on(self, page: int, query: str, match_case: bool = False,
                read: bool = True) -> list[Match] | None:
        """Every match on a page, also where the words run on into the next line.

        read: whether the page may be read for this. If not, and it has to be, returns None.
        """
        if not read and page not in self._known:
            return None
        words = self.words(page)
        lines, want, parts = words.lines, _pattern(query, match_case), query.split()
        out = [Match(page, i, m.start(), m.end()) for i, text in enumerate(lines)
               for m in want.finditer(text)] if query else []
        # Only a line that ends with the first words of the query is worth a closer look.
        heads = [(_pattern(" ".join(parts[:k]) + "\0", match_case, words=True),
                  _pattern(" ".join(parts[k:]), match_case, words=True))
                 for k in range(1, len(parts))]
        for i, line in enumerate(lines if heads else ()):
            text = line.rstrip()
            for head, tail in heads:
                m = head.search(text + "\0")
                if not m:
                    continue
                if i not in words.after:
                    if not read:
                        return None
                    here = self.page_text(page).lines
                    b = flow.next_line(here, here[i])
                    words.after[i] = b.index if b else None
                after = words.after[i]
                if after is None:
                    continue
                rest = tail.match(lines[after], len(lines[after]) - len(lines[after].lstrip()))
                if rest:
                    out.append(Match(page, i, m.start(), len(text), after, rest.end()))
        return sorted(out)

    def cased(self, hit: Match, query: str, new: str, match_case: bool = False) -> str:
        """The new text with the capitals of the words it replaces, if it was typed without any."""
        found = self.words(hit.page).lines[hit.line][hit.start:hit.end]
        if match_case or new != new.lower() or found == query or not found[:1].isupper():
            return new
        if found == found.upper() and sum(c.isalpha() for c in found) > 1:
            return new.upper()
        return new[:1].upper() + new[1:]

    def replace_match(self, hit: Match, new: str) -> list[str]:
        """Replace one match, one undo step. Words that no longer fit move down the paragraph."""
        lines = self.page_text(hit.page).lines
        text = lines[hit.line].text
        if hit.next_line is None:
            return self.edit_fitting(hit.page, hit.line, text[:hit.start] + new + text[hit.end:])
        self._require_editable()
        start, view = self.state, self._view()
        undo, redo = self._history()
        places = [self._place(hit.page, i) for i in (hit.line, hit.next_line)]
        try:
            notes = flow.replace_wrapped(self, hit, new)
            self._only_lines(hit.page, lines, start)
        except Exception:
            self.undo_stack, self.redo_stack = undo, redo
            self._restore(view)
            raise
        self.undo_stack = [*undo, start]
        page, a, b = hit.page, lines[hit.line], lines[hit.next_line]
        spots = tuple(zip(places, (a.text, b.text)))
        self.one_step(start, Step(
            "text", "Text over two lines", partial(_match_again, spots=spots, hit=hit, new=new),
            page, places[0], f"{a.text.rstrip()} {b.text}",
            f"{a.text[:hit.start]}{new} {b.text[hit.next_end:].lstrip()}"))
        return notes

    def edit_fitting(self, page: int, index: int, new: str) -> list[str]:
        """Edit a line; if it outgrows its paragraph, let words move on when that is possible."""
        if not new.strip():
            raise edit.EditError("That would leave the line empty. Edit it by hand.")
        lines, view, before = self.page_text(page).lines, self._view(), self._history()
        result = why = None
        try:
            result = self.edit_text(page, index, new)
        except edit.EditError as exc:
            if str(exc) != OFF_PAGE:
                raise
            why = exc
        if result and not (result.line and flow.overflows(lines, result.line, index)):
            return result.notes
        done = self._view(), self._history()
        self.undo_stack, self.redo_stack = before
        self._restore(view)
        try:
            return self.edit_flow(page, index, new)
        except edit.EditError:
            if why:
                raise why from None
        # A little too wide is still better than not at all.
        self.undo_stack, self.redo_stack = done[1]
        self._restore(done[0])
        return [*to_say(result.notes), "The line is now wider than its paragraph."]

    def _history(self) -> tuple[list, list]:
        return list(self.undo_stack), list(self.redo_stack)

    def replace_on(self, page: int, query: str, new: str, match_case: bool = False,
                   done: dict | None = None, said: dict | None = None) -> tuple[int, list]:
        """Replace every match on a page. Returns (count, [(page, line text, reason)]).

        done: {content streams: (count, [(line text, reason)])} of the matches that were dealt
        with before, on another page that draws all of the same content. They are only counted
        here, and what is replaced on this page is added.
        said: takes, as its keys, what there is to say, for example about added letters.
        """
        done, count, failed = {} if done is None else done, 0, []
        hits, together = self.find_on(page, query, match_case), _Together(self, page)
        here, known = self.streams(page), []
        if why := self.words(page).problem:
            failed.append((page, "", f"The text of this page could not be read. {why}"))
        for used, (n, bad) in done.items():
            if used <= here:
                known.append(used)
                count += n
                failed += [(page, *f) for f in bad]
        lines = self.page_text(page).lines if hits else []
        source = {hit: frozenset(_drawn_by(lines, hit)) for hit in hits}
        left = [hit for hit in hits if not any(source[hit] <= used for used in known)]
        mine: dict = {}
        # From the end of the page up, so what is still to do stays where it was found.
        # Matches in one line are done together: a repeated name is one edit.
        while left:
            hit = left.pop()
            same = [hit]
            while hit.next_line is None and left and left[-1].line == hit.line \
                    and left[-1].next_line is None:
                same.append(left.pop())
            changed = text = self.page_text(page).lines[hit.line].text
            for h in same:
                changed = changed[:h.start] + self.cased(h, query, new, match_case) \
                    + changed[h.end:]
            used, bad = frozenset().union(*(source[h] for h in same)), []
            try:
                if hit.next_line is None and changed == text:
                    pass
                elif hit.next_line is None and together.add(hit.line, changed, fitting=True,
                                                            source=used):
                    used |= together.used
                else:
                    together.write()
                    used |= self._replace_alone(hit, changed, self.cased(
                        hit, query, new, match_case), used, together.notes)
                count += len(same)
            except edit.EditError as exc:
                bad = [(text.strip(), str(exc))]
                failed.insert(0, (page, *bad[0]))
            # Pages that do not draw all of this have text of their own there.
            if used and (bad or changed != text or hit.next_line is not None) and all(
                    len(self.drawn_by.get(n, ())) > 1 or self._in_form(n) for n in used):
                n, why = mine.get(used, (0, []))
                mine[used] = n + (0 if bad else len(same)), bad + why
        together.write()
        if said is not None:
            said |= dict.fromkeys(to_say(together.notes))
        done.update(mine)
        return count, failed

    def _replace_alone(self, hit: Match, line: str, new: str, source: frozenset,
                       notes: list) -> frozenset:
        """Replace a match that cannot be written with others. Returns the content it changed.

        line: the whole new line, for a match that does not run on into the next one.
        """
        start, view, (undo, redo) = self.state, self._view(), self._history()
        said = self.edit_fitting(hit.page, hit.line, line) if hit.next_line is None \
            else self.replace_match(hit, new)
        changed = self.streams(hit.page) & differ(start.changes, self.state.changes)
        try:
            self._whole(hit.page, source, changed)
        except EditError:
            self.undo_stack, self.redo_stack = undo, redo
            self._restore(view)
            raise
        notes += said
        return changed

    def replace_all(self, query: str, new: str, match_case: bool = False, progress=None,
                    pages=None, helpers=None, where: set | None = None,
                    said: dict | None = None):
        """Replace every match as one undo step. Returns (count, [(page, line text, reason)]).

        pages: the only pages worth looking at, when a search has already found them.
        helpers: other processes to share the work with. The result is the same.
        where: takes the pages on which something was replaced.
        said: takes what there is to say, see replace_on().
        """
        self._require_editable()
        start, view, (undo, redo) = self.state, self._view(), self._history()
        pages = range(self.page_count) if pages is None else pages
        count, failed, added = 0, [], {}
        ready: list = []            # what helpers worked out and is not in the document yet
        changed: set = set()        # objects that are no longer as the helpers know them
        clashes, most = 0, CLASHES
        shared: dict = {}           # what was done in which content, as replace_on() wants it

        def going_on(done):
            if progress and progress(done, len(pages)) is False:
                raise _Stopped
        made = helpers.replace(self, pages, query, new, match_case, {}) if helpers else None
        try:
            for done, page in enumerate(pages):
                going_on(done)
                r = made and made.get(page, partial(going_on, done))
                if r and changed.isdisjoint(r.streams) and changed.isdisjoint(r.objects):
                    ready.append(r)
                    changed.update(r.objects)
                    shared |= r.done
                    added |= dict.fromkeys(r.said)
                    n, bad = r.count, r.failed
                else:
                    self._take_over(ready)
                    before = self.state.changes
                    n, bad = self.replace_on(page, query, new, match_case, shared, added)
                    # A letter added to a font on one page is there for the pages that follow,
                    # and so is what was replaced in content that they draw too. Helpers that do
                    # not know would do it again, so they are told, but not all the time.
                    clashes += bool(r)
                    changed |= differ(before, self.state.changes)
                    self.tidy()
                    if clashes == most:
                        made.stop()
                        made = helpers.replace(self, pages[done + 1:], query, new, match_case,
                                               shared)
                        clashes, most, changed = 0, most * 2, set()
                count += n
                if n and where is not None:
                    where.add(page)
                failed += bad
            self._take_over(ready)
        except BaseException as exc:
            self.undo_stack, self.redo_stack = undo, redo
            self._restore(view)
            if isinstance(exc, _Stopped):
                return 0, []
            raise
        finally:
            if made:
                made.stop()
        self.undo_stack, self.redo_stack = \
            (undo, redo) if self.state is start else ([*undo, start], [])
        if said is not None:
            said |= added
        return count, failed

    def _take_over(self, ready: list):
        """Make replacements that helpers worked out part of the document."""
        objects, touched, steps = {}, {}, []
        for r in ready:
            objects |= r.objects
            steps += r.steps
            for page, boxes in r.touched.items():
                touched.setdefault(page, []).extend(boxes)
        if objects:
            self.commit("Edit text", objects, touched=touched, steps=steps)
        ready.clear()

    # -- facts about the file

    @property
    def revisions(self) -> int:
        return self.raw.data.count(b"%%EOF") if self.raw else 1

    def thickened(self, page: int) -> frozenset:
        """The characters of a page that look bold although their font is not."""
        return drawn.thickened(self, self.page_text(page))

    def pictured(self, page: int) -> frozenset:
        """Numbers of the lines of a page that are a picture with invisible text on it."""
        return drawn.pictured(self, self.page_text(page))

    def on_top(self, page: int) -> list[tuple[str, tuple]]:
        """(kind, area) of what lies on the page without being part of it: form boxes, stamps."""
        out = []
        try:
            notes = list(self.pdf.pages[page].obj.get("/Annots") or ())
        except (TypeError, ValueError, pikepdf.PdfError):
            return out
        for a in notes:
            try:
                kind = {"/Widget": "form", "/Stamp": "note", "/FreeText": "note",
                        "/Text": "note"}.get(str(a.get("/Subtype")))
                if kind and not int(a.get("/F", 0)) & 2:        # 2: hidden
                    out.append((kind, tuple(float(v) for v in a.Rect)))
            except (AttributeError, TypeError, ValueError, KeyError):
                continue
        return [(kind, r) for kind, r in out if len(r) == 4]

    def signatures(self) -> list[Signature]:
        """What the form fields say. Nobody has checked whether any of it is true."""
        found, been = [], set()
        form = self.pdf.Root.get("/AcroForm")
        fields = form.get("/Fields") if isinstance(form, pikepdf.Dictionary) else None
        todo = [(f, None) for f in fields] if isinstance(fields, pikepdf.Array) else []
        todo.reverse()
        while todo:
            f, kind = todo.pop()
            if not isinstance(f, pikepdf.Dictionary) or f.is_indirect and f.objgen in been:
                continue
            been.add(f.objgen)
            kind, v = f.get("/FT", kind), f.get("/V")       # a field takes its kind from above
            if kind == "/Sig" and isinstance(v, pikepdf.Dictionary):
                span = v.get("/ByteRange")
                br = [int(x) for x in span if isinstance(x, int)] \
                    if isinstance(span, pikepdf.Array) else []
                found.append(Signature(str(v.get("/Name", f.get("/T", "Unnamed"))),
                                       len(br) == 4 and br[2] + br[3] == len(self.base)))
            kids = f.get("/Kids")
            if isinstance(kids, pikepdf.Array) and not (
                    kids.is_indirect and kids.objgen in been):
                been.add(kids.objgen)
                todo += [(k, kind) for k in reversed(list(kids))]
        return found

    # -- saving

    def output(self, mode: str = "same", touch_date: bool = True, when=None) -> bytes:
        """File contents to save.

        same:   changed objects are rewritten where they were, nothing is added
        append: the original bytes stay as they are and a revision is added
        when:   the modified date, if not now
        """
        if not self.state.changes:
            return self.base
        self._require_editable()
        if mode == "same" and self.signatures():
            raise ReadOnly("This PDF is digitally signed. Save it as an added revision so the "
                           "signed version stays inside the file.")
        ch = self.state.changes
        when = when or _now() if touch_date else self.stamped
        if when and not self.state.dates_set:
            from .metadata import touch_dates
            ch = ch.with_(touch_dates(self, when))
        ident = self._new_id(ch)
        if ident:
            ch = ch.with_(trailer={b"/ID": ident})
        data = (write_in_place if mode == "same" else write_incremental)(self.raw, ch)
        RawFile(data)   # the result has to read back cleanly
        try:
            with pikepdf.open(io.BytesIO(data)) as pdf:
                pages = len(pdf.pages)
        except pikepdf.PdfError:
            pages = None
        if pages != self.page_count:
            raise DamagedPdf("The saved file did not read back correctly, so nothing was written.")
        return data

    def result(self, mode: str = "same", touch_date: bool = True) -> bytes:
        """What was saved if nothing has changed since, down to the time, or else what would be."""
        if self.saved_as and self.state is self.saved_state and self.saved_as[0] == (mode, touch_date):
            return self.saved_as[1]
        return self.output(mode, touch_date)

    def _new_id(self, ch: Changes) -> bytes | None:
        """Second half of /ID, which identifies this version of the file."""
        old = self.trailer_value(b"/ID")
        node = parse_value(old, 0) if old else None
        if not node or node.kind != "array" or len(node.value) != 2:
            return None
        second = node.value[1]
        digest = hashlib.md5(repr(sorted(ch.objects.items())).encode()
                             + str(time.time_ns()).encode()).digest()
        return (old[:second.start] + rawpdf.encode_string(digest, True) + old[second.end:])

    def save(self, path=None, mode: str = "same", touch_date: bool = True) -> Path:
        """Write the file. The original stays the reference, so undo and checks still work."""
        path, when = Path(path or self.path), _now()
        data = self.output(mode, touch_date, when)
        write_file(path, data)
        if touch_date or not self.state.changes:    # what the file holds from now on
            self.stamped = when if self.state.changes and not self.state.dates_set else None
        self.path, self.seen = path, _stamp(path)
        self.saved_state, self.saved_as = self.state, ((mode, touch_date), data)
        from .metadata import read_pdf
        self.saved_meta = read_pdf(data)
        return path

    @property
    def metadata(self):
        """What the file says about itself. Saving sets the dates, so then it is what was saved."""
        from .metadata import read
        return self.saved_meta if self.saved_meta and self.state is self.saved_state else read(self)


def _is_form(node) -> bool:
    """Whether a dictionary is that of a reusable block of page content."""
    kind = node.get(b"/Subtype") if node.kind == "dict" else None
    return kind is not None and kind.value == b"/Form"


_STORED = frozenset((b"/Length", b"/Filter", b"/DecodeParms"))


def _content(obj: RawObject, was: bytes, before) -> bytes | None:
    """The content of a stream this program wrote, if its dictionary says the same as before."""
    def rest(body, node):
        return {k.value: body[v.start:v.end] for k, v in node.value if k.value not in _STORED}
    if rest(obj.body, obj.node) != rest(was, before) or obj.node.get(b"/DecodeParms"):
        return None
    how, data = obj.node.get(b"/Filter"), obj.body[slice(*obj.stream)]
    if how is None:
        return data
    names = [how.value] if how.kind == "name" else \
        [v.value for v in how.value] if how.kind == "array" else []
    try:
        return zlib.decompress(data) if names == [b"/FlateDecode"] else None
    except zlib.error:
        return None


def _pattern(query: str, match_case: bool, words=False):
    """What to look for. words: any width of white space may stand between the words."""
    text = r"\s+".join(re.escape(w) for w in query.split()) if words else re.escape(query)
    return re.compile(text, 0 if match_case else re.IGNORECASE)


def _visible(page) -> tuple:
    """The part of a page that viewers show, in page space."""
    try:
        a, b = ([float(v) for v in box] for box in (page.mediabox, page.cropbox))
    except (AttributeError, KeyError, ValueError, TypeError):
        return ()
    a, b = ((min(q[0], q[2]), min(q[1], q[3]), max(q[0], q[2]), max(q[1], q[3])) for q in (a, b))
    both = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return both if both[0] < both[2] and both[1] < both[3] else a


def _now() -> datetime:
    return datetime.now().astimezone().replace(microsecond=0)


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def write_file(path: Path, data: bytes):
    """Write next to the target first, so a failure never leaves half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())       # or a power cut could leave an empty file in its place
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise

