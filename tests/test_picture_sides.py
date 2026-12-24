"""Pictures come out, and go in, the way round and in the colours that the reader sees them."""
import io

import numpy as np
import pikepdf
import pytest
from PIL import Image, ImageDraw
from test_objects import clean, near, things

from samesamepdf import pictures, render
from samesamepdf.arrange import key_of
from samesamepdf.document import Document

RED, BLUE = (200, 0, 0), (0, 0, 200)
T = Image.Transpose


def marked(w=120, h=60) -> Image.Image:
    """A picture with a red corner at the upper left and a blue one at the lower right."""
    im = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, w // 3, h // 3), fill=RED)
    d.rectangle((w - w // 3, h - h // 3, w - 1, h - 1), fill=BLUE)
    return im


def page(parts, rotate=0, size=(300, 200), above=False) -> bytes:
    """parts: [(picture, matrix)]; above: the page takes how it is shown from the pages above it."""
    pdf = pikepdf.new()
    pg = pdf.add_blank_page(page_size=size).obj
    names, content = pikepdf.Dictionary(), []
    for k, (im, m) in enumerate(parts):
        names[f"/X{k}"] = pdf.make_stream(im.tobytes(), Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image,
                                          Width=im.width, Height=im.height, BitsPerComponent=8,
                                          ColorSpace=pikepdf.Name.DeviceRGB)
        content.append(b"q %s cm /X%d Do Q" % (m, k))
    pg.Resources = pikepdf.Dictionary(XObject=names)
    pg.Contents = pdf.make_stream(b"\n".join(content))
    if rotate:
        (pdf.Root.Pages if above else pg).Rotate = rotate
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


def shown(data: bytes) -> np.ndarray:
    return render.image(render.open_pdf(data)[0], 1)[:, :, :3].astype(int)


def corner(im: Image.Image) -> tuple:
    a = np.array(im.convert("RGB")).astype(int)
    return tuple(a[4, 4]), tuple(a[-5, -5])


UPRIGHT = {
    "plain": page([(marked(), b"120 0 0 60 50 70")]),
    "stored bottom up": page([(marked().transpose(T.FLIP_TOP_BOTTOM), b"120 0 0 -60 50 130")]),
    "stored from the right": page([(marked().transpose(T.FLIP_LEFT_RIGHT), b"-120 0 0 60 170 70")]),
    "stored sideways": page([(marked().transpose(T.ROTATE_90), b"60 0 0 120 100 40")], 90),
    "turned where it is drawn": page([(marked(), b"0 120 -60 0 160 40")], 90),
    "page upside down": page([(marked(), b"-120 0 0 -60 170 130")], 180),
    "page turned left": page([(marked(), b"0 -120 60 0 100 160")], 270),
    "turned by the pages above": page([(marked(), b"0 120 -60 0 160 40")], 90, above=True),
}


@pytest.mark.parametrize("way", UPRIGHT)
def test_a_picture_is_saved_and_replaced_as_it_is_seen(way):
    doc = Document(UPRIGHT[way])
    before, key = shown(doc.base), key_of(things(doc, "picture")[0])
    end, data = pictures.save(doc, 0, key)
    im = Image.open(io.BytesIO(data))
    assert im.size == (120, 60) and corner(im) == (RED, BLUE)
    new = io.BytesIO()
    marked(240, 120).save(new, "PNG")
    doc.arrange("replace_picture", 0, key=key, picture=pictures.load(new.getvalue()))
    after = shown(doc.output())
    assert after.shape == before.shape and np.abs(after - before).max(2).mean() < 2
    assert corner(Image.open(io.BytesIO(pictures.save(doc, 0, key_of(things(doc, "picture")[0]))[1]))) == (
        RED, BLUE)
    clean(doc)


def test_a_picture_turned_on_purpose_stays_turned():
    doc = Document(page([(marked(), b"0 120 -60 0 160 40")]))
    before = shown(doc.base)
    new = io.BytesIO()
    marked(240, 120).save(new, "PNG")
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]), picture=pictures.load(new.getvalue()))
    assert np.abs(shown(doc.output()) - before).max(2).mean() < 2


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_a_picture_in_strips_is_saved_as_it_is_seen(rotate):
    im, parts = marked(120, 60), []
    for k in range(4):
        strip = im.crop((0, 15 * k, 120, 15 * k + 15))
        x, y = 50, 130 - 15 * (k + 1)                  # where it is for the reader, from the lower left
        m = {0: (120, 0, 0, 15, x, y), 90: (0, 120, -15, 0, 300 - y, x), 180: (-120, 0, 0, -15, 300 - x, 200 - y),
             270: (0, -120, 15, 0, y, 200 - x)}[rotate]
        parts.append((strip, b"%d %d %d %d %d %d" % m))
    doc = Document(page(parts, rotate))
    found = things(doc, "picture")
    assert len(found) == 1 and len(found[0].pieces) == 4
    end, data = pictures.save(doc, 0, key_of(found[0]))
    out = Image.open(io.BytesIO(data)).convert("RGB")
    assert out.size == (120, 60) and corner(out) == (RED, BLUE)
    assert np.abs(np.array(out).astype(int) - np.array(im)).max(2).mean() < 4


def in_ink(color=(0, 255, 255, 0), way="jpeg") -> bytes:
    """A page with a photo in the four colours of a printer, as print shops store them."""
    im, pdf, buf = Image.new("CMYK", (64, 32), color), pikepdf.new(), io.BytesIO()
    pg = pdf.add_blank_page(page_size=(300, 200)).obj
    im.save(buf, "JPEG", quality=95)
    data, more = (buf.getvalue(), {"Filter": pikepdf.Name.DCTDecode}) if way == "jpeg" else (im.tobytes(), {})
    pg.Resources = pikepdf.Dictionary(XObject=pikepdf.Dictionary(X=pdf.make_stream(
        data, Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image, Width=64, Height=32, BitsPerComponent=8,
        ColorSpace=pikepdf.Name.DeviceCMYK, **more)))
    pg.Contents = pdf.make_stream(b"q 128 0 0 64 50 70 cm /X Do Q")
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


@pytest.mark.parametrize("way", ["jpeg", "plain"])
@pytest.mark.parametrize("color", [(0, 255, 255, 0), (255, 60, 0, 0), (0, 0, 0, 200)])
def test_a_photo_in_printer_colours_keeps_its_look(way, color):
    doc = Document(in_ink(color, way))
    end, data = pictures.save(doc, 0, key_of(things(doc, "picture")[0]))
    im = Image.open(io.BytesIO(data))
    assert end == ".png" and im.mode in ("RGB", "L")
    on_page = shown(doc.base)[200 - 100, 100]
    assert near(im.convert("RGB").getpixel((30, 15)), on_page, 3)
