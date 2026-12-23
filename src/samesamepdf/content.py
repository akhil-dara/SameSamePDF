"""Interprets page content and records where every drawn character came from."""
from __future__ import annotations

import math
import re
from bisect import bisect_left, bisect_right, insort
from collections import Counter, deque
from copy import copy
from dataclasses import dataclass, field
from functools import cached_property

import pikepdf

from .fonts import FontCache, FontsFull
from .rawpdf import WS, DamagedPdf, TooLarge, decode_string, next_token, number, take

MOST_LEFT = 1 << 16         # bytes that a part of a page may leave for the next one to finish
MOST_CONTENT = 256 << 20    # bytes of operators that one stream may unpack to
MOST_WORK = 10_000_000      # steps to read one page; the fullest real ones take a tenth

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mul(a, b):
    """Matrix product: apply a, then b."""
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def apply(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


class EditError(Exception):
    """The edit cannot be made faithfully. The message says why."""

    def __init__(self, text: str, chars=()):
        super().__init__(text)
        self.chars = tuple(chars)       # the characters at fault, if it is about some


def meet(a: tuple, b: tuple) -> tuple:
    """The part that two boxes share; an empty one stands for no limit."""
    if not a or not b:
        return a or b
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


@dataclass(eq=False, slots=True)
class Char:
    text: str
    x0: float           # position along the baseline direction
    x1: float
    op: ShowOp | None = None   # None for a gap that only looks like a space
    code: bytes = b""
    was: object = None          # the character of the page that this is, in a line as edited
    copies: tuple | list = ()   # the same letter drawn again beneath it, to look bold or as a shadow


@dataclass(eq=False)
class Mover:
    """An operator that sets where the next text starts (Td, TD, Tm, T*, ' or ")."""
    operator: bytes
    stream: int
    numbers: tuple      # spans of its horizontal and vertical operand
    frame: tuple        # what a change of those operands means in page space
    ops: list = field(default_factory=list)     # text drawn from here


@dataclass(eq=False)
class ShowOp:
    """One text-showing operator (Tj, TJ, ' or ")."""
    stream: int         # object number of the content stream
    start: int          # span of operands and operator in the decoded stream
    end: int
    operator: bytes
    prefix: bytes       # equivalent operators for the implicit move of ' and "
    items: list         # ("char", Char) or ("num", value, raw)
    font: object
    size: float
    tc: float
    tw: float
    th: float
    rise: float
    matrix: tuple       # text space to page space at the operator's start
    unit: float         # page units per text-space unit along the baseline
    angle: float
    base: float         # baseline offset, perpendicular to the direction
    continues: bool     # starts where the previous operator's pen stopped
    hex: bool
    actual_text: bool
    in_form: bool
    mcid: object = None  # innermost tagged-content mark
    tf: tuple = ()      # font name and size exactly as the page selects them
    res: object = None  # resources the font name belongs to
    clip: tuple = ()    # page area that drawing is limited to here, if it is a rectangle
    fill: bytes | None = b"0 g"     # operators for its colour; None if they cannot be used here
    mode: bytes = b"0"      # whether letters are filled, outlined or invisible
    order: int = 0          # when the page draws it
    alpha: float = 1        # opacity of its letters
    outline: float = 0      # width of the line around the letters, in page units
    loose: bool = False     # its letters are placed one by one, not by the widths in the file

    @property
    def unseen(self) -> bool:
        """Whether it shows nothing. Such text only serves to be selected and read by programs."""
        return self.mode == b"3" or self.mode in (b"0", b"4") and not self.alpha

    def advance(self, code: bytes) -> float:
        """Pen movement for one character, in page units."""
        w = self.font.width(code) * self.size + self.tc
        if code == b" ":
            w += self.tw
        return w * self.th * self.unit

    def width(self, code: bytes) -> float:
        """How wide a letter is, at size 1. See _own_widths for when the file is wrong about it."""
        return (self.loose and self.font.misfit(code)) or self.font.width(code)

    def room(self, code: bytes) -> float:
        """The part of the line that one character takes up, in page units."""
        return self.advance(code) + (
            self.width(code) - self.font.width(code)) * self.size * self.th * self.unit

    def kern(self, value: float) -> float:
        return -value / 1000 * self.size * self.th * self.unit

    @cached_property
    def em(self) -> float:
        return abs(self.size * self.th * self.unit) * self.font.em

    @cached_property
    def height(self) -> float:
        m = self.matrix
        return abs(self.size) * math.hypot(m[2], m[3]) * self.font.em

    @cached_property
    def reach(self) -> tuple[float, float]:
        """How far its letters go below and above the baseline, as seen along the line."""
        m, down, up = self.matrix, self.font.descent * self.height, self.font.ascent * self.height
        over = (m[3] * math.cos(self.angle) - m[2] * math.sin(self.angle)) * self.size
        return (down, up) if over >= 0 else (-up, -down)    # mirrored, as in Type 3 fonts


@dataclass(eq=False)
class Line:
    """Characters on one baseline with no column-sized gap between them."""
    chars: list
    angle: float
    base: float
    bbox: tuple = ()
    index: int = 0
    # Exponents, indices and note numbers that stand in or behind this line. They have a
    # baseline of their own, so each is a line too, but they go where their letter goes.
    marks: list = field(default_factory=list)       # [(letter it stands behind, characters)]
    host: object = None         # the line that this one is such a mark of
    tags: object = None         # what the file says about its paragraphs

    @property
    def text(self) -> str:
        return "".join(c.text for c in self.chars)

    @property
    def x0(self):
        return self.chars[0].x0

    @property
    def x1(self):
        return self.chars[-1].x1

    def origins(self):
        """(character, x, y) on the page for everything the file itself draws."""
        c, s = math.cos(self.angle), math.sin(self.angle)
        for ch in self.chars:
            if ch.op and ch.text.strip():
                yield ch, ch.x0 * c - ch.op.base * s, ch.x0 * s + ch.op.base * c

    def edges(self) -> list[float]:
        """Caret positions: one before each letter of the text, and one at the end."""
        out = []
        for c in self.chars:
            n = max(len(c.text), 1)
            out += [c.x0 + (c.x1 - c.x0) * k / n for k in range(len(c.text))]
        return out + [self.x1]

    def point(self, x: float, up: float) -> tuple[float, float]:
        """Page-space point at x along the line and up above its baseline."""
        c, s = math.cos(self.angle), math.sin(self.angle)
        return x * c - (self.base + up) * s, x * s + (self.base + up) * c

    def ink(self):
        """(character, start, end, page box) of what a viewer really draws for each letter.

        Letters can reach far out of the width they take up. start and end are along the line.
        """
        codes: dict = {}
        for c in self.chars:
            if c.op:
                codes.setdefault(c.op, []).append(c.code)
        looks = {op: op.font.looks(cs) for op, cs in codes.items()}
        cos, sin = math.cos(self.angle), math.sin(self.angle)
        for c in self.chars:
            _, box = looks.get(c.op, {}).get(c.code, (0, None))
            if not box or box[0] >= box[2]:
                continue
            op, m = c.op, c.op.matrix
            xs = [v / 1000 * op.size * op.th for v in (box[0], box[2])]
            ys = [v / 1000 * op.size for v in (box[1], box[3])]
            x, y = c.x0 * cos - op.base * sin, c.x0 * sin + op.base * cos
            pts = [(x + m[0] * a + m[2] * b, y + m[1] * a + m[3] * b) for a in xs for b in ys]
            along = sorted(c.x0 + a * op.unit for a in xs)
            yield c, *along, (min(p[0] for p in pts), min(p[1] for p in pts),
                              max(p[0] for p in pts), max(p[1] for p in pts))

    @cached_property
    def main(self) -> ShowOp:
        """The operator that draws most of the visible letters, so not a bullet's."""
        drawn = [c for c in self.chars if c.op]     # an edit can leave a line with only a space
        return Counter(c.op for c in [c for c in drawn if not c.text.isspace()]
                       or drawn).most_common(1)[0][0]

    @cached_property
    def ops(self):
        return list(dict.fromkeys(c.op for c in self.chars if c.op))


@dataclass
class PageText:
    ops: dict = field(default_factory=dict)      # stream number -> [ShowOp]
    lines: list = field(default_factory=list)
    first: list = field(default_factory=list)       # the lines when the file was opened
    box: tuple = ()             # the visible part of the page
    # Movers that depend on each other, in order: all but the first are relative.
    chains: list = field(default_factory=list)
    spacing: dict = field(default_factory=dict)     # what edit._Spacing learned, by line and font
    number: int = 0             # of the page in the document, from 0
    # Parts of the content that draw shapes, as (stream, start, end, matrix), and what the
    # module follow found in them once something was edited.
    drawings: list = field(default_factory=list)
    curves: list = field(default_factory=list)      # the same for those without a straight line
    shapes: list | None = None
    areas: list | None = None
    # Found by the module drawn: letters that are shapes under invisible text, and the numbers of
    # lines that have nothing but a picture under it.
    drawn: dict | None = None
    pictured: frozenset | None = None
    problem: str = ""           # why there are no lines, if that is not how the page is
    # A page can store its content in parts, and an instruction can begin in one part and end in
    # the next. Such a part is read, and its spans are counted, with what the one before it left
    # unfinished: part -> (that text, the part before, where it starts there).
    heads: dict = field(default_factory=dict)
    source: object = None       # the open file it was read from, which has to stay open

    def data(self, doc, sid: int) -> bytes:
        """The content of a stream as the page was read, which is what all spans refer to."""
        head = self.heads.get(sid)
        return head[0] + doc.stream_data(sid) if head else doc.stream_data(sid)


@dataclass
class _State:
    ctm: tuple = IDENTITY
    font: object = None
    tf: tuple = ()
    size: float = 0
    tc: float = 0
    tw: float = 0
    th: float = 1
    tl: float = 0
    rise: float = 0
    clip: tuple = ()
    space: bytes = b""          # the operator that chose the color space, if there was one
    fill: bytes = b"0 g"
    fill_res: object = None     # resources that a name in it belongs to
    mode: bytes = b"0"
    width: float = 1            # of lines, and of the outline of letters
    alpha: float = 1            # opacity of what is filled


# Drawing operators that say nothing about text. Skipping them in one go keeps pages with
# large drawings quick; reading them one by one takes most of the time there.
_WS = rb"[\x00\t\n\x0c\r ]"
_DRAWING = re.compile(
    rb"(?:" + _WS + rb"*+(?:\[[-+.\d\s]*+\]" + _WS + rb"*+)?+(?:[-+.\d]++" + _WS + rb"++)*+"
    rb"(?:re|rg|RG|sc|SC|[mlcvyhwJjMiSsnkKgGd]|[fBbW]\*?+|F)(?=" + _WS + rb"|$))++")
# The rest of an array of numbers and strings, as in nearly every line of text.
_FLAT = re.compile(rb"(?:[^\[\]<>(){}/%]++|\((?:[^()\\]++|\\.)*+\)|<[0-9A-Fa-f\x00\t\n\x0c\r ]*+>)*+\]",
                   re.S)
PAINT = re.compile(rb"(?<![^\x00\t\n\x0c\r ])(?:[SsFn]|[fBb]\*?)(?![^\x00\t\n\x0c\r ])")
_PATH = re.compile(rb"(?<![^\x00\t\n\x0c\r ])(?:re|[mlcvyh])(?![^\x00\t\n\x0c\r ])")
_FILL = re.compile(rb"(?<![-+.\d])((?:[-+.\d]++" + _WS + rb"++){1,4})(rg|g|k|sc)(?=" + _WS + rb"|$)")
_LAST_NUMBER = re.compile(rb"(?<![^\x00\t\n\x0c\r ])(\d+\.?\d*|\.\d+)" + _WS + rb"+\Z")
_FRAME = re.compile(rb"(" + _WS + rb"*+(?:[-+.\d]++" + _WS + rb"++)*+)(cm|q|Q)(?=" + _WS + rb"|$)")
_BROKEN = (DamagedPdf, pikepdf.PdfError, ValueError, TypeError, KeyError, IndexError,
           AttributeError, OverflowError, ZeroDivisionError)


LONG_PATH = 20_000          # bytes; a path that is longer is not looked at for its clip


class TooMuch(Exception):
    """A page that would keep the program busy for ever."""


class _Budget:
    """What may still be spent on one page. A small file can ask for hours of work."""

    def __init__(self):
        self.left = MOST_WORK

    def spend(self, steps: int):
        self.left -= steps
        if self.left < 0:
            raise TooMuch("This page holds more than this program can take apart.")


class Interpreter:
    def __init__(self, fonts: FontCache, swap: dict | None = None):
        """swap: content that has replaced that of some of the file's streams, by number."""
        self.swap = swap or {}
        self.budget = _Budget()
        self.again: set[int] = set()        # forms that are drawn more than once
        self.fonts = fonts
        self.result = PageText()
        self.state = _State()
        self.stack = []
        self.tm = self.tlm = IDENTITY
        self.continues = False
        self.marks = []
        self.chain: list[Mover] = []
        self.shown = 0
        self.misfits: list[ShowOp] = []     # operators with letters of an unlikely width

    def page(self, page: pikepdf.Page) -> PageText:
        contents = page.obj.get("/Contents")
        streams = [contents] if isinstance(contents, pikepdf.Stream) else [
            s for s in contents if isinstance(s, pikepdf.Stream)] \
            if isinstance(contents, pikepdf.Array) else []
        try:
            resources = page.resources
        except (AttributeError, KeyError):
            resources = pikepdf.Dictionary()
        try:
            left = None
            for s in streams:
                left = self._run(s, resources, 0, left)
            if self.misfits:
                self._own_widths()
            self.result.lines = build_lines(self.result.ops, self.budget)
        except (TooMuch, ValueError, OverflowError, ZeroDivisionError) as exc:
            # Without its text the page can be looked at, but not edited.
            self.result = PageText(problem=str(exc) if isinstance(exc, TooMuch) else
                                   "The text of this page is placed in a way that makes no sense.")
        return self.result

    def _own_widths(self):
        """Find letters whose stated width is wrong and does not matter, and use the real one.

        Some programs leave out the widths of an embedded font, which makes every letter as wide
        as it is high, and then place the letters one by one. What people see is the font's own
        width, so new letters need that too. Where the page is spaced by the stated width, right
        or wrong, that stays.
        """
        votes: dict = {}
        for a, b in zip(self.misfits, self.misfits[1:] + [None]):
            chars = [i[1] for i in a.items if i[0] == "char"]
            if b is not None and b.font is a.font and abs(b.base - a.base) < 0.01 * a.em \
                    and abs(b.angle - a.angle) < 0.001:
                chars += [i[1] for i in b.items if i[0] == "char"][:1]
            for c, nxt in zip(chars, chars[1:]):
                own, step = a.font.misfit(c.code), nxt.x0 - c.x0
                if own is not None and step > 0:
                    stated = a.advance(c.code)
                    real = stated + (own - a.font.width(c.code)) * a.size * a.th * a.unit
                    votes[id(a.font)] = votes.get(id(a.font), 0) + (
                        1 if abs(step - real) < abs(step - stated) else -1)
        for op in self.misfits:
            if votes.get(id(op.font), 0) >= 0:
                op.loose = True
                for i in op.items:
                    if i[0] == "char":
                        i[1].x1 = i[1].x0 + op.room(i[1].code)

    # -- operators

    def _push(self):
        if len(self.stack) > 100_000:
            raise TooMuch("This page holds more than this program can take apart.")
        self.stack.append(copy(self.state))

    def _run(self, stream, resources, depth, left=None) -> tuple | None:
        """Read a stream. left: what the part of the page before it left unfinished.

        Returns the same about this one, as (text, stream number, where it starts).
        """
        sid = stream.objgen[0]
        if sid in self.result.ops:      # a form drawn twice: positions are ambiguous
            if sid not in self.again:
                self.again.add(sid)
                for op in self.result.ops[sid]:
                    op.actual_text = True
            return
        try:
            data = self.swap[sid] if sid in self.swap else take(stream, MOST_CONTENT)
        except TooLarge as exc:
            raise TooMuch("This page holds more than this program can take apart.") from exc
        except _BROKEN:
            return      # viewers cannot draw this part either
        if left:
            self.result.heads[sid] = left
            data = left[0] + data
        self.budget.spend(len(data) // 64)      # it had to be unpacked, whatever is in it
        ops = self.result.ops.setdefault(sid, [])
        args, pos, spend = [], 0, self.budget.spend
        while True:
            spend(1)
            if not args:
                if m := _DRAWING.match(data, pos):
                    end = m.end()
                    if data.find(b"W", pos, end) >= 0:
                        self._clip(data[pos:end])
                    self._color(data, pos, end)
                    self._width(data, pos, end)
                    if data.find(b"re", pos, end) >= 0 or data.find(b"l", pos, end) >= 0:
                        self.result.drawings.append((sid, pos, end, self.state.ctm))
                    elif data.find(b"c", pos, end) >= 0:
                        self.result.curves.append((sid, pos, end, self.state.ctm))
                    pos = end
                if m := _FRAME.match(data, pos):
                    pos = m.end()
                    if m[2] == b"q":
                        self._push()
                    elif m[2] == b"cm":
                        n = [number(x) for x in m[1].replace(b"\0", b" ").split()]
                        if len(n) >= 6:
                            self.state.ctm = mul(tuple(n[-6:]), self.state.ctm)
                    elif self.stack:
                        self.state = self.stack.pop()
                    continue
            s = pos
            try:
                tok = next_token(data, pos)
                if tok is None:
                    break
                kind, s, pos = tok
                if kind in ("[", "<<"):
                    flat = _FLAT.match(data, pos) if kind == "[" else None
                    pos = flat.end() if flat else self._skip(data, pos)
                    spend((pos - s) // 16)
            except DamagedPdf:      # breaks off in the middle; what was read still holds
                if data[s:s + 1] == b"[":
                    args.append(("[", s, len(data)))
                break
            if kind in ("[", "<<"):
                args.append((kind, s, pos))
                continue
            if kind != "op" or data[s:pos] in (b"true", b"false", b"null"):
                args.append(tok)
                continue
            name = data[s:pos]
            if name == b"ID":
                m = re.compile(rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r ]|$)").search(data, pos)
                pos = m.end() if m else len(data)
            else:
                try:
                    self._operator(name, args, data, sid, s, pos, ops, resources, depth)
                except FontsFull as exc:    # the text is there, so this must not go unsaid
                    raise TooMuch(str(exc)) from exc
                except _BROKEN:
                    pass    # malformed operator; viewers skip these as well
            args = []
        start = self._unfinished(data, sid, args[0][1] if args else len(data))
        if not depth and 0 < len(data) - start <= MOST_LEFT:
            return data[start:] + b"\n", sid, start
        return None

    def _unfinished(self, data, sid, start) -> int:
        """Where the last instruction begins that has no end here; a shape needs to be painted."""
        for found in (self.result.drawings, self.result.curves):
            if found and found[-1][0] == sid and not data[found[-1][2]:start].strip(WS):
                _, a, b, _ = found[-1]
                for paint in PAINT.finditer(data, a, b):
                    a = paint.end()
                if _PATH.search(data, a, b):
                    return a
        return start

    def _color(self, data, start, end):
        """Note the last colour for filling that is set in a run of drawing operators."""
        if not any(data.find(w, start, end) >= 0 for w in (b"g", b"k", b"sc")):
            return
        # It is nearly always at the end; a long drawing is only read through if it is not.
        for a in (max(start, end - 160), start):
            last = next(iter(deque(_FILL.finditer(data, a, end), 1)), None)
            if last and (last.start() > a or a == start):
                st, text = self.state, b" ".join(last[0].replace(b"\0", b" ").split())
                if last[2] == b"sc":
                    st.fill = (st.space + b" " + text).strip()
                else:
                    st.space, st.fill, st.fill_res = b"", text, None
                return

    def _width(self, data, start, end):
        """Note the last line width that is set in a run of drawing operators."""
        while (end := data.rfind(b"w", start, end)) >= 0:
            m = _LAST_NUMBER.search(data, max(start, end - 40), end)
            if m and not data[end + 1:end + 2].strip(b"\0 \t\r\n\f"):
                self.state.width = float(m[1])
                return

    def _clip(self, drawing: bytes):
        """Note the clips that these path operators set, as far as they are rectangles."""
        at = 0
        for paint in PAINT.finditer(drawing):
            path, at = drawing[at:paint.start()], paint.end()
            if len(path) > LONG_PATH:       # it is no rectangle; without it more is shown, not less
                continue
            words = path.replace(b"\0", b" ").split()
            end = next((i for i, w in enumerate(words) if w in (b"W", b"W*")), 0)
            spots = [i for i in range(4, end) if words[i] == b"re"]
            if not spots or any(w in (b"m", b"l", b"c", b"v", b"y") for w in words[:end]):
                continue
            # Several rectangles show less than the box around them, so that is on the safe side.
            boxes = [(x, y, x + w, y + h) for x, y, w, h in
                     ([number(n) for n in words[i - 4:i]] for i in spots)]
            self._clip_to((min(min(b[0], b[2]) for b in boxes), min(min(b[1], b[3]) for b in boxes),
                           max(max(b[0], b[2]) for b in boxes), max(max(b[1], b[3]) for b in boxes)))

    def _clip_to(self, box):
        m = self.state.ctm
        size = max(map(abs, m[:4])) * 1e-6
        if max(abs(m[1]), abs(m[2])) > size and max(abs(m[0]), abs(m[3])) > size:
            return      # it stands at an angle, so it is no box on the page
        (a, b), (c, d) = apply(m, box[0], box[1]), apply(m, box[2], box[3])
        self.state.clip = meet(self.state.clip, (min(a, c), min(b, d), max(a, c), max(b, d)))

    def _skip(self, data, pos):
        depth, n = 1, 0
        while depth:
            tok = next_token(data, pos)
            n += 1
            if n > MOST_WORK // 4:
                raise TooMuch("This page holds more than this program can take apart.")
            if tok is None:
                raise DamagedPdf("unterminated array in page content")
            depth += (tok[0] in ("[", "<<")) - (tok[0] in ("]", ">>"))
            pos = tok[2]
        return pos

    def _move(self, x, y, name, args, sid):
        self._mover(name, args, sid, mul(self.tlm, self.state.ctm))
        self.tlm = self.tm = mul((1, 0, 0, 1, x, y), self.tlm)

    def _mover(self, name, args, sid, frame):
        self.continues = False
        self.chain.append(Mover(name, sid, tuple((a[1], a[2]) for a in args[-2:]), frame[:4]))

    def _new_chain(self):
        self.chain = []
        self.result.chains.append(self.chain)

    def _operator(self, name, args, data, sid, s, e, ops, res, depth):
        st = self.state
        if name in (b"Tj", b"TJ", b"'", b'"'):
            arg = args[-1]
            prefix = b""
            if name in (b"'", b'"'):
                if name == b'"':
                    a, b = (data[x[1]:x[2]] for x in args[-3:-1])
                    st.tw, st.tc = number(a), number(b)
                    prefix = a + b" Tw " + b + b" Tc "
                prefix += b"T* "
                self._move(0, -st.tl, name, (), sid)
            self._show(arg, name, prefix, args, data, sid, e, ops, depth, res)
            return
        if name in (b"BDC", b"BMC"):
            actual = any(x[0] == "<<" and b"/ActualText" in data[x[1]:x[2]]
                         for x in args) or self._named_actual_text(args, data, res)
            tag = re.search(rb"/MCID\s*(\d+)", data[args[-1][1]:args[-1][2]]) if args else None
            outer = self.marks[-1][1] if self.marks else None
            self.marks.append((actual, (sid, int(tag[1])) if tag else outer))
            return
        if name == b"EMC":
            if self.marks:
                self.marks.pop()
            return
        if name == b"cs":
            st.space = st.fill = data[args[-1][1]:args[-1][2]] + b" cs"
            st.fill_res = res
        elif name == b"scn":
            st.fill = b" ".join(filter(None, (st.space, data[args[0][1]:args[-1][2]], b"scn")))
            st.fill_res = res
        elif name == b"w":
            st.width = number(data[args[-1][1]:args[-1][2]])
        elif name == b"Tr":
            st.mode = data[args[-1][1]:args[-1][2]]
        elif name == b"q":
            self._push()
        elif name == b"Q":
            if self.stack:
                self.state = self.stack.pop()
        elif name == b"Do":
            self._form(data[args[-1][1]:args[-1][2]], res, depth)
        elif name == b"BT":
            self.tm = self.tlm = IDENTITY
            self.continues = False
            self._new_chain()
        elif name == b"T*":
            self._move(0, -st.tl, name, (), sid)
        elif name == b"Tf":
            key = data[args[-2][1]:args[-2][2]]
            st.size = number(data[args[-1][1]:args[-1][2]])
            st.tf = key, data[args[-1][1]:args[-1][2]]
            fonts = res.get("/Font", {})
            key = "/" + re.sub(r"#([0-9A-Fa-f]{2})", lambda m: chr(int(m[1], 16)),
                               key[1:].decode("latin-1"))
            st.font = self.fonts.get(fonts[key]) if key in fonts else None
        elif name == b"gs":
            gs = res.get("/ExtGState", {}).get(data[args[-1][1]:args[-1][2]].decode("latin-1"))
            if gs is not None and "/LW" in gs:
                st.width = float(gs.LW)
            if gs is not None and "/ca" in gs:
                st.alpha = float(gs.ca)
            if gs is not None and "/Font" in gs:
                st.font = self.fonts.get(gs.Font[0])
                st.size = float(gs.Font[1])
                st.tf = ()
        elif name in (b"cm", b"Tm", b"Td", b"TD", b"Tc", b"Tw", b"Tz", b"TL", b"Ts"):
            n = [number(data[a[1]:a[2]]) for a in args if a[0] == "num"]
            if name == b"cm":
                st.ctm = mul(tuple(n[-6:]), st.ctm)
            elif name == b"Tm":
                if len(n) < 6:
                    raise ValueError
                self.tm = self.tlm = tuple(n[-6:])
                self._new_chain()
                self._mover(name, args, sid, st.ctm)
            elif name in (b"Td", b"TD"):
                if name == b"TD":
                    st.tl = -n[-1]
                self._move(n[-2], n[-1], name, args, sid)
            elif name == b"Tc":
                st.tc = n[-1]
            elif name == b"Tw":
                st.tw = n[-1]
            elif name == b"Tz":
                st.th = n[-1] / 100
            elif name == b"TL":
                st.tl = n[-1]
            else:
                st.rise = n[-1]

    @staticmethod
    def _named_actual_text(args, data, res):
        if not args or args[-1][0] != "name":
            return False
        props = res.get("/Properties", {}).get(data[args[-1][1]:args[-1][2]].decode("latin-1"))
        return isinstance(props, pikepdf.Dictionary) and "/ActualText" in props

    def _form(self, name, res, depth):
        x = res.get("/XObject", {}).get(name.decode("latin-1"))
        if x is None or x.get("/Subtype") != "/Form" or depth > 12:
            return
        saved = (_State(**vars(self.state)), self.stack, self.tm, self.tlm, self.marks)
        self.stack, self.marks = [], list(self.marks)
        if "/Matrix" in x:
            self.state.ctm = mul(tuple(float(v) for v in x.Matrix), self.state.ctm)
        if "/BBox" in x:
            b = [float(v) for v in x.BBox]
            self._clip_to((min(b[0], b[2]), min(b[1], b[3]), max(b[0], b[2]), max(b[1], b[3])))
        self._run(x, x.get("/Resources", res), depth + 1)
        self.state, self.stack, self.tm, self.tlm, self.marks = saved

    def _show(self, arg, name, prefix, args, data, sid, end, ops, depth, res):
        st, font = self.state, self.state.font
        if font is None or not st.size:
            return
        start = args[-3][1] if name == b'"' else arg[1]
        m = mul(self.tm, st.ctm)
        unit = math.hypot(m[0], m[1])
        if not unit or not sum(map(abs, (*m, st.size, st.tc, st.tw, st.th, st.rise))) < 1e9:
            return      # nothing to see, or so far away that no viewer gets there
        flip = -1 if st.size * st.th < 0 else 1
        dx, dy = m[0] / unit * flip, m[1] / unit * flip
        ox, oy = apply(m, 0, st.rise)
        op = ShowOp(sid, start, end, name, prefix, [], font, st.size, st.tc, st.tw, st.th,
                    st.rise, m, unit * flip, math.atan2(dy, dx), -ox * dy + oy * dx,
                    self.continues, False, any(m[0] for m in self.marks), depth > 0,
                    self.marks[-1][1] if self.marks else None, st.tf, res, st.clip,
                    st.fill if st.fill_res is None or st.fill_res is res else None, st.mode,
                    alpha=st.alpha)
        self.shown += 1
        op.order = self.shown
        if st.mode in (b"1", b"2", b"5", b"6"):
            c = st.ctm
            op.outline = st.width * math.sqrt(abs(c[0] * c[3] - c[1] * c[2]))
        spend = self.budget.spend
        spend(50 + (arg[2] - arg[1]) * max(1, font.ranges) // 4)      # a letter takes ten times as long as a number
        if arg[0] == "[":
            parts, p = [], arg[1] + 1
            while True:
                t = next_token(data, p)
                if t[0] == "]":
                    break
                parts.append(t)
                p = t[2]
        else:
            parts = [arg]
        pen = ox * dx + oy * dy
        first, known, add, split = pen, {}, op.items.append, font.split
        for kind, s, e in parts:
            raw = data[s:e]
            if kind == "num":
                v = number(raw)
                add(("num", v, raw))
                pen += op.kern(v)
            elif kind == "str" or kind == "hex":
                if kind == "hex":
                    op.hex = True
                codes = split(decode_string(raw))
                spend(10 * len(codes))
                for code in codes:
                    if code not in known:
                        known[code] = font.text(code), op.advance(code)
                    text, adv = known[code]
                    end = pen + adv
                    add(("char", Char(text, pen, end, op, code)))
                    pen = end
        if not abs(pen) < 1e12:
            return
        font.shown.update(known)
        if any(font.misfit(code) is not None for code in known):
            self.misfits.append(op)
        shift = (pen - first) / (unit * flip)
        self.tm = mul((1, 0, 0, 1, shift, 0), self.tm)
        if self.chain and not self.continues:
            self.chain[-1].ops.append(op)
        self.continues = True
        ops.append(op)


# ------------------------------------------------------------- line building

SPACE_GAP = 0.18    # of the font size: wider gaps read as a space
COLUMN_GAP = 1.1    # wider gaps separate columns


def _find_copies(ops: list, apart: set) -> set:
    """Tell letters drawn again at almost the same place from those that are read.

    Programs do this to make text look bold or to give it a shadow. What is drawn last lies on
    top and is the letter; the others become its copies. Returns their ids.
    apart: ids of characters to leave alone.
    """
    seen, below = {}, set()
    for op in sorted(ops, key=lambda op: (not op.unseen, op.order), reverse=True):
        em, y = op.em, op.base
        if em <= 0 or op.font.vertical:
            continue
        # Cells wide enough that everything within reach is in the four around a point.
        reach, cell = 0.2 * em, 2.0 ** math.ceil(math.log2(em)) / 2
        turn = round(op.angle, 2)
        rows = {math.floor((y - reach) / cell), math.floor((y + reach) / cell)}
        mine, floor = math.floor(y / cell), math.floor
        boards = [seen.setdefault((turn, row), {}) for row in rows]
        board = seen.setdefault((turn, mine), {})
        for item in op.items:
            c = item[1]
            if item[0] != "char" or apart and id(c) in apart:
                continue
            x, text = c.x0, c.text
            if text == "\ufffd":
                text = c.code
            main = None
            for col in {floor((x - reach) / cell), floor((x + reach) / cell)}:
                for some in boards:
                    if (text, col) in some and main is None:
                        near = min(reach, max(0.6 * abs(c.x1 - x), 0.02 * em))
                        main = next(
                            (m for m in some[text, col]
                             if abs(m.x0 - x) <= near and abs(m.op.base - y) <= reach
                             and (abs(m.op.em - em) < 0.02 * em
                                  or abs(m.x0 - x) + abs(m.x1 - c.x1) < 0.02 * em)
                             and m.op.font.family == op.font.family), None)
            if main:
                main.copies = main.copies or []
                main.copies.append(c)
                below.add(id(c))
            else:
                board.setdefault((text, floor(x / cell)), []).append(c)
    for op in ops:      # a space between copies is one too, even if it is wider than the other
        chars = [i[1] for i in op.items if i[0] == "char"]
        if any(id(c) in below for c in chars):
            if all(id(c) in below or c.text.isspace() for c in chars):
                below.update(id(c) for c in chars)
    return below


def _half_copied(lines: list[Line], budget: _Budget) -> set:
    """Ids of copies that do not cover the word they lie under, so they are something else."""
    out: set = set()
    for ln in lines:
        most = max((len(c.copies) for c in ln.chars), default=0)
        budget.spend(most * len(ln.chars))
        for n in range(most):
            word: list = []
            for c in [*ln.chars, None]:
                if c is not None and c.text.strip():
                    word.append(c)
                    continue
                under = [c.copies[n] for c in word if len(c.copies) > n]
                if len(under) < len(word):
                    out.update(map(id, under))
                word = []
    return out


def build_lines(ops_by_stream: dict, budget: _Budget | None = None) -> list[Line]:
    """Put the characters of a page together to lines of text."""
    budget = budget or _Budget()
    ops = [op for some in ops_by_stream.values() for op in some]
    below = _find_copies(ops, set())
    lines = _rows(ops_by_stream, below, budget)
    wrong = _half_copied(lines, budget) if below else ()
    if wrong:
        for op in ops:
            for kind, c, *_ in op.items:
                if kind == "char":
                    c.copies = ()
        lines = _rows(ops_by_stream, _find_copies(ops, wrong), budget)
    return lines


def _on_each_other(a: tuple, b: tuple) -> bool:
    """Whether one of two letters, as (left, right), covers much of the other."""
    return min(a[1], b[1]) - max(a[0], b[0]) > 0.4 * min(a[1] - a[0], b[1] - b[0])


def _spots(chars: list, em: float) -> list[tuple]:
    """Where the letters of one operator are, from left to right, as (left, right).

    Some files state widths that are far too large. A letter ends where the next one begins,
    and none is taken to be wider than most letters are.
    """
    seen = [c for c in chars if c.text.strip()]
    ends = [n.x0 for n in seen[1:]] + [math.inf]
    return [(c.x0, min(c.x1, max(end, c.x0), c.x0 + 0.6 * em)) for c, end in zip(seen, ends)]


def _apart(chars: list, budget: _Budget) -> list[list]:
    """The characters of a row, in several parts if words of it lie on top of others.

    Each part can be read and changed by itself then. An accent of its own on a letter, or
    letters that only touch, are no reason to take a row apart.
    """
    if not any(a.op is not b.op and _on_each_other((a.x0, a.x1), (b.x0, b.x1))
               for a, b in zip(chars, chars[1:]) if a.x1 > b.x0):
        return [chars]
    runs: dict = {}
    for c in chars:
        runs.setdefault(c.op, []).append(c)
    parts: list = []        # (where its letters are, in order, and its characters)
    last = None             # the part that the operator before went to
    for op in sorted(runs, key=lambda o: o.order):
        own = runs[op]
        spots = _spots(own, op.em)
        best, least = None, math.inf
        for part in parts:
            there, _ = part
            budget.spend(len(spots) + 1)
            hits, below = [], set()
            for i, s in enumerate(spots):
                k = bisect_left(there, s)
                if on := [o for o in there[max(k - 2, 0):k + 2] if _on_each_other(s, o)]:
                    hits.append(i)
                    below.update(on)
            if len(below) > 1 and (len(hits) > 2 or len(hits) == 2 and (
                    len(spots) < 5 or hits[1] <= hits[0] + 2)):
                continue
            k = bisect_left(there, (own[0].x0,))
            far = min(abs(own[0].x0 - there[k - 1][1]) if k else math.inf,
                      abs(there[k][0] - own[-1].x1) if k < len(there) else math.inf)
            far -= 0.3 * op.em if part is last else 0
            if best is None or far < least:
                best, least = part, far
        if best is None:
            best = [], []
            parts.append(best)
        for s in spots:
            insort(best[0], s)
        best[1].extend(own)
        last = best
    return [sorted(p, key=lambda c: c.x0) for _, p in parts] if len(parts) > 1 else [chars]


def _rows(ops_by_stream: dict, below: set, budget: _Budget) -> list[Line]:
    """build_lines without the characters given by their ids."""
    order: list = []
    heights: list = []      # (baseline, place in order), sorted
    for ops in ops_by_stream.values():
        for op in ops:
            chars = [i[1] for i in op.items if i[0] == "char"]
            if below:
                chars = [c for c in chars if id(c) not in below]
            if not chars or op.font.vertical:
                continue
            tol = max(op.height * 0.12, 0.3)
            near = heights[bisect_left(heights, (op.base - tol,)):
                           bisect_right(heights, (op.base + tol, len(order)))]
            budget.spend(len(near))
            for k in sorted(k for _, k in near):
                row = order[k]
                if (abs(row[1] - op.base) <= tol
                        and abs(math.remainder(row[0] - op.angle, math.tau)) < 0.01):
                    row[2].extend(chars)
                    break
            else:
                insort(heights, (op.base, len(order)))
                order.append((op.angle, op.base, chars))
    lines, rows = [], []
    for angle, base, row in order:
        row.sort(key=lambda c: c.x0)
        rows += ((angle, base, part) for part in _apart(row, budget))
    for angle, base, chars in rows:
        current, last = [], None        # last: the character before
        for c in chars:
            op = c.op
            if last and (gap := c.x0 - last.x1) > SPACE_GAP * (em := max(op.em, 0.01)):
                blank, before = c.text.isspace(), last.op
                if blank:       # its size says nothing about the text
                    em = max(em, before.em)
                # Parts that the file tags apart are often cells of a table. Words of one
                # sentence can be tagged apart too, but then a space stands between them.
                space = blank or last.text.isspace()
                if gap > COLUMN_GAP * em or (gap > (0.6 if space else SPACE_GAP) * em
                                             and before.mcid != op.mcid):
                    lines.append(Line(current, angle, base))
                    current = []
                elif not space and gap > SPACE_GAP * em:
                    current.append(Char(" ", last.x1, c.x0))
            current.append(c)
            last = c
        lines.append(Line(current, angle, base))
    lines = [ln for ln in lines if ln.text.strip()]
    lines = _join_at_marks(lines, budget)
    for ln in lines:
        ln.bbox = _bbox(ln, ln.x0, ln.x1)
    lines.sort(key=lambda ln: (round(ln.angle, 2), -round(ln.base, 1), ln.x0))
    for i, ln in enumerate(lines):
        ln.index = i
    _attach_marks(lines, budget)
    return lines


def _marks(small: Line, line: Line) -> bool:
    """Whether a small line is set like an exponent or index of the other, wherever it stands."""
    tall = line.main.height
    return (small.main.height < 0.8 * tall and abs(line.base - small.base) < 0.6 * tall
            and abs(line.angle - small.angle) < 0.01)


def _join_at_marks(lines: list[Line], budget: _Budget) -> list[Line]:
    """Put a line together again that seemed to end where only an index stands in it."""
    rows: dict = {}
    by_base = sorted(lines, key=lambda ln: ln.base)
    bases = [ln.base for ln in by_base]
    for ln in lines:
        rows.setdefault((round(ln.angle, 2), round(ln.base, 1)), []).append(ln)
    gone = set()
    for row in rows.values():
        row.sort(key=lambda ln: ln.x0)
        a = row[0]
        for b in row[1:]:
            em, looks = a.main.em, (a.main.font.family, round(a.main.height, 1))
            around: list = []
            if looks == (b.main.font.family, round(b.main.height, 1)):
                reach = 0.6 * a.main.height
                around = by_base[bisect_left(bases, a.base - reach):
                                 bisect_right(bases, a.base + reach)]
                budget.spend(len(around))
            filled = next(
                (s for s in around if a.x1 - 0.3 * em <= s.x0 and b.x0 - 0.6 * em <= s.x1
                 <= b.x0 + 0.3 * em and s.x0 < b.x0 and _marks(s, a)), None)
            if filled:
                a.chars += [Char(" ", a.x1, max(b.x0, a.x1)), *b.chars]
                vars(a).pop("main", None), vars(a).pop("ops", None)
                gone.add(id(b))
            else:
                a = b
    return [ln for ln in lines if id(ln) not in gone]


def _attach_marks(lines: list[Line], budget: _Budget):
    for small in lines:
        size, near = small.main.height, []
        for step in (-1, 1):        # lines are sorted by their baseline
            k = small.index + step
            while 0 <= k < len(lines) and abs(lines[k].base - small.base) < 3 * size:
                o = lines[k]
                budget.spend(1)
                tall = o.main.height
                if _marks(small, o) and o.x0 - 0.3 * tall <= small.x0 <= o.x1 + 0.3 * tall:
                    near.append(o)
                k += step
        if near:
            small.host = min(near, key=lambda o: abs(o.base - small.base))
    for small in lines:
        if small.host is None:
            continue
        for _ in range(4):          # an index can have one of its own, as in a fraction
            if small.host.host and small.host.host is not small:
                small.host = small.host.host
        run: list = []
        for c in [*small.chars, None]:
            if c is not None and not c.text.isspace():
                run.append(c)
            elif run:
                budget.spend(len(small.host.chars))
                _put_mark(small.host, run)
                run = []


def _put_mark(line: Line, run: list):
    """Note a mark on its line, and that the room it takes up there is no gap between words."""
    x0, x1, em = run[0].x0, run[-1].x1, line.main.em
    k = max((i for i, c in enumerate(line.chars) if c.x1 <= x0 + 0.1 * em), default=0)
    line.marks.append((line.chars[k], run))
    gap = next((c for c in line.chars[k:k + 2] if c.op is None and c.text
                and c.x0 < x1 and c.x1 > x0), None)
    if gap is None:
        return
    if gap.x1 - x1 > SPACE_GAP * em:
        line.chars.insert(line.chars.index(gap) + 1, Char(" ", x1, gap.x1))
        gap.x1 = x1
    gap.text = ""


def _bbox(line: Line, x0: float, x1: float) -> tuple:
    """Page-space box of part of a line."""
    up = max(op.reach[1] for op in line.ops)
    down = min(op.reach[0] for op in line.ops)
    c, s = math.cos(line.angle), math.sin(line.angle)
    pts = [(x * c - (line.base + y) * s, x * s + (line.base + y) * c)
           for x in (x0, x1) for y in (down, up)]
    return (min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts))


line_box = _bbox
