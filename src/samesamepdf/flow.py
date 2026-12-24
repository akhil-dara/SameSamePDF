"""Moves words that no longer fit into the following lines of the same paragraph.

Only lines that already exist are used, each through the ordinary single-line edit,
so the file gains no text blocks. If the last line has no room, nothing changes.
"""
from __future__ import annotations

import re
import statistics
from bisect import bisect_left
from collections import Counter

import numpy as np
import pikepdf

from . import edit, follow
from .content import Char, Line, clean_name
from .content import apply as moved
from .edit import EditError
from .rawpdf import number

BULLET = re.compile(r"^\s*([•‣◦▪●○■□–—*·\uf0b7\uf0a7-]\s|\(?[0-9a-zA-Z]{1,3}[.)]\s)")
NEAR = 0.8      # points within which two edges count as aligned
HYPHENS = "-\u00ad\u2010"
# First halves of words such as however, himself, without and understand.
COMMON = frozenset(("any back can down every fore her here him how into may more my never not off "
                    "out over some them there under what when where who with your").split())
# What English words end in, so “reason-able” is one word broken and “sequence-aligned” is two.
_ENDINGS = ("al at ate abl able ably ant ance ancy ar ary ed en ence ency ent er ery es est ful hood "
            "ial ian ibl ible ic ies ied if ing ion ious ish ism ist it ity iv ive iz is ize ise less "
            "ly ment ness or ory ous s ship some sion tion tive ty ual ur ure ward wise y th ling let "
            "dom").split()
ENDING = re.compile("(?:" + "|".join(sorted(_ENDINGS, key=len, reverse=True)) + ")+")
MOST_BETWEEN = 2_000        # drawn lines that are looked at between two lines of text
MOST_BEHIND = 100           # boxes behind two lines, one on the other
LONGEST = 30                # letters of a word that is worth taking apart
# Behind these a hyphen stands for the rest of a word, as in “pre- and postwar”.
SUSPENDED = frozenset("and or nor to und oder bis et ou y o e".split())
SQUEEZE = (0, 0.04, 0.07)   # of the font size, that word gaps may shrink; typesetters go further


FULL = ("The extra words need one more line than this paragraph has, and the text below it does "
        "not move. Shorten the text a little.")


class NoRoom(EditError):
    """The words do not fit into the lines there are."""


def _style_of_op(op):
    return op.font.family, round(op.height, 1)


def _style(c):
    return _style_of_op(c.op)


def _main_op(line: Line):
    ops = Counter(c.op for c in line.chars if c.op and not c.text.isspace())
    return ops.most_common(1)[0][0]


def _width(c, em: float) -> float:
    """A character's own width, without any stretching of word gaps."""
    if c.op is None:
        return 0.28 * em
    op = c.op
    return (op.width(c.code) * op.size + op.tc) * op.th * op.unit


def _words(chars: list, em: float) -> list[tuple[int, int, float]]:
    """(first character, end, width) of every word."""
    out, start = [], None
    for k, c in enumerate([*chars, None]):
        if c is None or c.text.isspace() and not edit.sticks(chars, k):
            if start is not None:
                out.append((start, k, sum(_width(x, em) for x in chars[start:k])))
                start = None
        elif start is None:
            start = k
    return out


def _gap(line: Line) -> float:
    em = _main_op(line).em
    spaces = [_width(c, em) for c in line.chars if c.text.isspace()]
    return min(spaces) if spaces else 0.28 * em


def _between(chars: list, words: list, k: int, gap: float, em: float) -> float:
    """Usual distance between a word and the one before it. It can be more than one space."""
    if not k:
        return 0.0
    spaces = chars[words[k - 1][1]:words[k][0]]
    usual = max(gap, sum(_width(c, em) for c in spaces))
    if k == 1 and BULLET.match("".join(c.text for c in chars[:words[1][0] + 1])):
        return max(usual, chars[words[1][0]].x0 - chars[words[0][1] - 1].x1)    # as after a tab
    return usual


def _natural(line: Line) -> float:
    em, gap = _main_op(line).em, _gap(line)
    words = _words(line.chars, em)
    return sum(w + _between(line.chars, words, k, gap, em) for k, (*_, w) in enumerate(words))


def _right_edge(line: Line, lines: list[Line]) -> float:
    """Right side of the column, judged from every line that starts at the same place."""
    style = _style_of(line)
    return max(edit._ink(o)[1] for o in lines if o.angle == line.angle
               and abs(o.x0 - line.x0) < NEAR and _style_of(o) == style)


def _style_of(line):
    return _style_of_op(_main_op(line))


def _follows(a: Line, b: Line, right: float, lines: list[Line]) -> bool:
    """Whether b continues the paragraph that a is in."""
    size = _main_op(a).height
    if not 0.8 * size < a.base - b.base < 2.1 * size or _style_of(a) != _style_of(b):
        return False
    marks = [next(c.op for c in chars if c.op).mcid for chars in (a.chars[::-1], b.chars)]
    stated = False
    if None not in marks:       # the file says which text belongs together
        if marks[0] == marks[1]:
            return True
        stated = a.tags is not None and a.tags.same_block(*marks)
        if not stated and not (a.text.rstrip()[-1] in HYPHENS and b.text.lstrip()[:1].islower()):
            return False        # but a word that is broken over two lines can have marks of its own
    if not stated and (abs(a.x0 - b.x0) >= NEAR or BULLET.match(b.text)):
        return False
    if any(o is not b and abs(o.base - b.base) < 1 and o.angle == b.angle
           and 0 <= b.x0 - o.x1 < 3 * size for o in lines):
        return False            # a bullet or number stands in front of b
    # A line that could have held the next word was ended on purpose.
    return edit._ink(a)[1] + _gap(a) + _words(b.chars, _main_op(b).em)[0][2] > right \
        and not _ruled_off(a, b, size) and not _on_other_ground(a, b, size)


def _ruled_off(a: Line, b: Line, size: float) -> bool:
    """Whether a drawn line runs between two lines of text, as between the rows of a table."""
    (left, right), flats = edit._ink(a), _flat_lines(a) if a.tags else []
    start = bisect_left(flats, (b.base + 0.5 * size,))
    for low, high, x0, x1 in flats[start:start + MOST_BETWEEN]:
        if low >= a.base:
            break
        if high - low <= max(2, 0.15 * size) and high < a.base \
                and x0 <= left + size and x1 >= right - size and (
                    low < a.base - 0.35 * size          # otherwise it can be an underline
                    or x0 < left - 0.2 * size and x1 > right + 0.2 * size):
            return True
    return False


def _on_other_ground(a: Line, b: Line, size: float) -> bool:
    """Whether the background that a reader sees changes between two lines, as between rows of a table."""
    places, looks = _grounds(a) if a.tags else ((), ())
    if not looks:
        return False
    at = {a: a.base + 0.3 * size, b: b.base + 0.3 * size}
    top, foot = at[a], at[b]
    near = (places[:, 2] < top) & (places[:, 3] > foot) & (places[:, 1] > min(a.x0, b.x0)) & (
        places[:, 0] < max(a.x0, b.x0) + size)

    def counts(k):
        """Whether a box lies behind the lines, and not only behind some words of them."""
        x0, x1, low, high = places[k]
        for ln in [ln for ln, y in at.items() if low < y < high] or at:
            left, right = edit._ink(ln)
            if x0 > left + 0.1 * size or x1 < left + 0.6 * (right - left) or _marks_words(ln, k, size):
                return False
        return True
    behind = [k for k in np.flatnonzero(near)[-MOST_BEHIND:] if counts(k)]
    edges = sorted({foot, top, *(y for k in behind for y in places[k][2:] if foot < y < top)})
    heights = [foot, *((y + z) / 2 for y, z in zip(edges, edges[1:]) if z - y > 0.7)]

    def ground(y):
        seen = (1.0, 1.0, 1.0)      # the paper
        for k in behind:
            colour, alpha = looks[k]
            if places[k][2] < y < places[k][3]:
                both = isinstance(colour, tuple) and isinstance(seen, tuple)
                seen = colour if alpha > 0.99 else tuple(
                    alpha * v + (1 - alpha) * w for v, w in zip(colour, seen)) if both else hash((colour, alpha, seen))
        return seen
    here = ground(top) if behind else None
    return any(not _looks_alike(here, ground(y)) for y in heights) if behind else False


def _looks_alike(a, b) -> bool:
    """Whether two colours are so close that nobody tells them apart, as two strips of a gradient."""
    if isinstance(a, tuple) and isinstance(b, tuple):
        return max(abs(v - w) for v, w in zip(a, b)) < 0.012
    return a == b


def _marks_words(line: Line, k: int, size: float) -> bool:
    """Whether a box was drawn for some words, as with a marker pen, and not for a cell of a table."""
    places, looks = _grounds(line)
    (x0, x1, low, high), (left, right) = places[k], edit._ink(line)
    ends = (c.x1 for c, after in zip(line.chars, [*line.chars[1:], None])
            if not c.text.isspace() and (after is None or after.text.isspace()))
    if x0 < left - 0.2 * size or not any(-0.2 * size < x1 - e < 0.45 * size for e in ends):
        return False
    # The next cell of the row has the same background.
    beside = (abs(places[:, 2] - low) < 0.5) & (abs(places[:, 3] - high) < 0.5) & (
        (places[:, 0] > right - 0.2 * size) | (places[:, 1] < left + 0.2 * size))
    return not any(looks[n] == looks[k] for n in np.flatnonzero(beside)[:MOST_BEHIND])


def _grounds(line: Line) -> tuple:
    """The filled boxes on the page as they lie for some text, the uppermost last: an array of
    (left, right, bottom, top), and (colour, opacity) of each."""
    known, angle = line.tags.grounds, round(line.angle, 2)
    if angle not in known:
        if len(known) > 3:
            return np.empty((0, 4)), []
        axes, places, looks, colours = follow._Axes(line.angle), [], [], {}
        for points, fill, alpha, res in line.tags.filled():
            x0, x1, low, high = follow._span(axes, points)
            if high - low > 4:              # others are lines
                key = fill, id(res)
                if key not in colours:
                    colours[key] = _colour(fill, res)
                places.append((x0, x1, low, high))
                looks.append((colours[key], alpha))
        known[angle] = np.array(places, float).reshape(-1, 4), looks
    return known[angle]


def _colour(fill: bytes, res) -> tuple | bytes:
    """Red, green and blue of a colour, or what sets it if that does not say how it looks."""
    kind, _, rest = fill.rpartition(b" cs")
    *values, how = rest.split() or [b""]
    v = [min(1.0, max(0.0, number(x))) for x in values]
    parts = {b"g": 1, b"rg": 3, b"k": 4}.get(how)
    if parts is None:
        parts = _parts(kind.strip(), res)
        if parts and not v:
            return 0.0, 0.0, 0.0            # what a kind of colour begins with
    if parts == 0 and v and max(v) < 0.005:
        return 1.0, 1.0, 1.0                # no ink
    if not parts or len(v) != parts:
        return fill
    if parts == 4:
        return tuple((1 - c) * (1 - v[3]) for c in v[:3])
    return tuple(v * 3 if parts == 1 else v)


def _parts(kind: bytes, res) -> int | None:
    """How many numbers make up a colour of some kind: 1 for grey, 3 or 4. 0 stands for inks of
    their own, None for anything else."""
    usual = {"/DeviceGray": 1, "/CalGray": 1, "/DeviceRGB": 3, "/CalRGB": 3, "/DeviceCMYK": 4,
             "/Separation": 0, "/DeviceN": 0}
    name = clean_name(kind)
    if name in usual or res is None:
        return usual.get(name)
    try:
        space = res["/ColorSpace"][name]
        first = str(space[0]) if isinstance(space, pikepdf.Array) else str(space)
        return int(space[1].N) if first == "/ICCBased" else usual.get(first)
    except (pikepdf.PdfError, AttributeError, KeyError, IndexError, TypeError, ValueError):
        return None


def _flat_lines(line: Line) -> list[tuple]:
    """(bottom, top, left, right) of the lines drawn on the page that lie flat for some text."""
    known, angle = line.tags.flats, round(line.angle, 2)
    if angle not in known:
        if len(known) > 3:
            return []               # no table is written in so many directions
        axes = follow._Axes(line.angle)
        spans = (follow._span(axes, [moved(s.ctm, *p) for p in s.points]) for s in line.tags.drawn())
        known[angle] = sorted((low, high, x0, x1) for x0, x1, low, high in spans if high - low < 40)
    return known[angle]


def _beside(line: Line, right: float, lines: list[Line]) -> Line | None:
    """Other text that stands in the same row of the same column, further right."""
    size = line.main.height
    return min((o for o in lines if o is not line and o.host is not line
                and abs(o.angle - line.angle) < 0.01 and abs(o.base - line.base) < 0.6 * size
                and line.x1 - 0.1 * size <= o.x0 < right - 0.1 * size),
               key=lambda o: o.x0, default=None)


def runs_into(lines: list[Line], line: Line, index: int) -> Line | None:
    """Other text in the same row that a line, as edited, now reaches."""
    old = lines[index]
    size, end = old.main.height, edit._ink(line)[1]
    if not line.text.strip() or end <= edit._ink(old)[1] + 0.1 * size:
        return None
    return min((o for o in lines if o is not old and o.host is not old and o.text.strip()
                and abs(o.angle - old.angle) < 0.01 and abs(o.base - old.base) < 0.6 * size
                and old.x1 - 0.1 * size <= o.x0 < end), key=lambda o: o.x0, default=None)


def crosses(doc, page_text, line: Line, index: int) -> bool:
    """Whether a line, as edited, reaches over an upright rule beside it, such as a table's."""
    old, shapes = page_text.lines[index], follow._shapes(doc, page_text)
    if not (line.text.strip() and old.text.strip()):
        return False
    size, (a, b), (c, d) = old.main.height, edit._ink(old), edit._ink(line)
    if d <= b + 0.02 * size and c >= a - 0.02 * size:
        return False
    axes, near = follow._Axes(old.angle), 0.1 * size
    for s in shapes:
        x0, x1, low, high = follow._span(axes, [moved(s.ctm, *p) for p in s.points])
        if x1 - x0 <= max(2, 0.15 * size) and low < old.base + near \
                and high > old.base + 0.5 * size and (
                    b - near <= x0 < d and x1 >= b or a + near >= x1 > c and x0 <= a):
            return True
    return False


def next_line(lines: list[Line], line: Line) -> Line | None:
    """The line that continues this one in the same paragraph."""
    if not line.text.strip():
        return None
    b = _below(line, lines)
    return b if b and _follows(line, b, _right_edge(line, lines), lines) else None


def _below(a: Line, lines: list[Line]) -> Line | None:
    """The nearest line under this one."""
    angle, base, x0, x1 = a.angle, a.base - 1, a.x0, a.x1
    return max((o for o in lines if o.base < base and abs(o.angle - angle) < 0.01
                and o.host is None and o.x0 < x1 and o.x1 > x0),
               key=lambda o: o.base, default=None)


def paragraph(lines: list[Line], index: int) -> tuple[list[int], float]:
    """Indexes of the line and those that continue it, and the column's right edge."""
    line = lines[index]
    right = _right_edge(line, lines)
    out = [index]
    while True:
        a = lines[out[-1]]
        b = _below(a, lines)
        if b is None or not _follows(a, b, right, lines):
            break
        out.append(b.index)
    ends = [edit._ink(lines[k])[1] for k in out[:-1]]
    if _justified(out, lines):
        return out, statistics.median(ends)
    # The column is narrower than others on the page where a word that starts a line would
    # have fitted on the line before.
    for a, b in zip(out, out[1:]):
        a, b = lines[a], lines[b]
        room = edit._ink(a)[1] + _gap(a) + _words(b.chars, _main_op(b).em)[0][2]
        right = min(right, room - 0.6)
    return out, max(ends, default=right) if right < max(ends, default=right) else right


def _justified(members: list[int], lines: list[Line]) -> bool:
    """Whether the lines of a paragraph, apart from its last one, all end at the same place."""
    ends = [edit._ink(lines[k])[1] for k in members[:-1]]
    if len(ends) < 2:
        return bool(ends) and edit.detect_alignment(lines[members[0]], lines) == "width"
    mid = statistics.median(ends)
    if sum(abs(e - mid) < 1.2 for e in ends) >= 0.7 * len(ends):
        return True
    # In a short paragraph one line that hangs out a little must not decide it.
    return sum(abs(e - mid) < 0.3 for e in ends) >= 0.6 * len(ends) \
        and all(abs(e - mid) < 3 for e in ends)


def fit(before: list[Line], line: Line, index: int) -> tuple[float, float, bool] | None:
    """(width used, width of the column, whether words should move on) of a line as edited.

    None when no other line shows how wide the column is. The word gaps of a justified line
    may shrink a little before it counts as too wide.
    """
    if not line.text.strip():
        return None
    old = before[index]
    style = _style_of(old)
    if not any(o is not old and o.angle == old.angle and abs(o.x0 - old.x0) < NEAR
               and o.text.strip() and _style_of(o) == style for o in before):
        return None
    members, right = paragraph(before, index)
    if len(members) < 2 and edit._ink(old)[1] > right - 0.1:
        return None             # the widest one says nothing about the room it has
    used, room = _natural(line), right - old.x0
    slack = 0.04 * _main_op(line).em * (len(line.text.split()) - 1) \
        if len(members) > 1 and _justified(members, before) else 0
    return used, room, len(members) > 1 and used > room + 0.5 + slack


def overflows(before: list[Line], line: Line, index: int) -> bool:
    """Whether a line, as edited, outgrew its column and has lines to flow into."""
    found = fit(before, line, index)
    return bool(found and found[2])


def _one_word(carry: list, text: str, vocabulary) -> tuple[str, str] | None:
    """(what the hyphen becomes, the whole word) when moved words end in a broken one.

    The word is empty if there was no hyphenation to undo, as in a range of numbers.
    """
    head, first = "".join(c.text for c in carry).split()[-1], (text.split() or [""])[0]
    if len(head) < 2 or not first or first.strip(".,;:") in SUSPENDED:
        return None
    if head[-1] in "–—" or head[-1] in HYPHENS and not first[0].islower():
        return "kept", ""
    if head[-1] not in HYPHENS:
        return None
    a, b = head[:-1].lstrip("([“‘\"'"), first.rstrip(".,;:!?)]”’\"'")
    joined, split = (a + b, "dropped"), (a + head[-1] + b, "kept")
    if "-" in a or "-" in b:            # as in state-of-the-art
        return split[::-1]
    known = vocabulary()
    one, two = known[joined[0].lower()], known[f"{a}-{b}".lower()]
    if one or two:
        return (joined if one >= two else split)[::-1]
    return (split if _two_words(a.lower(), b.lower(), known) else joined)[::-1]


def _is_ending(text: str) -> bool:
    return len(text) <= LONGEST and ENDING.fullmatch(text) is not None


def _two_words(a: str, b: str, known) -> bool:
    """Whether a and b are words that a hyphen joins, judged by the words used around them."""
    if not known[a] or a in COMMON or _is_ending(b) or (
            b[0] == a[-1] and _is_ending(b[1:])):       # as in “control-lable”
        return False
    if known[b]:
        return min(len(a), len(b)) > 2
    return bool(known["the"]) and len(a) > 5 and len(b) > 3     # German joins words without one


def _first_changes(line: Line, found: list, cut: int, end: int) -> list:
    """What to change in the line that was typed into, when characters cut to end move on.

    found: what was typed. cut and end count characters of the line with that in it.
    """
    out, at, pos = [], 0, 0             # so far in the new line and in the old one
    for i, j, text in [*found, (len(line.chars), len(line.chars), "")]:
        lo, hi = max(cut, at), min(end, at + i - pos)
        if lo < hi:
            out.append((pos + lo - at, pos + hi - at, ""))
        at += i - pos
        lo, hi = max(cut - at, 0), min(end - at, len(text))
        if i < j or text:
            out.append((i, j, text[:lo] + text[hi:] if lo < hi else text))
        at, pos = at + len(text), j
    joined: list = []
    for i, j, text in out:
        if joined and joined[-1][1] == i and _same_look(line, joined[-1], (i, j, text)):
            i, _, before = joined.pop()
            text = before + text
        joined.append((i, j, text))
    return joined


def _same_look(line: Line, a: tuple, b: tuple) -> bool:
    """Whether new text in two changes side by side looks the same when they are made as one.

    It takes on the look of what it replaces, which must not be that of words moving away.
    """
    whole = edit.style_op(line, a[0], b[1], a[2] + b[2])
    alone = [edit.style_op(line, *c) for c in (a, b) if c[2]]
    return all(op is whole or op.font is whole.font and edit._alike(op, whole) for op in alone)


def apply(doc, page: int, index: int, new: str, squeeze: float = 0) -> list:
    """Type into a line and carry words down until everything fits.

    All of it is worked out on the page as it is and then written at once.
    squeeze: how far the word gaps of justified lines may shrink to make room.
    """
    before = doc.page_text(page).lines
    members, right = paragraph(before, index)
    if len(members) < 2:
        raise EditError("This line has no following lines to move words into.")
    justified, whole = _justified(members, before), []
    pt, line, notes = doc._with_letters(page, index, new)
    found = edit.changes(line, new)
    typed = edit.edit_line(doc, pt, line, new, "left")
    carry: list = []            # characters on their way down
    for k in members:
        line = pt.lines[k]
        own, front = typed.line if k == index else line, []
        if carry:
            hyphen = _one_word(carry, line.text, lambda: doc.vocabulary(page))
            if hyphen and hyphen[1]:
                whole.append(f"“{hyphen[1]}”")
            if hyphen and hyphen[0] == "dropped":
                carry = carry[:-1]
            front = carry if hyphen else [*carry, _blank(line)]
        elif k != index:
            break
        chars = [*front, *own.chars]
        em = _main_op(line).em
        words, gap, x0 = _words(chars, em), _gap(own), edit._ink(line)[0]
        other = _beside(line, right, before)
        if other and k != members[-1]:
            raise EditError(f"“{other.text.strip()[:30]}” stands in the same row, so words cannot "
                            "move down here. Shorten the text a little.")
        room = (other.x0 - gap if other else right) - x0 + 0.5
        keep, used, give = 0, 0.0, squeeze * em if justified else 0
        for *_, w in words:
            w += _between(chars, words, keep, gap, em)
            if keep and used + w > room + give * keep:
                break
            used += w
            keep += 1
        cut, start, end = words[keep - 1][1], len(chars), words[-1][1]
        if keep == len(words):
            cut = end
        elif k == members[-1]:
            raise NoRoom(FULL)
        else:
            start = words[keep][0]
        if k == index:
            changes = _first_changes(line, found, cut, end)
        elif cut <= len(front):     # nothing of the line itself stays here
            changes = [(0, end - len(front), chars[:cut])]
        else:
            changes = [(0, 0, front)] + (
                [(cut - len(front), end - len(front), "")] if cut < end else [])
        carry = chars[start:end]
        away = line.chars[changes[-1][0]:changes[-1][1]] if changes else []
        if carry and edit.layer(line, 0):
            raise EditError(edit.TWICE)
        if carry and any(anchor in away for anchor, _ in line.marks):
            raise EditError("A word that would move carries a small raised or lowered mark. "
                            "Shorten the text or edit the lines one by one.")
        wide = justified and k != members[-1] or used > room
        if k == members[-1] and not wide:       # its word gaps can be wider than they need to be
            ink = edit._ink(own)
            added = sum(_width(c, em) for c in front)
            wide = ink[1] - ink[0] + added > room and len(words) > 1
        try:
            doc.queue(page, line, changes, "width" if wide else "left", room - 0.5 if wide else None)
        except edit.TooDifferent:
            if not carry:
                raise NoRoom(FULL) from None
            doc.queue(page, line, changes, "width", min(used, room - 0.5))
            notes.append("One line is now shorter than the others, because the next word is long.")
    doc.write_queue()
    if whole:
        notes.append("In one piece again, because the line ends elsewhere now: "
                     + ", ".join(dict.fromkeys(whole)) + ".")
    return [n for n in dict.fromkeys(notes)]


def _blank(line: Line) -> Char:
    """A space like the others on this line."""
    spaces = [c for c in line.chars if c.op and c.text == " "]
    style = _style_of(line)
    return next((c for c in spaces if _style(c) == style and c.op.mode == _main_op(line).mode),
                None) or next(iter(spaces), Char(" ", 0, 0.28 * _main_op(line).em))


def replace_wrapped(doc, hit, new: str) -> list:
    """Replace words that start on one line and end on the next.

    As much of the new text as fits stays on the first line and the rest starts the second,
    so the lines break where they would have.
    """
    lines = doc.page_text(hit.page).lines
    a, b = lines[hit.line], lines[hit.next_line]
    words = new.split()
    em, free = _main_op(a).em, _right_edge(a, lines) + 0.5
    op = next(c.op for c in reversed(a.chars[:hit.end]) if c.op)

    def width(text):
        total = 0.0
        for ch in text:
            code = op.font.encode(ch)
            total += 0.5 * em if code is None else (
                op.width(code) * op.size + op.tc) * op.th * op.unit
        return total
    head, tail = a.text[:hit.start], b.text[hit.next_end:]
    at, fits = a.edges()[hit.start], 0
    while fits < len(words) and at + width(" ".join(words[:fits + 1])) <= free:
        fits += 1
    if not fits and not head.strip():
        fits = 1                    # a line may not end up empty
    first = (head + " ".join(words[:fits])).rstrip()
    lead = b.text[:len(b.text) - len(b.text.lstrip())]
    second = lead + (" ".join(words[fits:]) + tail).lstrip()
    if not second.strip():
        raise EditError("That would leave the next line empty. Edit it by hand.")
    notes = []
    if second != b.text:            # the lower line first, while the upper one is in its place
        notes += doc.edit_fitting(hit.page, b.index, second)
    now = doc.page_text(hit.page).lines
    if hit.line >= len(now) or now[hit.line].text != a.text:
        raise EditError("The lines of this paragraph cannot be told apart safely.")
    if first != a.text:
        # What followed the match on this line was only a space, so nothing else moves.
        notes += doc.edit_fitting(hit.page, hit.line, first + a.text[len(a.text.rstrip()):])
    return list(dict.fromkeys(notes))
