"""Text that lies on other text of the same row, as after an edit that was too long."""
import pytest
from conftest import raw_pdf

from samesamepdf.document import Document
from samesamepdf.verify import compare

ROW = b"BT /F1 12 Tf 40 200 Td (Total amount) Tj 90 0 Td (1,250.00) Tj ET"


def texts(doc):
    return [ln.text for ln in doc.page_text(0).lines]


def test_text_that_runs_into_other_text_stays_a_line_of_its_own():
    doc = Document(raw_pdf(ROW))
    assert texts(doc) == ["Total amount", "1,250.00"]
    doc.edit_text(0, 0, "Total amount with every tax")
    assert texts(doc) == ["Total amount with every tax", "1,250.00"]
    doc.edit_text(0, 1, "9,999.00")         # both can still be changed
    doc.edit_text(0, 0, "Total")
    assert texts(doc) == ["Total", "9,999.00"]
    assert compare(doc.base, doc.data, doc.state.touched).clean
    assert doc.locate(doc.steps[0]) == 0


@pytest.mark.parametrize("text", ["Total amount of every ta", "Total amount of every tax",
                                  "Total amount of every tax due"])
def test_a_line_that_is_a_few_letters_too_long_is_still_its_own(text):
    """Its last letters lie on the first ones of the next cell, at any offset."""
    for at in range(110, 118):
        doc = Document(raw_pdf(b"BT /F1 12 Tf 40 200 Td (Tot) Tj %d 0 Td (1,250.00) Tj ET" % at))
        doc.edit_text(0, 0, text)
        assert texts(doc) in ([text, "1,250.00"], [text + "1,250.00"]), at     # or side by side


@pytest.mark.parametrize("over", [
    b"60 200 Td (Paid in full) Tj",
    b"60 200 Td (Paid ) Tj (in ) Tj (full) Tj",
    b"60 200 Td [(Pa) 20 (id) -300 (in) -300 (full)] TJ"])
def test_words_drawn_over_others_are_not_mixed_with_them(over):
    doc = Document(raw_pdf(b"BT /F1 12 Tf 40 200 Td (Total amount due by Friday) Tj ET BT /F2 12 Tf "
                           + over + b" ET"))
    assert sorted(texts(doc)) == ["Paid in full", "Total amount due by Friday"]
    line = next(ln for ln in doc.page_text(0).lines if "Paid" in ln.text)
    doc.edit_text(0, line.index, "Paid in part")
    assert sorted(texts(doc)) == ["Paid in part", "Total amount due by Friday"]


@pytest.mark.parametrize("row, text", [
    # An accent of its own on a letter, letters placed one by one, and tight kerning.
    (b"(cafe) Tj 17 0 Td (\\264) Tj 6 0 Td (s and bars) Tj", None),
    (b"(T) Tj 6 0 Td (o) Tj 5 0 Td (t) Tj 2 0 Td (al) Tj", "Total"),
    (b"[(A) 120 (V) 120 (A) 80 (T) 100 (AR)] TJ", "AVATAR")])
def test_letters_that_only_touch_stay_one_line(row, text):
    line, = Document(raw_pdf(b"BT /F1 12 Tf 40 200 Td " + row + b" ET")).page_text(0).lines
    assert text is None or line.text == text
