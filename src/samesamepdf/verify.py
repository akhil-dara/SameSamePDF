"""Compares the edited file with the original and reports every difference."""
from __future__ import annotations

import bisect
import io
import math
import re
from dataclasses import dataclass, field

import numpy as np
import pikepdf
from pikepdf import jbig2

from . import render
from .arrange import inverse
from .content import EditError, Interpreter, PageText, apply
from .diffing import opcodes
from .document import visible
from .edit import changed_area
from .fonts import FontCache
from .objects import scene
from .rawpdf import RawFile

MOST_PIXELS = 24_000_000        # of a page; two of them are held at a time
LARGE = 300_000                 # bytes from which on QPDF takes long enough to be noticed
MOST_PIECES = 16                # that a huge page is drawn in, each of them a picture of its own
ROUGH = 0.5                     # the scale, of the one asked for, that is not enough to compare
NEAR = 3                        # pixels between which two pictures of a page can show the same thing
# A stream packed more than once can hold far more than its size tells, and so can one whose
# filters are written in a way that hides them.
_LAYERED = re.compile(rb"/Filter\s*(?:\d|\[\s*(?:\d|/\w+\s*(?:/|\s\d)))|/[A-Za-z]*#[467]")


@dataclass
class PageCheck:
    page: int
    outside: int            # changed pixels outside the edited lines
    inside: int
    text: list              # (before, after) lines that differ
    drawn: bool = True      # False when everything the page uses is byte for byte the same
    placed: bool | None = None  # every edited letter stands where it should; None: unknown
    rough: bool = False     # the page is so large that small differences may not have been seen


@dataclass
class Report:
    pages: list = field(default_factory=list)
    problems: list = field(default_factory=list)
    objects_total: int = 0
    objects_changed: list = field(default_factory=list)
    objects_added: list = field(default_factory=list)
    same_order: bool = True
    same_keys: bool = True
    compared: bool = True       # False when the pages could not be put side by side
    unsure: list = field(default_factory=list)      # what could not be checked, as sentences
    also: list = field(default_factory=list)        # other pages where an edit shows, from 0

    @property
    def outside(self) -> int:
        return sum(p.outside for p in self.pages)

    @property
    def text_changes(self) -> list:
        return [(p.page, *c) for p in self.pages for c in p.text]

    @property
    def clean(self) -> bool:
        return not self.outside and not self.problems and not self.unsure


def result(steps):
    """What a generator returns, for whoever does not need the pauses in between."""
    while True:
        try:
            next(steps)
        except StopIteration as end:
            return end.value


class _Kept:
    """Goes through a generator and keeps what it returns."""

    def __init__(self, steps):
        self.steps, self.value = steps, None

    def __iter__(self):
        self.value = yield from self.steps


def difference(before, after, boxes, scale):
    """(changed outside, changed inside, mask of changed pixels)."""
    return result(difference_steps(before, after, boxes, scale))


def difference_steps(before, after, boxes, scale, most: int = 1):
    """most: how many pictures a huge page may be drawn in. The mask is only there for one."""
    scale = used_scale(before, after, scale, most)
    pad, spots = 1.5 * scale + 2, [render.to_device(before, box, scale) for box in boxes]
    outside, inside, changed, pieces = 0, 0, None, _pieces(before, scale)
    for top, bottom in pieces:
        found = []
        for page in (before, after):
            found.append(render.image(page, scale) if bottom is None else
                         render.strip(page, scale, top, bottom)[1])
            yield
        a, b = found
        if a.shape != b.shape:
            return a.shape[0] * a.shape[1], 0, None
        changed = (a != b).any(axis=2)
        del a, b, found         # a second look needs as much memory again
        allowed = np.zeros(changed.shape, bool)
        for x0, y0, x1, y1 in spots:
            allowed[max(0, int(y0 - pad) - top):max(0, int(y1 + pad) + 1 - top),
                    max(0, int(x0 - pad)):int(x1 + pad) + 1] = True
        inside += int((changed & allowed).sum())
        beyond = changed & ~allowed
        if beyond.any():
            beyond = yield from _seen_twice(before, after, scale, top, beyond)
        outside += int(beyond.sum())
    return outside, inside, changed if len(pieces) == 1 else None


def _seen_twice(before, after, scale: float, top: int, found):
    """Which of these pixels also differ in a second look, for which the page is a pixel smaller.

    A letter that stands on the edge of a pixel falls to one side or the other when its place
    differs by a rounding, in the eighth digit for example, and the edge of a large one gets
    lighter or darker by one of 255 shades. What really differs, does so in both and by more.
    """
    high, wide = found.shape
    first, again = max(0, top - NEAR), []
    for page in (before, after):
        again.append(render.smaller(page, scale, first, top + high + NEAR))
        yield
    if again[0].shape != again[1].shape:
        return found
    differs = (np.maximum(*again) - np.minimum(*again) > 1).any(axis=2)
    near, y = np.zeros((high + 2 * NEAR, wide + 2 * NEAR), bool), first - (top - NEAR)
    near[y:y + differs.shape[0], NEAR:NEAR + differs.shape[1]] = differs
    for axis in (0, 1):         # a pixel counts for those around it as well
        side = near.swapaxes(0, axis)
        was = side.copy()
        for k in range(1, NEAR + 1):
            side[k:] |= was[:-k]
            side[:-k] |= was[k:]
    return found & near[NEAR:-NEAR, NEAR:-NEAR]


def used_scale(before, after, scale: float, most: int = 1) -> float:
    """The scale at which two pages can be compared: the one asked for, unless they are huge."""
    if before.get_size() != after.get_size():
        most = 1
    return min(render.fitting(p, scale, MOST_PIXELS * most) for p in (before, after))


def _pieces(page, scale: float) -> list[tuple]:
    """(top, bottom) of the strips to draw a page in. None: all of it at once."""
    w, h = (v * scale for v in page.get_size())
    if w * h <= MOST_PIXELS:
        return [(0, None)]
    high, rows = max(1, int(MOST_PIXELS / w)), math.ceil(h)
    return [(y, min(rows, y + high)) for y in range(0, rows, high)]


def misplaced(page, lines, boxes=None) -> list:
    """Letters that do not stand where this program expects them, on a page or in some areas.

    PDFium reads the file on its own, so when it agrees on every position, the letter
    widths and moves that were written are right and not only right for this program.
    """
    spots: dict = {}
    for x, y in render.origins(page):
        spots.setdefault((round(x), round(y)), []).append((x, y))
    out = []
    for line in lines:
        x0, y0, x1, y1 = line.bbox
        if boxes is not None and not any(
                x0 < b[2] and b[0] < x1 and y0 < b[3] and b[1] < y1 for b in boxes):
            continue
        for k, (ch, x, y) in enumerate(line.origins()):
            # PDFium rounds widths to thousandths of the type size, which adds up along a line.
            near = min(0.2 * ch.op.em + 0.2, 0.2 + (0.02 + 0.001 * k) * ch.op.em)
            if not any(math.hypot(a - x, b - y) < near
                       for i in (-1, 0, 1) for j in (-1, 0, 1)
                       for a, b in spots.get((round(x) + i, round(y) + j), ())):
                out.append(ch)
    return out


def moved_wrongly(page, lines, boxes, old, old_lines) -> list | None:
    """The same after an edit in these areas, or None where that cannot be judged.

    Where the two do not agree about the page as it was, there is no telling. PDFium leaves out
    a narrow letter that stands twice in a row, for example, and a copy of it as well.
    """
    bad = misplaced(page, lines, boxes)
    if not bad:
        return bad
    if misplaced(old, old_lines, boxes):
        return None
    known = {(c.op.font.name, c.text) for c in misplaced(old, old_lines)}
    return [c for c in bad if (c.op.font.name, c.text) not in known] or None


class _Lines:
    """The lines of a file's pages, as this program reads them, and what else is drawn there."""

    def __init__(self, data: bytes):
        self.data, self.pdf, self.raw, self.last = data, None, None, None

    def of(self, page: int) -> list:
        return self.page_text(page).lines

    def things(self, page: int) -> list:
        return scene(self, page).pieces

    def page_text(self, page: int) -> PageText:
        if self.last is None or self.last.number != page:
            if self.pdf is None:
                self.pdf = pikepdf.open(io.BytesIO(self.data))
            self.last = Interpreter(FontCache()).page(self.pdf.pages[page])
            self.last.number, self.last.box = page, visible(self.pdf.pages[page])
        return self.last

    def stream_data(self, num: int) -> bytes:
        if self.raw is None:
            self.raw = RawFile(self.data)
        entry = self.raw.entries[num]
        return self.pdf.get_object(num, entry[2] if entry[0] == "n" else 0).read_bytes()

    def close(self):
        if self.pdf is not None:
            self.pdf.close()


def lines_of(data: bytes, page: int) -> list:
    lines = _Lines(data)
    try:
        return lines.of(page)
    finally:
        lines.close()


def text_changes(before: str, after: str) -> list:
    if before == after:
        return []
    a, b, out = before.split("\n"), after.split("\n"), []
    for tag, i, j, k, m in opcodes(a, b):
        if tag != "equal":
            old, new = a[i:j], b[k:m]
            n = max(len(old), len(new))
            out += zip(old + [""] * (n - len(old)), new + [""] * (n - len(new)))
    # Where a page is too long to be compared line by line, some of the pairs are the same.
    return [(x, y) for x, y in out if x != y]


class _Pair:
    """The two files, comparing objects without parsing the ones that are identical."""

    def __init__(self, before: bytes, after: bytes):
        self.a, self.b = RawFile(before), RawFile(after)
        self.grown = after.startswith(before)
        self._starts = [sorted({e[1] for e in f.entries.values() if e[0] == "n"}
                               | {s.start for s in f.sections} | {len(f.data)})
                        for f in (self.a, self.b)]
        self._old: dict = {}

    def _bytes(self, which: int, num: int) -> bytes:
        """An object's bytes up to whatever follows it in the file."""
        f = (self.a, self.b)[which]
        e = f.entries[num]
        if e[0] == "c":
            return f.packed(num)
        starts = self._starts[which]
        return f.data[e[1]:starts[bisect.bisect_right(starts, e[1])]]

    def old(self, num: int):
        if num not in self._old:
            self._old[num] = self.a.object(num) if num in self.a.entries else None
        return self._old[num]

    def same(self, num: int) -> bool:
        x, y = self.a.entries.get(num), self.b.entries.get(num)
        if x is None or y is None:
            return x is y
        if self.grown and x == y and x[0] == "n":
            return True         # it was not even written again
        if x[0] == y[0] and self._bytes(0, num).strip() == self._bytes(1, num).strip():
            return True
        return self.old(num).body.strip() == self.b.object(num).body.strip()


def structure(report: Report, before: bytes, after: bytes, pair: _Pair | None = None):
    try:
        pair = pair or _Pair(before, after)
    except Exception as exc:
        report.problems.append(f"The file structure could not be compared: {exc}")
        return
    a, b = pair.a, pair.b
    report.objects_total = len(a.entries)
    index = {s.num for s in b.sections if s.kind == "stream"}
    report.objects_added = sorted(set(b.entries) - set(a.entries) - index)
    containers = {e[1] for e in a.entries.values() if e[0] == "c"}
    index |= {s.num for s in a.sections if s.kind == "stream"}
    for num in sorted(a.entries):
        if num in index or num in containers:
            continue
        if num not in b.entries:
            report.problems.append(f"Object {num} is missing.")
            continue
        if not pair.same(num):
            x, y = pair.old(num), b.object(num)
            report.objects_changed.append(num)
            if x.node.kind == y.node.kind == "dict":
                if [k.value for k, _ in x.node.value] != [k.value for k, _ in y.node.value]:
                    report.same_keys = False

    def order(f):
        return [n for n, e in sorted(((n, e) for n, e in f.entries.items() if e[0] == "n"),
                                     key=lambda t: t[1][1]) if n in a.entries]
    report.same_order = order(a) == order(b)


_ELSEWHERE = frozenset({
    b"/Parent", b"/P", b"/Dest", b"/A", b"/AA", b"/StructParent", b"/StructParents", b"/Popup",
    b"/IRT", b"/Kids", b"/StructTreeRoot", b"/Metadata", b"/Outlines", b"/Names", b"/Dests",
    b"/PageLabels", b"/PieceInfo"})


def _list_of(node, kind: str) -> bool:
    return node is not None and node.kind == "array" and bool(node.value) and all(
        v.kind == kind for v in node.value)


# What these hold has names that the file chose, and all of it may be drawn.
_NAMED = frozenset({b"/Resources", b"/AP", b"/DR"})


def _skipped(node) -> frozenset:
    """Keys of a dictionary that say nothing about how a page looks.

    Only pages, notes, form fields and the catalog have such keys. In a list of resources the
    same words can be names that the file chose for a picture or a font, so what they stand for
    has to be what only the former have.
    """
    kind, field_ = node.get(b"/Type"), node.get(b"/FT")
    if kind is not None and kind.value in (b"/Page", b"/Pages", b"/Catalog", b"/Annot") \
            or field_ is not None and field_.value in (b"/Tx", b"/Btn", b"/Ch", b"/Sig") \
            or _list_of(node.get(b"/Rect"), "num") \
            or any(_list_of(node.get(k), "ref") for k in (b"/Kids", b"/Fields")):
        return _ELSEWHERE
    return frozenset()


def _links(node, named: bool = False) -> list[tuple[int, bool]]:
    """(object, named) for everything a value refers to.

    named: it was reached through a list of names, so that none of its keys may be passed over.
    """
    if node.kind == "ref":
        return [(node.value, named)]
    if node.kind == "array":
        return [n for v in node.value for n in _links(v, named)]
    if node.kind == "dict":
        skip = () if named else _skipped(node)
        return [n for k, v in node.value if k.value not in skip
                for n in _links(v, named or k.value in _NAMED)]
    return []


def _looks(obj, named: bool = False) -> object:
    """An object's bytes without the parts that say nothing about how a page looks."""
    if obj is None:
        return None
    if named or obj.stream or obj.node.kind != "dict":
        return obj.body.strip()
    skip = _skipped(obj.node)
    return [(k.value, obj.body[v.start:v.end]) for k, v in obj.node.value if k.value not in skip]


def pages_to_draw(before: bytes, after: bytes, pair: _Pair | None = None) -> set | None:
    """Pages that use any object that is not the same in both files; None means all."""
    return result(pages_to_draw_steps(before, after, pair))


def pages_to_draw_steps(before: bytes, after: bytes, pair: _Pair | None = None):
    """The same in short pieces.

    A page can only look different if something it is made of is different, so the
    rest are proved equal by comparing bytes, which is stronger than comparing pixels.
    """
    try:
        pair = pair or _Pair(before, after)
        root = pair.a.newest.trailer.get(b"/Root").value
        if pair.b.newest.trailer.get(b"/Root").value != root:
            return None
        links, changed = {}, {}
        load = pair.old

        def differs(nums) -> bool:
            todo, seen = [(n, False) for n in nums], set()
            while todo:
                at = todo.pop()
                if at in seen:
                    continue
                seen.add(at)
                if at not in links:
                    n, named = at
                    x = load(n)
                    links[at] = _links(x.node, named) if x else []
                    changed[at] = not pair.same(n) and _looks(x, named) != _looks(
                        pair.b.object(n) if n in pair.b.entries else None, named)
                if changed[at]:
                    return True
                todo += links[at]
            return False

        been: set = set()

        def tree(num, above):
            """Yield (page number, objects it inherits from) in reading order."""
            if num in been:
                raise ValueError("a page is listed twice")
            been.add(num)
            node = load(num).node
            kids = node.get(b"/Kids")
            if kids is None or node.get(b"/Type").value == b"/Page":
                yield num, above
                return
            if kids.kind == "ref":
                above, kids = (*above, kids.value), load(kids.value).node
            for k in kids.value:
                yield from tree(k.value, (*above, num))

        cat = load(root)
        if differs([root]):     # shared settings such as layers and form defaults
            return None
        out = set()
        for i, (num, above) in enumerate(tree(cat.node.get(b"/Pages").value, ())):
            if differs([num, *above]):
                out.add(i)
            if i % 4 == 3:
                yield
        return out
    except Exception:       # an unusual file is simply drawn in full
        return None


def compare(before: bytes, after: bytes, touched: dict, dpi: int = 110,
            shared: frozenset = frozenset()) -> Report:
    *_, report = compare_steps(before, after, touched, dpi, shared=shared)
    return report


class _Look:
    """What a line shows, to know it again on another page."""

    def __init__(self, line):
        letters = [c for c in line.chars if c.op]
        self.boxes = changed_area(line)
        self.shows = tuple((c.text, _same_font(c.op.font.obj)) for c in letters)
        em = letters[0].op.em or 1
        self.spots = [(c.x0 - letters[0].x0) / em for c in letters]

    def like(self, other) -> bool:
        return self.shows == other.shows and all(
            abs(a - b) < 0.05 for a, b in zip(self.spots, other.spots))


class _Thing:
    """What a drawn thing is, to know it again on another page, where it can stand elsewhere."""

    def __init__(self, piece):
        x0, y0, x1, y1 = piece.box
        self.boxes = [(x0 - 0.5, y0 - 0.5, x1 + 0.5, y1 + 0.5)]
        self.shows = piece.kind, piece.style, piece.outer is not None and piece.outer.objgen
        try:
            back = inverse(piece.ctm)
            a, b = apply(back, *piece.full[:2]), apply(back, *piece.full[2:])
        except EditError:       # it has no size, so it is like nothing else
            a, b = (math.nan,) * 2, (0, 0)
        self.size = abs(b[0] - a[0]), abs(b[1] - a[1])

    def like(self, other) -> bool:
        return self.shows == other.shows and isinstance(other, _Thing) and all(
            abs(a - b) <= 0.02 * max(a, b) + 0.01 for a, b in zip(self.size, other.size))


def _same_font(obj):
    """What two fonts have in common only if they are the same one."""
    return obj.objgen if obj.is_indirect else obj.unparse()


def _shared_lines(old: list, new: list, streams: frozenset) -> tuple[list, list]:
    """(gone, new) lines that are drawn from these streams."""
    def form(line):
        return line.text, [round(e, 2) for e in line.edges()], round(line.base, 2)
    a, b = ([(form(ln), ln) for ln in lines if any(o.stream in streams for o in ln.ops)]
            for lines in (old, new))
    return tuple([_Look(ln) for f, ln in mine if f not in others]
                 for mine, others in ((a, [f for f, _ in b]), (b, [f for f, _ in a])))


def _shared_things(old: list, new: list, streams: frozenset) -> tuple[list, list]:
    """The same for lines, boxes and pictures."""
    def form(p):
        return p.kind, p.style, p.name, *(round(v, 2) for v in p.full)
    a, b = ([(form(p), p) for p in pieces if p.stream in streams] for pieces in (old, new))
    return tuple([_Thing(p) for f, p in mine if f not in others]
                 for mine, others in ((a, {f for f, _ in b}), (b, {f for f, _ in a})))


def _touch(look: _Look, boxes) -> bool:
    return any(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
               for a in look.boxes for b in boxes)


class _Elsewhere:
    """Where an edit also shows, because other pages draw the same content.

    Such a page may only look different in the way the edited page does: a line that was edited
    there, in the same font. The same letters in another font can be quite another text.
    """

    def __init__(self, before: _Lines, after: _Lines, touched: dict, streams: frozenset):
        self.before, self.after, self.touched, self.streams = before, after, touched, streams
        self.known: dict = {}
        self.edited: tuple = ([], [])

    def learn(self):
        """Look at what was edited. Yields after each page."""
        for i in sorted(p for p, boxes in self.touched.items() if boxes):
            self.known[i] = self._changed(i)
            for mine, seen in zip(self.known[i], self.edited):
                for look in mine:
                    if _touch(look, self.touched[i]) and not any(map(look.like, seen)):
                        seen.append(look)
            yield

    def _changed(self, page, kinds=(_Look, _Thing)) -> list:
        """[what is gone, what is new] on a page of what more than one draws."""
        both, out = (self.before, self.after), [[], []]
        if _Look in kinds:
            out = _shared_lines(*(f.of(page) for f in both), self.streams)
        if _Thing in kinds:
            things = _shared_things(*(f.things(page) for f in both), self.streams)
            out = [a + b for a, b in zip(out, things)]
        return out

    def areas(self, page: int) -> list:
        """Where a page may look different because of it."""
        found = self.known.pop(page) if page in self.known else self._changed(
            page, {type(look) for seen in self.edited for look in seen})
        return [box for mine, seen in zip(found, self.edited)
                for look in mine if any(map(look.like, seen)) for box in look.boxes]


def compare_steps(before: bytes, after: bytes, touched: dict, dpi: int = 110, own: bool = True,
                  apart: bool = False, shared: frozenset = frozenset()):
    """Yield (pages done, pages) while working, then the finished Report.

    own: this program made the second file from the first, so pages whose objects are the same
    need not be drawn. Files from elsewhere are drawn from end to end: they can be built so
    that two readers see different things in them.
    apart: leave what takes long and cannot be interrupted to another process.
    shared: edited streams that other pages may draw too, where the same edit then shows.
    """
    report, scale = Report(), dpi / 72
    old, new = render.open_pdf(before), render.open_pdf(after)
    was, now = _Lines(before), _Lines(after)
    elsewhere = _Elsewhere(was, now, touched, shared)
    syntax = None
    if apart and (len(before) > LARGE or _LAYERED.search(before)):
        from . import workers
        syntax = workers.apart(new_problems, before, after)
        next(syntax)            # it can work while the pages are drawn
    try:
        if len(old) != len(new):
            report.problems.append("The number of pages changed.")
            report.compared = False
            yield report
            return
        try:
            pair = _Pair(before, after)
        except Exception:
            pair = None         # structure() reports why
        yield 0, len(old)
        draw, work = None, pages_to_draw_steps(before, after, pair) if own else iter(())
        while True:
            try:
                next(work)
            except StopIteration as end:
                draw = end.value
                break
            yield 0, len(old)
        if shared:
            for _ in elsewhere.learn():
                yield 0, len(old)
        for i in range(len(old)):
            if draw is not None and i not in draw and not touched.get(i):
                report.pages.append(PageCheck(i, 0, 0, [], False))
                continue
            yield i, len(old)
            a, b = old[i], new[i]
            boxes = [*touched.get(i, ())]
            if shared and (more := elsewhere.areas(i)):
                boxes += more
                if not touched.get(i):
                    report.also.append(i)
            for _ in (steps := _Kept(difference_steps(a, b, boxes, scale, MOST_PIECES))):
                yield i, len(old)
            outside, inside, _ = steps.value
            report.pages.append(PageCheck(
                i, outside, inside, text_changes(render.text(a), render.text(b)),
                rough=used_scale(a, b, scale, MOST_PIECES) < ROUGH * scale))
            if touched.get(i) and not inside and not outside and _reworded(report.pages[-1].text):
                report.unsure.append(f"The text on page {i + 1} changed, but the page looks the "
                                     "same. The text that was edited is hidden or covered there.")
            if boxes:
                bad = moved_wrongly(b, now.of(i), boxes, a, was.of(i))
                report.pages[-1].placed = None if bad is None else not bad
                if bad:
                    report.problems.append(
                        f"Page {i + 1}: “{'”, “'.join(dict.fromkeys(c.text for c in bad))}” "
                        "would not stand in the right place.")
            a.close()
            b.close()
    finally:
        for file in (old, new, was, now):
            file.close()
    n = len(report.pages)
    if rough := [str(p.page + 1) for p in report.pages if p.rough]:
        many = len(rough) > 1
        report.unsure.append(
            f"Page{'s' * many} {', '.join(rough[:8])}{' and more' * (len(rough) > 8)} "
            f"{'are' if many else 'is'} so large that a small difference may not have been seen.")
    yield n, n
    structure(report, before, after, pair)
    yield n, n
    if syntax:
        try:
            for _ in (steps := _Kept(syntax)):
                yield n, n
            report.problems += steps.value
        except TimeoutError:
            report.unsure.append("QPDF took too long to check the file, so it was stopped.")
    else:
        report.problems += new_problems(before, after)
    yield report


def _reworded(changes: list) -> bool:
    """Whether more than spaces changed."""
    return any("".join(old.split()) != "".join(new.split()) for old, new in changes)


def new_problems(before: bytes, after: bytes) -> list[str]:
    """What QPDF finds wrong with the second file and not with the first."""
    with pikepdf.open(io.BytesIO(before)) as p, pikepdf.open(io.BytesIO(after)) as q:
        known = {_place_free(w) for w in _syntax(p)}
        return [w for w in _syntax(q) if _place_free(w) not in known]


class _Unread(jbig2.JBIG2DecoderInterface):
    """Stands in for a separate program that few people have.

    The check asks for every stream to be unpacked and throws the result away. How the pages
    look, these images included, was already compared with PDFium.
    """

    def check_available(self):
        pass

    def decode_jbig2(self, jbig2: bytes, jbig2_globals: bytes) -> bytes:
        return b""


def _syntax(pdf) -> list[str]:
    """What QPDF finds wrong with a file, without the name it gives to data in memory."""
    usual = jbig2.get_decoder()
    jbig2.set_decoder(_Unread())
    try:
        found = pdf.check_pdf_syntax()
    finally:
        jbig2.set_decoder(usual)
    return [re.sub(r"^(WARNING: )?(stream )?<[^>]*>[,:]?\s*|stream <[^>]*> ?", "", str(w))
            for w in found]


def _place_free(warning: str) -> str:
    """The warning without file positions, which move when anything before them grows."""
    return re.sub(r"offset \d+", "offset", warning)
