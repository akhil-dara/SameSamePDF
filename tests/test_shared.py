"""Pages that draw the same content, letters that are added, and text that is read in two ways."""
import io
import threading

import pikepdf
import pytest
from conftest import arial_pdf, raw_pdf
from fontTools.ttLib import TTFont
from pikepdf import Dictionary, Name

from samesamepdf import fonts, render, verify, workers
from samesamepdf.document import Document
from samesamepdf.edit import EditError


def helvetica(pdf):
    return Dictionary(F1=pdf.make_indirect(Dictionary(
        Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica,
        Encoding=Name.WinAnsiEncoding)))


def letterhead(pages=4, names=("H",), contents=False) -> bytes:
    """Pages with one header that all of them draw, as a form or as shared content."""
    pdf = pikepdf.new()
    font = helvetica(pdf)
    forms = {f"/{n}": pdf.make_stream(
        b"BT /F1 14 Tf 40 250 Td (Draft report) Tj ET" if i == 0 else b"0 0 1 1 re f",
        Type=Name.XObject, Subtype=Name.Form, BBox=[0, 0, 400, 300],
        Resources=Dictionary(Font=font)) for i, n in enumerate(names)}
    first = None
    for i in range(pages):
        page = pdf.add_blank_page(page_size=(400, 300)).obj
        page.Resources = Dictionary(Font=font, XObject=Dictionary(forms))
        own = b"".join(b"/%s Do " % n.encode() for n in names) \
            + b"BT /F1 12 Tf 40 150 Td (Body of page %d) Tj ET" % (i + 1)
        page.Contents = first if contents and first else pdf.make_stream(own)
        first = first or page.Contents
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def heads(doc):
    return [doc.page_text(p).lines[0].text for p in range(doc.page_count)]


@pytest.mark.parametrize("contents", [False, True])
@pytest.mark.parametrize("query, new, header", [
    ("report", "reports", "Draft reports"), ("Draft", "Draft 2", "Draft 2 report"),
    ("Draft", "Final", "Final report")])
def test_shared_text_is_replaced_once(contents, query, new, header):
    doc = Document(letterhead(contents=contents))
    count, failed = doc.replace_all(query, new)
    assert heads(doc) == [header] * 4 and not failed
    assert count == 4           # as many as the search had shown
    assert heads(Document(doc.output())) == [header] * 4


def test_shared_text_beside_a_page_s_own():
    doc = Document(letterhead())
    doc.edit_text(1, 1, "Another report")
    assert doc.replace_all("report", "reports")[0] == 5
    assert heads(doc) == ["Draft reports"] * 4
    assert doc.page_text(1).lines[1].text == "Another reports"


def shape(data: bytes, ch: str) -> bool:
    """Whether the font of the page has a drawing for a letter."""
    with pikepdf.open(io.BytesIO(data)) as pdf:
        font = pdf.pages[0].Resources.Font.F
        fd = (font.DescendantFonts[0] if "/DescendantFonts" in font else font).FontDescriptor
        sub = TTFont(io.BytesIO(fd.FontFile2.read_bytes()))
        full = TTFont(fonts.WINDOWS_FONTS / "arial.ttf")
        gid = full.getGlyphID(full.getBestCmap()[ord(ch)])
        order = sub.getGlyphOrder()
        return gid < len(order) and sub["glyf"][order[gid]].numberOfContours > 0


def all_widths(data: bytes) -> bytes:
    """The same file, listing the widths of letters that its font does not draw."""
    full = TTFont(fonts.WINDOWS_FONTS / "arial.ttf")
    cmap = full.getBestCmap()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        font = pdf.pages[0].Resources.Font.F
        font.FirstChar, font.LastChar = 32, 126
        font.Widths = [round(full["hmtx"][cmap[c]][0] * 1000 / 2048) for c in range(32, 127)]
        buf = io.BytesIO()
        pdf.save(buf)
        return buf.getvalue()


def test_a_letter_that_was_tried_out_is_still_added_when_it_is_kept():
    doc = Document(all_widths(arial_pdf("Total due", "simple")))
    doc.preview_text(0, 0, "Total due Q")
    doc.edit_text(0, 0, "Total due Q")
    assert shape(doc.output(), "Q")


def test_letters_that_were_typed_and_deleted_do_not_stay_in_the_font():
    doc = Document(arial_pdf("Total due", "word"))
    doc.preview_text(0, 0, "Total due JQX")
    doc.edit_text(0, 0, "Total due Z")
    out = doc.output()
    assert shape(out, "Z") and not any(shape(out, c) for c in "JQX")


def test_a_font_kept_in_another_way_is_refused_with_a_reason():
    with pikepdf.open(io.BytesIO(arial_pdf("Total due", "word"))) as pdf:
        fd = pdf.pages[0].Resources.Font.F.DescendantFonts[0].FontDescriptor
        fd.FontFile3 = pdf.make_stream(fd.FontFile2.read_bytes(), Subtype=Name.OpenType)
        del fd.FontFile2
        buf = io.BytesIO()
        pdf.save(buf)
    doc = Document(buf.getvalue())
    with pytest.raises(EditError, match="embedded format"):
        doc.edit_text(0, 0, "Total due Q")
    assert doc.replace_all("due", "Q")[1]       # reported, and nothing breaks off


def test_the_head_start_leaves_pdfium_to_the_window(monkeypatch):
    """PDFium works for one thread at a time; two at once end the program."""
    with pikepdf.open(io.BytesIO(arial_pdf("Total due", "simple"))) as pdf:
        font = pdf.pages[0].Resources.Font.F
        del font.Widths, font.FirstChar, font.LastChar
        font.FontDescriptor.FontFile2 = pdf.make_stream(
            slower(font.FontDescriptor.FontFile2.read_bytes()))
        buf = io.BytesIO()
        pdf.save(buf)
    seen = []
    monkeypatch.setattr(render, "glyphs", lambda *a: seen.append(threading.current_thread()) or {})
    fonts._known.clear()
    t = threading.Thread(target=fonts.prepare, args=(buf.getvalue(), 0))
    t.start()
    t.join()
    assert not seen


def slower(program: bytes) -> bytes:
    """The same font with letters that are a little wider."""
    font, out = TTFont(io.BytesIO(program)), io.BytesIO()
    for name, (wide, left) in list(font["hmtx"].metrics.items()):
        font["hmtx"][name] = wide + 60, left
    font.save(out)
    return out.getvalue()


@pytest.mark.parametrize("content, query", [
    (b"14 TL (This is a well-) Tj T* (known problem of Smith-) Tj T* (Jones) Tj", "well-"),
    (b"14 TL (This is a well-) Tj T* (known problem of Smith-) Tj T* (Jones) Tj", "Smith- Jones"),
    (b"(Signed by ) Tj /Span <</ActualText (X)>> BDC (Alice) Tj EMC ( Smith) Tj", "Alice Smith"),
    (b"[(A) 300 (A) 300 (A) ] TJ", "AAA"), (b"[(ll) 200 (ll)] TJ", "llll")])
def test_text_that_another_program_reads_differently_is_found(content, query, monkeypatch):
    """Such a page comes last, but it comes."""
    data = raw_pdf(b"BT /F1 12 Tf 40 250 Td " + content + b" ET")
    assert Document(data).find_on(0, query)
    monkeypatch.setattr(workers, "_doc", Document(data))
    monkeypatch.setattr(workers, "_view", None)
    monkeypatch.setattr(workers, "_plain", {})
    (page, words), = workers._search(None, [0], query, False, closely=False)
    if words is None:
        (page, words), = workers._search(None, [0], query, False, closely=True)
    assert page == 0 and words.lines == Document(data).words(0).lines


def test_an_edited_page_is_drawn_whatever_its_parts_are_called():
    data = letterhead(1, names=("A", "Rect"))
    doc = Document(data)
    doc.edit_text(0, 0, "Final report")
    report = verify.compare(data, doc.output(), doc.state.touched)
    assert report.pages[0].drawn and report.text_changes == [(0, "Draft report", "Final report")]


def test_lines_that_stay_are_not_listed_on_a_long_page():
    a = [f"line {i}" for i in range(1500)]
    b = ["first", *a[1:-1], "last"]
    assert verify.text_changes("\n".join(a), "\n".join(b)) == [("line 0", "first"),
                                                               ("line 1499", "last")]


def test_a_check_given_up_at_once_leaves_no_helper(monkeypatch):
    started = []

    class Pool:
        def __init__(self, *a):
            started.append(self)

        def submit(self, *a):
            raise AssertionError("work for nobody")

        def shutdown(self, **kw):
            pass
    go = threading.Event()
    share = workers._share
    monkeypatch.setattr(workers, "_share", lambda d: go.wait(5) and share(d))
    monkeypatch.setattr(workers, "ProcessPoolExecutor", Pool)
    steps = workers.apart(len, b"abc")
    next(steps)
    steps.close()
    go.set()
    for t in threading.enumerate():
        if t is not threading.main_thread() and t.daemon and "run" in t.name:
            t.join(5)
    assert not started


def test_the_check_knows_where_else_shared_text_is_drawn():
    data = letterhead()
    doc = Document(data)
    doc.edit_text(0, 0, "Final report")
    report = verify.compare(data, doc.output(), doc.state.touched, shared=doc.shared_changes())
    assert report.clean and {p for p, *_ in report.text_changes} == {0, 1, 2, 3}
    # Without that it says that other pages changed, and not that all is well.
    assert not verify.compare(data, doc.output(), doc.state.touched).clean


def test_a_line_that_cannot_be_changed_is_named_on_every_page_that_draws_it():
    doc = Document(letterhead(3))
    count, failed = doc.replace_all("Draft report", "Привет")
    assert not count and [p for p, *_ in failed] == [0, 1, 2]


@pytest.mark.parametrize("size, rough", [((9000, 9000), False), ((90000, 90000), True)])
def test_huge_pages_are_compared_in_pieces(size, rough, monkeypatch):
    monkeypatch.setattr(verify, "MOST_PIXELS", 1_000_000)
    data = raw_pdf(b"BT /F1 12 Tf 40 250 Td (Corner) Tj ET 7000 7000 60 60 re f")
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.pages[0].MediaBox = [0, 0, *size]
        buf = io.BytesIO()
        pdf.save(buf)
    before = buf.getvalue()
    after = before.replace(b"7000 7000 60 60 re", b"7000 7100 60 60 re")
    if after == before:
        with pikepdf.open(io.BytesIO(before)) as pdf:
            stream = pdf.pages[0].Contents
            stream.write(stream.read_bytes().replace(b"7000 7000", b"7000 7100"))
            buf = io.BytesIO()
            pdf.save(buf)
        after = buf.getvalue()
    report = verify.compare(before, after, {}, dpi=36)
    assert not report.clean and bool(report.unsure) == rough and (rough or report.outside)


def test_a_check_that_takes_too_long_is_stopped_and_said(monkeypatch):
    def slow(*_a, **_k):
        yield
        raise TimeoutError
    monkeypatch.setattr(verify, "LARGE", 0)
    monkeypatch.setattr(workers, "apart", slow)
    data = letterhead(1)
    *_, report = verify.compare_steps(data, data, {}, apart=True)
    assert not report.clean and not report.problems and "too long" in report.unsure[0]


def test_streams_packed_in_layers_are_left_to_another_process():
    for text in (b"/Filter [/FlateDecode /FlateDecode]", b"/Filter 5 0 R", b"/Filter[5 0 R]",
                 b"/Fil#74er [/FlateDecode /FlateDecode]"):
        assert verify._LAYERED.search(text)
    assert not verify._LAYERED.search(b"/Filter /FlateDecode /Filter [/FlateDecode]")
