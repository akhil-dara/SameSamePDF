import io

import numpy as np
import pikepdf
import pytest
from conftest import ARIAL, arial_pdf, operators, raw_pdf, resave, spaced, standard

from samesamepdf import metadata as M
from samesamepdf import render
from samesamepdf.document import Document, ReadOnly
from samesamepdf.edit import EditError
from samesamepdf.rawpdf import DamagedPdf, RawFile
from samesamepdf.verify import compare, misplaced


def find(doc, text):
    for page in range(doc.page_count):
        for line in doc.page_text(page).lines:
            if text in line.text:
                return page, line
    raise AssertionError(f"{text!r} not found")


def change(doc, old, new, align="auto"):
    page, line = find(doc, old)
    return page, line, doc.edit_text(page, line.index, line.text.replace(old, new, 1), align)


def assert_faithful(doc, texts):
    for mode in ("same", "append"):
        out = doc.output(mode)
        rep = compare(doc.base, out, doc.state.touched)
        assert rep.outside == 0
        assert rep.problems == []
        assert rep.objects_added == []
        assert rep.same_keys
        for page, boxes in doc.state.touched.items():
            assert not misplaced(render.open_pdf(out)[page], doc.page_text(page).lines, boxes)
        assert mode == "append" or rep.same_order
        assert [t[2].strip() for t in rep.text_changes] == texts
        assert sum(p.inside for p in rep.pages) > 0
    return rep


@pytest.mark.parametrize("make,old,new,result", [
    (standard, "March (page one)", "April (p. 1)", "Statement for April (p. 1)"),
    (standard, "label 12", "tag 7", "Rotated tag 7"),
    (standard, "Second", "Next", "Next page text"),
    (operators, "(nested", "(deep", "First (deep (x)) line"),
    (operators, "Second", "2nd", "2nd line here"),
    (operators, "two", "twenty", "Third line hereone twenty three four"),
    (operators, "three", "3", "Third line hereone two 3 four"),
    (operators, "Hex text", "Code", "Code"),
    (operators, "Inside", "Within", "Within a form")])
def test_only_the_edited_line_changes(variant, make, old, new, result):
    doc = Document(variant(make()))
    change(doc, old, new)
    assert_faithful(doc, [result])


@pytest.mark.parametrize("old,new,align,edge", [
    ("98.10", "1,098.10", "right", "x1"), ("A centred", "One very centred", "center", "mid"),
    ("Statement", "Report", "left", "x0")])
def test_alignment_is_detected_and_kept(old, new, align, edge):
    doc = Document(standard())
    page, before, result = change(doc, old, new)
    _, after = find(doc, new)
    assert result.align == align
    get = {"x0": lambda ln: ln.x0, "x1": lambda ln: ln.x1, "mid": lambda ln: ln.x0 + ln.x1}[edge]
    assert get(after) == pytest.approx(get(before), abs=0.05)


def test_keeping_both_edges_moves_only_word_gaps():
    doc = Document(standard())
    _, before, _ = change(doc, "March", "April", "width")
    _, after = find(doc, "April")
    assert after.x0 == pytest.approx(before.x0, abs=0.05)
    assert after.x1 == pytest.approx(before.x1, abs=0.05)


def gaps(line):
    """Distance after each character, beyond its own width, in thousandths of an em."""
    return {a.text + b.text: round(1000 * (b.x0 - a.x1) / a.op.em)
            for a, b in zip(line.chars, line.chars[1:])}


def test_new_letters_are_kerned_like_the_rest():
    doc = Document(spaced())
    change(doc, "AVATAR", "TAVARXA")
    got = gaps(find(doc, "TAVARXA")[1])
    assert (got["TA"], got["AV"], got["VA"], got["AR"]) == (-70, -90, -90, -30)
    assert_faithful(doc, ["TAVARXA"])


def test_new_letters_are_tracked_like_the_rest():
    doc = Document(spaced())
    change(doc, "opened", "painted")
    assert set(gaps(find(doc, "painted")[1]).values()) == {50}


@pytest.mark.parametrize("align", ["left", "auto"])
def test_new_word_gaps_match_the_stretched_ones(align):
    doc = Document(spaced())
    page, before, result = change(doc, "six", "to me", align)
    _, after = find(doc, "to me")
    got = [round(1000 * (b.x0 - a.x1) / a.op.em)
           for a, b in zip(after.chars, after.chars[1:]) if a.text == " "]
    assert len(got) == 5 and max(got) - min(got) <= 1
    if align == "auto":
        assert result.align == "width" and after.x1 == pytest.approx(before.x1, abs=0.05)
    else:
        assert got[0] == 200


def test_separate_length_objects_stay_readable():
    doc = Document(spaced())
    change(doc, "ten", "eleven")
    assert_faithful(doc, ["one two six eleven red"])
    assert b"5 0 obj\n" in doc.output("same")


def test_only_pages_that_use_a_changed_object_are_drawn():
    from samesamepdf.verify import pages_to_draw
    doc = Document(standard())
    change(doc, "Second", "Next")
    out = doc.output()
    assert pages_to_draw(doc.base, out) == {1}
    assert [p.drawn for p in compare(doc.base, out, doc.state.touched).pages] == [False, True]
    # A shared font change reaches every page.
    font = next(n for n in doc.raw.entries if b"/Helvetica" in doc.raw.object(n).body)
    doc.commit("font", {font: doc.body(font).replace(b"/Helvetica", b"/Courier")})
    assert pages_to_draw(doc.base, doc.output()) == {0, 1}
    assert compare(doc.base, doc.output(), doc.state.touched).outside > 0


def test_neighbouring_cell_does_not_move():
    doc = Document(standard())
    _, right = find(doc, "Right cell")
    change(doc, "Left cell", "Left cell, now longer")
    assert find(doc, "Right cell")[1].x0 == right.x0
    *_, result = change(doc, "Left cell", "Left cell that is really very much longer")
    assert any("Right cell" in n for n in result.notes)


def test_undo_redo_and_preview():
    doc = Document(standard())
    base = doc.data
    page, line = find(doc, "March")
    data, result = doc.preview_text(page, line.index, "Preview")
    assert data != base and result.line.text == "Preview"
    assert doc.data == base and not doc.modified and not doc.undo_stack
    change(doc, "March", "April")
    edited = doc.data
    doc.undo()
    assert doc.data == base and not doc.modified
    doc.redo()
    assert doc.data == edited


def test_failed_edit_leaves_no_trace():
    doc = Document(standard())
    base = doc.data
    for bad in ("Zażółć", "नमस्ते", "שלום"):
        with pytest.raises(EditError):
            change(doc, "March", bad)
    assert doc.data == base and not doc.undo_stack


def test_replace_all_can_be_stopped():
    doc = Document(standard())
    base = doc.data
    assert doc.replace_all("page", "sheet", progress=lambda i, n: i < 1) == (0, [])
    assert doc.data == base and not doc.modified and not doc.undo_stack


def test_replace_all_is_one_step():
    doc = Document(standard())
    n, failed = doc.replace_all("cell", "box")
    assert (n, failed) == (2, []) and len(doc.undo_stack) == 1
    assert_faithful(doc, ["Left box Right box"])
    doc.undo()
    assert not doc.modified
    n, failed = doc.replace_all("cell", "ж")
    assert n == 0 and len(failed) == 2 and not doc.modified


@pytest.mark.skipif(not ARIAL.exists(), reason="needs Arial")
@pytest.mark.parametrize("style", ["word", "chrome", "skia", "ranges", "simple"])
def test_missing_letters_come_from_the_same_font(style):
    """The result must look exactly like a page that had the text from the start."""
    old, new = "Total due 2024", "Total due Quiz: 95% é"
    doc = Document(arial_pdf(old, style))
    font = doc.page_text(0).lines[0].ops[0].font
    assert font.encode("Q") is None and font.encode("T")
    *_, result = change(doc, "2024", "Quiz: 95% é")
    assert "Added" in result.notes[0] and len(doc.undo_stack) == 1
    assert_faithful(doc, [new])
    after = doc.page_text(0).lines[0].ops[0].font
    assert after.name == font.name and after.encode("Q")
    ideal = arial_pdf(new, style, old + new)
    a, b = (render.image(render.open_pdf(d)[0], 3) for d in (doc.data, ideal))
    assert np.array_equal(a, b)
    change(doc, "Quiz", "Jazz")     # the font can grow again
    assert_faithful(doc, ["Total due Jazz: 95% é"])


@pytest.mark.skipif(not ARIAL.exists(), reason="needs Arial")
def test_a_different_version_of_the_font_is_refused(monkeypatch):
    from samesamepdf import fonts
    other = [(ARIAL.with_name("ariali.ttf"), 0)]
    monkeypatch.setattr(fonts, "_known", {})
    monkeypatch.setattr(fonts, "installed_faces", lambda family: other)
    with pytest.raises(EditError, match="different version"):
        change(Document(arial_pdf("Total due 2024", "word")), "2024", "Quiz")
    monkeypatch.setattr(fonts, "_known", {})
    monkeypatch.setattr(fonts, "installed_faces", lambda family: [])
    with pytest.raises(EditError, match="not installed"):
        change(Document(arial_pdf("Total due 2024", "word")), "2024", "Quiz")


def test_qt_font_names_are_understood():
    from samesamepdf.fonts import _keys
    assert _keys("TimesNewRoman-0-400")[1] == "timesnewroman"
    assert _keys("Arial-1-700")[1] == "arialbolditalic"
    assert _keys("Calibri-Bold") == ["calibribold"]


def test_save_round_trip(tmp_path):
    path = tmp_path / "a.pdf"
    path.write_bytes(standard())
    doc = Document.open(path)
    change(doc, "March", "April")
    doc.save()
    assert not doc.modified and list(tmp_path.iterdir()) == [path]
    assert find(Document.open(path), "April")


def test_encrypted_is_read_only():
    data = resave(standard(), encryption=pikepdf.Encryption(owner="o", user=""))
    doc = Document(data)
    assert doc.locked and doc.page_text(0).lines
    with pytest.raises(ReadOnly):
        change(doc, "March", "April")
    with pytest.raises(ReadOnly):
        Document(resave(standard(), encryption=pikepdf.Encryption(owner="o", user="u")))


def test_damaged_index_is_rebuilt():
    doc = Document(standard().replace(b"startxref", b"startxrxx"))
    assert doc.repaired
    change(doc, "March", "April")
    assert_faithful(doc, ["Statement for April (page one)"])


def with_odd_entry(kind: str, offset: int, used: bool = False) -> bytes:
    """A healthy file whose index also lists object 6, which is not in the file."""
    text = b"BT /F1 12 Tf 40 150 Td (Rent for March) Tj ET"
    out, at = b"%PDF-1.7\n", {}
    for n, body in enumerate((
            b"<</Type/Catalog/Pages 2 0 R%s>>" % (b"/Extra 6 0 R" if used else b""),
            b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents 4 0 R"
            b"/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>\nstream\n%s\nendstream" % (len(text), text),
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"), 1):
        at[n] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    at[6], start = offset, len(out)
    if kind == "table":
        out += b"xref\n0 7\n0000000000 65535 f \n"
        out += b"".join(b"%010d 00000 n \n" % at[n] for n in range(1, 7))
        out += b"trailer\n<</Size 7/Root 1 0 R>>\n"
    else:
        rows = b"\0" * 7 + b"".join(b"\1" + o.to_bytes(4, "big") + b"\0\0"
                                   for o in [*(at[n] for n in range(1, 7)), start])
        out += (b"7 0 obj\n<</Type/XRef/Size 8/W[1 4 2]/Root 1 0 R/Length %d>>\nstream\n%s\n"
                b"endstream\nendobj\n" % (len(rows), rows))
    return out + b"startxref\n%d\n%%%%EOF\n" % start


@pytest.mark.parametrize("kind", ["table", "stream"])
@pytest.mark.parametrize("offset", [0, 30, 99999])
def test_an_odd_entry_that_nothing_uses_does_not_cause_a_rebuild(kind, offset):
    data = with_odd_entry(kind, offset)
    doc = Document(data)
    assert not doc.repaired and doc.base == data
    change(doc, "March", "September")
    for mode in ("same", "append"):
        out = doc.output(mode)
        rep = compare(doc.base, out, doc.state.touched)
        assert rep.clean and rep.same_keys and not rep.objects_added and rep.objects_changed == [4]
        assert Document(out).page_text(0).lines[0].text == "Rent for September"
        assert not Document(out).repaired
    M.change(doc, {"Title": "Rent"}, {}, "Edit")        # needs a new object, not number 6
    out = Document(doc.output())
    assert not out.repaired and M.read(out).info_text() == {"Title": "Rent"}
    assert max(out.raw.entries) == (7 if kind == "table" else 8)


@pytest.mark.parametrize("kind", ["table", "stream"])
def test_a_wrong_entry_that_something_uses_still_causes_a_rebuild(kind):
    doc = Document(with_odd_entry(kind, 30, used=True))
    assert doc.repaired
    change(doc, "March", "April")
    assert compare(doc.base, doc.data, doc.state.touched).clean


@pytest.mark.parametrize("start", [b"40", b"4294967296"])
def test_an_index_that_lists_objects_under_wrong_numbers_is_rebuilt(start):
    """Nothing uses the wrong numbers here, but the right ones are missing from the index."""
    data = with_odd_entry("table", 0)
    rows = data.index(b"0000000000 65535 f")
    row = [data[rows + 20 * k:rows + 20 * k + 20] for k in range(7)]
    data = (data[:rows - 4] + b"0 3\n" + b"".join(row[:3]) + start + b" 3\n" + b"".join(row[3:6])
            + data[rows + 140:])
    with pytest.raises(DamagedPdf):
        RawFile(data)
    if start == b"40":
        return      # QPDF finds nothing wrong with this one, but it has no pages for it
    doc = Document(data)
    assert doc.repaired and doc.page_text(0).lines[0].text == "Rent for March"
    change(doc, "March", "April")
    M.change(doc, {"Title": "Rent"}, {}, "Edit")
    for mode in ("same", "append"):
        out = Document(doc.output(mode))
        assert not out.repaired and out.page_text(0).lines[0].text == "Rent for April"
        assert M.read(out).info_text()["Title"] == "Rent"


def test_signed_file_keeps_the_signed_bytes():
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        sig = pikepdf.Dictionary(Type=pikepdf.Name.Sig, Name="Ann", ByteRange=[0, 1, 2, 3])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=[pdf.make_indirect(
            pikepdf.Dictionary(FT=pikepdf.Name.Sig, T="S", V=sig))])
        buf = io.BytesIO()
        pdf.save(buf)
    doc = Document(buf.getvalue())
    assert doc.signatures()[0].name == "Ann"
    change(doc, "March", "April")
    with pytest.raises(ReadOnly):
        doc.output("same")
    assert doc.output("append").startswith(doc.base)


@pytest.mark.skipif(not ARIAL.exists(), reason="needs Arial")
@pytest.mark.parametrize("style", ["chrome", "simple"])
def test_letters_without_a_listed_width_get_one(style):
    """Word embeds more letters than it lists widths for; those must not pile up."""
    doc = Document(arial_pdf("Total due 2024", style, "Total due 2024mWx", "Total due 2024"))
    *_, result = change(doc, "2024", "mWxmW")
    assert result.notes == []
    assert_faithful(doc, ["Total due mWxmW"])
    ideal = arial_pdf("Total due mWxmW", style, "Total due 2024mWx")
    a, b = (render.image(render.open_pdf(d)[0], 3) for d in (doc.data, ideal))
    assert np.array_equal(a, b)


def test_wrong_letter_positions_are_reported():
    data = standard()
    doc = Document(data)
    page, line = find(doc, "March")
    pdf = render.open_pdf(data)
    assert misplaced(pdf[page], [line], [line.bbox]) == []
    for c in line.chars[5:]:
        c.x0 += 3
    assert len(misplaced(pdf[page], [line], [line.bbox])) > 10


def test_page_contents_that_need_another_program_can_be_checked():
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        odd = pdf.make_stream(b"packed like a scan")
        odd.Filter = pikepdf.Name.JBIG2Decode
        page = pdf.pages[1].obj
        page.Contents = pikepdf.Array([page.Contents, odd])
        out = io.BytesIO()
        pdf.save(out)
    doc = Document(out.getvalue())
    change(doc, "March", "April")
    report = compare(doc.base, doc.output(), doc.state.touched)
    assert report.clean and len(report.text_changes) == 1


def test_text_that_several_pages_share_is_expected_to_change_on_all_of_them():
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        pdf.pages.append(pdf.pages[0])
        out = io.BytesIO()
        pdf.save(out)
    doc = Document(out.getvalue())
    change(doc, "March", "April")
    assert set(doc.state.touched) == {0, 2}
    report = compare(doc.base, doc.output(), doc.state.touched)
    assert report.clean and {page for page, *_ in report.text_changes} == {0, 2}


@pytest.mark.parametrize("size, matrix", [(1, b"11 0 0 11"), (11, b"1 0 0 1"), (1000, b".011 0 0 .011")])
def test_what_follows_a_moved_word_stays_exactly_where_it_was(size, matrix):
    """A page can place its text in units of any size, so rounding must not depend on them."""
    unit = float(matrix.split()[0])
    # The numbers have more digits in one place than in the next, as in many files.
    moves = ((63, 0, b"official"), (34, 0, b"acts"), (-97, -20, b"The next line"), (90, 0, b"of it"))
    rows = b" ".join(b"%.*f %.3f Td (%s) Tj" % (3 + k % 2, x / unit, y / unit, t)
                     for k, (x, y, t) in enumerate(moves))
    doc = Document(raw_pdf(b"BT /F1 %d Tf %.6f Tc " % (size, size * 0.00137) + matrix + b" 40 200 Tm (Of the many) Tj " + rows
                           + b" ET"))

    def places():
        return {c.text: (c.op.base, c.x0) for ln in doc.page_text(0).lines if ln.index
                for c in ln.chars if c.op}
    line, before = doc.page_text(0).lines[0], places()
    assert line.text == "Of the many official acts" and before
    for new in ("Of the many formal acts", "Of the few official acts", "Of the many unofficial acts"):
        doc.edit_text(0, 0, new)
        assert doc.page_text(0).lines[0].text == new
        for a, b in zip(places().values(), before.values(), strict=True):
            assert a == pytest.approx(b, abs=2e-4)
