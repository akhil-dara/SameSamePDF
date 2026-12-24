"""Moves, copies, resizes and removes what is drawn on a page.

An edit changes the numbers that place a thing. Only where there is no such number, or where a
clip has to come along, a transformation goes in front of it. What is not moved keeps every byte.

Nothing is taken for granted afterwards: the page is read again, and unless every single thing is
where it was meant to be, the change is refused.
"""
from __future__ import annotations

import math
import re
from bisect import bisect_left
from dataclasses import dataclass, field

import pikepdf

from . import drawn, edit
from .content import (
    IDENTITY,
    OUTLINED,
    PATTERN,
    REPEATED,
    THROUGH,
    EditError,
    _matrix,
    _plain,
    _scale,
    apply,
    clean_name,
    line_start,
    meet,
    mul,
)
from .objects import _LAYER, _NUM, _S, Block, Clip, Item, Piece, Run, scene
from .rawpdf import next_token, number, parse_value, patch_dict, splice
from .tags import Tags

ZERO = (0.0, 0.0)
GROW = "grow"               # what stands across the place where space is made
FEW = 80                    # numbers of a drawing that are changed one by one
_PATH = re.compile(rb"((?:" + _NUM + _S + rb"++)*+)(re|[mlcvyh])" + rb"(?=[\x00\t\n\x0c\r ]|\Z)")
_FIRST = re.compile(rb"q" + _S + rb"++((?:" + _NUM + _S + rb"++){6})cm(?=[\x00\t\n\x0c\r /]|\Z)")


@dataclass(eq=False)
class Plan:
    """A change that has been worked out but not made."""
    label: str
    objects: dict = field(default_factory=dict)
    boxes: list = field(default_factory=list)
    pages: tuple = ()           # others that show the change as well, in the same place
    elsewhere: dict = field(default_factory=dict)   # page -> boxes, where it shows in other places
    chosen: list = field(default_factory=list)      # keys of what is selected afterwards
    pieces: list = field(default_factory=list)      # (kind, where it should be) of all that is drawn
    letters: list = field(default_factory=list)     # (text, x, y) of all that is written
    lines: list = field(default_factory=list)       # (line, how far it moves, whether it is new)
    row: list = field(default_factory=list)         # (line, distance) of a new row's text
    places: list = field(default_factory=list)      # (line, distance, which it was at first)
    frames: dict = field(default_factory=dict)      # (page, box) -> frame of a new picture
    left: str = ""              # what is still in the file although it was deleted
    about: str = ""             # the text that was moved, copied or deleted, or that a new row has
    named: str = ""             # what people call a row that comes or goes: "row" or "text line"
    trouble: str = ""           # why the page would not look as it should
    instead: dict = field(default_factory=dict)     # arguments to try it with if this turns out wrong
    offers: tuple = ()          # what could be chosen otherwise: "colour" and "rest" of a row, "fit"
    uneven: str = ""            # why the colours of a table's rows could not go on taking turns


def key_of(item: Item) -> tuple:
    return item.kind, *(round(v, 1) for v in item.box)


def item_at(doc, page: int, key: tuple) -> Item:
    """The thing that a key stands for, as the page is now."""
    found = scene(doc, page).at(key[0], key[1:])
    if not found:
        raise EditError("A later change builds on this one. Take that one back first.")
    return min(reversed(found), key=lambda i: sum(abs(a - b) for a, b in zip(i.box, key[1:])))


def moved(box, d) -> tuple:
    """A box at a distance, or changed by an upright matrix."""
    if len(d) == 2:
        return box[0] + d[0], box[1] + d[1], box[2] + d[0], box[3] + d[1]
    return box[0] * d[0] + d[4], box[1] * d[3] + d[5], box[2] * d[0] + d[4], box[3] * d[3] + d[5]


def _change(d) -> tuple:
    """The matrix of a distance, or of what is one already."""
    return d if len(d) == 6 else (1, 0, 0, 1, *d)


def around(boxes) -> tuple:
    a, b, c, d = zip(*boxes)
    return min(a), min(b), max(c), max(d)


def inverse(m) -> tuple:
    det = m[0] * m[3] - m[1] * m[2]
    if abs(det) < 1e-12:
        raise EditError("This is drawn without any size, so it cannot be changed.")
    a, b, c, d = m[3] / det, -m[1] / det, -m[2] / det, m[0] / det
    return a, b, c, d, -(m[4] * a + m[5] * c), -(m[4] * b + m[5] * d)


def _step(d, m) -> tuple[float, float]:
    """A distance on the page in the units of a matrix."""
    a, b, c, e, *_ = inverse((*m[:4], 0, 0))
    return d[0] * a + d[1] * c, d[0] * b + d[1] * e


# ------------------------------------------------------------------------- text

def ops_of(lines) -> list:
    """Every operator that draws something of these lines, with doubled letters and small marks."""
    out = {}
    for line in lines:
        for c in (*line.chars, *(c for _, run in line.marks for c in run)):
            for t in (c, *c.copies):
                if t.op:
                    out[id(t.op)] = t.op
    return sorted(out.values(), key=lambda o: o.order)


def together(lines, every) -> list:
    """These lines, and those that the same operators draw, like the number behind an entry."""
    out, new = {}, list(lines)
    while new:
        out.update((id(line), line) for line in new)
        ops = {id(o) for o in ops_of(new)}
        new = [line for line in every if id(line) not in out
               and any(id(o) in ops for o in ops_of([line]))]
    return list(out.values())


def _limits(clip, page) -> tuple:
    """A clip without the sides that are only the edges of the page."""
    far = (-math.inf, -math.inf, math.inf, math.inf)
    return tuple(w if abs(v - e) < 0.5 else v for v, e, w in zip(clip, page, far)) if clip else far


def letters(line, outlines: dict, d=ZERO, page=()) -> list:
    """(letter, x, y, area, look, rest) of all that a line draws, at a distance from where it is.

    The look is its colour, how it is filled, and its outline. The area is what drawing is limited
    to. With the box of the page it is what has to be seen of the letter there, and if something
    cuts it off, the rest is the area of all of it and the part that is seen, as it was meant.
    """
    def look(op):
        o = outlines.get((op.stream, op.start)) if op.mode in OUTLINED else None
        return (op.fill, op.mode, op.alpha, op.blend, op.layer,
                o and (o.line, o.dash, o.ends, o.opacity)), o.pen if o else ()
    out, seen, whole, looks = [], {}, {}, {id(op): look(op) for op in ops_of([line])}
    if page:
        for c, _, _, box in line.ink():
            shown = meet(c.op.clip, box)
            if shown and shown[0] < shown[2] and shown[1] < shown[3]:
                seen[c] = moved(shown, d)
            inner = meet(_limits(c.op.clip, page), box)
            if _more(box, inner):
                whole[c] = moved(box, d), moved(inner, d)
    for c in line.chars:
        for t in (c, *c.copies):
            if t.op and t.text.strip():
                cos, sin = math.cos(line.angle), math.sin(line.angle)
                out.append((t.text, t.x0 * cos - t.op.base * sin + d[0],
                            t.x0 * sin + t.op.base * cos + d[1],
                            seen.get(c, ()) if page else t.op.clip, looks[id(t.op)],
                            whole.get(c, ())))
    return out


def _filled(style: tuple, look: tuple | None) -> tuple:
    """What a drawn thing looks like if it is painted in another way."""
    return (*look, *style[2:]) if look else style


def _more(box, area) -> bool:
    """Whether a box reaches out of an area by more than nobody would notice."""
    if not area or area[0] >= area[2] or area[1] >= area[3]:
        return True
    room = max(0.5, 0.1 * (box[3] - box[1]))
    return box[0] < area[0] - room or box[1] < area[1] - room or box[2] > area[2] + room \
        or box[3] > area[3] + room


# -------------------------------------------------------------- working out a change

class Work:
    """Collects what has to change in the page's instructions."""

    # Whether the row of a line of text is also what the spacing of the text around it suggests, and not only what
    # is sure. On pages that are no tables that can take too much, so the app does it only where the user chooses
    # the whole row, for one change or in the settings.
    guess = False

    def __init__(self, doc, page: int):
        self.doc, self.page = doc, page
        self.pt, self.scene = doc.page_text(page), scene(doc, page)
        self.said = Tags(doc.pdf, doc.pdf.pages[page])      # its structure, if it has one
        if self.scene.problem:
            raise EditError("What is drawn on this page cannot be taken apart.")
        if self.scene.full:
            raise EditError("This page holds more drawings than can be moved safely.")
        self.edits: dict[int, list] = {}
        self.by: dict[int, object] = {}         # piece -> how far it moves, its change as a matrix, or GROW
        self.texts: dict[tuple, tuple] = {}     # (stream, where it starts) -> how far it moves
        self.gone: set[int] = set()             # pieces that are taken out
        self.dropped: set[int] = set()          # lines that are taken out
        self.fresh: list = []                   # (kind, box) and
        self.stamped: list = []                 # (line, distance) of what is new
        self.redrawn = False                    # what is new stands for what was moved
        self.shape: dict[int, tuple] = {}       # piece -> its new box, if not just moved
        self.colour: dict[int, tuple] = {}      # box -> its new paint operator and what sets its colour, and
        self.tint: dict[int, tuple] = {}        # the same for a copy of it
        self.cut = None                         # (height, distance, left, right) of new space
        self.objects: dict = {}
        self.unlisted: set[int] = set()         # links that go with deleted text
        self.kept: dict[int, list] = {}         # marking -> which of its lines are not deleted
        self.left = ""                          # see Plan
        self.names: list = []                   # (object, path, name, value) of page resources
        self.boxes: list = []
        self.data = {}
        # The page's own streams follow each other, and a reusable block stands for itself.
        self.ranks = {r.stream: k for k, r in enumerate(self.scene.roots)}
        self.seen = {id(p) for p in self.scene.pieces}
        self.level = None                       # its level lines of text, once asked for, and
        self.divided: dict[int, object] = {}    # line -> its row from the spacing of the text (rows)
        self._known: dict[int, frozenset] = {}
        # Part of a text object -> how far its end moves, and whether text stands on that line.
        self._ends: dict[int, tuple] = {}
        self.lowest = None      # the lowest place that something reaches in new space
        self.grown = False      # a clip has become larger
        self.trouble = ""       # see Plan
        self._made: list = []   # (order, box, place) of drawn things that are copied, see place()
        self._ink: dict = {}    # operator -> the boxes of its letters

    def bytes(self, sid) -> bytes:
        if sid not in self.data:
            self.data[sid] = self.pt.data(self.doc, sid)
        return self.data[sid]

    def put(self, sid, start, end, new):
        self.edits.setdefault(sid, []).append((start, end, new))

    # -- moving

    def move_item(self, item: Item, d):
        for p in item.pieces:
            if p.fixed:
                raise EditError(p.fixed)
            self.by[id(p)] = d
            self.boxes += [p.box, moved(p.box, d)]

    def line(self, place, text: str):
        """The line that was there and says this. Text that only a picture shows cannot be used."""
        index = self.doc._find(self.page, tuple(place), text)
        if index in drawn.pictured(self.doc, self.pt):
            raise EditError(drawn.PICTURE)
        return self.pt.lines[index]

    def fixed(self, lines) -> str:
        """Why some text cannot be moved or copied, if something around it is the reason."""
        for op in ops_of(lines):
            own = self.scene.outlines.get((op.stream, op.start))
            if op.fixed or own and not own.line:
                return op.fixed or PATTERN
            if (op.stream, op.start) in self.scene.through:
                return THROUGH
        return ""

    def move_lines(self, lines, d):
        for op in ops_of(lines):
            self.texts[op.stream, op.start] = d
        for line in lines:
            for b in edit.seen_area(line):
                self.boxes += [b, moved(b, d)]

    def _all(self, part) -> frozenset:
        """How far the things in a part of the page move: one value if they stay together."""
        if isinstance(part, Clip):
            return frozenset()
        if isinstance(part, Run):
            return frozenset(self.texts.get((part.stream, s), ZERO)
                             for m in part.moves for s in m.shows)
        inside = part if isinstance(part, Block) else part.inside
        if inside is None:
            return frozenset((self.by.get(id(part), ZERO),))
        if id(part) not in self._known:
            self._known[id(part)] = frozenset().union(*map(self._all, inside.parts))
        return self._known[id(part)]

    def carry(self):
        """Write down all movements."""
        self._known.clear()
        for root in self.scene.roots:
            self._carry(root)

    def _carry(self, block: Block):
        for part in block.parts:
            if isinstance(part, Clip):
                # A clip only ever grows, and only for what would be below its lower edge.
                if self.cut and self.cut[1] < 0 and self._crosses(part.box) and not part.drawn \
                        and part.box[1] > self.pt.box[1] + 1 \
                        and (self.lowest is None or self.lowest < part.box[1] + 0.5):
                    self._stretch(part)
                    self.grown = True
                continue
            by = self._all(part)
            if isinstance(part, Run):
                if part.before or not by <= {ZERO}:
                    self._shift(part)
                continue
            if by <= {ZERO}:
                continue
            one = next(iter(by)) if len(by) == 1 and GROW not in by else None
            if isinstance(part, Block):
                if one and part.up and part.end and (self._clips(part) or _FIRST.match(
                        self.bytes(part.stream), part.start)):
                    self._push(part, _change(one))
                else:
                    self._carry(part)
            elif part.inside:
                if one:
                    self._wrap(part, _change(one))
                else:
                    self._carry(part.inside)
            elif one:
                self._place(part, _change(one))
            else:
                self._stretch(part)

    def _clips(self, block) -> list:
        """The clips in a block, also in the blocks within it."""
        return [c for p in block.parts if isinstance(p, (Clip, Block))
                for c in (self._clips(p) if isinstance(p, Block) else (p,))]

    def _shift(self, run: Run):
        """Move the text of a text object that has to move, and no other."""
        (now, begun), sid = (ZERO, False), run.stream
        if last := run.before:
            now, begun = self._ends.get(id(last), (ZERO, bool(last.moves[-1].shows)))
        for m in run.moves:
            after, begun = begun and not m.name, bool(m.shows) or begun and not m.name
            want = {self.texts.get((sid, s), ZERO) for s in m.shows}
            fixed = m.name in (b"BT", b"Tm")
            if len(want) > 1:           # a space of its own goes where the text beside it goes
                lone = {(o.stream, o.start) for o, *_ in self.pt.spaces()}
                want = {self.texts.get((sid, s), ZERO) for s in m.shows if (sid, s) not in lone}
            if len(want) > 1:
                raise EditError(BESIDE)
            if not want:
                now = ZERO if fixed else now
                continue
            d, was = want.pop(), ZERO if fixed else now
            now, step = d, (d[0] - was[0], d[1] - was[1])
            if max(map(abs, step)) < 1e-4:
                continue
            if after:                   # right behind the text at the end of the stream before
                raise EditError(BESIDE)
            at = m.start if m.name else m.shows[0]
            if d == ZERO:
                self._back(sid, m, at)
                continue
            x, y = _step(step, m.frame)
            size = _scale(m.frame)
            if m.name in (b"Tm", b"Td"):
                self._add(sid, m.numbers, (x, y), size)
            elif m.name == b"TD":           # it also sets the distance of the lines after it
                data = self.bytes(sid)
                a, b = (number(data[s:e]) for s, e in m.numbers)
                self.put(sid, m.start, m.end, b"%s TL %s %s Td" % (
                    _plain(-b, size), _plain(a + x, size), _plain(b + y, size)))
            elif m.name == b"BT":
                self.put(sid, m.end, m.end, b" %s %s Td" % (_plain(x, size), _plain(y, size)))
            else:
                self.put(sid, at, at, b"%s %s Td " % (_plain(x, size), _plain(y, size)))
        self._ends[id(run)] = now, begun

    def _back(self, sid, m, at):
        """Let text behind moved text start where it did."""
        if m.name in (b"Td", b"TD"):
            down = self.bytes(sid)[slice(*m.numbers[1])] if m.name == b"TD" else b""
            self.put(sid, m.start, m.end, line_start(m.line, m.frame, down))
        else:
            self.put(sid, at, at, line_start(m.line, m.frame) + b" ")

    def _add(self, sid, spans, steps, size):
        data = self.bytes(sid)
        for (s, e), v in zip(spans, steps):
            if abs(v) * size > 1e-4:
                self.put(sid, s, e, _plain(number(data[s:e]) + v, size, data[s:e]))

    # -- one thing

    def _push(self, block: Block, change):
        self.edits.setdefault(block.stream, []).extend(self.pushed(block, change))

    def pushed(self, block: Block, change) -> list:
        """Edits that transform all that a block draws, with its clip."""
        data, local = self.bytes(block.stream), mul(mul(block.ctm, change), inverse(block.ctm))
        if m := _FIRST.match(data, block.start):
            spans = [(m.start(1) + n.start(), m.start(1) + n.end())
                     for n in re.finditer(_NUM, m[1])]
            old = [number(data[a:b]) for a, b in spans]
            new = mul(tuple(old), local)
            size = _scale(block.ctm)
            return [(a, b, _plain(w, size if k > 3 else 1000 * size, data[a:b]))
                    for k, ((a, b), v, w) in enumerate(zip(spans, old, new))
                    if abs(v - w) * size > 1e-7]
        at = block.start + 1
        return [(at, at, b" " + _matrix(local) + b" cm")]

    def _wrap(self, p: Piece, change):
        self.edits.setdefault(p.stream, []).extend(self.wrapped(p, change))

    def wrapped(self, p: Piece, change) -> list:
        local = mul(mul(p.ctm, change), inverse(p.ctm))
        return [(p.start, p.start, b"q " + _matrix(local) + b" cm "), (p.end, p.end, b" Q")]

    def _place(self, p: Piece, change):
        self.edits.setdefault(p.stream, []).extend(self.placed(p, change))

    def placed(self, p: Piece, change) -> list:
        """Edits that transform one thing by its own numbers, if it has some."""
        if p.path and (p.operands or p.part or p.end - p.start < 12 * FEW):
            straight = not change[1] and not change[2]
            data = self.bytes(p.stream)
            if straight or not any(m[2] == b"re" for m in _PATH.finditer(data, *(p.part or (p.start, p.end)))):
                return self.redrawn_path(p, lambda q: apply(change, *q))
        return self.wrapped(p, change)

    def redrawn_path(self, p, where) -> list:
        """Edits of a path, or of a part of one, that put each of its points somewhere else.

        where: a function from a place on the page to another one. Upright boxes have to stay so.
        """
        data, back, out = self.bytes(p.stream), inverse(p.ctm), []
        size = _scale(p.ctm)
        for m in _PATH.finditer(data, *(getattr(p, "part", ()) or (p.start, p.end))):
            spans = [(m.start(1) + n.start(), m.start(1) + n.end()) for n in re.finditer(_NUM, m[1])]
            v = [number(data[s:e]) for s, e in spans]
            if m[2] == b"re":
                x, y, w, h = v[-4:]
                c = [apply(back, *where(apply(p.ctm, *q))) for q in ((x, y), (x + w, y + h))]
                new = [*c[0], c[1][0] - c[0][0], c[1][1] - c[0][1]]
            else:
                new = [w for q in zip(v[0::2], v[1::2]) for w in apply(back, *where(apply(p.ctm, *q)))]
            out += [(s, e, _plain(w, size, data[s:e])) for (s, e), old, w in
                    zip(spans[-len(new):] if new else (), v[-len(new):], new)
                    if abs(old - w) * size > 1e-4]
        return out

    # -- space

    def _crosses(self, box) -> bool:
        cut, _, left, right = self.cut
        return box[1] < cut < box[3] and box[0] < right and left < box[2]

    def _stretch(self, p):
        """Move only the points of a path that are below the cut, so that it grows."""
        cut, d, *_ = self.cut
        # The corners of a box can be round. Its sides are straight in the middle.
        at = (p.full[1] + p.full[3]) / 2 if getattr(p, "boxy", False) else cut + 2
        self.edits.setdefault(p.stream, []).extend(self.redrawn_path(
            p, lambda q: (q[0], q[1] + d if q[1] <= at else q[1])))

    # -- copies

    def copy(self, pieces, lines, d, marks=None):
        """Draw things and text once more at a distance, each drawn thing right behind its original.
        Things without text can also be changed by a matrix.

        marks: gives each copy a tag of its own, in a tagged file (tags.Part).
        """
        if why := self.fixed(lines):
            raise EditError(why)
        chosen = {id(p) for p in pieces}
        ops = {(o.stream, o.start): o for o in ops_of(lines)}
        for line in lines:
            for c, _, _, box in line.ink():
                for t in (c, *c.copies):
                    if t.op:
                        self._ink.setdefault(id(t.op), []).append(box)
        loose: list = []
        for root in self.scene.roots:
            self._copy(root, chosen, ops, d, marks, loose)
        by: dict[int, list] = {}
        for op in sorted(loose, key=lambda o: o.order):
            by.setdefault(-1 if op.stream in self.ranks else op.stream, []).append(op)
        for some in by.values():
            for group in self._layers(some):
                self._write(*group, lines, d, marks)
        if marks:
            marks.copied()
        self.stamped += [(line, d) for line in lines]
        self.boxes += [moved(b, d) for line in lines for b in edit.seen_area(line)]

    def _at(self, order, sid, at) -> tuple:
        """A place on the page, in the order of drawing."""
        return order, self.ranks.get(sid, len(self.ranks)), at

    def _over(self, op, pieces) -> bool:
        """Whether a drawn thing lies on the letters of an operator. A line under words does not."""
        boxes, at = self._ink.get(id(op)), self.scene.orders.get((op.stream, op.start), 0)
        area = boxes and around(boxes)
        return bool(area) and any(
            order > at and kind != "line" and box[0] < area[2] - 0.5 and area[0] + 0.5 < box[2]
            and box[1] < area[3] - 0.5 and area[1] + 0.5 < box[3] for order, kind, box in pieces)

    def _layers(self, ops) -> list[tuple]:
        """(operators, place, place): text to be written together between two places.

        A row is read as one if its text is written in one go. But a copy has to lie on the copy of
        its background, and under that of a thing that covers it.
        """
        out: list[tuple] = []
        for op in ops:
            low, high = self._at(self.scene.orders.get((op.stream, op.start), 0), op.stream, op.end), (math.inf,)
            boxes = self._ink.get(id(op))
            area = boxes and around(boxes)
            for order, kind, box, place in self._made if area else ():
                if box[0] < area[2] - 0.5 and area[0] + 0.5 < box[2] and box[1] < area[3] - 0.5 \
                        and area[1] + 0.5 < box[3]:
                    if order < low[0]:
                        low = max(low, place)
                    elif kind != "line":
                        high = min(high, place)
            if out and max(out[-1][1], low) < min(out[-1][2], high):
                some, a, b = out[-1]
                out[-1] = [*some, op], max(a, low), min(b, high)
            else:
                out.append(([op], low, high if low < high else (math.inf,)))
        return out

    def _share(self, part, chosen, ops) -> frozenset:
        """{True} if all that a part draws is chosen, {False} if nothing is, or both."""
        if isinstance(part, Clip):
            return frozenset()
        if isinstance(part, Run):
            return frozenset((part.stream, s) in ops for m in part.moves for s in m.shows)
        inside = part if isinstance(part, Block) else part.inside
        if inside is None:
            return frozenset((id(part) in chosen,))
        return frozenset().union(*(self._share(p, chosen, ops) for p in inside.parts))

    def _copy(self, block, chosen, ops, d, marks, loose):
        for part in block.parts:
            share = self._share(part, chosen, ops)
            if True not in share:
                continue
            if isinstance(part, Run):
                loose += [ops[part.stream, s] for m in part.moves for s in m.shows
                          if (part.stream, s) in ops]
            elif isinstance(part, Block):
                if len(share) == 1 and part.up and part.end and not self._reuses(part):
                    mine = [o for o in ops.values() if o.stream == part.stream
                            and part.start <= o.start < part.end]
                    # Text comes behind the last text that is copied, so that a row is read as a
                    # row, and not each cell twice.
                    inside = list(self._things(part)) if mine else ()
                    if all(o.fill is not None and o.tf and o.alpha == 1 and not o.blend
                           and o.mode in (b"0", b"3") and not self._over(o, inside) for o in mine):
                        loose += mine
                        if self._draws(part):
                            self._copy_block(part, {}, d, None, mine)
                    else:
                        self._copy_block(part, ops, d, marks)
                else:
                    self._copy(part, chosen, ops, d, marks, loose)
            elif part.inside:
                # Text of a reusable block that is drawn twice could not be edited any more.
                if len(share) == 1 and not self._writes(part.inside):
                    a, b = part.start, part.end
                    new = splice(self.bytes(part.stream)[a:b], [
                        (s - a, e - a, t) for s, e, t in self.wrapped(part, _change(d))], True)
                    self.put(part.stream, b, b, b"\n" + new)
                    self._drawn(part.inside, d, self._at(part.order, part.stream, b))
                else:
                    self._copy(part.inside, chosen, ops, d, marks, loose)
            else:
                self._copy_piece(part, d)

    def _writes(self, block) -> bool:
        """Whether a block holds text."""
        return any(isinstance(p, Run) or isinstance(p, Block) and self._writes(p)
                   for p in block.parts) or self._reuses(block)

    def _reuses(self, block) -> bool:
        """Whether a block draws a reusable block that holds text."""
        return any(self._reuses(p) if isinstance(p, Block) else isinstance(p, Piece) and p.inside
                   and self._writes(p.inside) for p in block.parts)

    def _draws(self, block) -> bool:
        """Whether a block draws anything but text."""
        return any(self._draws(p) if isinstance(p, Block) else isinstance(p, Piece)
                   for p in block.parts)

    def _things(self, block):
        """(order, kind, box) of all that a block draws but text."""
        for part in block.parts:
            if isinstance(part, Block) or isinstance(part, Piece) and part.inside:
                yield from self._things(part if isinstance(part, Block) else part.inside)
            elif isinstance(part, Piece):
                yield part.order, part.kind, part.box

    def _last(self, block) -> int:
        """The order of the last thing that a block draws, text included."""
        out = 0
        for part in block.parts:
            out = max(out, self._last(part) if isinstance(part, Block) else part.order if isinstance(
                part, Piece) else max((self.scene.orders.get((part.stream, s), 0)
                                       for m in part.moves for s in m.shows), default=0)
                      if isinstance(part, Run) else 0)
        return out

    def _drawn(self, block, d, place):
        """Note that all that a block draws is there once more. place: where that was written."""
        for part in block.parts:
            if isinstance(part, Block):
                self._drawn(part, d, place)
            elif isinstance(part, Piece):
                if part.held:
                    raise EditError(part.held)
                if part.inside:
                    self._drawn(part.inside, d, place)
                elif id(part) in self.seen:
                    self._stamp(part, d, place)

    def _stamp(self, p: Piece, d, place):
        self.fresh.append((p.kind, moved(p.full, d), moved(p.box, d), _filled(p.style, self.tint.get(id(p))),
                           self._ends_of(p)))
        self.boxes.append(moved(p.box, d))
        self._made.append((p.order, p.kind, p.box, place))

    def _ends_of(self, p: Piece) -> tuple:
        """The sides on which something cuts it off, other than the edges of the page."""
        limits = _limits(p.clip, self.pt.box)
        return tuple(k for k in range(4) if abs(p.full[k] - p.box[k]) > 0.4 and abs(limits[k]) < math.inf)

    def _copy_block(self, block, ops, d, marks, without=()):
        """Copy a block with its clip. The original's tags stay out, or two things had one tag."""
        a, b, sid = block.start, block.end, block.stream
        edits = self.pushed(block, _change(d)) + self._untagged(sid, a, b)
        edits += [(o.start, o.end, b"") for o in without]
        for p in self.scene.pieces if self.tint else ():
            if p.stream == sid and a <= p.start < b and (look := self.tint.get(id(p))):
                if p.part or p.mixed:
                    raise EditError("The colour of this box cannot be changed on its own.")
                edits += self._painted(p, look)
        mine = sorted((o for o in ops.values() if o.stream == sid and a <= o.start < b),
                      key=lambda o: o.start)
        for k, op in enumerate(mine):
            if marks and (not k or mine[k - 1].mcid != op.mcid):
                tag = marks.open(op.mcid)
                edits += [(op.start, op.start, tag + b" ")] * bool(tag)
            if marks and tag and (k + 1 == len(mine) or mine[k + 1].mcid != op.mcid):
                edits.append((op.end, op.end, b" EMC"))
        new = splice(self.bytes(sid)[a:b], [(s - a, e - a, t) for s, e, t in edits], True)
        self.put(sid, b, b, b"\n" + new)
        self._drawn(block, d, self._at(self._last(block), sid, b))

    def lay_under(self, p: Piece, d, order: int) -> bool:
        """Draw a box once more right before what is drawn as the thing with some number, so that it
        lies under it. False if it cannot be written there."""
        area, (op, fill, line, *_, extra) = moved(p.full, d), p.style
        if p.mixed or p.fixed or p.inside or line:
            return False
        near = [q for q in self.scene.pieces if q.order in (order, order - 1)]
        places = [(q.stream, q.start, q.ctm, q.clip, q.style[-1]) for q in near if q.order == order]
        places += [(q.stream, q.end, q.ctm, q.clip, q.style[-1]) for q in near if q.order < order]
        places += [(r.stream, r.at, r.ctm, r.clip, r.extra) for r in self.scene.rests
                   if r.order == order - 1 and not r.hidden and not r.odd]
        if order == 1:
            places.append((self.scene.roots[0].stream, 0, IDENTITY, (), b""))
        for sid, at, ctm, clip, set_ in places:
            same = sid == p.stream or sid in self.ranks and p.stream in self.ranks
            if clip and _more(area, meet(clip, area)) or extra != set_ and not extra \
                    or not same and (extra != set_ or b"/" in fill):
                continue
            a, b = p.part or (p.start, p.end - len(op))
            self.put(sid, at, at, b"\nq %s%s %s cm %s %s Q\n" % (
                extra + b" gs " if extra != set_ else b"", fill,
                _matrix(mul(mul(p.ctm, _change(d)), inverse(ctm)), 100 * _scale(ctm)),
                self.bytes(p.stream)[a:b].strip(), op))
            self.fresh.append((p.kind, area, moved(p.box, d), p.style, self._ends_of(p)))
            self.boxes.append(moved(p.box, d))
            return True
        return False

    def _untagged(self, sid, a, b) -> list:
        """Edits that take the tags out of a copy. A layer that begins and ends in it stays."""
        data, out, begun = self.bytes(sid), [], []
        for t, s, e in self.scene.tags:
            if t != sid or s < a or e > b:
                continue
            if data[e - 3:e] != b"EMC":
                begun.append((s, e, b""))
                continue
            first = begun.pop() if begun else None
            if first is None or not _LAYER.match(data, first[0]):
                out += [(s, e, b""), *filter(None, [first])]
        return out + begun

    def paint(self, p: Piece, look: tuple):
        """Paint a box in another way. It is drawn when it was, over and under the same things."""
        if p.part or p.mixed or p.fixed or p.inside:
            raise EditError("The colour of this box cannot be changed on its own.")
        self.edits.setdefault(p.stream, []).extend(self._painted(p, look))
        self.colour[id(p)] = look

    def _painted(self, p: Piece, look: tuple) -> list:
        """Edits that give a box another paint operator and colour, and nothing after it."""
        op, fill = look
        return [(p.start, p.start, b"q " + fill + b" " * bool(fill)), (p.end - len(p.style[0]), p.end, op + b" Q")]

    def _copy_piece(self, p: Piece, d):
        if p.fixed:
            raise EditError(p.fixed)
        data, change = self.bytes(p.stream), _change(d)
        a, b = p.part or (p.start, p.end)
        edits = self.placed(p, change)
        if look := self.tint.get(id(p)):
            if p.part:
                raise EditError("The colour of this box cannot be changed on its own.")
            edits += self._painted(p, look)
        new = splice(data[a:b], [(s - a, e - a, t) for s, e, t in edits], True)
        self.put(p.stream, b, b, b" " + new.strip() if p.part else b"\n" + new)
        self._stamp(p, d, self._at(p.order, p.stream, b))

    def _write(self, ops, low, high, lines, d, marks):
        """Write the same letters once more, in the same font, size and colour, between two places."""
        boxes = [meet(o.clip, b) for o in ops for b in self._ink.get(id(o), ())]
        boxes = [b for b in boxes if b[0] < b[2] and b[1] < b[3]] or [
            b for line in lines if any(o in ops for o in ops_of([line])) for b in edit.seen_area(line)]
        rest = self._rest(ops, moved(around(boxes), d), low, high)
        back, out, state = inverse(rest.ctm), [b"\nq"], self._usual(rest.stream, rest.at)
        was, inside, cut, kept = (rest.layer, None), 0, (), {}
        for op in ops:
            if op.fill is None or not op.tf:
                raise EditError("The colour or font of this text is set in a way that cannot "
                                "be copied.")
            now, limit = (op.layer, op.mcid if marks else None), self._limit(op)
            if cut and (cut != limit or now != was):
                out.append(b"Q")
                cut, state = (), kept
            if now != was:
                begins = [*op.layer[len(rest.layer):], *filter(None, [marks.open(op.mcid)] if marks else [])]
                out += [*[b"EMC"] * inside, *begins]
                was, inside = now, len(begins)
            if limit and not cut:       # its cell cuts it off, and does so with the copy
                a, b, c, e = moved(limit, d)
                spots, size = [apply(back, *p) for p in ((a, b), (c, b), (c, e), (a, e))], _scale(rest.ctm)
                out.append(b"q %s h W n" % b" ".join(b"%s %s %s" % (_plain(x, size), _plain(y, size), n)
                                                     for (x, y), n in zip(spots, (b"m", b"l", b"l", b"l"))))
                cut, kept, state = limit, state, dict(state)
            for name, new in (
                    ("fill", op.fill), ("font", b"%s %s Tf" % op.tf),
                    ("Tc", b"%s Tc" % _plain(op.tc, 1000)), ("Tw", b"%s Tw" % _plain(op.tw, 1000)),
                    ("Tz", b"%s Tz" % _plain(op.th * 100, 1000)),
                    ("Ts", b"%s Ts" % _plain(op.rise, 1000)), ("Tr", op.mode + b" Tr"),
                    *self._outline(op, rest.ctm)):
                if state.get(name) != new:
                    out.append(new)
                    state[name] = new
            at = mul(mul(op.matrix, (1, 0, 0, 1, *d)), back)
            word = self.bytes(op.stream)[op.start:op.end]
            if op.operator in (b"'", b'"'):
                at_, text = 0, None         # the last thing before the operator
                while (tok := next_token(word, at_)) and tok[0] != "op":
                    text, at_ = word[tok[1]:tok[2]], tok[2]
                word = text + b" Tj"
            out.append(b"BT %s Tm %s ET" % (_matrix(at), word))
        out += [b"Q"] * bool(cut) + [b"EMC"] * inside + [b"Q"]
        self.put(rest.stream, rest.at, rest.at, b"\n".join(out))

    def _limit(self, op) -> tuple:
        """The clip that cuts off some of an operator's letters, if there is one."""
        clip, page = _limits(op.clip, self.pt.box), self.pt.box
        if not any(_more(b, meet(clip, b)) for b in self._ink.get(id(op), ())):
            return ()
        near = (page[0] - 1e4, page[1] - 1e4, page[2] + 1e4, page[3] + 1e4)
        out = meet(clip, near)
        return out if out[0] < out[2] and out[1] < out[3] else (*out[:2], *out[:2])

    def _outline(self, op, ctm) -> list:
        """What gives a copy the outline of some text. The page can have another scale there."""
        if op.mode not in OUTLINED:
            return []
        own, size = self.scene.outlines.get((op.stream, op.start)), math.hypot(ctm[0], ctm[2])
        if not own or not size:
            raise EditError("The outline of this text is set in a way that cannot be copied.")
        return [("G", own.line), ("w", b"%s w" % _plain(math.sqrt(own.pen[0]) / size, 10 * size)),
                ("d", own.dash or b"[] 0 d"),
                *((n, b"%s %s" % (_plain(v), n.encode())) for n, v in zip("JjM", own.ends))]

    def _usual(self, sid, upto) -> dict:
        """The settings for text that nothing has changed up to a place, so they need no mention."""
        if sid not in self.ranks:
            return {}
        ahead = [self.bytes(n) for n, rank in self.ranks.items() if rank < self.ranks[sid]]
        data = b" ".join((*ahead, self.bytes(sid)[:upto]))
        usual = {"Tz": b"100", "d": b"[] 0", "M": b"10"}
        return {n: b"%s %s" % (usual.get(n, b"0"), n.encode()) for n in (
            "Tc", "Tw", "Tz", "Ts", "Tr", "d", "J", "j", "M") if not re.search(
                rb"[\x00\t\n\x0c\r ]" + n.encode() + rb"(?![A-Za-z*])", data)}

    def _rest(self, ops, box, low, high):
        """The first place behind some text where more can be written that is seen there."""
        last = max(ops, key=lambda o: o.order)
        rank = self.ranks.get(last.stream, math.inf)
        rests = [r for r in self.scene.rests if not r.hidden and (
                     r.at >= last.end if r.stream == last.stream else self.ranks.get(r.stream, -1) > rank)
                 and low <= self._at(r.order, r.stream, r.at) < high
                 and all(o.layer[:len(r.layer)] == r.layer for o in ops)]
        for odd, deep in ((False, True), (False, False), (True, True), (True, False)):
            for r in rests:
                c = r.clip
                if r.odd == odd and (not r.marks or not deep) and (
                        not c or c[0] <= box[0] + 1 and c[2] >= box[2] - 1
                        and (self.cut or c[1] <= box[1] + 1) and c[3] >= box[3] - 1) \
                        and (not odd or _deep_in(box, c)):
                    return r
        raise EditError("Something around this text would cut off a copy of it.")

    # -- taking out

    def remove_item(self, item: Item):
        for p in item.pieces:
            self.remove_piece(p)

    def remove_piece(self, p: Piece):
        if p.stuck:
            raise EditError(p.stuck)
        self.gone.add(id(p))
        self.boxes.append(p.box)

    def remove_lines(self, lines, part=None):
        for op in ops_of(lines):
            self.put(op.stream, op.start, op.end, op.prefix.strip())
        for line in lines:
            self.dropped.add(id(line))
            self.boxes += edit.seen_area(line)
        self._hush({(o.stream, o.start) for o in ops_of(lines)})
        part = part or self.doc.tagged(self, lines)
        if part and part.deleted():
            self.left = SAID

    def _hush(self, gone: set):
        """Take out what the instructions say about deleted text, to read it aloud."""
        ranks = self.ranks
        shown: dict[int, list] = {}
        for sid, at in {(o.stream, o.start) for o in ops_of(self.pt.lines)}:
            shown.setdefault(-1 if sid in ranks else sid, []).append((ranks.get(sid, 0), at, sid))
        for some in shown.values():
            some.sort()
        begun: dict[int, list] = {}
        for sid, start, end in self.scene.tags:
            data, whole = self.bytes(sid), -1 if sid in ranks else sid
            if data[end - 3:end] != b"EMC":
                begun.setdefault(whole, []).append((sid, start, end))
                continue
            if not begun.get(whole):
                continue
            first, start, after = begun[whole].pop()
            some = shown.get(whole, [])
            inside = some[bisect_left(some, (ranks.get(first, 0), after)):
                          bisect_left(some, (ranks.get(sid, 0), end))]
            cut = [(o, at) in gone for _, at, o in inside]
            data = self.bytes(first)
            if not any(cut) or data[after - 3:after] != b"BDC":
                continue
            said = parse_value(data, next_token(data, start)[2])
            if said.kind == "dict":
                keys = [k for k in SAYS if said.get(k) is not None]
                if keys and all(cut):
                    self.put(first, said.start, said.end, patch_dict(
                        data[said.start:said.end], dict.fromkeys(keys)))
                elif keys:
                    self.left = SAID
            elif said.kind == "name":
                owner = self.doc.pdf.get_object((first, self.doc.gen(first))) \
                    if self.doc._in_form(first) else self.doc.pdf.pages[self.page].obj
                named = owner.get("/Resources", {}).get("/Properties", {}).get(
                    clean_name(data[said.start:said.end]), {})
                if any(k.decode() in named for k in SAYS):
                    self.left = SAID

    def take_out(self):
        """Write down what goes. A path goes as a whole once none of its parts is left."""
        whole: dict[tuple, list] = {}
        for p in self.scene.pieces:
            whole.setdefault((p.stream, p.start, p.end), []).append(p)
        for (sid, start, end), parts in whole.items():
            left = [p for p in parts if id(p) not in self.gone]
            if len(left) == len(parts):
                continue
            if left:
                for p in parts:
                    if id(p) in self.gone:
                        self.put(sid, *p.part, b"")
                continue
            unit = parts[0].unit()
            if unit:
                start, end = unit.start, unit.end
            # A tag that began in there stays, because the file's structure refers to it.
            self.put(sid, start, end, b" ".join(
                self.bytes(sid)[a:b] for t, a, b in self.scene.tags
                if t == sid and start <= a and b <= end))

    # -- the result

    def plan(self, label: str) -> Plan:
        self.carry()
        self.take_out()
        if not self.pt.again.isdisjoint(self.edits):
            raise EditError(REPEATED)
        self._clear()
        self.doc.reaches_whole(self.page, self.edits)
        objects = edit.rewritten(self.doc, self.pt, self.edits)
        objects.update(self.objects)
        for holder, path, name, value in self.names:
            objects.update(self.doc._insert(holder, path, name, value, objects))
        out = Plan(label, objects, self.boxes, left=self.left)
        out.pages = tuple(sorted({k for sid in self.edits for k in self.doc.drawn_by.get(sid, ())}
                                 - {self.page}))
        for p in self.scene.pieces:
            if id(p) in self.gone:
                continue
            d = self.by.get(id(p), ZERO)
            if id(p) in self.shape:
                out.pieces.append((p.kind, *self.shape[id(p)], None, ()))
            elif d is GROW:
                out.pieces.append((p.kind, self._grown(p.full), self._grown(p.box), p.style, ()))
            else:
                out.pieces.append((p.kind, moved(p.full, d), moved(p.box, d), _filled(
                    p.style, self.colour.get(id(p))), self._ends_of(p) if d != ZERO else ()))
        out.pieces += self.fresh
        page = self.pt.box
        for line in self.pt.lines:
            if id(line) not in self.dropped:
                d = next((self.texts[o.stream, o.start] for o in line.ops
                          if (o.stream, o.start) in self.texts), ZERO)
                out.lines.append((line, d, False))
                some = letters(line, self.scene.outlines, d, page if d != ZERO or self.grown else ())
                out.letters += some if d != ZERO or self.grown else [(*t[:3], (), *t[4:]) for t in some]
        for line, d in self.stamped:
            out.lines.append((line, d, not self.redrawn))
            out.letters += letters(line, self.scene.outlines, d, page)
        out.trouble = self.trouble
        if why := self.fixed([line for line, d, _ in out.lines if d != ZERO]
                             + [line for line, _ in self.stamped]):
            raise EditError(why)
        gone = [line for line in self.pt.lines if id(line) in self.dropped]
        if not self.scene.through.isdisjoint(edit.emptied(self.pt, {
                id(it[1]) for op in ops_of(gone) for it in op.items})):
            raise EditError(THROUGH)
        if not objects and any(d is GROW or max(map(abs, d)) > 0.01
                               for d in (*self.texts.values(), *self.by.values())):
            raise EditError("This cannot be moved, because of the way it is stored.")
        return out

    def _clear(self):
        """Take out the spaces of empty lines and cells on which text comes to stand."""
        now = [(line, next((self.texts[o.stream, o.start] for o in line.ops if (o.stream, o.start) in self.texts), ZERO))
               for line in self.pt.lines if id(line) not in self.dropped] if self.pt.spaces() else []
        for line, d in [*(t for t in now if t[1] != ZERO), *self.stamped]:
            along = d[0] * math.cos(line.angle) + d[1] * math.sin(line.angle)
            up = d[1] * math.cos(line.angle) - d[0] * math.sin(line.angle)
            for sid, some in self.pt.without_spaces(line, (line.x0 + along, line.x1 + along), up).items():
                self.edits[sid] = [*self.edits.get(sid, ()), *(
                    e for e in some if (sid, e[0]) not in self.texts and edit.separate(self.edits, {sid: [e]}))]

    def _grown(self, box) -> tuple:
        cut, d, *_ = self.cut
        return box[0], box[1] + d if box[1] <= cut + 2 else box[1], box[2], box[3]


# ------------------------------------------------------------------- is it right?

CUT = "Something around it would cut it off there."
SHOWN = "More of it would be seen there than now, because nothing cuts it off."
BESIDE = "This text is stored together with the text beside it, so it cannot be moved alone."
_ON_WORDS = ("/Highlight", "/Underline", "/StrikeOut", "/Squiggly")
SAYS = (b"/ActualText", b"/Alt", b"/E")         # what a tag says in place of what it shows
SAID = "The file also holds this text for reading it aloud, and that copy is still in it."


class _Places:
    """Finds things by where they are, each of them once."""

    def __init__(self, things):
        self.by: dict = {}
        for thing in things:
            self.by.setdefault((thing[0], round(thing[1]), round(thing[2])), []).append(thing)

    def take(self, what, x, y, fits) -> bool:
        for a in (0, -1, 1):
            for b in (0, -1, 1):
                found = self.by.get((what, round(x) + a, round(y) + b))
                for k, thing in enumerate(found or ()):
                    if fits(thing):
                        del found[k]
                        return True
        return False


def _deep_in(box, clip) -> bool:
    """Whether something is far enough from the edges of a clip that is no box to be seen."""
    room = 0.15 * min(clip[2] - clip[0], clip[3] - clip[1])
    return clip[0] + room <= box[0] and clip[1] + room <= box[1] and box[2] <= clip[2] - room \
        and box[3] <= clip[3] - room


def _alike(a, b) -> bool:
    """Whether two letters look the same. The width of an outline can be written in other units."""
    return a[0] == b[0] and all(abs(v - w) <= 0.01 * max(abs(v), abs(w)) + 1e-3 for v, w in zip(a[1], b[1]))


def wrong(doc, page: int, plan: Plan) -> str:
    """Why the page is not as the plan meant it to be, or nothing."""
    pt, now = doc.page_text(page), scene(doc, page)
    if pt.problem or now.problem or now.full:
        return "The page could not be read any more."
    there = [t for line in pt.lines for t in letters(line, now.outlines)]
    if len(there) != len(plan.letters):
        return "Letters would be missing."
    spots = _Places(there)
    pg, cut, more = pt.box, [], []

    for t, x, y, area, look, rest in plan.letters:
        def here(o, x=x, y=y, area=area, look=look, rest=rest):
            if abs(o[1] - x) >= 0.25 or abs(o[2] - y) >= 0.25 or not _alike(o[4], look):
                return False
            c = o[3]
            if area and c and not (c[0] <= max(area[0], pg[0]) + 0.5
                                   and c[1] <= max(area[1], pg[1]) + 0.5
                                   and c[2] >= min(area[2], pg[2]) - 0.5
                                   and c[3] >= min(area[3], pg[3]) - 0.5):
                cut.append(o)
            if rest:
                now = meet(_limits(c, pg), rest[0])
                if now[0] < now[2] and now[1] < now[3] and _more(now, rest[1]):
                    more.append(o)
            return True
        if not spots.take(t, x, y, here):
            return "Text would look different, or stand in another place."
    if cut or more:
        return CUT if cut else SHOWN
    boxes = [(p.kind, p.full[0], p.full[1], p) for p in now.pieces]
    want = [w for w in plan.pieces if w[2][0] < pg[2] and w[2][2] > pg[0]
            and w[2][1] < pg[3] and w[2][3] > pg[1]]
    if len(boxes) != len(want):
        return "Something would be cut off or missing."
    spots = _Places(boxes)
    for kind, full, seen, style, ends in want:
        def fits(o, full=full, seen=seen, style=style, ends=ends):
            b = o[3].box
            if any(abs(b[k] - seen[k]) > 0.6 for k in ends):
                return False        # what cuts it off has to do so at the same place
            return style in (None, o[3].style) and all(abs(u - v) < 0.3 for u, v in zip(o[3].full, full)) and (
                b[0] <= max(seen[0], pg[0]) + 0.4 and b[1] <= max(seen[1], pg[1]) + 0.4
                and b[2] >= min(seen[2], pg[2]) - 0.4 and b[3] >= min(seen[3], pg[3]) - 0.4)
        if not spots.take(kind, full[0], full[1], fits):
            return CUT
    return ""


# ---------------------------------------------------------------------- the changes

def _things(work: Work, keys, lines) -> tuple[list, list]:
    """(things, lines of text) that are selected."""
    items = [item_at(work.doc, work.page, tuple(k)) for k in keys]
    at = [work.line(place, text) for place, text in lines]
    at = together([line.host or line for line in at], work.pt.lines) if at else []
    return items, at


def _names(items, chosen: int) -> str:
    """What to call a selection of so many things. Text can have brought others along."""
    return f"{chosen} things" if chosen != 1 else items[0].name.lower() if items else "text"


def _holds(area, r) -> bool:
    """Whether a link or another note lies on what moves, and not only across it."""
    x, y = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
    if not (area[0] <= x <= area[2] and area[1] <= y <= area[3]):
        return False
    room = min(12.0, max(4.0, 0.4 * (area[3] - area[1])))
    wide, high = (min(area[k + 2], r[k + 2]) - max(area[k], r[k]) for k in (0, 1))
    return area[0] - room <= r[0] and r[2] <= area[2] + room and area[1] - room <= r[1] \
        and r[3] <= area[3] + room or 2 * wide * high > (r[2] - r[0]) * (r[3] - r[1])


def _stays_on_page(work: Work, boxes, d):
    """Refuse to put something where nobody can see it, or pick it up again."""
    def seen(b):
        page = work.pt.box
        return b[0] <= page[2] and page[0] <= b[2] and b[1] <= page[3] and page[1] <= b[3]
    if any(seen(b) and not seen(moved(b, d)) for b in boxes):
        raise EditError("That would put it outside the page.")


def _notes(work: Work) -> list[tuple]:
    """(place in the list, annotation, its area) of the links, markings and fields of the page."""
    out = []
    try:
        for k, a in enumerate(work.doc.pdf.pages[work.page].obj.get("/Annots") or ()):
            try:
                r = [float(v) for v in a.Rect]
            except (AttributeError, TypeError, ValueError, KeyError):
                continue
            if len(r) == 4:
                out.append((k, a, (min(r[0], r[2]), min(r[1], r[3]), max(r[0], r[2]), max(r[1], r[3]))))
    except (TypeError, ValueError, pikepdf.PdfError):
        pass
    return out


def _parts(a) -> list | None:
    """The corners of each area of a marking or a link, one for each line of text that it is on."""
    try:
        q = [float(v) for v in a.get("/QuadPoints") or ()]
    except (AttributeError, TypeError, ValueError, KeyError):
        return None
    return [q[k:k + 8] for k in range(0, len(q) - 7, 8)]


def _area(part) -> tuple:
    return min(part[0::2]), min(part[1::2]), max(part[0::2]), max(part[1::2])


def move_notes(work: Work, far, again=None):
    """Take links, markings and form boxes along: far tells how far one goes, from its area.

    again: how far away the text below an area is drawn once more, or nothing. A marking that goes on
    below it covers the new text as well.
    """
    from .follow import _array
    for _, a, r in _notes(work):
        parts = _parts(a)
        if parts is None or not a.is_indirect or (num := a.objgen[0]) in work.unlisted:
            continue
        kept = work.kept.get(num, range(len(parts)))
        if len(parts) > 1:
            new = [(k, far(_area(parts[k])) or ZERO) for k in kept]
            own = [(k, d) for k in kept if again and (d := again(_area(parts[k])))]
            if own and any(d != ZERO for _, d in new):
                at = max(i for i, (k, _) in enumerate(new) if k == own[-1][0]) + 1
                new[at:at] = own
            if len(new) != len(parts) or len({d for _, d in new}) > 1:
                _divide(work, a, r, parts, new)
                continue
            d = new[0][1]
        else:
            d = far(r) or ZERO
        if d == ZERO:
            continue
        change = {b"/Rect": _array(moved(r, d))}
        if a.get("/QuadPoints"):
            change[b"/QuadPoints"] = _array([float(v) + d[k % 2] for k, v in enumerate(a.QuadPoints)])
        work.objects[num] = patch_dict(work.doc.body(num), change)
        work.boxes += [moved(r, ZERO), moved(r, d)]


def _divide(work: Work, a, r, parts: list, new: list):
    """Write a marking whose lines do not stay together. new: [(which part, how far it goes)]

    What it looks like is drawn as before, line by line, each where its text is now.
    """
    from .follow import _array
    num, old = a.objgen[0], [_area(p) for p in parts]
    now, was = around([moved(old[k], d) for k, d in new]), around(old)
    rect = tuple(v + n - w for v, n, w in zip(r, now, was))
    change = {b"/Rect": _array(rect), b"/QuadPoints": _array(
        [v + d[i % 2] for k, d in new for i, v in enumerate(parts[k])])}
    look = a.get("/AP", {}).get("/N")
    if isinstance(look, pikepdf.Stream) and look.is_indirect and "/BBox" in look:
        free = max(work.doc.next_number(), max(work.objects, default=0) + 1)
        x0, y0, x1, y1 = (float(v) for v in look.BBox)
        m = tuple(float(v) for v in look.get("/Matrix", (1, 0, 0, 1, 0, 0)))
        b = around([2 * apply(m, x, y) for x in (x0, x1) for y in (y0, y1)])
        sx, sy = ((r[k + 2] - r[k]) / (b[k + 2] - b[k]) if b[k + 2] > b[k] else 1.0 for k in (0, 1))
        place = b"%s cm /Old Do" % _array((sx, 0, 0, sy, r[0] - b[0] * sx, r[1] - b[1] * sy))[1:-1]
        draw = {}
        for k, d in new:
            (_, low, _, high), far = old[k], 0.3 * (old[k][3] - old[k][1])
            over = [o[1] for o in old if sum(o[1::2]) > low + high + 2 * far]
            under = [o[3] for o in old if sum(o[1::2]) < low + high - 2 * far]
            low = (low + max(under)) / 2 if under else r[1] - 5
            high = (high + min(over)) / 2 if over else r[3] + 5
            draw[b"q 1 0 0 1 %s cm %s re W n %s Q" % (_array(d)[1:-1], _array(
                (r[0] - 5, low, r[2] - r[0] + 10, high - low))[1:-1], place)] = True
        data = b"\n".join(draw)
        work.objects[free] = b"<</Type/XObject/Subtype/Form/BBox%s/Resources<</XObject<</Old %d 0 R>>>>" \
            b"/Length %d>>\nstream\n%s\nendstream" % (_array(rect), look.objgen[0], len(data), data)
        change[b"/AP"] = b"<</N %d 0 R>>" % free
    work.objects[num] = patch_dict(work.doc.body(num), change)
    work.boxes += [moved(r, ZERO), moved(rect, ZERO)]


def _links(work: Work, spots):
    """The same for things that move by themselves: spots are (area, distance)."""
    move_notes(work, lambda r: next((d for b, d in spots if _holds(b, r)), None))


def drop_notes(work: Work, goes, field: str = "", kinds=(*_ON_WORDS, "/Link", "/Widget"),
               comments: bool = False):
    """Take links and markings of deleted text out of the page's list.

    goes: whether one belongs to what is deleted, from its area. field: why a form field stops it.
    comments: leave a marking with a comment where it is, instead of refusing to lose it.
    """
    gone, boxes = {}, []
    for k, a, r in _notes(work):
        kind, parts = str(a.get("/Subtype")), _parts(a) or ()
        if kind not in kinds:
            continue
        stay = [i for i, p in enumerate(parts) if not goes(_area(p))] if len(parts) > 1 else ()
        if stay and len(stay) < len(parts) and a.is_indirect:
            work.kept[a.objgen[0]] = stay       # only some of its lines are deleted
        if stay or len(parts) < 2 and not goes(r):
            continue
        if kind == "/Widget":
            if field:
                raise EditError(field)
            continue
        if kind != "/Link" and str(a.get("/Contents", "")).strip():
            if comments:
                continue
            raise EditError("A comment stands on this text, and it would be lost with it.")
        gone[k] = a.objgen[0] if a.is_indirect else 0
        boxes.append(moved(r, ZERO))
    if not gone:
        return
    num, body = work.doc.pdf.pages[work.page].obj.objgen[0], b""
    for _ in range(9):
        body = work.objects.get(num) or work.doc.body(num)
        node = parse_value(body, 0)
        node = node if node.kind == "array" else node.get(b"/Annots") if node.kind == "dict" else node
        if node is None or node.kind != "ref":
            break
        num = node.value
    if node is None or node.kind != "array" or max(gone) >= len(node.value):
        return
    names = {n for n in gone.values() if n}
    for k, a, _ in _notes(work):        # the window that opens for a marking
        above = a.get("/Parent") if str(a.get("/Subtype")) == "/Popup" else None
        if above is not None and above.is_indirect and above.objgen[0] in names:
            gone[k] = a.objgen[0] if a.is_indirect else 0
    work.objects[num] = splice(body, [(n.start, n.end, b"") for k, n in enumerate(node.value) if k in gone])
    work.unlisted |= {n for n in gone.values() if n}
    work.boxes += boxes


def standing(work: Work, text: list, items: list) -> list:
    """What is drawn on lines of text and belongs to them, apart from these items: what underlines them,
    letters drawn as shapes."""
    taken, out = {id(i) for i in items}, []
    low = sorted(((i.box[1], n, i) for n, i in enumerate(work.scene.items) if i.kind != "picture"),
                 key=lambda t: t[:2]) if text else []
    for line in text:
        x0, y0, x1, y1 = line.bbox
        em, found = line.main.height, []
        for k in range(bisect_left(low, y0 - 0.45 * em, key=lambda t: t[0]), len(low)):
            bottom, n, item = low[k]
            if bottom > y1 + 0.2 * em:
                break
            if id(item) not in taken and item.box[3] <= y1 + 0.2 * em \
                    and item.box[0] >= x0 - 0.35 * em and item.box[2] <= x1 + 0.35 * em:
                taken.add(id(item))
                found.append((n, item))
        out += [item for _, item in sorted(found, key=lambda t: t[0])]
    return out


def move(doc, page: int, keys=(), lines=(), dx=0.0, dy=0.0, redraw=False) -> Plan:
    """redraw: text is drawn where nothing cuts it off, instead of where its instructions are."""
    work, d = Work(doc, page), (dx, dy)
    items, text = _things(work, keys, lines)
    n = len(items) + len(lines)
    items += standing(work, text, items)
    _stays_on_page(work, [*(i.box for i in items), *(ln.bbox for ln in text)], d)
    for item in items:
        work.move_item(item, d)
    if text and redraw:
        work.redrawn, part = True, doc.tagged(work, text)
        work.copy([], text, d, part)
        work.remove_lines(text, part)
        work.left = ""          # it is still there, only in another place
    elif text:
        work.move_lines(text, d)
    _links(work, [(b, d) for b in (*(i.box for i in items), *(ln.bbox for ln in text))])
    plan = work.plan(f"Move {_names([] if lines else items, n)}")
    plan.chosen = [(key_of(i)[0], *(round(v, 1) for v in moved(i.box, d))) for i in items]
    return plan


def copy(doc, page: int, keys=(), lines=(), dx=0.0, dy=0.0) -> Plan:
    work, d = Work(doc, page), (dx, dy)
    items, text = _things(work, keys, lines)
    n = len(items) + len(lines)
    items += standing(work, text, items)
    _stays_on_page(work, [*(i.box for i in items), *(ln.bbox for ln in text)], d)
    work.copy([p for item in items for p in item.pieces], text, d, doc.tagged(work, text))
    plan = work.plan(f"Copy {_names([] if lines else items, n)}")
    plan.chosen = [(key_of(i)[0], *(round(v, 1) for v in moved(i.box, d))) for i in items]
    return plan


def remove(doc, page: int, keys=(), lines=()) -> Plan:
    from . import pictures
    work = Work(doc, page)
    items, text = _things(work, keys, lines)
    n = len(items) + len(lines)
    items += standing(work, text, items)
    for item in items:
        work.remove_item(item)
    if text:
        work.remove_lines(text)
        areas = [ln.bbox for ln in text]
        drop_notes(work, lambda r: any(_holds(b, r) for b in areas), kinds=(*_ON_WORDS, "/Link"),
                   comments=True)
        move_notes(work, lambda r: None)
    pictures.forget(work, [p for item in items for p in item.pieces])
    return work.plan(f"Delete {_names([] if lines else items, n)}")


def resize(doc, page: int, key, box) -> Plan:
    """Give a thing another box. The thickness of a line stays as it is."""
    work = Work(doc, page)
    item, box = item_at(doc, page, tuple(key)), tuple(float(v) for v in box)
    old = item.box
    if min(box[2] - box[0], box[3] - box[1]) <= 0 or max(box[2] - box[0], box[3] - box[1]) < 1:
        raise EditError("That would leave nothing to see.")
    for p in item.pieces:
        if p.fixed:
            raise EditError(p.fixed)
        if item.kind == "line":
            a = 0 if item.flat else 1
            lo, hi = p.box[a], p.box[a + 2]
            lo = box[a] if lo <= old[a] + 0.8 else max(lo, box[a])
            hi = box[a + 2] if hi >= old[a + 2] - 0.8 else min(hi, box[a + 2])
            if hi - lo < 0.05:
                work.remove_piece(p)
                continue
            new = list(p.full)
            new[a], new[a + 2] = lo, hi
        else:
            sx, sy = ((box[k + 2] - box[k]) / max(old[k + 2] - old[k], 1e-6) for k in (0, 1))
            new = [box[k % 2] + (v - old[k % 2]) * (sx, sy)[k % 2] for k, v in enumerate(p.full)]
        _fit(work, p, tuple(new))
    plan = work.plan(f"Resize {item.name.lower()}")
    plan.chosen = [(item.kind, *(round(v, 1) for v in box))]
    return plan


def _fit(work: Work, p: Piece, new: tuple):
    """Give one piece another box. The thickness of a line, a frame and round corners stay."""
    half = p.width / 2 if p.path and not (p.kind == "line" and p.rect) else 0
    was, unit = p.full, p.unit()
    clips = [c for c in work._clips(unit) if not c.drawn] if unit else []
    if p.boxy and p.end - p.start < 12 * FEW and all(
            new[k + 2] - new[k] > 0.6 * (was[k + 2] - was[k]) for k in (0, 1)):
        mid = (was[0] + was[2]) / 2, (was[1] + was[3]) / 2

        def spread(q):
            return tuple(v + new[k + 2 * (v > mid[k])] - was[k + 2 * (v > mid[k])] for k, v in enumerate(q))
        for x in (p, *clips):
            work.edits.setdefault(x.stream, []).extend(work.redrawn_path(x, spread))
        work.boxes += [p.box, new]
        work.shape[id(p)] = new, new
        return
    if p.kind == "line" and not p.rect:         # a stroke has no height of its own
        a = 0 if was[2] - was[0] >= was[3] - was[1] else 1
        s = [1.0, 1.0]
        ends = was[a] + half, was[a + 2] - half
        s[a] = (new[a + 2] - new[a] - 2 * half) / max(ends[1] - ends[0], 1e-6)
        t = [new[0] - was[0], new[1] - was[1]]
        t[a] = new[a] + half - ends[0] * s[a]
    else:
        s = [(new[k + 2] - new[k] - 2 * half) / max(was[k + 2] - was[k] - 2 * half, 1e-6)
             for k in (0, 1)]
        t = [new[k] + half - (was[k] + half) * s[k] for k in (0, 1)]
    change = (s[0], 0.0, 0.0, s[1], *t)
    if p.width and clips and all(x.end - x.start < 12 * FEW for x in (p, *clips)):
        for x in (p, *clips):           # a matrix around it would make its line thicker
            work.edits.setdefault(x.stream, []).extend(work.redrawn_path(x, lambda q: apply(change, *q)))
    elif unit and (not p.path or work._clips(unit)):
        work._push(unit, change)
    else:
        work._place(p, change)
    work.boxes += [p.box, new]
    (a, b), (c, d) = apply(change, *p.box[:2]), apply(change, *p.box[2:])
    work.shape[id(p)] = new, (a, b, c, d) if p.box != p.full else new
