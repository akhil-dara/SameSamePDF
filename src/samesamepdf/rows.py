"""Adds and removes rows: of tables with or without borders, and of plain lists and paragraphs.

A page has no rows, only text and lines at certain heights. A row is what stands between two flat
lines, or on one baseline. To add one, everything below it in the same column moves down, long
borders and frames grow, and the row is drawn again in the space. Headers, footers and other
columns stay. If the page has no room for that, nothing is changed.
"""
from __future__ import annotations

import math
import re
import statistics
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field
from heapq import heappop, heappush
from typing import NamedTuple

import numpy as np

from . import arrange, edit, objects, pictures, spacing, tags
from .arrange import GROW, Plan, Work, around
from .content import EditError
from .objects import NAMES
from .spacing import MOST_APART

EDGE = 18.0         # points that stay free at the end of a page without a footer
TALL = 260.0        # a row that is higher than this is none
MOST_IN_CELL = 5    # lines of text under each other
MOST_BESIDE = 9     # heights of text that are looked at above and below a row
MOST_IN_ROW = 400   # lines of text in and below a row that are compared with those of the next one
UNEVEN = "The colours of the rows could not be kept alternating here."
MOST_LABELS = 2000  # boxes on a page. More of them are a drawing, and in no rows
_MARKS = "•●○◦▪■□▫‣⁃∙·–—➢➤✓✔☐☑*-"
_BULLET = re.compile(r"\s*(?:[•●○◦▪■□▫‣⁃∙·–—➢➤✓✔☐☑*-]|\(?(?:\d{1,3}|[A-Za-z]|[ivxIVX]{1,5})[.)])(?:\s|$)")
_PAGE = re.compile(r"\W{0,3}(?:\w{1,6}\.? )?(?:\d{1,4}|[ivxlc]{1,7})(?: ?(?:/|\w{1,4}) ?\d{1,4})?\W{0,3}")


@dataclass(eq=False)
class Row:
    """A row on the page, from its upper to its lower limit."""
    top: float
    bottom: float
    left: float
    right: float
    pitch: float                # how far the next row is
    pieces: list = field(default_factory=list)      # drawn things that belong to it alone
    lines: list = field(default_factory=list)
    ruled: bool = False         # limits are lines on the page
    turned: list = field(default_factory=list)      # words in it that run up or down the page
    first: float = 0            # flat lines between these two heights belong to it
    last: float = 0

    @property
    def cut(self) -> float:
        return self.bottom


def _seen(line) -> tuple:
    """The area of a line's letters."""
    return around(edit.changed_area(line))


def _middle(line) -> float:
    return line.base + 0.25 * line.main.height


def _boxlike(p) -> bool:
    """Whether a drawn thing is a box, with corners of any form."""
    return p.kind == "box" or p.boxy


def _flats(work: Work) -> list[tuple]:
    """(height, left, right, thickness) of flat lines and of the edges of boxes."""
    out, labels = [], work.scene.labels
    for p in work.scene.pieces:
        x0, y0, x1, y1 = p.box
        if id(p) in labels:
            continue
        if p.kind == "line" and x1 - x0 >= y1 - y0:
            out.append(((y0 + y1) / 2, x0, x1, y1 - y0))
        elif _boxlike(p) and x1 - x0 > 8 and y1 - y0 > 6:
            w = p.width             # the line is drawn on the edge, half of it on each side
            out += [(y0 + w / 2, x0, x1, w), (y1 - w / 2, x0, x1, w)]
    return out


def _spans(work: Work) -> list[tuple]:
    """Flat lines at one height put together: (height, left, right, thickness)."""
    scene = work.scene
    if scene.spans is None:
        found = _joined(_flats(work))
        if labels := _labels(work, found):
            scene.labels = labels
            found = _joined(_flats(work))
        words = _under_words(work, found)
        scene.spans = [s for s in found if s not in words]
    return scene.spans


def _joined(flats: list[tuple]) -> list[tuple]:
    """What is flat at about one height as one line. Its height is that of the thickest part, which is seen."""
    # Those near the height that is looked at do not touch each other, so they are in order.
    near, lefts, waiting, done = [], [], [], []
    for y, a, b, t in sorted(flats):
        while waiting and waiting[0][0] <= y - 1.2:
            s = heappop(waiting)[2]
            if s[4]:
                k = bisect_left(lefts, s[1])
                del near[k], lefts[k]
        i = max(0, bisect_left(lefts, a - 4) - 1)
        i += i < len(near) and near[i][2] < a - 4
        k = max(i, bisect_right(lefts, b + 4))
        both = near[i:k]
        thick, shown = max((t, -y), *((s[3], -s[5]) for s in both), (0, -y))
        one = [min([y, *(s[0] for s in both)]), min([a, *(s[1] for s in both)]),
               max([b, *(s[2] for s in both)]), thick, True, -shown]
        for s in both:
            s[4] = False        # it is a part of the new one
        near[i:k], lefts[i:k] = [one], [one[1]]
        heappush(waiting, (one[0], len(done), one))
        done.append(one)
    return sorted((s[5], *s[1:4]) for s in done if s[4] and s[2] - s[1] > 12)


def _outlines(pieces: list) -> list[tuple]:
    """Boxes of which only the outline is drawn, as four lines."""
    flat, up, out = {}, {}, []
    for p in pieces:
        x0, y0, x1, y1 = p.box
        if p.kind == "line" and x1 - x0 > 8:
            flat.setdefault((round(x0), round(x1)), []).append(p.box)
        elif p.kind == "line" and y1 - y0 > 6:
            up.setdefault(round((x0 + x1) / 2), []).append(p.box)
    if not up:
        return []

    def side(x, low, high):
        return any(abs((b[0] + b[2]) / 2 - x) < 1.5 and b[1] < low + 1.5 and b[3] > high - 1.5
                   and b[3] - b[1] < high - low + 3 for k in (-1, 0, 1, 2, -2) for b in up.get(round(x) + k, ()))
    for some in flat.values():
        some.sort(key=lambda b: b[1])
        for a, b in zip(some, some[1:]):
            if 6 < b[3] - a[1] < TALL and side(a[0], a[1], b[3]) and side(a[2], a[1], b[3]):
                out.append((min(a[0], b[0]), a[1], max(a[2], b[2]), b[3]))
    return out


def _labels(work: Work, spans: list) -> set:
    """Boxes that stand in a row and do not limit it: the colour behind a word such as "Paid", a bar, a field.

    What limits a row reaches further, below and above such a box, to other text of the row. Without
    such limits, the same box stands in other rows too, beside the same column of text. The rows of
    a small table inside a row have boxes under each other, and cells touch the next ones.
    """
    boxes = [p.box for p in work.scene.pieces if _boxlike(p) and p.box[2] - p.box[0] > 8 and p.box[3] - p.box[1] > 6]
    boxes = list(dict.fromkeys(boxes + _outlines(work.scene.pieces)))
    if not spans or not boxes or len(boxes) > MOST_LABELS:
        return set()
    text = np.array([(ln.base + 0.25 * ln.main.height, ln.x0, ln.x1, ln.main.height) for ln in _level(work)],
                    float).reshape(-1, 4)
    y, left, right = np.array([s[:3] for s in spans]).T
    own = np.array(boxes, float)

    def beside(box, low, high):
        """Text between two heights beside a box, without what is in a box of the same height."""
        t = text[(text[:, 0] > low) & (text[:, 0] < high) & ((text[:, 2] < box[0] + 1) | (text[:, 1] > box[2] - 1))]
        level = own[(abs(own[:, 1] - box[1]) < 1.3) & (abs(own[:, 3] - box[3]) < 1.3)]
        mid = (t[:, 1] + t[:, 2]) / 2
        return t[~((level[:, 0] < mid[:, None]) & (mid[:, None] < level[:, 2])).any(1)]

    def loose(box, low, high):
        """Whether no box like it stands above or below it, and none touches it at its sides."""
        x0, y0, x1, y1 = box
        same = (abs(own[:, 0] - x0) < 1.5) & (abs(own[:, 2] - x1) < 1.5) & (own[:, 3] > low) & (own[:, 1] < high) \
            & ((own[:, 1] > y1 - 1.5) | (own[:, 3] < y0 + 1.5))
        level = (abs(own[:, 1] - y0) < 1.3) & (abs(own[:, 3] - y1) < 1.3) & (
            (abs(own[:, 0] - x1) < 0.6) | (abs(own[:, 2] - x0) < 0.6))
        return not same.any() and not level.any()

    def between_limits(box):
        x0, y0, x1, y1 = box
        wide = (left <= x0 + 3) & (right >= x1 - 3) & (right - left > x1 - x0 + 3)
        under, over = y[wide & (y < y0 - 1.5)], y[wide & (y > y1 + 1.5)]
        if not len(under) or not len(over) or over.min() - under.max() > TALL:
            return False
        low, high = under.max(), over.min()
        t, ends = beside(box, low, high), abs(y - low) < 1.3
        mid = (t[:, 1, None] + t[:, 2, None]) / 2
        return loose(box, low, high) and ((left[ends] - 3 < mid) & (mid < right[ends] + 3)).any()

    def alike(a, b):
        """Which boxes or texts begin, end or have their middle at the same place."""
        return (abs(a[..., 0] - b[..., 0]) < 1.5) | (abs(a[..., 1] - b[..., 1]) < 1.5) | (
            abs(a[..., 0] + a[..., 1] - b[..., 0] - b[..., 1]) < 3)

    def in_step(box):
        x0, y0, x1, y1 = box
        high = y1 - y0
        others = own[(abs(own[:, 3] - own[:, 1] - high) < 1) & alike(own[:, ::2], np.array(box)[::2])
                     & (abs(own[:, 1] - y0) >= 1.25 * high)]
        if not len(others) or not loose(box, y0 - 0.25 * high, y1 + 0.25 * high):
            return False
        mine = beside(box, y0 - high, y1 + high)
        mine = mine[mine[:, 3] * 2.4 > high]
        for o in others[np.argsort(abs(others[:, 1] - y0))[:4]]:
            t = beside(o, o[1] - high, o[3] + high)
            if ((abs(mine[:, None, 0] - y0 - t[None, :, 0] + o[1]) < 0.6) & alike(mine[:, None, 1:3], t[None, :, 1:3])).any():
                return True
        return False
    found = np.array([b for b in boxes if between_limits(b) or in_step(b)]).reshape(-1, 4)
    parts = [p for p in work.scene.pieces if p.kind != "picture"] if len(found) else []
    return {id(p) for p in parts if ((found[:, :2] < np.array(p.box[:2]) + 1.5) & (
        found[:, 2:] > np.array(p.box[2:]) - 1.5)).all(1).any()}


def _under_words(work: Work, spans: list) -> set:
    """Lines that belong to words: what underlines them, or the colour behind them."""
    out, heights = set(), [s[0] for s in spans]
    for ln in _level(work) if spans else ():
        em = ln.main.height
        for s in spans[bisect_left(heights, ln.base - 0.45 * em):
                       bisect_right(heights, _seen(ln)[3] + 0.35 * em)]:
            if ln.x0 - 0.35 * em <= s[1] and s[2] <= ln.x1 + 0.35 * em:
                out.add(s)
    return out


def _level(work) -> list:
    """Lines of text that run from left to right, without those that only belong to another."""
    if work.level is None:
        work.level = [ln for ln in work.pt.lines if ln.text.strip() and not ln.host and abs(ln.angle) < 0.01]
    return work.level


def _behind(work: Work) -> set:
    """What lies behind the text and is no part of it, such as a watermark.

    Its edges are where nobody would put them for the sake of the text: right across the lines.
    """
    scene = work.scene
    if scene.behind is None:
        scene.behind = out = set()
        across = [(ln.x0, ln.base, ln.x1) for ln in _level(work)]
        across += [(p.box[0], (p.box[1] + p.box[3]) / 2, p.box[2]) for p in scene.pieces
                   if p.kind == "line" and p.box[2] - p.box[0] > 12 > p.box[3] - p.box[1]]
        a = np.array(across, float).reshape(-1, 3)
        for t in (*scene.pieces, *work.pt.lines):
            text = hasattr(t, "chars")
            if (abs(math.sin(2 * t.angle)) < 0.05 or not t.text.strip()) if text else t.path:
                continue
            x0, y0, x1, y1 = _seen(t) if text else t.box
            if min(x1 - x0, y1 - y0) < 30:
                continue
            over = a[(a[:, 1] > y0 + 2) & (a[:, 1] < y1 - 2) & (a[:, 0] < x1) & (a[:, 2] > x0)]
            cut = sum(((over[:, 0] < x - 3) & (over[:, 2] > x + 3)).sum() for x in (x0, x1))
            if text and len(over) or cut > 1:
                out.add(id(t))
    return scene.behind


def _inside(work: Work, row: Row, first: float, last: float) -> Row:
    """Fill in what stands in the row. Of flat lines, those between two heights belong to it."""
    a, b, behind = row.left - 2.5, row.right + 2.5, _behind(work)
    for p in work.scene.pieces:
        if a <= (p.box[0] + p.box[2]) / 2 <= b and _in_band(row, p.box, first, last) and id(p) not in behind:
            row.pieces.append(p)
    row.lines = [ln for ln in _level(work) if a <= (ln.x0 + ln.x1) / 2 <= b
                 and row.bottom <= ln.base + 0.25 * ln.main.height <= row.top]
    row.turned = [ln for ln, box in _upright(work) if a <= (box[0] + box[2]) / 2 <= b
                  and _in_band(row, box, first, last)]
    row.first, row.last = first, last
    return row


def _in_band(row: Row, box, first: float, last: float) -> bool:
    """Whether something is as high on the page as a row, and no higher."""
    return box[1] >= row.bottom - 1.5 and box[3] <= row.top + 1.5 and (
        box[3] - box[1] > 4 or first <= (box[1] + box[3]) / 2 < last)


def _upright(work: Work) -> list[tuple]:
    """(line, its area) of text that runs up or down the page."""
    return [(ln, _seen(ln)) for ln in work.pt.lines
            if abs(math.cos(ln.angle)) < 0.01 and ln.text.strip() and any(c.op for c in ln.chars)]


def _widen(work: Work, row: Row) -> Row:
    """Add what stands beside the text of a row and is a part of it: a bullet, a box to tick, a bar."""
    size = max((ln.main.height for ln in row.lines), default=0)
    if not size:
        return row
    names, behind = {id(t) for t in (*row.pieces, *row.lines, *row.turned)}, _behind(work)
    band, stops = [], []
    for t, box in (*((p, p.box) for p in work.scene.pieces), *_upright(work)):
        if id(t) in names or id(t) in behind or box[3] <= row.bottom + 0.3 or box[1] >= row.top - 0.3:
            continue
        if _in_band(row, box, row.first, row.last):
            band.append((box[0], box[2], t))
        elif not (box[0] <= row.left + 2 and box[2] >= row.right - 2):      # a frame is no obstacle
            stops.append((box[0], box[2], None))
    stops += [(ln.x0, ln.x1, None) for ln in _level(work) if id(ln) not in names
              and row.bottom <= ln.base + 0.25 * ln.main.height <= row.top]
    for way in (1, -1):
        edge = row.right if way > 0 else row.left
        for x0, x1, t in sorted(band + stops, key=lambda t: t[0] if way > 0 else -t[1]):
            gap = x0 - edge if way > 0 else edge - x1
            if (x1 <= edge if way > 0 else x0 >= edge) or t is None and gap < -1:
                continue
            if t is None or any(a < x1 and x0 < b for a, b, _ in stops) or not (
                    _again(work, row, t) or gap < 2.2 * size and _by_itself(work, row, t)):
                break           # it belongs to something else that stands there
            (row.turned if hasattr(t, "chars") else row.pieces).append(t)
            edge = max(edge, x1) if way > 0 else min(edge, x0)
        row.left, row.right = (row.left, edge) if way > 0 else (edge, row.right)
    names |= {id(t) for t in (*row.pieces, *row.turned)}
    for x0, x1, t in band:      # what lies on a bar or in a box that was found
        if id(t) not in names and row.left - 1 <= x0 and x1 <= row.right + 1 \
                and not any(a < x1 and x0 < b for a, b, _ in stops):
            (row.turned if hasattr(t, "chars") else row.pieces).append(t)
    return row


def _again(work: Work, row: Row, t) -> bool:
    """Whether another entry has the same thing beside it, at the same place."""
    if hasattr(t, "chars"):
        return False
    x0, y0, x1, y1 = t.box
    mid = (y0 + y1) / 2
    own = min(row.lines, key=lambda ln: abs(ln.base + 0.3 * ln.main.height - mid))
    heights = [ln.base for ln in _level(work) if abs(ln.base - own.base) > 4 and _aligned(ln, own)]
    return any(q.kind == t.kind and abs(q.box[3] - q.box[1] - y1 + y0) < 1
               and min(abs(q.box[0] - x0), abs(q.box[2] - x1), abs(q.box[0] + q.box[2] - x0 - x1) / 2) < 1.5
               and any(abs(h - own.base - (q.box[1] + q.box[3]) / 2 + mid) < 1.2 for h in heights)
               for q in work.scene.pieces if q is not t) if heights else False


def _by_itself(work: Work, row: Row, t) -> bool:
    """Whether a thing beside a row is no part of something larger, such as a chart."""
    x0, y0, x1, y1 = _seen(t) if hasattr(t, "chars") else t.box
    return not any(q.box[0] < x1 + 1 and q.box[2] > x0 - 1 and q.box[1] < y1 + 1 and q.box[3] > y0 - 1
                   and (q.box[1] < row.bottom - 1.5 or q.box[3] > row.top + 1.5)
                   and not (q.box[0] < x0 and q.box[2] > x1 and q.box[1] < y0 and q.box[3] > y1)
                   for q in work.scene.pieces if q is not t)


def _between(work: Work, a: float, b: float, left: float, right: float) -> list:
    """The lines of text between two heights."""
    return [ln for ln in _level(work) if a < ln.base + 0.25 * ln.main.height < b
            and left - 3 <= (ln.x0 + ln.x1) / 2 <= right + 3]


def _ruled(work: Work, box, line=None) -> Row | bool | None:
    """The row between two flat lines, None if there is none, or False if several rows are there.

    line: the text that was picked, if it was not one of the lines around the row.
    """
    spans = _spans(work)
    mid, x = (box[1] + box[3]) / 2, (box[0] + box[2]) / 2
    if line is not None:
        # Text that starts beside a table does not stand between its lines.
        under = [s for s in spans if s[0] < mid and s[1] - 3 <= x <= s[2] + 3]
        if not under or box[0] < max(under)[1] - 3:
            return None
        low = max(under)
    else:
        here = [s for s in spans if abs(s[0] - mid) < 1.2 and s[1] - 3 <= x <= s[2] + 3]
        if not here:
            return None
        low = here[0]
    alike = [s for s in spans if min(s[2], low[2]) - max(s[1], low[1]) > 0.6 * min(
        s[2] - s[1], low[2] - low[1])]
    over = sorted(s for s in alike if s[0] > low[0] + 5)
    below = max((s for s in alike if s[0] < low[0] - 5), default=None)
    if line is None and (last := _last_of_several(work, low)):
        return last
    if over:
        high = over[0]
        if high[0] - low[0] > TALL:
            return None
        pitch, top = high[0] - low[0], high[0]
    elif below:
        high, pitch = None, _first_height(work, low, below)
        top = low[0] + pitch
    else:
        return None
    gap = _gap(work, alike, low, high) if high else 0.0
    if gap:
        half = gap / 2
        row = _inside(work, Row(top + half, low[0] - half, low[1], low[2], pitch + gap, ruled=True),
                      low[0] - half, top + half)
    else:
        row = _inside(work, Row(top, low[0] - low[3] / 2 - 0.05, low[1], low[2], pitch, ruled=True),
                      low[0] - 1.5, top - 1.0)
    if line is not None and line not in row.lines or not row.lines:
        return None
    if line is not None and (_several(work, row.lines, low[2], _others(work, alike, low, high))
                             or high and _torn(work, row, low, high)):
        return False            # each of them has a baseline of its own
    if not over and (not _goes_on(work, row, below[0]) or _listed_above(work, row)):
        return None
    # A few lines of text can stand in one cell. More of them are paragraphs between two lines.
    size = max(ln.main.height for ln in row.lines)
    column = [ln for ln in row.lines if ln.x0 < box[2] and box[0] < ln.x1] if line is not None else []
    if len(column) > MOST_IN_CELL or pitch > 2.2 * size * (1 + max(1, _deepest(row.lines))):
        return None
    if gap:
        return row
    if line is not None and high and _alone(work, row, low, high, alike):
        return None
    ends = (below is None or abs(low[0] - below[0] - pitch) > 1 and not _goes_on(work, row, below[0])) \
        and not (high and _ends_open(work, row, low, high))
    how = _limits(work, low, high, over, ends) if high else "under"
    if how != "under":
        # The line under it stays the end of the table, or of a group of rows.
        left, right = (high[1], high[2]) if high[2] - high[1] < low[2] - low[1] - 5 else low[1:3]
        row = _inside(work, Row(high[0] + high[3] / 2 + 0.05, low[0] + low[3] / 2 + 0.05, left, right,
                                pitch, ruled=True), low[0] + 1.0,
                      high[0] + (1.5 if how == "over" else -1.0))
        if line is not None and line not in row.lines or not row.lines:
            return None
    elif high and (ours := _drawn_at(work, high)) and ours < _drawn_at(work, low):
        # One line more than over it, right at its own one, belongs to what follows: a total, or the frame.
        row.pieces = [p for p in row.pieces if not _is_at(p, low) or _look(p) in ours]
    if ends:
        row.pitch = _slit(work, row)
    if high and how != "none" and _drawn_at(work, high) != _drawn_at(work, low):
        row.pitch = _from_text(work, row, *((high, over[1:]) if how == "over" else (low, [below] if below else [])))
    return row


def _from_text(work: Work, row: Row, line, next_: list) -> float:
    """The height of a row whose limits are not of the same kind, like a border and the edge of a colour.

    It is a bit off from line to line then, but exact from the text of the row to that of another one
    that is made like it, on the other side of its own line.
    """
    if not next_:
        return row.pitch
    low, high = sorted((line[0], next_[0][0]))
    mine, other = _bands(row.lines), _between(work, low, high, row.left, row.right)
    if max(len(row.lines), len(other)) > MOST_IN_ROW:
        return row.pitch
    other = _bands(other)
    k = -1 if next_[0][0] > line[0] else 0          # what is next to the line between them
    steps = [abs(a.base - b.base) for a in mine[k] for b in (other[k] if other else ())
             if _aligned(a, b) and _style(a) == _style(b)]
    return steps[0] if steps and max(steps) - min(steps) < 0.1 and abs(steps[0] - row.pitch) < 1.3 else row.pitch


def _first_height(work: Work, low, below) -> float:
    """How high the first row of a table is that has no line above it.

    The next row is as high if it is made like this one. It can have more lines of text. Then as much
    is free over the text of this row as over that of the next one.
    """
    pitch = low[0] - below[0]
    next_, own = (_between(work, a, a + pitch, low[1], low[2]) for a in (below[0], low[0]))
    if not own or not next_ or max(len(own), len(next_)) > MOST_IN_ROW:
        return pitch
    top = _bands(next_)[0]
    free = low[0] - max(_seen(ln)[3] for ln in next_)
    whole = _with_wrapped(own, _between(work, low[0], low[0] + TALL, low[1], low[2]), low[1], low[2], next_)
    if len(whole) > len(own):       # its cells have more lines of text than those of the next one
        return max(_seen(ln)[3] for ln in whole) + free - low[0]
    if any(abs(a.base - low[0] - b.base + below[0]) < 1.6 and _aligned(a, b) for a in own for b in top):
        return pitch
    top = low[0]
    for band in reversed(_bands(own)):
        if top > low[0] and min(_seen(ln)[1] for ln in band) > top + max(free, 0.5 * band[0].main.height):
            break
        top = max(_seen(ln)[3] for ln in band)
    return min(pitch, top + free - low[0])


def _open_end(work: Work, row: Row, line) -> Row:
    """The last row of a table that has lines between its rows but none at its end, with the line above it.

    A new row brings a line along then, and with the last row its line goes. Much else stands under a
    line, like a total or a note, so two rows above this one have to show how the table is made.
    """
    over = sorted(s for s in _spans(work) if s[0] > _middle(line) and s[1] - 3 <= line.x0 and line.x1 <= s[2] + 3)[:2]
    if row.pieces or len(over) < 2 or not all(_drawn_at(work, s) for s in over):
        return row
    high, next_ = over
    step, (_, left, right, thick) = next_[0] - high[0], high
    if max(abs(next_[1] - left), abs(next_[2] - right)) > 3 or not 5 < step < TALL:
        return row
    above = _between(work, high[0], next_[0], left, right)
    under = [ln for ln in _level(work) if high[0] - TALL < ln.base < high[0] and left - 3 <= ln.x0 and ln.x1 <= right + 3]
    if not above or max(len(under), len(above)) > MOST_IN_ROW or _several(work, above, right):
        return row
    names = {id(ln) for ln in under}
    own = [ln for ln in row.lines if id(ln) in names]   # and not the row of a table beside it
    if not own:
        return row              # it is far below the line
    for _ in range(2):          # from the first line of a cell to the text in the middle, and to the second
        own += [ln for ln in under if ln not in own and any(_beside_each_other(ln, o) for o in own)]
    same = [ln for ln in under if any(abs(a.base - ln.base - step) < 1.6 and _as_rows([ln], [a]) for a in above)]
    if all(ln in same for ln in own):
        own = same                  # with what else is at the same place in the row above, like a description
    own = _with_wrapped(own, under, left, right, above)
    more = _closer(own, under, step)
    if len(more) > len(own) and _alike(more, above, _text_over(work, next_, above + more)):
        own = more
    if not _alike(own, above, _text_over(work, next_, above + own)):
        return row
    pitch, free = min(ln.base for ln in above) - min(ln.base for ln in own), [
        y - max(_seen(ln)[3] for ln in t) for y, t in ((next_[0], above), (high[0], own))]
    if abs(free[0] - free[1]) > 1.5 or _followed(work, own, above, high, pitch):
        return row
    up = [p for p in work.scene.pieces if p.kind == "line"]
    if any((a is None) != (b is None) for a, b in zip(*(_sides(up, _around(t)) for t in (above, own)))):
        return row                  # the upright lines of the table have ended
    out = _inside(work, Row(high[0] + thick / 2 + 0.05, high[0] - pitch, left, right, pitch, ruled=True),
                  high[0] - pitch + 1.0, high[0] + 1.5)
    return _labelled(work, out) if {id(ln) for ln in out.lines} == {id(ln) for ln in own} else row


def _text_over(work: Work, line, alike: list) -> list:
    """The text right above a line, up to where it has all columns of another row. Cells can wrap."""
    y, left, right, _ = line
    top = min((s[0] for s in _spans(work) if s[0] > y + 1.5 and s[1] < right and left < s[2]), default=y + TALL)
    return _next_row(_between(work, y, min(top, y + TALL), left, right), 1, alike)


def _next_row(lines: list, way: int, alike: list) -> list:
    """The first text above (1) or below (-1) a row, up to where it has all columns of that. Cells can wrap."""
    out: list = []
    for band in _bands(lines)[::-way]:
        if out and abs(band[0].base - out[-1].base) > MOST_APART * band[0].main.height or len(out) + len(band) > MOST_IN_ROW:
            break
        out += band
        if all(any(_aligned(a, b) for b in out) for a in alike):
            break
    return out


def _closer(own: list, under: list, step: float) -> list:
    """A row with the text above and below it that is closer to it than the lines of the table are to each other,
    and as close as lines of one text. A cell at the foot of a row stands beside the last line of another cell.
    Text with the same columns as the text beside it is a row of its own, like the sums under a bill, and text
    in other letters than the row is a caption or a note."""
    bands, names = _bands(under), {id(ln) for ln in own}
    at = [k for k, band in enumerate(bands) if any(id(ln) in names for ln in band)]
    if not at:
        return own
    first, last = at[0], at[-1]

    def close(k) -> bool:
        up, low = bands[k], bands[k + 1]
        if len(up) == len(low) and all(any(_aligned(a, b) for a in up) for b in low):
            return False
        if {_style(ln) for ln in up + low} - {_style(ln) for ln in own}:
            return False        # a caption or a note in other letters
        return up[0].base - low[0].base < min(0.87 * step, MOST_APART * max(ln.main.height for ln in up + low))
    while first and close(first - 1):
        first -= 1
    while last + 1 < len(bands) and close(last):
        last += 1
    return [ln for band in bands[first:last + 1] for ln in band]


def _with_wrapped(own: list, under: list, left: float, right: float, beside: list) -> list:
    """A row with all lines of its cells. Text goes on where the first word of the next line had no room.

    beside: the next row, which has text in columns that are empty here.
    """
    bands, names = _bands(under), {id(ln) for ln in own}
    at = [k for k, band in enumerate(bands) if any(id(ln) in names for ln in band)]
    if not at:
        return own              # it is further away than what is looked at
    first, last = at[0], at[-1]
    pad = max(0.0, min(ln.x0 for ln in own) - left)

    def goes_on(k, over=False):
        """Whether all text at one height goes on with what stands above it in its column, if anything does.
        over: only with what stands two heights above it, over a cell in the middle of the row."""
        ups = [next((o for band in reversed(bands[max(0, k - 2):k - over]) for o in band if _aligned(o, ln)), None)
               for ln in bands[k]]
        for up, ln in zip(ups, bands[k]):
            if up is None:
                continue            # it is in the middle of the row, beside a cell with more lines
            if up.base - ln.base > 1.7 * ln.main.height or abs(up.main.height - ln.main.height) > 0.5:
                return False
            ends = min((o.x0 - 2 * pad for o in (*bands[k - 1], *bands[k], *own, *beside) if o.x0 > max(up.x1, ln.x1)),
                       default=right - pad)
            if not _needs_line([up], [ln], ends - up.x0):
                return False
        return True if any(up is not None for up in ups) else None
    # What stands in the middle of the row has nothing above it in its column. Then the text below it tells, if it
    # goes on with what stands above the two.
    while first and (goes_on(first) or goes_on(first) is None and first < last and goes_on(first + 1, True)):
        first -= 1
    while last + 1 < len(bands) and (goes_on(last + 1) or goes_on(last + 1) is None and last + 2 < len(bands) and goes_on(last + 2)):
        last += 1
    return [ln for band in bands[first:last + 1] for ln in band]


def _alike(own: list, above: list, before: list) -> bool:
    """Whether three rows under each other have the same columns, two at least. Cells can be empty."""
    cells = [ln for ln in own if any(c.isalnum() for c in ln.text)]
    return any(a.x1 < b.x0 for a in cells for b in cells) and _as_rows(cells, above) > 0 \
        and _as_rows(cells, above + before) == len(cells) \
        and sum(any(_aligned(a, b) for b in before) for a in above) >= min(2, len(above)) \
        and _aligned(*(min(t, key=lambda ln: ln.x0) for t in (own, above)))


def _beside_each_other(a, b) -> bool:
    """Whether two lines of text stand in two columns, too close in height to be in two rows. So does
    text in the middle of a row's height beside a cell with two lines."""
    size = min(a.main.height, b.main.height)
    return abs(a.base - b.base) < 0.9 * size and max(a.x0 - b.x1, b.x0 - a.x1) > 0.5 * size


def _ends_open(work: Work, row: Row, low, high) -> bool:
    """Whether only one more row comes below the line under this one, and has no line itself."""
    next_ = [ln for ln in _level(work) if low[0] - row.pitch < ln.base < low[0] and low[1] - 3 <= ln.x0
             and ln.x1 <= low[2] + 3]
    if max(len(next_), len(row.lines)) > MOST_IN_ROW:
        return False
    step = high[0] - low[0]
    next_ = [ln for ln in next_ if any(abs(a.base - ln.base - step) < 1.6 and _as_rows([a], [ln]) for a in row.lines)]
    if len(next_) < 2:
        return False
    if not _followed(work, next_, row.lines, low, row.pitch):
        return True
    # A note close below it, or the second line of a cell, looks like more. Then it is what a click on it finds.
    last = _open_end(work, _plain(work, next_[0]), next_[0])
    return last.ruled and any(_is_at(p, low) for p in last.pieces)


def _followed(work: Work, own: list, above: list, high, pitch: float) -> bool:
    """Whether a line, or a row without one, comes below the last text of a row.

    Such a row has text that begins, ends or has its middle where that of both rows above it does, and
    is no further away than rows are. What comes after a table is.
    """
    first, last = _bands(own)[0], min(ln.base for ln in own)
    left, right = min(ln.x0 for ln in own), max(ln.x1 for ln in own)
    if any(high[0] - 1.5 * pitch < s[0] < last and s[1] < right and left < s[2] for s in _spans(work)):
        return True

    def edges(ln):
        return ln.x0, ln.x1, (ln.x0 + ln.x1) / 2
    others = [sorted(some) for some in zip(*map(edges, above))]

    def in_column(ln, a):
        return any(abs(p - q) < 3 and bisect_left(some, p + 3) > bisect_right(some, p - 3)
                   for p, q, some in zip(edges(ln), edges(a), others))
    near = [ln for ln in _level(work) if first[0].base - pitch - 2 < ln.base < last - 0.35 * ln.main.height
            and high[1] - 3 <= ln.x0 and ln.x1 <= high[2] + 3]
    return len(near) > MOST_IN_ROW or any(
        any(_style(ln) == _style(a) and in_column(ln, a) for a in first)
        and sum(min(ln.x1, o.x1) > max(ln.x0, o.x0) for o in first) < 2 for ln in near)


def _around(lines: list) -> tuple:
    boxes = [_seen(ln) for ln in lines]
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def _torn(work: Work, row: Row, low, high) -> bool:
    """Whether some text only seems to be a row, because the lines around it belong to two tables.

    The last row of a table can lack a line. A heading and the next table come after it, and the
    space between its text and theirs is wider than from one row to the next.
    """
    bands = _bands(row.lines)
    if len(bands) < 2:
        return False
    if abs(low[1] - high[1]) < 3 and abs(low[2] - high[2]) < 3 and _drawn_at(work, low) == _drawn_at(work, high) \
            and (min(len(bands[0]), len(bands[-1])) < 2 or not _aligned(bands[0][0], bands[-1][0])):
        return False            # the same table goes on, unless there are two whole rows
    step, k = max((up[0].base - down[0].base, k) for k, (up, down) in enumerate(zip(bands, bands[1:])))
    near = [abs(o.base - band[0].base) for band, way, edge in ((bands[0], 1, high[0]), (bands[-1], -1, low[0]))
            for o in _level(work) if (o.base - edge) * way > 0 and any(_aligned(o, ln) for ln in band)]
    parts = [{_style(ln) for band in some for ln in band} for some in (bands[:k + 1], bands[k + 1:])]
    if step < (1.25 if parts[0] & parts[1] else 1.05) * min(near, default=math.inf):
        return False
    a, b = max(_seen(ln)[3] for ln in bands[k + 1]), min(_seen(ln)[1] for ln in bands[k])
    return not any(min(p.box[3], b) - max(p.box[1], a) > 0.5 * (b - a) and p.box[0] < row.right
                   and row.left < p.box[2] for p in work.scene.pieces)


def _gap(work: Work, alike: list, low, high) -> float:
    """The empty space between rows that have limits of their own, like cards. Others share a line."""
    size, own, gaps = high[0] - low[0], _between(work, low[0], high[0], low[1], low[2]), []
    if not own:
        return 0.0
    boxes = [p.box for p in work.scene.pieces if _boxlike(p)]
    whole = [b for b in boxes if abs(b[1] - low[0]) < 1.3 and abs(b[3] - high[0]) < 1.3]

    def like_ours(a, b):
        return any(_aligned(ln, o) for ln in _between(work, a, b, low[1], low[2]) for o in own)
    for edge, way in ((low[0], -1), (high[0], 1)):
        rest = sorted((s[0] for s in alike if (s[0] - edge) * way > 0.7), key=lambda y: y * way)
        if not rest:
            continue
        far = next((y for y in rest[1:] if abs(y - rest[0]) > 5), None)
        if like_ours(*sorted((edge, rest[0]))):
            return 0.0
        wide = abs(rest[0] - edge)
        twin = any(abs(abs(b[1] - o[1]) - size - wide) < 1.5 and abs(b[3] - b[1] - size) < 1.5
                   and abs(b[0] - o[0]) < 1.5 and (b[1] - o[1]) * way > 0 for o in whole for b in boxes)
        if far is not None and wide <= (3.0 if twin else 0.6) * size and not _between(
                work, *sorted((edge, rest[0])), low[1], low[2]) and like_ours(*sorted((rest[0], far))):
            gaps.append(wide)
    return min(gaps, default=0.0)


def _others(work: Work, alike: list, low, high) -> list[list]:
    """What stands between the next flat lines above and below, as far as text does."""
    out = []
    for edge, way in ((low, -1), (high, 1)):
        at = edge and edge[0]
        for y in sorted((s[0] for s in alike if edge and (s[0] - at) * way > 5), key=lambda y: y * way)[:3]:
            text = _between(work, min(at, y), max(at, y), low[1], low[2]) if abs(y - at) <= TALL else []
            if not text:
                break
            out.append(text)
            at = y
    return out


def _listed_above(work: Work, row: Row) -> bool:
    """Whether rows without lines come before this one, so that the line under it is that of a total."""
    own, spans, found = {id(ln) for ln in row.lines}, _spans(work), []
    text = [ln for ln in _level(work) if id(ln) not in own]
    for a in row.lines:
        above = min((b for b in text if b.base > a.base + 3 and _aligned(a, b)), key=lambda b: b.base,
                    default=None)
        if above is not None and above.base - a.base < 1.5 * row.pitch and _style(above) == _style(a) \
                and not any(a.base < s[0] < above.base and s[1] < a.x1 and a.x0 < s[2] for s in spans):
            found.append(a)
    # Words over a table can begin at the height of its first column. A row has more columns than that.
    return any(a.x1 < b.x0 for a in found for b in found) or bool(found) and not any(
        a.x1 < b.x0 for a in row.lines for b in row.lines)


def _style(line) -> tuple:
    return line.main.font.name, round(line.main.height, 1)


def _drawn_at(work: Work, span) -> set:
    """How the lines look that make up a flat line, without edges of boxes."""
    return {_look(p) for p in work.scene.pieces if _is_at(p, span)}


def _look(p) -> tuple:
    return p.style, round(p.box[3] - p.box[1], 1)


def _is_at(p, span) -> bool:
    """Whether something is a drawn line, and a part of a flat line."""
    return p.kind == "line" and p.box[2] - p.box[0] >= p.box[3] - p.box[1] and abs(
        (p.box[1] + p.box[3]) / 2 - span[0]) < 1.3 and p.box[0] < span[2] + 1 and span[1] - 1 < p.box[2]


def _limits(work: Work, low, high, over: list, last: bool) -> str:
    """Which line belongs to a row: the one "under" it, the one "over" it, or "none" of them.

    The lower line of the last row is often thicker, or an edge of the frame. It is the end of the
    table then, and stays that when a row comes or goes. So it is with rows beside a merged cell.
    """
    ours = _drawn_at(work, high)
    if ours and high[2] - high[1] < low[2] - low[1] - 5 and low[1] - 2 < high[1] and high[2] < low[2] + 2:
        return "over"
    theirs = _drawn_at(work, low)
    if ours == theirs:
        return "under"
    if not last:
        # A thicker line under it belongs to the total that follows.
        thick = max((t for _, t in theirs), default=0), max((t for _, t in ours), default=0)
        return "over" if ours and thick[0] > thick[1] + 0.2 else "under"
    if not ours:
        return "none"           # only the last row has a line, so that is where the table ends
    if any(_boxlike(p) and abs(p.box[1] - low[0]) < 1.3 and abs(p.box[3] - high[0]) < 1.3
           for p in work.scene.pieces):
        # Each row has a box of its own. If only its edge is below the last one, that is no line.
        return "over" if not theirs and len(over) > 1 and _drawn_at(work, over[1]) == ours else "under"
    grid = any((p.kind == "line" or _boxlike(p)) and p.box[1] <= low[0] + 2 and p.box[3] >= high[0] - 2
               and low[1] + 3 < p.box[0] < low[2] - 3 for p in work.scene.pieces)
    # With only one line above it, that is the one under the header, and rows have none. The same if
    # there is one more above the header. Between other rows, both lines and text look the same.
    if len(over) == 2 and _drawn_at(work, over[1]) == ours:
        up, mine = (_between(work, a, b, low[1], low[2]) for a, b in ((high[0], over[1][0]), (low[0], high[0])))
        grid = grid or _as_rows(mine, up) > 1
    return "over" if len(over) > 2 or grid else "none"


def _alone(work: Work, row: Row, low, high, alike) -> bool:
    """Whether text between two lines is no row, but stands between two tables or sections."""
    def pads(lines, a, b):
        return b - max(ln.base for ln in lines), min(ln.base for ln in lines) - a
    bands = _bands(row.lines)
    if any(len(b) > 1 for b in bands) or any(_beside_each_other(a[0], b[0]) for a, b in zip(bands, bands[1:])) or any(
            (p.kind == "line" or _boxlike(p)) and p.box[1] <= low[0] + 1.5 and p.box[3] >= high[0] - 1.5
            and p.box[2] >= low[1] - 2 and p.box[0] <= low[2] + 2 for p in work.scene.pieces):
        return False
    mine, text = pads(row.lines, low[0], high[0]), _level(work)
    for a, b in ((max((s[0] for s in alike if s[0] < low[0] - 5), default=None), low[0]),
                 (high[0], min((s[0] for s in alike if s[0] > high[0] + 5), default=None))):
        near = [ln for ln in text if a is not None and b is not None and a < ln.base < b
                and row.left - 3 <= (ln.x0 + ln.x1) / 2 <= row.right + 3]
        if near and all(abs(u - v) < 2.5 for u, v in zip(mine, pads(near, a, b))):
            return False            # the next one looks the same, so it is a list with lines
    return True


def _bands(lines) -> list[list]:
    """Lines of text by their height, from the top, each from left to right."""
    out: list[list] = []
    for ln in sorted(lines, key=lambda ln: -ln.base):
        if out and out[-1][0].base - ln.base < 0.35 * ln.main.height:
            out[-1].append(ln)
        else:
            out.append([ln])
    return [sorted(b, key=lambda ln: ln.x0) for b in out]


def _aligned(a, b) -> bool:
    """Whether text above other text begins, ends, or has its middle where that does."""
    return any(min(abs(p.left - q.left), abs(p.right - q.right), abs(p.left + p.right - q.left - q.right) / 2) < 3
               for p in spacing.texts(a) for q in spacing.texts(b))


def _several(work: Work, lines, right: float, others: list | None = None) -> bool:
    """Whether lines of text under each other are rows of their own, not cells whose text wraps.

    Many tables have a line only above the first row and below the last. Text wraps where the next
    word has no room, and rows end anywhere. A tagged file says it itself. Cells can be empty.
    others: what stands between the lines above and below, if one column is looked at as well.
    """
    bands = _bands(lines)
    if len(bands) > 1 and (label := _lone(lines)) and label not in bands[0]:
        lines = [ln for ln in lines if ln is not label]     # it names all of the rows
        bands = _bands(lines)
    full = max(bands, key=len, default=[])
    if len(bands) < 2:
        return False
    if (sure := _divides(work, lines, [ln for o in others or [] for ln in o])) is not None:
        return sure
    if _numbers_in_a_column(lines):
        return True
    if len(full) < 2:
        column = [b[0] for b in bands]
        return others is not None and not any(map(_beside_each_other, column, column[1:])) \
            and _one_column(work, column, right, others)
    rows: list[list[dict]] = []
    for band in bands:
        cells: dict = {}
        for ln in band:
            k = next((k for k, c in enumerate(full) if k not in cells and _aligned(ln, c)), None)
            if k is None:
                return False
            cells[k] = ln
        if 0 in cells:
            rows.append([cells])
        elif rows:
            rows[-1].append(cells)      # without a first cell it goes on with the row above
        else:
            return False
    if len(rows) < 2:
        return False
    ends = 0
    for k in range(len(full)):
        column = [[c[k] for c in r if k in c] for r in rows]
        pairs = [(up[-1], low[0]) for up, low in zip(column, column[1:]) if up and low]
        said = _said_apart(work, pairs)
        if said is not None:
            return said
        words = [ln.text.strip() for cell in column for ln in cell]
        if len(words) > 1 and all(spacing.NUMBER.fullmatch(w) for w in words):
            return True
        limit = min((c[k + 1].x0 for r in rows for c in r if k + 1 in c), default=right)
        room = limit - min((ln.x0 for cell in column for ln in cell), default=limit) \
            - 0.5 * full[k].main.height
        ends += any(up.x1 - up.x0 + _first_word(low) < room for up, low in pairs)
    return ends > 1


def _numbers_in_a_column(lines: list) -> bool:
    """Whether numbers stand under each other with nothing else in their column. Each of them is in a row of its
    own then, also where the other cells of these rows are not filled alike."""
    for ln in lines:
        if spacing.NUMBER.fullmatch(ln.text.strip()):
            column = [o for o in lines if abs(o.base - ln.base) > 0.35 * ln.main.height and _aligned(o, ln)]
            if column and all(spacing.NUMBER.fullmatch(o.text.strip()) for o in column):
                return True
    return False


def _divides(work: Work, lines: list, others: list) -> bool | None:
    """The same from how regular the text is spaced, if that is clear and the file says nothing about it."""
    if len(lines) > spacing.MOST_TEXTS or any(work.said.apart(m, m) is not None for m in map(_mark, lines)):
        return None
    bands = spacing.heights([t for ln in lines for t in spacing.texts(ln)])
    if len(bands) < 2:
        return None
    block = spacing.Block(bands, 0)
    if not len(block.bands) == len(bands) > 1 < len(block.columns):
        return None
    return spacing.Ways(block, [t for ln in others[:spacing.MOST_TEXTS] for t in spacing.texts(ln)]).several()


def _said_apart(work: Work, pairs: list) -> bool | None:
    """Whether a tagged file says that each line of some pairs is a paragraph of its own."""
    said = {work.said.apart(up.chars[0].op.mcid, low.chars[0].op.mcid)
            for up, low in pairs if up.chars[0].op and low.chars[0].op}
    return False not in said if said == {True} or False in said else None


def _lone(lines) -> object | None:
    """The only text of the first column, beside several others under each other."""
    first = min(lines, key=lambda ln: ln.x0)
    rest = [ln for ln in lines if ln is not first]
    return first if len(rest) > 1 and all(ln.x0 > first.x1 for ln in rest) else None


def _one_column(work: Work, column: list, right: float, others: list) -> bool:
    """The same for a single column. Between other lines, each piece of text would be one cell."""
    pairs = list(zip(column, column[1:]))
    said = _said_apart(work, pairs)
    if said is not None:
        return said
    if len(others) > 2 or any(len(_bands(o)) > 1 for o in others):
        return False
    capitals = [texts[0].capital for texts in map(spacing.texts, column) if texts]
    if capitals and capitals[0] and all(c is False for c in capitals[1:]):
        return False            # only the first line has a capital, so the others go on with it
    room = right - min(ln.x0 for ln in column) - 0.5 * column[0].main.height
    return all(up.x1 - up.x0 + _first_word(low) < room for up, low in pairs)


def _last_of_several(work: Work, low) -> Row | None:
    """The row right above a line that ends several rows without lines between them."""
    text = [ln for ln in _level(work) if low[1] - 3 <= ln.x0 and ln.x1 <= low[2] + 3
            and low[0] - 1 < ln.base]
    bands = _bands(text)[-2:]
    if len(bands) < 2:
        return None
    size, steps = bands[1][0].main.height, (bands[0][0].base - bands[1][0].base,
                                            bands[1][0].base - low[0])
    between = any(bands[1][0].base < s[0] < bands[0][0].base and s[1] < low[2] and low[1] < s[2]
                  for s in _spans(work))
    if between or max(steps) > 3 * size or not _several(work, [*bands[0], *bands[1]], low[2]):
        return None
    return _plain(work, bands[1][0])


def _goes_on(work: Work, row: Row, under: float) -> bool:
    """Whether the text above a table's first line stands as the text of its next row does."""
    text = [ln for ln in _level(work) if row.left - 3 <= ln.x0 and ln.x1 <= row.right + 3]
    next_ = [ln for ln in text if under < ln.base < row.bottom]
    if next_:           # the text of the heading of another table has more space above it than under it
        up, down = row.bottom - max(_seen(ln)[3] for ln in next_), min(_seen(ln)[1] for ln in next_) - under
        if up > down + 0.7 * next_[0].main.height:
            return False
    if any(abs((a.base - row.bottom) - (b.base - under)) < 1.6
           and min(abs(a.x0 - b.x0), abs(a.x1 - b.x1)) < 3
           for a in row.lines if a.base < row.top - 2 for b in text if under < b.base < row.bottom):
        return True
    # A cell in the middle of a row is higher up if another one has more lines. But as much is free around both rows.
    return bool(next_ and row.lines) and _as_rows(row.lines, next_) > 0 and all(abs(a - b) < 1 for a, b in (
        (row.top - max(ln.base for ln in row.lines), row.bottom - max(ln.base for ln in next_)),
        (min(ln.base for ln in row.lines) - row.bottom, min(ln.base for ln in next_) - under)))


def _sides(pieces, box) -> tuple:
    """(left, right) of the upright lines or edges of boxes next to an area, None if there is none."""
    x0, y0, x1, y1 = box
    mid, left, right = (y0 + y1) / 2, None, None
    for p in pieces:
        a, b, c, d = p.box
        if p.kind != "line" and not _boxlike(p) or not b <= mid <= d or d - b < 6:
            continue
        for x in (a, c) if p.kind != "line" else ((a + c) / 2,) if c - a < d - b else ():
            if x <= x0 + 1 and (left is None or x > left):
                left = x
            elif x > (x0 + x1) / 2 and (right is None or x < right):
                right = x
    return left, right


def cell(doc, page: int, line) -> tuple | None:
    """(start, end) of the room that a line of text has between two upright lines or in a box."""
    if abs(line.angle) > 0.01 or not line.text.strip():
        return None
    x0, _, x1, _ = box = _seen(line)
    left, right = _sides(objects.scene(doc, page).pieces, box)
    if left is None or right is None or right - left < 8:
        return None
    for o in doc.page_text(page).lines:         # a coloured row has nothing drawn between its columns
        if (o.host or o) is not (line.host or line) and o.text.strip() \
                and abs(o.base - line.base) < 0.6 * line.main.height \
                and abs(o.angle) < 0.01:
            a, _, b, _ = _seen(o)
            left, right = max(left, b) if b <= x0 else left, min(right, a) if a >= x1 else right
    # Text stands as far from one side as it may come to the other.
    pad = max(0.0, min(x0 - left, right - x1, 0.8 * line.main.height))
    return (left + pad, right - pad) if right - left > 2 * pad + 4 else None


def _deepest(lines) -> int:
    """The most lines of text that stand under each other."""
    return max((sum(1 for o in lines if o.x0 < ln.x1 and ln.x0 < o.x1) for ln in lines), default=0)


def _mark(line):
    return line.chars[0].op.mcid if line.chars and line.chars[0].op else None


class _Column:
    """The lines of text above and below one, up to the first gap between them that is wider."""

    def __init__(self, lines: list, own, gap: float):
        found = {}
        for way in (1, -1):
            y = own.base
            for ln in sorted((ln for ln in lines if (ln.base - y) * way > 0), key=lambda ln: ln.base * way):
                if abs(ln.base - y) > gap:
                    break
                found[id(ln)], y = ln, ln.base
        bands = _bands([own, *found.values()])
        self.heights = [b[0].base for b in bands]
        words = [sum(any(c.isalnum() for c in w) for ln in band for w in ln.text.split())
                 for band in bands]         # dots that lead to a number are none
        wide = max(b[-1].x1 - b[0].x0 for b in bands)
        text = [ln.text.strip() for band in bands for ln in band]
        firsts = [b[0].text.strip()[:1] for b in bands]
        self.count, self.long = len(bands), sum(n > 4 for n in words)
        # Text goes on in the next line where the next word has no room. Entries end anywhere, and
        # nearly each of them begins with a capital or a number.
        wraps = sum(_needs_line(up, low, wide) for up, low in zip(bands, bands[1:]))
        flows = wraps >= 0.7 * (self.count - 1) and not (
            self.count > 3 and sum(c.isupper() or c.isdigit() for c in firsts) >= 0.9 * self.count)
        self.prose = self.count > 1 and self.long * 2 > self.count and (self.count < 3 or flows)
        self.running = self.count > 2 and self.long >= 0.6 * self.count and flows
        self.numbers = 2 * sum(bool(spacing.NUMBER.fullmatch(t)) for t in text) > len(text)

    def as_dense(self, other) -> bool:
        """Whether both have about as many lines where they are side by side."""
        low, high = max(self.heights[-1], other.heights[-1]) - 3, min(self.heights[0], other.heights[0]) + 3
        some, more = sorted(sum(low < y < high for y in c.heights) for c in (self, other))
        return some > 2 and some > 0.6 * more


def _first_word(line) -> float:
    """About how wide the first word of a line is, with the space before it."""
    text = line.text.strip()
    return (line.x1 - line.x0) * (len(text.split()[0]) + 1) / max(1, len(text)) if text else 0.0


def _needs_line(up: list, low: list, wide: float) -> bool:
    """Whether a line of text had no room for the first word of the next one."""
    return up[-1].x1 - up[0].x0 + _first_word(low[0]) > wide - 0.3 * low[0].main.height


def _tables(work: Work, a, b, size: float) -> int:
    """How many of two texts side by side stand between lines that end well before the other."""
    spans = _spans(work)

    def nearest(ln, order):
        for k in order:
            y, left, right, _ = spans[k]
            if abs(y - ln.base) > 14 * size:
                return None
            if left - 3 <= (ln.x0 + ln.x1) / 2 <= right + 3:
                return spans[k]
        return None

    def limits(ln):
        k = bisect_left(spans, (ln.base,))
        return nearest(ln, range(k - 1, -1, -1)), nearest(ln, range(k, len(spans)))
    if not spans:
        return 0
    mine, other = limits(a), limits(b)
    one = all(mine) and all(s[2] < b.x0 for s in mine)
    two = all(other) and all(s[1] > a.x1 for s in other)
    if one:
        starts = [s[1] for s in other if s and s[1] > a.x1] or [b.x0]
        return (1 + two) * (min(starts) - max(s[2] for s in mine) > 1.5 * size)
    return int(two and min(s[1] for s in other) - a.x1 > 1.5 * size)


def _one_row(work: Work, a, b, every, doubt=True) -> bool:
    """Whether two neighbours at one height are cells of a row, not lines of two columns of text.

    The file can say it. Without that, columns of text have many words on each line, and lines of
    other columns are only at one height by chance: those above and below them are not.
    doubt: whether that is enough to say no, or only what is sure.
    """
    a, b = (a, b) if a.x0 <= b.x0 else (b, a)
    size, shift = min(a.main.height, b.main.height), b.base - a.base
    said = work.said.same_row(_mark(a), _mark(b))
    if said is not None:
        return said
    if b.x0 - a.x1 < 0.9 * size and (b.x0 - a.x1 < 0.3 * size or abs(a.main.height - b.main.height) < 0.06 * size):
        return True             # one text that is stored in parts. A note close beside it is in another size
    tables = _tables(work, a, b, size)
    if tables > 1:
        return False
    left, right, stop = [], [], [math.inf, math.inf]
    near = [ln for ln in every if 0.35 * size < abs(ln.base - a.base) < 14 * size]
    for ln in near:             # a line across both ends what is above or below
        if ln.x0 < a.x1 and ln.x1 > b.x0 + 1:
            up = ln.base > a.base
            stop[up] = min(stop[up], abs(ln.base - a.base))
    for ln in near:
        if abs(ln.base - a.base) < stop[ln.base > a.base]:
            if ln.x1 <= b.x0 + 1 and ln.x1 > a.x0:
                left.append(ln)
            elif ln.x0 >= a.x1 - 1 and ln.x0 < b.x1:
                right.append(ln)
    if not left or not right:
        return True
    if _Column(left, a, math.inf).running and _Column(right, b, math.inf).running:
        return False
    if not doubt:
        return True
    if not work.guess:
        # A line in the middle of running text has no cells beside it, and two columns of running text are no table.
        # The guessing goes on from single lines more easily, so it would join such lines to other rows instead.
        mine, yours = _Text(a, near), _Text(b, near)
        if mine.inside or yours.inside or mine.wordy and yours.wordy and not (mine.entries and yours.entries):
            return False
    one, other = _Column(left, a, 1.7 * size), _Column(right, b, 1.7 * size)
    if one.prose and other.prose or one.as_dense(other) and (one.running or other.running):
        return False

    def share(lines, others, by):
        heights, room = sorted(ln.base for ln in others), 0.1 * size + 0.3
        return sum(1 for ln in lines if bisect_left(heights, ln.base + by - room) < bisect_right(
            heights, ln.base + by + room)) / len(lines)
    # The label of a box or a line to write on has none itself. Neither have notes beside a table.
    return max(share(left, right, shift), share(right, left, -shift)) >= (0.75 if tables else 0.5)


class _Text:
    """The lines of the column that a line of text is in, as far as they follow each other closely.

    wordy: nearly all of them have many words, as running text has and cells of a table seldom have.
    entries: nearly each of them begins with a capital or a number, as the entries of a list do.
    inside: the line is in the middle of running text: the line above it had no room for its first word.
    """

    def __init__(self, own, near: list):
        size, lines, above = own.main.height, [own], None

        def with_it(ln) -> bool:
            return abs(ln.x0 - own.x0) < 3 * size and min(ln.x1, own.x1) - max(ln.x0, own.x0) > 0.5 * min(
                ln.x1 - ln.x0, own.x1 - own.x0)
        for way in (1, -1):
            y = own.base
            for ln in sorted((ln for ln in near if (ln.base - own.base) * way > 0 and with_it(ln)),
                             key=lambda ln: ln.base * way):
                if abs(ln.base - y) > 1.7 * size:
                    break
                if way == 1 and above is None:
                    above = ln
                lines.append(ln)
                y = ln.base
        words = [sum(any(c.isalnum() for c in w) for w in ln.text.split()) for ln in lines]
        firsts = [ln.text.strip()[:1] for ln in lines]
        self.wordy = len(lines) > 2 and sum(n > 4 for n in words) >= 0.8 * len(lines)
        self.entries = len(lines) > 3 and sum(c.isupper() or c.isdigit() for c in firsts) >= 0.9 * len(lines)
        self.inside = self.wordy and not self.entries and above is not None and _needs_line(
            [above], [own], max(ln.x1 - ln.x0 for ln in lines))


def _beside(work: Work, line, every) -> list:
    """The cells of the row that a line of text is in, from left to right."""
    same = sorted((ln for ln in every if abs(ln.base - line.base) < 0.35 * line.main.height),
                  key=lambda ln: ln.x0)
    at = next((k for k, ln in enumerate(same) if ln is line), None)
    if at is None:
        return [line]
    first = last = at
    while first and _one_row(work, same[first - 1], same[first], every):
        first -= 1
    while last + 1 < len(same) and _one_row(work, same[last], same[last + 1], every):
        last += 1
    if first < at and _names_rows(work, same[first]):
        first += 1
    return same[first:last + 1]


def _interval(work: Work, x: float, y: float) -> tuple | None:
    """The nearest flat lines below and above a place."""
    here = [s for s in _spans(work) if s[1] - 3 <= x <= s[2] + 3]
    low, high = max((s for s in here if s[0] < y), default=None), min(
        (s for s in here if s[0] > y), default=None)
    return (low, high) if low and high else None


def _names_rows(work: Work, line) -> bool:
    """Whether a text in the first column names several rows beside it, that have no lines between them."""
    if work.said.over(_mark(line)):
        return True
    box = _seen(line)
    mid = (box[1] + box[3]) / 2
    if (around := _interval(work, (box[0] + box[2]) / 2, mid)) is None:
        return False
    low, high = around
    text = _between(work, low[0], high[0], max(low[1], high[1]), min(low[2], high[2]))
    if line not in text or _lone(text) is not line or line in _bands(text)[0]:
        return False
    rest = [ln for ln in text if ln is not line]
    middle = (max(ln.base for ln in rest) + min(ln.base for ln in rest)) / 2
    return abs(line.base - middle) < 0.6 * line.main.height and _several(work, rest, low[2], [])


def _ends_early(bands: list, k: int, line) -> bool:
    """Whether the text above a line had room for its first word, so that it starts something new."""
    above = next((c for c in bands[k - 1] if _aligned(c, line)), None)
    if above is None:
        return True
    # Up to the next column, or as far as other lines of this one go.
    ends = [c.x1 for band in bands for c in band if _aligned(c, line)]
    after = [c.x0 for band in bands for c in band if c.x0 > max(line.x1, above.x1) + 1]
    room = min(after, default=0) - line.main.height if after else max(ends)
    return above.x1 + _first_word(line) < room - 0.3 * line.main.height


def _heads(bands: list, guess: bool = False, edge=(None, None)) -> list[bool]:
    """Which of several heights of text begin a row. At the others, the text of its cells goes on.

    Bands are given from the top, each from left to right. A row goes on where fewer cells are filled,
    in line with those above, and something else tells it: less space than there is between rows, a
    word that had no room, a small first letter, a bullet at each row, or the same again and again.
    Lines of one cell are never further apart than rows are. Where text wraps, they are close together.
    edge: how far the text beyond a drawn line is from the first and from the last band, where one ends them.
    """
    out, steps = [True] * len(bands), [up[0].base - low[0].base for up, low in zip(bands, bands[1:])]

    def bullet(ln):
        return bool(_BULLET.match(ln.text))

    def could(head, band):
        if bullet(band[0]) or any(t.number for ln in band for t in spacing.texts(ln)):
            return False        # a number does not go on in the next line, nor does text with a number beside it
        if len(head) == 1:
            return bullet(head[0]) and len(band) == 1 \
                and head[0].x0 + 3 < band[0].x0 < head[0].x0 + 4 * head[0].main.height
        return len(band) < len(head) and all(any(
            min(abs(ln.x0 - c.x0), abs(ln.x1 - c.x1)) < 3 for c in head) for ln in band)

    def hangs(head, more) -> bool:
        """Whether lines stand under the text of an entry that begins with a mark of its own, such as a bullet."""
        if len(head) > 1 and _BULLET.fullmatch(head[0].text.strip()):
            text, at = head[1], head[1].x0
        elif (at := _after_mark(head[0])) is not None:
            text = head[0]          # the mark is so close to the text that both are one line
        else:
            return False
        return all(len(b) == 1 and abs(b[0].x0 - at) < 1.5 and _style(b[0]) == _style(text) for b in more)

    def wraps(k):
        """Whether two heights are as close together as the lines of a text that wraps."""
        return steps[k] < MOST_APART * max(ln.main.height for ln in bands[k] + bands[k + 1])

    def over(k, i):
        """Whether an entry with a bullet has ended: its last line had room for more, and what follows begins anew,
        no closer than the entry is to what stands above it."""
        low = bands[i + 1][0]
        return i > k > 0 and bullet(bands[k][0]) and steps[i] > 0.95 * steps[k - 1] and not low.text.strip()[:1].islower() \
            and _ends_early(bands, i + 1, low)
    runs, k = [], 0
    while k < len(bands):
        n = 0
        while k + n + 1 < len(bands) and could(bands[k], bands[k + n + 1]) and not over(k, k + n) and not (
                n and wraps(k + n - 1) and not wraps(k + n)):
            n += 1
        runs.append((k, n))
        k += n + 1
    same = Counter((n, tuple(_style(b[0]) for b in bands[k + 1:k + n + 1])) for k, n in runs)

    def goes_on(k, n):
        head, more = bands[k], bands[k + 1:k + n + 1]
        # A heading has no more than a date beside it. The first line of a paragraph can be stored in pieces.
        if (len(head) < 3 or not guess) and _paragraph(head, more) or _under_all(head, more):
            return False
        inner = max(steps[k:k + n])
        around = [steps[i] for i in (k - 1, k + n) if 0 <= i < len(steps)]
        one = all(len(b) == 1 or b[0].x0 > head[0].x0 + 3 for b in more)
        if not guess:
            # Sure is what is closer together than the rows are, what hangs under the text of an entry that has a
            # mark of its own, and what goes on in small letters after a line that had no room for more. One of the
            # last two alone, or a number at the start of a text, is also there where a row has one filled cell,
            # under a heading, and in running text.
            around += [e for e, at in zip(edge, (k == 0, k + n == len(bands) - 1)) if e and at]
            if one and around and inner < 0.87 * min(around) or hangs(head, more):
                return True
            return not head[0].text.strip()[:1].islower() and all(
                len(b) == 1 and wraps(k + j) and b[0].text.strip()[:1].islower() and not _ends_early(bands, k + j + 1, b[0])
                for j, b in enumerate(more))
        if bullet(head[0]):
            return True
        if around and inner > 1.25 * min(around):
            return False
        if one and around and inner < 0.87 * min(around):
            return True
        words = [ln.text.strip() for b in more[:1] for ln in b]
        if wraps(k) and (all(w[:1].islower() for w in words) and not head[0].text.strip()[:1].islower()
                         or all(not _ends_early(bands, k + 1, ln) for ln in more[0])):
            return True
        times = same[n, tuple(_style(b[0]) for b in more)]
        after = steps[k + n] if k + n < len(steps) else inner
        return one and times > 1 and times >= 0.6 * len(runs) and inner <= 1.05 * after
    for k, n in runs:
        if n and goes_on(k, n):
            out[k + 1:k + n + 1] = [False] * n
    return out


def _after_mark(line) -> float | None:
    """Where the text of a line begins behind the bullet that it starts with, if it starts with one. A number or a
    letter is no such mark: names and headings begin with them too."""
    shown = [c for c in line.chars if not c.text.isspace()]
    if len(shown) > 1 and shown[0].text in _MARKS and shown[1].x0 - shown[0].x1 > 0.15 * line.main.height:
        return shown[1].x0
    return None


def _under_all(head: list, more: list) -> bool:
    """Whether the lines below a row are as wide as all of it together. Then they are one text with it, whose first
    line is stored in pieces, and no cell of the row that goes on."""
    if len(head) < 2 or any(len(b) > 1 for b in more):
        return False
    left, right = min(c.x0 for c in head), max(c.x1 for c in head)
    return min(b[0].x0 for b in more) < left + 3 and max(b[0].x1 for b in more) > right - 1.5 * head[0].main.height


def _paragraph(head: list, more: list) -> bool:
    """Whether lines below a row are a paragraph that belongs to it as to a heading."""
    if len(more) < 2 or any(len(b) > 1 for b in more):
        return False
    lines = [b[0] for b in more]
    wide = max(ln.x1 - ln.x0 for ln in lines)
    above = next((c for c in head if _aligned(c, lines[0])), None)
    return sum(len(ln.text.split()) > 4 for ln in lines) * 2 > len(lines) and all(
        _needs_line([up], [low], wide) for up, low in zip(lines, lines[1:])) and not (
            above is not None and _needs_line([above], [lines[0]], wide))


class _Division(NamedTuple):
    """A row that was found from how regular the text around it is spaced."""
    lines: list
    left: float         # the columns of its table, also those that are empty in this row
    right: float
    step: float         # from the last line of a row to the first one of the next


def _divided(work: Work, line, every: list) -> _Division | None:
    """The row of a line of text, from how regular the text around it is divided into rows, if that is clear."""
    if id(line) not in work.divided:
        work.divided[id(line)] = _divide(work, line, every)
    return work.divided[id(line)]


def _divide(work: Work, line, every: list) -> _Division | None:
    size, spans = line.main.height, _spans(work)
    near = [t for ln in every if abs(ln.base - line.base) < 35 * size for t in spacing.texts(ln)]
    bands = spacing.heights(near)

    def ends(up, low, columns):
        """Whether a line is between two heights."""
        left, right = min(c[0] for c in columns), max(c[1] for c in columns)
        k = bisect_left(spans, (low[0].base,))
        return any(s[1] < right and left < s[2] for s in spans[k:bisect_left(spans, (up[0].base,))])
    at = next((k for k, band in enumerate(bands) if any(t.line is line for t in band)), None)
    if at is None:
        return None         # nothing of it has a width
    block = spacing.Block(bands, at, ends)
    if len(block.columns) < 2 or len(block.bands) < 2 or _names_rows(work, line):
        return None
    if (found := spacing.Ways(block).around(block.at)) is None:
        return None
    top = bands.index(next(band for band in bands if band[0] is block.bands[0][0][1]))
    own = block.bands[found.first:found.last + 1]
    # Cells that stand in the middle of their row share no height with each other. That they do stand like that says
    # as much as a height that two of them share.
    centred = found.last > found.first and all(len(band) < 2 for band in own) and {
        id(ln) for ln in _centred(work, line, every)} == {id(t.line) for band in own for _, t in band}
    if not block.shows_table(found, bands[top - 1] if top and bands[top - 1][0].base - bands[top][0].base < 4 * size else [],
                             centred):
        return None
    first, last = found.first, found.last
    own = [(c, t) for band in block.bands[first:last + 1] for c, t in band]
    if len({c for c, _ in own}) < 2 and not any(len(band) > 1 for band in block.bands[last + 1:]):
        # The only cell with text in a last row is as wide as others. If not, it is a list or a paragraph.
        others = [t.right - t.left for band in block.bands[:first] + block.bands[last + 1:] for c, t in band if c == own[0][0]]
        if max(t.right - t.left for _, t in own) > 1.1 * max(others, default=0.0):
            return None
    # Columns of one table have text at one height somewhere. Text of another column of the page, which stands
    # between the heights of a table beside it, has none with it.
    mine = sorted({c for c, _ in own})
    if any(not any({a, b} <= dict(band).keys() for band in block.bands) for a, b in zip(mine, mine[1:])):
        return None
    for c in range(len(block.columns) - 1):         # they could be columns of a page as well
        both = [(cells[c].line, cells[c + 1].line) for band in block.bands if {c, c + 1} <= (cells := dict(band)).keys()]
        if both and (pair := min(both, key=lambda p: abs(p[0].base - line.base)))[0] is not pair[1] \
                and not _one_row(work, *pair, every, not found.apart):
            return None
    lines = list({id(t.line): t.line for _, t in sorted(own, key=lambda t: t[0])}.values())
    if lines[0] is not line and _names_rows(work, lines[0]):
        lines = lines[1:]
    table = [t for band in block.bands[found.table[0]:found.table[1] + 1] for _, t in band]
    return _Division(lines, min(t.left for t in table), max(t.right for t in table), found.step)


def _centred(work: Work, line, every: list) -> list:
    """The row of a line of text if its cells stand in the middle of the row's height, or nothing.

    One of them wraps to more lines than another one then, both have their middle at the same height,
    and nothing else is between the first and the last of these lines. Lines of two paragraphs beside
    each other can be like that by chance, but there the text goes on above or below.
    """
    size, spans = line.main.height, _spans(work)
    near = sorted((ln for ln in every if abs(ln.base - line.base) < MOST_IN_CELL * MOST_APART * size), key=lambda ln: -ln.base)
    if len(near) > MOST_IN_ROW:
        return []

    def wrapped(ln, among=None) -> list:
        """All lines of the cell that a line of text is in: as far apart as each other, and full."""
        column = [o for o in (near if among is None else among) if o is ln or _aligned(o, ln) and _style(o) == _style(ln)]
        wide = max(o.x1 - o.x0 for o in column) - 0.3 * size
        steps = [up.base - low.base if up.x1 - up.x0 + _first_word(low) > wide and not spacing.entry(up.text.strip(), low.text.strip())
                 else 0.0 for up, low in zip(column, column[1:])]
        first = last = next(k for k, o in enumerate(column) if o is ln)
        step = min((s for s in steps[max(0, first - 1):first + 1] if 0.35 * size < s < MOST_APART * size), default=0.0)
        while step and first and abs(steps[first - 1] - step) < 0.3:
            first -= 1
        while step and last < len(steps) and abs(steps[last] - step) < 0.3:
            last += 1
        return column[first:last + 1]

    def middle(cell):
        return (cell[0].base + cell[-1].base) / 2

    def goes_on(cell) -> bool:
        """Whether its column goes on above or below it: with a line as close as its own lines are, or nearly so
        where the next word had no room. A drawn line ends it."""
        step, wide = cell[0].base - cell[-1].base, max(ln.x1 - ln.x0 for ln in cell) - 0.3 * size
        step /= max(1, len(cell) - 1)
        for o in near if step else ():
            for up, low in ((o, cell[0]), (cell[-1], o)):
                gap = up.base - low.base
                if 0.35 * size < gap < 1.25 * step and min(up.x1, low.x1) > max(up.x0, low.x0) and (
                        gap < step + 0.3 or len(up.text.split()) > 3 and up.x1 - up.x0 + _first_word(low) > wide) and not any(
                        s[1] < up.x1 and up.x0 < s[2] for s in spans[bisect_left(spans, (low.base,)):bisect_left(spans, (up.base,))]):
                    return True
        return False
    y = middle(own := wrapped(line))
    cells = {id(c[0]): c for c in [own, *(wrapped(ln) for ln in near if abs(ln.base - y) < 0.6 * MOST_APART * size)]
             if abs(middle(c) - y) < 0.6}
    most = max(cells.values(), key=len)
    if len({len(c) for c in cells.values()}) < 2 or len(most) > MOST_IN_CELL or any(map(goes_on, cells.values())):
        return []
    row = [ln for c in cells.values() for ln in c]
    names = {id(ln) for ln in row}
    rest = [ln for ln in near if id(ln) not in names and most[-1].base - 0.35 * size < ln.base < most[0].base + 0.35 * size]
    if rest:
        return []
    # In a table, the other cells of that column that wrap have a cell of the row's other columns at their middle as
    # well. Beside a form or beside running text, a note has text beside it, but not there: only this one stands
    # like that, by chance. A cell of one line says nothing, and neither does text with nothing beside it, such as
    # a paragraph below the table. Each cell is judged with all its lines, so with more of the page than `near`, and
    # not at all where even that could cut it.
    reach = 2 * MOST_IN_CELL * MOST_APART * size
    wider = sorted((ln for ln in every if abs(ln.base - line.base) < reach), key=lambda ln: -ln.base)
    spots = [(min(o.x0 for o in c), max(o.x1 for o in c)) for c in cells.values() if c is not most]
    seen, alone, paired = set(names), 0, 0
    for o in wider:
        if id(o) in seen or not _aligned(o, most[0]) or _style(o) != _style(most[0]):
            continue
        cell = wrapped(o, wider)
        seen |= {id(x) for x in cell}
        if len(cell) < 2 or any(abs(x.base - line.base) > reach - MOST_APART * size for x in (cell[0], cell[-1])):
            continue
        beside = [wrapped(x, wider) for x in wider if id(x) not in seen and any(x.x0 < b and a < x.x1 for a, b in spots)
                  and cell[-1].base - 0.35 * size < x.base < cell[0].base + 0.35 * size]
        if any(abs(middle(c) - middle(cell)) < 0.6 for c in beside):
            paired += 1
        elif beside:
            alone += 1
    return row if paired or not alone else []


def _cells(work: Work, line, every) -> list:
    """The text of the row that a line of text is in, with all the lines that its cells wrap to."""
    if key := work.said.row(_mark(line)):
        return [ln for ln in every if work.said.row(_mark(ln)) == key
                and (ln is line or not work.said.over(_mark(ln)))]
    if work.guess:
        if found := _divided(work, line, every):
            return found.lines
        if row := _centred(work, line, every):
            return row
    spans = _spans(work)

    def next_to(band, way, wide):
        """(the nearest band above or below, as far as some other text reaches; how far it is if a drawn line is
        between them, which ends the bands)"""
        a, b, y = min(ln.x0 for ln in wide), max(ln.x1 for ln in wide), band[0].base
        size = band[0].main.height
        found = min((ln for ln in every if 0.35 * size < (ln.base - y) * way < 4 * size
                     and min(ln.x1, b) > max(ln.x0, a)), key=lambda ln: abs(ln.base - y), default=None)
        if found is None:
            return [], None
        low, high = sorted((y, found.base))
        if any(low < s[0] < high and s[1] < b and a < s[2] for s in spans):
            return [], high - low
        return _beside(work, found, every), None
    mine = _beside(work, line, every)
    bands, at, edge = [mine], 0, [None, None]
    for _ in range(MOST_BESIDE):
        band, edge[0] = next_to(bands[0], 1, bands[0])
        if not band:
            break
        bands.insert(0, band)
        at += 1
    wide = [ln for band in bands for ln in band] if at else mine
    for _ in range(MOST_BESIDE):
        band, edge[1] = next_to(bands[-1], -1, wide)
        if not band:
            break
        bands.append(band)
    heads = _heads(bands, work.guess, edge)
    first, last = at, at
    while first and not heads[first]:
        first -= 1
    while last + 1 < len(bands) and not heads[last + 1]:
        last += 1
    row = [ln for band in bands[first:last + 1] for ln in band]
    if last - first > 1:        # columns of a page have text of their own beside most of its lines
        names, left, right = {id(ln) for ln in row}, min(ln.x0 for ln in row) - 3, max(ln.x1 for ln in row) + 3
        beside = {round(ln.base) for ln in every if id(ln) not in names and left < ln.x0 and ln.x1 < right}
        if 2 * sum(any(round(band[0].base) + d in beside for d in (-1, 0, 1)) for band in bands[first:last + 1]) > last - first + 1:
            return [line]
    return row


def _plain(work: Work, line) -> Row | None:
    """The row that stands on one baseline, as in a list or a table without borders."""
    size, every = line.main.height, _level(work)
    mine = _cells(work, line, every)
    found = work.divided.get(id(line)) if work.guess else None
    left, right = min(ln.x0 for ln in mine), max(ln.x1 for ln in mine)
    first, last = max(ln.base for ln in mine), min(ln.base for ln in mine)
    if found:
        left, right = min(left, found.left), max(right, found.right)
    # Only what is beside it without another column in between.
    names = {id(ln) for ln in mine}
    others = [ln for ln in every if min(ln.x1, right) - max(ln.x0, left) > 0 and id(ln) not in names]
    under = [ln for ln in others if ln.base < last - 0.35 * size]
    above = [ln for ln in others if ln.base > first + 0.35 * size]
    steps = [s for s in (last - max((ln.base for ln in under), default=last), min((ln.base for ln in above), default=first) - first)
             if 0.9 * size < s < 4 * size]
    if found and found.step:
        steps = [found.step]
    elif len(steps) == 2 and not any(a.x1 < b.x0 for a in mine for b in mine):
        # A heading can be closer than the next entry. More than the text right next to it says nothing about one line.
        alike = [_as_rows(mine, [ln for ln in others if abs(ln.base - y) < 0.35 * size])
                 for y in (last - steps[0], first + steps[1])]
        steps = [s for s, n in zip(steps, alike) if n == max(alike)]
    elif len(steps) == 2:       # a heading can be closer than the next row, and what follows a table further away
        (less, a, where, _), (more, b, _, next_) = sorted((
            (_likeness(mine, row := _next_row(some, way, mine)), s, way, row)
            for some, way, s in ((under, -1, steps[0]), (above, 1, steps[1]))), key=lambda found: found[:2])
        if less != more:        # a total has the same columns as well, but some space above it
            closer = less[0] == more[0] > 1 and b > 1.25 * a
            if closer and where > 0:
                # A heading above the row is closer than the next row. That says nothing if the rows below show
                # that they are as far apart as this one is from the next. With one row below, it could be a total.
                ends = min(ln.base for ln in _cells(work, next_[0], every))
                after = max((ln.base for ln in under if ln.base < ends - 0.35 * size), default=None)
                closer = after is None or abs(ends - after - b) > 1.0
            steps = [a if closer else b]
    step = min(steps, default=1.35 * size)
    bottom = last - 0.3 * size - max(0.0, (step - 1.25 * size) / 2)
    pitch = first - last + step
    top = bottom + pitch
    over, below, a, b, pads = _next_to_shade(work, mine)    # their limits are those of this row as well
    if pads:
        top = first + pads[0] if over is None else over
        bottom = last - pads[1] if below is None else below
        pitch, left, right = top - bottom, min(left, a), max(right, b)
    # The line that ends a table is not part of its last row, nor the one above of its first.
    for y, a, b, thick in _spans(work):
        if a < right and left < b and all(v is None or abs(y - v) > 1.5 for v in (over, below)):
            if bottom - 2 < y < last - 0.1 * size:
                bottom = max(bottom, y + thick / 2 + 1.6)
            elif first + 0.7 * size < y < top + 2:
                top = min(top, y - thick / 2 - 1.6)
    row = _inside(work, Row(top, bottom, left, right, pitch), bottom - 1.5, top - 1.0)
    row.lines = [ln for ln in row.lines if id(ln) in names] or [line]
    return _widen(work, row)


def _likeness(lines: list, others: list) -> tuple[int, int]:
    """In how many columns of a row other text stands, and in how many of them it looks the same too.

    The heading of a table has all its columns, in another style. Text below it begins like one of them."""
    here, there = ([a for a in some if any(_aligned(a, b) for b in rest)] for some, rest in ((lines, others), (others, lines)))
    return min(len(here), len(there)), min(_as_rows(here, there), _as_rows(there, here))


def _as_rows(lines: list, others: list) -> int:
    """How many cells of a row have text above or below them that looks the same."""
    return sum(any(_aligned(ln, o) and _style(ln) == _style(o) for o in others) for ln in lines)


def _next_to_shade(work: Work, lines: list) -> tuple:
    """(upper limit, lower limit, left, right, pads) of a row without a background, from the rows next to it that
    have one. None for a limit that they do not tell. pads: how much is free over and under the text in a row."""
    left, right, size = min(ln.x0 for ln in lines), max(ln.x1 for ln in lines), lines[0].main.height
    labels = _spans(work) and work.scene.labels
    boxes = [p.box for p in work.scene.pieces if _boxlike(p) and len(p.style) > 2 and p.style[1]
             and 6 < p.box[3] - p.box[1] < TALL and id(p) not in labels]
    limits, sides, pads = [], [], None
    for way in (1, -1):
        side, base = (1, max(ln.base for ln in lines)) if way > 0 else (3, min(ln.base for ln in lines))
        gap = min((g for b in boxes if b[0] < right and left < b[2]
                   and (0.5 * size if way > 0 else 0) < (g := (b[side] - base) * way) < 2.2 * size), default=None)
        limits.append(None)
        if gap is None:
            continue
        y = base + gap * way
        row = [b for b in boxes if abs(b[side] - y) < 1.5]
        a, b, far = min(b[0] for b in row), max(b[2] for b in row), min((b[4 - side] for b in row), key=lambda v: abs(v - y))
        text = [ln for ln in _level(work) if min(y, far) < _middle(ln) < max(y, far) and a < (ln.x0 + ln.x1) / 2 < b]
        # The text in it stands as this does. A line between the two ends a table.
        if a < left + 2 and b > right - 2 and any(_aligned(o, ln) for o in text for ln in lines) and abs(gap - (
                far - max(ln.base for ln in text) if way > 0 else min(ln.base for ln in text) - far)) < 1.6 \
                and not any(p.kind == "line" and p.box[0] < right and left < p.box[2]
                            and abs(p.box[1] + p.box[3] - 2 * y) < 4 for p in work.scene.pieces):
            limits[-1] = y
            sides += [a, b]
            pads = max(y, far) - max(ln.base for ln in text), min(ln.base for ln in text) - min(y, far)
    return *limits, min(sides, default=left), max(sides, default=right), pads


def name(row: Row) -> str:
    """What people call it: a row has cells or lines around it, other text just stands there."""
    return "row" if row.ruled or len(row.lines) > 1 else "text line"


def find(work: Work, item=None, line=None) -> Row | None:
    """The row that a drawn line, a box or a line of text belongs to."""
    if line is not None:
        if abs(line.angle) > 0.01:
            return None
        line = line.host or line
        row = _ruled(work, _seen(line), line)
        if row is None and (beside := _merged(work, line)) is not None:
            row = next((r for ln in beside if (r := _ruled(work, _seen(ln), ln))), None)
            return row and _labelled(work, row)
        if row is None:         # the label of a field has no lines around itself
            row = next((r for ln in _beside(work, line, _level(work)) if ln is not line
                        and (r := _ruled(work, _seen(ln), ln))
                        and r.bottom <= line.base + 0.25 * line.main.height <= r.top), None)
        return _labelled(work, row) if row else _open_end(work, _plain(work, line), line)
    if item.kind == "line" and item.flat:
        row = _ruled(work, item.box)
        return _labelled(work, row) if row else None
    if item.kind == "box":
        inside = [ln for ln in _level(work) if item.box[0] - 1 <= (ln.x0 + ln.x1) / 2 <= item.box[2] + 1
                  and item.box[1] <= ln.base + 1 <= item.box[3]]
        row = _ruled(work, _seen(inside[0]), inside[0]) if inside else None
        # The frame of a table belongs to all of its rows.
        return _labelled(work, row) if row and row.top - row.bottom > 0.8 * (
            item.box[3] - item.box[1]) else None
    return None


def _labelled(work: Work, row: Row) -> Row:
    """Add what stands beside the lines around a row, like the label of a field, or a bullet."""
    every, names = _level(work), {id(ln) for ln in row.lines}
    band = [ln for ln in every if id(ln) not in names and row.bottom <= ln.base + 0.25 * ln.main.height
            <= row.top and any(abs(ln.base - o.base) < 0.35 * ln.main.height for o in row.lines)]
    for way in (1, -1):
        for ln in sorted((ln for ln in band if (ln.x0 - row.right if way > 0 else row.left - ln.x1) > -3),
                         key=lambda ln: ln.x0 * way):
            around = _interval(work, (ln.x0 + ln.x1) / 2, ln.base + 1)
            if around and around[1][0] - around[0][0] > row.pitch + 3:
                break           # its own cell reaches over more than this row
            near = min(row.lines, key=lambda o: (abs(o.base - ln.base) > 0.35 * ln.main.height,
                                                 max(o.x0 - ln.x1, ln.x0 - o.x1)))
            if not _one_row(work, near, ln, every):
                break
            row.lines.append(ln)
            row.left, row.right = min(row.left, ln.x0), max(row.right, ln.x1)
    return _widen(work, row)


def _merged(work: Work, line) -> list | None:
    """Text beside a cell that reaches over several rows, at the height of its text."""
    box = _seen(line)
    left, right = _sides(work.scene.pieces, box)
    if left is None or right is None:
        return None
    mid, x = (box[1] + box[3]) / 2, (box[0] + box[2]) / 2
    spans = _spans(work)
    here = [s[0] for s in spans if s[1] - 3 <= x <= s[2] + 3]
    low, high = max((y for y in here if y < mid), default=None), min(
        (y for y in here if y > mid), default=None)
    if low is None or high is None or not any(low + 3 < s[0] < high - 3 and (
            abs(s[1] - right) < 3 or abs(s[2] - left) < 3) for s in spans):
        return None
    return sorted((ln for ln in _level(work) if ln is not line and low < ln.base < high
                   and not left - 1 <= (ln.x0 + ln.x1) / 2 <= right + 1),
                  key=lambda ln: abs(ln.base - line.base))[:1]


# ------------------------------------------------------------------------- space

def _same_words(a: str, b: str) -> bool:
    plain = re.compile(r"\d+")
    return plain.sub("#", a.strip()) == plain.sub("#", b.strip())


def _floor(work: Work, cut: float) -> float:
    """The height below which nothing moves: the top of the footer, or the page's margin."""
    page, doc = work.pt.box, work.doc
    high, text = page[3] - page[1], _level(work)
    zone = [ln for ln in text if ln.base < page[1] + 0.18 * high and ln.base < cut]
    if not zone:
        return page[1] + EDGE
    other = next((p for p in (work.page + 1, work.page - 1) if 0 <= p < doc.page_count), None)
    twins = [ln for ln in doc.page_text(other).lines if ln.text.strip()] if other is not None else []

    def twin(ln):
        return any(abs(ln.base - t.base) < 1.5 and _same_words(ln.text, t.text) for t in twins)

    def apart(ln):
        above = [o.base for o in text if o.base > ln.base + 1]
        return above and min(above) - ln.base > 2.6 * ln.main.height and not _in_step(text, ln)
    foot = [ln for ln in zone if ln.base < page[1] + 0.13 * high and twin(ln)]
    while foot and _in_step(text, top := max(foot, key=lambda ln: ln.base)):
        foot = [ln for ln in foot if ln.base < top.base - 1]       # a table that goes on over the pages
    if not foot:
        # The last line or two of a page, with a clear gap above them, in the outermost part.
        for ln in sorted((z for z in zone if z.base < page[1] + 0.085 * high), key=lambda z: -z.base):
            if apart(ln):
                foot = [z for z in zone if z.base <= ln.base + 1]
                break
    if not foot:
        # Further up, only what is the very last line and looks like the number of the page.
        last = min(zone, key=lambda z: z.base)
        if apart(last) and sum(abs(z.base - last.base) < 2 for z in zone) == 1 and (
                twin(last) if twins else _PAGE.fullmatch(last.text.strip())):
            foot = [last]
    if not foot:
        return page[1] + EDGE
    top = max(_seen(ln)[3] for ln in foot)
    for y, _, _, t in _spans(work):         # the line that a footer hangs on
        if top - 1 < y < top + 14:
            top = max(top, y + t)
    return top + 1.0


def _in_step(text: list, line) -> bool:
    """Whether a line of text is one more row of the table or the list above it."""
    size = line.main.height
    band = [ln for ln in text if abs(ln.base - line.base) < 0.35 * size]
    above: list[float] = []
    for ln in sorted((ln for ln in text if ln.base > line.base + 0.35 * size), key=lambda ln: ln.base):
        if any(_aligned(ln, b) for b in band) and (not above or ln.base > above[-1] + 1):
            above.append(ln.base)
            if len(above) > 1:
                break
    if not above or above[0] - line.base > 4 * size:
        return False
    near = [ln for ln in text if abs(ln.base - above[0]) < 1]
    cells = sum(any(_aligned(b, ln) for ln in near) for b in band)
    return cells > 1 and above[0] - line.base < 3.2 * size \
        or len(above) > 1 and abs(above[1] - 2 * above[0] + line.base) < 0.8


class _Cover:
    """Parts of the width of the page."""

    def __init__(self):
        self.starts: list[float] = []
        self.ends: list[float] = []

    def add(self, a: float, b: float):
        i, k = bisect_left(self.ends, a), bisect_right(self.starts, b)
        if i < k:
            a, b = min(a, self.starts[i]), max(b, self.ends[k - 1])
        self.starts[i:k], self.ends[i:k] = [a], [b]

    def remove(self, a: float, b: float):
        parts = [(s, e) for s, e in zip(self.starts, self.ends) for s, e in ((s, min(e, a)), (max(s, b), e))
                 if s < e]
        self.starts, self.ends = [s for s, _ in parts], [e for _, e in parts]

    def holds(self, a: float, b: float) -> bool:
        """Whether something from a to b stands in it by more than its edge."""
        i = bisect_right(self.ends, a + 1)
        return i < len(self.starts) and self.starts[i] < b - 1


def _together(work: Work, things: list, boxes) -> list[int]:
    """The number of a group for each thing: what touches moves together, and so do cells of a row."""
    of, count = [-1] * len(things), 0
    left = np.ones(len(things), bool)
    beside: dict[int, list[int]] = {}
    index = {id(t): i for i, (t, _) in enumerate(things)}
    every = _level(work)
    text = sorted((t for t, _ in things if hasattr(t, "chars") and t.text.strip() and not t.host
                   and abs(t.angle) < 0.01), key=lambda ln: (-ln.base, ln.x0))
    bands = _bands(text)
    for band in bands:
        for a, b in zip(band, band[1:]):
            if _one_row(work, a, b, every):
                beside.setdefault(index[id(a)], []).append(index[id(b)])
                beside.setdefault(index[id(b)], []).append(index[id(a)])
    # Cells in the middle of the height of their row share no height with the lines of a cell beside them that wraps.
    for k, band in enumerate(bands):
        if len(band) == 1 and any(_beside_each_other(band[0], o) for near in bands[max(0, k - 1):k + 2] for o in near):
            row = [index[id(ln)] for ln in _centred(work, band[0], every) if id(ln) in index]
            for i in row[1:]:
                beside.setdefault(row[0], []).append(i)
                beside.setdefault(i, []).append(row[0])
    for i in range(len(things)):
        if of[i] >= 0:
            continue
        todo, left[i] = [i], False
        while todo:
            k = todo.pop()
            of[k] = count
            x0, y0, x1, y1 = boxes[k]
            near = left & (boxes[:, 0] <= x1 + 1) & (boxes[:, 2] >= x0 - 1) \
                & (boxes[:, 1] <= y1 + 1) & (boxes[:, 3] >= y0 - 1)
            found = [*np.nonzero(near)[0].tolist(), *(b for b in beside.get(k, ()) if left[b])]
            left[found] = False
            todo += found
        count += 1
    return of


def _reaching(work: Work, row: Row) -> list[tuple]:
    """(things, share of the way that they go) for the cells beside a row that reach over more rows.

    What stands in the middle of such a cell stays there when a row of it comes or goes.
    """
    names, said, found = {id(t) for t in (*row.pieces, *row.lines, *row.turned)}, work.said, {}
    key = next((k for ln in row.lines if (k := said.row(_mark(ln)))), None)
    wide = 0.5 * (row.right - row.left)

    def under_all(s):
        return min(s[2], row.right) - max(s[1], row.left) > wide
    inner = [s for s in _spans(work) if under_all(s)]
    for t, b in (*((ln, _seen(ln)) for ln in _level(work)), *_upright(work),
                 *((p, p.box) for p in work.scene.pieces if p.kind == "picture")):
        if id(t) in names or b[1] > row.top + TALL or b[3] < row.bottom - TALL:
            continue
        around, text = _interval(work, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2), hasattr(t, "chars")
        low, high = (around[0][0], around[1][0]) if around and all(map(under_all, around)) else (0, 0)
        if low <= row.bottom + 3 and high >= row.top - 3 and high - low > row.top - row.bottom + 6 and (
                any(low + 3 < s[0] < high - 3 for s in inner) or text and abs(t.angle) < 0.01
                and _names_rows(work, t)):
            found.setdefault((low, high), []).append((t, b))
        elif text and key and key in (rows_ := said.over(_mark(t))):
            beside = [_seen(ln) for ln in _level(work) if said.row(_mark(ln)) in rows_
                      and not said.over(_mark(ln))]
            found.setdefault((min(o[1] for o in beside), max(o[3] for o in beside)), []).append((t, b))
    out = []
    for (low, high), things in found.items():
        cells: list[list] = []
        for t, b in sorted(things, key=lambda x: x[1][0]):
            if cells and b[0] < cells[-1][0]:
                cells[-1][0] = max(cells[-1][0], b[2])
                cells[-1][1].append((t, b))
            else:
                cells.append([b[2], [(t, b)]])
        for _, cell in cells:
            over, under = high - max(b[3] for _, b in cell), min(b[1] for _, b in cell) - low
            size = max((t.main.height for t, _ in cell if hasattr(t, "chars")), default=10.0)
            near = max(0.35 * size + 1.5, 1.2 * min(over, under))       # nearer to the middle than to an edge
            share = 0.5 if abs(over - under) < near else 0.0 if over < under else 1.0
            out.append(([t for t, _ in cell], share))
    return out


class _Below:
    """What is below a row, and which of it moves when the row comes or goes."""

    def __init__(self, work: Work, row: Row, by: float, floor: float):
        self.work, self.row, self.by, self.floor = work, row, by, floor
        self.size = max((ln.main.height for ln in row.lines), default=10.0)
        self.labels = _reaching(work, row)
        cut, page = row.cut, work.pt.box
        own = {id(t) for t in (*row.pieces, *row.lines, *row.turned)}
        own |= {id(ln) for ln in work.pt.lines if ln.host is not None and id(ln.host) in own}
        own |= {id(t) for things, _ in self.labels for t in things} | _behind(work)
        self.low, self.tall, rest = [], [], []
        for p in work.scene.pieces:
            x0, y0, x1, y1 = p.box
            if id(p) in own:
                continue
            if y1 <= floor and y0 < floor - 0.5:
                rest.append((p, p.box))
            # The background of the next row can reach under the line between the two.
            elif y1 <= cut + (2.0 if y1 - y0 > 4 else 0.6):
                self.low.append((p, p.box))
            elif (y0 < cut + 2 and y1 > row.top + 2 or y0 < cut - 1 < y1 - 1) \
                    and y0 >= floor - 0.5 and y1 - y0 <= 0.93 * (page[3] - page[1]):
                self.tall.append(p)     # not a frame around the page, and not the paper
            else:
                rest.append((p, p.box))
        for ln in work.pt.lines:
            if any(c.op for c in ln.chars) and id(ln) not in own:
                b = _seen(ln)
                (self.low if floor < (b[1] + b[3]) / 2 < cut else rest).append((ln, b))
        self.rest = rest
        self.boxes = np.array([b for _, b in self.low], float).reshape(-1, 4)
        self.of = _together(work, self.low, self.boxes)
        self.moves: set[int] = set()        # groups
        self.grows: list = []
        self.end = self._end()
        self.loose = [p for p in self.tall if self._has_room(p)]
        self._reach()
        if by > 0:
            self._stay()

    def _end(self) -> float:
        """Where the list, the table or the paragraph ends that the row is in."""
        row = self.row
        own = [_seen(ln) for ln in row.lines] + [p.box for p in row.pieces]
        top, at = max(b[3] for b in own), min(b[1] for b in own)

        def in_it(b):
            return b[0] < row.right + 2 and b[2] > row.left - 2
        under = sorted(((t, b) for t, b in self.low if in_it(b)), key=lambda t: -t[1][3])
        gaps = [b[1] - top for _, b in self.rest if in_it(b) and b[1] > top - 1]
        gaps = [max(0.0, g) for g in (min(gaps, default=None), at - under[0][1][3] if under else None)
                if g is not None]
        usual = max(0.7 * self.size, 1.3 * min(gaps, default=0.0) + 1, 0.0 if row.ruled else self._to_next())
        walls, posts = self._grid() if row.ruled else ([], [])
        for t, b in under:
            if b[3] < at:
                found = self._in_table(walls, posts, at, b, hasattr(t, "chars"))
                if found is False or found is None and at - b[3] > usual:
                    break
            at = min(at, b[1])
        return at

    def _grid(self) -> tuple[list[float], list[tuple]]:
        """(heights of the lines between rows, upright lines beside the cells: (lower end, upper end))."""
        row = self.row
        walls = sorted(s[0] for s in _spans(self.work) if min(s[2], row.right) - max(s[1], row.left)
                       > 0.6 * (row.right - row.left))
        sides = [(x, p.box[1], p.box[3]) for p in self.work.scene.pieces if p.box[3] - p.box[1] > 4
                 for x in ((p.box[0],) if p.kind == "line" and p.box[2] - p.box[0] < 4 else
                           (p.box[0], p.box[2]) if _boxlike(p) and len(p.style) > 2 and p.style[2] else ())]
        own = [x for x, low, high in sides if row.left - 3 < x < row.right + 3
               and low < row.bottom + 2 and high > row.top - 2]
        return walls, [(low, high) for x, low, high in sides if any(abs(x - o) < 2 for o in own)]

    def _to_next(self) -> float:
        """How much is empty between the row and the next one, if text shows that it is one."""
        row, size = self.row, self.size
        text = [t for t, _ in self.low if hasattr(t, "chars") and any(_aligned(t, ln) for ln in row.lines)]
        first = min((ln.base for ln in row.lines), default=0.0)
        text = _bands([t for t in text if t.base < first - 0.5 * size])
        if not text or not _as_rows(row.lines, text[0]):
            return 0.0
        gap = min(_seen(ln)[1] for ln in row.lines) - max(_seen(ln)[3] for ln in text[0])
        above = [ln for ln in _level(self.work) if any(_aligned(ln, o) for o in row.lines) and ln.base > row.top]
        near = _bands(above)[-1] if above else []
        steps = len(text) > 1 and _as_rows(text[0], text[1]) and abs(
            max(ln.base for ln in row.lines) - 2 * text[0][0].base + text[1][0].base) < 1.5
        return gap + 1 if steps or _as_rows(row.lines, text[0]) > 1 \
            or gap < 1.3 * size and near and not _as_rows(row.lines, near) else 0.0

    def _in_table(self, walls: list[float], posts: list[tuple], foot: float, b: tuple, text: bool) -> bool | None:
        """Whether something that comes next below a height is in a row of the same table, as the lines
        around the rows show it. None if they do not tell."""
        row, k = self.row, bisect_left(walls, foot - 1.5)
        if k == len(walls):
            return None
        middle = (b[1] + b[3]) / 2 if text else (foot + b[3]) / 2
        if posts and not any(low < middle < high for low, high in posts):
            return False
        tall, top, below = row.top - row.bottom, walls[k], text and abs(walls[k] - foot) < 1.5

        def rows_in(high, low):
            """How many cells of a row that is not much higher have text in the same columns here."""
            return _as_rows(row.lines, _between(self.work, low, high, row.left, row.right)) \
                if high - low < 1.6 * tall + 2 else 0
        if k and top - walls[k - 1] < TALL and b[3] > walls[k - 1] - 2:     # there is a line below as well
            low = walls[k - 1]
            if posts or abs(top - low - tall) < 1.5 or rows_in(top, low) \
                    or (below or not text) and _as_rows(row.lines, _between(
                        self.work, low, top, row.left, row.right)) > 1 \
                    or k > 1 and rows_in(low, walls[k - 2]) >= min(2, len(row.lines)):      # a heading between rows
                return True
        if not below:
            return None
        # Below the last line can be one more row. It has text in the same columns.
        inside = [ln for ln in _between(self.work, top - tall, top, row.left, row.right) if b[1] - 2 < ln.base < b[3]]
        down = [y - max(_seen(ln)[3] for ln in lines) for y, lines in ((row.top, row.lines), (top, inside)) if lines]
        return sum(any(_aligned(ln, o) for o in inside) for ln in row.lines) > 1 or (
            len(row.lines) == 1 and len(down) > 1 and abs(down[0] - down[1]) < 1.5 and _as_rows(row.lines, inside) > 0)

    def _has_room(self, p) -> bool:
        """Whether a frame around the row is much longer than what stands in it, so that it can stay."""
        (x0, y0, x1, y1), row = p.box, self.row
        if not _boxlike(p) or x0 > row.left + 2 or x1 < row.right - 2:
            return False
        inside = [b for b in (*(b for _, b in self.low), *(b for _, b in self.rest),
                              *(q.box for q in self.tall if q is not p))
                  if b[0] > x0 - 1 and b[2] < x1 + 1 and b[1] > y0 - 1 and b[3] < y1 + 1]
        over = y1 - max([row.top, *(b[3] for b in inside)])
        under = min([row.bottom, *(b[1] for b in inside)]) - y0
        need = max(over, 1.2 * self.size)
        return under + self.by >= need if self.by < 0 else under > need + 1

    def _open(self) -> set[int]:
        """What stands below the list of the row, but not under it: a heading in the middle, a chart.

        It goes along like all that follows. Another column stays: it has something beside the list,
        or close above.
        """
        row, out = self.row, set()
        above = np.array([b for b in (*(b for _, b in self.low), *(b for _, b in self.rest),
                                      *(p.box for p in self.tall))], float).reshape(-1, 4)
        for i, (_, b) in enumerate(self.low):
            if b[3] > self.end + 1:
                continue
            near = above[(above[:, 0] < b[2] - 1) & (above[:, 2] > b[0] + 1) & (above[:, 1] >= b[3] - 1)]
            if not len(near):
                out.add(i)
                continue
            n = near[near[:, 1].argmin()]
            if n[1] >= row.cut - 1 and (n[0] < row.right + 2 and n[2] > row.left - 2
                                        or n[1] - b[3] > 3.2 * self.size + row.pitch):
                out.add(i)
        return out

    def _reach(self):
        """Find what hangs under the row, or under something that does."""
        row, order = self.row, sorted(range(len(self.low)), key=lambda i: -sum(self.low[i][1][1::2]))
        self.moves = {self.of[i] for i in self._open()}
        for _ in range(40):
            before, cover = (len(self.moves), len(self.grows)), _Cover()
            feet = sorted([(row.cut, row.left - 2, row.right + 2, True),
                           *((p.box[1] + 1, p.box[0], p.box[2], True) for p in self.grows),
                           *((p.box[1] + 1, p.box[0], p.box[2], False) for p in self.loose)], reverse=True)
            for i in order:
                x0, y0, x1, y1 = self.low[i][1]
                while feet and feet[0][0] >= (y0 + y1) / 2:
                    _, a, b, more = feet.pop(0)
                    (cover.add if more else cover.remove)(a, b)
                if self.of[i] in self.moves or cover.holds(x0, x1):
                    self.moves.add(self.of[i])
                    cover.add(x0, x1)
            self._aligned()
            self.grows = [p for p in self.tall if self._grows(p)]
            if before == (len(self.moves), len(self.grows)):
                return
        raise EditError("What is below this row hangs together in a way that cannot be told apart.")

    def _on(self, moved: bool) -> np.ndarray:
        pick = [i for i, g in enumerate(self.of) if (g in self.moves) == moved]
        return self.boxes[pick]

    def _grows(self, p) -> bool:
        (x0, y0, x1, y1), row = p.box, self.row
        if p in self.loose:
            return False
        if x1 >= row.left - 2 and x0 <= row.right + 2:
            return True
        # Its foot stands on something that moves, or beside that of a frame that grows.
        b = np.vstack([self._on(True), np.array([g.box for g in self.grows], float).reshape(-1, 4)])
        if ((b[:, 0] <= x0 + 1.5) & (b[:, 2] >= x1 - 1.5) & (
                (abs(b[:, 1] - y0) <= 2) | (abs(b[:, 3] - y0) <= 2))).any():
            return True
        # A bar beside a quotation is as long as its text. A line between two columns is not.
        far = 2.5 * self.size

        def text(a, b):
            return any(y0 < ln.base < y1 and a < ln.x1 and ln.x0 < b for ln in _level(self.work))
        if x1 - x0 > 0.8 * self.size or not -row.pitch < y0 - self.end < 1.2 * self.size:
            return False
        return x1 < row.left < x1 + far and not text(x0 - far, x0) \
            or x0 - far < row.right < x0 and not text(x1, x1 + far)

    def _aligned(self):
        """Boxes and pictures that begin at one height stay side by side, if nothing is above them."""
        tops: dict[int, list] = {}
        for (t, b), g in zip(self.low, self.of):
            if not hasattr(t, "chars"):
                a = tops.setdefault(g, list(b))
                a[:] = min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])
        large = {g: b for g, b in tops.items() if b[3] - b[1] > 6}
        heights = sorted(b[3] for g, b in large.items() if g in self.moves)
        for g, b in large.items():
            k = bisect_left(heights, b[3] - 1)
            if g in self.moves or k == len(heights) or heights[k] > b[3] + 1:
                continue
            # From its top up to the row there is only empty space.
            if not any(o[0] < b[2] - 1 and b[0] + 1 < o[2] and o[1] < self.row.top - 1 and o[3] > b[3] + 1
                       for o in (*(x for (_, x), h in zip(self.low, self.of) if h != g),
                                 *(p.box for p in self.tall), *(x for _, x in self.rest))):
                self.moves.add(g)

    def _stay(self):
        """What would run into something beside the row stays, with everything below it."""
        row, by, blocked = self.row, self.by, _Cover()
        still = np.array([b for b in (
            *(b for (_, b), g in zip(self.low, self.of) if g not in self.moves),
            *(p.box for p in self.tall if p not in self.grows), *(b for _, b in self.rest))
            if b[1] < row.top - 1], float).reshape(-1, 4)
        groups: dict[int, list] = {}
        for (_, b), g in zip(self.low, self.of):
            if g in self.moves:
                groups.setdefault(g, []).append(b)
        for g, boxes in sorted(groups.items(), key=lambda x: -max(b[3] for b in x[1])):
            if any(blocked.holds(b[0], b[2]) or bool((
                    (still[:, 0] < b[2] - 1) & (still[:, 2] > b[0] + 1)
                    & (still[:, 1] >= b[3] - 0.5) & (still[:, 1] < b[3] + by - 0.5)).any())
                    for b in boxes):
                self.moves.discard(g)
                for b in boxes:
                    blocked.add(b[0], b[2])
        if blocked.starts:
            kept = self._on(False)
            self.grows = [p for p in self.grows if self._grows(p) and not (
                (kept[:, 0] < p.box[2] - 1) & (kept[:, 2] > p.box[0] + 1) & (kept[:, 1] > p.box[1] - 1)
                & (kept[:, 3] < p.box[3])).any()]

    def picked(self) -> list:
        return [x for x, g in zip(self.low, self.of) if g in self.moves]


def open_space(work: Work, row: Row, by: float, stripes: _Stripes | None = None,
               stay: bool = False) -> _Below:
    """Move everything below the row by a distance, down if it is negative.

    stay: only the rows below it, not what comes after the last of them.
    """
    cut = row.cut
    floor = _floor(work, cut)
    if work.scene.unknown:
        raise EditError("Something on this page cannot be read, so what is below this row cannot be "
                        "moved safely.")
    if any(op.font.vertical and floor < op.base < row.top for some in work.pt.ops.values() for op in some):
        raise EditError("Text that runs from top to bottom stands in or below this row, and it cannot be moved.")
    below = _Below(work, row, by, floor)
    picked = below.picked()
    end = min([below.end, *(p.box[1] for p in below.grows if p.box[1] > below.end - row.pitch)])
    below.after = [t for t, b in picked if b[3] <= end + 1 and b[1] < end - 1]     # not the last line
    if stay and below.after:
        picked = _without_the_rest(work, below, picked, end, by)
    if by < 0:
        picked = _as_far_as_needed(picked, below.grows, floor, by, cut)
    below.done = picked
    below.apart = stripes.settle(picked, by) if stripes else set()      # backgrounds with a way of their own
    for t, b in picked:
        if hasattr(t, "chars") or id(t) in below.apart:
            continue
        if t.fixed:
            raise EditError("Something below this row cannot be moved. " + t.fixed)
        work.by[id(t)] = (0.0, by)
        work.boxes += [b, arrange.moved(b, (0, by))]
    lines = arrange.together([t for t, _ in picked if hasattr(t, "chars")], work.pt.lines)
    names = {id(t) for t, _ in picked}
    if any(id(ln) not in names and ln.text.strip() for ln in lines):
        raise EditError("Text in this row is stored together with text that would have to move.")
    if why := work.fixed(lines):
        raise EditError("Something below this row cannot be moved. " + why)
    if lines:
        work.move_lines(lines, (0.0, by))
    if by < 0:
        work.lowest = min([cut + by, *(b[1] + by for _, b in picked), *(p.box[1] + by for p in below.grows)])
    for things, share in below.labels if picked or below.grows else ():
        d, text = (0.0, by * share), [t for t in things if hasattr(t, "chars")]
        if share and len(arrange.together(text, work.pt.lines)) == len(text) and not work.fixed(text) \
                and not any(p.fixed for p in things if not hasattr(p, "chars")):
            if text:
                work.move_lines(text, d)
            for p in things:
                if not hasattr(p, "chars"):
                    work.by[id(p)] = d
                    work.boxes += [p.box, arrange.moved(p.box, d)]
    for op in _lone_spaces(work, row, lines, picked):
        work.texts[op.stream, op.start] = (0.0, by)
    wide = [(row.left - 2, row.right + 2), *((b[0], b[2]) for _, b in picked),
            *((p.box[0], p.box[2]) for p in below.grows)]
    work.cut = (cut, by, min(a for a, _ in wide), max(b for _, b in wide))
    for p in below.grows:
        x0, y0, x1, y1 = p.box
        if not p.path or p.fixed:
            raise EditError(f"A {NAMES[p.kind].lower()} stands beside this row and cannot "
                            f"grow with it. {p.fixed}".strip())
        work.by[id(p)] = GROW
        work.boxes.append((x0 - 1, min(y0, y0 + by) - 1, x1 + 1, y1 + 1))
    return below


def _lone_spaces(work: Work, row: Row, lines: list, picked: list | None = None) -> list:
    """The spaces that stand alone in a row, or in what moves below it. Each empty cell can have one.

    Nobody sees them, but for programs that read by place, they would tear the words that come to stand there.
    """
    streams = {o.stream for o in arrange.ops_of(lines)}
    some = [t for t in work.pt.spaces() if t[0].stream in streams and abs(t[0].angle) < 0.01]
    level = sorted(_level(work), key=lambda ln: ln.base) if some else []
    heights = [ln.base for ln in level]

    def nearest(op, x):
        """The text that stands next to a space, at its height."""
        beside = level[bisect_left(heights, op.base - 2):bisect_left(heights, op.base + 2)][:MOST_IN_ROW]
        return min(beside, key=lambda ln: max(ln.x0 - x, x - ln.x1), default=None)
    if picked is None:          # also that of an empty cell at the end of the row, where its text does not reach
        names = {id(ln) for ln in row.lines}
        return [op for op, (x, *_), goes_on in some if not goes_on and row.bottom < op.base < row.top and not op.seen
                and (row.left - 3 < x < row.right + 3 or id(nearest(op, x)) in names)]
    names, out = {id(t) for t, _ in picked}, []
    left, right = min((b[0] for _, b in picked), default=0.0), max((b[2] for _, b in picked), default=0.0)
    foot = min((b[1] for _, b in picked), default=row.cut)
    for op, (x, *_), _ in some:
        if foot < op.base < row.cut and min(left, row.left) - 3 < x < max(right, row.right) + 3:
            next_ = nearest(op, x)
            if next_ is None or id(next_) in names:         # and not in another column of the page
                out.append(op)
    return out


def _without_the_rest(work: Work, below: _Below, picked: list, end: float, by: float) -> list:
    """What moves if everything that follows the last row stays."""
    later = {id(t) for t in below.after}
    picked = [(t, b) for t, b in picked if id(t) not in later]
    below.grows = [p for p in below.grows if p.box[1] > end - 3]
    left = min([below.row.left, *(b[0] for _, b in picked), *(p.box[0] for p in below.grows)])
    right = max([below.row.right, *(b[2] for _, b in picked), *(p.box[2] for p in below.grows)])
    names = {id(t) for t, _ in picked}
    near = max((b[3] for t, b in below.low if id(t) not in names and b[3] <= end + 1
                and b[0] < right and b[2] > left), default=below.floor)
    if end + by < near + 2:
        raise EditError("The rest of the page cannot stay where it is. There is not enough free "
                        "space below the last row.")
    return picked


def _as_far_as_needed(picked, tall, floor, by, cut) -> list:
    """What has to move down. If not all of it can, a gap further down takes up the space."""
    grown = [p.box[1] for p in tall if p.box[1] > floor]
    if min([b[1] for _, b in picked] + grown, default=cut) + by >= floor - 0.3:
        return picked
    bands: list[list] = []
    for t, b in sorted(picked, key=lambda x: -x[1][3]):
        if bands and b[3] > bands[-1][0] - 0.5:
            bands[-1][0] = min(bands[-1][0], b[1])
            bands[-1][1].append((t, b))
        else:
            bands.append([b[1], [(t, b)]])
    ends = [cut, *(low for low, _ in bands)]
    tops = [max(b[3] for _, b in things) for _, things in bands]
    for k, top in enumerate(tops):
        # The gap has to keep the size of an ordinary one after it has given the space.
        if ends[k] - top >= -by + 8 and not any(p.box[1] < ends[k] - 2 for p in tall):
            return [x for _, things in bands[:k] for x in things]
    free = min([b[1] for _, b in picked] + grown, default=cut) - floor
    raise EditError(f"There is no room for another row on this page. It needs {-by:.0f} pt, and "
                    f"{max(0, free):.0f} pt are free below the last line.")


def _notes(work: Work, row: Row, below: _Below, deleted: bool):
    """Links, markings and form fields go with what they are nearest to."""
    moved = {id(t) for t, _ in below.done}
    own = [*((p, p.box) for p in row.pieces), *((ln, _seen(ln)) for ln in row.lines)]
    things = [*below.low, *below.rest, *own]
    size = [(b[2] - b[0]) * (b[3] - b[1]) for _, b in things]
    boxes = np.array([b for _, b in things], float).reshape(-1, 4)
    names = {id(t) for t, _ in own}

    def nearest(r):
        across = np.maximum(0, np.maximum(boxes[:, 0] - r[2], r[0] - boxes[:, 2]))
        up = np.maximum(0, np.maximum(boxes[:, 1] - r[3], r[1] - boxes[:, 3]))
        far = across + 3 * up
        return things[min(np.nonzero(far <= far.min() + 0.01)[0].tolist(), key=lambda k: size[k])][0]

    def far(r):
        return (0.0, below.by) if things and (r[1] + r[3]) / 2 < row.cut and id(nearest(r)) in moved \
            else None

    def goes(r):
        return bool(things) and row.bottom <= (r[1] + r[3]) / 2 <= row.top and id(nearest(r)) in names
    if deleted:
        arrange.drop_notes(work, goes, "A form field stands in this row, so it cannot be deleted.")
    arrange.move_notes(work, far, None if deleted else lambda r: (0.0, -row.pitch) if goes(r) else None)


# ---------------------------------------------------------------------- the changes

def _read(row: Row) -> list:
    """The lines of a row as they are read."""
    return sorted(row.lines, key=lambda ln: (-round(ln.base), ln.x0))


def words(row: Row) -> str:
    return " · ".join(filter(None, (ln.text.strip() for ln in _read(row))))


def _target(work: Work, key, line) -> Row:
    item = arrange.item_at(work.doc, work.page, tuple(key)) if key else None
    text = work.line(*line) if line else None
    row = find(work, item, text)
    if row is None or not row.lines and not row.pieces:
        raise EditError("No row was found here. Copy the line itself instead.")
    return row


def _carry_frames(work: Work, plan: Plan):
    """A picture that moves keeps the frame that it stands in."""
    for p in work.scene.pieces:
        d = work.by.get(id(p))
        if p.kind == "picture" and d and d is not GROW:
            for (n, box), f in work.doc.state.frames.items():
                if n == work.page and all(abs(a - b) < 0.35 for a, b in zip(box, p.box)):
                    plan.frames[n, arrange.moved(box, d)] = (*f[:4], f[4] + d[0], f[5] + d[1])


def _said_longer(work: Work, row: Row, below: _Below, deleted: bool):
    """Let the tags of cells that reach over the row say over how many they do now."""
    key = next((k for ln in row.lines if (k := work.said.row(_mark(ln)))), None)
    for cell, rows_ in {work.said.spanning(_mark(t)) for things, _ in below.labels for t in things
                        if hasattr(t, "chars")}:
        if key in rows_ and not (deleted and key == rows_[0]):
            tags.stretch(work.doc, work, cell, -1 if deleted else 1)


class _Stripes:
    """The backgrounds of a table whose rows take turns in colour. They still do if a row comes or goes.

    Rows are counted from the one that is changed, which is 0. Those above it are negative. Each can
    have several backgrounds, at the places across the table that its cells take.
    """

    def __init__(self, work: Work, row: Row):
        self.work, self.row, self.first, self.last = work, row, 0, 0
        self.at = {0: (row.bottom, row.top)}            # row -> its lower and its upper limit
        self.text: dict[int, list] = {0: row.lines}     # row -> its lines
        self.fills: dict[int, dict] = {}                # row -> place -> its background there
        self.kinds: tuple = ({}, {})                    # place -> what that of every other row looks like
        # The lower and upper edge of drawn lines.
        self.rules = [(p.box[1], p.box[3]) for p in work.scene.pieces if p.kind == "line" and p.box[0] < row.right
                      and row.left < p.box[2] and p.box[2] - p.box[0] >= p.box[3] - p.box[1]]
        labels = _spans(work) and work.scene.labels
        boxes = [p for p in work.scene.pieces if _boxlike(p) and len(p.style) > 2 and id(p) not in labels
                 and p.box[0] > row.left - 2 and p.box[2] < row.right + 2 and 4 < p.box[3] - p.box[1] < TALL]
        # A row with gaps around it has its limits in the middle of them.
        room = min((row.top - p.box[3] for p in boxes if p.style[1] and 0 <= row.top - p.box[3] < 5
                    and abs(row.top - p.box[3] - p.box[1] + row.bottom) < 1), default=0.0)
        # A background can begin under half of a line, and end at the middle or at the edge of the next one.
        if room < 0.6 and (self._line_at(row.top) or self._line_at(row.bottom)) or room and any(
                low < y < high and room < (high - low) / 2 + 0.2 for y in (row.top, row.bottom) for low, high in self.rules):
            room = 0.0
        self.places: list[tuple] = []
        for p in boxes:
            if p.style[1] and min(abs(p.box[a] - y) for a in (1, 3) for y in (
                    row.bottom - room, row.bottom + room, row.top - room, row.top + room)) < 1.5 and not self._place(p):
                self.places.append((p.box[0], p.box[2]))
        if self.places:
            self._find(row, [p for p in boxes if self._place(p)], room)

    def _line_at(self, y: float) -> bool:
        return any(abs((low + high) / 2 - y) < 1.5 for low, high in self.rules)

    def _line_between(self, a: float, b: float) -> bool:
        """Whether all that is between two heights is a drawn line."""
        return any(low - 0.2 < min(a, b) and max(a, b) < high + 0.2 for low, high in self.rules)

    def _place(self, p) -> tuple | None:
        return next((q for q in self.places if abs(q[0] - p.box[0]) < 1 and abs(q[1] - p.box[2]) < 1), None)

    def _find(self, row: Row, boxes: list, room: float):
        """Look at the rows above and below as long as they go on taking turns."""
        every = _level(self.work)
        lines = sorted((ln for ln in every if ln.x1 > row.left and ln.x0 < row.right), key=_middle)
        heights = [_middle(ln) for ln in lines]
        ends: dict[tuple, list] = {}
        for p in boxes:
            for side in (1, 3):
                ends.setdefault((side, round(p.box[side])), []).append(p)
        marks = sorted([p.box[side] for p in boxes for side in (1, 3)] + [
            s[0] for s in _spans(self.work) if min(s[2], row.right) - max(s[1], row.left) > 0.6 * (row.right - row.left)])
        size, bases = row.top - row.bottom, [ln.base for ln in row.lines]
        head, foot = row.top - max(bases), min(bases) - row.bottom

        def fills(edge, next_, way) -> bool:
            """Whether what stands up to the next line or background is a row whose text wraps."""
            low, high = sorted((edge, next_))
            text = lines[bisect_left(heights, low):bisect_left(heights, high)]
            bands = _bands(text)
            if len(text) > MOST_IN_ROW or len(bands) < 2 or any(
                    up[0].base - low_[0].base > MOST_APART * up[0].main.height for up, low_ in zip(bands, bands[1:])):
                return False
            free = min(ln.base for ln in text) - low - foot if way > 0 else high - max(ln.base for ln in text) - head
            if free > 0.5 * text[0].main.height:
                return False
            several = _divides(self.work, text, [])
            if several is None and max(map(len, bands)) > 1 and not (self._line_at(edge) and self._line_at(next_)):
                return False
            return not (_several(self.work, text, row.right, []) if several is None else several)

        def begins(edge, way) -> tuple:
            """(backgrounds, far limit) of the row that begins at a height, or no limit if there is none."""
            side, y = (3, edge - room) if way > 0 else (1, edge + room)
            near = sorted((p for h in range(round(y) - 2, round(y) + 3) for p in ends.get((side, h), ())
                           if abs(p.box[side] - y) < 1.5), key=lambda p: p.box[3] - p.box[1])
            if near:
                far = near[0].box[4 - side]
                own = [p for p in near if abs(p.box[4 - side] - far) < 1.5]
                # A cell beside them that is higher reaches over several rows. A larger box is under them.
                if any(all(min(p.box[2], q.box[2]) - max(p.box[0], q.box[0]) < 1 for q in own) for p in near[len(own):]):
                    return [], None
                return own, far - way * room
            k = bisect_left(marks, edge - 4) - 1 if way > 0 else bisect_right(marks, edge + 4)
            next_ = marks[k] if 0 <= k < len(marks) else None
            if next_ is not None and (abs(abs(edge - next_) - size) < 1.5 or fills(edge, next_, way)):
                return [], next_
            low, high = sorted((edge, edge - way * size))
            some = lines[bisect_left(heights, low):bisect_left(heights, high)]
            if not some:
                return [], None
            # As a click on that row finds it: the last row of a table has no line under it, and can have more lines
            # of text than its first one.
            pick = some[-1 if way > 0 else 0]
            cells = _open_end(self.work, _plain(self.work, pick), pick).lines
            far = min(ln.base for ln in cells) - foot if way > 0 else max(ln.base for ln in cells) + head
            if next_ is not None and (abs(far - next_) < 0.5 * size or (far - next_) * way < 0):
                far = next_
            return [], far
        found = {0: [p for p in boxes if abs(p.box[3] - row.top + room) < 1.5 and abs(p.box[1] - row.bottom - room) < 1.5]}
        for way in (1, -1):
            edge = row.bottom if way > 0 else row.top
            for k in range(way, way * 500, way):
                own, far = begins(edge, way)
                if far is None:
                    break
                low, high = sorted((edge, far))
                self.at[k], found[k], edge = (low, high), own, far
                self.text[k] = lines[bisect_left(heights, low):bisect_left(heights, high)]
        # A row without a background goes from that of the next one to that of the one above. But a line
        # between two rows has room of its own, and text tells better where a background would end.
        full = {k: (min(p.box[1] for p in own) - room, max(p.box[3] for p in own) + room) for k, own in found.items() if own}
        pads = [(min(ln.base for ln in self.text[k]) - low, high - max(ln.base for ln in self.text[k]))
                for k, (low, high) in full.items() if self.text[k]]
        for k, limits in list(self.at.items()):
            told = self.text[k] and pads and (
                min(ln.base for ln in self.text[k]) - statistics.median(p[0] for p in pads),
                max(ln.base for ln in self.text[k]) + statistics.median(p[1] for p in pads))
            ends_ = [full[j][1 - n] if j in full else limits[n] for n, j in enumerate((k + 1, k - 1))]
            self.at[k] = full[k] if k in full else tuple(
                told[n] if told and (abs(told[n] - ends_[n]) < 1.5 and (
                    j not in full or abs(told[n] - ends_[n]) > 0.1 and self._line_at(ends_[n]))
                    or self._line_between(told[n], ends_[n])) else ends_[n]
                for n, j in enumerate((k + 1, k - 1)))
        self._take_turns(found)

    def _take_turns(self, found: dict[int, list]):
        """Find what the two kinds of row look like, and how far they take turns."""
        fills, borders = ({k: {self._place(p): p for p in own if bool(p.style[1]) == full} for k, own in found.items()}
                          for full in (True, False))
        looks = {}
        for k, own in self.text.items():
            first = min(own, key=lambda ln: ln.x0).main if own else None
            looks[k] = first and (first.font.name, round(first.height, 1), first.fill)
        near = sorted((k for k in fills if abs(k) < 5), key=lambda k: (abs(k), -k))
        coloured = [k for k in near if fills[k]]
        if not coloured:
            return              # a colour touches an edge of the row, but it is the background of no row
        known = list(range(min(coloured), max(coloured) + 1))
        for way in (1, -1):     # what stands above or below the table does not show how its rows look
            while (k := known[-1 if way > 0 else 0] + way) in near and self._in_table(k, way, known) is not False:
                known = sorted([*known, k])
        near = [k for k in near if k in known]
        usual = next(iter(Counter(looks[k] for k in near if looks[k]).most_common(1)), (None,))[0]
        votes = [[k for k in near if k % 2 == turn and looks[k] in (None, usual)] for turn in (0, 1)]
        if not all(votes):
            return
        for q in self.places:
            counts = [Counter(fills[k][q].style if q in fills[k] else None for k in some) for some in votes]
            best = [[v for v, n in c.items() if n == max(c.values())] for c in counts]
            for turn in (0, 1):         # if a cell has a colour of its own, the others say what is usual
                self.kinds[turn][q] = next((v for v in best[turn] if v in best[1 - turn]), best[turn][0])
        self.places = [q for q in self.places if self.kinds[0][q] != self.kinds[1][q]]

        def goes_on(k):
            have = [fills[k][q].style if q in fills[k] else None for q in self.places] if k in fills else []
            return sum((v == self.kinds[k % 2][q]) - (v == self.kinds[1 - k % 2][q]) for v, q in zip(have, self.places)) > 0
        if not goes_on(0):
            return
        limits = []
        for way in (1, -1):
            k = 0
            while goes_on(k + way):
                k += way
            while k and looks[k] not in (None, usual):      # a total, or the header
                k -= way
            limits.append(k)
        self.last, self.first = limits
        if self.last > 0 and not any(q in fills[self.last] for q in self.places) and not self._in_table(
                self.last, 1, list(range(max(self.first, self.last - 9), self.last))):
            self.last -= 1
        rows = range(self.first, self.last + 1)
        self.fills = {k: {q: fills[k][q] for q in self.places if q in fills[k]
                          and fills[k][q].style == self.kinds[k % 2][q]} for k in rows}
        self.own = {(k, q) for k in rows for q in self.places if q in fills[k] and q not in self.fills[k]}
        for q in self.places:       # a border with a colour in it, and in the other rows without one
            for turn in (0, 1):
                full, bare = self.kinds[1 - turn][q], [borders[k].get(q) for k in rows if k % 2 == turn]
                if self.kinds[turn][q] is None and full[2] and all(p and p.style[2:] == full[2:] for p in bare):
                    self.kinds[turn][q] = bare[0].style
                    for k in rows:
                        if k % 2 == turn:
                            self.fills[k][q] = borders[k][q]

    def _in_table(self, k: int, way: int, known: list[int]) -> bool | None:
        """Whether a row without a colour is one of the table, like those known next to it. None: it could be.

        way: where it is, 1 for below them and -1 for above.
        """
        def space(j):
            """How much is free between the text of a row and the one before it."""
            bases = [ln.base for ln in self.text[j]]
            return self.at[j][1] - max(bases) if way > 0 else min(bases) - self.at[j][0]
        ruled = self._line_at
        near, far = self.at[k][::-1] if way > 0 else self.at[k]
        # Below the first row can be the line under the header.
        between, own = [ruled(self.at[j][0]) for j in known[way > 0:-1]], self.text[k]
        if between and ruled(near) != any(between):
            return False                        # that is the line at the end, or the last row has none
        if ruled(far) and (any(between) or not ruled(near)):
            return True
        rows = [j for j in known if self.text[j]]
        if not own or not rows or max(len(self.text[j]) for j in (k, *rows)) > MOST_IN_ROW:
            return None if own else False
        if all(abs(space(k) - space(j)) > 1 for j in rows):
            return False
        cells = [any(a.x1 < b.x0 for a in self.text[j] for b in self.text[j]) for j in rows]
        return _likeness(own, [ln for j in rows for ln in self.text[j]])[1] > (2 * sum(cells) > len(rows)) or None

    def __bool__(self):
        return self.last - self.first > 1

    def settle(self, picked: list, by: float) -> set[int]:
        """Give the rows their backgrounds. Returns those that do not go with the text of their row."""
        ids, below = {id(t) for t, _ in picked}, [p for k in range(1, self.last + 1) for p in self.fills[k].values()]
        if any(id(p) not in ids for p in below):
            raise EditError(UNEVEN)
        if self._can_paint():
            self._paint(by)
            return set()
        self._pass_on(by)
        return {id(p) for p in (*below, *(self.fills[0].values() if by < 0 or self.last else ()))}

    def _can_paint(self) -> bool:
        """Whether the two kinds of background only differ in what is filled, and each can be changed alone."""
        if any(None in (a := self.kinds[0][q], b := self.kinds[1][q]) or a[2:] != b[2:] for q in self.places):
            return False
        mine = [p for k in range(self.first, self.last + 1) for p in self.fills[k].values()]
        named = any(b"/" in kind[q][1] for kind in self.kinds for q in self.places)
        return not any(p.part or p.mixed or p.fixed or p.inside or named and p.stream != mine[0].stream for p in mine)

    def _hides(self, p, place) -> bool:
        """Whether the background of the next row, if it stayed for a new one, would cover what is
        drawn with that. In the next row itself such things are not covered."""
        (low, high), (a, b) = self.at[0], self.at[1]
        own = (place[0], low, place[1], high)

        def covered_there(o):
            return any(t.order < p.order and t.kind == o.kind and abs(t.box[0] - o.box[0]) < 1 and abs(
                t.box[2] - o.box[2]) < 1 and min(abs(t.box[1] - a - o.box[1] + low), abs(t.box[3] - b - o.box[3] + high)) < 1
                for t in self.work.scene.pieces)
        return any(o.order < p.order and min(min(o.box[k + 2], own[k + 2]) - max(o.box[k], own[k]) for k in (0, 1)) > 0.02
                   and not covered_there(o) for o in self.row.pieces)

    def _paint(self, by: float):
        """Each background gets the other colour. Rows can be of any height."""
        for k in range(self.last + 1):
            for q, p in self.fills[k].items():
                look = self.kinds[1 - k % 2][q][:2]
                if k:
                    self.work.paint(p, look)
                elif by < 0:
                    self.work.tint[id(p)] = look

    def _pass_on(self, by: float):
        """Each background goes to the next row, which is to have its colour, and gets as high as that."""
        work, down, copies, used = self.work, by < 0, {}, set()

        def way(k, q, low, high) -> tuple:
            """How the background that row k has at a place gets between other limits."""
            p, (a, b) = self.fills[k][q], self.at[k]
            y0, y1 = low + p.box[1] - a, high + p.box[3] - b
            tall, old = y1 - y0, p.box[3] - p.box[1]
            return (0.0, y0 - p.box[1]) if abs(tall - old) < 0.05 else (
                1.0, 0.0, 0.0, tall / old, 0.0, y0 - p.box[1] * tall / old)

        def give(k, q, low, high, keep=False):
            """Put it there. keep: a copy of it."""
            p, d = self.fills[k][q], way(k, q, low, high)
            if p.fixed:
                raise EditError(UNEVEN)
            if keep or id(p) in used or not k and down:
                copies.setdefault(d, []).append(p)
                return
            used.add(id(p))
            if max(abs(a - b) for a, b in zip(d, (0.0, 0.0) if len(d) == 2 else (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))) > 1e-3:
                work.by[id(p)] = d
                work.boxes += [p.box, arrange.moved(p.box, d)]
        if down:                        # the new row
            low, high = (y + by for y in self.at[0])
            for q in self.places:
                if not self.kinds[1][q]:
                    continue
                above = next((k for k in range(-1, self.first - 1, -2) if q in self.fills[k]), None)
                p = self.fills.get(1, {}).get(q)
                if above is not None:
                    give(above, q, low, high, True)
                elif p and self._hides(p, q):
                    first = min([o.order for o in self.row.pieces] + [
                        work.scene.orders.get((op.stream, op.start), math.inf) for op in arrange.ops_of(self.row.lines)])
                    if not work.lay_under(p, way(1, q, low, high), first):
                        raise EditError(UNEVEN)
                elif p:                                 # it stays, below the text of the new row
                    unit = p.unit()
                    place = work._at(p.order, p.stream, unit.end if unit else p.end)
                    work._made.append((-1, p.kind, (p.box[0], self.at[0][0], p.box[2], self.at[0][1]), place))
                    give(1, q, low, high)
                else:
                    raise EditError(UNEVEN)
        for k in range(1, self.last + 1):
            text = min((work.scene.orders.get((op.stream, op.start), math.inf)
                        for op in arrange.ops_of(self.text[k])), default=math.inf)
            for q in self.places:
                if not self.kinds[1 - k % 2][q] or (k, q) in self.own:
                    continue
                above = next((j for j in range(k - 1, self.first - 1, -2) if q in self.fills[j]), None)
                if above is None or self.fills[above][q].order > text:      # it would cover the text
                    raise EditError(UNEVEN)
                give(above, q, *(y + by for y in self.at[k]), keep=above != k - 1)
        for d, some in copies.items():
            work.copy(some, [], d)
        for k in range(0 if not down else 1, self.last + 1):
            for p in self.fills[k].values() if self.last else ():
                if id(p) not in used:
                    work.remove_piece(p)


def _slit(work: Work, row: Row) -> float:
    """How far the next row is if a gap between rows is so small that both its sides count as one line."""
    boxes = [p.box for p in work.scene.pieces if _boxlike(p)]
    return next((o[1] - b[1] for b in boxes if abs(b[1] - row.bottom) < 1.5 and abs(b[3] - row.top) < 1.5
                 for o in boxes if abs(o[0] - b[0]) < 1.5 and abs(o[2] - b[2]) < 1.5
                 and 0.2 < o[1] - b[3] < 1.3), row.pitch)


def add_row(doc, page: int, key=None, line=None, plain=False, stay=False, whole=None) -> Plan:
    """Add a copy of a row below it. What is under it moves down.

    plain: with the same background, even if the rows of the table take turns in colour.
    stay: what follows the table or the list stays where it is, and the space above it gets smaller.
    whole: where no lines are drawn around the text, take what the spacing of the text suggests as the row, and not
    only what is sure. The plan offers "row" where the two are not the same. None: as Work.guess says.
    """
    return _changed(doc, page, key, line, plain, stay, _added, whole)


def _work(doc, page: int, whole: bool | None) -> Work:
    work = Work(doc, page)
    if whole is not None:
        work.guess = whole
    return work


def _other_way(work: Work, key, line, row: Row) -> bool:
    """Whether the spacing of the text suggests a row that holds what is sure of it, and more."""
    if not line or row.ruled:
        return False
    asked = work.guess
    work.guess = not asked
    try:
        other = _target(work, key, line)
    except EditError:
        return False
    finally:
        work.guess = asked
    sure, guessed = ({ln.index for ln in r.lines} for r in ((other, row) if asked else (row, other)))
    return not other.ruled and sure < guessed


def _changed(doc, page: int, key, line, plain: bool, stay: bool, how, whole: bool | None = None) -> Plan:
    work = _work(doc, page, whole)
    row = _target(work, key, line)
    both = _other_way(work, key, line, row)
    stripes = _Stripes(work, row)
    turns = bool(stripes) and (how is _added or stripes.last > 0)
    plan = None
    if turns and not plain:
        try:
            plan = how(doc, work, row, stripes, stay)
            plan.instead = {"plain": True}
        except EditError:
            work = _work(doc, page, whole)
            row = _target(work, key, line)
    if plan is None:
        plan = how(doc, work, row, None, stay)
        plan.uneven = UNEVEN if turns and not plain else ""
    if turns:
        plan.offers = ("colour", *plan.offers)
    if both:
        plan.offers = (*plan.offers, "row")
    plan.named = name(row)
    return plan


def _added(doc, work: Work, row: Row, stripes: _Stripes | None, stay: bool) -> Plan:
    d = (0.0, -row.pitch)
    below = open_space(work, row, -row.pitch, stripes, stay)
    lines = arrange.together([*row.lines, *row.turned], work.pt.lines)
    work.copy([p for p in row.pieces if id(p) not in below.apart], lines, d, doc.tagged(work, lines))
    _said_longer(work, row, below, False)
    _notes(work, row, below, False)
    plan = work.plan(f"Add {name(row)}")
    plan.row, plan.about = [(ln, d) for ln in _read(row)], words(row)
    plan.offers = ("rest",) if below.after else ()
    _carry_frames(work, plan)
    return plan


def remove_row(doc, page: int, key=None, line=None, plain=False, stay=False, whole=None) -> Plan:
    """Take out a row. What is under it moves up. plain, stay and whole: as for add_row."""
    return _changed(doc, page, key, line, plain, stay, _removed, whole)


def _removed(doc, work: Work, row: Row, stripes: _Stripes | None, stay: bool) -> Plan:
    below = open_space(work, row, row.pitch, stripes, stay)
    pieces = [p for p in row.pieces if id(p) not in below.apart]
    for p in pieces:
        work.remove_piece(p)
    lines = arrange.together([*row.lines, *row.turned], work.pt.lines)
    if lines:
        for op in _lone_spaces(work, row, lines):
            work.put(op.stream, op.start, op.end, op.prefix.strip())
        work.remove_lines(lines)
    pictures.forget(work, pieces)
    _said_longer(work, row, below, True)
    _notes(work, row, below, True)
    plan = work.plan(f"Delete {name(row)}")
    plan.about = words(row)
    plan.offers = ("rest",) if below.after else ()
    _carry_frames(work, plan)
    return plan
