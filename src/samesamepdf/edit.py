"""Changes the text of one line by rewriting only the operators that draw it."""
from __future__ import annotations

import io
import math
import re
import statistics
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass, field, replace
from itertools import accumulate, islice, takewhile

import pikepdf
from fontTools.ttLib import TTFont

from . import drawn, follow
from . import fonts as F
from .content import (
    REPEATED,
    SPACE_GAP,
    Char,
    EditError,
    Line,
    PageText,
    line_box,
    line_start,
    meet,
)
from .diffing import Matcher
from .fonts import MOST_CMAP
from .objects import scene
from .rawpdf import (
    WS,
    encode_string,
    number,
    parse_value,
    patch_dict,
    replace_stream,
    splice,
    take,
)

TWICE = ("This text is drawn twice, one on top of the other, to look bold or to have a shadow. The "
         "copies cannot be changed alike here.")


@dataclass
class EditResult:
    objects: dict                               # num -> new body
    boxes: list                                 # page-space areas that may change
    align: str
    notes: list = field(default_factory=list)
    line: Line | None = None                    # the line as it will be, without re-reading it
    off_page: bool = False                      # some of it would be where nobody can see it
    pages: tuple = ()                           # other pages that draw the same text
    edits: dict = field(default_factory=dict)   # stream number -> [(start, end, new bytes)]
    moved: follow.Moved | None = None           # where each character of the line went


ALIGNMENTS = ("auto", "left", "center", "right", "width")
MOST_STEPS = 500_000        # to compare a line with its new text, while somebody types
DOUBLE = 0.085      # em; parsers usually see an extra space from 0.1 em


# ------------------------------------------------------------------- alignment

def _ink(line: Line) -> tuple[float, float]:
    """Edges of the visible text; trailing spaces say nothing about alignment."""
    seen = [c for c in line.chars if not c.text.isspace()]
    return seen[0].x0, seen[-1].x1


def _stretched(line: Line, lines: list[Line]) -> bool:
    """Whether the word gaps were all stretched or tightened by about the same amount."""
    cs, extra = line.chars, []
    # Word spacing that never varies is a style; justification varies it by line.
    varies = len({round(op.tw, 3) for o in lines for op in o.ops}) > 1
    for c, nxt in zip(cs, cs[1:]):
        if c.op and c.text == " " and nxt.op and nxt.text != " ":
            wide = c.op.tw * c.op.th * c.op.unit if c.code == b" " and varies else 0
            extra.append((nxt.x0 - c.x1 + wide) / c.op.em)
    if len(extra) < 4:
        return False
    mid = statistics.median(extra)
    return abs(mid) > 0.012 and sum(
        abs(e - mid) < 0.35 * abs(mid) for e in extra) >= 0.8 * len(extra)


def detect_alignment(line: Line, lines: list[Line]) -> str:
    if _stretched(line, lines):
        return "width"
    h = line.bbox[3] - line.bbox[1]
    x0, x1 = _ink(line)
    beside = [o for o in lines if o is not line and abs(o.angle - line.angle) < 0.01
              and 0.5 * h < abs(o.base - line.base) < 3 * h and o.host is None
              and o.x0 < line.x1 and o.x1 > line.x0]
    near = [_ink(o) for o in beside]
    left = [o for o in near if abs(o[0] - x0) < 0.8]
    right = [o for o in near if abs(o[1] - x1) < 0.8]
    both = [o for o in left if o in right]
    # A comma or hyphen at the end may hang out a little further than the lines around it.
    close = [o[1] for o in left if abs(o[1] - x1) < 0.25 * h]
    if len(close) > 1 and max(close) - min(close) < 0.8:
        both = close
    if both and line.text.strip().count(" ") >= 3 and x1 - x0 > 12 * h:
        return "width"
    if [o for o in right if o not in left] and not [o for o in left if o not in right]:
        # The first line of a justified paragraph is set in; the next one starts further left.
        after = max((o for o in beside if o.base < line.base), key=lambda o: o.base, default=None)
        if after and 0 < x0 - _ink(after)[0] < 4 * h and abs(_ink(after)[1] - x1) < 0.8 \
                and line.text.strip().count(" ") >= 3 and x1 - x0 > 12 * h:
            return "width"
        return "right"
    mid = (x0 + x1) / 2
    if not left and not right and any(
            abs((o[0] + o[1]) / 2 - mid) < 0.8 and abs(o[0] - x0) > 2 for o in near):
        return "center"
    return "left"


def first_form(line: Line, page_text: PageText) -> tuple[Line, list[Line]]:
    """The line as it was in the file that was opened, with the lines around it then.

    An earlier edit can have pushed the line past its margin or unstretched it, so the
    original says best how it is meant to be set.
    """
    first, by_height = page_text.heights
    if first is not page_text.first:
        by_height = sorted(page_text.first, key=lambda o: o.base)
        page_text.heights = page_text.first, by_height
    start = bisect_right(by_height, line.base - 0.5, key=lambda o: o.base)
    found = [o for o in takewhile(lambda o: o.base < line.base + 0.5, islice(by_height, start, None))
             if abs(o.angle - line.angle) < 0.01 and o.x0 < line.x1 and line.x0 < o.x1]
    if not found:
        return line, page_text.lines
    # Text that was moved can stand on top of other text.
    return min(found, key=lambda o: (o.text != line.text, abs(o.x0 - line.x0))) \
        if len(found) > 1 else found[0], page_text.first


def alignment(line: Line, page_text: PageText) -> str:
    return detect_alignment(*first_form(line, page_text))


# ------------------------------------------------------------------ the change

@dataclass
class _New:
    code: bytes | None      # None for a gap instead of a space glyph
    adv: float
    space: bool
    text: str = ""
    target: float = 0
    tf: tuple = ()          # font name and size to switch to, if not the operator's own
    pen: object = None      # operator that draws it
    lead: float | None = None   # distance to the character before it, if that is known
    look: tuple = ()            # (font selection, color) to switch to, if not the operator's own
    was: object = None          # the character of the page that this is, in another place


class TooDifferent(EditError):
    """The text cannot be spread or squeezed to the width it should have."""


class _Spacing:
    """How this file sets neighbouring characters: kerning, tracking and word gaps.

    Programs store these as small moves between characters. New text gets the same
    moves, so it does not look tighter or looser than the text around it.
    """

    def __init__(self, line: Line, lines: list[Line], op):
        self.op, self.pairs = op, {}
        self.letter = self.before = self.after = 0.0
        for o in (line, *(x for x in lines if x is not line)):
            letters, pre, post = [], [], []
            for a, b in zip(o.chars, o.chars[1:]):
                if not (self.alike(a) and self.alike(b) and joined(a, b)):
                    continue
                gap = (b.x0 - a.x1) / op.em
                if a.text == " ":
                    post.append(gap)
                elif b.text == " ":
                    pre.append(gap)
                elif abs(gap) < 0.5:
                    letters.append((a.text, b.text, gap))
            usual = statistics.median(g for *_, g in letters) if letters else 0.0
            for a, b, gap in letters:
                self.pairs.setdefault((a, b), []).append(gap - usual)
            if o is line:
                self.letter = usual
                self.before = statistics.median(pre) if len(pre) > 1 else 0.0
                self.after = statistics.median(post) if len(post) > 1 else 0.0

    def alike(self, c) -> bool:
        return isinstance(c, _New) or bool(
            c.op and c.op.font is self.op.font and abs(c.op.em - self.op.em) < 0.01 * self.op.em)

    def between(self, a, b) -> float:
        """Extra distance the file would put between two characters."""
        if getattr(a, "tf", ()) or getattr(b, "tf", ()):    # kerning of another font is unknown
            if None in (a.code, b.code) or " " not in (a.text, b.text):
                return self.letter * self.op.em if abs(self.letter) > 0.003 else 0.0
        if not (self.alike(a) and self.alike(b)) or None in (a.code, b.code):
            return 0.0
        if a.text == " ":
            gap = self.after
        elif b.text == " ":
            gap = self.before
        else:
            gap = self.letter + statistics.median(self.pairs.get((a.text, b.text), [0.0]))
        return gap * self.op.em if abs(gap) > 0.003 else 0.0


def joined(a, b) -> bool:
    """Whether b's position follows from a's rather than being set on its own."""
    return a.op is b.op or b.op.continues


OPENING, CLOSING = "“‘«‹", "”’»›"


def sticks(chars, k: int) -> bool:
    """Whether a space only keeps two quotation marks apart, as in “ ‘, and is no word gap."""
    before = next((c.text[-1] for c in reversed(chars[:k]) if c.text.strip()), "")
    after = next((c.text[0] for c in chars[k + 1:] if c.text.strip()), "")
    return bool(before and after) and any(
        before in marks and after in marks for marks in (OPENING, CLOSING))


def changes(line: Line, new: str) -> list[tuple]:
    """Every run of characters to replace, with its replacement, from left to right.

    What stands between two changes is left as it is. Typed again, it would all take on the
    font of the first letter, and lose its kerning and its color.
    """
    whole = _diff(line, new)
    if not whole:
        return []
    old = line.text
    a, b = (re.findall(r"\s+|\S+", t) for t in (old, new))
    words = Matcher(a, b, MOST_STEPS)
    at, bt = ([0, *accumulate(map(len, t))] for t in (a, b))
    spans = [(at[i], at[j], bt[u], bt[v]) for tag, i, j, u, v
             in words.get_opcodes() if tag != "equal"]
    if len(spans) < 2 or words.spent[0] > MOST_STEPS:
        return [whole]
    starts = [0, *accumulate(len(c.text) for c in line.chars)]
    out: list = []
    for k, _ in enumerate(spans):
        # The part between the changes before and after this one, compared like a whole line.
        lo, lo_new = (spans[k - 1][1], spans[k - 1][3]) if k else (0, 0)
        hi, hi_new = (spans[k + 1][0], spans[k + 1][2]) if k + 1 < len(spans) else (
            len(old), len(new))
        p, s = _same_ends(old[lo:hi], new[lo_new:hi_new])
        i = max(n for n, v in enumerate(starts) if v <= lo + p)
        j = max(i, min(n for n, v in enumerate(starts) if v >= hi - s))
        if starts[i] < lo or starts[j] > hi:
            return [whole]          # one glyph draws text on both sides of the gap
        text = new[lo_new + starts[i] - lo:hi_new - (hi - starts[j])]
        if out and not old[starts[out[-1][1]]:starts[i]].strip() and len(
                {c.op for c in line.chars[out[-1][0]:j] if c.op}) < 2:
            i0, j0, before = out.pop()      # neighbouring words that look the same
            i, text = i0, before + old[starts[j0]:starts[i]] + text
        out.append((i, j, text))
    return out


def _same_ends(old: str, new: str) -> tuple[int, int]:
    """How many characters two texts have in common at the start and, after that, at the end."""
    p = s = 0
    while p < min(len(old), len(new)) and old[p] == new[p]:
        p += 1
    while s < min(len(old), len(new)) - p and old[-1 - s] == new[-1 - s]:
        s += 1
    return p, s


def _diff(line: Line, new: str):
    """Smallest run of whole characters to replace, and its replacement."""
    old = line.text
    if new == old:
        return None
    p, s = _same_ends(old, new)
    starts, pos = [], 0
    for c in line.chars:
        starts.append(pos)
        pos += len(c.text)
    starts.append(pos)
    i = max(k for k, v in enumerate(starts) if v <= p)
    j = min(k for k, v in enumerate(starts) if v >= len(old) - s)
    j = max(i, j)
    return i, j, new[starts[i]:len(new) - (len(old) - starts[j])]


def _reject_complex(text: str):
    for ch in text:
        cp = ord(ch)
        if (unicodedata.bidirectional(ch) in ("R", "AL", "AN") or unicodedata.combining(ch)
                or 0x0900 <= cp <= 0x0DFF or 0x0E00 <= cp <= 0x0EFF or 0x1000 <= cp <= 0x109F
                or 0x1780 <= cp <= 0x17FF):
            raise EditError(f"Typing “{ch}” needs script shaping, which is not supported yet. "
                            "The document has not been changed.", ch)


def style_op(line: Line, i: int, j: int, text: str = ""):
    """Operator whose font and size new text at this position should use."""
    for c in line.chars[i:j]:
        if c.op and (c.text.strip() or not text.strip()):
            return c.op
    left = [c.op for c in reversed(line.chars[:i]) if c.op]
    right = [c.op for c in line.chars[i:] if c.op]
    if not left and not right:
        raise EditError("This line has no editable text.")
    # Spaces are often set in a font or color of their own that nobody can see, or are not
    # drawn at all, so the letters next to them decide, and of those with the same looks, one
    # whose font has the new letters.
    seen = [next((c.op for c in side if c.op and c.text.strip()), None)
            for side in (reversed(line.chars[:i]), line.chars[i:])]
    seen = [op for op in seen if op] or [*left[:1], *right[:1]]
    first = (left or right)[0]
    if not any(_alike(first, op) for op in seen):
        first = seen[0] if len(seen) < 2 or seen[0].font is line.main.font else seen[-1]
    for op in (first, *seen):
        if _alike(first, op) and all(ch in " \u00a0" or op.font.encode(ch) for ch in text):
            return op
    # No font has them yet. The one that draws the letters here is the one to extend.
    return next((op for op in seen if _alike(first, op)), first)


def _alike(a, b) -> bool:
    return (a.font.family == b.font.family and abs(a.em - b.em) < 0.01 * b.em
            and a.mode == b.mode and a.fill == b.fill)


def missing_characters(line: Line, new: str) -> tuple:
    """(font, characters) of the first font on the page that cannot draw all of the new text."""
    miss: dict = {}
    for i, j, text in changes(line, new):
        font = style_op(line, i, j, text).font
        lacks = [ch for ch in text if ch not in " \u00a0" and font.encode(ch) is None]
        miss.setdefault(id(font), (font, {}))[1].update(dict.fromkeys(lacks))
    return next(((font, list(chars)) for font, chars in miss.values() if chars), (None, []))


def edit_line(doc, page_text: PageText, line: Line, new: str | None, align: str = "auto",
              change: tuple | list | None = None, width: float | None = None,
              font: tuple | None = None, alone: bool = True) -> EditResult:
    """Rewrite one line.

    change: (first character, end, new text) when the caller knows exactly what changes, or
            a list of them from left to right. Instead of text it can hold characters of the
            page, which are drawn the way they are where they come from.
    width:  with align "width", the width the visible text should get.
    font:   (Font, resource name) to redraw the characters given by change with.
    alone:  whether nothing else is written with it. Otherwise finish() has to be called for all.
    """
    if isinstance(change, list):
        found = change
    else:
        new = new.replace("\t", " ").replace("\n", " ").replace("\r", "")
        found = [change] if change else changes(line, new)
    if not found and width is not None:
        found = [(len(line.chars), len(line.chars), "")]
    if not found:
        return EditResult({}, [], align, line=line)
    chars = line.chars
    gaps = [c.x1 - c.x0 for c in chars if c.op is None]
    op = style_op(line, *found[0][:2], "" if font else _text(found[0][2]))

    before, after, deleted = {}, {}, set()
    kept_text, moved, done, grow, begin = [], {}, 0, 0.0, None
    track = follow.Moved(line)
    space = _spacing(page_text, line, op)
    placed: list = []

    def flows(a, b):
        return a is not None and b is not None and a.op and b.op and joined(a, b)

    for i, j, what in found:
        news, where, host = _news(line, i, j, what, font, gaps)
        if news:
            side = after if where == "after" else before
            side.setdefault(id(host), []).extend(news)
            placed.append((i, j, what, news, host))
        prev = chars[i - 1] if i else None
        nxt = chars[j] if j < len(chars) else None
        # Text that is positioned on its own keeps its distance; the rest follows the pen.
        first = news[0] if news else nxt
        if prev is None:
            start = chars[0].x0
        elif first is None:
            start = prev.x1
        elif i == len(chars) or flows(prev, chars[i]):
            start = prev.x1 + space.between(prev, first)
        else:
            start = chars[i].x0
        pos = start
        for k, n in enumerate(news):
            if k:
                pos += space.between(news[k - 1], n) if n.lead is None else n.lead
            n.target = pos + grow
            pos += n.adv
        if nxt is None:
            more = pos - chars[-1].x1
        else:
            if news and i == j and not flows(prev, nxt):
                pass
            elif news and flows(chars[j - 1], nxt):
                pos += space.between(news[-1], nxt)
            elif news:
                pos += nxt.x0 - chars[j - 1].x1
            more = pos - nxt.x0
        moved.update((id(c), grow) for c in chars[done:i])
        kept_text += [*chars[done:i], *news]
        deleted |= {id(c) for c in chars[i:j]}
        begin = start if begin is None else begin
        grow, done = grow + more, j
    moved.update((id(c), grow) for c in chars[done:])
    kept_text += chars[done:]

    notes = []
    chosen = alignment(line, page_text) if align == "auto" else align
    solid = [k for k, c in enumerate(kept_text) if not _is_space(c)] or [0]
    # Of two spaces in a row only one stretches, or the gap would grow twice as much.
    inner = [k for k in range(solid[0], solid[-1]) if _is_space(kept_text[k])
             and not _is_space(kept_text[k + 1]) and not sticks(kept_text, k)]
    lead, extra = 0.0, 0.0
    # How far the word gaps on this line are stretched already.
    code = op.font.encode(" ")
    usual = 0.25 * op.em if code is None else op.width(code) * op.size * op.th * op.unit
    spots = [c.target if isinstance(c, _New) else c.x0 + moved[id(c)] for c in kept_text]
    wide = []
    for k in inner:
        r = k
        while _is_space(kept_text[r - 1]):
            r -= 1
        wide.append(spots[k + 1] - spots[r - 1] - _wide(kept_text[r - 1]))
    stretch = statistics.median(wide) - usual if wide else 0.0
    if chosen == "width":
        ink = _ink(line)
        if width is None:
            short = _ink(first_form(line, page_text)[0])[1] - ink[1] - grow
        else:
            now = _ink(_as_edited(line, kept_text, {id(c): c.x0 + moved[id(c)] for c in kept_text
                                                    if id(c) in moved}, op, begin))
            short = width - (now[1] - now[0])
        extra = short / len(inner) if inner else 0
        most = max((0.6 if width is None else 0.75) * op.em, stretch)
        # A space that is only a gap is lost when little of the gap is left.
        gap = min((_wide(kept_text[k]) for k in inner if _is_gap(kept_text[k])), default=None)
        lost = extra < 0 and gap is not None and gap + extra < 1.1 * SPACE_GAP * op.em
        if not inner or lost or not -0.13 * op.em <= stretch + extra <= most \
                or min(wide) + min(extra, 0) < min(0.1 * op.em, min(wide)):
            if align == "auto":
                notes.append("The new text is too different in length to keep this line's width, "
                             "so its right edge has moved.")
                chosen = "left"
            else:
                raise TooDifferent("The new text is too different in length to keep this line's "
                                   "width. Choose another alignment.")
            extra = 0.0
    if chosen == "right":
        lead = -grow
    elif chosen == "center":
        lead = -grow / 2

    # Parsers read a second space where the gap after a space is wide. When a line has
    # none of those yet, half of a wide gap goes in front of the space, which looks the same.
    split = {}
    total = (stretch + extra) / op.em
    if extra and stretch < DOUBLE * op.em and DOUBLE < total <= 2 * DOUBLE:
        split = dict.fromkeys(inner, (total / 2 - space.before) * op.em)
    elif extra and stretch < DOUBLE * op.em and total > 2 * DOUBLE:
        notes.append("The word gaps on this line are now wide. Some programs may read them as "
                     "double spaces.")

    targets, add, inner_set = {}, 0.0, set(inner)
    for k, c in enumerate(kept_text):
        if isinstance(c, _New):
            c.target += lead + add + split.get(k, 0)
        else:
            targets[id(c)] = c.x0 + lead + add + moved[id(c)] + split.get(k, 0)
        if k in inner_set:
            add += extra
    ops, reach = set(line.ops), []
    for run, shift in _marks_with(line, targets, deleted, kept_text, font):
        ops |= {c.op for c in run}
        if shift is None:
            deleted |= {id(c) for c in run}
            notes.append(f"The small “{_text(run)}” went with it.")
        else:
            targets.update((id(c), c.x0 + shift) for c in run)
        small = Line(run, line.angle, run[0].op.base)
        reach.append(line_box(small, small.x0 + min(shift or 0, 0), small.x1 + max(shift or 0, 0)))

    twins = _with_copies(line, placed, targets, deleted, before, after, font, gaps)
    ops |= {c.op for c in twins}
    if cuts := emptied(page_text, deleted, {k for new in (before, after) for k, some in new.items()
                                            if any(n.text.strip() for n in some)}):
        drawings = scene(doc, page_text.number)
        if drawings.problem or drawings.full or not drawings.through.isdisjoint(cuts):
            raise EditError("A colour or picture shows through these letters, so leave at least one.")

    pieces, own = {}, {o.stream for o in ops}
    parts = [n for n in page_text.parts if page_text.ops[n]]
    for some in (parts, *([n] for n in own.difference(parts))):
        off = 0.0       # how far the pen is off where a part ends; the next one can go on there
        for sid in some:
            if sid not in own and not (abs(off) > 1e-9 and page_text.ops[sid][0].continues):
                off = 0.0
                continue
            data = page_text.data(doc, sid)
            starts, edits = _reposition(page_text.chains, sid, data, targets, deleted, before, after)
            new, off = _rewrite(page_text.ops[sid], data, targets, deleted, before, after, starts, ops, off)
            if edits or new:
                pieces[sid] = edits + new
    doc.reaches_whole(page_text.number, [n for n in parts if n in pieces])
    if not page_text.again.isdisjoint(pieces):
        raise EditError(REPEATED)

    _track(track, line, found, kept_text, targets, deleted, bool(font))
    x0 = min(line.x0, line.x0 + lead)
    x1 = line.x1 + max(grow + lead + extra * len(inner), 0)
    was = _ink(line)[1]
    end = was + (0 if chosen == "width" else grow + lead)
    edited = _as_edited(line, kept_text, targets, op, begin)
    area = line_box(line, x0, x1)
    boxes = [*_with_layers(line, [area, *reach]), *_strays(area, line, edited)]
    tall = line.main.height
    for o in page_text.lines:
        # Also a small raised or lowered mark, which stands on a line of its own.
        if o is not line and o.host is not line and abs(o.angle - line.angle) < 0.01 and (
                abs(o.base - line.base) < 1 or abs(o.base - line.base) < 0.6 * tall
                and o.main.height < 0.8 * tall):
            if was <= o.x0 < end or (o.x1 <= line.x0 and line.x0 + lead < o.x1):
                notes.append(f"The line now runs into “{o.text.strip()[:30]}”.")
                break
    objects = dict.fromkeys(pieces, b"")
    if not alone:
        drawn.along(doc, page_text, [track])        # finish() must not be the first to refuse
    else:
        objects, more, notes_ = finish(doc, page_text, pieces, [track])
        boxes += more
        notes += notes_
    pages = _other_pages(doc, page_text, pieces, line)
    notes += elsewhere(doc.others(pieces, page_text.number))
    return EditResult(objects, boxes, chosen, notes, edited, _beyond(edited, page_text.box)
                      > _beyond(line, page_text.box) + 0.5, pages, pieces, track)


def layer(line: Line, n: int) -> dict:
    """The characters of a line that are drawn once more as part of its text, by their copies.

    n: which of the copies. A space can lie on another one with no doubled word beside it. Then
    nothing looks bolder, and what is typed there belongs on the page once.
    """
    last, before, after = False, [], []
    for c in line.chars:
        last = len(c.copies) > n if c.text.strip() else last
        before.append(last)
    last = False
    for c in reversed(line.chars):
        last = len(c.copies) > n if c.text.strip() else last
        after.append(last)
    return {c.copies[n]: c for c, a, b in zip(line.chars, before, reversed(after), strict=True)
            if len(c.copies) > n and (a or b)}


def emptied(page_text, gone, new=()) -> set:
    """Where the operators are that limit what is drawn later and lose their last letters.

    gone: the ids of deleted characters. new: of those that get new letters beside them. Returns
    (stream, start) of all operators in the same text objects, as Scene.through has them.
    """
    lost, left, where = set(), set(), {}
    for o in (o for some in page_text.ops.values() for o in some if o.cut):
        where.setdefault(o.cut, []).append((o.stream, o.start))
        for c in (it[1] for it in o.items if it[0] == "char"):
            if id(c) in new or c.text.strip() and id(c) not in gone:
                left.add(o.cut)
            elif c.text.strip():
                lost.add(o.cut)
    return {at for cut in lost - left for at in where[cut]}


def _with_copies(line, placed, targets, deleted, before, after, font, gaps) -> dict:
    """Make the same changes in text that is drawn again beneath the line.

    placed: (start, end, what, new characters, host) of every change that adds something.
    Returns the copies with their distance, along the line and up from it.
    """
    out = {}
    for c in (*line.chars, *(c for _, run in line.marks for c in run)):
        for t in c.copies:
            out[t] = round(t.x0 - c.x0, 2), round(t.op.base - c.op.base, 2)
            if id(c) in deleted:
                deleted.add(id(t))
            else:
                targets[id(t)] = targets.get(id(c), c.x0) + t.x0 - c.x0
    for n in range(max((len(c.copies) for c in line.chars), default=0)):
        real = layer(line, n)
        doubled = {id(c) for c in real.values()}
        single = {id(c) for c in line.chars} - doubled
        twin = Line([c.copies[n] if id(c) in doubled else c for c in line.chars],
                    line.angle, line.base)
        for i, j, what, news, host in placed:
            own, where, at = _news(twin, i, j, what, font, gaps)
            if at not in real and (len(host.copies) <= n or id(host) in single):
                continue                # here the text is drawn only once
            if at not in real or not isinstance(what, str) or len(own) != len(news) or (
                    font and at.op.res is not real[at].op.res):
                raise EditError(TWICE)
            for a, b in zip(own, news, strict=True):
                a.target = b.target + at.x0 - real[at].x0
            (after if where == "after" else before).setdefault(id(at), []).extend(own)
    return out


def _track(track, line, found, kept_text, targets, deleted, restyled):
    """Note where every character of the line went, for what stands on the text."""
    news = [n for n in kept_text if isinstance(n, _New)]
    for c in (*line.chars, *(c for _, run in line.marks for c in run)):
        if id(c) in deleted:
            track.gone[c] = None
        elif abs(targets.get(id(c), c.x0) - c.x0) > 1e-6:
            x = targets[id(c)]
            track.places[c] = x, x + c.x1 - c.x0, 0.0
    at = 0
    for i, j, what in found:
        n = len(news) if restyled else len(what)
        mine, at = news[at:at + n], at + n
        track.fresh += [(n, i, j) for n in mine if n.pen]
        for n in mine:
            if n.was is not None and n.was.op:
                x0, x1, _ = track.places.get(n.was, (n.target, 0.0, 0.0))
                track.places[n.was] = min(x0, n.target), max(x1, n.target + n.adv), (
                    line.base - n.was.op.base if line.chars and n.was not in line.chars else 0.0)
        seen = [n for n in mine if not n.space and n.was is None]
        if not seen or not isinstance(what, str):
            continue
        span = seen[0].target, seen[-1].target + seen[-1].adv
        track.gone.update((c, span) for c in line.chars[i:j])
        if i == j:
            chars = line.chars
            track.grew.append((chars[i - 1] if i else None, chars[j] if j < len(chars) else None,
                               *span, what))


def finish(doc, page_text: PageText, pieces: dict, moved: list) -> tuple[dict, list, list]:
    """(objects, areas, notes) with everything along that stands on the text that moved."""
    more, objects, boxes, notes = follow.along(doc, page_text, moved)
    shapes, areas = drawn.along(doc, page_text, moved)
    boxes += areas
    for sid, new in shapes.items():     # a bar that is a letter's drawing is no underline
        more[sid] = [e for e in more.get(sid, ()) if separate({sid: new}, {sid: [e]})]
    pieces = {sid: [*pieces.get(sid, ()), *more.get(sid, ()), *shapes.get(sid, ())]
              for sid in {*pieces, *more, *shapes}}
    for track in moved:         # where text comes to stand, the space of an empty cell or line goes
        ends = [*(p[:2] for p in track.places.values()), *(g[2:4] for g in track.grew),
                *filter(None, track.gone.values())]
        if ends and page_text.spaces():
            area = min(e[0] for e in ends), max(e[1] for e in ends)
            for sid, some in page_text.without_spaces(track.line, area).items():
                pieces[sid] = [*pieces.get(sid, ()), *(e for e in some if separate(pieces, {sid: [e]}))]
    return {**rewritten(doc, page_text, pieces), **objects}, boxes, notes


def _marks_with(line: Line, targets: dict, deleted: set, kept_text: list, font):
    """(characters, shift) of every mark that moves; a shift of None is one to remove.

    A mark goes where the letter goes that it stands behind. If that letter is replaced, it
    keeps its place in front of the next one, and if both are gone, it belonged to them.
    """
    for anchor, run in line.marks:
        k = line.chars.index(anchor)
        after = next((c for c in line.chars[k + 1:] if c.text), None)
        held = next((c for c in (anchor, after) if c is not None and id(c) not in deleted), None)
        if held is not None:
            shift = targets[id(held)] - held.x0
        elif font:
            shift = next(n.target + n.adv for n in reversed(kept_text) if isinstance(n, _New)
                         ) - anchor.x1
        else:
            shift = None
        if shift is None or abs(shift) > 1e-6:
            yield run, shift


def rewritten(doc, page_text: PageText, pieces: dict) -> dict:
    """Objects with these replacements made, given as stream number -> [(start, end, bytes)]."""
    objects, pieces = {}, dict(pieces)
    for sid, (head, before, at) in reversed(page_text.heads.items()):
        if any(a < len(head) for a, _, _ in pieces.get(sid, ())):
            # What changes begins in the part before, so all of it moves here.
            if set(doc.drawn_by.get(sid, ())) != set(doc.drawn_by.get(before, ())):
                raise EditError("Half of this text is also part of another page, which would be "
                                "damaged.")
            pieces[before] = [*pieces.get(before, ()), (at, len(page_text.data(doc, before)), b"")]
        elif sid in pieces:
            pieces[sid] = [(0, len(head), b""), *pieces[sid]]
    for sid, edits in pieces.items():
        body, length = replace_stream(doc.obj(sid), splice(page_text.data(doc, sid), edits, True))
        objects[sid] = body
        objects.update(length)
    return objects


def separate(pieces: dict, more: dict) -> bool:
    """Whether two edits of the same page replace different bytes, so both can be made at once."""
    return not any(a < d and c < b or a == c for sid in more for a, b, _ in more[sid]
                   for c, d, _ in pieces.get(sid, ()))


def _text(what) -> str:
    return what if isinstance(what, str) else "".join(c.text for c in what)


def _spacing(page_text, line, op) -> _Spacing:
    key = line.index, id(op)
    if key not in page_text.spacing:
        page_text.spacing[key] = _Spacing(line, page_text.lines, op)
    return page_text.spacing[key]


def _news(line: Line, i: int, j: int, what, font, gaps) -> tuple:
    """(new characters, side, host) for one change: the host is the character they go next to."""
    chars, inserted = line.chars, _text(what)
    if not font:
        _reject_complex(inserted)
    typed = isinstance(what, str)
    op = style_op(line, i, j, inserted if typed and not font else "")
    if not op.font.supported:
        raise EditError(f"{op.font.typeface} uses a character map that is not supported yet.")
    for o in {id(c.op): c.op for c in (*chars[i:j], *(() if typed else what)) if c.op}.values():
        o.changeable("Editing it would make the two disagree.")
    if inserted:
        op.changeable("Editing it would make the two disagree.")
    if font:
        pen, where, host = _host(chars, i, j, op, *font)
        return _restyled(chars[i:j], pen), where, host
    if not inserted:
        return [], "", None
    if typed:
        miss = [ch for ch in dict.fromkeys(inserted)
                if ch not in " \u00a0" and op.font.encode(ch) is None]
        if miss:
            raise EditError(f"{op.font.typeface} in this file has no “{'”, “'.join(miss)}”.", miss)
    pens: dict = {}

    def pen_for(like):
        """The new operator's looks, and what to write to switch to them."""
        if id(like) not in pens:
            own = op if like is op else replace(
                like, base=op.base, res=like.res if like.in_form or op.in_form else op.res)
            a, b = like.matrix, op.matrix
            if a[2:4] == b[2:4] and like is not op and 0.94 * abs(b[0]) < abs(a[0]) \
                    < 1.06 * abs(b[0]) and a[1] == b[1] == 0:
                # Some programs make each line a little narrower or wider to fill its column.
                own = replace(own, matrix=b, unit=op.unit)
            pens[id(like)] = _host(chars, i, j, own)
        pen, where, host = pens[id(like)]
        other = pen.font is not host.op.font or abs(pen.size - host.op.size) > 0.01 * abs(pen.size)
        return pen, pen.tf if other else (), (
            (pen.tf, pen.fill, pen.mode) if pen is not host.op else ()), where, host
    around = sorted((k for k, c in enumerate(chars) if c.op and c.op.font is op.font),
                    key=lambda k: min(abs(k - i), abs(k - j + 1)))
    codes = [chars[k].code for k in around]
    # All of it goes into one place, so that place is chosen for the first letter.
    lead = op if typed else next((c.op for c in what if c.op), op)
    *_, where, host = pen_for(lead)
    out: list = []
    for k, c in enumerate(what):
        like = op if typed or c.op is None else c.op
        text = c if typed else c.text
        code = c.code if not typed and c.op else op.font.encode(text, codes)
        if code is None:
            out.append(_New(None, statistics.median(gaps) if gaps else 0.25 * op.em, True, text))
            continue
        pen, tf, look, side, at = pen_for(like)
        if at is not host or side != where:
            raise EditError("These words are drawn in ways that cannot be put into one line.")
        near = what[k - 1] if k and not typed else None
        kept = c.x0 - near.x1 if near and c.op and near.op and joined(near, c) \
            and not c.text.isspace() and not near.text.isspace() else None
        out.append(_New(code, pen.room(code), text.isspace(), text, tf=tf, pen=pen, lead=kept,
                        look=look, was=None if typed else c.was or c))
    return out, where, host


def _host(chars, i, j, op, font=None, name=None):
    """(pen, side, character) for new text: the operator it goes into and on which side of whom.

    The pen is that operator as it will draw the new text, with the looks of op. New text
    often goes next to a space, and that can belong to an operator with another font.
    """
    inside = [c for c in chars[i:j] if c.op]
    if font:
        if not op.tf:
            raise EditError("This text takes its font from a graphics state, so its style cannot "
                            "be changed.")
        return replace(op, font=font, tf=(name, op.tf[1])), "before", inside[0]
    own = next((c for c in inside if c.op is op), None)
    if own:
        return op, "before", own
    sides = [("before", c) for c in inside[:1]] + [
        ("after", next((c for c in reversed(chars[:i]) if c.op), None)),
        ("before", next((c for c in chars[j:] if c.op), None))]
    ways = [(_as_pen(c.op, op), side, c) for side, c in sides if c]
    ways = [w for w in ways if w[0]]
    if not ways:
        raise EditError("New letters at this place would not look like the ones next to them. "
                        "Type them inside a word instead.")
    return next((w for w in ways if w[0] is w[2].op), ways[0])


def _as_pen(host, op):
    """The operator host with the font and size of op, or None if it cannot draw like op."""
    if not host.th:
        return None
    size = op.size * op.th * op.unit / (host.th * host.unit)
    mine, other = ([z * o.th * o.matrix[0], z * o.th * o.matrix[1], z * o.matrix[2],
                    z * o.matrix[3]] for o, z in ((op, op.size), (host, size)))
    if (max(abs(a - b) for a, b in zip(mine, other)) > 0.01 * max(map(abs, mine))
            or abs(host.base - op.base) > 0.02 * op.em):
        return None
    # Letters can be filled or invisible (3) in turn. Outlined ones have a second color, and the
    # ones from 4 on cut out what is drawn later.
    if host.mode != op.mode and {host.mode, op.mode} != {b"0", b"3"}:
        return None
    if host.alpha != op.alpha or host.blend != op.blend:
        return None
    if host.fill != op.fill and op.mode not in (b"0", b"3"):
        return None
    if host.fill != op.fill and (None in (host.fill, op.fill) or host.res is not op.res
                                 and b"/" in host.fill + op.fill):
        return None             # its color has no name here
    if host.font is op.font and abs(size - host.size) < 0.01 * abs(size):
        same = host.fill == op.fill and host.mode == op.mode
        return host if same else replace(host, fill=op.fill, mode=op.mode)
    if not host.tf or not op.tf or host.res is not op.res:      # no font could be selected here
        return None
    number_ = op.tf[1] if abs(size - op.size) < 1e-6 * abs(size) else b"%g" % size
    return replace(host, font=op.font, size=size, tf=(op.tf[0], number_), fill=op.fill,
                   mode=op.mode)


def _with_layers(line: Line, boxes: list) -> list:
    """The boxes, widened by the outline of the letters, and the same for each copy beneath."""
    chars = [*line.chars, *(c for _, run in line.marks for c in run)]
    cos, sin = math.cos(line.angle), math.sin(line.angle)
    layers = {(0.0, 0.0): max(op.outline for op in line.ops)}
    for c in chars:
        for t in c.copies:
            at = round(t.x0 - c.x0, 2), round(t.op.base - c.op.base, 2)
            layers[at] = max(layers.get(at, 0), t.op.outline)
    out = []
    for (dx, dy), pad in layers.items():    # half of it lies outside, and corners reach further
        x, y = dx * cos - dy * sin, dx * sin + dy * cos
        out += [(b[0] + x - pad, b[1] + y - pad, b[2] + x + pad, b[3] + y + pad) for b in boxes]
    return out


def changed_area(line: Line) -> list:
    """Page areas that a line, with everything drawn beneath it, takes up."""
    return _with_layers(line, [line_box(line, *_ink(line))])


def seen_area(line: Line) -> list:
    """The same with the letters that reach out of it, such as signs of an icon font."""
    area = changed_area(line)
    return area + _strays(area[0], line)


def _strays(area, *lines) -> list:
    """Boxes of the letters that reach out of the area their line takes up."""
    out = {}
    for line in lines:
        for *_, b in line.ink():
            if b[0] < area[0] or b[1] < area[1] or b[2] > area[2] or b[3] > area[3]:
                out[tuple(round(v, 2) for v in b)] = b
    return list(out.values())


def elsewhere(pages) -> list[str]:
    """What to say about an edit that also shows on other pages."""
    some = list(islice(pages, 6))       # looking at all of them could take a while
    names = ", ".join(str(p + 1) for p in some[:5]) + ", …" * (len(some) > 5)
    return [f"The same content is drawn on page {names}, so it changes there too."] * bool(some)


def _other_pages(doc, page_text, objects, line) -> tuple:
    """Pages other than this one that draw the changed content themselves."""
    pages = {k for sid in objects for k in doc.drawn_by.get(sid, ())}
    pages = tuple(sorted(pages - {page_text.number}))
    for k in pages:
        fonts = doc.pdf.pages[k].resources.get("/Font", {})
        for op in line.ops:
            f = fonts.get(op.tf[0].decode("latin-1")) if op.tf else None
            if op.tf and (f is None or f.objgen != op.font.obj.objgen):
                raise EditError(f"The same text is drawn on page {k + 1} with another font, where "
                                "the new letters could come out wrong.")
    return pages


def _beyond(line: Line, page: tuple) -> float:
    """How far the visible text reaches past the edge of the page or of its clip."""
    ink = {id(c): (a, b) for c, a, b, _ in line.ink()}
    out = 0.0
    for c in line.chars:
        area = meet(page, c.op.clip) if c.op else ()
        if not area or c.text.isspace():
            continue
        side = 0.1 * (c.x1 - c.x0)      # about what is empty beside a letter
        # Halfway up the letter: one that only loses its tail is still there to be read.
        mid = c.op.base - line.base + sum(c.op.reach) / 2
        for x in ink.get(id(c), (c.x0 + side, c.x1 - side)):
            px, py = line.point(x, mid)
            out = max(out, area[0] - px, area[1] - py, px - area[2], py - area[3])
    return out


def _is_gap(c) -> bool:
    return c.code is None if isinstance(c, _New) else c.op is None


def _wide(c) -> float:
    return c.adv if isinstance(c, _New) else c.x1 - c.x0


def _as_edited(line, kept_text, targets, op, begin) -> Line:
    """The line with every character where the edit puts it."""
    out = []
    for c in kept_text:
        if isinstance(c, _New):
            out.append(Char(c.text, c.target, c.target + c.adv,
                            None if c.code is None else c.pen, c.code or b"", c.was))
        else:
            x = targets[id(c)]
            out.append(Char(c.text, x, x + c.x1 - c.x0, c.op, c.code, c))
    if not any(c.op for c in out):
        out = [Char("", begin, begin, op)]
    new = Line(out, line.angle, line.base, index=line.index)
    new.bbox = line_box(new, new.x0, new.x1)
    return new


def next_to_style(line: Line, start: int, end: int, bold, italic):
    """First piece of text[start:end] in another style: (first, end, operator, wanted face)."""
    pos, inside = 0, []
    for k, c in enumerate(line.chars):
        if pos < end and pos + len(c.text) > start:
            inside.append(k)
        pos += len(c.text)
    for k in inside:
        op = line.chars[k].op
        if op is None or line.chars[k].text.isspace():
            continue
        face, b, i = op.font.style
        want = face, b if bold is None else bold, i if italic is None else italic
        if want == op.font.style:
            continue
        op.changeable("Its style cannot be changed safely.")
        last = k + 1
        for m in range(k + 1, inside[-1] + 1):
            c = line.chars[m]
            if c.op not in (op, None):
                break
            if c.op and not c.text.isspace():
                last = m + 1
        return k, last, op, want
    return None


def _restyled(chars, pen) -> list:
    """The same characters as pen draws them, which has another font of the page."""
    font = pen.font
    out = []
    for c in chars:
        if c.op is None:
            out.append(_New(None, c.x1 - c.x0, True, c.text))
            continue
        for t in [c.text] if font.encode(c.text) else c.text:
            code = font.encode(t)
            if code is None:
                raise EditError(f"{font.typeface} in this file has no “{t}”.", t)
            out.append(_New(code, pen.room(code), t.isspace(), t, tf=pen.tf, pen=pen,
                            look=(pen.tf, pen.fill, pen.mode), was=c))
    return out


def _is_space(c) -> bool:
    return c.space if isinstance(c, _New) else c.text.isspace()


def _start_shift(op, targets, deleted, before, after) -> float:
    """How far the first thing an operator draws has to move."""
    first = None
    for it in op.items:
        if it[0] != "char":
            continue
        c = it[1]
        first = c.x0 if first is None else first
        for n in before.get(id(c), ()):
            if n.code is not None:
                return n.target - first
        if id(c) not in deleted:
            return targets.get(id(c), c.x0) - first
        for n in after.get(id(c), ()):
            if n.code is not None:
                return n.target - first
    return 0.0


def _reposition(chains, sid, data, targets, deleted, before, after):
    """Move whole pieces of text by changing the operators that place them.

    That is how the original program would have written them. Some parsers rely on it,
    because they do not follow offsets inside the text operators. Returns the resulting
    shift of every operator that starts at a mover, and the number replacements.
    """
    starts, edits = {}, []
    for chain in chains:
        if not any(m.stream == sid for m in chain):
            continue
        want = []
        for m in chain:
            op = next((o for o in m.ops if any(i[0] == "char" for i in o.items)), None)
            d = _start_shift(op, targets, deleted, before, after) if op else None
            want.append((0.0 if d is not None and abs(d) <= 0.002 * op.em else d, op))
        if not any(d for d, _ in want):
            continue
        fixed = any(m.stream != sid for m in chain)
        prev = (0.0, 0.0)       # page-space shift of the previous mover
        for k, (m, (d, op)) in enumerate(zip(chain, want)):
            free = not fixed and m.operator in (b"Td", b"TD", b"Tm") and len(m.numbers) == 2
            if not free or d is None:       # it goes wherever the one before it goes
                shift = prev
            else:
                shift = (d * math.cos(op.angle), d * math.sin(op.angle))
                after_it = next(((n, w) for n, w in zip(chain[k + 1:], want[k + 1:])
                                 if w[0] is not None or n.operator in (b"Td", b"TD")), None)
                if d and after_it and after_it[0].operator not in (b"Td", b"TD"):
                    if after_it[1][0] != d:     # the next line would be dragged along
                        shift = (0.0, 0.0)
                step = shift if m.operator == b"Tm" else (shift[0] - prev[0], shift[1] - prev[1])
                if not d and max(map(abs, step)) > 1e-6:        # it stays where it was
                    down = data[slice(*m.numbers[1])] if m.operator == b"TD" else b""
                    edits.append((m.numbers[0][0], m.end, line_start(m.line, m.frame, down)))
                else:
                    got = _change_numbers(m, data, step, op.em, edits)
                    shift = got if m.operator == b"Tm" else (got[0] + prev[0], got[1] + prev[1])
            if op:
                starts[id(op)] = shift[0] * math.cos(op.angle) + shift[1] * math.sin(op.angle)
            prev = shift
    return starts, edits


def _change_numbers(m, data, step, em, edits) -> tuple[float, float]:
    """Add a page-space step to a mover's operands. Returns the step after rounding."""
    a, b, c, d = m.frame
    det = a * d - b * c
    if not det or max(map(abs, step)) < 1e-6:
        return 0.0, 0.0
    moves = (step[0] * d - step[1] * c) / det, (step[1] * a - step[0] * b) / det
    scale = max(math.hypot(a, b), math.hypot(c, d))
    if m.operator == b"TD" and abs(moves[1]) * scale > 1e-4:
        return 0.0, 0.0         # its vertical operand also sets the line spacing
    got, new = [], []
    for (s, e), by in zip(m.numbers, moves):
        if abs(by) * scale < 1e-4:
            got.append(0.0)
            continue
        raw = data[s:e]
        old = number(raw)
        places = max(len(raw.partition(b".")[2]), 2, math.ceil(math.log10(scale / (3e-5 * em))))
        text = b"%.*f" % (places, old + by)
        got.append(float(text) - old)
        new.append((s, e, text))
    edits += new
    return got[0] * a + got[1] * c, got[0] * b + got[1] * d


def _rewrite(ops, data, targets, deleted, before, after, starts, mine, dev) -> tuple[list, float]:
    """Operator replacements for one content stream.

    The pen is tracked twice, as it was and as it will be. An operator is only
    rewritten if text in it changed or if it would otherwise start in the wrong
    place. dev: how far the pen is off at the start. Returns also how far it is at the end.
    """
    edits = []
    for op in ops:
        if not op.continues:
            dev = starts.get(id(op), 0.0)
        if op not in mine and abs(dev) < 1e-9:
            continue        # other text that already starts where it should
        first = next((it[1].x0 for it in op.items if it[0] == "char"), None)
        if first is None:
            continue
        lead = 0.0
        for it in op.items:
            if it[0] == "char":
                break
            lead += op.kern(it[1])
        was = first - lead
        now = was + dev
        parts, touched = [], False
        tol = 0.002 * op.em

        def go(x):
            nonlocal now, touched
            if abs(x - now) <= tol:
                return
            value = round(-(x - now) * 1000 / (op.size * op.th * op.unit), 3)
            now += op.kern(value)
            touched = True
            if parts and parts[-1][0] == "num":
                value += parts.pop()[1]
            if abs(value) >= 0.01:
                parts.append(("num", value, b"%g" % round(value, 3)))

        def put(new_chars):
            nonlocal now, touched
            for n in new_chars:
                if n.code is None:
                    continue
                go(n.target)
                parts.append(("code", n.code, n.look or (op.tf, op.fill, op.mode)))
                now += (n.pen or op).advance(n.code)
                touched = True

        for it in op.items:
            if it[0] == "num":
                parts.append(it)
                was += op.kern(it[1])
                now += op.kern(it[1])
                continue
            c = it[1]
            put(before.get(id(c), ()))
            if id(c) in deleted:
                touched = True
            else:
                go(targets.get(id(c), c.x0))
                parts.append(("code", c.code, (op.tf, op.fill, op.mode)))
                now += op.advance(c.code)
            was = c.x0 + op.advance(c.code)
            put(after.get(id(c), ()))
        dev = now - was
        if touched:
            glue = b" " if data[op.end - len(op.operator) - 1] in WS else b""
            edits.append((op.start, op.end, _serialise(op, parts, glue)))
    return edits, dev


def _serialise(op, parts, glue) -> bytes:
    """The operator again, split where the looks change, with its own ones put back after."""
    own = op.tf, op.fill, op.mode
    runs, (font, fill, mode) = [(own, [])], own
    for p in parts:
        if p[0] == "code" and p[2] != runs[-1][0]:
            runs.append((p[2], []))
        runs[-1][1].append(p)
    out = [op.prefix.strip()] if op.prefix else []
    for look, ps in [*runs, (own, None)]:
        if ps == [] and len(runs) > 1:
            continue
        if look[0] != font:
            out.append(b" ".join(look[0]) + b" Tf")
        if look[1] != fill:
            out.append(look[1])
        if look[2] != mode:
            out.append(look[2] + b" Tr")
        font, fill, mode = look
        if ps is not None:
            out.append(_show_text(op, ps, glue))
    return b" ".join(out)


def _show_text(op, parts, glue) -> bytes:
    out, codes = [], b""
    for p in parts:
        if p[0] == "code":
            codes += p[1]
        else:
            if codes:
                out.append(encode_string(codes, op.hex))
                codes = b""
            elif out and out[-1][:1] not in b"(<":
                out.append(b" ")
            out.append(p[2])
    if codes or not out:
        out.append(encode_string(codes, op.hex))
    if len(out) == 1 and out[0][:1] in b"(<" and op.operator != b"TJ":
        return out[0] + glue + b"Tj"
    return b"[" + b"".join(out) + b"]" + glue + b"TJ"


# ------------------------------------------------------------- font completion

def complete_font(doc, font: F.Font, chars: list[str]) -> dict:
    """Make letters usable that the font on the page lacks.

    Letters whose shape is in the file only need their width listed. Others are added
    to the embedded font from the same font installed here.
    """
    ready = {ch: font.unlisted(ch) for ch in chars}
    listed = [(int.from_bytes(r[0], "big") if font.type0 else r[0][0], ch, round(r[1]))
              for ch, r in ready.items() if r]
    inside = "this file keeps the font inside another object, where it cannot be extended yet"
    if len(listed) == len(chars):
        if not (font.desc if font.type0 else font.obj).is_indirect:
            raise EditError(f"The letters “{'”, “'.join(chars)}” of {font.typeface} have no width in "
                            f"this file, and {inside}.", chars)
        out: dict = {}
        (_set_cid_widths if font.type0 else _extend_widths)(doc, out, font, [
            (font.cid(ready[ch][0]) if font.type0 else c, ch, w) for c, ch, w in listed])
        return out
    chars = [ch for ch in chars if not ready[ch]]
    which = "it" if len(chars) == 1 else "them"
    who = f"{font.typeface} in this file has no “{'”, “'.join(chars)}”"
    instead = f"Word the text without {which}."
    closed = f"{who}, and this font cannot take new letters. {instead}"
    if font.program[0] is None:
        raise EditError(f"{who}. {instead}", chars)
    if not (font.desc if font.type0 else font.obj).is_indirect:
        raise EditError(f"{who}, and {inside}. {instead}", chars)
    copy, why = F.find_installed(font)
    if copy is None:
        raise EditError(f"{who}, and {why}. {instead}", chars)
    full = copy.full
    cmap = full.getBestCmap()
    lacking = [c for c in chars if ord(c) not in cmap]
    if lacking:
        raise EditError(f"{font.typeface} has no “{'”, “'.join(lacking)}”. Use letters that this "
                        "font has.", lacking)
    unsure = [c for c in chars if not copy.sure(c)]
    if unsure:
        raise EditError(f"{who}. The versions of {font.typeface} on this computer draw "
                        f"“{'”, “'.join(unsure)}” differently, and the file does not tell which one "
                        f"is right. {instead}", unsure)
    if font.type0 and font.cmap:
        raise EditError(closed, chars)

    # A copy of its own: what is only tried out must not stay in the font as it is remembered.
    sub = TTFont(io.BytesIO(take(font.fd.FontFile2, F.MOST_FONT)))
    shared = all(font.gid(c[0]) == full.getGlyphID(cmap[ord(t)])
                 for t, c in font._codes.items()
                 if len(t) == 1 and ord(t) in cmap and font.has_glyph(c[0]))
    upm, added = full["head"].unitsPerEm, []        # (code, char, width)
    cid_map = font.desc.get("/CIDToGIDMap") if font.type0 else None
    mapping = take(cid_map, 1 << 20) if isinstance(cid_map, pikepdf.Stream) else None
    for ch in chars:
        width = round(full["hmtx"][cmap[ord(ch)]][0] * 1000 / upm)
        gid = F.copy_glyph(sub, full, ch, shared)
        if font.type0:
            if mapping is not None:
                code = len(mapping) // 2
                if code > 0xFFFF:       # the map lists every code; take an unused one
                    used = {c for c, _, _ in added} | set(font._widths)
                    used |= {int.from_bytes(c, "big") for c in font._codes_used}
                    code = next((c for c in (ord(ch), *range(1, 65536)) if c < 65536
                                 and c not in used and mapping[2 * c:2 * c + 2] == b"\0\0"),
                                65536)
                mapping = mapping[:2 * code] + gid.to_bytes(2, "big") + mapping[2 * code + 2:]
            else:
                code = gid
            if code > 0xFFFF:
                raise EditError(closed, chars)
        else:
            code = next((c for c, n in enumerate(font.names) if F.glyph_text(n) == ch), None)
            if code is None:
                raise EditError(closed, chars)
            name = sub.getGlyphOrder()[gid]
            for t in sub["cmap"].tables if "cmap" in sub else ():
                pid = t.platformID, t.platEncID
                key = {(3, 0): 0xF000 + code, (1, 0): code}.get(pid, ord(ch))
                if pid != (1, 0) or t.format != 0 or key < 256:
                    t.cmap[key] = name
        added.append((code, ch, width))
    added += listed

    buf = io.BytesIO()
    sub.recalcBBoxes = False
    sub.recalcTimestamp = False
    sub.save(buf, reorderTables=None)
    out: dict = {}

    def store(num, decoded, extra=None):
        body, length = replace_stream(doc.obj(num), decoded, extra)
        out[num] = body
        out.update(length)

    program = buf.getvalue()
    known = "/Length1" in font.fd.FontFile2     # update the key, never introduce it
    file = font.fd.FontFile2.objgen[0]
    store(file, program, {b"/Length1": b"%d" % len(program)} if known else None)
    F.remember(font.family, program, copy)
    if mapping is not None:
        store(cid_map.objgen[0], mapping)

    if font.type0:
        _set_cid_widths(doc, out, font, added)
    else:
        _extend_widths(doc, out, font, added)
    tu = font.obj.get("/ToUnicode")
    if isinstance(tu, pikepdf.Stream):
        data = take(tu, MOST_CMAP)
        at = data.rfind(b"endcmap")
        listed = {c: font.text(bytes([c]) if not font.type0 else c.to_bytes(2, "big"))
                  for c, _, _ in added if font.to_unicode and _in_map(font, c)}
        if any(listed.get(c, ch) != ch for c, ch, _ in added):
            raise EditError(f"{who}, and the file already uses their places for other letters.",
                            chars)
        new = [a for a in added if a[0] not in listed]
        rows = b"".join(b"<%s> <%s>\n" % ((b"%04X" if font.type0 else b"%02X") % c,
                                          ch.encode("utf-16-be").hex().upper().encode())
                        for c, ch, _ in new)
        if new:
            store(tu.objgen[0], data[:at] + b"%d beginbfchar\n" % len(new) + rows
                  + b"endbfchar\n" + data[at:])
    cs = font.fd.get("/CIDSet")
    if isinstance(cs, pikepdf.Stream):
        bits = bytearray(take(cs, 1 << 20))
        for c, _, _ in added:
            bits += bytes(max(0, c // 8 + 1 - len(bits)))
            bits[c // 8] |= 0x80 >> (c % 8)
        store(cs.objgen[0], bytes(bits))
    return out


def _in_map(font, code) -> bool:
    return (code.to_bytes(2, "big") if font.type0 else bytes([code])) in font.to_unicode.uni


def _array(doc, holder, num, key):
    """(object number, its bytes, the array's node) of an array that may be stored apart."""
    value = holder.get(key.decode())
    if value is not None and value.is_indirect:
        body = doc.body(value.objgen[0])
        return value.objgen[0], body, parse_value(body, 0)
    body = doc.body(num)
    return num, body, parse_value(body, 0).get(key)


def _set_cid_widths(doc, out, font, added):
    """Give codes their width in /W.

    A code that is listed already is corrected where it stands: with two entries for one
    code, some viewers take the first and others the last.
    """
    num, body, node = _array(doc, font.desc, font.desc.objgen[0], b"/W")
    if node is None:
        text = b"[" + b"".join(b" %d[ %d]" % (c, w) for c, _, w in added) + b"]"
        out[num] = patch_dict(body, {b"/W": text})
        return
    todo, edits, items, i = {c: w for c, _, w in added}, [], node.value, 0
    while i + 1 < len(items):
        first, second = int(items[i].value), items[i + 1]
        if second.kind == "ref":
            raise EditError(f"The letter widths of {font.typeface} are stored in a way that cannot "
                            "be extended yet.")
        if second.kind == "array":
            for c in [c for c in todo if first <= c < first + len(second.value)]:
                old = second.value[c - first]
                edits.append((old.start, old.end, b"%d" % todo.pop(c)))
            i += 2
            continue
        last, inside = int(second.value), []
        for c in sorted(c for c in todo if first <= c <= last):
            inside.append((c, todo.pop(c)))
        if inside:          # take the codes out of the range
            width, parts, start = body[items[i + 2].start:items[i + 2].end], [], first
            for c, w in inside:
                if c > start:
                    parts.append(b"%d %d " % (start, c - 1) + width)
                parts.append(b"%d %d %d" % (c, c, w))
                start = c + 1
            if start <= last:
                parts.append(b"%d %d " % (start, last) + width)
            edits.append((items[i].start, items[i + 2].end, b" ".join(parts)))
        i += 3
    more = b"".join(b" %d[ %d]" % (c, w) for c, w in todo.items())
    out[num] = splice(body, [*edits, (node.end - 1, node.end - 1, more)])


def _extend_widths(doc, out, font, added):
    """Give one-byte codes their width in /Widths, leaving every other number as written."""
    new = {c: w for c, _, w in added}
    first = int(font.obj.get("/FirstChar", 0))
    if not 0 <= first <= 255:
        raise EditError(f"The letter widths of {font.typeface} are not in order, so none can be "
                        "added.")
    num, body, node = _array(doc, font.obj, font.num, b"/Widths")
    gap = b"%g" % font._default_width
    if node is None:
        first, words = min(new), []
    else:
        words = [body[n.start:n.end] for n in node.value]
    while min(new) < first:
        words.insert(0, gap)
        first -= 1
    words += [gap] * (max(new) + 1 - first - len(words))
    for c, w in new.items():
        words[c - first] = b"%d" % w
    if node is not None and first == int(font.obj.get("/FirstChar", 0)) \
            and len(words) == len(node.value):      # only numbers inside the list change
        spots = [node.value[c - first] for c in new]
        out[num] = splice(body, [(n.start, n.end, words[c - first]) for n, c in zip(spots, new)])
        return
    text = b"[" + b" ".join(words) + b"]"
    keys = {b"/FirstChar": b"%d" % first, b"/LastChar": b"%d" % (first + len(words) - 1)}
    if num != font.num:
        out[num] = text
    else:
        keys[b"/Widths"] = text
    out[font.num] = patch_dict(doc.body(font.num), keys)
