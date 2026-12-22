"""Bold and italic with the file's own fonts, and previews that match the saved page."""
import io

import pikepdf
import pytest
from conftest import arial_pdf, paragraphs, standard
from test_parsers import reads, runs

from samesamepdf import fonts
from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.verify import compare


def two_pages(inherited):
    out = pikepdf.new()
    fonts = {f: out.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name("/" + f),
        Encoding=pikepdf.Name.WinAnsiEncoding)) for f in ("Helvetica", "Helvetica-Bold")}
    for text, f in (("Plain words here", "Helvetica"), ("Bold words", "Helvetica-Bold")):
        page = out.add_blank_page(page_size=(300, 200))
        page.Contents = out.make_stream(f"BT /F1 12 Tf 40 100 Td ({text}) Tj ET".encode())
        page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=fonts[f]))
    if inherited:       # page 1 takes its resources from the page tree
        out.Root.Pages.Resources = out.pages[0].Resources
        del out.pages[0].Resources
    buf = io.BytesIO()
    out.save(buf)
    return buf.getvalue()


def styles(line):
    """The line's text with bold letters in capitals."""
    return "".join(c.text.upper() if c.op and c.op.font.style[1] else c.text.lower()
                   for c in line.chars)


def select(doc, word, page=0):
    line = next(ln for ln in doc.page_text(page).lines if word in ln.text)
    at = line.text.index(word)
    return page, line.index, at, at + len(word)


@pytest.mark.parametrize("layout", ["Tm", "Td", "chain", "leading", "scaled"])
def test_a_word_becomes_bold_and_normal_again(layout):
    doc = Document(runs(layout))
    before = reads(doc.base)
    doc.style_text(*select(doc, "Leeds"), bold=True)
    line = doc.page_text(0).lines[0]
    assert styles(line) == "senior ENGINEER at NORTHWIND in LEEDS"
    assert len(doc.undo_stack) == 1
    for mode in ("same", "append"):
        out = doc.output(mode)
        report = compare(doc.base, out, doc.state.touched)
        assert report.clean and not report.objects_added
        assert reads(out) == before             # the words read exactly as they did
    doc.style_text(*select(doc, "Leeds"), bold=False)
    assert styles(doc.page_text(0).lines[0]) == "senior ENGINEER at NORTHWIND in leeds"
    assert doc.page_text(0).lines[0].x1 == pytest.approx(
        Document(doc.base).page_text(0).lines[0].x1, abs=0.05)
    doc.undo()
    doc.undo()
    assert doc.output() == doc.base


def test_a_selection_across_styles_ends_up_in_one():
    doc = Document(runs("Td"))
    text = doc.page_text(0).lines[0].text
    doc.style_text(0, 0, 0, len(text), bold=True)
    assert styles(doc.page_text(0).lines[0]) == text.upper()
    assert len(doc.undo_stack) == 1
    assert doc.style_text(0, 0, 0, len(text), bold=True) == []      # nothing left to do
    assert len(doc.undo_stack) == 1


def test_part_of_a_word_and_typing_after_it():
    doc = Document(runs("Tm"))
    doc.style_text(0, 0, 2, 4, bold=True)
    assert styles(doc.page_text(0).lines[0]).startswith("seNIor ")
    line = doc.page_text(0).lines[0]
    doc.edit_text(0, 0, line.text.replace("Seni", "Senii"))         # typed inside the bold part
    assert styles(doc.page_text(0).lines[0]).startswith("seNIIor ")


def test_a_style_the_file_lacks_is_refused_without_a_trace():
    doc = Document(runs("Tm"))
    with pytest.raises(EditError, match="no italic letters in Helvetica"):
        doc.style_text(*select(doc, "Leeds"), italic=True)
    assert not doc.modified and not doc.undo_stack
    assert "italic" in doc.can_style(*select(doc, "Leeds"), italic=True)
    assert doc.can_style(*select(doc, "Leeds"), bold=True) == ""


def test_text_with_a_separate_reading_text_can_be_looked_at():
    """The style buttons ask as soon as the line is clicked, so the answer must not be an error."""
    out = pikepdf.new()
    page = out.add_blank_page(page_size=(300, 200))
    page.Contents = out.make_stream(
        b"BT /F1 12 Tf 40 100 Td /Span <</ActualText (Plain words here)>> BDC "
        b"(Plain words here) Tj EMC ET")
    page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=pikepdf.Dictionary(
        Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica,
        Encoding=pikepdf.Name.WinAnsiEncoding)))
    buf = io.BytesIO()
    out.save(buf)
    doc = Document(buf.getvalue())
    assert "hidden reading text" in doc.can_style(*select(doc, "words"), bold=True)


def test_font_from_another_page_is_reused():
    """Page 1 has no bold font; page 2 does. Shared and separate resources both work."""
    for inherited in (False, True):
        doc = Document(two_pages(inherited))
        assert doc.can_style(*select(doc, "here"), bold=True) == ""
        doc.style_text(*select(doc, "here"), bold=True)
        assert [styles(p) for p in (doc.page_text(0).lines[0], doc.page_text(1).lines[0])] == [
            "plain words HERE", "BOLD WORDS"]
        report = compare(doc.base, doc.output(), doc.state.touched)
        assert report.clean and not report.objects_added
        assert len(doc.undo_stack) == 1
        doc.undo()
        assert doc.output() == doc.base


@pytest.mark.parametrize("name,style", [
    ("ABCDEF+Calibri-Bold", ("calibri", True, False)), ("Calibri", ("calibri", False, False)),
    ("Calibri,BoldItalic", ("calibri", True, True)), ("ArialMT", ("arial", False, False)),
    ("Arial-BoldMT", ("arial", True, False)), ("Times-Roman", ("times", False, False)),
    ("TimesNewRomanPS-BoldItalicMT", ("timesnew", True, True)),
    ("TimesNewRomanPSMT", ("timesnew", False, False)),
    ("Helvetica-Oblique", ("helvetica", False, True)),
    ("OpenSans-SemiBold", ("opensans", True, False)), ("OpenSans-Regular", ("opensans", False, False)),
    ("Calibri-Light", ("calibrilight", False, False)),
    ("TimesNewRoman-0-700", ("timesnewroman", True, False))])
def test_style_is_read_from_the_font_name(name, style):
    f = fonts.Font.__new__(fonts.Font)
    f.name, f.fd = name, None
    assert f.style == style


@pytest.mark.parametrize("make", [standard, lambda: arial_pdf("Rate 45 a day", "word"), paragraphs, lambda: paragraphs(True),
                                  *(lambda k=k: runs(k) for k in ("Tm", "chain", "scaled"))])
@pytest.mark.parametrize("align", ["auto", "right", "center"])
def test_preview_puts_letters_where_the_saved_page_has_them(make, align):
    doc = Document(make())
    for line in list(doc.page_text(0).lines)[:6]:
        words = line.text.split(" ")
        for new in (" ".join(["Mat", *words[1:]]), line.text + " end", " ".join(words[:-1]) or "a"):
            data, result = doc.preview_text(0, line.index, new, align)
            again = Document(data)
            saved = min(again.page_text(0).lines, key=lambda x: abs(x.base - line.base)
                        + abs(x.x0 - result.line.x0))
            if saved.text == result.line.text:
                assert result.line.edges() == pytest.approx(saved.edges(), abs=0.03)
            else:
                assert result.line.text.startswith(saved.text)      # a wide gap split the line
    assert not doc.modified and not doc.undo_stack


def test_typing_on_after_a_new_letter_reuses_the_grown_font(monkeypatch):
    from samesamepdf import edit
    doc = Document(arial_pdf("Rate 45 a day", "chrome"))
    line = doc.page_text(0).lines[0]
    calls, real = [], edit.complete_font
    monkeypatch.setattr(edit, "complete_font", lambda *a: calls.append(1) or real(*a))
    one, a = doc.preview_text(0, 0, line.text + "Q")
    two, b = doc.preview_text(0, 0, line.text + "Qa")
    assert len(calls) == 1 and a.notes and b.notes and not doc.modified
    doc.edit_text(0, 0, line.text + "Qa")
    assert doc.data == two
