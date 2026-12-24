"""Rendering and text extraction through PDFium."""
from __future__ import annotations

import ctypes
import io
import math

import numpy as np
import pikepdf
import pypdfium2 as pdfium
import pypdfium2.raw as raw

MOST_PIXELS = 64_000_000        # of one picture; more than any screen shows


def fitting(page, scale: float, most: int = MOST_PIXELS) -> float:
    """The scale, or the largest one at which a page of absurd size still fits in memory."""
    w, h = page.get_size()
    if not (0 < w < 1e7 and 0 < h < 1e7):
        return min(scale, 1e-4)
    return min(scale, math.sqrt(most / (w * h)))


def open_pdf(data: bytes) -> pdfium.PdfDocument:
    pdf = pdfium.PdfDocument(data)
    try:
        pdf.init_forms()
    except pdfium.PdfiumError:
        pass
    return pdf


def image(page, scale: float) -> np.ndarray:
    """Page as an H x W x 3 RGB array. Its scale is fitting(page, scale)."""
    if min(page.get_size()) <= 0:       # its visible area lies beside the page
        return np.full((1, 1, 3), 255, np.uint8)
    scale = fitting(page, scale)
    bmp = page.render(scale=scale, rev_byteorder=True)
    arr = bmp.to_numpy()[:, :, :3]
    return np.ascontiguousarray(arr)


def alone(data: bytes, scale: float):
    """The first page of a file as a picture on which nothing is drawn where the page is empty."""
    page = pdfium.PdfDocument(data)[0]
    bmp = page.render(scale=scale, fill_color=(0, 0, 0, 0), rev_byteorder=True,
                      maybe_alpha=False, force_bitmap_format=raw.FPDFBitmap_BGRA)
    return bmp.to_pil().convert("RGBA")


def strip(page, scale: float, top: float, bottom: float) -> tuple[int, np.ndarray]:
    """(first row, pixels) of the rows of image() from top to bottom, without drawing the rest."""
    h = page.get_size()[1]
    if min(page.get_size()) <= 0:
        return 0, image(page, scale)
    rows = math.ceil(h * scale)
    top, bottom = max(0, math.floor(top)), min(rows, math.ceil(bottom))
    # The library rounds a crop up to whole pixels, so ask for a little less than that.
    crop = [max(0.0, (px - 0.25) / scale) for px in (rows - bottom, top)]
    bmp = page.render(scale=scale, rev_byteorder=True, crop=(0, crop[0], 0, crop[1]))
    return top, np.ascontiguousarray(bmp.to_numpy()[:, :, :3])


def smaller(page, scale: float, top: int = 0, bottom: int | None = None) -> np.ndarray:
    """What image() and strip() show, with the whole page drawn one pixel smaller.

    What stands on the edge of a pixel falls to one side or the other when its place differs by a
    rounding. In this picture, the edges of the pixels are elsewhere on the page.
    """
    w, h = (max(1, math.ceil(v * scale) - 1) for v in page.get_size())
    rows = max(1, min(h, h if bottom is None else bottom) - top)
    bmp = pdfium.PdfBitmap.new_native(w, rows, raw.FPDFBitmap_BGR, rev_byteorder=True)
    bmp.fill_rect((255, 255, 255, 255), 0, 0, w, rows)
    how = (bmp, page, 0, -top, w, h, 0, raw.FPDF_ANNOT | raw.FPDF_REVERSE_BYTE_ORDER)
    raw.FPDF_RenderPageBitmap(*how)
    if page.formenv:
        raw.FPDF_FFLDraw(page.formenv, *how)
    return np.ascontiguousarray(bmp.to_numpy())


def point(page, x: float, y: float) -> tuple[float, float]:
    """Page-space point to points from the top left of the page as it is shown."""
    w, h = page.get_size()
    a, b = ctypes.c_int(), ctypes.c_int()
    raw.FPDF_PageToDevice(page, 0, 0, round(w * 512), round(h * 512), 0, x, y, a, b)
    return a.value / 512, b.value / 512


def from_device(page, x: float, y: float) -> tuple[float, float]:
    """The reverse of point()."""
    w, h = page.get_size()
    a, b = ctypes.c_double(), ctypes.c_double()
    raw.FPDF_DeviceToPage(page, 0, 0, round(w * 512), round(h * 512), 0, round(x * 512),
                          round(y * 512), a, b)
    return a.value, b.value


def to_device(page, box, scale: float):
    """Page-space box to (left, top, right, bottom) pixels, as image() draws it."""
    w, h = page.get_size()
    w, h = max(1, round(w * scale)), max(1, round(h * scale))
    pts = []
    for x, y in ((box[0], box[1]), (box[2], box[3]), (box[0], box[3]), (box[2], box[1])):
        a, b = ctypes.c_int(), ctypes.c_int()
        # A larger virtual device keeps sub-pixel precision.
        raw.FPDF_PageToDevice(page, 0, 0, w * 64, h * 64, 0, x, y, a, b)
        pts.append((a.value / 64, b.value / 64))
    xs, ys = zip(*pts)
    return min(xs), min(ys), max(xs), max(ys)


def glyphs(font: pikepdf.Object, codes: list[bytes]) -> dict:
    """{code: (advance, (left, bottom, right, top))} as PDFium draws this font's letters.

    In thousandths of the type size. The font is put on a page of its own, so this works for
    every kind of font, also those that are not in the file and get a stand-in.
    """
    out = pikepdf.new()
    page = out.add_blank_page(page_size=(100, 100)).obj
    page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F=_copied(out, font)))
    # Each letter once alone and once twice in a row: the difference is its advance.
    page.Contents = out.make_stream(b"BT /F 1000 Tf " + b"".join(
        b"1 0 0 1 0 0 Tm <%s> Tj 1 0 0 1 0 0 Tm <%s> Tj " % (t, t + t)
        for t in (c.hex().encode() for c in codes)) + b"ET")
    buf = io.BytesIO()
    out.save(buf, compress_streams=False, stream_decode_level=pikepdf.StreamDecodeLevel.none)
    pdf = pdfium.PdfDocument(buf.getvalue())
    try:
        page, boxes = pdf[0], []
        f = [ctypes.c_float() for _ in range(4)]
        for i in range(raw.FPDFPage_CountObjects(page)):
            raw.FPDFPageObj_GetBounds(raw.FPDFPage_GetObject(page, i), *f)
            boxes.append(tuple(v.value for v in f))
    finally:
        pdf.close()
    if len(boxes) != 2 * len(codes):
        return {}
    return {c: (b[2] - a[2], a) for c, a, b in zip(codes, boxes[::2], boxes[1::2])}


def _copied(out: pikepdf.Pdf, value):
    """A value of another file for use in this one."""
    if not isinstance(value, pikepdf.Object):
        return value
    if value.is_indirect:
        return out.copy_foreign(value)
    if isinstance(value, pikepdf.Dictionary):
        return pikepdf.Dictionary({k: _copied(out, value[k]) for k in value.keys()})
    if isinstance(value, pikepdf.Array):
        return pikepdf.Array([_copied(out, v) for v in value])
    return value


def origins(page) -> list[tuple[float, float]]:
    """Where PDFium puts every letter of the page, in page space."""
    tp, out = page.get_textpage(), []
    x, y = ctypes.c_double(), ctypes.c_double()
    try:
        for i in range(tp.count_chars()):
            if not raw.FPDFText_IsGenerated(tp, i) and raw.FPDFText_GetCharOrigin(tp, i, x, y):
                out.append((x.value, y.value))
    finally:
        tp.close()
    return out


def text(page) -> str:
    tp = page.get_textpage()
    try:
        return tp.get_text_range().replace("\r\n", "\n")
    finally:
        tp.close()
