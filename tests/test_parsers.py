"""What other programs read. Each text parser guesses spaces in its own way, so an edited line
has to look native to all of them."""
import io

import pypdf
import pytest
from conftest import paragraphs, raw_pdf, with_xmp
from pdfminer.high_level import extract_text
from reportlab.pdfbase.pdfmetrics import stringWidth

from samesamepdf.document import Document
from samesamepdf.verify import compare

RUNS = [("Senior ", 1), ("Engineer", 2), (" at ", 1), ("Northwind", 2), (" in Leeds", 1)]


def runs(layout: str) -> bytes:
    """One line made of normal and bold pieces, then a second line."""
    x, out, step = 40.0, b"", 0.0
    if layout in ("chain", "leading"):
        out = b"BT 20 TL 40 200 Td "
    elif layout == "scaled":
        out = b"q .75 0 0 -.75 0 300 cm "
    for text, f in RUNS:
        width = stringWidth(text, ("Helvetica", "Helvetica-Bold")[f - 1], 12)
        t = text.encode()
        if layout == "Tm":
            out += b"BT /F%d 12 Tf 1 0 0 1 %.2f 200 Tm [(%s)] TJ ET " % (f, x, t)
        elif layout == "Td":
            out += b"BT /F%d 12 Tf %.2f 200 Td (%s) Tj ET " % (f, x, t)
        elif layout == "leading":
            out += b"/F%d 12 Tf (%s) Tj " % (f, t)
        elif layout == "scaled":
            out += b"BT /F%d 12 Tf 1 0 0 -1 %.2f 100 Tm (%s) Tj ET " % (f, x, t)
        else:
            out += b"/F%d 12 Tf %.3f 0 Td (%s) Tj " % (f, step, t)
        x, step = x + width, width
    if layout == "chain":
        out += b"%.3f -20 Td (Second line) Tj ET" % -(x - 40 - step)
    elif layout == "leading":
        out += b"T* (Second line) Tj ET"
    elif layout == "scaled":
        out += b"BT /F1 12 Tf 1 0 0 -1 40 130 Tm (Second line) Tj ET Q"
    else:
        out += b"BT /F1 12 Tf 40 180 Td (Second line) Tj ET"
    return raw_pdf(out)


def reads(data: bytes) -> tuple[str, str]:
    miner = extract_text(io.BytesIO(data)).strip()
    other = pypdf.PdfReader(io.BytesIO(data)).pages[0].extract_text().strip()
    return tuple("\n".join(x.strip() for x in t.splitlines() if x.strip()) for t in (miner, other))


@pytest.mark.parametrize("layout", ["Tm", "Td", "chain", "leading", "scaled"])
@pytest.mark.parametrize("old,new", [("Senior", "Lead"), ("Senior", "Very senior"),
                                     (" at ", " with "), ("Northwind", "Contoso")])
@pytest.mark.parametrize("align", ["left", "right"])
def test_pieces_of_a_line_still_read_as_one_line(layout, old, new, align):
    doc = Document(runs(layout))
    line = doc.page_text(0).lines[0]
    assert line.text == "Senior Engineer at Northwind in Leeds"
    rest = doc.page_text(0).lines[1].x0
    before = reads(doc.base)
    doc.edit_text(0, 0, line.text.replace(old, new), align)
    assert doc.page_text(0).lines[1].x0 == pytest.approx(rest, abs=0.02)
    for mode in ("same", "append"):
        out = doc.output(mode)
        after = reads(out)
        # pypdf cannot follow every layout even in the original; the edit must not add to that.
        assert after == tuple(b.replace(old, new) for b in before)
        assert compare(doc.base, out, doc.state.touched).clean


@pytest.mark.parametrize("old,new", [("committee", "group"), ("committee", "delegation"),
                                     ("on Tuesday", "Monday")])
def test_justified_lines_do_not_gain_double_spaces(old, new):
    doc = Document(paragraphs(True))
    before = reads(doc.base)
    assert "  " not in before[0]
    text = doc.page_text(0).lines[0].text
    result = doc.edit_text(0, 0, text.replace(old, new))
    assert result.align == "width"
    if any("double spaces" in n for n in result.notes):
        assert "  " in reads(doc.output())[0]       # the warning is not a false alarm
    else:
        assert reads(doc.output()) == tuple(b.replace(old, new) for b in before)


def test_metadata_changes_do_not_touch_the_text():
    from samesamepdf import metadata as M
    doc = Document(with_xmp(runs("Tm")))
    M.change(doc, {"Title": "New"}, {"dc:title": "New"})
    assert reads(doc.output()) == reads(doc.base)
