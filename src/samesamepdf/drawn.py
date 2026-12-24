"""Letters that are drawn as shapes, with the text itself invisible on top of them.

Programs without the bold version of a font make one up: they draw thickened letters as shapes
and put the real text on them, unseen, so that it can still be selected. An edit of the text has
to change the shapes too, or nothing happens on the page. Scanned pages also have invisible
text. What lies under it is a picture, so there an edit is refused.
"""
from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass, field
from itertools import chain

from .content import PAINT, Char, EditError, PageText, apply
from .rawpdf import number

_S = rb"[\x00\t\n\x0c\r ]"
_STEP = re.compile(rb"((?:[-+.\d]++" + _S + rb"++)*+)(re|[mlcvyh])(?=" + _S + rb"|$)" + _S + rb"*+")
MOST_BYTES = 8 << 20        # of paths on one page that are held against invisible text
REACH = 0.1                 # em; how far a thickened letter may reach out of the plain one
BOLD = 0.005                # em; reaching out more than this makes letters look bold
UNEVEN = 0.035              # em; how much that may differ from letter to letter
MOST_CELLS = 200_000        # that the letters of a page may take up, however large they are
MOST_COMPARED = 2_000_000   # letters held against parts of paths
CELL = 24.0
PICTURE = ("This text is invisible. If you see it on the page, that is a picture or a drawing of it, "
           "which cannot be edited here.")


@dataclass(eq=False)
class Piece:
    """One closed part of a path."""
    start: int
    end: int
    steps: list             # [(operator, numbers)]
    points: list            # on the page
    box: tuple              # around them
    letter: object = None   # the character that it belongs to


@dataclass(eq=False)
class Drawing:
    """A path that draws letters."""
    stream: int
    start: int
    end: int                # of the path
    painted: int            # end of the operator that paints it
    ctm: tuple
    pieces: list
    thick: tuple = ()       # em; how far letters reach out before, below, after and above
    letters: dict = field(default_factory=dict)     # character -> its pieces


# ---------------------------------------------------------- what is on the page

def drawings(doc, pt: PageText) -> dict:
    """{invisible character: [Drawing, ...]}. The list is empty if no path draws it."""
    if pt.drawn is not None:
        return pt.drawn
    out, places = {}, {}
    for line in pt.lines:
        if not any(op.unseen for op in line.ops):
            continue
        hidden = [c for c in line.chars if c.op and c.op.unseen and c.text.strip()
                  and all(t.op.unseen for t in c.copies)]
        out.update((c, []) for c in hidden)
        boxes = {c: box for c, *_, box in line.ink()} if hidden else {}
        for c in hidden:
            if c in boxes:
                places.setdefault(c.op.stream, []).append((c, boxes[c]))
    for sid, letters in places.items():
        cells, room = {}, MOST_CELLS
        for c, box in letters:
            pad = REACH * c.op.em
            if not all(abs(v) < 1e6 for v in (*box, pad)):
                continue
            xs, ys = (range(int((box[k] - pad) // CELL), int((box[k + 2] + pad) // CELL) + 1)
                      for k in (0, 1))
            room -= len(xs) * len(ys)
            if room < 0:
                break
            for x in xs:
                for y in ys:
                    cells.setdefault((x, y), []).append((c, box, pad))
        for drawing in _paths(doc, pt, sid, cells):
            if _belongs(drawing):
                for c in drawing.letters:
                    out[c].append(drawing)
    pt.drawn = out
    return out


def thickened(doc, pt: PageText) -> frozenset:
    """The invisible characters whose drawings look bold."""
    return frozenset(c for c, found in drawings(doc, pt).items()
                     if any(sum(d.thick) / 4 > BOLD for d in found))


def pictured(doc, pt: PageText) -> frozenset:
    """Numbers of the lines that are only invisible text on a picture, so no edit would show."""
    if pt.pictured is None:
        known = drawings(doc, pt)
        pt.pictured = frozenset(
            k for k, line in enumerate(pt.lines) if known
            and (seen := [c for c in line.chars if c.op and c.text.strip()])
            and all(known.get(c) == [] for c in seen))
    return pt.pictured


def _paths(doc, pt, sid, cells):
    """The paths of a stream of which every part lies on an invisible letter."""
    data, left, compared = pt.data(doc, sid), MOST_BYTES, [MOST_COMPARED]
    for at, end, ctm in sorted((at, end, ctm) for stream, at, end, ctm, *_
                               in chain(pt.drawings, pt.curves) if stream == sid):
        for paint in PAINT.finditer(data, at, end):
            a, at = at, paint.end()
            left -= at - a
            if left < 0:
                return
            first = _STEP.search(data, a, paint.start()) if paint[0] != b"n" else None
            pieces = first and _pieces(data, first.start(), paint.start(), ctm, cells, compared)
            if pieces:
                yield Drawing(sid, first.start(), pieces[-1].end, paint.end(), ctm, pieces)


def _pieces(data, pos, end, ctm, cells, left) -> list | None:
    """The parts of a path, or None if it draws anything but letters."""
    out: list = []
    while pos < end:
        step = _STEP.match(data, pos, end)
        if not step:
            return None         # it also sets a clip, for example
        op, numbers = step[2], [number(n) for n in step[1].replace(b"\0", b" ").split()]
        if op in (b"m", b"re"):
            if out and not _owned(out[-1], ctm, cells, left):
                return None
            out.append(Piece(pos, 0, [], [], ()))
        if not out:
            return None
        out[-1].steps.append((op, numbers))
        out[-1].end = step.end(2)
        pos = step.end()
    return out if out and _owned(out[-1], ctm, cells, left) else None


def _owned(piece: Piece, ctm, cells, left) -> bool:
    """Find the letter that a part of a path lies on.

    left: [how many letters may still be compared]
    """
    points = piece.points
    for op, n in piece.steps:
        if op == b"re":
            n = [n[0], n[1], n[0] + n[2], n[1] + n[3]] if len(n) == 4 else []
            points += [apply(ctm, n[0], n[3]), apply(ctm, n[2], n[1])] if n else []
        points += [apply(ctm, x, y) for x, y in zip(n[::2], n[1::2])]
    if not points:
        return False
    xs, ys = zip(*points)
    x0, y0, x1, y1 = piece.box = min(xs), min(ys), max(xs), max(ys)
    mid = (x0 + x1) / 2, (y0 + y1) / 2
    if not all(abs(v) < 1e7 for v in mid):
        return False
    best, near = None, cells.get((int(mid[0] // CELL), int(mid[1] // CELL)), ())
    left[0] -= len(near)
    if left[0] < 0:
        return False
    for c, b, pad in near:
        if b[0] - pad <= x0 and x1 <= b[2] + pad and b[1] - pad <= y0 and y1 <= b[3] + pad:
            off = abs(mid[0] - (b[0] + b[2]) / 2) + abs(mid[1] - (b[1] + b[3]) / 2)
            if best is None or off < best:
                best, piece.letter = off, c
    return best is not None


def _origin(c) -> tuple[float, float]:
    """Where on the page a letter starts."""
    cos, sin = math.cos(c.op.angle), math.sin(c.op.angle)
    return c.x0 * cos - c.op.base * sin, c.x0 * sin + c.op.base * cos


def _belongs(drawing: Drawing) -> bool:
    """Whether a path draws exactly the letters it lies on, all thickened alike.

    They are compared the way the font draws them, upright and at size 1. On the page a letter
    can lean, and then the box around it does not say how wide it is.
    """
    for p in drawing.pieces:
        drawing.letters.setdefault(p.letter, []).append(p)
    out = []
    for c, pieces in drawing.letters.items():
        op, (x, y) = c.op, _origin(c)
        box = op.font.looks([c.code])[c.code][1]
        a, b, u, v = op.matrix[:4]
        det = (a * v - b * u) * op.size
        if not det or not op.th:
            return False
        xs, ys = zip(*(((px - x) * v - (py - y) * u, (py - y) * a - (px - x) * b)
                       for p in pieces for px, py in p.points))
        xs, ys = sorted(n / det for n in (min(xs), max(xs))), sorted(
            n / det for n in (min(ys), max(ys)))
        left, right = sorted(n / 1000 * op.th for n in (box[0], box[2]))
        out.append((left - xs[0], box[1] / 1000 - ys[0], xs[1] - right, ys[1] - box[3] / 1000))
    drawing.thick = tuple(statistics.median(side) for side in zip(*out))
    return -0.02 < min(drawing.thick) and all(
        abs(v - usual) <= UNEVEN for sides in out for v, usual in zip(sides, drawing.thick))


# ------------------------------------------------------------------ changing it

def along(doc, pt: PageText, edits: list) -> tuple[dict, list]:
    """(replacements by stream, areas that may look different) for the shapes under the text."""
    known = drawings(doc, pt)
    if not known:
        return {}, []
    places, gone, fresh = {}, set(), []
    for m in edits:
        gone.update(m.gone)
        fresh += [(n, m, i, j) for n, i, j in m.fresh if n.pen.unseen and not n.space]
    for m in edits:
        places.update(m.places)
    changed: dict = {}          # drawing -> (shifts of letters, new parts)
    boxes = []

    def change(c):
        if not known[c]:
            raise EditError(PICTURE)
        for d in known[c]:
            yield d, changed.setdefault(d, ({}, []))

    for c in (c for c in {**places, **dict.fromkeys(gone)} if c in known):
        step = None
        if c in places:
            x, _, up = places[c]
            cos, sin = math.cos(c.op.angle), math.sin(c.op.angle)
            x -= c.x0
            step = x * cos - up * sin, x * sin + up * cos
        for d, (shifts, _) in change(c):
            shifts[c] = step
            for p in d.letters[c]:
                boxes.append(p.box)
                if step:
                    boxes.append(_moved(p.box, step))
    for n, m, i, j in fresh:
        if n.was is not None and n.was in known and n.was.op.font is n.pen.font:
            continue            # its own shape has moved
        like = _like(n, m.line.chars, i, j, known)
        if like is None:
            raise EditError(PICTURE)
        for d, (_, new) in change(like):
            part, box = _new_letter(n, like, d, known)
            new.append(part)
            boxes.append(box)
    pieces: dict = {}
    for d, (shifts, new) in changed.items():
        data = pt.data(doc, d.stream)
        parts = [_shifted(data, p, d, shifts[p.letter]) if shifts.get(p.letter)
                 else data[p.start:p.end] for p in d.pieces
                 if p.letter not in shifts or shifts[p.letter]] + new
        pieces.setdefault(d.stream, []).append(
            (d.start, d.end, b"\n".join(parts)) if parts else (d.start, d.painted, b""))
    return pieces, [(b[0] - 1, b[1] - 1, b[2] + 1, b[3] + 1) for b in boxes]


def _moved(box, step):
    return box[0] + step[0], box[1] + step[1], box[2] + step[0], box[3] + step[1]


def _like(n, chars, i, j, known):
    """The invisible letter that a new one stands for or next to."""
    near = [*chars[i:j], *reversed(chars[:i]), *chars[j:]]
    return next((c for c in near if c in known and c.op.font is n.pen.font), None)


def _inverse(ctm, x, y):
    """A distance on the page as the path measures it."""
    a, b, c, d = ctm[:4]
    det = a * d - b * c
    return (x * d - y * c) / det, (y * a - x * b) / det


def _say(numbers, ctm) -> bytes:
    scale = max(math.hypot(*ctm[:2]), math.hypot(*ctm[2:4]))
    places = min(max(math.ceil(math.log10(scale)) + 4, 2), 9)
    return b" ".join((b"%.*f" % (places, v)).rstrip(b"0").rstrip(b".") for v in numbers)


def _step(op, numbers, dx, dy):
    """The numbers of a path operator after a shift. A rectangle keeps its width and height."""
    return [v + (dy if k % 2 else dx) if op != b"re" or k < 2 else v
            for k, v in enumerate(numbers)]


def _shifted(data, piece: Piece, d: Drawing, step) -> bytes:
    if max(map(abs, step)) < 1e-6:
        return data[piece.start:piece.end]
    by = _inverse(d.ctm, *step)
    return b"\n".join(b" ".join(filter(None, (_say(_step(op, n, *by), d.ctm), op)))
                      for op, n in piece.steps)


def _new_letter(n, like, d: Drawing, known) -> tuple[bytes, tuple]:
    """(path, area) of a new letter in the drawing d, thickened like the letter like."""
    op, m = n.pen, n.pen.matrix
    x, y = _origin(Char(n.text, n.target, n.target, op))
    form = _form(op)
    for c, own in known.items():    # the same letter is best copied from where it is drawn
        if c.code != n.code or c.op.font is not op.font or max(
                abs(a - b) for a, b in zip(_form(c.op), form)) > 0.002 * op.em:
            continue
        for e in own:
            if e.ctm[:4] == d.ctm[:4] and max(
                    abs(a - b) for a, b in zip(e.thick, d.thick)) < 0.004:
                x0, y0 = _origin(c)
                step = x - x0, y - y0
                away = e.ctm[4] - d.ctm[4], e.ctm[5] - d.ctm[5]
                by = _inverse(d.ctm, step[0] + away[0], step[1] + away[1])
                boxes = [_moved(p.box, step) for p in e.letters[c]]
                return b"\n".join(
                    b" ".join(filter(None, (_say(_step(op, v, *by), d.ctm), op)))
                    for p in e.letters[c] for op, v in p.steps), _around(boxes)
    outline = op.font.drawing(n.code)
    if outline is None:
        raise EditError(f"The letters here are drawn as shapes, and there is no “{n.text}” among "
                        "them to copy.", n.text)
    left, below, right, above = d.thick
    grow, dx, dy = sum(d.thick) / 4 * op.em, (right - left) / 2, (above - below) / 2
    shapes = [[(kind, [(x + (m[0] * (op.th * a + dx) + m[2] * (b + dy)) * op.size,
                        y + (m[1] * (op.th * a + dx) + m[3] * (b + dy)) * op.size)
                       for a, b in points])
               for kind, points in contour] for contour in outline]
    out, boxes = [], []
    for contour in _thickened(shapes, grow):
        points = [p for _, ps in contour for p in ps]
        xs, ys = zip(*points)
        boxes.append((min(xs), min(ys), max(xs), max(ys)))
        for kind, ps in contour:
            inside = [v for px, py in ps
                      for v in _inverse(d.ctm, px - d.ctm[4], py - d.ctm[5])]
            out.append(_say(inside, d.ctm) + b" " + kind)
        out.append(b"h")
    return b"\n".join(out), _around(boxes) if boxes else (x, y, x, y)


def _form(op) -> list:
    """Size, slant and direction of what an operator draws."""
    return [v * op.size * th for v, th in zip(op.matrix, (op.th, op.th, 1, 1))]


def _around(boxes) -> tuple:
    a, b, c, d = zip(*boxes)
    return min(a), min(b), max(c), max(d)


def _thickened(shapes: list, by: float) -> list:
    """Outlines with every point moved outward, so that strokes get thicker by twice as much."""
    if by <= 0:
        return shapes
    area = sum(a[0] * b[1] - b[0] * a[1] for contour in shapes
               for ring in ([p for _, ps in contour for p in ps],)
               for a, b in zip(ring, [*ring[1:], ring[0]]))
    side = -1 if area < 0 else 1        # which way round the outside goes
    out = []
    for contour in shapes:
        ring = [p for _, ps in contour for p in ps]
        spots = [p for k, p in enumerate(ring) if not k or math.dist(p, ring[k - 1]) > 1e-6]
        while len(spots) > 1 and math.dist(spots[0], spots[-1]) <= 1e-6:
            spots.pop()
        to = {}
        for k, p in enumerate(spots):
            a, b = spots[k - 1], spots[(k + 1) % len(spots)]
            u, v = (((q[0] - o[0]) / (math.dist(o, q) or 1), (q[1] - o[1]) / (math.dist(o, q) or 1))
                    for o, q in ((a, p), (p, b)))
            nx, ny = side * (u[1] + v[1]), -side * (u[0] + v[0])
            turn = 1 + u[0] * v[0] + u[1] * v[1]
            far = by / max(turn, 0.125)         # a sharp corner does not grow into a spike
            to[p] = p[0] + nx * far, p[1] + ny * far
        near = dict(to)

        def now(p, near=near, to=to):
            return near[p] if p in near else to[min(to, key=lambda q: math.dist(p, q))]
        out.append([(kind, [now(p) for p in ps]) for kind, ps in contour])
    return out
