"""Letters that are drawn as shapes, with invisible text on top of them.

Programs without a bold version of a font make one this way: they draw the thickened letters as
shapes and put the text on them, unseen, so that it can still be selected. Page 1 of the sample
was written by such a program, and page 2 is what the same program draws for the edited text.
"""
import io
from pathlib import Path

import numpy as np
import pikepdf
import pytest
from conftest import standard
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from samesamepdf import render
from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.verify import compare

SAMPLE = (Path(__file__).parent / "data" / "bold-as-shapes.pdf").read_bytes()
EDITS = [("24 September 2024", "24 December 2024"), ("Room 12, North wing", "Room 21, North wing"),
         ("Normal text with some bold words inside it.",
          "Normal text with some cold words inside it."),
         ("Underlined heading", "Underlined headings"), ("Slanted date", "Planted data")]


def line_of(doc, text, page=0):
    return next(x for x in doc.page_text(page).lines if x.text == text)


def ink(data, page=0):
    with render.pdfium.PdfDocument(data) as pdf:
        return 255 - np.asarray(pdf[page].render(scale=4).to_pil().convert("L")).astype(int)


def rows(picture, k):
    """The part of a drawn page around one of its lines."""
    return picture[(15 + 30 * k) * 4:(40 + 30 * k) * 4]


def with_mode_3(data):
    """The same page, with text that is invisible by its mode and not by its opacity."""
    with pikepdf.open(io.BytesIO(data)) as pdf:
        page, out = pdf.pages[0], io.BytesIO()
        clear = next(k for k, g in page.Resources.ExtGState.items() if g.get("/ca") == 0)
        content = page.Contents.read_bytes().replace(
            clear.encode() + b" gs\nBT", b"BT 3 Tr").replace(b"ET", b"0 Tr ET")
        page.Contents = pdf.make_stream(content)
        pdf.save(out)
        return out.getvalue()


def scanned():
    """A page that is one picture, with invisible text from text recognition on it."""
    with render.pdfium.PdfDocument(standard()) as pdf:
        picture = pdf[0].render(scale=2).to_pil()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(400, 400), invariant=1)
    c.drawImage(ImageReader(picture), 0, 0, 400, 400)
    t = c.beginText(40, 350)
    t.setFont("Helvetica", 14)
    t.setTextRenderMode(3)
    t.textOut("Statement for March (page one)")
    c.drawText(t)
    c.save()
    return buf.getvalue()


@pytest.mark.parametrize("data", [SAMPLE, with_mode_3(SAMPLE)], ids=["opacity", "mode"])
@pytest.mark.parametrize("k", range(5))
def test_what_is_seen_changes_with_the_text(data, k):
    old, new = EDITS[k]
    doc = Document(data)
    doc.edit_text(0, line_of(doc, old).index, new)
    out = doc.output()
    assert line_of(Document(out), new)
    now, was, wanted = (rows(ink(*x), k) for x in ((out,), (data,), (SAMPLE, 1)))
    assert np.abs(was - wanted).max() > 150         # otherwise this proves nothing
    assert (np.abs(now - wanted) > 90).sum() <= 0.01 * (wanted > 90).sum()
    assert compare(data, out, doc.state.touched).clean


def test_letters_that_stay_keep_their_drawing():
    doc = Document(SAMPLE)
    doc.edit_text(0, line_of(doc, "24 September 2024").index, "24 2024")
    now, was = rows(ink(doc.output()), 0), rows(ink(SAMPLE), 0)
    assert (now[:, :38 * 4] == was[:, :38 * 4]).all()       # the first number
    assert not now[:, 85 * 4:].any() and was[:, 85 * 4:].any()


def test_words_without_letters_leave_no_drawing():
    doc = Document(SAMPLE)
    doc.edit_text(0, line_of(doc, EDITS[2][0]).index, "Normal text with inside it.")
    content = doc.pdf.pages[0].Contents.objgen[0]
    assert len(doc.stream_data(content)) < len(Document(SAMPLE).stream_data(content))
    end = line_of(Document(doc.output()), "Normal text with inside it.").x1
    assert end < 200 and line_of(Document(SAMPLE), EDITS[2][0]).x1 > 250
    assert not rows(ink(doc.output()), 2)[:, round(end + 2) * 4:].any()


def test_a_letter_with_an_accent_is_drawn_with_it():
    """Such a letter is put together from two others in the font."""
    doc = Document(SAMPLE)
    doc.edit_text(0, line_of(doc, "Underlined heading").index, "Underlined h\u00e9ading")
    line = line_of(Document(doc.output()), "Underlined h\u00e9ading")
    x0, x1 = next((round(4 * c.x0), round(4 * c.x1)) for c in line.chars if c.text == "\u00e9")
    above = slice(round(4 * (120 - 0.78 * 14)), round(4 * (120 - 0.58 * 14)))
    assert (ink(doc.output())[above, x0:x1] > 90).sum() > 20
    assert not (ink(SAMPLE)[above, x0:x1] > 90).any()


def test_the_check_tells_when_edited_text_is_covered():
    """The text is visible as such, but a picture lies on top of it."""
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        page, out = pdf.pages[0], io.BytesIO()
        page.Contents = pdf.make_stream(
            page.Contents.read_bytes() + b"\nq 1 g 0 0 1000 1000 re f Q")
        pdf.save(out)
    doc = Document(out.getvalue())
    doc.edit_text(0, 0, "Statement for April (page one)")
    report = compare(doc.base, doc.output(), doc.state.touched)
    assert not report.clean and "looks the same" in report.unsure[0]


def test_slanted_letters_are_not_copied_to_upright_words():
    doc = Document(SAMPLE)
    doc.edit_text(0, line_of(doc, "Room 12, North wing").index, "Room 12, North wings")
    alone = rows(ink(doc.output()), 1)
    doc.edit_text(0, line_of(doc, "Slanted date").index, "Slanted dates")
    assert (rows(ink(doc.output()), 1) == alone).all()
    doc = Document(SAMPLE)
    doc.edit_text(0, line_of(doc, "Slanted date").index, "Slanted room")
    x1 = line_of(doc, "Slanted room").x1
    upright = [(c.x0, c.x1) for c in line_of(doc, "Slanted room").chars][-3:]
    was = rows(ink(doc.output()), 4)[:, round(4 * upright[0][0]) - 8:round(4 * x1) + 16]
    plain = Document(SAMPLE)
    plain.edit_text(0, line_of(plain, "Underlined heading").index, "Underlined room")
    end = line_of(plain, "Underlined room").chars[-3].x0
    room = rows(ink(plain.output()), 3)[:, round(4 * end) - 8:][:, :was.shape[1]]
    assert (np.abs(was[:80] - room[:80]) > 90).sum() > 100       # one leans, the other does not


def test_replace_all_undo_and_taking_back():
    doc = Document(SAMPLE)
    n, bad = doc.replace_all("2024", "2025")
    assert (n, bad) == (2, [])
    assert (rows(ink(doc.output()), 0) != rows(ink(SAMPLE), 0)).any()
    doc.undo()
    assert doc.output() == SAMPLE
    doc.redo()
    doc.take_back(doc.steps)
    assert doc.output() == SAMPLE


def test_text_on_a_picture_is_not_edited_in_vain():
    doc = Document(scanned())
    before = doc.data
    with pytest.raises(EditError, match="picture"):
        doc.edit_text(0, 0, "Statement for April (page one)")
    assert doc.data == before and not doc.modified
    n, bad = doc.replace_all("March", "April")
    assert n == 0 and "picture" in bad[0][2]


def test_invisible_text_on_the_same_visible_text():
    """Both are changed, so nothing is refused here."""
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        page, out = pdf.pages[0], io.BytesIO()
        content = page.Contents.read_bytes()
        page.Contents = pdf.make_stream(content + b"\nq 3 Tr\n" + content + b"\nQ")
        pdf.save(out)
    doc = Document(out.getvalue())
    doc.edit_text(0, 0, "Statement for April (page one)")
    assert (ink(doc.output()) != ink(out.getvalue())).any()


def test_the_style_of_drawn_letters_is_left_alone():
    """Their look does not come from a font, so another font would change nothing or half of it."""
    doc = Document(SAMPLE)
    line = line_of(doc, "24 September 2024")
    seen = [c for c in line.chars if c.text.strip()]
    assert set(seen) <= doc.thickened(0) and not doc.pictured(0)
    before = doc.data
    for how in ({"bold": True}, {"bold": False}, {"italic": True}):
        assert "drawn" in doc.can_style(0, line.index, 0, 2, **how)
        with pytest.raises(EditError, match="drawn"):
            doc.style_text(0, line.index, 0, 2, **how)
    assert doc.data == before and not doc.undo_stack
    plain = Document(standard())
    assert not plain.thickened(0) and not plain.pictured(0)


def test_only_lines_without_a_drawing_are_pictures():
    doc = Document(scanned())
    assert doc.pictured(0) == {0} and not doc.thickened(0)
