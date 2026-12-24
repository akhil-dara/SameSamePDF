"""Pictures from anywhere: what a file may ask for, what it brings along and what stays behind."""
import io
import re
import struct
import zlib

import numpy as np
import pikepdf
import pytest
from conftest import photo, pictured, quick, standard
from pikepdf import Array, Dictionary, Name
from PIL import Image, ImageCms, PngImagePlugin

from samesamepdf import metadata as M
from samesamepdf import pictures
from samesamepdf.arrange import key_of
from samesamepdf.content import EditError
from samesamepdf.document import Document
from samesamepdf.objects import scene
from samesamepdf.rawpdf import RawFile
from samesamepdf.verify import compare

TEXT = b" BT /F1 12 Tf 50 60 Td (Some text) Tj ET"
SHOW = b"q 120 0 0 120 50 200 cm /Im Do Q"


def noise(seed=1, w=64, h=64):
    buf = io.BytesIO()
    cells = np.random.default_rng(seed).integers(0, 255, (h, w, 3), np.uint8)
    Image.fromarray(cells).save(buf, "JPEG", quality=80)
    return buf.getvalue()


class Made:
    """A small PDF whose parts are put together by hand."""

    def __init__(self, packed=False):
        self.pdf, self.packed = pikepdf.new(), packed
        self.font = self.pdf.make_indirect(Dictionary(
            Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica))
        self.page = self.add()

    def add(self, content=None, **names):
        page = self.pdf.add_blank_page(page_size=(400, 400)).obj
        page.Resources = Dictionary(Font=Dictionary(F1=self.font), XObject=Dictionary())
        for name, thing in names.items():
            page.Resources.XObject[f"/{name}"] = thing
        if content:
            page.Contents = self.pdf.make_stream(content)
        return page

    def picture(self, data, w=64, h=64, **more):
        return self.pdf.make_stream(
            data, Type=Name.XObject, Subtype=Name.Image, Width=w, Height=h,
            ColorSpace=Name.DeviceRGB, BitsPerComponent=8, Filter=Name.DCTDecode, **more)

    def block(self, content, box=(0, 0, 400, 400), **more):
        return self.pdf.make_stream(content, Type=Name.XObject, Subtype=Name.Form,
                                    BBox=list(box), **more)

    def show(self, content, **names):
        for name, thing in names.items():
            self.page.Resources.XObject[f"/{name}"] = thing
        self.page.Contents = self.pdf.make_stream(content + TEXT)
        return self

    def data(self):
        buf, modes = io.BytesIO(), pikepdf.ObjectStreamMode
        self.pdf.save(buf, object_stream_mode=modes.generate if self.packed else modes.disable)
        return buf.getvalue()


def chosen(doc, kinds=("picture", "shape")):
    return key_of(next(i for i in scene(doc, 0).items if i.kind in kinds))


def swap(doc, **more):
    return doc.arrange("replace_picture", 0, key=chosen(doc), picture=pictures.load(photo(60, 60)),
                       **more)


def delete(doc):
    return doc.arrange("remove", 0, keys=[chosen(doc)], lines=[])


def everything(data):
    """All that is in a file, also unpacked."""
    out = [data]
    with pikepdf.open(io.BytesIO(data)) as pdf:
        for o in pdf.objects:
            if isinstance(o, pikepdf.Stream):
                out += [o.stream_dict.unparse(resolved=True), o.read_raw_bytes()]
                try:
                    out.append(o.read_bytes())
                except pikepdf.PdfError:
                    pass
            elif isinstance(o, pikepdf.Object):
                out.append(o.unparse(resolved=True))
    return b"\n".join(out)


def clean(doc):
    rep = compare(doc.base, doc.output(), doc.state.touched, shared=doc.shared_changes())
    assert rep.clean, (rep.outside, rep.problems, rep.unsure)


# -- what stays behind

def alone(m):
    return m.show(SHOW, Im=m.picture(noise())), [noise()]


def in_a_block(m):
    held = Dictionary(XObject=Dictionary(Im=m.picture(noise())))
    return m.show(b"q 1 0 0 1 50 200 cm /Fm Do Q", Fm=m.block(
        b"q 120 0 0 120 0 0 cm /Im Do Q", (0, 0, 200, 200), Resources=held)), [noise()]


def in_a_frame(m):
    held = Dictionary(XObject=Dictionary(Im=m.picture(noise())))
    return m.show(b"q 120 0 0 120 50 200 cm /Fm Do Q", Fm=m.block(
        b"q 0.5 0 0 1 0.25 0 cm /Im Do Q", (0, 0, 1, 1), Resources=held)), [noise()]


def in_the_block_of_a_page(m):
    held = Dictionary(XObject=Dictionary(Im=m.picture(noise())), Font=Dictionary(F1=m.font))
    m.show(b"/Fm Do", Fm=m.block(SHOW + b" 0 0 1 rg 20 20 30 30 re f" + TEXT, Resources=held))
    return m, [noise()]


def in_strips(m):
    parts = [noise(k, 64, 16) for k in range(4)]
    return m.show(b"\n".join(b"q 120 0 0 30 50 %d cm /S%d Do Q" % (290 - 30 * k, k)
                             for k in range(4)),
                  **{f"S{k}": m.picture(d, 64, 16) for k, d in enumerate(parts)}), parts


def under_a_name_with_a_space(m):
    return m.show(SHOW.replace(b"/Im", b"/Im#201"), **{"Im 1": m.picture(noise())}), [noise()]


def with_what_belongs_to_it(m):
    said = m.pdf.make_stream(b"<x>camera serial 991</x>", Type=Name.Metadata, Subtype=Name.XML)
    m.page.Thumb = m.picture(noise(3, 32, 32), 32, 32)
    m.show(SHOW, Im=m.picture(noise(), Metadata=said, Alternates=Array([
        Dictionary(Image=m.picture(noise(2)), DefaultForPrinting=False)])))
    return m, [noise(), noise(2), noise(3, 32, 32), b"camera serial 991"]


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("act", [swap, delete])
@pytest.mark.parametrize("make", [alone, in_a_block, in_a_frame, in_the_block_of_a_page, in_strips,
                                  under_a_name_with_a_space, with_what_belongs_to_it])
def test_an_old_picture_leaves_the_file(make, act, packed):
    made, old = make(Made(packed))
    if act is swap and make is in_a_block:
        pytest.skip("a block of another size than its picture is a drawing")
    doc = Document(made.data())
    assert all(d in everything(doc.base) for d in old)
    plan = act(doc)
    assert not plan.left and not any(d in everything(doc.output()) for d in old)
    clean(doc)
    doc.undo()
    assert doc.output() == doc.base


def test_a_deleted_drawing_leaves_with_its_pictures():
    m = Made()
    held = Dictionary(XObject=Dictionary(Im=m.picture(noise())))
    m.show(b"q 1 0 0 1 50 200 cm /Fm Do Q", Fm=m.block(
        b"q 60 0 0 60 10 10 cm /Im Do Q 0 0 1 rg 80 20 30 30 re f % secret", (0, 0, 120, 80),
        Resources=held))
    doc = Document(m.data())
    assert not delete(doc).left
    left = everything(doc.output())
    assert noise() not in left and b"secret" not in left
    clean(doc)


def test_an_older_state_of_the_file_does_not_keep_a_picture():
    first = Document(alone(Made())[0].data())
    M.set_field(first, next(r for r in M.rows(M.read(first)) if r.key == "Title"), "A title")
    num = first.pdf.pages[0].obj.objgen[0]
    data, body = first.base, first.raw.object(num).body
    at, end = len(data) + 1, int(data[data.rindex(b"startxref") + 9:].split()[0])
    new = b"\n%d 0 obj\n%s\nendobj\n" % (num, body)
    data += new + b"xref\n%d 1\n%010d 00000 n \ntrailer\n<</Size %d/Root %d 0 R/Prev %d>>\nstartxref\n" \
        b"%d\n%%%%EOF\n" % (num, at, first.raw.size, first.pdf.Root.objgen[0], end, at + len(new) - 1)
    assert RawFile(data).older_states() == 1
    for act in (swap, delete):
        doc = Document(data)
        assert not act(doc).left and noise() not in everything(doc.output())


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("where", ["page", "note", "block", "same names"])
def test_a_picture_that_is_needed_elsewhere_stays_and_the_app_says_so(where, packed):
    m = alone(Made(packed))[0]
    pic = m.page.Resources.XObject.Im
    if where == "page":
        m.add(SHOW, Im=pic)
    elif where == "note":
        m.page.Annots = Array([m.pdf.make_indirect(Dictionary(
            Type=Name.Annot, Subtype=Name.Stamp, Rect=[250, 20, 350, 120], F=4,
            AP=Dictionary(N=m.block(b"q 100 0 0 100 0 0 cm /X Do Q", (0, 0, 100, 100), Resources=(
                Dictionary(XObject=Dictionary(X=pic)))))))])
    else:           # a block on another page draws it, from its own names or from shared ones
        held = Dictionary(XObject=Dictionary(Im=pic))
        if where == "same names":
            held = m.page.Resources = m.pdf.make_indirect(m.page.Resources)
        m.add(b"/Fm Do", Fm=m.block(SHOW + b" 9 9 9 9 re f", Resources=held))
    doc = Document(m.data())
    for act in (swap, delete):
        assert "still stored" in act(doc).left
        assert noise() in everything(doc.output())
        clean(doc)
        doc.undo()


def test_pages_that_cannot_be_looked_through_keep_their_picture():
    m = alone(Made())[0]
    page = m.add(None, Im=m.page.Resources.XObject.Im)
    blank = m.pdf.make_stream(b"")
    pack = zlib.compressobj(1)
    blank.write(b"".join(pack.compress(bytes(1 << 20)) for _ in range(66)) + pack.flush(),
                filter=Name.FlateDecode)
    page.Contents = Array([blank] * 8)
    doc = Document(m.data())
    assert pictures.shown_on(doc, 0, chosen(doc)) == ([0], False)
    assert "still stored" in delete(doc).left


def test_the_file_is_searched_once_however_many_strips_there_are(monkeypatch):
    m, n = Made(), 300
    m.show(b"\n".join(b"q 300 0 0 1 50 %d cm /S%d Do Q" % (390 - k, k) for k in range(n)),
           **{f"S{k}": m.picture(noise(0, 8, 8), 8, 8) for k in range(n)})
    doc, searches = Document(m.data()), []
    find = RawFile.mentions
    monkeypatch.setattr(RawFile, "mentions", lambda *a: searches.append(1) or find(*a))
    delete(doc)
    assert len(searches) == 1 and noise(0, 8, 8) not in everything(doc.output())


# -- what a picture may ask for

def passes(w, h, count):
    """A gray JPEG in many passes; each is short and makes a reader visit every pixel."""
    left, bits = ((w + 7) // 8) * ((h + 7) // 8), ""
    while left > 0:
        run = max(min(left, 32767), 16384)
        bits += "0" + format(run - 16384, "014b")
        left -= run
    bits += "1" * (-len(bits) % 8)
    part = int(bits, 2).to_bytes(len(bits) // 8, "big").replace(b"\xff", b"\xff\0")
    out = b"\xff\xd8" + seg(0xDB, b"\0" + b"\1" * 64) \
        + seg(0xC2, struct.pack(">BHHB", 8, h, w, 1) + b"\1\x11\0") \
        + seg(0xC4, b"\0\1" + bytes(16)) + seg(0xC4, b"\x10\1" + bytes(15) + b"\xe0")
    return out + (seg(0xDA, b"\1\1\x10\1\x3f\x10") + part) * count + b"\xff\xd9"


def seg(marker, body):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(body) + 2) + body


def canvas(w, h):
    buf = io.BytesIO()
    small = [Image.new("RGBA", (16, 16), (k, 2, 3, 4)) for k in (1, 9)]
    small[0].save(buf, "WEBP", lossless=True, save_all=True, append_images=small[1:])
    data = bytearray(buf.getvalue())
    at = data.index(b"VP8X") + 12
    data[at:at + 6] = (w - 1).to_bytes(3, "little") + (h - 1).to_bytes(3, "little")
    return bytes(data)


def tiff(tags, data=b""):
    entry = b"".join(struct.pack("<HHI", t, k, 1) + struct.pack("<HH" if k == 3 else "<I", *(
        (v, 0) if k == 3 else (v,))) for t, k, v in sorted(tags))
    return b"II*\0" + struct.pack("<I", 8 + len(data)) + data + struct.pack("<H", len(tags)) \
        + entry + bytes(4)


def large(mode, w, h, kind="PNG"):
    """A file that says it is large and holds almost nothing."""
    if kind == "TIFF":
        return tiff([(256, 4, w), (257, 4, h), (258, 3, 32), (259, 3, 8), (262, 3, 1), (273, 4, 8),
                     (277, 3, 1), (278, 4, h), (279, 4, 9), (339, 3, 3)], zlib.compress(bytes(9)))
    chunk = lambda k, b: struct.pack(">I", len(b)) + k + b + struct.pack(">I", zlib.crc32(k + b))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, mode, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(bytes(99))) + chunk(b"IEND", b"")


@pytest.mark.parametrize("data", [
    passes(12000, 10000, 100), canvas(12000, 9000), canvas(16383, 16383),
    tiff([(256, 4, 100), (257, 4, 100), (258, 3, 8), (259, 3, 8), (262, 3, 1), (277, 3, 1),
          (322, 4, 40000), (323, 4, 40000), (324, 4, 8), (325, 4, 9)], zlib.compress(bytes(9))),
    large(6, 12000, 10000), large(2, 12000, 10000), large(0, 12000, 10000, "TIFF")],
    ids=["passes", "webp", "largest webp", "tile", "rgba", "rgb", "float"])
def test_small_files_that_ask_for_very_much_are_refused(data):
    assert len(data) < 40_000
    with pytest.raises(EditError, match="too (many pixels|long to read)"):
        pictures.load(data)


def test_a_jpeg_in_a_dozen_passes_is_fine():
    assert pictures.load(passes(800, 600, 12))["width"] == 800


@pytest.mark.parametrize("mode, kind", [
    ("1", "PNG"), ("L", "PNG"), ("LA", "PNG"), ("P", "PNG"), ("RGB", "PNG"), ("RGBA", "PNG"),
    ("I;16", "PNG"), ("I;16", "TIFF"), ("I;16B", "TIFF"), ("F", "TIFF"), ("I", "TIFF"),
    ("CMYK", "TIFF"), ("CMYK", "JPEG"), ("L", "JPEG"), ("P", "GIF")])
def test_every_kind_of_pixels_looks_the_same_in_the_pdf(mode, kind):
    wide, high = 90, 700            # more rows than are worked on at a time
    ramp = np.add.outer(np.arange(high) * 255 // high, np.arange(wide)) % 256
    if mode in ("I;16", "I;16B"):
        img = Image.fromarray((ramp * 257).astype("<u2" if mode == "I;16" else ">u2"))
    elif mode in ("F", "I"):
        img = Image.fromarray(ramp.astype(np.float32 if mode == "F" else np.int32))
    else:
        img = Image.fromarray(ramp.astype(np.uint8)).convert("RGB").convert(mode)
    buf = io.BytesIO()
    img.save(buf, kind, **{"quality": 95} if kind == "JPEG" else {})
    doc = Document(pictured())
    doc.arrange("replace_picture", 0, key=chosen(doc), picture=pictures.load(buf.getvalue()))
    seen = Image.open(io.BytesIO(pictures.save(doc, 0, chosen(doc))[1]))
    assert seen.size == (wide, high)
    want = np.asarray(img.convert("RGB")) if mode not in ("I;16", "I;16B", "F", "I") \
        else np.repeat(ramp[:, :, None], 3, 2)
    off = np.abs(np.asarray(seen.convert("RGB")).astype(int) - want)
    # What shows PDFs turns ink into light in its own way, which is not as simple as Pillow's.
    assert np.percentile(off, 99) <= (60 if mode == "CMYK" else 4 if kind == "JPEG" else 1)


# -- what a picture brings along

def profile(own=True, version=2):
    made = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    count = int.from_bytes(made[128:132], "big")
    parts = [(t, bytes(made[at:at + n])) for t, at, n in struct.iter_unpack(
        ">4sII", made[132:132 + 12 * count]) if t not in (b"desc", b"cprt")]
    parts += [(b"desc", b"desc" + bytes(4) + struct.pack(">I", 12) + b"MARK_SCREEN\0" + bytes(78)),
              (b"cprt", b"text" + bytes(4) + b"MARK_RIGHTS\0")]
    if own:
        parts.append((b"mmod", b"mmod" + bytes(4) + b"MARK_SERIAL"))
    table, body = b"", b""
    for tag, data in parts:
        table += struct.pack(">4sII", tag, 132 + 12 * len(parts) + len(body), len(data))
        body += data + bytes(-len(data) % 4)
    head = made[:128].replace(b"sRGB", bytes(4))
    head[8], head[48:52] = version, b"MARK"
    out = head + struct.pack(">I", len(parts)) + table + body
    out[:4] = struct.pack(">I", len(out))
    return bytes(out)


def marked_jpeg():
    base = photo(60, 30, quality=90, icc_profile=profile())
    small = b"\xff\xd8" + seg(0xFE, b"MARK_IN_THUMB") + photo(8, 8)[2:]
    exif = Image.Exif()
    exif[0x010F] = "MARK_MAKER"
    parts = [seg(0xE0, b"JFIF\0\1\1\0\0\1\0\1\4\4" + b"MARK_JFIF".ljust(48)), seg(0xE0, b"JFXX\0\x10" + small),
             seg(0xE1, exif.tobytes()), seg(0xED, b"Photoshop 3.0\0MARK_IPTC"), seg(0xFE, b"MARK_NOTE"),
             seg(0xE2, b"MPF\0MARK_MPF"), seg(0xE2, b"FPXR\0MARK_FLASH"),
             seg(0xEE, b"Adobe\0\x64\0\0\0\0\1MARK_REST"), seg(0xE5, b"MARK_APP5")]
    return base[:2] + b"".join(parts) + base[4 + int.from_bytes(base[4:6], "big"):] + b"MARK_END"


def marked_png(mode="RGB"):
    info, buf = PngImagePlugin.PngInfo(), io.BytesIO()
    info.add_text("Author", "MARK_TEXT")
    Image.new(mode, (60, 30), (1, 2, 3, 4)[:len(mode)]).save(
        buf, "PNG", pnginfo=info, icc_profile=profile())
    data, late = buf.getvalue(), b"MARK_BEHIND"
    at = data.index(b"IEND") - 4
    return data[:at] + struct.pack(">I", len(late)) + b"IDAT" + late + struct.pack(
        ">I", zlib.crc32(b"IDAT" + late)) + data[at:] + b"MARK_END"


@pytest.mark.parametrize("data", [marked_jpeg(), marked_png(), marked_png("RGBA")],
                         ids=["jpeg", "png", "png with transparency"])
def test_nothing_private_comes_along_with_a_picture(data):
    doc = Document(pictured())
    doc.arrange("replace_picture", 0, key=chosen(doc), picture=pictures.load(data))
    assert not re.findall(rb"MARK_?\w*", everything(doc.output()))
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        assert any("/Alternate" in o for o in pdf.objects if isinstance(o, pikepdf.Stream))
    clean(doc)


@pytest.mark.parametrize("version", [2, 4])
def test_a_plain_profile_means_the_same_colours(version):
    old, usual = profile(True, version), profile(False, version)
    assert M.plain_profile(usual) == usual
    new = M.plain_profile(old)
    assert b"MARK" not in new and int.from_bytes(new[:4], "big") == len(new)
    img = Image.effect_noise((64, 64), 90).convert("RGB")
    to = ImageCms.createProfile("LAB")
    seen = [ImageCms.applyTransform(img, ImageCms.buildTransform(
        ImageCms.ImageCmsProfile(io.BytesIO(p)), to, "RGB", "LAB")).tobytes() for p in (old, new)]
    assert seen[0] == seen[1]
    assert M.plain_profile(b"") is None and M.plain_profile(old[:200]) is None


# -- saving one

def test_what_is_saved_is_a_picture():
    for body, way in ((b"\xff\xd8MZ\x90\0 not a picture", Name.DCTDecode),
                      (b"\0\0\0\x0cjP  <html>", Name.JPXDecode)):
        m = Made()
        pic = m.picture(body)
        pic.write(body, filter=way)
        doc = Document(m.show(SHOW, Im=pic).data())
        try:
            end, data = pictures.save(doc, 0, chosen(doc))
        except EditError:
            continue
        assert end == ".png" and data[:8] == b"\x89PNG\r\n\x1a\n"


def test_a_photo_that_is_packed_again_is_saved_as_it_was():
    m, photo_ = Made(), noise()
    pic = m.picture(photo_)
    pic.write(zlib.compress(photo_.hex().encode() + b">"),
              filter=Array([Name.FlateDecode, Name.ASCIIHexDecode, Name.DCTDecode]))
    doc = Document(m.show(SHOW, Im=pic).data())
    assert pictures.save(doc, 0, chosen(doc)) == (".jpg", photo_)
    pack = zlib.compressobj(9)
    pic.write(b"".join(pack.compress(b"z" * (1 << 20)) for _ in range(20)) + pack.flush(),
              filter=Array([Name.FlateDecode, Name.ASCII85Decode, Name.DCTDecode]))
    doc = Document(m.data())
    with pytest.raises(EditError):
        pictures.save(doc, 0, chosen(doc))


# -- metadata

def test_a_date_with_many_spaces_opens_at_once():
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        pdf.docinfo["/ModDate"] = "D:2020" + " " * 200_000 + "x"
        buf = io.BytesIO()
        pdf.save(buf, fix_metadata_version=False)
    with quick():
        rows = M.rows(M.read(Document(buf.getvalue())))
    assert next(r for r in rows if r.key == "ModDate").info.startswith("D:2020 ")
    assert M.parse_date("D:20200102030405 +05'30'").utcoffset().total_seconds() == 19800


def test_a_version_that_does_not_exist_is_not_imported():
    doc, key = Document(standard()), "File: PDF version"
    for data in (b"%PDF-12.345" + standard()[8:], b"%PDF-9.9" + standard()[8:]):
        source = M.read_pdf(data)
        assert key not in {i.row.key for i in M.import_plan(M.read(doc), source)}
        M.import_fields(doc, source, [key])
        assert doc.output() == doc.base
