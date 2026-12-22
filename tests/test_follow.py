"""Underlines, highlights, links, colors and small raised marks stay with their words."""
import ctypes
import io

import pikepdf
import pypdfium2.raw as raw
import pytest
from conftest import paragraphs, raw_pdf
from reportlab.pdfbase.pdfmetrics import stringWidth

from samesamepdf import follow, render
from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.verify import compare

BLUE = (0, 0, 238)


def wide(text, size=12):
    return stringWidth(text, "Helvetica", size)


def decorated(tail=" for the details.", x=40) -> bytes:
    """“See our help page for the details.” with a blue, underlined and highlighted link."""
    a, w = x + wide("See our "), wide("help page")
    draw = (b"1 0.9 0.5 rg %.3f 246.5 %.3f 13 re f 0 0 0.9333 rg %.3f 247.8 %.3f 0.7 re f 0 g "
            b"q 0.5 w 40 243 m 360 243 l S Q "       # a rule across the page
            b"BT /F1 12 Tf %d 250 Td (See our ) Tj 0 0 0.9333 rg (help page) Tj 0 g (%s) Tj ET "
            b"BT /F1 12 Tf 40 200 Td (Old price) Tj ET 0.8 w 40 204 m %.3f 204 l S"
            % (a, w, a, w, x, tail.encode(), 40 + wide("Old price")))
    pdf = pikepdf.open(io.BytesIO(raw_pdf(draw)))
    box = [a, 247, a + w, 259]
    pdf.pages[0].obj.Annots = pikepdf.Array([pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Link, Rect=box, Border=[0, 0, 0],
        QuadPoints=[a, 259, a + w, 259, a, 247, a + w, 247],
        A=pikepdf.Dictionary(S=pikepdf.Name.URI, URI=pikepdf.String("https://example.com"))))])
    out = io.BytesIO()
    pdf.save(out, static_id=True)
    return out.getvalue()


def spans(doc):
    """(start, end, height) of everything drawn as a thin or colored bar, and the link's sides."""
    shapes = follow._shapes(doc, doc.page_text(0))
    bars = [(round(min(p[0] for p in s.points), 2), round(max(p[0] for p in s.points), 2),
             round(s.points[0][1], 1)) for s in shapes]
    with pikepdf.open(io.BytesIO(doc.data)) as pdf:
        link = pdf.pages[0].Annots[0]
        x0, _, x1, _ = (round(float(v), 2) for v in link.Rect)
        quad = [round(float(v), 2) for v in link.QuadPoints]
    assert (quad[0], quad[2]) == pytest.approx((x0, x1), abs=0.02)
    return bars, (x0, x1)


def place(doc, words, page=0):
    """Where words start and end on the page."""
    for ln in doc.page_text(page).lines:
        if words in ln.text:
            e, k = ln.edges(), ln.text.index(words)
            return e[k], e[k + len(words)]
    raise AssertionError(words)


def colors(data) -> dict:
    """Letter -> set of (fill color, visible) as PDFium draws it."""
    tp, out = render.open_pdf(data)[0].get_textpage(), {}
    for i in range(raw.FPDFText_CountChars(tp)):
        v = [ctypes.c_uint() for _ in range(4)]
        raw.FPDFText_GetFillColor(tp, i, *map(ctypes.byref, v))
        mode = raw.FPDFTextObj_GetTextRenderMode(raw.FPDFText_GetTextObject(tp, i))
        out.setdefault(chr(raw.FPDFText_GetUnicode(tp, i)), set()).add(
            (tuple(c.value for c in v[:3]), mode != 3))
    return out


@pytest.mark.parametrize("old, new, words", [
    ("See our help page for the details.", "Please see our help page for the details.", "help page"),
    ("See our help page for the details.", "See help page for the details.", "help page"),
    ("See our help page for the details.", "See our help pages for the details.", "help pages"),
    ("See our help page for the details.", "See our help for the details.", "help")])
def test_what_marks_a_word_stays_on_it(old, new, words):
    doc = Document(decorated())
    doc.edit_text(0, doc.page_text(0).lines[0].index, new)
    start, end = place(doc, words)
    (yellow, under, rule, strike), link = spans(doc)
    for bar in (yellow, under):
        assert bar[:2] == pytest.approx((start, end), abs=0.05)
    assert link == pytest.approx((start, end), abs=0.05)
    assert rule == (40, 360, 243)               # it belongs to the page, not to the words
    assert strike[:2] == pytest.approx((40, 40 + wide("Old price")), abs=0.05)
    rep = compare(doc.base, doc.data, doc.state.touched)
    assert rep.clean and rep.same_keys and not rep.objects_added
    doc.undo()
    assert doc.data == doc.base


def test_a_line_through_a_price_grows_with_it():
    doc = Document(decorated())
    line = next(ln for ln in doc.page_text(0).lines if "price" in ln.text)
    doc.edit_text(0, line.index, "Older price")
    assert spans(doc)[0][3][:2] == pytest.approx(place(doc, "Older price"), abs=0.05)


def test_deleting_a_word_takes_its_marks_along():
    doc = Document(decorated())
    doc.edit_text(0, doc.page_text(0).lines[0].index, "See our for the details.")
    bars, (x0, x1) = spans(doc)
    assert [b[2] for b in bars] == [243.0, 204.0]       # only the rule and the other line's bar
    assert x1 - x0 < 0.01


def test_a_link_that_moves_down_keeps_its_look():
    second = "too"
    x = 40 + wide("See our ")
    w = wide("help page")
    draw = (b"0 0 0.9333 rg %.3f 247.8 %.3f 0.7 re f 0 g BT /F1 12 Tf 14 TL 40 250 Td (See our ) Tj "
            b"0 0 0.9333 rg (help page) Tj 0 g T* (%s) Tj ET" % (x, w, second.encode()))
    doc = Document(raw_pdf(draw))
    from samesamepdf import flow
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(flow, "paragraph", lambda lines, i: ([0, 1], 40 + wide("See our big help") + 2))
        with pytest.raises(EditError, match="Only a part"):
            doc.edit_flow(0, 0, "See our big help page")        # “help” would still fit
        assert doc.data == doc.base
        doc.edit_flow(0, 0, "See our very big help page")
    assert [ln.text.strip() for ln in doc.page_text(0).lines] == [
        "See our very big", "help page too"]
    start, end = place(doc, "help page")
    shape = follow._shapes(doc, doc.page_text(0))[0]
    assert [p[0] for p in shape.points] == pytest.approx([start, end], abs=0.05)
    assert shape.points[0][1] == pytest.approx(247.8 - 14, abs=0.05)
    seen = colors(doc.data)
    assert {c for c, _ in seen["h"]} == {BLUE}
    assert all({c for c, _ in seen[ch]} == {(0, 0, 0)} for ch in "vybiSt")


def test_words_typed_before_a_bold_phrase_stay_plain_when_it_moves_down():
    from samesamepdf import flow
    draw = (b"BT /F1 12 Tf 14 TL 40 250 Td (Pay the ) Tj /F2 12 Tf (full amount) Tj /F1 12 Tf T* "
            b"(now) Tj ET")
    doc = Document(raw_pdf(draw))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(flow, "paragraph", lambda lines, i: ([0, 1], 40 + wide("Pay the whole big and") + 4))
        doc.edit_flow(0, 0, "Pay the whole big and full amount")
    first, second = doc.page_text(0).lines
    assert (first.text.strip(), second.text.strip()) == ("Pay the whole big and", "full amount now")
    assert {c.op.font.name for c in first.chars if c.op} == {"Helvetica"}
    assert {c.op.font.name for c in second.chars if c.op and c.text in "full"} == {"Helvetica-Bold"}


def test_letters_do_not_vanish_next_to_an_unseen_space():
    """Some programs draw the spaces between words invisibly."""
    row = b"(one) Tj 3 Tr ( ) Tj 0 Tr (two) Tj 3 Tr ( ) Tj 0 Tr (three) Tj"
    doc = Document(raw_pdf(b"BT /F1 12 Tf 40 250 Td " + row + b" ET"))
    doc.edit_text(0, 0, "one six two three")
    seen = colors(doc.data)
    assert all(visible for ch, looks in seen.items() if ch.strip() for _, visible in looks)
    assert set("onesixtwothree") <= set(seen)


def test_a_small_raised_mark_goes_with_its_letter():
    draw = (b"BT /F1 12 Tf 40 250 Td (Heat the CO) Tj /F1 7 Tf -2 Ts (2) Tj 0 Ts /F1 12 Tf "
            b"( slowly in the pan) Tj ET")
    doc = Document(raw_pdf(draw))
    line = next(ln for ln in doc.page_text(0).lines if "Heat" in ln.text)
    before = {c.text: c.x0 for _, run in line.marks for c in run}
    assert list(before) == ["2"]
    old_end = place(doc, "CO")[1]
    doc.edit_text(0, line.index, line.text.replace("the CO", "all of the CO"))
    line = next(ln for ln in doc.page_text(0).lines if "Heat" in ln.text)
    mark = line.marks[0][1][0]
    assert mark.x0 - place(doc, "CO")[1] == pytest.approx(before["2"] - old_end, abs=0.05)
    assert line.marks[0][0].text == "O"


def test_two_changes_in_one_line_leave_the_words_between_alone():
    draw = b"BT /F1 12 Tf 40 250 Td (Pay the ) Tj /F2 12 Tf (full) Tj /F1 12 Tf ( sum by May) Tj ET"
    doc = Document(raw_pdf(draw))
    doc.edit_text(0, 0, "Paid the full sum by June")
    line = doc.page_text(0).lines[0]
    assert line.text == "Paid the full sum by June"
    fonts = {w: {c.op.font.name for c in line.chars[line.text.index(w):line.text.index(w) + len(w)]}
             for w in ("Paid", "full", "sum", "June")}
    assert fonts == {"Paid": {"Helvetica"}, "full": {"Helvetica-Bold"}, "sum": {"Helvetica"},
                     "June": {"Helvetica"}}


def test_a_page_without_marks_is_not_slowed_or_changed():
    doc = Document(paragraphs())
    doc.edit_text(0, 0, doc.page_text(0).lines[0].text.replace("Tuesday", "Friday"))
    assert not compare(doc.base, doc.data, doc.state.touched).objects_added
