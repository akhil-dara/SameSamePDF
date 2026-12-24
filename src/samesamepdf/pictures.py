"""Swaps a picture on a page for another one.

The new picture stands in the place of the old one, as large as fits there, and is never
stretched. JPEG data goes in as it is, without camera data; other formats without loss.
"""
from __future__ import annotations

import io
import warnings
import zlib
from collections import Counter

import numpy as np
import pikepdf

from . import arrange, render, uses
from .arrange import Plan, Work, inverse
from .content import BEHIND, IDENTITY, PATTERN, EditError, apply, meet, mul
from .metadata import plain_profile, strip_jpeg
from .objects import _bounds, pictures_on
from .rawpdf import take

FORMATS = ("JPEG", "PNG", "BMP", "GIF", "TIFF", "WEBP")
MOST_BYTES = 200_000_000
MOST_PIXELS = 120_000_000
MOST_UNPACKED = 240_000_000     # bytes that the pixels take up, except those of a JPEG file
MOST_DECODED = 2_400_000_000    # pixels of a JPEG file, times its passes; a dozen are many
MOST_STORED = 64 << 20          # bytes of a picture in the PDF, once what is around it is off
ROWS = 256                      # that are worked on at a time
_UNIT = (0.0, 0.0, 1.0, 1.0)
_ALL = ((0, 0), (1, 0), (1, 1), (0, 1))
# How a camera held the picture: from the stored picture to the one that is seen.
_TURNS = {2: (-1, 0, 0, 1, 1, 0), 3: (-1, 0, 0, -1, 1, 1), 4: (1, 0, 0, -1, 0, 1),
          5: (0, -1, -1, 0, 1, 1), 6: (0, -1, 1, 0, 0, 1), 7: (0, 1, 1, 0, 0, 0),
          8: (0, 1, -1, 0, 1, 0)}
_SPACES = {1: b"/DeviceGray", 3: b"/DeviceRGB", 4: b"/DeviceCMYK"}


TOO_MANY = "This picture has too many pixels. Make it smaller, or save it as a JPEG file."


# ------------------------------------------------------------------- reading a file

WHOLE, FILL, STRETCH = "whole", "fill", "stretch"       # how a picture of another shape is shown


def load(data: bytes) -> dict:
    """Read a picture file. Returns what goes into a PDF. Raises EditError if it cannot be used."""
    # Naming the readers keeps the many others, for formats that nobody needs, out of reach.
    from PIL import (  # noqa: F401
        BmpImagePlugin,
        GifImagePlugin,
        Image,
        JpegImagePlugin,
        PngImagePlugin,
        TiffImagePlugin,
        WebPImagePlugin,
    )
    if len(data) > MOST_BYTES:
        raise EditError("This picture is larger than 200 MB.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            _fits(8 * _webp_pixels(data))       # room for them is made before anything is read
            with Image.open(io.BytesIO(data), formats=FORMATS) as img:
                size = img.width * img.height
                if size > MOST_PIXELS:
                    raise EditError(TOO_MANY)
                if img.format in ("JPEG", "MPO"):
                    if size * data.count(b"\xff\xda") > MOST_DECODED:
                        raise EditError("This picture is stored in a way that takes too long to read. "
                                        "Save it again in another program first.")
                else:
                    _fits(max(size, _tile(img)) * _weight(img))
                img.load()
                made = _jpeg(data, img) or _png(data, img)
                if not made:
                    _fits(size * _weight(img))
                return made or _plain(img)
    except EditError:
        raise
    except Exception as exc:
        raise EditError("This file cannot be read as a picture. JPEG, PNG, GIF, BMP, TIFF and "
                        "WebP files work.") from exc


def _fits(size: int):
    if size > MOST_UNPACKED:
        raise EditError(TOO_MANY)


def _webp_pixels(data: bytes) -> int:
    """How large the first lines of a WebP file say that it is, or nothing for other files."""
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return 0

    def value(at, n):
        return int.from_bytes(data[at:at + n], "little")
    if data[12:16] == b"VP8X":
        return (value(24, 3) + 1) * (value(27, 3) + 1)
    if data[12:16] == b"VP8L":
        return ((value(21, 4) & 0x3FFF) + 1) * ((value(21, 4) >> 14 & 0x3FFF) + 1)
    return (value(26, 2) & 0x3FFF) * (value(28, 2) & 0x3FFF)


def _tile(img) -> int:
    """The pixels of one tile of a TIFF file. A tile can be far larger than the picture."""
    tags = getattr(img, "tag_v2", {})
    sides = [v if isinstance(v, int) else 0 for v in (tags.get(322), tags.get(323))]
    return sides[0] * sides[1]


def _weight(img) -> int:
    """The bytes that one pixel takes up on the way."""
    if img.mode.startswith("I;16"):
        return 2
    return 1 if img.mode in ("1", "L") and "transparency" not in img.info else 4


def _made(img, head: bytes, data: bytes, parts: int, **more) -> dict:
    return {"width": img.width, "height": img.height, "turn": IDENTITY, "head": head,
            "data": data, "parts": parts, "mask": None, "profile": _profile(img, parts), **more}


def _profile(img, parts: int) -> bytes | None:
    """The colour profile, unless it only says what is the case without one."""
    icc = img.info.get("icc_profile") or b""
    kind = {1: b"GRAY", 3: b"RGB ", 4: b"CMYK"}[parts]
    if len(icc) < 132 or icc[16:20] != kind or icc[36:40] != b"acsp":
        return None
    return None if b"sRGB" in icc.replace(b"\0", b"") else plain_profile(icc)


def _jpeg(data: bytes, img) -> dict | None:
    if img.format not in ("JPEG", "MPO") or img.mode not in ("L", "RGB", "CMYK"):
        return None
    small, whole = strip_jpeg(data)
    if not whole:
        return None
    parts = {"L": 1, "RGB": 3, "CMYK": 4}[img.mode]
    head = b"/Filter/DCTDecode/BitsPerComponent 8"
    if parts == 4 and "adobe" in img.info:      # these hold the opposite of each value
        head += b"/Decode[1 0 1 0 1 0 1 0]"
    turn = _TURNS.get(img.getexif().get(0x0112, 1))
    out = _made(img, head, small, parts)
    if turn:
        out["turn"] = tuple(map(float, turn))
        if not turn[0]:
            out["width"], out["height"] = img.height, img.width
    out["stored"] = img.width, img.height
    return out


def _png(data: bytes, img) -> dict | None:
    """The packed rows of a PNG file are what a PDF holds too, if there is no transparency."""
    if img.format != "PNG":
        return None
    at, rows, palette, size = 8, [], b"", b""
    while at + 12 <= len(data):
        n, kind = int.from_bytes(data[at:at + 4], "big"), data[at + 4:at + 8]
        body = data[at + 8:at + 8 + n]
        at += 12 + n
        if kind == b"IHDR":
            size = body
        elif kind == b"PLTE":
            palette = body
        elif kind == b"IDAT":
            rows.append(body)
        elif kind in (b"tRNS", b"eXIf"):
            return None
        elif kind == b"IEND":
            break
    if len(size) != 13 or size[8] > 8 or size[9] not in (0, 2, 3) or size[12]:
        return None
    parts = 3 if size[9] == 2 else 1
    packed = _only_rows(b"".join(rows), img.height * (1 + (img.width * parts * size[8] + 7) // 8))
    if not packed or size[9] == 3 and not palette:
        return None
    head = (b"/Filter/FlateDecode/BitsPerComponent %d/DecodeParms<</Predictor 15/Colors %d"
            b"/BitsPerComponent %d/Columns %d>>" % (size[8], parts, size[8], img.width))
    if size[9] == 3:
        return {**_made(img, head, packed, 1), "profile": None,
                "palette": palette[:3 * min(256, len(palette) // 3)]}
    return _made(img, head, packed, parts)


def _only_rows(data: bytes, size: int) -> bytes:
    """The packed rows without what stands behind them, or nothing if they are not all there."""
    unpack, left = zlib.decompressobj(), data
    while size >= 0 and not unpack.eof:
        out = unpack.decompress(left, 1 << 20)
        size, left = size - len(out), unpack.unconsumed_tail
        if not out and not left and not unpack.eof:
            return b""
    return data[:len(data) - len(unpack.unused_data)] if not size else b""


def _plain(img) -> dict:
    """Any picture, as rows of pixels. They are worked on in parts, to need little memory."""
    from PIL import ImageOps
    profile = img.info.get("icc_profile")
    img = ImageOps.exif_transpose(img)
    mode, mask = img.mode, None
    if "A" in mode or "a" in mode or "transparency" in img.info:
        both = "LA" if mode in ("LA", "La") else "RGBA"
        *mask, lowest = _packed(img, lambda part: np.asarray(part.convert(both))[:, :, -1:])[:3]
        mask = mask if lowest < 255 else None

        def cells(part):
            return np.asarray(part.convert(both))[:, :, :-1]
    elif mode.startswith("I;16"):
        def cells(part):
            return (np.asarray(part).astype(np.uint16) >> 8).astype(np.uint8)
    elif mode in ("I", "F"):
        low, high = img.getextrema()
        factor = 255.0 / (65535.0 if low >= 0 and high > 255 else 255.0)

        def cells(part):
            values = np.nan_to_num(np.asarray(part).astype(np.float64))
            return np.clip(values * factor, 0, 255).astype(np.uint8)
    elif mode in ("L", "RGB", "CMYK"):
        cells = np.asarray
    else:
        def cells(part):
            return np.asarray(part.convert("L" if mode == "1" else "RGB"))
    if profile:
        img.info["icc_profile"] = profile
    head, data, _, parts = _packed(img, cells)
    return _made(img, head, data, parts, mask=mask)


def _packed(img, cells) -> tuple[bytes, bytes, int, int]:
    """(head, data, lowest value, values of a pixel) of a picture, packed without loss.

    Each row is written as the difference to what is before or above it.
    cells: gives the values of a part of the picture
    """
    wide, high = img.size
    pack, out, above, lowest = zlib.compressobj(6), [], None, 255
    step = max(ROWS, 1_000_000 // wide)
    for at in range(0, high, step):
        some = min(step, high - at)
        rows = np.ascontiguousarray(cells(img.crop((0, at, wide, at + some)))).reshape(some, -1)
        parts, lowest = rows.shape[1] // wide, min(lowest, int(rows.min()))
        if above is None:
            above = np.zeros((1, rows.shape[1]), np.uint8)
        left = rows.copy()
        left[:, parts:] -= rows[:, :-parts]
        up = rows - np.concatenate((above, rows[:-1]))
        cost = [np.abs(k.view(np.int8).astype(np.int16)).sum(1) for k in (left, up)]
        first = cost[0] <= cost[1]
        table = np.empty((some, 1 + rows.shape[1]), np.uint8)
        table[:, 0] = np.where(first, 1, 2)
        table[:, 1:] = np.where(first[:, None], left, up)
        out.append(pack.compress(table.tobytes()))
        above = rows[-1:].copy()
    out.append(pack.flush())
    return (b"/Filter/FlateDecode/BitsPerComponent 8/DecodeParms<</Predictor 15/Colors %d"
            b"/BitsPerComponent 8/Columns %d>>" % (parts, wide)), b"".join(out), lowest, parts


# --------------------------------------------------------------- what goes into the PDF

def _stream(head: bytes, data: bytes) -> bytes:
    return b"<<" + head + b"/Length %d>>\nstream\n" % len(data) + data + b"\nendstream"


def _image(head: bytes, size: tuple, space: bytes, data: bytes) -> bytes:
    return _stream(b"/Type/XObject/Subtype/Image/Width %d/Height %d/ColorSpace%s%s%s" % (
        *size, b"" if space[:1] in b"/[" else b" ", space, head), data)


def bodies(pic: dict, num: int, free: int) -> dict:
    """The objects of a picture: itself as num, the others with numbers from free on."""
    out, space, head = {}, _SPACES[pic["parts"]], pic["head"]
    if "palette" in pic:
        colours = pic["palette"]
        space = b"[/Indexed/DeviceRGB %d<%s>]" % (len(colours) // 3 - 1, colours.hex().encode())
    elif pic["profile"]:
        out[free] = _stream(b"/N %d/Alternate%s/Filter/FlateDecode" % (pic["parts"], space),
                            zlib.compress(pic["profile"], 9))
        space = b"[/ICCBased %d 0 R]" % free
        free += 1
    size = tuple(pic.get("stored") or (pic["width"], pic["height"]))
    if pic["mask"]:
        out[free] = _image(pic["mask"][0], size, b"/DeviceGray", pic["mask"][1])
        head += b"/SMask %d 0 R" % free
        free += 1
    out[num] = _image(head, size, space, pic["data"])
    return out


def save(doc, page: int, key) -> tuple[str, bytes]:
    """(file ending, contents) of a picture on a page as a file of its own.

    JPEG data that looks like the picture on the page comes out byte for byte. Everything else is
    drawn by what shows the page as well, each pixel once.
    """
    item = arrange.item_at(doc, page, tuple(key))
    if item.kind != "picture":
        raise EditError("This is not a picture.")
    first, turn = item.pieces[0].image, _turned(doc, page)
    a, b, c, d = _seen_as(item.pieces[0].whole, turn)
    as_seen = not _straight((a, b, c, d)) or a > abs(b) and d > abs(c)
    try:
        if first is not None and len(item.pieces) == 1 and as_seen and _usual(first) and not any(
                k in first for k in ("/SMask", "/Mask", "/Decode", "/ImageMask")):
            data = _as_stored(first)
            if data and _opens(data):
                return ".jpg" if data[:2] == b"\xff\xd8" else ".jp2" if data[0] == 0 else ".j2k", data
        return ".png", _drawn(doc, item, turn)
    except EditError:
        raise
    except Exception as exc:
        raise EditError("This picture is stored in a way that cannot be saved as a file.") from exc


def _usual(image) -> bool:
    """Whether every program shows the colours of the stored data like a PDF reader does."""
    space = image.get("/ColorSpace")
    if space is None:
        return image.get("/Filter") == "/JPXDecode" or isinstance(
            image.get("/Filter"), pikepdf.Array)
    if isinstance(space, pikepdf.Array) and len(space) > 1:
        return space[0] in ("/CalGray", "/CalRGB") or space[0] == "/ICCBased" \
            and int(space[1].get("/N", 0)) in (1, 3)
    return space in ("/DeviceGray", "/DeviceRGB")


def _as_stored(image) -> bytes:
    """A JPEG or JPEG 2000 file as it is in the PDF, without what was only put around it."""
    ways, parms = image.get("/Filter"), image.get("/DecodeParms")
    ways = list(ways) if isinstance(ways, pikepdf.Array) else [ways]
    if ways[-1] not in ("/DCTDecode", "/JPXDecode"):
        return b""
    data = image.read_raw_bytes()
    if len(ways) == 1:
        return data
    pdf = pikepdf.new()         # it has to stay open for as long as the stream is used
    around = pdf.make_stream(data)
    around.Filter = pikepdf.Array(ways[:-1])
    if isinstance(parms, pikepdf.Array):
        around.DecodeParms = pikepdf.Array([
            pikepdf.Dictionary({k: int(p[k]) for k in p.keys()})
            if isinstance(p, pikepdf.Dictionary) else None for p in list(parms)[:-1]])
    elif parms is not None:
        return b""
    return take(around, MOST_STORED)


def _opens(data: bytes) -> bool:
    """Whether this is the file that it looks like."""
    from PIL import Image, Jpeg2KImagePlugin, JpegImagePlugin  # noqa: F401
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with Image.open(io.BytesIO(data), formats=("JPEG", "MPO", "JPEG2000")):
                return True
    except Exception:
        return False


def _drawn(doc, item, turn: int = 0) -> bytes:
    """A picture, or the strips it is stored in, on a page of its own and as a PNG file.

    turn: how the page is shown. The picture is turned with it, as far as that takes quarter turns.
    """
    single = len(item.pieces) == 1
    new, res, content, fine = pikepdf.new(), pikepdf.Dictionary(), [], 0.0
    res.XObject = pikepdf.Dictionary()
    x0, y0, x1, y1 = _bounds([v for p in item.pieces for v in (p.full[:2], p.full[2:])])
    for k, p in enumerate(item.pieces):
        if p.image is None:
            raise EditError("This picture is part of the page's own text, so it cannot be saved as "
                            "a file.")
        w, h = int(p.image.Width), int(p.image.Height)
        a, b, c, d, e, f = p.whole
        fine = max(fine, w / (np.hypot(a, b) or 1), h / (np.hypot(c, d) or 1))
        res.XObject[f"/I{k}"] = new.copy_foreign(p.image)
        content.append((k, (w, 0, 0, h, 0, 0) if single else (a, b, c, d, e - x0, f - y0)))
    wide, high = (w, h) if single else ((x1 - x0) * fine, (y1 - y0) * fine)
    whole = _seen_as(item.pieces[0].whole if single else IDENTITY, turn)
    turned = IDENTITY
    if _straight(whole):
        a, b, c, d = (float(np.sign(v)) if abs(v) > 1e-3 * max(map(abs, whole)) else 0.0 for v in whole)
        # From the middle of the picture to the middle of the turned one.
        turned = (a, b, c, d, (abs(a) * wide + abs(c) * high - a * wide - c * high) / 2,
                  (abs(b) * wide + abs(d) * high - b * wide - d * high) / 2)
        wide, high = abs(a) * wide + abs(c) * high, abs(b) * wide + abs(d) * high
    if wide * high > MOST_PIXELS:
        raise EditError("This picture has too many pixels.")
    size = max(1, round(wide)), max(1, round(high))
    # A page has a largest size, a picture does not.
    unit = min(1.0, 14000 / max(size))
    scale = unit if single else fine * unit
    if not single:              # their places are in points
        turned = mul(mul((fine, 0, 0, fine, 0, 0), turned), (1 / fine, 0, 0, 1 / fine, 0, 0))
    body = b"".join(b"q %s cm /I%d Do Q\n" % (_numbers(tuple(v * scale for v in mul(m, turned))), k)
                    for k, m in content)
    new.pages.append(pikepdf.Page(pikepdf.Dictionary(
        Type=pikepdf.Name.Page, MediaBox=[0, 0, size[0] * unit, size[1] * unit], Resources=res)))
    new.pages[0].obj.Contents = new.make_stream(body)
    out, file = io.BytesIO(), io.BytesIO()
    new.save(out)
    img = render.alone(out.getvalue(), 1 / unit)
    if img.getextrema()[3][0] == 255:
        img = img.convert("RGB")
        if all(np.array_equal(img.getchannel(0), img.getchannel(i)) for i in (1, 2)):
            img = img.getchannel(0)
    img.save(file, "PNG")
    return file.getvalue()


# ------------------------------------------------------------------ who shows a picture

STAYS = "The picture is still stored in the file, because something else in it uses the picture too."
CUT_OFF = "The parts of the picture that are cut off are still stored in the file."


def shown_on(doc, page: int, key) -> tuple[list[int], bool]:
    """(pages that show the same picture, whether every place that does was found)."""
    item = arrange.item_at(doc, page, tuple(key))
    first = item.pieces[0]
    if item.kind != "picture" or first.outer is None or len(item.pieces) > 1:
        return [page], False
    num = first.outer.objgen[0]
    places = uses.Places(doc, [num])
    counts = uses.mentions(doc, {num, *places.parents})
    return sorted({page, *places.pages[num]}), places.complete(num, counts)


def _thumbnail(doc, page: int) -> set[int]:
    """The small picture of a page that some files hold. It shows what was on it before."""
    found = doc.obj(doc.pdf.pages[page].obj.objgen[0]).node.get(b"/Thumb")
    return {found.value} if found is not None and found.kind == "ref" else set()


def _holds_picture(block) -> bool:
    """Whether a reusable block draws a picture itself."""
    held = block.get("/Resources", {}).get("/XObject", {})
    return any(held[k].get("/Subtype") == "/Image" for k in held.keys())


def forget(work: Work, pieces, keep=()) -> set[int]:
    """Take what was deleted out of the file, if nothing else draws it.

    Reusable blocks go too, and all that only they or the pictures need, such as camera data.
    keep: objects that get a new content instead. Returns the numbers of what is not used any more.
    """
    doc = work.doc
    mine = [p for p in pieces if p.outer is not None and p.outer.is_indirect]
    if not mine:
        return set()
    gone = Counter(p.outer.objgen[0] for p in mine)
    small = _thumbnail(doc, work.page)
    places = uses.Places(doc, gone, {p.stream for p in mine if doc._in_form(p.stream)})
    leads = uses.led_to(doc, [*gone, *small])
    counts = uses.mentions(doc, {*gone, *places.parents, *leads})
    free = {n for n, times in gone.items()
            if places.complete(n, counts) and places.times(n) == times}
    small = {n for n in small if counts[n] == 1}
    lost = uses.unneeded(free | small, counts, leads) - set(keep)
    work.objects.update({n: b"null" for n in lost})
    for holder, name in {(n, p.name.encode("latin-1")) for p in mine if p.outer.objgen[0] in lost
                         for n in doc.lists(work.page, p.stream, p.res, "/XObject")}:
        work.names.append((holder, [b"/Resources", b"/XObject"], name, None))
    if any(p.outer.objgen[0] not in free and (p.kind == "picture" or _holds_picture(p.outer))
           for p in mine):
        work.left = STAYS
    return free


# ------------------------------------------------------------------------- the change

def _frame(item, p) -> tuple:
    """The part of the first piece's own square that the whole picture is seen in."""
    back = inverse(p.ctm)
    whole = _bounds([apply(back, *apply(q.ctm, u, v)) for q in item.pieces for u, v in _ALL])
    level = abs(p.ctm[1]) + abs(p.ctm[2]) < 1e-3 or abs(p.ctm[0]) + abs(p.ctm[3]) < 1e-3
    if level:
        x0, y0, x1, y1 = item.box
        seen = meet(whole, _bounds([apply(back, u, v) for u in (x0, x1) for v in (y0, y1)]))
        if any(abs(a - b) > 0.015 for a, b in zip(seen, whole)):
            return seen
    return whole


def _turned(doc, page: int) -> int:
    """How many quarter turns clockwise a page is shown with."""
    node = doc.pdf.pages[page].obj
    try:
        for _ in range(40):
            if "/Rotate" in node:
                return int(node["/Rotate"]) // 90 % 4
            node = node["/Parent"]
    except (KeyError, TypeError, ValueError):
        pass
    return 0


def _seen_as(m, turn: int) -> tuple:
    """Where the right and the upper side of a picture are for the reader."""
    a, b, c, d = m[:4]
    for _ in range(turn):
        a, b, c, d = b, -a, d, -c
    return a, b, c, d


def _straight(m) -> bool:
    a, b, c, d = (abs(v) for v in m[:4])
    return max(b, c) < 1e-3 * min(a, d) or max(a, d) < 1e-3 * min(b, c)


def _upright(frame, turn: int) -> tuple:
    """The same room on the page, for a picture that is not stored mirrored or sideways.

    Programs that store a picture so turn it back where they draw it. A picture that was turned on
    purpose, on a page that is not, stays as it is.
    """
    if turn and _straight(frame):
        x0, y0, x1, y1 = _bounds([apply(frame, u, v) for u, v in _ALL])
        w, h = x1 - x0, y1 - y0
        return ((w, 0.0, 0.0, h, x0, y0), (0.0, h, -w, 0.0, x1, y0), (-w, 0.0, 0.0, -h, x1, y1),
                (0.0, -h, w, 0.0, x0, y1))[turn]
    a, b, c, d = frame[:4]
    if a * d - b * c >= 0:
        return frame
    up = _seen_as(frame, turn)[3]
    return mul((1.0, 0.0, 0.0, -1.0, 0.0, 1.0) if up < 0 else (-1.0, 0.0, 0.0, 1.0, 1.0, 0.0), frame)


def _fitted(pic: dict, frame, fit: str = WHOLE) -> tuple:
    """Where a picture stands in a frame: in the middle and as large as fits, unless it is to fill
    the frame or be stretched to it."""
    wide = (frame[0] ** 2 + frame[1] ** 2) ** 0.5
    high = (frame[2] ** 2 + frame[3] ** 2) ** 0.5
    if min(wide, high) <= 0:
        raise EditError("This picture has no size on the page.")
    ratio = pic["width"] * high / (pic["height"] * wide)
    if fit == STRETCH or _same_shape(ratio):
        return IDENTITY
    limit = max if fit == FILL else min
    sx, sy = limit(1.0, ratio), limit(1.0, 1 / ratio)
    return sx, 0.0, 0.0, sy, (1 - sx) / 2, (1 - sy) / 2


def _same_shape(ratio: float) -> bool:
    return abs(ratio - 1) < 0.004


def _window(m) -> bytes:
    """A clip around the unit square where a matrix puts it."""
    return b"%s m %s l %s l %s l h W n " % tuple(
        _numbers(apply(m, u, v)) for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)))


def framed(frames: dict, page: int, plan: Plan, what: str, args: dict) -> dict:
    """The frames after a change. One that moves with its picture stays its frame."""
    out = {**frames, **plan.frames}
    if what == "move":
        d = args.get("dx", 0.0), args.get("dy", 0.0)
        for (n, box), f in frames.items():
            if n == page and any(all(abs(a - b) < 0.35 for a, b in zip(box, k[1:]))
                                 for k in args.get("keys", ()) if k[0] == "picture"):
                out[n, arrange.moved(box, d)] = (*f[:4], f[4] + d[0], f[5] + d[1])
    return out


def _near(a, b) -> bool:
    return all(abs(x - y) < 1e-6 for x, y in zip(a, b))


def _numbers(m) -> bytes:
    return b" ".join(arrange._plain(v, 1000) for v in m)


def replace(doc, page: int, key, picture: dict, everywhere: bool = False, fit: str = WHOLE) -> Plan:
    """Put another picture in the place of one. picture: what load() returned.

    everywhere: also where other pages show the same picture.
    fit: a picture of another shape is shown WHOLE inside the place, or it can FILL it and be cut
    off at its edges, or STRETCH to it.
    """
    work = Work(doc, page)
    item = arrange.item_at(doc, page, tuple(key))
    if item.kind != "picture":
        raise EditError("This is not a picture.")
    p, pic = item.pieces[0], picture
    for x in (p.image, p.outer):        # what belongs to a layer goes on doing so
        if x is not None and "/OC" in x:
            pic = {**picture, "head": b"/OC " + x["/OC"].unparse() + picture["head"]}
            break
    # What stands in its place is seen through the same letters. And a picture of one colour takes
    # that colour with it, so a pattern there is no obstacle.
    if why := p.bound if p.held in (BEHIND, PATTERN) else p.fixed:
        raise EditError(why)
    frame = next((f for (n, box), f in doc.state.frames.items() if n == page and all(
        abs(a - b) < 0.35 for a, b in zip(box, item.box))), None)
    if frame is None:
        x0, y0, x1, y1 = _frame(item, p)
        frame = _upright(mul((x1 - x0, 0.0, 0.0, y1 - y0, x0, y0), p.ctm), _turned(doc, page))
    back = inverse(p.ctm)
    inner = mul(mul(pic["turn"], mul(_fitted(pic, frame, fit), frame)), back)
    # What reaches out of the place is cut off. A clip belongs to the page, not to the picture.
    room = frame if fit == FILL and not _near(_fitted(pic, frame, fit), IDENTITY) else None
    free, named, pages, frames = doc.next_number(), p.name.encode("latin-1"), {}, {}
    num = p.outer.objgen[0] if p.outer is not None else 0
    if everywhere and num and len(item.pieces) == 1:
        others, complete = shown_on(doc, page, key)
        if not complete:
            raise EditError("This picture is also used in places that cannot be shown. Replace it "
                            "only here instead.")
        small = set().union(*(_thumbnail(doc, k) for k in others))
        leads = uses.led_to(doc, [num, *small])
        counts = uses.mentions(doc, leads)
        work.objects.update({n: b"null" for n in uses.unneeded(
            {num, *(n for n in small if counts[n] == 1)}, counts, leads)})
        if _near(inner, IDENTITY):
            work.objects.update(bodies(pic, num, free))
        else:           # the frame is kept, so that no page has to be changed
            work.objects.update(bodies(pic, free, free + 1))
            work.objects[num] = _stream(
                b"/Type/XObject/Subtype/Form/BBox[0 0 1 1]/Resources<</XObject<</Im %d 0 R>>>>"
                % free, (_window(mul(room, back)) if room else b"") + _numbers(inner) + b" cm /Im Do")
        for q in _places(work.scene.pieces, num):
            _stands(work, q, mul(inner, q.ctm), room=room and mul(mul(room, back), q.ctm))
            if q.stream in work.pt.again:       # where else it is drawn there is not known
                work.boxes.append(doc.visible(page))
        for k in others:
            if k != page:
                found = _places(pictures_on(doc, k), num)
                pages[k] = [doc.visible(k)] if not found or any(q.held for q in found) \
                    else [q.box for q in found]
                for q in found:
                    there = mul(mul(frame, back), q.ctm)
                    frames[k, _seen(q, mul(inner, q.ctm), room=room and there)[1]] = there
    else:
        # Other pages can draw the same content. What changes there has to be this content then,
        # and not just what is behind a name in it.
        alone = len(item.pieces) == 1 and not any(True for _ in doc.others([p.stream], page))
        if num in forget(work, item.pieces, keep=[num] if alone else []) and alone:
            work.objects.update(bodies(pic, num, free))
        else:
            work.objects.update(bodies(pic, free, free + 1))
            holders, named = doc.new_name(page, p.stream, p.res, "/XObject", "/Im")
            work.names += [(holder, [b"/Resources", b"/XObject"], named, b"%d 0 R" % free)
                           for holder in holders]
        new, start, end = named + b" Do", p.start, p.end
        # Each strip of a picture can have a clip that would only leave a strip of the new one.
        unit, ctm = p.unit() if len(item.pieces) > 1 else None, mul(inner, p.ctm)
        if unit and work._clips(unit) and _cut_off(p, ctm, room):
            start, end, back = unit.start, unit.end, inverse(unit.ctm)
            inner = mul(ctm, back)
        if not _near(inner, IDENTITY):
            new = b"q %s%s cm %s Q" % (_window(mul(room, back)) if room else b"", _numbers(inner), new)
        if start != p.start:
            data = work.bytes(p.stream)
            tags = [data[a:b] for t, a, b in work.scene.tags if t == p.stream and start <= a and b <= end]
            begun = [t for t in tags if t[-3:] != b"EMC"]
            new = b" ".join((*begun, new, *(t for t in tags if t[-3:] == b"EMC")))
        if new != work.bytes(p.stream)[start:end]:
            work.put(p.stream, start, end, new)
        _stands(work, p, ctm, unit.clip if start != p.start else p.clip, room)
        for q in item.pieces[1:]:
            work.remove_piece(q)
    if room:
        work.left = f"{work.left} {CUT_OFF}".strip()
    plan = work.plan("Replace picture")
    plan.elsewhere = pages
    full, seen = work.shape[id(p)]
    plan.frames = {**frames, (page, seen): frame}
    plan.chosen = [("picture", *(round(v, 1) for v in seen))]
    if _fitted(pic, frame) != IDENTITY:
        plan.offers = ("fit",)
    return plan


def _seen(p, ctm, clip=None, room=None) -> tuple:
    """(all of a picture that is drawn with a matrix, the part that shows).

    room: the matrix of the frame that it is cut off at.
    """
    full = _bounds([apply(ctm, u, v) for u, v in _ALL])
    seen = meet(p.clip if clip is None else clip, full)
    return full, meet(seen, _bounds([apply(room, u, v) for u, v in _ALL])) if room else seen


def _cut_off(p, ctm, room=None) -> bool:
    """Whether the clip around one piece of a picture hides a part of the new one."""
    full, seen = _seen(p, ctm, room=room)
    if room:
        full = _bounds([apply(room, u, v) for u, v in _ALL])
    return any(abs(a - b) > 0.5 for a, b in zip(full, seen))


def _stands(work: Work, p, ctm, clip=None, room=None):
    """Note where the new picture is."""
    work.shape[id(p)] = _seen(p, ctm, clip, room)
    work.boxes += [p.box, work.shape[id(p)][1]]


def _places(pieces, num: int) -> list:
    """The pieces of a page that show a picture."""
    return [q for q in pieces if q.outer is not None and q.outer.objgen[0] == num]
