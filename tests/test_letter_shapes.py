"""Letters that a file describes wrongly, or that its font can draw in more than one way."""
import io

import pikepdf
import pytest
from conftest import ARIAL, arial_pdf, raw_pdf
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables.DefaultTable import DefaultTable

from samesamepdf import cli
from samesamepdf.document import Document
from samesamepdf.verify import compare

pytestmark = pytest.mark.skipif(not ARIAL.exists(), reason="needs Arial")


def placed_one_by_one(text: str, step: float, size=20, loose=True) -> bytes:
    """Arial without its widths. Each letter has its own position, or they follow one another."""
    source = arial_pdf(text, "chrome")
    with pikepdf.open(io.BytesIO(source)) as pdf:
        page = pdf.pages[0]
        name, font = next(iter(page.resources.Font.items()))
        code = Document(source).page_text(0).lines[0].main.font.encode
        codes = [code(ch).hex().encode() for ch in text]
        out = b"BT %s %d Tf " % (name.encode(), size)
        if loose:
            for k, c in enumerate(codes):
                out += b"1 0 0 1 %.3f 100 Tm <%s> Tj " % (40 + k * step, c)
        else:
            out += b"40 100 Td <%s> Tj " % b"".join(codes)
        page.Contents = pdf.make_stream(out + b"ET")
        font.DescendantFonts[0].W = pikepdf.Array([0, [600]])
        buf = io.BytesIO()
        pdf.save(buf)
    return buf.getvalue()


def test_letters_without_a_width_in_the_file_get_that_of_the_font():
    text = "Hando"
    doc = Document(placed_one_by_one(text, 11))
    line, = doc.page_text(0).lines
    assert line.text == text and line.main.loose
    h = line.chars[0]
    assert h.x1 - h.x0 == pytest.approx(0.722 * 20, abs=0.02)       # and not 20
    assert line.main.advance(h.code) == 20
    doc.edit_text(0, 0, "odnaH")
    line, = doc.page_text(0).lines
    assert line.text == "odnaH"
    steps = [b.x0 - a.x0 for a, b in zip(line.chars, line.chars[1:])]
    assert steps == pytest.approx([20 * w for w in (0.556, 0.556, 0.556, 0.556)], abs=0.5)
    assert compare(doc.base, doc.data, doc.state.touched).clean


def test_a_page_that_is_spaced_by_a_wrong_width_stays_so():
    doc = Document(placed_one_by_one("Hallo", 0, loose=False))
    line, = doc.page_text(0).lines
    assert not line.main.loose and [c.x1 - c.x0 for c in line.chars] == pytest.approx([20] * 5)
    doc.edit_text(0, 0, "ollaH")
    line, = doc.page_text(0).lines
    assert [b.x0 - a.x0 for a, b in zip(line.chars, line.chars[1:])] == pytest.approx([20] * 4)


def two_shapes(names: bytes, text: bytes, uni: dict) -> Document:
    """Helvetica with some letters under two codes."""
    rows = b"".join(b"<%02X> <%04X>\n" % (c, ord(u)) for c, u in uni.items())
    cmap = (b"/CIDInit /ProcSet findresource begin begincmap 1 begincodespacerange <00> <FF> "
            b"endcodespacerange %d beginbfchar\n%sendbfchar endcmap" % (len(uni), rows))
    with pikepdf.open(io.BytesIO(raw_pdf(b"BT /F1 20 Tf 40 100 Td (%s) Tj ET" % text))) as pdf:
        font = pdf.pages[0].resources.Font.F1
        font.ToUnicode = pdf.make_stream(cmap)
        if names:
            font.Encoding = pikepdf.Object.parse(
                b"<</BaseEncoding/WinAnsiEncoding/Differences[%s]>>" % names)
        buf = io.BytesIO()
        pdf.save(buf)
    return Document(buf.getvalue())


def codes(doc):
    return b"".join(c.code for c in doc.page_text(0).lines[0].chars)


def test_a_capital_that_the_file_calls_small_is_not_used_for_it():
    doc = two_shapes(b"", b"AaBbCc x", {**{c: chr(c) for c in b"abcx "},
                                        65: "a", 66: "b", 67: "c"})
    assert doc.page_text(0).lines[0].text == "aabbcc x"
    doc.edit_text(0, 0, "aabbcc cab x")
    assert codes(doc) == b"AaBbCc cab x"


def test_new_letters_have_the_shape_of_those_around_them():
    small = {ord("A") + k: "aelst"[k] for k in range(5)}        # codes A to E: small capitals
    names = b"65/a.sc/e.sc/l.sc/s.sc/t.sc"
    plain = {c: chr(c) for c in b"aelst T"}
    doc = two_shapes(names, b"TBCC tell", {**plain, **small})
    assert doc.page_text(0).lines[0].text == "Tell tell"
    doc.edit_text(0, 0, "Tells tells")
    assert codes(doc) == b"TBCCD tells"
    doc.edit_text(0, 0, "Tales tales")
    assert codes(doc) == b"TACBD tales"


def test_a_letter_is_drawn_as_the_page_draws_it_already():
    doc = two_shapes(b"129/a", b"b\x81b", {129: "a", **{c: chr(c) for c in b"ab"}})
    assert doc.page_text(0).lines[0].text == "bab"
    doc.edit_text(0, 0, "baba")
    assert codes(doc) == b"b\x81b\x81"


def test_remarks_of_the_font_library_stay_out_of_the_command_line(tmp_path, caplog):
    path = tmp_path / "a.pdf"
    with pikepdf.open(io.BytesIO(arial_pdf("Some text", "word"))) as pdf:
        stream = next(o for o in pdf.objects if isinstance(o, pikepdf.Dictionary)
                      and "/FontFile2" in o).FontFile2
        font = TTFont(io.BytesIO(stream.read_bytes()))
        odd = DefaultTable("hmtx")
        odd.data = font.getTableData("hmtx") + b"\0\0\0\0"      # more than there are letters
        font["hmtx"] = odd
        new = io.BytesIO()
        font.save(new)
        stream.write(new.getvalue())
        pdf.save(path)
    # Two of these letters are missing in the file, so its font is taken apart.
    assert not cli.main(["replace", "text", "book", str(path), "-o", str(tmp_path / "b.pdf")])
    assert not caplog.records
