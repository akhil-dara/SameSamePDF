"""Byte-level view of a PDF file.

Everything here keeps source offsets, so that a change can be spliced into the
original bytes instead of re-serialising the document through a library.
"""
from __future__ import annotations

import bisect
import re
import zlib
from collections import Counter
from dataclasses import dataclass, field
from itertools import islice

import numpy as np
import pikepdf
import pikepdf.settings

WS = b"\x00\t\n\x0c\r "
_APART = WS + b"()<>[]{}/%"             # what ends a word
_SKIP = re.compile(rb"(?:[\x00\t\n\x0c\r ]++|%[^\r\n]*+)*+")
_WORD = re.compile(rb"[^\x00\t\n\x0c\r ()<>\[\]{}/%]+")
_NAME = re.compile(rb"/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*")
_LIT = re.compile(rb"\((?:[^()\\]++|\\.)*+\)", re.S)
_HEX = re.compile(rb"<[0-9A-Fa-f\x00\t\n\x0c\r ]*>")
_NUM = re.compile(rb"[+-]*+(?:\d++(?:\.\d*+)?+|\.\d++)(?:-\d*+)?+$")
# All of these in one, for everything but strings with brackets in them and broken files.
_TOKEN = re.compile(
    _SKIP.pattern + rb"(?:(" + _NUM.pattern[:-1] + rb"(?![^\x00\t\n\x0c\r ()<>\[\]{}/%]))|("
    + _WORD.pattern + rb")|(" + _LIT.pattern + rb")|(" + _HEX.pattern + rb")|(" + _NAME.pattern
    + rb")|(<<|>>|[\[\]{}]))", re.S)
_KINDS = (None, "num", "op", "str", "hex", "name")
_REF = re.compile(rb"(\d+)[\x00\t\n\x0c\r ]+(\d+)[\x00\t\n\x0c\r ]+R(?![^\x00\t\n\x0c\r ()<>\[\]{}/%])")
_ANY_OBJ = re.compile(rb"(?<![^\x00\t\n\x0c\r ])(\d{1,10})[ \t]+\d{1,5}[ \t]+obj\b")
MOST_OBJECTS = 8_388_607        # the limit in the PDF standard
MOST_STRUCTURE = 256 << 20      # bytes that the packed objects of a file may unpack to
MOST_STREAM = 256 << 20         # bytes that one stream may unpack to
MOST_SLOW = 4 << 20             # bytes of a file that are unpacked one by one
END = 1054                      # viewers look for the way into a file in this many last bytes
_REFERENCE = re.compile(rb"(?<!\d)(\d+)[\x00\t\n\x0c\r ]+\d+[\x00\t\n\x0c\r ]+R(?![A-Za-z])")
REFERENCE = re.compile(rb"(\d{1,10})[\x00\t\n\x0c\r ]{1,99}\d{1,5}[\x00\t\n\x0c\r ]{1,99}R(?!\w)")
# An index can point into one long run of spaces again and again, so none is followed far.
_OBJ = re.compile(rb"[\x00\t\n\x0c\r ]{0,99}(\d{1,20})[\x00\t\n\x0c\r ]{1,99}(\d{1,20})"
                  rb"[\x00\t\n\x0c\r ]{1,99}obj")


# A few kilobytes can unpack to more than any computer holds. QPDF then reports an error.
pikepdf.settings.set_qpdf_limits(
    flate_max_memory=MOST_STREAM, run_length_max_memory=MOST_STREAM,
    png_max_memory=MOST_STREAM, tiff_max_memory=MOST_STREAM)


class DamagedPdf(Exception):
    """The file's cross-reference data does not match its contents."""


class TooLarge(DamagedPdf):
    """Something that unpacks to far more than its place in a document can explain."""


# --------------------------------------------------------------------- lexing

def skip_ws(data: bytes, pos: int) -> int:
    return _SKIP.match(data, pos).end()


def next_token(data: bytes, pos: int):
    """Return (kind, start, end) for the token at or after pos, or None at the end.

    Kinds: num, name, str, hex, op, and the delimiters [ ] << >> { }.
    """
    if m := _TOKEN.match(data, pos):
        k = m.lastindex
        start, end = m.span(k)
        return _KINDS[k] if k < 6 else m[6].decode(), start, end
    pos = skip_ws(data, pos)
    if pos >= len(data):
        return None
    c = data[pos:pos + 1]
    if c == b"/":
        return "name", pos, _NAME.match(data, pos).end()
    if c == b"(":
        m = _LIT.match(data, pos)
        return "str", pos, m.end() if m else _nested_string(data, pos)
    if c == b"<":
        if data[pos + 1:pos + 2] == b"<":
            return "<<", pos, pos + 2
        m = _HEX.match(data, pos)
        if not m:
            raise DamagedPdf(f"bad hex string at {pos}")
        return "hex", pos, m.end()
    if c == b">" and data[pos + 1:pos + 2] == b">":
        return ">>", pos, pos + 2
    if c in b"[]{}":
        return c.decode(), pos, pos + 1
    m = _WORD.match(data, pos)
    if not m:
        return "op", pos, pos + 1  # stray delimiter; treat it as junk
    return ("num" if _NUM.match(m.group()) else "op"), pos, m.end()


def _nested_string(data: bytes, pos: int) -> int:
    depth, i, n = 0, pos, len(data)
    while i < n:
        c = data[i]
        if c == 0x5C:
            i += 2
            continue
        if c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
            if not depth:
                return i + 1
        i += 1
    raise DamagedPdf(f"unterminated string at {pos}")


def number(raw: bytes) -> float:
    try:
        value = float(raw)
        return value if abs(value) < 1e30 else 0.0      # hundreds of digits mean nothing
    except ValueError:
        m = re.match(rb"([+-]*)(\d*\.?\d*)", raw)
        value = float(m.group(2) or 0) if m.group(2) != b"." else 0.0
        value = value if value < 1e30 else 0.0
        return -value if b"-" in m.group(1) else value


_ESC = {0x6E: 10, 0x72: 13, 0x74: 9, 0x62: 8, 0x66: 12}


def decode_string(raw: bytes) -> bytes:
    """Decode a literal or hex string token, delimiters included."""
    if raw[:1] == b"<":
        digits = raw[1:-1].translate(None, b"\x00\t\n\x0c\r ")
        return bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode())
    body = raw[1:-1]
    if b"\\" not in body and b"\r" not in body:
        return body
    out, i, n = bytearray(), 0, len(body)
    while i < n:
        c = body[i]
        i += 1
        if c == 13:
            out.append(10)
            i += body[i:i + 1] == b"\n"
        elif c != 0x5C:
            out.append(c)
        elif i < n:
            c = body[i]
            i += 1
            if 0x30 <= c <= 0x37:
                v = c - 0x30
                for _ in range(2):
                    if i < n and 0x30 <= body[i] <= 0x37:
                        v = v * 8 + body[i] - 0x30
                        i += 1
                    else:
                        break
                out.append(v & 255)
            elif c == 13:
                i += body[i:i + 1] == b"\n"
            elif c != 10:
                out.append(_ESC.get(c, c))
    return bytes(out)


def _outgrows(stream, most: int) -> bool:
    """Whether a stream unpacks to more than this, found out without keeping any of it."""
    kind = stream.get("/Filter")
    kinds = list(kind) if isinstance(kind, pikepdf.Array) else [kind]
    data = stream.read_raw_bytes() if kinds[0] in ("/FlateDecode", "/Fl") else b""
    if len(data) * 1032 <= most:        # what packs best of all is a thousandth of its size
        return False
    size, layer = 0, zlib.decompressobj()
    try:
        while data and not layer.eof:
            size += len(layer.decompress(data, 1 << 20))
            data = layer.unconsumed_tail
            if size > most + (most >> 3):       # rows of a table have a byte each that goes
                return True
    except zlib.error:
        pass            # QPDF reads as much of a damaged one as there is
    return False


def take(stream, most: int) -> bytes:
    """The unpacked contents of a stream of QPDF, or DamagedPdf if they are out of proportion."""
    if _outgrows(stream, most):
        raise TooLarge("a stream that is far too large")
    try:
        data = stream.read_bytes()
    except pikepdf.PdfError as exc:
        if "limit" in str(exc) or "limit" in str(exc.__cause__):
            raise TooLarge("a stream that is far too large") from exc
        raise
    except UnicodeDecodeError as exc:       # the message quotes a byte of the file
        raise DamagedPdf("a stream that cannot be unpacked") from exc
    if len(data) > most:
        raise TooLarge("a stream that is far too large")
    return data


def encode_string(value: bytes, as_hex: bool = False) -> bytes:
    if as_hex:
        return b"<" + value.hex().upper().encode() + b">"
    out = bytearray(b"(")
    for c in value:
        if c in b"()\\":
            out += b"\\" + bytes([c])
        elif c == 13:
            out += b"\\r"
        elif c == 10:
            out += b"\\n"
        else:
            out.append(c)
    return bytes(out + b")")


# -------------------------------------------------------------------- objects

@dataclass
class Node:
    kind: str  # num name str hex op ref array dict
    start: int
    end: int
    value: object = None

    def get(self, key: bytes):
        """Last value of a dictionary key, which is what readers use."""
        found = None
        for k, v in self.value:
            if k.value == key:
                found = v
        return found


def parse_value(data: bytes, pos: int) -> Node:
    tok = next_token(data, pos)
    if tok is None:
        raise DamagedPdf("unexpected end of data")
    kind, s, e = tok
    if kind == "num":
        m = _REF.match(data, s)
        if m:
            return Node("ref", s, m.end(), int(m.group(1)))
        return Node("num", s, e, number(data[s:e]))
    if kind == "name":
        return Node("name", s, e, data[s:e])
    if kind in ("str", "hex", "op"):
        return Node(kind, s, e, data[s:e])
    if kind == "[":
        items = []
        while True:
            t = next_token(data, e)
            if t is None:
                raise DamagedPdf("unterminated array")
            if t[0] == "]":
                return Node("array", s, t[2], items)
            node = parse_value(data, t[1])
            items.append(node)
            e = node.end
    if kind == "<<":
        items = []
        while True:
            t = next_token(data, e)
            if t is None:
                raise DamagedPdf("unterminated dictionary")
            if t[0] == ">>":
                return Node("dict", s, t[2], items)
            if t[0] != "name":
                raise DamagedPdf(f"bad dictionary key at {t[1]}")
            key = Node("name", t[1], t[2], data[t[1]:t[2]])
            val = parse_value(data, t[2])
            items.append((key, val))
            e = val.end
    raise DamagedPdf(f"unexpected {kind!r} at {s}")


def patch_dict(raw: bytes, changes: dict[bytes, bytes | None]) -> bytes:
    """Set or remove (None) top-level keys; every other byte is kept as it is."""
    node = parse_value(raw, 0)
    if node.kind != "dict":
        raise DamagedPdf("expected a dictionary")
    edits, todo = [], dict(changes)
    for k, v in node.value:
        if k.value in changes:
            new = changes[k.value]
            todo.pop(k.value, None)
            if new is None:
                edits.append((k.start, v.end, b""))
            else:
                glue = b" " if k.end == v.start and new[:1] not in b"/(<[" else b""
                edits.append((v.start, v.end, glue + new))
    extra = b"".join(k + (b"" if v[:1] in b"/(<[" else b" ") + v
                     for k, v in todo.items() if v is not None)
    if extra:
        edits.append((node.end - 2, node.end - 2, extra))
    return splice(raw, edits)


def splice(data: bytes, edits, words: bool = False) -> bytes:
    """data with these parts replaced, given as (start, end, new bytes).

    words: each part is made of whole words, as in the content of a page. "cm/Im1 Do" needs no
    space, but "cm" and a "q" in place of the picture would be read as one word.
    """
    out, pos = [], 0
    for s, e, new in sorted(edits, key=lambda x: (x[0], x[1])):
        if s < pos:
            raise ValueError("overlapping edits")
        if words and s == e and not new:
            continue
        out += (data[pos:s], new)
        pos = e
    out.append(data[pos:])
    if words:
        out = [part for part in out if part]
        for k in range(len(out) - 1, 0, -1):
            if out[k - 1][-1] not in _APART and out[k][0] not in _APART:
                out.insert(k, b" ")
    return b"".join(out)


@dataclass
class RawObject:
    """An indirect object's body: its value and, for streams, the data too."""
    body: bytes
    node: Node
    stream: tuple[int, int] | None = None  # span of the data inside body


# ----------------------------------------------------------------- xref tables

@dataclass
class Section:
    kind: str           # "table" or "stream"
    start: int
    end: int
    trailer: Node       # dictionary, offsets into the file
    # table: [(num, digits position, offset, gen, in use)]
    # stream: [(num, [fields])]
    rows: list = field(default_factory=list)
    trailer_kw: int = 0
    widths: list = field(default_factory=list)
    num: int = 0
    gen: int = 0
    data: tuple = (0, 0)
    content: bytes = b""


def _all_up(data: bytes, columns: int) -> bool:
    """Whether every row is packed the way nearly all programs do it."""
    return (np.frombuffer(data, np.uint8)[::columns + 1] == 2).all()


def _predict_decode(data: bytes, columns: int) -> bytes:
    step = columns + 1
    if not 0 < columns <= len(data):
        raise DamagedPdf("bad row length in packed data")
    rows = np.frombuffer(data, np.uint8, len(data) // step * step).reshape(-1, step)
    if (rows[:, 0] == 2).all():
        return np.cumsum(rows[:, 1:], axis=0, dtype=np.uint8).tobytes()
    out, prev = bytearray(), bytes(columns)
    for i in range(0, len(data) - columns, step):
        ft, row = data[i], bytearray(data[i + 1:i + step])
        for x in range(columns):
            a = row[x - 1] if x else 0
            b = prev[x]
            c = prev[x - 1] if x else 0
            if ft == 1:
                p = a
            elif ft == 2:
                p = b
            elif ft == 3:
                p = (a + b) // 2
            elif ft == 4:
                q = a + b - c
                pa, pb, pc = abs(q - a), abs(q - b), abs(q - c)
                p = a if pa <= pb and pa <= pc else b if pb <= pc else c
            else:
                p = 0
            row[x] = (row[x] + p) & 255
        out += row
        prev = bytes(row)
    return bytes(out)


def _predict_encode(data: bytes, columns: int) -> bytes:
    out, prev = bytearray(), bytes(columns)
    for i in range(0, len(data), columns):
        row = data[i:i + columns]
        out.append(2)
        out += bytes((a - b) & 255 for a, b in zip(row, prev))
        prev = row
    return bytes(out)


def inflate(data: bytes, most: int = MOST_STRUCTURE) -> bytes:
    d = zlib.decompressobj()
    try:
        out = d.decompress(data, max(most, 1))
        if d.unconsumed_tail:
            raise DamagedPdf("packed data that is far too large")
        return out + d.flush()
    except zlib.error as exc:
        raise DamagedPdf(f"bad compressed data: {exc}") from exc


class RawFile:
    def __init__(self, data: bytes):
        self.data = data
        self.sections: list[Section] = []
        self._parts: list[list[Section]] = []       # those that were written together
        # num -> ("n", offset, gen) or ("c", container, index)
        self.entries: dict[int, tuple] = {}
        self.missing: set[int] = set()      # in the index, but not in the file; nothing uses them
        self._objstm: dict[int, tuple[bytes, list]] = {}
        self._spans: dict[int, dict] = {}
        self._starts: list[int] = []        # of the objects, once they are known
        self._homes: list | None = None     # (where it starts, number) of each object, in order
        self._room = MOST_STRUCTURE         # what else packed objects may unpack to
        self._slow = MOST_SLOW
        self._most = len(data) + 100_000    # objects that a file of this size can hold
        self._listed = 0                    # objects that object streams say they hold
        try:
            self._load()
        except DamagedPdf:
            raise
        except (ValueError, IndexError, AttributeError, TypeError, RecursionError) as exc:
            raise DamagedPdf(str(exc)) from exc

    @property
    def version(self) -> str:
        """The PDF version in the first line, or nothing if that is not a usual one."""
        m = re.match(rb"%PDF-(\d\.\d)(?![\d.])", self.data)
        return m[1].decode() if m else ""

    def older_states(self) -> int:
        """How many times a later part of the file replaced or removed what an earlier one has.

        A second part alone says nothing: a file made for fast web view has two that belong
        together, and Word ends each file with an empty one.
        """
        known, times = {}, 0
        for part in reversed(self._parts):
            mine = {}
            for s in reversed(part):        # what the table leaves open, the stream beside it says
                mine.update((n, e) for n, e in self._rows(s) if e or n not in mine)
            times += any(n in known and known[n] != e for n, e in mine.items())
            for n, e in mine.items():
                if e:
                    known[n] = e
                else:
                    known.pop(n, None)
        return times

    # -- loading

    def _load(self):
        if not self.data.startswith(b"%PDF-"):
            raise DamagedPdf("the file does not start with a PDF header")
        i = self.data.rfind(b"startxref", max(0, len(self.data) - END))
        m = re.compile(rb"startxref\s+(\d+)").match(self.data, i) if i >= 0 else None
        if not m:
            raise DamagedPdf("no startxref")
        queue, seen, free, listed = [int(m.group(1))], set(), set(), 0
        while queue:
            pos = queue.pop(0)
            if pos in seen:
                continue
            seen.add(pos)
            sec = self._section(pos)
            self.sections.append(sec)
            listed += len(sec.rows)
            if listed > self._most:
                raise DamagedPdf("the file lists more objects than it can hold")
            group = [sec]
            hybrid = sec.trailer.get(b"/XRefStm") if sec.kind == "table" else None
            if hybrid and int(hybrid.value) not in seen:
                seen.add(int(hybrid.value))
                group.append(self._section(int(hybrid.value)))
                self.sections.append(group[1])
            self._parts.append(group)
            new_free = set()
            for s in group:
                for num, entry in self._rows(s):
                    if num > MOST_OBJECTS:
                        raise DamagedPdf(f"no file can have an object {num}")
                    if num in self.entries or num in free:
                        continue
                    if entry is None:
                        new_free.add(num)
                    else:
                        self.entries[num] = entry
            free.update(n for n in new_free if n not in self.entries)
            prev = sec.trailer.get(b"/Prev")
            if prev:
                queue.append(int(prev.value))
        wrong = set()
        for num, e in self.entries.items():
            if e[0] == "n":
                m = _OBJ.match(self.data, e[1])
                if not m or int(m.group(1)) != num:
                    wrong.add(num)
        if wrong:
            if self._needed(wrong | self._unlisted(free)):
                raise DamagedPdf(f"object {min(wrong)} is not where the file says it is")
            # Nothing uses these, so nobody misses them. The index keeps its odd entries.
            self.missing = wrong
            self.entries = {n: e for n, e in self.entries.items() if n not in wrong}
        self._starts = sorted(e[1] for e in self.entries.values() if e[0] == "n")

    def _unlisted(self, free: set) -> set:
        """Objects that are in the file but not in its index, as if the index had slipped."""
        return {int(m[1]) for m in _ANY_OBJ.finditer(self.data)} - set(self.entries) - free

    def _needed(self, nums: set) -> bool:
        """Whether anything in the file refers to one of these objects or is stored in it."""
        homes = {e[1] for e in self.entries.values() if e[0] == "c"}
        if nums & homes:
            return True
        return any(int(m[1]) in nums
                   for part in (self.data, *(self.container(h)[0] for h in homes))
                   for m in _REFERENCE.finditer(part))

    @staticmethod
    def _rows(sec: Section):
        if sec.kind == "table":
            for num, _, off, gen, used in sec.rows:
                yield num, ("n", off, gen) if used and off else None
        else:
            for num, (t, a, b) in sec.rows:
                yield num, ("n", a, b) if t == 1 and a else ("c", a, b) if t == 2 else None

    def _section(self, pos: int) -> Section:
        d = self.data
        start = skip_ws(d, pos)
        if d[start:start + 4] == b"xref":
            rows, p = [], start + 4
            head = re.compile(rb"[\x00\t\n\x0c\r ]*(\d+)[ \t]+(\d+)[ \t]*[\r\n]*")
            row = re.compile(rb"[\x00\t\n\x0c\r ]*(\d{10})[ ](\d{5})[ ]([nf])")
            while True:
                q = skip_ws(d, p)
                if d[q:q + 7] == b"trailer":
                    node = parse_value(d, q + 7)
                    return Section("table", start, node.end, node, rows, trailer_kw=q)
                m = head.match(d, p)
                if not m:
                    raise DamagedPdf("bad xref table")
                p = m.end()
                for i in range(int(m.group(2))):
                    r = row.match(d, p)
                    if not r:
                        raise DamagedPdf("bad xref row")
                    rows.append((int(m.group(1)) + i, r.start(1), int(r.group(1)),
                                 int(r.group(2)), r.group(3) == b"n"))
                    p = r.end()
        m = _OBJ.match(d, start)
        if not m:
            raise DamagedPdf(f"no cross-reference data at {pos}")
        node = parse_value(d, m.end())
        length = node.get(b"/Length")
        if length is None or length.kind != "num":
            raise DamagedPdf("bad xref stream")
        s = _stream_start(d, node.end)
        e = s + int(length.value)
        content = self._decode(node, d[s:e])
        w = [int(x.value) for x in node.get(b"/W").value]
        idx = node.get(b"/Index")
        idx = [int(x.value) for x in idx.value] if idx else [0, int(node.get(b"/Size").value)]
        counts, total = idx[1::2], sum(idx[1::2])
        if (len(w) != 3 or min(w) < 0 or max(w) > 8 or not sum(w) or min(idx, default=0) < 0
                or min(counts, default=0) < 0 or total > min(self._most, MOST_OBJECTS)
                or len(content) < total * sum(w)):
            raise DamagedPdf("short xref stream")
        nums = [n for first, count in zip(idx[::2], counts) for n in range(first, first + count)]
        table = np.frombuffer(content, np.uint8, len(nums) * sum(w)).reshape(-1, sum(w))
        fields, p = [], 0
        for width in w:
            value = np.zeros(len(nums), np.int64)
            for column in table[:, p:p + width].T:
                value = value * 256 + column
            fields.append(value.tolist())
            p += width
        if not w[0]:
            fields[0] = [1] * len(nums)
        rows = [(n, [t, a, b]) for n, t, a, b in zip(nums, *fields)]
        end = d.index(b"endobj", e) + 6
        return Section("stream", start, end, node, rows, widths=w, num=int(m.group(1)),
                       gen=int(m.group(2)), data=(s, e), content=content)

    def _decode(self, node: Node, data: bytes) -> bytes:
        f = node.get(b"/Filter")
        if f and f.kind == "array":
            f = f.value[0] if len(f.value) == 1 else f
        if f is None:
            return data
        if f.value not in (b"/FlateDecode", b"/Fl"):
            raise DamagedPdf("unsupported filter in file structure")
        data = inflate(data, self._room)
        self._room -= len(data)
        parms = node.get(b"/DecodeParms")
        if parms and parms.kind == "array":
            parms = parms.value[0]
        if parms and parms.kind == "dict" and parms.get(b"/Predictor"):
            if parms.get(b"/Predictor").value >= 10:
                columns = int(parms.get(b"/Columns").value)
                if columns > 0 and not _all_up(data, columns):
                    self._slow -= len(data)
                    if self._slow < 0:
                        raise DamagedPdf("too much packed data")
                data = _predict_decode(data, columns)
        return data

    # -- reading objects

    @property
    def newest(self) -> Section:
        return self.sections[0]

    @property
    def size(self) -> int:
        """First object number that no section uses."""
        declared = (int(s.trailer.get(b"/Size").value) for s in self.sections
                       if s.trailer.get(b"/Size"))
        return max([*declared, *(n + 1 for n in (*self.entries, *self.missing))])

    def span(self, num: int) -> tuple[int, int, int, int]:
        """(object start, body start, body end, object end) of an uncompressed object."""
        off = self.entries[num][1]
        m = _OBJ.match(self.data, off)
        obj = self._parse(self.data, m.end())
        start = m.start(1)
        body_end = m.end() + len(obj.body)
        e = skip_ws(self.data, body_end)
        end = e + 6 if self.data[e:e + 6] == b"endobj" else body_end
        return start, m.end(), body_end, end

    def object(self, num: int) -> RawObject:
        e = self.entries.get(num)
        if e is None:
            raise DamagedPdf(f"object {num} does not exist")
        try:
            if e[0] == "n":
                return self._parse(self.data, _OBJ.match(self.data, e[1]).end())
            body = self.packed(num)
            return RawObject(body, parse_value(body, 0))
        except RecursionError as exc:       # nested without end, or a length that is its own
            raise DamagedPdf(f"object {num} cannot be read") from exc

    def packed(self, num: int) -> bytes:
        """Bytes of an object that is stored inside an object stream."""
        home = self.entries[num][1]
        content, table = self.container(home)
        if home not in self._spans:
            self._spans[home] = {n: (s, t) for n, s, t in table}
        if num not in self._spans[home]:
            raise DamagedPdf(f"object {num} is missing from its object stream")
        s, t = self._spans[home][num]
        return content[s:t]

    def mentions(self, wanted: set) -> Counter:
        """How often the file refers to some objects.

        What an older state of the file left behind does not count, and neither do bytes in the
        data of a stream that happen to look like that.
        """
        out = Counter(num for m in REFERENCE.finditer(self.data)
                      if (num := int(m[1])) in wanted and self._in_use(m.start()))
        for home in {e[1] for e in self.entries.values() if e[0] == "c"}:
            content, table = self.container(home)
            found = [m for m in REFERENCE.finditer(content) if int(m[1]) in wanted]
            if found:
                mine = sorted((s, t) for n, s, t in table if self.entries.get(n, ())[:2] == ("c", home))
                for m in found:
                    k = bisect.bisect_right(mine, (m.start(), len(content))) - 1
                    out[int(m[1])] += k >= 0 and m.start() < mine[k][1]
        for s in self.sections:
            out.update(num for m in REFERENCE.finditer(self.data, s.trailer.start, s.trailer.end)
                       if (num := int(m[1])) in wanted)
        return out

    def _in_use(self, at: int) -> bool:
        """Whether something in the file belongs to an object of its newest state."""
        if self._homes is None:
            self._homes = sorted((e[1], n) for n, e in self.entries.items() if e[0] == "n")
        k = bisect.bisect_right(self._homes, (at, MOST_OBJECTS)) - 1
        if k < 0:
            return False
        start, num = self._homes[k]
        try:
            obj = self.object(num)
        except DamagedPdf:
            return True         # it cannot be told
        at -= _OBJ.match(self.data, start).end()
        return at < (obj.stream[0] if obj.stream else len(obj.body))

    def container(self, num: int):
        """Decoded object stream and its [(num, start, end)] table."""
        if num not in self._objstm:
            obj = self.object(num)
            content = self._decode(obj.node, obj.body[slice(*obj.stream)])
            first = int(obj.node.get(b"/First").value)
            head = [int(m[0]) for m in islice(re.finditer(
                rb"\d+", re.sub(rb"%[^\r\n]*", b"", content[:first])), 2 * self._most + 1)]
            self._listed += len(head) // 2
            if self._listed > self._most:
                raise DamagedPdf("the file lists more objects than it can hold")
            nums, offs = head[::2], [first + o for o in head[1::2]]
            ends = [*sorted(offs), len(content)]
            table = [(n, o, ends[bisect.bisect_left(ends, o) + 1]) for n, o in zip(nums, offs)]
            self._objstm[num] = content, table
        return self._objstm[num]

    def _parse(self, d: bytes, pos: int) -> RawObject:
        node = parse_value(d, pos)
        k = skip_ws(d, node.end)
        if node.kind != "dict" or d[k:k + 6] != b"stream":
            return _rebase(d, pos, node.end, node, None)
        s = _stream_start(d, node.end)
        length = node.get(b"/Length")
        n = -1
        if length is not None and length.kind == "num":
            n = int(length.value)
        elif length is not None and length.kind == "ref":
            n = int(self.object(length.value).node.value)
        tail = re.compile(rb"[\x00\t\n\x0c\r ]*endstream").match(d, s + n) if n >= 0 else None
        if not tail:        # a wrong length: the data ends where the file says "endstream"
            # It can never reach into the object after it.
            k = bisect.bisect_right(self._starts, s) if d is self.data else len(self._starts)
            e = d.find(b"endstream", s, self._starts[k] if k < len(self._starts) else len(d))
            if e < 0:
                raise DamagedPdf("a stream has no end")
            n = len(d[s:e].removesuffix(b"\n").removesuffix(b"\r"))
            return _rebase(d, pos, e + 9, node, (s, s + n))
        if d is self.data:
            k = bisect.bisect_right(self._starts, s)
            if k < len(self._starts) and self._starts[k] < s + n:
                raise DamagedPdf("a stream that runs into the object after it")
        return _rebase(d, pos, tail.end(), node, (s, s + n))


def _rebase(d, pos, end, node, stream) -> RawObject:
    body = d[pos:end]
    return RawObject(body, parse_value(body, 0),
                     (stream[0] - pos, stream[1] - pos) if stream else None)


def _stream_start(d: bytes, pos: int) -> int:
    k = skip_ws(d, pos)
    if d[k:k + 6] != b"stream":
        raise DamagedPdf("expected a stream")
    k += 6
    if d[k:k + 2] == b"\r\n":
        return k + 2
    return k + 1 if d[k:k + 1] in (b"\n", b"\r") else k


# -------------------------------------------------------------------- writing

VERSION = 5, 8          # where the first line of a file, %PDF-1.7, has it


@dataclass(frozen=True)
class Changes:
    """Edits to a file: replaced or new object bodies, trailer keys and the PDF version."""
    objects: dict = field(default_factory=dict)   # num -> body bytes
    trailer: dict = field(default_factory=dict)   # key -> bytes
    version: str = ""       # what the first line of the file says instead, such as 1.7

    def __bool__(self):
        return bool(self.objects or self.trailer or self.version)

    def with_(self, objects=None, trailer=None, version: str | None = None) -> Changes:
        return Changes({**self.objects, **(objects or {})}, {**self.trailer, **(trailer or {})},
                       self.version if version is None else version)


def _wrap(num: int, gen: int, body: bytes) -> bytes:
    lead = b"" if body[:1] in b"\r\n" else b"\n"
    return b"%d %d obj" % (num, gen) + lead + body + b"\nendobj\n"


def write_incremental(raw: RawFile, ch: Changes) -> bytes:
    """Append the changes as a new revision. The original bytes stay a prefix.

    Only another version in the first line would change one of them. It is as long as the old one.
    """
    if not ch:
        return raw.data
    out = bytearray(raw.data)
    if ch.version:
        out[slice(*VERSION)] = ch.version.encode()
    if out[-1:] not in (b"\n", b"\r"):
        out += b"\n"
    rows = {}
    for num, body in sorted(ch.objects.items()):
        e = raw.entries.get(num)
        gen = e[2] if e and e[0] == "n" else 0
        rows[num] = (len(out), gen)
        out += _wrap(num, gen, body)
    newest = raw.newest
    size = max([raw.size, *(n + 1 for n in rows)])
    start = len(out)
    trailer = raw.data[newest.trailer.start:newest.trailer.end]
    keys = {**ch.trailer, b"/Prev": b"%d" % newest.start}
    if newest.kind == "table":
        out += b"xref\n"
        if not rows:
            out += b"0 0\n"
        for first, group in _runs(sorted(rows)):
            out += b"%d %d\n" % (first, len(group))
            for n in group:
                out += b"%010d %05d n\r\n" % rows[n]
        out += b"trailer\n" + patch_dict(
            trailer, {**keys, b"/XRefStm": None, b"/Size": b"%d" % size})
    else:
        num, size = size, size + 1
        rows[num] = (start, 0)
        table = b"".join(b"\x01" + rows[n][0].to_bytes(5, "big") + rows[n][1].to_bytes(2, "big")
                         for n in sorted(rows))
        data = zlib.compress(table)
        index = b" ".join(b"%d %d" % (f, len(g)) for f, g in _runs(sorted(rows)))
        d = patch_dict(trailer, {
            **keys, b"/Size": b"%d" % size, b"/W": b"[1 5 2]", b"/Index": b"[" + index + b"]",
            b"/Filter": b"/FlateDecode", b"/DecodeParms": None, b"/Length": b"%d" % len(data)})
        out += b"%d 0 obj\n" % num + d + b"\nstream\n" + data + b"\nendstream\nendobj"
    out += b"\nstartxref\n%d\n%%%%EOF\n" % start
    return bytes(out)


def _runs(nums):
    group = []
    for n in nums:
        if group and n != group[-1] + 1:
            yield group[0], group
            group = []
        group.append(n)
    if group:
        yield group[0], group


def write_in_place(raw: RawFile, ch: Changes) -> bytes:
    """Write the changes at the objects' original positions.

    Object numbers, object order, cross-reference style and all unchanged
    objects stay as they were; only offsets that have to move are updated.
    """
    if not ch:
        return raw.data
    fixed, fresh, packed = [], {}, {}
    if ch.version:
        fixed.append((*VERSION, ch.version.encode()))
    for num, body in ch.objects.items():
        e = raw.entries.get(num)
        if e is None:
            fresh[num] = body
        elif e[0] == "c":
            packed.setdefault(e[1], {})[num] = body
        else:
            _, s, t, _ = raw.span(num)
            fixed.append((s, t, _leading_space(raw.data, s, body) + body))
    for cnum, bodies in packed.items():
        _, s, t, _ = raw.span(cnum)
        body, length = _repack(raw, cnum, bodies)
        fixed.append((s, t, body))
        for num, size in length.items():        # it can be stored apart from the container
            if raw.entries[num][0] != "n":
                raise DamagedPdf("the length of a container of objects is in a container itself")
            _, s, t, _ = raw.span(num)
            fixed.append((s, t, _leading_space(raw.data, s, size) + size))

    newest = raw.newest
    insert, fresh_pos = b"", {}
    for num in sorted(fresh):
        fresh_pos[num] = len(insert)
        insert += _wrap(num, 0, fresh[num])
    if insert:
        fixed.append((newest.start, newest.start, insert))

    starts = {s.start for s in raw.sections}
    pointers = [(m.start(1), m.end(1), int(m.group(1)))
                for m in re.finditer(rb"startxref\s+(\d+)", raw.data)
                if skip_ws(raw.data, int(m.group(1))) in starts]

    sizes = {id(s): s.end - s.start for s in raw.sections}
    ptr_len = {p[0]: p[1] - p[0] for p in pointers}
    for attempt in range(40):
        deltas = sorted([(t, len(b) - (t - s)) for s, t, b in fixed]
                        + [(s.end, sizes[id(s)] - (s.end - s.start)) for s in raw.sections]
                        + [(p[1], ptr_len[p[0]] - (p[1] - p[0])) for p in pointers])

        moved = _fast_map(deltas)
        base = moved(newest.start) - len(insert)
        new_rows = {n: base + p for n, p in fresh_pos.items()}
        sect = {id(s): _section_bytes(raw, s, moved, new_rows if s is newest else {},
                                      ch.trailer if s is newest else {}) for s in raw.sections}
        if attempt > 5:  # compressed sizes can oscillate; settle by padding
            for k, v in sect.items():
                if len(v) < sizes[k] and v.endswith(b"endobj"):
                    sect[k] = v[:-6] + b"\n" * (sizes[k] - len(v)) + v[-6:]
        ptrs = {p[0]: b"%d" % moved(skip_ws(raw.data, p[2])) for p in pointers}
        now = {k: len(v) for k, v in sect.items()}, {k: len(v) for k, v in ptrs.items()}
        if now == (sizes, ptr_len):
            break
        sizes, ptr_len = now
    else:
        raise DamagedPdf("could not settle file offsets")
    edits = fixed + [(s.start, s.end, sect[id(s)]) for s in raw.sections]
    edits += [(p[0], p[1], ptrs[p[0]]) for p in pointers]
    out = splice(raw.data, edits)
    if out != raw.data and len(out) == len(raw.data) and b"/Linearized" in raw.data[:2048]:
        # Fast-web-view files hold page positions that are only valid while the stated
        # length is right. They are stale now, so the length must not match by chance.
        out += b"\n"
    return out


def _leading_space(data: bytes, at: int, body: bytes) -> bytes:
    """The space the file had between "obj" and the value, unless body brings its own."""
    if body[:1] in WS:
        return b""
    return data[at:skip_ws(data, at)] if data[at:at + 1] in WS else b" "


def _fast_map(deltas):
    ends, total, acc = [], [], 0
    for end, d in deltas:
        acc += d
        ends.append(end)
        total.append(acc)

    def moved(off):
        i = bisect.bisect_right(ends, off)
        return off + (total[i - 1] if i else 0)
    return moved


def _repack(raw: RawFile, cnum: int, bodies: dict) -> tuple[bytes, dict]:
    content, table = raw.container(cnum)
    head, parts, pos = [], [], 0
    for n, s, e in table:
        body = content[s:e] if n not in bodies else bodies[n].strip(WS) + b"\n"
        head.append(b"%d %d" % (n, pos))
        parts.append(body)
        pos += len(body)
    header = b" ".join(head) + b"\n"
    data = header + b"".join(parts)
    obj = raw.object(cnum)
    return replace_stream(obj, data, {b"/First": b"%d" % len(header)})


def _idle(parms: Node) -> bool:
    """Whether these decoding settings change nothing, so that they can stay as they are."""
    if parms.kind == "array":
        return all(_idle(p) for p in parms.value)
    if parms.kind == "dict":
        predictor = parms.get(b"/Predictor")
        return predictor is None or predictor.value == 1
    return parms.kind == "op"       # null


def _stream_body(obj: RawObject, decoded: bytes, extra=None):
    """New stream body with the same dictionary, and the encoded length."""
    f = obj.node.get(b"/Filter")
    plain = f is None
    data = decoded if plain else zlib.compress(decoded, 9)
    changes = dict(extra or {})
    single = f is not None and (f.value == b"/FlateDecode" or (
        f.kind == "array" and [x.value for x in f.value] == [b"/FlateDecode"]))
    if not plain and not single:
        changes[b"/Filter"] = b"/FlateDecode"
    parms = obj.node.get(b"/DecodeParms")
    if parms is not None and not (single and _idle(parms)):
        changes[b"/DecodeParms"] = None
    length = obj.node.get(b"/Length")
    if length is None or length.kind != "ref":
        changes[b"/Length"] = b"%d" % len(data)
    d = obj.body[:obj.node.end]
    s, e = obj.stream
    return patch_dict(d, changes) + obj.body[obj.node.end:s] + data + obj.body[e:], len(data)


def replace_stream(obj: RawObject, decoded: bytes, extra=None) -> tuple[bytes, dict]:
    """Return the new body, and any separate /Length object that has to change."""
    body, n = _stream_body(obj, decoded, extra)
    length = obj.node.get(b"/Length")
    return body, ({length.value: b"%d" % n} if length is not None and length.kind == "ref" else {})


def _section_bytes(raw, sec: Section, moved, new_rows: dict, trailer: dict) -> bytes:
    d = raw.data
    keys = dict(trailer)
    for k in (b"/Prev", b"/XRefStm"):
        v = sec.trailer.get(k)
        if v:
            keys[k] = b"%d" % moved(skip_ws(d, int(v.value)))
    if new_rows:
        keys[b"/Size"] = b"%d" % (max(new_rows) + 1)
    tdict = d[sec.trailer.start:sec.trailer.end]
    if sec.kind == "table":
        edits = [(p, p + 10, b"%010d" % moved(off)) for _, p, off, _, used in sec.rows
                 if used and off]
        if new_rows:
            extra = b""
            for first, group in _runs(sorted(new_rows)):
                extra += b"%d %d\n" % (first, len(group))
                extra += b"".join(b"%010d 00000 n\r\n" % new_rows[n] for n in group)
            edits.append((sec.trailer_kw, sec.trailer_kw, extra))
        edits.append((sec.trailer.start, sec.trailer.end, patch_dict(tdict, keys)))
        return splice(d[sec.start:sec.end],
                      [(s - sec.start, e - sec.start, b) for s, e, b in edits])

    rows = [(n, [t, moved(a) if t == 1 else a, b]) for n, (t, a, b) in sec.rows]
    rows += [(n, [1, o, 0]) for n, o in sorted(new_rows.items())]
    w = list(sec.widths)
    need = (max((r[1][1] for r in rows), default=0).bit_length() + 7) // 8
    if need > w[1]:
        w[1] = need
        keys[b"/W"] = b"[" + b" ".join(b"%d" % x for x in w) + b"]"
    if new_rows:
        idx = sec.trailer.get(b"/Index")
        idx = d[idx.start + 1:idx.end - 1] if idx else b"0 " + b"%d" % len(sec.rows)
        for first, group in _runs(sorted(new_rows)):
            idx += b" %d %d" % (first, len(group))
        keys[b"/Index"] = b"[" + idx.strip() + b"]"
    table = b"".join(v.to_bytes(x, "big") if x else b"" for _, r in rows for v, x in zip(r, w))
    if table == sec.content and patch_dict(tdict, keys) == tdict:
        return d[sec.start:sec.end]
    if sec.trailer.get(b"/Filter") is None:
        data = table
    else:
        if sec.trailer.get(b"/DecodeParms"):
            table = _predict_encode(table, sum(w))
            if w != sec.widths:
                keys[b"/DecodeParms"] = b"<</Columns %d/Predictor 12>>" % sum(w)
        data = zlib.compress(table, 9)
    keys[b"/Length"] = b"%d" % len(data)
    s, e = sec.data
    return (d[sec.start:sec.trailer.start] + patch_dict(tdict, keys)
            + d[sec.trailer.end:s] + data + d[e:sec.end])
