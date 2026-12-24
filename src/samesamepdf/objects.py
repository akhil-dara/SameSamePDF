"""Finds what is drawn on a page besides text: lines, boxes, pictures and other drawings.

A line that people see is often many small ones in the file, one for each table cell. Such pieces
are put together, so that what looks like one thing can be handled as one thing. Every piece keeps
the exact part of the page's instructions that draws it, because edits change only that part.
"""
from __future__ import annotations

import math
import re
from copy import copy
from dataclasses import dataclass, field

import pikepdf

from .content import (
    BEHIND,
    IDENTITY,
    KINDS,
    MASKED,
    MOST_NAME,
    PATTERN,
    REPEATED,
    TooMuch,
    Unfinished,
    _Budget,
    apply,
    clean_name,
    closing,
    meet,
    mul,
    reach,
)
from .rawpdf import DamagedPdf, next_token, number, take

_S = rb"[\x00\t\n\x0c\r ]"
_NUM = rb"[-+.\d]++"
_END = rb"(?=[\x00\t\n\x0c\r ()<>\[\]{}/%]|\Z)"
# No operator needs more numbers than these, and a long run of them is not gone through each time.
_PLAIN = re.compile(_S + rb"*+((?:" + _NUM + _S + rb"++){0,12}+)([A-Za-z][A-Za-z0-9]*+\*?+)" + _END)
_NAMED = re.compile(_S + rb"*+(/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*+)" + _S + rb"++(Do|gs|cs|CS|sh)" + _END)
_REMARK = re.compile(_S + rb"*+(?:%[^\r\n]*+" + _S + rb"*+)++")
_IMAGE_END = re.compile(rb"[\x00\t\n\x0c\r ]EI(?=[\x00\t\n\x0c\r ]|\Z)")
_LAYER = re.compile(rb"/OC" + _END)
_LINE = re.compile(rb"(?:/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*+" + _S + rb"++CS(?:" + _S + rb"++|\Z))?+"
                   rb"(?:" + _NUM + _S + rb"++)*+(?:G|RG|K|SCN?)?+")
_DASH = re.compile(rb"\[(?:" + _S + rb"|" + _NUM + rb")*+\]" + _S + rb"*+" + _NUM + _S + rb"++d")
_SOLID = re.compile(rb"\[" + _S + rb"*+\]")
_STENCIL = re.compile(rb"/(?:IM|ImageMask)" + _S + rb"++true")
_BY_NAME = {b"Do", b"gs", b"cs", b"CS", b"sh"}
_TAGGING = {b"BDC", b"BMC", b"EMC", b"MP", b"DP", b"BX", b"EX"}      # they change nothing that is seen
_PAINTS = {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"}
_PARTS = {b"m": 2, b"l": 2, b"c": 6, b"v": 4, b"y": 4, b"re": 4, b"h": 0}
_BROKEN = (DamagedPdf, pikepdf.PdfError, ValueError, TypeError, KeyError, IndexError,
           AttributeError, OverflowError, ZeroDivisionError)

THIN = 3.0              # points; a filled box that is not thicker can be a line
MOST_PARTS = 60_000     # parts of paths on one page that are looked at
MOST_PIECES = 6_000     # drawn things of one page that can be picked
MOST_KEPT = 400_000     # blocks, texts and places of one page that are remembered
MOST_DASHES = 100       # lengths in the pattern of a dashed line
MIXED = "It is stored together with settings for what comes after it, so it has to stay as it is."
UNKNOWN = "Something in it cannot be read, so it has to stay as it is."
NAMES = {"line": "Line", "box": "Box", "shape": "Drawing", "picture": "Picture"}


@dataclass(eq=False)
class Block:
    """The instructions between q and Q, which leave no trace after them, or a whole stream."""
    stream: int
    start: int
    ctm: tuple
    clip: tuple
    up: Block | None = None
    end: int = 0            # 0 while it is open, or if its end is in another stream
    drawn: int = 0          # how many things it draws, text included
    marks: int = 0          # tags that begin in it, less those that end in it
    lowest: int = 0
    parts: list = field(default_factory=list)       # blocks, pieces, runs and clips, in order

    @property
    def whole(self) -> bool:
        """Whether it can be moved or copied as it is."""
        return bool(self.up and self.end and not self.marks and not self.lowest)


@dataclass(eq=False)
class Move:
    """An operator that sets where the next text starts."""
    name: bytes             # BT for text that starts without one, b"" for a run that goes on
    start: int
    end: int
    numbers: tuple          # spans of its horizontal and vertical operand
    frame: tuple            # what a change of those operands means on the page
    line: tuple             # where the line of text starts then; before T*, ' and ", which go on from it
    shows: list = field(default_factory=list)       # where the text that it places begins


@dataclass(eq=False)
class Run:
    """A text object, from BT to ET, or the part of one that is in one of the page's streams."""
    stream: int
    start: int
    end: int
    moves: list
    block: Block
    before: Run | None = None   # the part of it in the stream before
    kind: str = "text"


@dataclass(eq=False)
class Clip:
    """A path that limits what is drawn after it."""
    stream: int
    start: int
    end: int
    ctm: tuple
    box: tuple
    block: Block
    kind: str = "clip"
    odd: bool = False           # it is no box, so more is cut off than what is outside of its box
    drawn: bool = False         # the same path is also painted


@dataclass(frozen=True)
class Rest:
    """A place between instructions where something new can be drawn."""
    stream: int
    at: int
    ctm: tuple
    clip: tuple
    marks: int              # how many tags are open there
    layer: tuple = ()       # the instructions of the layers that it is in
    hidden: bool = False    # a mask or letters would hide what is drawn there
    order: int = 0          # how many things are drawn before it
    odd: bool = False       # a clip there is no box
    extra: bytes = b""      # what was set last by a name, such as the opacity


@dataclass(eq=False)
class Piece:
    """One thing that an instruction draws, or one of several boxes or lines it draws at once."""
    kind: str
    stream: int
    start: int              # what draws it: a path with its paint operator, or a name and Do
    end: int
    ctm: tuple
    box: tuple              # on the page, as far as it can be seen
    full: tuple             # all of it
    clip: tuple
    order: int
    style: tuple = ()       # what it looks like, to tell which pieces belong together
    points: tuple = ()      # both ends of a line or two corners of a box, before ctm
    operands: tuple = ()    # spans of the four numbers of a box or a straight line
    rect: bool = False      # the last two of them are a width and a height
    part: tuple = ()        # its own span, if the instruction draws more than this piece
    block: Block | None = None
    name: str = ""          # of the picture or the reusable block among the page's resources
    image: object = None    # the picture itself
    outer: object = None    # what the page draws: the picture, or a block that holds more or less
    inner: tuple = IDENTITY     # its place in such a block
    res: object = None
    width: float = 0        # of a stroke, on the page
    held: str = ""          # why it cannot be moved, if something around it is the reason
    mixed: bool = False     # its instructions also set something that outlasts them
    boxy: bool = False      # a drawing that is a box all the same, such as one with round corners
    inside: Block | None = None     # the content of a reusable block that was looked into

    @property
    def path(self) -> bool:
        return self.kind in ("line", "box") or self.kind == "shape" and len(self.style) > 2

    @property
    def whole(self) -> tuple:
        """The matrix that puts all of a picture on the page."""
        return mul(self.inner, self.ctm)

    def unit(self) -> Block | None:
        """The widest block that draws only this piece, with its own clip and matrix."""
        out, b = None, self.block
        while not self.part and b.whole and b.drawn == 1 and b.start <= self.start:
            out, b = b, b.up
        return out

    @property
    def bound(self) -> str:
        """Why another thing cannot take its place, if the reason is how it is stored."""
        return MIXED if self.mixed and not self.unit() else ""

    @property
    def stuck(self) -> str:
        """Why it cannot even be taken out, if it cannot."""
        return self.held if self.held in (REPEATED, BEHIND) else self.bound

    @property
    def fixed(self) -> str:
        """Why it cannot be moved, if it cannot."""
        return self.held or self.stuck


@dataclass(eq=False)
class Item:
    """What a person sees as one thing."""
    kind: str
    pieces: list
    box: tuple = ()
    flat: bool = True           # of a line: it lies, rather than stands
    number: int = 0

    @property
    def order(self) -> int:
        return self.pieces[0].order

    @property
    def size(self) -> tuple[float, float]:
        return self.box[2] - self.box[0], self.box[3] - self.box[1]

    @property
    def name(self) -> str:
        return NAMES[self.kind]


@dataclass
class Scene:
    items: list = field(default_factory=list)
    pieces: list = field(default_factory=list)
    roots: list = field(default_factory=list)       # the page's streams, as blocks
    rests: list = field(default_factory=list)
    tags: list = field(default_factory=list)        # (stream, start, end) of each BDC, BMC and EMC
    unknown: list = field(default_factory=list)     # what is drawn in a way that cannot be read
    problem: str = ""
    full: bool = False          # more is drawn than was looked at
    spans: list | None = None   # its flat lines, once somebody asked for them (rows)
    labels: set = field(default_factory=set)    # and the small boxes in its rows that are no limits of them
    behind: set | None = None   # and what lies behind its text, like a watermark
    outlines: dict = field(default_factory=dict)    # (stream, start) of text -> its Outline
    orders: dict = field(default_factory=dict)      # (stream, start) of text -> as in a piece
    # (stream, start) of text whose letters limit something that is drawn later.
    through: frozenset = frozenset()
    corners: dict | None = None     # the things by their kind and lower left corner, with their numbers

    def at(self, kind: str, box) -> list:
        """The things of a kind with this box, which can be a little off after other changes."""
        def spot(b):
            return (round(v) if abs(v) < 1e9 else 0 for v in b[:2])
        if self.corners is None:
            self.corners = {}
            for n, i in enumerate(self.items):
                self.corners.setdefault((i.kind, *spot(i.box)), []).append((n, i))
        x, y = spot(box)
        found = [t for a in (-1, 0, 1) for b in (-1, 0, 1) for t in self.corners.get((kind, x + a, y + b), ())
                 if all(abs(v - w) < 0.35 for v, w in zip(t[1].box, box))]
        return [i for _, i in sorted(found, key=lambda t: t[0])]


@dataclass(frozen=True)
class Outline:
    """What the line around letters looks like."""
    line: bytes             # the instructions for its colour, or nothing for a pattern
    dash: bytes
    ends: tuple             # the kinds of ends and corners, and how far a corner may stick out
    opacity: float
    pen: tuple              # its width across and up the page, squared, and the scale of its dashes


@dataclass
class _Look:
    """The part of the graphics state that matters here."""
    ctm: tuple = IDENTITY
    clip: tuple = ()
    kind: bytes = KINDS[b"g"]       # what chooses the kind of colour for filling
    fill: bytes = b"0 g"            # what sets it, with its kind if that does not go without saying
    line_kind: bytes = b"/DeviceGray CS"
    line: bytes = b"0 G"
    line_res: object = None         # resources that a name in it belongs to
    width: float = 1.0
    dash: bytes = b""
    extra: bytes = b""
    mask: bool = False          # a soft mask is in force
    masked: bool = False        # one lies on all of the reusable block that this is in
    mode: float = 0             # how text is drawn; from 4 on, its letters limit what comes later
    behind: tuple = ()          # (text object, same before it) for those whose letters do limit it
    ends: tuple = (0.0, 0.0, 10.0)      # what J, j and M set
    opacity: float = 1          # of lines
    leading: float = 0          # from one line of text to the next
    odd: bool = False           # a clip that is no box is in force

    @property
    def hides(self) -> bool:
        return self.mask or self.masked or bool(self.behind)

    def outline(self, res) -> Outline | None:
        """How a line around letters is drawn with it, if that can be written once more."""
        (a, b, c, d), w = self.ctm[:4], self.width ** 2
        line = b"" if self.line_kind == b"/Pattern CS" else self.line
        dash = b"" if _SOLID.match(self.dash) else self.dash
        if self.line_res is not None and self.line_res is not res \
                or not _LINE.fullmatch(line) or dash and not _DASH.fullmatch(dash):
            return None
        return Outline(line, dash, tuple(round(v, 3) for v in self.ends), self.opacity, (
            w * (a * a + c * c), w * (a * b + c * d), w * (b * b + d * d),
            math.sqrt(abs(a * d - b * c)) if dash else 0))


def _bounds(points) -> tuple:
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


_HELD = re.compile(rb"\s*(?:q\s+)?((?:%s\s+%s\s+[ml]\s+){4}h\s+W\s+n\s+)?((?:%s\s+){6})cm\s+"
                   rb"(/[^\s/<>\[\]()%%]+)\s+Do(?:\s+Q)?\s*" % (_NUM, _NUM, _NUM))
_UNIT = (0, 0), (1, 0), (1, 1), (0, 1)


def _only_a_picture(form) -> tuple | None:
    """(matrix, picture, corners of what can be seen of it) of a block with the size of a picture
    that holds nothing but one."""
    if "/Matrix" in form or [float(v) for v in form.get("/BBox", ())] != [0, 0, 1, 1]:
        return None
    if len(form.read_raw_bytes()) > 1000:
        return None
    m = _HELD.fullmatch(take(form, 10_000))
    image = m and form.get("/Resources", {}).get("/XObject", {}).get(clean_name(m[3]))
    if image is None or image is False or image.get("/Subtype") != "/Image":
        return None
    way = m[1].split() if m[1] else ()
    if way and way[2::3][:4] != [b"m", b"l", b"l", b"l"]:
        return None
    room = tuple(zip(map(float, way[0:12:3]), map(float, way[1:12:3]))) or _UNIT
    return tuple(map(float, m[2].split())), image, room


class _Scanner:
    def __init__(self, doc, pt):
        self.doc, self.pt = doc, pt
        self.budget, self.parts, self.full = _Budget(), 0, False
        self.pieces: list[Piece] = []
        self.roots: list[Block] = []
        self.rests: list[Rest] = []
        self.tags: list[tuple] = []
        self.look, self.stack, self.block = _Look(), [], None
        self.done, self.order, self.marks, self.open = set(), 0, 0, []
        self.within: list[bytes] = []   # what is open: the instruction of a layer, or b"" for a tag
        self.run: Run | None = None
        self.cuts = None        # this text object, if its letters limit what comes later
        self.tlm = IDENTITY
        self.res = None         # the resources of what is being read
        self.kept, self.unknown = 0, []
        self.outlines: dict = {}
        self.orders: dict = {}
        self.same: dict = {}            # each outline that there is, once
        self.limits: dict = {}  # (stream, start) of text -> its text object, if that limits things
        self.through: set = set()       # text objects that something is drawn through
        self.holds: dict = {}   # block -> the only picture in it, or None

    def page(self) -> Scene:
        page = self.doc.pdf.pages[self.pt.number]
        contents = page.obj.get("/Contents")
        streams = [contents] if isinstance(contents, pikepdf.Stream) else [
            s for s in contents if isinstance(s, pikepdf.Stream)] \
            if isinstance(contents, pikepdf.Array) else []
        try:
            res = page.resources
        except (AttributeError, KeyError):
            res = pikepdf.Dictionary()
        self.look.clip = self.pt.box
        for s in streams:
            # A block that is still open belongs to two streams, so it is no unit of its own.
            root = self.stream(s, res, 0)
            if root:
                self.roots.append(root)
        for p in self.pieces:
            if p.stream in self.pt.again:
                p.held = REPEATED
        return Scene(_items(self.pieces, self.pt.box), self.pieces, self.roots, self.rests,
                     self.tags, self.unknown, full=self.full, outlines=self.outlines, orders=self.orders,
                     through=frozenset(k for k, v in self.limits.items() if v in self.through))

    def stream(self, stream, res, depth) -> Block | None:
        sid = stream.objgen[0]
        if sid in self.done or sid not in self.pt.ops:
            return None
        self.done.add(sid)
        data = self.pt.data(self.doc, sid)
        root = self.block = Block(sid, 0, self.look.ctm, self.look.clip, end=len(data))
        # The page's streams follow each other, and text can go on from one to the next.
        before, self.run, self.res = None if depth else self.run, None, res
        if before:
            self.run = Run(sid, 0, 0, [], root, before)
            self.place(b"", 0, 0, (), mul(self.tlm, self.look.ctm))
        if not self.read(data, sid, res, depth):
            self.full = True
        if self.run:                        # nothing ends it here
            self.run.end = len(data)
            self.block.parts.append(self.run)
        while self.block is not root:       # those that are still open
            self.block.up.drawn += self.block.drawn
            self.block = self.block.up
        return root

    def read(self, data, sid, res, depth) -> bool:
        """Go through some instructions. Returns whether all of them could be read."""
        pos, args, numbers = 0, [], []
        # The parts of a path, whether other instructions are among them, and whether its
        # numbers are written in a way that is not followed.
        path, mixed, odd = [], False, False
        while True:
            self.budget.spend(1)
            if m := _REMARK.match(data, pos):
                pos = m.end()
            if len(self.pieces) >= MOST_PIECES or self.parts > MOST_PARTS or self.kept > MOST_KEPT:
                return False
            if m := _PLAIN.match(data, pos):
                start, pos, op = args[0][0] if args else m.start(1), m.end(), m[2]
                if op in _PARTS or op in (b"W", b"W*"):
                    self.parts += 1
                    path.append((op, start, m.end(1) if op in _PARTS else start, pos))
                    odd = odd or bool(args)
                elif op in _PAINTS:
                    if odd:
                        self.strange(sid, path[0][1], pos)
                    elif path:
                        self.paint(data, sid, path, op, pos, mixed)
                    path, mixed, odd = [], False, False
                elif op == b"BI":
                    pos = self.inline(data, sid, m.start(2), pos, res)
                    if pos < 0:
                        return False
                    mixed = bool(path)
                else:
                    if op in _BY_NAME and args and data[args[-1][0]:args[-1][0] + 1] == b"/":
                        self.name(data[slice(*args[-1])], op, data, sid, start, pos, res, depth)
                    else:
                        numbers = [*(numbers if args else ()), *(
                            (m.start(1) + n.start(), m.start(1) + n.end())
                            for n in re.finditer(_NUM, m[1]))]
                        self.operator(op, numbers, args, data, start, pos)
                    if op in (b"ET", b"BT") and path:
                        self.strange(sid, path[0][1], pos)
                        path, odd = [], False
                    mixed = bool(path) and (mixed or op not in _TAGGING)
                args = []
                continue
            if m := _NAMED.match(data, pos):
                pos = m.end()
                self.name(m[1], m[2], data, sid, args[0][0] if args else m.start(1), pos, res, depth)
                args, mixed = [], bool(path)
                continue
            try:
                tok = next_token(data, pos)
            except DamagedPdf:
                return False
            if tok is None:
                return True
            kind, s, pos = tok
            if kind != "op":
                if kind in ("[", "<<"):     # what is in there is no instruction
                    try:
                        pos = closing(data, kind, pos)
                    except Unfinished:
                        return True
                    except DamagedPdf:
                        return False
                    self.budget.spend((pos - s) // 16)
                args.append((s, pos))
                if len(args) > 50:          # only the first and the last ones matter
                    del args[1:-8]
                numbers = [*numbers[-7:], (s, pos)] if kind == "num" and len(args) > 1 else [
                    (s, pos)] if kind == "num" else []
                continue
            op = data[s:pos]
            self.operator(op, numbers if args else [], args, data, args[0][0] if args else s, pos)
            args, mixed = [], bool(path) and (mixed or op not in _TAGGING)

    # -- operators

    def count(self):
        """Something is drawn."""
        self.order += 1
        self.block.drawn += 1
        behind = self.look.behind
        while behind and behind[0] not in self.through:
            self.through.add(behind[0])
            behind = behind[1]

    def strange(self, sid, start, end):
        """Something is drawn that cannot be read. What is around it cannot go as a whole."""
        self.count()
        self.kept += 1
        clip = self.look.clip
        self.unknown.append(Piece("unknown", sid, start, end, self.look.ctm, clip, clip, clip,
                                  self.order, block=self.block, held=UNKNOWN))
        self.block.parts.append(self.unknown[-1])

    def name(self, name, op, data, sid, start, end, res, depth):
        if len(name) > MOST_NAME:
            raise TooMuch
        try:
            self.named(name, op, data, sid, start, end, res, depth)
        except _BROKEN:
            if op in (b"Do", b"sh"):
                self.strange(sid, start, end)

    def rest(self, at):
        if not self.run:
            self.kept += 1
            self.budget.spend(len(self.within))
            self.rests.append(Rest(self.block.stream, at, self.look.ctm, self.look.clip, self.marks,
                                   tuple(filter(None, self.within)) if self.within else (),
                                   self.look.hides, self.order, self.look.odd, self.look.extra))

    def place(self, name, start, end, numbers, frame):
        if self.run:
            self.kept += 1
            self.run.moves.append(Move(name, start, end, tuple(numbers[-2:]), frame[:4], self.tlm))

    def operator(self, op, numbers, args, data, start, end):
        look = self.look
        value = [number(data[a:b]) for a, b in numbers]
        if op == b"q":
            self.kept += 1
            self.stack.append((copy(look), self.block))
            block = Block(self.block.stream, start, look.ctm, look.clip, self.block)
            self.block.parts.append(block)
            self.block = block
        elif op == b"Q":
            if self.stack:
                self.look, up = self.stack.pop()
                if up.stream == self.block.stream:
                    self.block.end = end
                    up.drawn += self.block.drawn
                    self.block = up
                self.rest(end)
        elif op == b"cm" and len(value) >= 6:
            look.ctm = mul(tuple(value[-6:]), look.ctm)
        elif op == b"BT":
            self.tlm = IDENTITY
            self.cuts = None
            self.run = Run(self.block.stream, start, 0, [], self.block)
            self.place(op, start, end, (), look.ctm)
        elif op == b"ET":
            if self.cuts:
                look.behind, self.cuts = (self.cuts, look.behind), None
            if self.run:
                self.run.end = end
                self.block.parts.append(self.run)
                self.run = None
                self.rest(end)
        elif op == b"Tm" and len(value) >= 6:
            self.tlm = tuple(value[-6:])
            self.place(op, start, end, numbers, look.ctm)
        elif op in (b"Td", b"TD") and len(value) >= 2:
            self.tlm = mul((1, 0, 0, 1, *value[-2:]), self.tlm)
            self.place(op, start, end, numbers, mul(self.tlm, look.ctm))
            if op == b"TD":
                look.leading = -value[-1]
        elif op == b"Tr" and value:
            look.mode = value[-1]
        elif op == b"TL" and value:
            look.leading = value[-1]
        elif op in (b"T*", b"'", b'"'):
            self.place(op, start, end, (), mul(self.tlm, look.ctm))
            self.tlm = mul((1, 0, 0, 1, 0, -look.leading), self.tlm)
        elif op in KINDS:
            look.kind, look.fill = KINDS[op], data[start:end]
        elif op in (b"G", b"RG", b"K"):
            look.line_kind, look.line = KINDS[op.lower()][:-2] + b"CS", data[start:end]
            look.line_res = None
        elif op in (b"sc", b"scn"):
            look.fill = look.kind + b" " + data[start:end]
        elif op in (b"SC", b"SCN"):
            look.line = look.line_kind + b" " + data[start:end]
        elif op == b"w" and value:
            look.width = value[-1]
        elif op == b"d":
            look.dash = data[start:end]
        elif op in (b"J", b"j", b"M") and value:
            look.ends = tuple(value[-1] if k == op else v for k, v in zip((b"J", b"j", b"M"), look.ends))
        elif op in (b"BDC", b"BMC"):
            self.tags.append((self.block.stream, start, end))
            self.within.append(data[start:end] if _LAYER.match(data, start) else b"")
            self.marks += not self.within[-1]
            self.block.marks += 1
        elif op == b"EMC":
            self.tags.append((self.block.stream, start, end))
            self.marks -= bool(self.within) and not self.within.pop()
            self.block.marks -= 1
            self.block.lowest = min(self.block.lowest, self.block.marks)
            self.rest(end)
        if op in (b"Tj", b"TJ", b"'", b'"'):
            self.count()
            self.kept += 1
            if self.run and args:
                at = args[-3 if op == b'"' and len(args) > 2 else -1][0]
                self.run.moves[-1].shows.append(at)
                self.orders[self.block.stream, at] = self.order
                if look.mode > 3:
                    self.cuts = self.cuts or (self.block.stream, at)
                    self.limits[self.block.stream, at] = self.cuts
                if look.mode % 4 in (1, 2):
                    self.budget.spend(len(look.line) // 16)
                    own = look.outline(self.res)
                    self.outlines[self.block.stream, at] = self.same.setdefault(own, own)

    def named(self, name, op, data, sid, start, end, res, depth):
        look = self.look
        if op in (b"cs", b"CS"):
            space = res.get("/ColorSpace", {}).get(clean_name(name))
            if isinstance(space, pikepdf.Array) and len(space):
                space = space[0]
            if space == "/Pattern":
                name = b"/Pattern"
            if op == b"cs":
                look.kind = look.fill = name + b" cs"
            else:
                look.line_kind = look.line = name + b" CS"
                look.line_res = res
        elif op == b"gs":
            look.extra = name
            gs = res.get("/ExtGState", {}).get(clean_name(name))
            if gs is None:
                return
            if "/SMask" in gs:
                look.mask = isinstance(gs.SMask, pikepdf.Dictionary)
            look.width = float(gs.get("/LW", look.width))
            look.ends = tuple(float(gs.get(k, v)) for k, v in zip(("/LC", "/LJ", "/ML"), look.ends))
            look.opacity = float(gs.get("/CA", look.opacity))
            if "/D" in gs:
                dash = gs.D[0]
                look.dash = b"?" if len(dash) > MOST_DASHES else b"[%s] %g d" % (
                    b" ".join(b"%g" % float(v) for v in dash), float(gs.D[1]))
        elif op == b"sh":
            self.count()
            self.add("shape", sid, start, end, look.clip, (name,), boxy=not look.odd)
        elif op == b"Do":
            x = res.get("/XObject", {}).get(clean_name(name))
            if x is None:           # some viewers look for it in other places
                self.strange(sid, start, end)
                return
            if x.get("/Subtype") == "/Image":
                self.count()
                self.picture(sid, start, end, look.ctm, name, res, x, x)
            elif x.get("/Subtype") == "/Form":
                if x.objgen not in self.holds:
                    self.holds[x.objgen] = _only_a_picture(x)
                if held := self.holds[x.objgen]:
                    self.count()
                    clip = look.clip
                    look.clip = meet(clip, _bounds([apply(look.ctm, u, v) for u, v in held[2]]))
                    self.picture(sid, start, end, mul(held[0], look.ctm), name, res, held[1], x, held[0])
                    look.clip = clip
                else:
                    self.form(x, sid, start, end, name, res, depth)

    def picture(self, sid, start, end, ctm, name, res, image, outer, inner=IDENTITY):
        self.add("picture", sid, start, end, _bounds(
            [apply(ctm, a, b) for a, b in ((0, 0), (1, 0), (1, 1), (0, 1))]),
            (name, *self.ink(image.get("/ImageMask", False) is True)),
            name=name.decode("latin-1"), image=image, outer=outer, inner=inner, res=res)

    def ink(self, stencil: bool) -> tuple:
        """The colour that a picture of one colour gets from where it stands."""
        return (self.look.fill,) if stencil else ()

    def form(self, x, sid, start, end, name, res, depth):
        num = x.objgen[0]
        ctm = self.look.ctm
        if "/Matrix" in x:
            ctm = mul(tuple(float(v) for v in x.Matrix), ctm)
        b = [float(v) for v in x.BBox]
        box = _bounds([apply(ctm, u, v) for u, v in ((b[0], b[1]), (b[2], b[1]), (b[2], b[3]),
                                                    (b[0], b[3]))])
        page = self.pt.box
        large = (box[2] - box[0]) * (box[3] - box[1]) > 0.6 * (page[2] - page[0]) * (page[3] - page[1])
        if num in self.done:
            self.pt.repeat(num)
        else:
            self.pt.within.setdefault(sid, set()).add(num)
        if num in self.done or depth > 12 or not large and not self.pt.says(num):
            self.count()
            self.add("shape", sid, start, end, box, (name,), name=name.decode("latin-1"), outer=x,
                     res=res)
            return
        kept = (copy(self.look), self.stack, self.block, self.marks, self.tlm, self.within,
                self.run, self.res, self.cuts)
        self.stack, self.within, self.cuts = [], [], None
        self.look.masked = self.look.masked or self.look.mask
        self.look.ctm = ctm
        self.look.clip = meet(self.look.clip, box)
        root = self.stream(x, x.get("/Resources", res), depth + 1)
        (self.look, self.stack, self.block, self.marks, self.tlm, self.within,
         self.run, self.res, self.cuts) = kept
        if root is None:
            self.strange(sid, start, end)
        if root and root.drawn:
            self.count()
            self.block.parts.append(Piece("form", sid, start, end, self.look.ctm, box, box,
                                          self.look.clip, self.order, (name,), block=self.block,
                                          inside=root))

    def inline(self, data, sid, start, pos, res) -> int:
        """Pass a picture that is part of the instructions. Returns where it ends, or -1."""
        head = data.find(b"ID", pos)
        m = _IMAGE_END.search(data, head) if head >= 0 else None
        if not m:
            return -1
        self.count()
        ink = self.ink(bool(_STENCIL.search(data, pos, head)))
        self.add("picture", sid, start, m.end(), _bounds(
            [apply(self.look.ctm, a, b) for a, b in ((0, 0), (1, 0), (1, 1), (0, 1))]), (b"BI", *ink), res=res)
        return m.end()

    def add(self, kind, sid, start, end, box, style, **more):
        look = self.look
        seen = meet(look.clip, box)
        out = bool(seen) and any(seen[k + 2] < seen[k] or seen[k + 2] - seen[k] < 0.01 < box[k + 2] - box[k]
                                 for k in (0, 1))
        held = BEHIND if look.behind else MASKED if look.mask or look.masked else \
            PATTERN if any(isinstance(v, bytes) and v.partition(b" ")[0] == b"/Pattern" for v in style) else ""
        piece = Piece(kind, sid, start, end, look.ctm, seen or box, box, look.clip, self.order,
                      (*style, look.extra), block=self.block, held=held, **more)
        self.kept += 1
        self.block.parts.append(piece)
        if not out:
            self.pieces.append(piece)

    # -- paths

    def paint(self, data, sid, path, op, end, mixed=False):
        look = self.look
        clips = any(p[0] in (b"W", b"W*") for p in path)
        parts = [p for p in path if p[0] not in (b"W", b"W*")]
        if not parts:
            return
        pieces = [p for p in self.split(data, parts, op[:1] in b"fFbs") if p[1]]
        if not pieces:
            return
        self.kept += 1
        if op != b"n":
            self.count()
            self.painted(data, sid, parts, pieces, op, end, mixed or clips)
        if clips:
            box = self.around([p for piece in pieces for p in piece[1]])
            odd = not (len(pieces) == 1 and pieces[0][0] in ("re", "po") or self.boxy(data, parts)) \
                or not self.upright()
            self.block.parts.append(Clip(sid, parts[0][1], end, look.ctm, box, self.block, odd=odd,
                                         drawn=op != b"n"))
            look.clip, look.odd = meet(look.clip, box), look.odd or odd

    def painted(self, data, sid, parts, pieces, op, end, mixed):
        """Note what a path draws: each of its boxes and lines, or all of it as one drawing."""
        look = self.look
        m, stroke = look.ctm, op[:1] in b"sSbB"
        wide = look.width * math.sqrt(abs(m[0] * m[3] - m[1] * m[2])) if stroke else 0.0
        style = (op, look.fill if op[:1] in b"fFbB" else b"", look.line if stroke else b"",
                 round(wide, 2), look.dash if stroke else b"")
        start = parts[0][1]
        simple = [p for p in pieces if p[0]]
        alone = len(pieces) == 1
        if len(simple) < len(pieces) or not alone and (op.endswith(b"*") or not self.apart(simple)):
            points = [q for piece in pieces for q in piece[1]]
            self.add("shape", sid, start, end, self.grown(self.around(points), wide), style,
                     mixed=mixed, width=wide, boxy=self.upright() and self.boxy(data, parts))
            return
        for how, points, operands, span in simple:
            box = self.around(points)
            self.add(self.kind(how, box, op, points), sid, start, end, self.grown(box, wide), style,
                     points=(points[0], points[1] if how == "ml" else points[2]),
                     operands=operands, rect=how == "re", part=() if alone else span, width=wide,
                     mixed=mixed)

    def kind(self, how, box, op, points) -> str:
        if how == "ml":
            return "line" if op[:1] in b"sS" else "shape"
        w, h = sorted((box[2] - box[0], box[3] - box[1]))
        if op[:1] in b"fF" and w <= THIN and (h >= 4 * w or h <= THIN):
            return "line"
        return "box" if self.upright() else "shape"

    def upright(self) -> bool:
        m = self.look.ctm
        big = max(map(abs, m[:4])) * 1e-6
        return max(abs(m[1]), abs(m[2])) <= big or max(abs(m[0]), abs(m[3])) <= big

    def around(self, points) -> tuple:
        return _bounds([apply(self.look.ctm, *p) for p in points])

    @staticmethod
    def grown(box, wide) -> tuple:
        return box[0] - wide / 2, box[1] - wide / 2, box[2] + wide / 2, box[3] + wide / 2

    def apart(self, pieces) -> bool:
        """Whether these boxes and lines do not touch what the others fill."""
        boxes = sorted(self.around(p[1]) for p in pieces if p[0] != "ml")
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:i + 60]:
                if b[0] >= a[2] - 0.01:
                    break
                if min(a[3], b[3]) - max(a[1], b[1]) > 0.01:
                    return False
        return True

    @staticmethod
    def boxy(data, parts) -> bool:
        """Whether a path is a box with corners of any form, or a frame: its sides are straight."""
        if len(parts) > 60:
            return False
        points, lines, at, first = [], [], None, None
        for op, s, e, _ in parts:
            n = [number(m[0]) for m in re.finditer(_NUM, data[s:e])]
            if op == b"m" and len(n) < 2:
                return False
            if op == b"re" and len(n) >= 4:
                x, y, w, h = n[-4:]
                c = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
                points += c
                lines += zip(c, (*c[1:], c[0]))
                at = first = c[0]
            elif op == b"h" or op == b"m":
                lines += [(at, first)] * (at is not None)       # filling closes it anyway
                at = first = first if op == b"h" else tuple(n[-2:])
                points += [at] * (len(n) >= 2)
            elif len(n) >= 2 and at is not None:
                spots = list(zip(n[0::2], n[1::2]))
                lines += [(at, spots[-1])] * (op == b"l")
                points += spots
                at = spots[-1]
        if len(points) < 4:
            return False
        lines += [(at, first)] * (at is not None)
        box, straight = _bounds(points), [0.0] * 4
        size = box[2] - box[0], box[3] - box[1]
        for a, b in lines:
            for k in (0, 1):        # along the page, and up it
                if abs(a[1 - k] - b[1 - k]) <= 0.01 * size[1 - k]:
                    for side in (0, 2):
                        if abs(a[1 - k] - box[1 - k + side]) <= 0.01 * size[1 - k]:
                            straight[k + side] += abs(a[k] - b[k])
        return min(size) > 0 and all(straight[k] >= 0.4 * size[k % 2] for k in range(4))

    @staticmethod
    def split(data, parts, closed=False) -> list:
        """[(what it is, points, spans of the numbers, span)] of the separate parts of a path.

        closed: a line goes back to where each part began, or it is filled, which is the same.
        """
        out, k = [], 0
        while k < len(parts):
            op, s, e, end = parts[k]
            spans = [(s + m.start(), s + m.end()) for m in re.finditer(_NUM, data[s:e])]
            n = [number(data[a:b]) for a, b in spans]
            if op == b"re":
                if len(n) >= 4:
                    x, y, w, h = n[-4:]
                    out.append(("re", [(x, y), (x + w, y), (x + w, y + h), (x, y + h)],
                                tuple(spans[-4:]), (s, end)))
                k += 1
                continue
            points, first, last, j = [], k, end, k
            spans = []
            while j < len(parts) and parts[j][0] != b"re" and (j == k or parts[j][0] != b"m"):
                op, s, e, last = parts[j]
                here = [(s + m.start(), s + m.end()) for m in re.finditer(_NUM, data[s:e])]
                n = [number(data[a:b]) for a, b in here]
                points += zip(n[0::2], n[1::2])
                spans += here
                j += 1
            ops = [p[0] for p in parts[k:j]]
            if points and ops != [b"m"]:
                how = "ml" if ops == [b"m", b"l"] and len(spans) == 4 else "po" if _four_corners(
                    ops, points, closed) else ""
                out.append((how, points, tuple(spans) if how == "ml" else (),
                            (parts[first][1], last)))
            k = j
        return out


def _four_corners(ops, points, closed) -> bool:
    """Whether a path goes along the four sides of an upright box."""
    if not 4 <= len(points) <= 5 or ops[:4] != [b"m", b"l", b"l", b"l"] or ops[4:] not in (
            [], [b"h"], [b"l"], [b"l", b"h"]):
        return False
    if len(points) == 5 and points[4] != points[0] or not (
            closed or len(points) == 5 or ops[-1] == b"h"):
        return False
    a, b, c, d = points[:4]
    return a != c and (a[0] == b[0] and b[1] == c[1] and c[0] == d[0] and d[1] == a[1]
                       or a[1] == b[1] and b[0] == c[0] and c[1] == d[1] and d[0] == a[0])


# ------------------------------------------------------------ what belongs together

def _lies(box) -> bool:
    return box[2] - box[0] >= box[3] - box[1]


def _joined_lines(pieces: list) -> list[list]:
    """Pieces that lie behind each other and make one line."""
    out = []
    for flat in (True, False):
        a, b = (0, 1) if flat else (1, 0)
        ends: dict[int, float] = {}         # how far each line reaches
        rows: list[list] = []
        for p in sorted((p for p in pieces if _lies(p.box) is flat),
                        key=lambda p: (p.stream, p.style, round(p.box[b] + p.box[b + 2], 0), p.box[a])):
            rows.append([p])
        done: list[list] = []
        for row in rows:
            p = row[0]
            for other in reversed(done[-40:]):
                q = other[-1]
                if (q.stream == p.stream and q.style == p.style
                        and abs(q.box[b] - p.box[b]) < 0.35 and abs(q.box[b + 2] - p.box[b + 2]) < 0.35
                        and ends[id(other)] >= p.box[a] - 0.8):
                    other.append(p)
                    ends[id(other)] = max(ends[id(other)], p.box[a + 2])
                    break
            else:
                done.append(row)
                ends[id(row)] = p.box[a + 2]
        out += done
    return out


def _boxes(pieces: list) -> list[list]:
    """Boxes, each with its outline if that is drawn by itself, as most programs for slides do."""
    out: list[list] = []
    for p in pieces:
        q = out[-1][-1] if out else None
        if q and p.order - q.order <= 1 and all(
                abs(a - b) <= 0.6 + max(p.width, q.width) / 2 for a, b in zip(p.full, q.full)):
            out[-1].append(p)
        else:
            out.append([p])
    return out


def _groups(pieces: list) -> list[list]:
    """Neighbouring shapes that touch, such as the parts of a logo or a chart."""
    out: list[list] = []
    box = ()
    for p in pieces:
        last = out[-1] if out else None
        if last and last[-1].stream == p.stream and p.order - last[-1].order <= 1 \
                and last[-1].block is not None and p.kind == "shape" and _touch(box, p.box, 2.0):
            last.append(p)
            box = _around((box, p.box))
            continue
        out.append([p])
        box = p.box
    return out


def _touch(a, b, room=0.0) -> bool:
    return (a[0] - room <= b[2] and b[0] - room <= a[2]
            and a[1] - room <= b[3] and b[1] - room <= a[3])


def _around(boxes) -> tuple:
    a, b, c, d = zip(*boxes)
    return min(a), min(b), max(c), max(d)


def _strips(pieces: list) -> list[list]:
    """Pictures that are stored in strips or tiles."""
    out: list[list] = []
    for p in pieces:
        last = out[-1] if out else None
        if last and p.stream == last[-1].stream and p.order - last[-1].order <= 1:
            a, b = last[-1].box, p.box
            beside = abs(a[1] - b[1]) + abs(a[3] - b[3]) < 1 and min(
                abs(a[2] - b[0]), abs(b[2] - a[0])) < 0.6
            below = abs(a[0] - b[0]) + abs(a[2] - b[2]) < 1 and min(
                abs(a[1] - b[3]), abs(b[1] - a[3])) < 0.6
            if beside or below:
                last.append(p)
                continue
        out.append([p])
    return out


def _items(pieces: list, page: tuple) -> list[Item]:
    by = {k: [p for p in pieces if p.kind == k] for k in NAMES}
    out = [Item("line", g) for g in _joined_lines(by["line"])]
    out += [Item("box", g) for g in _boxes(by["box"])]
    out += [Item("shape", g) for g in _groups(by["shape"])]
    out += [Item("picture", g) for g in _strips(by["picture"])]
    room = (page[2] - page[0]) * (page[3] - page[1])
    kept = []
    for item in out:
        item.pieces.sort(key=lambda p: p.order)
        item.box = _around([p.box for p in item.pieces])
        item.flat = _lies(item.box)
        w, h = item.size
        # The paper itself, and dots that nobody can see.
        if item.kind in ("box", "shape") and w * h > 0.9 * room or max(w, h) < 0.5:
            continue
        kept.append(item)
    kept.sort(key=lambda i: i.order)
    for k, item in enumerate(kept):
        item.number = k
    return kept


class _Drawings:
    """What the scanner has to know of a page to find its pictures, without reading its text."""

    def __init__(self, doc, page: int):
        self.number, self.box, self.ops = page, doc.visible(page), self
        self.within, self.again = {}, set()
        contents = doc.pdf.pages[page].obj.get("/Contents")
        self.parts = [s.objgen[0] for s in contents] if isinstance(contents, pikepdf.Array) else []

    def __contains__(self, _):
        return True

    def get(self, _):
        return True

    def says(self, _) -> bool:
        return True

    def repeat(self, sid: int):
        self.again |= reach(sid, self.within, self.again)

    def data(self, doc, sid: int) -> bytes:
        data = doc.stream_data(sid)
        # Nothing behind the last picture matters, except where the next stream goes on from it.
        return data if sid in self.parts[:-1] else data[:data.rfind(b"Do") + 3]


def pictures_on(doc, page: int) -> list[Piece]:
    """The pictures that a page draws from the file, without those that are part of its text.

    Much quicker than taking the page apart if that was not done yet.
    """
    pt = doc.known_text(page)
    try:
        found = scene(doc, page) if pt else _Scanner(doc, _Drawings(doc, page)).page()
    except (TooMuch, *_BROKEN):
        return []
    return [p for p in found.pieces if p.kind == "picture" and p.outer is not None]


def scene(doc, page: int) -> Scene:
    """What is drawn on a page, in the order in which it is drawn."""
    pt = doc.page_text(page)
    if pt.scene is None:
        try:
            pt.scene = _Scanner(doc, pt).page()
        except (TooMuch, *_BROKEN) as exc:
            pt.scene = Scene(problem=str(exc))
    return pt.scene
