"""Fonts as the page uses them: codes, widths, text and available glyphs."""
from __future__ import annotations

import copy
import hashlib
import io
import logging
import os
import re
import struct
import threading
from dataclasses import dataclass, replace
from functools import cache, cached_property, lru_cache
from pathlib import Path

import numpy as np
import pikepdf
from fontTools import agl
from fontTools.cffLib import CFFFontSet
from fontTools.encodings.MacRoman import MacRoman
from fontTools.encodings.StandardEncoding import StandardEncoding
from fontTools.misc.psCharStrings import T2WidthExtractor
from fontTools.pens.basePen import BasePen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables._g_l_y_f import Glyph

from . import render
from .rawpdf import DamagedPdf, decode_string, next_token, take

# What it remarks on the tables of a font would only fill the command line.
logging.getLogger("fontTools").setLevel(logging.ERROR)

# No real font comes near these. A small file can ask for far more than the computer has.
MOST_CODES = 1_000_000      # in one character map
MOST_CMAP = 4 << 20         # bytes
MOST_FONT = 128 << 20
MOST_KEPT = 6_000_000       # codes in all the character maps and width lists of a file
MOST_TEXT = 128             # bytes that one code stands for; the longest ligatures take 36
MOST_RANGES = 100           # that say how long a code is
MOST_POINTS = 20_000        # of a letter that is put together from others


class FontsFull(DamagedPdf):
    """The fonts of a file have more codes than can be kept."""


class Shared:
    """What the fonts of a file have in common, and what may still be kept for all of them."""

    def __init__(self):
        self.maps: dict = {}
        self.widths: dict = {}
        self.left = MOST_KEPT

    def keep(self, kept: dict, obj, make, size):
        """The same object again if another font uses it too."""
        key = obj.objgen if obj.is_indirect else None
        if key in kept:
            return kept[key]
        if self.left < 0:
            raise FontsFull("The fonts in this file have too many letters.")
        made = make()
        self.left -= size(made)
        if key:
            kept[key] = made
        return made


def _winansi():
    names = [".notdef"] * 256
    rev = {}
    for name, u in agl.AGL2UV.items():
        if u not in rev or len(name) < len(rev[u]):
            rev[u] = name
    rev.update({0x20: "space", 0x2D: "hyphen", 0xB7: "periodcentered", 0xAF: "macron",
                0x7C: "bar", 0xB5: "mu"})
    for i in range(32, 256):
        ch = bytes([i]).decode("cp1252", "ignore")
        if ch:
            names[i] = rev.get(ord(ch), ".notdef")
        elif i > 127:
            names[i] = "bullet"
    names[0xA0], names[0xAD] = "space", "hyphen"
    return names


WINANSI = _winansi()
ENCODINGS = {"/WinAnsiEncoding": WINANSI, "/MacRomanEncoding": list(MacRoman),
             "/StandardEncoding": list(StandardEncoding)}
STANDARD14 = {"Helvetica": "arial", "Times": "times", "Courier": "cour"}
MISSING = "\ufffd"


def _own_table(low: str, high: str) -> list[str]:
    """Glyph names by code, from the characters at 0x20 and up and at 0xA0 and up."""
    text = low.ljust(128, MISSING) + high.ljust(96, MISSING)
    return [".notdef"] * 32 + [".notdef" if c == MISSING else f"uni{ord(c):04X}" for c in text]


# Two standard fonts come without letters and have a code table of their own.
SYMBOL = _own_table(
    " !∀#∃%&∋()∗+,−./0123456789:;<=>?≅ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ[∴]⊥_\uf8e5"
    "αβχδεφγηιϕκλμνοπθρστυϖωξψζ{|}∼",
    "€ϒ′≤⁄∞ƒ♣♦♥♠↔←↑→↓°±″≥×∝∂•÷≠≡≈…\uf8e6\uf8e7↵ℵℑℜ℘⊗⊕∅∩∪⊃⊇⊄⊂⊆∈∉∠∇®©™∏√⋅¬∧∨⇔⇐⇑⇒⇓"
    "◊\u2329®©™∑\uf8eb\uf8ec\uf8ed\uf8ee\uf8ef\uf8f0\uf8f1\uf8f2\uf8f3\uf8f4"
    "\ufffd\u232a∫⌠\uf8f5⌡\uf8f6\uf8f7\uf8f8\uf8f9\uf8fa\uf8fb\uf8fc\uf8fd\uf8fe")
ZAPF = _own_table(
    " ✁✂✃✄☎✆✇✈✉☛☞✌✍✎✏✐✑✒✓✔✕✖✗✘✙✚✛✜✝✞✟✠✡✢✣✤✥✦✧★✩✪✫✬✭✮✯✰✱✲✳✴✵✶✷✸✹✺✻✼✽✾✿❀❁❂❃❄❅❆❇❈❉❊❋●❍■❏❐❑❒▲▼◆❖◗❘❙❚"
    "❛❜❝❞\ufffd❨❩❪❫❬❭❮❯❰❱❲❳❴❵",
    "\ufffd❡❢❣❤❥❦❧♣♦♥♠①②③④⑤⑥⑦⑧⑨⑩❶❷❸❹❺❻❼❽❾❿➀➁➂➃➄➅➆➇➈➉➊➋➌➍➎➏➐➑➒➓➔→↔↕➘➙➚➛➜➝➞➟➠➡➢➣➤➥➦➧➨➩➪➫➬➭➮➯"
    "\ufffd➱➲➳➴➵➶➷➸➹➺➻➼➽➾")


def _own_names(family: str) -> list[str] | None:
    """Glyph names of a font of symbols, whose codes do not stand for ordinary letters."""
    name = re.sub(r"[^a-z]", "", family.lower())
    if name.startswith("symbol"):
        return SYMBOL
    if "zapfdingbats" in name:
        return ZAPF
    if re.match(r"wingdings|webdings|marlett", name):
        return [".notdef"] * 256        # what they draw has no agreed text
    return None


@lru_cache(4096)
def glyph_text(name: str) -> str:
    return agl.toUnicode(name) if name and name != ".notdef" else ""


# ----------------------------------------------------------------------- CMaps

class CMap:
    def __init__(self, data: bytes):
        self.spaces = []        # (bytes, low, high)
        self.uni: dict[bytes, str] = {}
        self.cid: dict[bytes, int] = {}
        self.wide = 0           # codes that ranges stood for, also those named twice
        args, pos = [], 0
        while (tok := next_token(data, pos)) is not None:
            kind, s, pos = tok
            raw = data[s:pos]
            if kind == "op":
                if len(self.uni) + len(self.cid) + self.wide > MOST_CODES:
                    raise DamagedPdf("a character map that is far too large")
                self._section(raw, args)
                args = []
            elif kind == "hex":
                args.append(decode_string(raw))
            elif kind == "num":
                args.append(int(float(raw)))
            elif kind in "[]":
                args.append(kind)

    @staticmethod
    def _u(b):
        if len(b) > MOST_TEXT:
            raise DamagedPdf("a character map with endless texts")
        return b.decode("utf-16-be", "replace") if len(b) > 1 else b.decode("latin-1")

    def _section(self, op, a):
        if op == b"endcodespacerange":
            self.spaces += [(len(lo), lo, hi) for lo, hi in zip(a[::2], a[1::2])
                            if isinstance(lo, bytes) and isinstance(hi, bytes)
                            and 1 <= len(lo) == len(hi) <= 4]
            if len(self.spaces) > MOST_RANGES:
                raise DamagedPdf("a character map with too many ranges")
        elif op == b"endbfchar":
            self.uni.update({k: self._u(v) for k, v in zip(a[::2], a[1::2])
                             if isinstance(v, bytes)})
        elif op == b"endcidchar":
            self.cid.update(zip(a[::2], a[1::2]))
        elif op in (b"endbfrange", b"endcidrange"):
            i = 0
            while i + 2 < len(a):
                lo, hi, dst = a[i:i + 3]
                n, first = len(lo), int.from_bytes(lo, "big")
                count = max(0, min(int.from_bytes(hi, "big") - first + 1, 65536))
                self.wide += count
                if self.wide > MOST_CODES:
                    raise DamagedPdf("a character map that is far too large")
                codes = [(first + k).to_bytes(n, "big") for k in range(count)]
                i += 3
                if dst == "[":
                    end = a.index("]", i)
                    self.uni.update({c: self._u(v) for c, v in zip(codes, a[i:end])})
                    i = end + 1
                elif op == b"endcidrange":
                    self.cid.update({c: dst + k for k, c in enumerate(codes)})
                else:
                    base = int.from_bytes(dst[-2:], "big")
                    for k, c in enumerate(codes):
                        tail = (base + k) & (0xFFFF if len(dst) > 1 else 0xFF)
                        self.uni[c] = self._u(dst[:-2] + tail.to_bytes(min(len(dst), 2), "big"))


# ----------------------------------------------------------------------- fonts

class Font:
    def __init__(self, obj: pikepdf.Object, shared: Shared | None = None):
        self.obj = obj
        self.shared = shared or Shared()
        self.num = obj.objgen[0]
        self.type0 = obj.get("/Subtype") == "/Type0"
        self.type3 = obj.get("/Subtype") == "/Type3"
        self.desc = obj.DescendantFonts[0] if self.type0 else obj
        self.fd = self.desc.get("/FontDescriptor")
        self.name = str(obj.get("/BaseFont", "/Type3 font"))[1:]
        enc = obj.get("/Encoding")
        self.cmap = None
        self.supported = True
        self.vertical = False
        self.shown: set[bytes] = set()      # codes that text read so far is drawn with
        if self.type0:
            if isinstance(enc, pikepdf.Stream):
                self.cmap = self._map(enc)
                self.vertical = int(enc.get("/WMode", 0)) == 1
            else:
                self.supported = str(enc) in ("/Identity-H", "/Identity-V")
                self.vertical = str(enc).endswith("-V")
        self.names = None if self.type0 else self._simple_names(enc)
        tu = obj.get("/ToUnicode")
        self.to_unicode = self._map(tu) if isinstance(tu, pikepdf.Stream) else None

    def _map(self, stream) -> CMap:
        return self.shared.keep(self.shared.maps, stream, lambda: CMap(take(stream, MOST_CMAP)),
                                lambda m: len(m.uni) + len(m.cid) + m.wide)

    @property
    def ranges(self) -> int:
        """How many ranges may have to be looked at to tell where a code ends."""
        return len(self.cmap.spaces) if self.cmap else 0

    @property
    def family(self) -> str:
        return re.sub(r"^[A-Z]{6}\+", "", self.name)

    @property
    def typeface(self) -> str:
        """The name people know: "Times New Roman" for TimesNewRomanPS-BoldMT."""
        name = re.sub(r"(PSMT|MT|PS)$", "", re.split(r"[-,]", self.family)[0])
        return re.sub(r"(?<=[a-z])(?=[A-Z\d])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name).replace(
            "Deja Vu", "DejaVu")

    @cached_property
    def style(self) -> tuple[str, bool, bool]:
        """(typeface, bold, italic), read from the name and then from the descriptor."""
        name = self.family.lower()
        qt = re.search(r"-(\d)-(\d{3})$", name)      # Qt writes "Name-0-700"
        if qt:
            return re.sub(r"[^a-z0-9]", "", name[:qt.start()]), int(qt[2]) >= 600, qt[1] != "0"
        flags = int(self.fd.get("/Flags", 0)) if self.fd is not None else 0
        bold = re.search(r"bold|black|heavy", name) is not None or bool(flags & 1 << 18)
        italic = re.search(r"italic|oblique", name) is not None or bool(flags & 1 << 6)
        face = re.sub(r"(semi|demi|extra|ultra)?bold|italic|oblique|regular|roman|[^a-z0-9]", "",
                      name)
        return re.sub(r"(psmt|mt|ps)$", "", face), bold, italic

    @property
    def subset(self) -> bool:
        return self.family != self.name

    @property
    def in_file(self) -> bool:
        """Whether the file brings the font's shapes, readable or not."""
        return self.type3 or self.fd is not None and any(
            k in self.fd for k in ("/FontFile", "/FontFile2", "/FontFile3"))

    @cached_property
    def em(self) -> float:
        """Letter height at size 1. Fonts made of drawings (Type 3) choose their own scale."""
        if not self.type3:
            return 1.0
        low, high = self._type3_box
        return high - low or self._widest * 1.4 or 1.0

    @cached_property
    def _widest(self) -> float:
        return max(self._widths.values(), default=0) * abs(float(self.obj.FontMatrix[0]))

    @cached_property
    def _type3_box(self) -> tuple[float, float]:
        """Lowest and highest point of the letters, or zeros where the file does not say."""
        box, scale = self.obj.get("/FontBBox"), float(self.obj.FontMatrix[3])
        y = sorted(float(v) * scale for v in (box[1], box[3])) if box is not None else (0, 0)
        # Some programs give this box in another unit, which makes it far too small.
        return (y[0], y[1]) if y[1] - y[0] > 0.2 * self._widest else (0.0, 0.0)

    @cached_property
    def ascent(self) -> float:
        if self.type3 and self._type3_box[1] > self._type3_box[0]:
            return self._type3_box[1] / self.em
        v = float(self.fd.get("/Ascent", 0)) / 1000 if self.fd is not None else 0
        return v if 0.4 < v < 1.4 else 0.85

    @cached_property
    def descent(self) -> float:
        if self.type3 and self._type3_box[1] > self._type3_box[0]:
            return self._type3_box[0] / self.em
        v = float(self.fd.get("/Descent", 0)) / 1000 if self.fd is not None else 0
        return v if -0.6 < v < -0.05 else -0.22

    def _simple_names(self, enc):
        base, diffs = None, None
        if isinstance(enc, pikepdf.Name):
            base = ENCODINGS.get(str(enc))
        elif isinstance(enc, pikepdf.Dictionary):
            base = ENCODINGS.get(str(enc.get("/BaseEncoding")))
            diffs = enc.get("/Differences")
        if not self.in_file:        # viewers pass over the encoding these fonts are given
            base = _own_names(self.family) or base
        if base is None:
            base = self._builtin_names()
        names = list(base)
        if diffs is not None:
            code = 0
            for item in diffs:
                if isinstance(item, pikepdf.Name):
                    if code < 256:
                        names[code] = str(item)[1:]
                    code += 1
                else:
                    code = int(item)
        return names

    def _builtin_names(self):
        kind, prog = self.program
        if kind == "cff":
            enc = getattr(prog, "Encoding", None)
            if isinstance(enc, list):
                return enc
        elif kind == "t1":
            return prog.encoding
        elif kind == "ttf":
            return [".notdef"] * 256
        return list(StandardEncoding)

    # -- codes

    def split(self, data: bytes) -> list[bytes]:
        if not self.type0:
            return [data[i:i + 1] for i in range(len(data))]
        if not self.cmap or not self.cmap.spaces:
            return [data[i:i + 2] for i in range(0, len(data) - 1, 2)]
        out, i = [], 0
        while i < len(data):
            for n, lo, hi in self.cmap.spaces:
                c = data[i:i + n]
                if len(c) == n and all(a <= b <= z for a, b, z in zip(lo, c, hi)):
                    break
            else:
                n = self.cmap.spaces[0][0]
            out.append(data[i:i + n])
            i += n
        return out

    def cid(self, code: bytes) -> int:
        if self.cmap:
            return self.cmap.cid.get(code, 0)
        return int.from_bytes(code, "big")

    def text(self, code: bytes) -> str:
        if code not in self._texts:
            self._texts[code] = self._read(code)
        return self._texts[code]

    @cached_property
    def _texts(self) -> dict:
        return {}

    def _read(self, code: bytes) -> str:
        if self.to_unicode and code in self.to_unicode.uni:
            return self.to_unicode.uni[code] or MISSING
        if not self.type0:
            t = glyph_text(self.names[code[0]])
            if t:
                return t
        kind, prog = self.program
        if kind == "ttf":
            return self._gid_text.get(self.gid(code), MISSING)
        return MISSING

    @cached_property
    def _gid_text(self):
        _, prog = self.program
        out = {}
        for ch, name in ((prog.getBestCmap() or {}) if self._cmaps else {}).items():
            out.setdefault(prog.getGlyphID(name), chr(ch))
        return out

    # -- widths

    @cached_property
    def _advances(self) -> dict:
        return {}

    @cached_property
    def _widths(self) -> dict:
        return self.shared.keep(self.shared.widths, self.desc, self._read_widths, len)

    def _read_widths(self) -> dict:
        out = {}
        if self.type0:
            w, i = self.desc.get("/W"), 0
            items = list(w) if w is not None else []
            listed = 0
            while i < len(items) and listed <= MOST_CODES:
                first = int(items[i])
                if isinstance(items[i + 1], pikepdf.Array):
                    for k, v in enumerate(items[i + 1]):
                        out.setdefault(first + k, float(v))     # the first entry counts
                    i += 2
                else:
                    codes = range(max(first, 0), min(int(items[i + 1]), 65535) + 1)
                    listed += len(codes)
                    for c in codes:
                        out.setdefault(c, float(items[i + 2]))
                    i += 3
        elif "/Widths" in self.obj:
            first = int(self.obj.get("/FirstChar", 0))
            out = {first + k: float(v) for k, v in enumerate(self.obj.Widths)}
        return out

    @cached_property
    def _default_width(self) -> float:
        if self.type0:
            return float(self.desc.get("/DW", 1000))
        return float(self.fd.get("/MissingWidth", 0)) if self.fd is not None else 0.0

    @cached_property
    def _substitute(self):
        """The installed font a viewer uses for a font that is not in the file."""
        fam = self.family
        for prefix, file in STANDARD14.items():
            if fam.startswith(prefix):
                bold = "Bold" in fam
                ital = "Italic" in fam or "Oblique" in fam
                suffix = {(0, 0): "", (1, 0): "bd", (0, 1): "i", (1, 1): "bi"}[bold, ital]
                path = Path(os.environ.get("WINDIR", "C:/Windows"), "Fonts", f"{file}{suffix}.ttf")
                if path.exists():
                    return TTFont(path, lazy=True)
        for path, face in installed_faces(fam):
            return TTFont(path, fontNumber=face, lazy=True)
        fallback = WINDOWS_FONTS / "arial.ttf"
        return TTFont(fallback, lazy=True) if fallback.exists() else None

    def width(self, code: bytes) -> float:
        """Advance in text-space units for size 1."""
        if code not in self._advances:
            self._advances[code] = self._measure(code)
        return self._advances[code]

    def stated_width(self, code: bytes) -> float | None:
        """What the file says the advance is, in thousandths. None: nothing, so viewers decide."""
        key = self.cid(code) if self.type0 else code[0]
        if key in self._widths:
            return self._widths[key]
        return self._default_width if self.type0 or self._widths else None

    def _measure(self, code: bytes) -> float:
        w = self.stated_width(code)
        if w is None:
            if look := self.looks([code]).get(code):
                return look[0] / 1000
            w = self._default_width
        if self.type3:
            return w * float(self.obj.FontMatrix[0])
        return w / 1000

    def misfit(self, code: bytes) -> float | None:
        """The font's own width for a letter, if the file states none and its default is wrong."""
        if code not in self._misfits:
            key, real = self.cid(code) if self.type0 else code[0], None
            if self.in_file and not self.type3 and key not in self._widths and (
                    self.type0 or self._widths):
                real = self.own_width(code)
            self._misfits[code] = real / 1000 if real and abs(
                real - self.width(code) * 1000) > 20 else None
        return self._misfits[code]

    @cached_property
    def _misfits(self) -> dict:
        return {}

    def looks(self, codes) -> dict:
        """{code: (advance, box)} in thousandths of the size, as a viewer draws these letters.

        Not for background threads, because PDFium works for one thread at a time.
        """
        todo = [c for c in dict.fromkeys(codes) if c not in self._looks]
        if todo:
            if not self._looks:         # asking for all letters at once takes hardly longer
                todo += [c for c in self._likely if c not in todo]
            try:
                self._looks.update(render.glyphs(self.obj, todo))
            except (pikepdf.PdfError, pikepdf.ForeignObjectError, render.pdfium.PdfiumError,
                    ValueError, TypeError):
                pass
            for c in todo:
                self._looks.setdefault(c, None)
        return {c: self._looks[c] for c in codes if self._looks[c]}

    @cached_property
    def _looks(self) -> dict:
        # The standard fonts are the same in every file, so what is known of one is kept.
        words = b"" if self.in_file or not self.obj.is_indirect else self.obj.unparse(resolved=True)
        return _standard_looks.setdefault(words, {}) if words and b" R" not in words else {}

    @property
    def _likely(self) -> list[bytes]:
        if self.type0:
            return list(self._codes_used)[:300]
        return [bytes([i]) for i, n in enumerate(self.names) if n != ".notdef"]

    # -- glyphs

    @cached_property
    def program(self):
        """("ttf", TTFont) | ("cff", top dict) | ("t1", Type1) | (None, None)"""
        fd = self.fd
        try:
            if fd is None:
                return None, None
            if "/FontFile2" in fd:
                return "ttf", TTFont(io.BytesIO(take(fd.FontFile2, MOST_FONT)))
            if "/FontFile3" in fd:
                data = take(fd.FontFile3, MOST_FONT)
                if data[:4] in (b"OTTO", b"\0\1\0\0", b"true"):
                    f = TTFont(io.BytesIO(data))
                    if "CFF " not in f:
                        return "ttf", f
                    return "cff", f["CFF "].cff.topDictIndex[0]
                cff = CFFFontSet()
                cff.decompile(io.BytesIO(data), None)
                top = cff.topDictIndex[0]
                if not hasattr(top, "ROS"):     # left out when it is the standard one
                    top.rawDict.setdefault("charset", 0)
                return "cff", top
            if "/FontFile" in fd:
                return "t1", Type1(fd.FontFile)
        except Exception:   # a font program can be damaged in any number of ways
            return "bad", None
        return None, None

    @cached_property
    def sound(self) -> bool:
        """Whether every part of the embedded program that an edit relies on can be read.

        Viewers draw text with fonts that are damaged in many ways. Reading the parts here,
        once, keeps a damaged one from failing halfway through an edit.
        """
        kind, prog = self.program
        try:
            if kind == "ttf":
                try:
                    prog.getGlyphOrder()
                except Exception:       # only the glyph names are damaged; numbers do as well
                    prog.setGlyphOrder([f"glyph{i:05d}" for i in range(prog["maxp"].numGlyphs)])
                if "glyf" in prog:
                    self._read_outlines(prog)
                if "cmap" in prog and self._cmaps is None:
                    return False
            elif kind == "cff":
                _ = prog.CharStrings, prog.charset
            elif kind == "t1":
                _ = prog.glyphs
        except Exception:
            return False
        return kind != "bad"

    @staticmethod
    def _read_outlines(prog):
        try:
            prog["glyf"]
        except Exception:
            # Some programs leave out the last letters but still list them. The others work.
            data, places = prog.reader["glyf"], prog["loca"].locations
            if max(places) > len(data) + (1 << 20):
                raise
            table = newTable("glyf")
            table.decompile(data.ljust(max(places), b"\0"), prog)
            for name, end in zip(prog.getGlyphOrder(), places[1:]):
                if end > len(data):
                    table.glyphs[name].data = b""
            prog.tables["glyf"] = table

    @cached_property
    def whole(self) -> bool:
        """Whether the program is in order, so that letters can be added to it."""
        kind, prog = self.program
        if kind != "ttf" or not self.sound:
            return False
        try:
            again = TTFont(io.BytesIO(take(self.fd["/FontFile2" if "/FontFile2" in self.fd
                                              else "/FontFile3"], MOST_FONT)))
            if not _tame(again):
                return False
            for table in ("head", "hhea", "maxp", "glyf", "hmtx", "cmap"):
                if table in again:
                    again[table]
            return len(again["glyf"].glyphs) == len(again.getGlyphOrder())
        except Exception:
            return False

    @property
    def embedded(self) -> bool:
        return self.type3 or self.program[0] is not None

    def gid(self, code: bytes) -> int:
        """Glyph index in an embedded TrueType program."""
        _, prog = self.program
        if self.type0:
            cid = self.cid(code)
            m = self.desc.get("/CIDToGIDMap")
            if isinstance(m, pikepdf.Stream):
                b = self._cid_map
                return int.from_bytes(b[2 * cid:2 * cid + 2], "big")
            return cid
        tables = self._cmaps
        if tables is None:
            return code[0]
        c = code[0]
        u = glyph_text(self.names[c])
        tries = []
        if u and len(u) == 1:
            tries += [(k, ord(u)) for k in ((3, 1), (0, 3), (0, 4), (3, 10))]
            mac = u.encode("mac_roman", "ignore")
            if mac:
                tries.append(((1, 0), mac[0]))
        tries += [((3, 0), 0xF000 + c), ((3, 0), c), ((1, 0), c)]
        for table, key in tries:
            name = tables.get(table, {}).get(key)
            if name:
                return prog.getGlyphID(name)
        return 0

    @cached_property
    def _drawings(self):
        """The outlines of an embedded TrueType program, or None if they are not to be trusted."""
        kind, prog = self.program
        try:
            if kind == "ttf" and self.sound and _tame(prog):
                return prog.getGlyphSet()
        except Exception:
            pass
        return None

    def drawing(self, code: bytes) -> list | None:
        """[[(path operator, points), ...], ...] of a letter at size 1, if the program tells."""
        glyphs, prog = self._drawings, self.program[1]
        if glyphs is None:
            return None
        pen = _Contours(glyphs)
        try:
            scale = 1 / prog["head"].unitsPerEm
            glyphs[prog.getGlyphName(self.gid(code))].draw(pen)
        except Exception:       # a font program can be damaged in any number of ways
            return None
        return [[(op, [(x * scale, y * scale) for x, y in points]) for op, points in contour]
                for contour in pen.contours if len(contour) > 1]

    @cached_property
    def _cmaps(self) -> dict | None:
        """{(platform, encoding): {code: glyph name}}, or None if the program has none to read."""
        _, prog = self.program
        try:
            if "cmap" not in prog:
                return None
            tables = prog["cmap"].tables
            self.shared.left -= sum(map(_claimed, tables))
            if len(tables) > 64 or self.shared.left < 0:
                return None
            return {(t.platformID, t.platEncID): t.cmap for t in tables}
        except Exception:       # damaged, which does not keep viewers from drawing the text
            return None

    @cached_property
    def _cid_map(self):
        return take(self.desc.CIDToGIDMap, 1 << 20)

    def has_glyph(self, code: bytes) -> bool:
        """Whether the page can use this code: the font draws it and the file says how wide."""
        return self._drawn(code) and self._measured(code)

    def _measured(self, code: bytes) -> bool:
        """Whether the file gives the right width for a letter.

        Many programs embed more letters than the text uses but only list the widths of
        those it does. Without its width, a letter ends up on top of the next one.
        """
        key = self.cid(code) if self.type0 else code[0]
        width = self._widths.get(key)
        if width or self.type3:
            return True
        if not self.type0 and not self._widths and self._default_width == 0:
            return True         # a standard font, known to every viewer
        width = self._default_width if width is None else width
        if width and code in self.shown:
            return True         # right or wrong, letters on the page are spaced by it
        real = self.own_width(code)
        if real is None:
            return self.type0 and key not in self._widths   # the default width is meant for it
        return abs(width - real) < 2

    def own_width(self, code: bytes) -> float | None:
        """The letter's width in thousandths, from the font itself."""
        kind, prog = self.program
        try:
            if kind == "ttf":
                name = prog.getGlyphOrder()[self.gid(code)]
                return prog["hmtx"][name][0] * 1000 / prog["head"].unitsPerEm
            if kind == "cff":
                if self.type0:
                    name = (f"cid{self.cid(code):05d}" if hasattr(prog, "ROS")
                            else prog.charset[self.cid(code)])
                else:
                    name = self.names[code[0]]
                return _Width.of(prog.CharStrings[name]) * 1000 * getattr(
                    prog, "FontMatrix", [0.001])[0]
            if kind is None and not self.type0 and self._substitute is not None:
                f = self._substitute
                letter = glyph_text(self.names[code[0]]) or self.text(code)
                g = (f.getBestCmap() or {}).get(ord(letter[:1] or " "))
                return f["hmtx"][g][0] * 1000 / f["head"].unitsPerEm if g else None
        except Exception:       # whatever is wrong with the font, its width is not known
            return None
        return None

    def unlisted(self, ch: str) -> tuple[bytes, float] | None:
        """(code, width) for a letter the font can draw once its width is in the file."""
        for code in self._codes.get(ch, []) if self.supported else ():
            if self._drawn(code) and not self._measured(code):
                width = self.own_width(code)
                if width:
                    return code, width
        return None

    def _drawn(self, code: bytes) -> bool:
        """Whether the font has a shape for this code."""
        kind, prog = self.program
        if self.type3:
            return "/" + self.names[code[0]] in self.obj.CharProcs
        if kind is None:
            return not self.type0 and (self.names[code[0]] != ".notdef"
                                       or code in self._codes_used)
        if not self.sound:      # there is no telling, except by what the pages show already
            return code in self.shown
        blank = self.text(code).isspace()
        if kind == "ttf":
            gid, order = self.gid(code), prog.getGlyphOrder()
            if not 0 < gid < len(order) or "glyf" not in prog:
                return False
            if blank:
                key = self.cid(code) if self.type0 else code[0]
                return self._widths.get(key, 0) > 0
            return not _is_empty(prog["glyf"], order[gid])
        if kind == "t1":
            return self.names[code[0]] in prog.glyphs
        if self.type0:
            if hasattr(prog, "ROS"):
                return f"cid{self.cid(code):05d}" in prog.CharStrings
            return self.cid(code) < len(prog.charset)
        return self.names[code[0]] in prog.CharStrings

    @cached_property
    def _codes(self) -> dict[str, list[bytes]]:
        out: dict[str, list[bytes]] = {}
        if self.type0:
            source = list(self.to_unicode.uni) if self.to_unicode else []
            if not source and self.program[0] == "ttf" and not self.cmap \
                    and not isinstance(self.desc.get("/CIDToGIDMap"), pikepdf.Stream):
                source = [g.to_bytes(2, "big") for g in self._gid_text]
        else:
            source = [bytes([i]) for i in range(256)]
        for code in source:
            t = self.text(code)
            if t and t != MISSING:
                out.setdefault(t, []).append(code)
        return out

    @property
    def _codes_used(self):
        return self.to_unicode.uni if self.to_unicode else ()

    def encode(self, ch: str, near=()) -> bytes | None:
        """Code that draws this character with the font as it is embedded.

        near: codes of the text around it, the closest first. A font can hold several shapes of a
        letter, such as small capitals or old-style figures, and the new one should match.
        """
        if not self.supported:
            return None
        codes = [c for c in self._codes.get(ch, []) if self.has_glyph(c)]
        if len(codes) > 1:
            kinds = {c: self._shape(c) for c in codes}
            known = [c for c in codes if c in self.shown] or codes      # as the pages draw it
            known = [c for c in known if kinds[c] != "other"] or known
            for code in near:
                if code in known:
                    return code
            around = next((k for c in near if len(self._codes.get(self.text(c), ())) > 1
                           and (k := self._shape(c))), "")
            codes.sort(key=lambda c: (kinds[c] != around if around else c not in known,
                                      c not in known, kinds[c] != "usual"))
        if codes:
            return codes[0]
        return self.encode(" ") if ch == "\u00a0" else None

    def _shape(self, code: bytes) -> str:
        """What the font itself says of a code's letter: the usual one for the text it stands for,
        a "variant" of it, an "other" one, or nothing."""
        kind, prog = self.program
        name = ""
        try:
            if not self.type0:
                name = self.names[code[0]]
            elif kind == "ttf":
                if known := self._gid_text.get(self.gid(code)):
                    return "usual" if known == self.text(code) else "other"
                name = prog.getGlyphOrder()[self.gid(code)]
            elif kind == "cff" and not hasattr(prog, "ROS"):
                name = prog.charset[self.cid(code)]
        except (IndexError, KeyError, TypeError, AttributeError):
            return ""
        plain, dot, _ = (name or "").partition(".")
        if not plain or not (says := glyph_text(plain)):
            return ""
        if dot:
            return "variant"
        return "usual" if says == self.text(code) else "other"


def _is_empty(glyf, name) -> bool:
    g = glyf.glyphs[name]
    data = getattr(g, "data", None)
    return not data if data is not None else not g.numberOfContours


class _Known(Exception):
    """The width has been read, so the rest of the letter does not matter."""


class _Width(T2WidthExtractor):
    """Reads the width of a letter, which stands in front of the first thing it draws."""

    def __init__(self, shape):
        private = shape.private
        super().__init__(getattr(private, "Subrs", []), shape.globalSubrs,
                         private.nominalWidthX, private.defaultWidthX, private)
        self.steps = 0

    def execute(self, charString, **_):
        self.callingStack.append(charString)
        index = 0
        while True:
            token, operator, index = charString.getToken(index)
            if token is None:
                break
            self.steps += 1
            if self.steps > 1000 or len(self.callingStack) > 12:    # the format allows 48 and 10
                raise DamagedPdf("a letter that never begins")
            if not operator:
                self.operandStack.append(token)
            elif handler := getattr(self, f"op_{token}", None):
                handler(index)
            else:
                self.popall()
        del self.callingStack[-1]

    def popallWidth(self, evenOdd=0):
        super().popallWidth(evenOdd)
        raise _Known

    @classmethod
    def of(cls, shape) -> float:
        reader = cls(shape)
        try:
            reader.execute(shape)
        except _Known:
            pass
        return reader.width


def _claimed(table) -> int:
    """How many codes a character table says it covers, before anybody unpacks it."""
    data = table.__dict__.get("data")
    if not data or table.format not in (4, 12, 13):
        return 0            # the other kinds list each of their codes
    if table.format != 4:
        groups = np.frombuffer(data, ">u4", len(data) // 12 * 3).reshape(-1, 3).astype(np.int64)
        # Groups that overlap are passed over, so there is one entry for a code at the most.
        return min(0x110000, int(
            np.maximum(np.minimum(groups[:, 1], 0x10FFFF) - groups[:, 0] + 1, 0).sum()))
    n = int.from_bytes(data[:2], "big") // 2
    ends = np.frombuffer(data, ">u2", n, 8).astype(np.int64)
    starts = np.frombuffer(data, ">u2", n, 10 + 2 * n).astype(np.int64)
    return int(np.maximum(ends - starts + 1, 0).sum())


def _tame(font) -> bool:
    """Whether letters that are put together from others stay within reason.

    Each part can have parts of its own, so a few that name each other twice would take
    longer to draw than anybody lives.
    """
    glyf, sizes = font["glyf"], {}

    def points(name) -> int:
        data = getattr(glyf.glyphs[name], "data", None)
        if data is None or len(data) < 12:
            return 0
        contours = int.from_bytes(data[:2], "big")
        return int.from_bytes(data[8 + 2 * contours:10 + 2 * contours], "big") + 1

    def size(name, depth=0) -> int:
        """Points to draw, where every part counts as much as a hundred of them."""
        if name not in sizes:
            many = points(name)     # as long as nobody has unpacked the letter
            g = glyf[name]
            if depth > 8:
                raise DamagedPdf("letters nested too deeply")
            sizes[name] = 100 + (sum(size(c.glyphName, depth + 1) for c in g.components)
                                 if g.isComposite() else many)
        return sizes[name]
    try:
        for name, g in list(glyf.glyphs.items()):
            data = getattr(g, "data", None)
            if (data[:1] >= b"\x80" if data is not None else g.isComposite()) \
                    and size(name) > MOST_POINTS:
                return False
    except DamagedPdf:
        return False
    return True


class _Contours(BasePen):
    """Collects an outline as the path operators of a page would draw it."""

    def __init__(self, glyphs):
        super().__init__(glyphs)
        self.contours: list = []

    def _moveTo(self, p):
        self.contours.append([(b"m", [p])])

    def _lineTo(self, p):
        self.contours[-1].append((b"l", [p]))

    def _curveToOne(self, a, b, c):
        self.contours[-1].append((b"c", [a, b, c]))


class Type1:
    """The parts of a Type 1 font program that editing needs."""

    def __init__(self, stream):
        data = take(stream, 4 << 20)
        n = int(stream.get("/Length1", 0)) or data.index(b"eexec") + 6
        clear, self._private = data[:n], data[n:]
        found = re.findall(rb"dup\s+(\d+)\s*/(\S+)\s+put", clear)
        self.encoding = [".notdef"] * 256 if found else list(StandardEncoding)
        for c, name in found:
            if int(c) < 256:
                self.encoding[int(c)] = name.decode("latin-1")

    @cached_property
    def glyphs(self) -> set[str]:
        """Names of the letters it can draw. They are in the encrypted part, read on demand."""
        body = self._private
        if re.match(rb"\s*[0-9A-Fa-f\s]{8}", body[:16]):
            digits = re.sub(rb"[^0-9A-Fa-f]", b"", body)
            body = bytes.fromhex(digits[:len(digits) // 2 * 2].decode())
        out, r = bytearray(), 55665
        for c in body:
            out.append(c ^ r >> 8)
            r = (c + r) * 52845 + 22719 & 0xFFFF
        return {m.decode("latin-1") for m in
                re.findall(rb"/([^\s/]+)\s+\d+\s+(?:RD|-\||\S+)[ ]", bytes(out))}


_standard_looks: dict[bytes, dict] = {}


class FontCache:
    def __init__(self):
        self._fonts = {}
        self.shared = Shared()
        self.source = None      # the open file that new fonts are read from
        self.full: dict = {}    # fonts that there was no room for

    def get(self, obj) -> Font | None:
        # A font that is written right into a page has no number, and each look at it gives another
        # object, so it is told by what it says.
        key = obj.objgen if obj.is_indirect else obj.unparse()
        if key not in self._fonts:
            try:
                font = self._fonts[key] = Font(obj, self.shared)
                font.source = self.source       # its objects must not outlive their file
            except FontsFull:
                self.full[key] = self._fonts[key] = None
            except (AttributeError, KeyError, ValueError, TypeError, IndexError, OverflowError,
                    DamagedPdf, pikepdf.PdfError):
                self._fonts[key] = None
        if key in self.full:    # said by whoever needs it, so that no text goes missing unsaid
            raise FontsFull("The fonts in this file have too many letters.")
        return self._fonts[key]


# ------------------------------------------------------------- installed fonts

def _norm(name: str) -> str:
    n = re.sub(r"[\s,_-]", "", name).lower()
    return n.removesuffix("regular").removesuffix("mt").replace("psmt", "ps")


def _keys(family: str) -> list[str]:
    """Index keys to look a font name up by."""
    out = [_norm(family)]
    m = re.fullmatch(r"(.+)-(\d)-(\d{3})", family)     # Qt writes family-style-weight
    if m:
        out.append(_norm(m[1] + ("Bold" if int(m[3]) >= 600 else "")
                         + ("Italic" if m[2] != "0" else "")))
    return out


WINDOWS_FONTS = Path(os.environ.get("WINDIR", "C:/Windows"), "Fonts")

_index: dict[str, list] | None = None
_index_lock = threading.Lock()


def font_index() -> dict[str, list]:
    """Installed TrueType fonts by normalised name. Safe to call from a background thread."""
    global _index
    with _index_lock:       # callers wait for a complete index, never a partial one
        if _index is None:
            _index = _scan_fonts(_all_fonts())
        return _index


def installed_faces(family: str) -> list:
    """(file, face number) of the installed fonts with this name.

    Windows keeps a list of its fonts, so the likely file is found without opening the
    hundreds of others.
    """
    def loose(name):
        return re.sub(r"ps(?=bold|italic|$)", "", _norm(name))

    keys = _keys(family)
    likely = {loose(k) for k in keys}
    near = _scan_fonts([path for name, path in _registered() if loose(name) in likely])
    return ([f for k in keys for f in near.get(k, [])]
            or [f for k in keys for f in font_index().get(k, [])])


@cache
def _own_fonts() -> dict[str, list]:
    """The fonts that come with this program. See typefaces/README.md for why there are some."""
    return _scan_fonts(sorted(Path(__file__).with_name("typefaces").glob("*/*.ttf"), reverse=True))


@cache
def _registered() -> list[tuple[str, Path]]:
    """Windows' own list of installed fonts: display name and file."""
    try:
        import winreg
    except ImportError:
        return []
    out = []
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as k:
                for i in range(winreg.QueryInfoKey(k)[1]):
                    names, file, _ = winreg.EnumValue(k, i)
                    out += [(n, WINDOWS_FONTS / str(file))
                            for n in names.partition(" (")[0].split(" & ")]
        except OSError:
            continue
    return out


def _all_fonts():
    dirs = [WINDOWS_FONTS, Path("/usr/share/fonts"), Path("/Library/Fonts")]
    if os.environ.get("LOCALAPPDATA"):
        dirs.append(Path(os.environ["LOCALAPPDATA"], "Microsoft/Windows/Fonts"))
    return (p for d in dirs if d.is_dir() for p in d.rglob("*"))


def _scan_fonts(paths):
    found: dict[str, list] = {}
    for path in paths:
        if path.suffix.lower() not in (".ttf", ".ttc"):
            continue
        try:
            with open(path, "rb") as fh:
                for i, nm in enumerate(_face_names(fh)):
                    full = nm[1] + nm[2] if 1 in nm and 2 in nm else None
                    for key in {_norm(x) for x in (nm.get(6), nm.get(4), full) if x}:
                        found.setdefault(key, []).append((path, i))
        except (OSError, struct.error, UnicodeDecodeError):
            continue
    return found


def _face_names(fh):
    """{name id: text} of every face in a font file, reading only what is needed."""
    head = fh.read(12)
    starts = [0]
    if head[:4] == b"ttcf":
        n = struct.unpack(">I", head[8:12])[0]
        starts = struct.unpack(f">{n}I", fh.read(4 * n))
    for start in starts:
        fh.seek(start)
        count = struct.unpack(">4sH6x", fh.read(12))[1]
        table = fh.read(16 * count)
        names = {}
        for k in range(0, len(table), 16):
            tag, _, off, size = struct.unpack(">4sIII", table[k:k + 16])
            if tag == b"name":
                fh.seek(off)
                names = _name_table(fh.read(size))
        yield names


def _name_table(data: bytes) -> dict:
    _, count, base = struct.unpack(">HHH", data[:6])
    out = {}
    for k in range(6, 6 + 12 * count, 12):
        pid, _, lang, nid, size, off = struct.unpack(">6H", data[k:k + 12])
        if nid in (1, 2, 4, 6) and pid in (0, 1, 3) and (nid not in out or lang == 0x409):
            raw = data[base + off:base + off + size]
            out[nid] = raw.decode("mac_roman" if pid == 1 else "utf-16-be", "replace")
    return out


def _outline(font, name):
    """A letter's drawing, whatever order its contours and points are listed in."""
    glyphs = font.getGlyphSet()
    pen, contours = DecomposingRecordingPen(glyphs), []
    glyphs[name].draw(pen)
    for op, points in pen.value:
        if op == "moveTo":
            contours.append([])
        if op in ("moveTo", "lineTo", "qCurveTo"):
            last = len(points) - 1
            contours[-1:] = contours[-1:] or [[]]       # a curve may come without a start
            contours[-1] += [(p, i == last) for i, p in enumerate(points) if p]
    out = []
    for c in contours:
        if len(c) > 1 and c[0] == c[-1]:
            c.pop()
        at = min(range(len(c)), key=c.__getitem__) if c else 0
        out.append(c[at:] + c[:at])
    return sorted(out)


# What find_installed answered: a copy by embedded font program, a reason by program and letters.
_known: dict[tuple, tuple] = {}


def _program_key(font: Font) -> tuple:
    try:
        data = font.fd.FontFile2.read_bytes()
    except (pikepdf.PdfError, UnicodeDecodeError):
        data = font.fd.FontFile2.read_raw_bytes()
    return font.family, hashlib.sha1(data).digest()


@dataclass(frozen=True)
class Copy:
    """A complete copy of a font that a file contains only in part."""
    full: TTFont
    same: int               # letters of the file that are the same in this copy
    of: int                 # letters of the file that could be compared
    exact: bool             # the very same version, with no letter that differs
    rivals: tuple = ()      # further versions that fit just as well

    def sure(self, ch: str) -> bool:
        """Whether every version that this could be draws the letter the same."""
        return all(ord(ch) in r.getBestCmap() and _same_letter(
            self.full, self.full.getBestCmap()[ord(ch)], r, r.getBestCmap()[ord(ch)])
            for r in self.rivals)


ENOUGH = 3      # letters that have to be the same before another version of a font is trusted
DIFFER = 0.05   # the share of letters that may differ in it, such as a dot that was redrawn


def find_installed(font: Font) -> tuple[Copy | None, str]:
    """The same font, installed or from this program, checked glyph by glyph."""
    if font.fd is None or "/FontFile2" not in font.fd:
        return _find_installed(font)
    key = _program_key(font)
    if key in _known:
        return _known[key]
    # A file can have several entries for one font program, and one of them may be for a space
    # only. Finding a copy says something about the program, not finding one about the entry.
    mine = *key, frozenset(t for t, codes in list(font._codes.items())
                           if len(t) == 1 and font.has_glyph(codes[0]))
    if mine not in _known:
        found = _find_installed(font)
        _known[mine if found[0] is None else key] = found
        return found
    return _known[mine]


def remember(family: str, program: bytes, copy: Copy):
    """A font that was just extended from this installed one still matches it."""
    _known[family, hashlib.sha1(program).digest()] = copy, ""


def prepare(data: bytes, page: int):
    """Look up a page's fonts ahead of time, so the first new letter is as quick as any.

    Meant for a background thread: it opens its own copy of the file and shares nothing
    that is still being read.
    """
    try:
        with pikepdf.open(io.BytesIO(data)) as pdf:
            here, cache = pdf.pages[page].resources.get("/Font", {}), FontCache()
            for k in here.keys():
                font = cache.get(here[k])
                if font and font.supported and font.program[0] == "ttf":
                    if find_installed(font)[0] is not None:
                        font.program[1].save(io.BytesIO(), reorderTables=None)
    except (pikepdf.PdfError, AttributeError, KeyError, ValueError, TypeError, IndexError):
        pass        # only a head start; the edit itself reports any problem


def _same_letter(a: TTFont, x: str, b: TTFont, y: str) -> bool:
    return a["hmtx"][x][0] == b["hmtx"][y][0] and _outline(a, x) == _outline(b, y)


def _in_common(font: Font, sub: TTFont, full: TTFont) -> tuple[int, int]:
    """How many letters of an embedded font are the same in a full one, and of how many.

    Stops early, with no letter in common, once too many differ.
    """
    unit = full["head"].unitsPerEm
    if unit != sub["head"].unitsPerEm:
        return 0, 0
    cmap, order = full.getBestCmap() or {}, sub.getGlyphOrder()
    pairs = [(codes[0], order[font.gid(codes[0])], cmap[ord(text)])
             for text, codes in list(font._codes.items())
             if len(text) == 1 and text > " " and ord(text) in cmap and font.has_glyph(codes[0])]
    same = of = 0
    for code, a, b in pairs:
        wide, drawn = full["hmtx"][b][0], _outline(sub, a)
        # Some programs leave the widths out of the font, and all of them round in the file.
        # This also runs in the background, where PDFium cannot be asked how wide a letter is.
        said = font.stated_width(code)
        spaced = sub["hmtx"][a][0] == wide or (
            said is not None and abs(said - wide * 1000 / unit) <= 1.1)
        ok = spaced and drawn == _outline(full, b)
        if drawn or not ok:             # an empty letter that fits proves nothing
            of, same = of + 1, same + ok
        if of - same > DIFFER * len(pairs):
            return 0, of
    return same, of


def _find_installed(font: Font) -> tuple[Copy | None, str]:
    kind, sub = font.program
    if kind != "ttf" or "/FontFile2" not in font.fd or font.sound and "glyf" not in sub:
        return None, "its embedded format cannot be extended yet"
    if not font.whole:
        return None, "the copy in this file is damaged"
    reason = f"{font.typeface} is not installed on this computer"
    own = [face for key in _keys(font.family) for face in _own_fonts().get(key, [])]
    other = f"the copy of {font.typeface} on this computer is a different version"
    few = "this file has too few letters of the font to compare"
    fits = []
    for path, i in [*installed_faces(font.family), *own]:
        full = TTFont(path, fontNumber=i)
        if "glyf" not in full or "fvar" in full:
            continue
        same, of = _in_common(font, sub, full)
        number = round(full["head"].fontRevision, 3) == round(sub["head"].fontRevision, 3)
        if not same and not of:
            reason = f"{few} it with the copy on this computer"
        elif not same:
            reason = other
        elif number and same == of or same >= ENOUGH:
            fits.append(Copy(full, same, of, number and same == of))
        else:
            reason = f"{other}, and {few} them"
    if not fits:
        return None, reason

    def merit(c):
        return c.exact, c.same / c.of
    top = max(map(merit, fits))
    best, *rest = [c for c in fits if merit(c) == top]
    best = replace(best, rivals=tuple(c.full for c in rest))
    fs = best.full["OS/2"].fsType if "OS/2" in best.full else 0
    if fs & 0x0006 and not fs & 0x0008 or fs & 0x0300:
        return None, f"the licence flags in {font.typeface} do not allow it to be embedded for editing"
    return best, ""


def copy_glyph(sub: TTFont, full: TTFont, ch: str, shared: bool) -> int:
    """Copy a character's glyph into the subset and return its index.

    shared: both fonts number their glyphs alike, so the glyph keeps its number.
    """
    return _copy(sub, full, full.getBestCmap()[ord(ch)], shared, {})


def _copy(sub, full, src: str, shared: bool, done: dict) -> int:
    if src in done:
        return done[src]
    order = list(sub.getGlyphOrder())
    glyf, hmtx = sub["glyf"], sub["hmtx"]
    assert glyf.glyphs and hmtx.metrics    # loads both before the glyph order grows
    gid = full.getGlyphID(src) if shared else len(order)
    if gid >= len(order) + 4000:
        gid = len(order)
    if gid < len(order) and not _is_empty(glyf, order[gid]):
        if _outline(sub, order[gid]) == _outline(full, src):
            done[src] = gid
            return gid
        gid = len(order)
    while len(order) <= gid:
        name = f"added{len(order):05d}"
        order.append(name)
        empty = Glyph()
        empty.numberOfContours = 0
        glyf.glyphs[name] = empty
        hmtx.metrics[name] = (0, 0)
        if "vmtx" in sub:
            sub["vmtx"].metrics[name] = (0, 0)
    sub.setGlyphOrder(order)
    glyf.glyphOrder = order
    sub["maxp"].numGlyphs = len(order)
    g = copy.deepcopy(full["glyf"][src])
    if "fpgm" not in sub and hasattr(g, "program"):
        g.program.fromBytecode(b"")     # its instructions would call missing functions
    glyf.glyphs[order[gid]] = g
    hmtx.metrics[order[gid]] = full["hmtx"][src]
    done[src] = gid
    if g.isComposite():     # accented letters are built from other glyphs
        for part in g.components:
            i = _copy(sub, full, part.glyphName, shared, done)
            part.glyphName = sub.getGlyphOrder()[i]
    return gid
