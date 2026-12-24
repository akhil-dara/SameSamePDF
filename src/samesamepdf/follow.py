"""Takes underlines, highlights, fraction bars and links along with the words they belong to.

A PDF draws a line under a word, or makes it clickable, without saying that the two belong
together. When words move, whatever stands on them has to be found by its place and moved too.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from itertools import islice

import pikepdf

from .content import _CLIPS, _SPOTS, PAINT, EditError, Line, PageText, apply, fill_after, meet
from .rawpdf import number, patch_dict

_S = rb"[\x00\t\n\x0c\r ]"
_N = rb"([-+]?+(?:\d++(?:\.\d*+)?+|\.\d++))" + _S + rb"++"
_RECT = re.compile(rb"(?<![^\x00\t\n\x0c\r ])" + 4 * _N + rb"re(?![^\x00\t\n\x0c\r ])")
_STROKE = re.compile(rb"(?<![^\x00\t\n\x0c\r ])" + 2 * _N + rb"m" + _S + rb"++" + 2 * _N
                     + rb"l(?![^\x00\t\n\x0c\r ])")
MOST_SHAPES = 50_000        # of one page that are looked at; the rest stay where they are
LONGEST_BOX = 700           # bytes of a path that is a box, with round corners and all
MOST_COMPARED = 500_000     # letters that all of them are held against, while somebody types
_PATH = re.compile(rb"(?<![^\x00\t\n\x0c\r ])(?:re|[mlcvy])(?![^\x00\t\n\x0c\r ])")
MARKUP = {"/Link": "link", "/Highlight": "highlight", "/Underline": "underline",
          "/StrikeOut": "strikethrough", "/Squiggly": "underline"}


@dataclass(eq=False)
class Moved:
    """What an edit did to the characters of one line of the page."""
    line: Line
    places: dict = field(default_factory=dict)  # character -> (start, end, distance moved up)
    gone: dict = field(default_factory=dict)    # character -> (start, end) of what replaced it
    grew: list = field(default_factory=list)    # (character before, after, start, end, text)
    fresh: list = field(default_factory=list)   # (new letter, start, end of what it replaced)


@dataclass(eq=False)
class Shape:
    """A rectangle or a straight line on the page, with its operands in the page content."""
    stream: int
    operands: tuple     # spans of its four numbers
    rect: bool          # the last two are a width and a height, not a second point
    drop: tuple         # what to leave out when it goes
    ctm: tuple
    points: tuple       # two opposite corners, or both ends, before the page's transformation


@dataclass(eq=False)
class Area:
    """A link or a marking that a reader put on the text."""
    number: int         # of its object; 0 if it has none of its own
    kind: str
    rect: tuple
    quads: list         # [(x, y), ...] four corners for each piece


# ---------------------------------------------------------- what is on the page

def _shapes(doc, pt: PageText) -> list[Shape]:
    if pt.shapes is None:
        pt.shapes, data = [], {}
        for sid, start, end, ctm, *_ in pt.drawings:
            if sid not in data:
                data[sid] = pt.data(doc, sid)
            pt.shapes += islice(_shapes_in(data[sid], sid, start, end, ctm),
                                MOST_SHAPES - len(pt.shapes))
    return pt.shapes


def _shapes_in(data, sid, start, end, ctm):
    at = start
    for paint in PAINT.finditer(data, start, end):
        a, b, at = at, paint.start(), paint.end()
        found, rect = (), True
        if paint[0][:1] in b"fFbB":
            found = list(islice(_RECT.finditer(data, a, b), MOST_SHAPES + 1))
        elif paint[0][:1] in b"sS":
            found, rect = list(islice(_STROKE.finditer(data, a, b), 2)), False
        alone = len(found) == 1 and sum(
            1 for _ in islice(_PATH.finditer(data, a, b), 3)) == (1 if rect else 2)
        if not found or not rect and not alone:
            continue
        for m in found:
            x, y, u, v = (number(m[k]) for k in range(1, 5))
            yield Shape(sid, tuple(m.span(k) for k in range(1, 5)), rect,
                        (m.start(), paint.end() if alone else m.end()), ctm,
                        ((x, y), (x + u, y + v) if rect else (u, v)))


def filled(doc, pt: PageText) -> list[tuple]:
    """(four corners on the page, colour, opacity, resources of its name) of the boxes that are
    filled, in the order they are drawn."""
    out, data = [], {}
    for sid, start, end, ctm, fill, clip, alpha, res in pt.drawings:
        if sid not in data:
            data[sid] = pt.data(doc, sid)
        text, at, seen, upright = data[sid], start, start, not (ctm[1] or ctm[2]) or not (ctm[0] or ctm[3])
        for paint in PAINT.finditer(text, start, end):
            a, b, at = at, paint.start(), paint.end()
            fills, cuts = paint[0][:1] in b"fFbB", _CLIPS.search(text, a, b)
            if not fills and not cuts:
                continue
            if fills:
                fill, seen = fill_after(fill, text, seen, b), b
            areas = []
            for x0, y0, x1, y1 in _boxes_in(text, a, b):
                corners = [apply(ctm, *p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
                if upright:
                    xs, ys = zip(*corners)
                    x0, y0, x1, y1 = box = meet(clip, (min(xs), min(ys), max(xs), max(ys)))
                    areas.append(box)
                    corners = (x0, y0), (x1, y0), (x1, y1), (x0, y1)
                    if x0 >= x1 or y0 >= y1:
                        continue
                if fills and fill and alpha > 0.01:
                    out.append((corners, fill, alpha, res))
                    if len(out) == MOST_SHAPES:
                        return out
            if cuts and len(areas) == 1:
                clip = areas[0]
    return out


def _boxes_in(data, start, end):
    """(left, bottom, right, top) of the boxes in a path. They can have round corners."""
    if data.find(b"re", start, end) >= 0:
        for m in _RECT.finditer(data, start, end):
            x, y, w, h = (number(m[k]) for k in range(1, 5))
            yield min(x, x + w), min(y, y + h), max(x, x + w), max(y, y + h)
        return
    if end - start > LONGEST_BOX:
        return
    spots, straight = [], 0
    for m in (*_SPOTS.finditer(data, start, end), None):
        if (m is None or m[2] == b"m") and straight > 1:
            xs, ys = zip(*spots)
            yield min(xs), min(ys), max(xs), max(ys)
        if m is None:
            return
        v = [number(n) for n in m[1].replace(b"\0", b" ").split()]
        if m[2] == b"m":
            spots, straight = [], 0
        elif m[2] == b"l" and spots:
            x, y = abs(v[-2] - spots[-1][0]), abs(v[-1] - spots[-1][1])
            straight += 1 if min(x, y) <= 0.01 + 0.001 * max(x, y) else -100     # no box has slanted sides
        spots.append((v[-2], v[-1]) if len(v) > 1 else (0.0, 0.0))


def _areas(doc, pt: PageText) -> list[Area]:
    if pt.areas is None:
        pt.areas = []
        try:
            notes = list(doc.pdf.pages[pt.number].obj.get("/Annots") or ())
        except (TypeError, ValueError, pikepdf.PdfError):
            notes = []
        for a in notes:
            try:
                kind = MARKUP.get(str(a.get("/Subtype")))
                rect = tuple(float(v) for v in a.Rect) if kind else ()
                q = [float(v) for v in a.get("/QuadPoints") or ()] if kind else []
            except (AttributeError, TypeError, ValueError, KeyError):
                continue
            if len(rect) == 4:
                quads = [list(zip(q[k:k + 8:2], q[k + 1:k + 8:2])) for k in range(0, len(q) - 7, 8)]
                pt.areas.append(Area(a.objgen[0] if a.is_indirect else 0, kind, rect, quads))
    return pt.areas


# ------------------------------------------------------------ what stands on what

class _Axes:
    """Positions along a line of text and up from it."""

    def __init__(self, angle: float):
        self.c, self.s = math.cos(angle), math.sin(angle)

    def of(self, x, y):
        return x * self.c + y * self.s, y * self.c - x * self.s

    def step(self, along, up):
        return along * self.c - up * self.s, along * self.s + up * self.c


def _span(axes, points) -> tuple[float, float, float, float]:
    along, up = zip(*(axes.of(*p) for p in points))
    return min(along), max(along), min(up), max(up)


def _letters(line: Line) -> list:
    """Everything the line draws, with the exponents and indices that stand in it."""
    small = [c for _, run in line.marks for c in run]
    return sorted((c for c in (*line.chars, *small) if c.op and c.text), key=lambda c: c.x0)


def _covered(line: Line, letters: list, span: tuple, drawn: bool, left: list) -> list:
    """The letters that a drawing or an area stands on, if it belongs to them.

    left: [how many letters may still be compared]. After that everything stays where it is.
    """
    a, b, low, high = span
    size, em, thick, mid = line.main.height, line.main.em, high - low, (low + high) / 2 - line.base
    if not drawn:
        if thick > 2.4 * size or not -0.3 * size < mid < size:
            return []
    elif thick <= 0.14 * size:
        if not -0.45 * size < mid < 0.6 * size:
            return []
    elif not (0.6 * size < thick < 1.9 * size and low < line.base + 0.05 * size
              and high > line.base + 0.45 * size):
        return []
    left[0] -= len(letters)
    if left[0] < 0:
        return []
    inside = [c for c in letters if a <= (c.x0 + c.x1) / 2 <= b]
    # The border of a table cell or a rule across the page does not end where a word does.
    if drawn and inside and not (min(abs(a - c.x0) for c in letters) < 0.3 * em
                                 and min(abs(b - c.x1) for c in letters) < 0.3 * em):
        return []
    return inside


def _new_ends(inside: list, span: tuple, moved: Moved) -> tuple | None:
    """(start, end, distance moved up) of what stands on these letters, None if they are gone."""
    a, b = span[0] - inside[0].x0, span[1] - inside[-1].x1      # how far it reaches past them

    def now(c):
        if c in moved.places:
            return moved.places[c]
        if c in moved.gone:
            return (*moved.gone[c], 0.0) if moved.gone[c] else None
        return c.x0, c.x1, 0.0
    seen = [c for c in inside if c.text.strip()] or inside
    stay = [p for p in map(now, inside) if p]
    if not any(map(now, seen)):
        return None
    # A space that is left over at an end is no reason to reach further than the words.
    left, right = ([p for p in map(now, seen if edge is one else inside) if p] or stay
                   for edge, one in ((inside[0], seen[0]), (inside[-1], seen[-1])))
    ups = {round(p[2], 1) for c in inside if c.text.strip() and (p := now(c))}
    if len(ups) > 1:
        raise EditError(f"Only a part of “{''.join(c.text for c in inside).strip()[:40]}”, which is "
                        "underlined or a link, would move to the next line. Shorten the text or "
                        "edit the lines one by one.")
    start, end = left[0][0] + a, right[-1][1] + b
    for before, after, x0, x1, text in moved.grew:
        # Letters typed right behind or in front of a word belong to it.
        if before in (seen[-1], inside[-1]) and text[:1].strip() and after not in inside:
            end = max(end, x1 + b)
        elif after is inside[0] and text[-1:].strip() and (
                before is None or not before.text.strip()):
            start = min(start, x0 + a)
    return start, end, left[0][2]


# ----------------------------------------------------------------- moving it

def along(doc, pt: PageText, edits: list[Moved]) -> tuple[dict, dict, list, list]:
    """(replacements by stream, changed objects, areas that may look different, notes)."""
    pieces, objects, boxes, notes = {}, {}, [], []
    edits = [m for m in edits if m.places or m.gone or m.grew]
    if not edits:
        return pieces, objects, boxes, notes
    every = Moved(edits[0].line)
    for m in edits:
        every.gone.update(m.gone)
        every.grew += m.grew
    for m in edits:
        every.places.update(m.places)
    lines = [(m.line, _Axes(m.line.angle), _letters(m.line)) for m in edits]
    left = [MOST_COMPARED]

    def new(points, drawn):
        """(axes, old span, new ends or None) when it stands on a line that changed."""
        best = None
        for line, axes, letters in lines:
            span = _span(axes, points)
            inside = _covered(line, letters, span, drawn, left)
            off = abs((span[2] + span[3]) / 2 - line.base)
            if inside and (best is None or off < best[0]):
                best = off, axes, span, inside
        if best is None:
            return None
        _, axes, span, inside = best
        ends = _new_ends(inside, span, every)
        if ends and max(abs(ends[0] - span[0]), abs(ends[1] - span[1]), abs(ends[2])) < 0.002:
            return None
        return axes, span, ends

    for shape in _shapes(doc, pt):
        old = [apply(shape.ctm, *p) for p in shape.points]
        found = new(old, True)
        if not found:
            continue
        axes, span, ends = found
        if ends is None:
            pieces.setdefault(shape.stream, []).append((*shape.drop, b""))
            boxes.append(_box(old))
            continue
        after = [_carry(axes, span, ends, p) for p in old]
        change = _operands(pt.data(doc, shape.stream), shape, old, after)
        if change is None:
            notes.append("A line drawn under or over this text stays where it was.")
            continue
        pieces.setdefault(shape.stream, []).extend(change)
        boxes.append(_box([*old, *after]))

    for area in _areas(doc, pt):
        x0, y0, x1, y1 = area.rect
        parts = area.quads or [[(x0, y0), (x1, y0), (x0, y1), (x1, y1)]]
        found = [new(p, False) for p in parts]
        if not any(found):
            continue
        if not area.number:
            notes.append(f"A {area.kind} on this line is stored in a way that cannot be moved, so "
                         "it stays where it was.")
            continue
        after = [p if f is None else [
            _carry(f[0], f[1], f[2] or (f[1][0], f[1][0], 0.0), q) for q in p]
            for p, f in zip(parts, found)]
        was, now = _box(sum(parts, []), 0), _box(sum(after, []), 0)
        rect = [v + n - w for v, n, w in zip(
            (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), now, was)]
        change = {b"/Rect": _array(rect)}
        if area.quads:
            change[b"/QuadPoints"] = _array([v for p in after for q in p for v in q])
        objects[area.number] = patch_dict(doc.body(area.number), change)
        boxes += [_box([(x0, y0), (x1, y1)]), _box([rect[:2], rect[2:]])]
    if left[0] < 0:
        notes.append("This line has too many drawings to look at all of them, so an underline, "
                     "highlight or link may have stayed where it was.")
    return pieces, objects, boxes, notes


def _carry(axes, span, ends, point) -> tuple[float, float]:
    """Where a point goes: with the end of the old span that it is closer to."""
    at, _ = axes.of(*point)
    by = ends[0] - span[0] if at - span[0] <= span[1] - at else ends[1] - span[1]
    dx, dy = axes.step(by, ends[2])
    return point[0] + dx, point[1] + dy


def _box(points, pad=1.5) -> tuple:
    xs, ys = zip(*points)
    return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad


def _array(values) -> bytes:
    return b"[" + b" ".join(b"%g" % round(v, 3) if abs(v) < 1000 else b"%.3f" % v
                            for v in values) + b"]"


def _operands(data: bytes, shape: Shape, old: list, new: list) -> list | None:
    """New numbers for a shape, or None if it stands at an angle that they cannot express."""
    a, b, c, d = shape.ctm[:4]
    det = a * d - b * c
    if not det:
        return None
    steps = [((q[0] - p[0]) * d - (q[1] - p[1]) * c, (q[1] - p[1]) * a - (q[0] - p[0]) * b)
             for p, q in zip(old, new)]
    (x0, y0), (x1, y1) = ((x / det, y / det) for x, y in steps)
    by = [x0, y0, x1 - x0, y1 - y0] if shape.rect else [x0, y0, x1, y1]
    scale = max(math.hypot(a, b), math.hypot(c, d))
    if shape.rect and min(abs(by[2]), abs(by[3])) * scale > 0.01:
        return None
    out = []
    for (s, e), step in zip(shape.operands, by):
        if abs(step) * scale > 1e-4:
            raw = data[s:e]
            places = max(len(raw.partition(b".")[2]), 2, math.ceil(math.log10(scale / 0.01)))
            out.append((s, e, b"%.*f" % (min(places, 8), number(raw) + step)))
    return out
