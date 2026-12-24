"""Faults that real files showed, each in the smallest file that has it."""
import io
import json
import zlib

import pikepdf
import pytest
from conftest import raw_pdf, standard, with_xmp
from fontTools import agl
from fontTools.subset import Options, Subsetter
from fontTools.ttLib import TTFont

from samesamepdf import metadata as M
from samesamepdf import render
from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.rawpdf import Changes, RawFile, patch_dict, write_in_place
from samesamepdf.verify import compare, misplaced

# ------------------------------------------------------------------- templates


def template(tmp_path, data, **change):
    path = tmp_path / "t.json"
    path.write_text(json.dumps({**M.export_template(M.read(Document(data))), **change}), "utf-8")
    return M.load_template(path)


def xmp_of(doc):
    return {n: p.text for n, p in M.read(Document(doc.output())).xmp.properties().items()}


def test_a_template_brings_the_address_of_an_unusual_prefix(tmp_path):
    t = template(tmp_path, with_xmp(standard()))
    assert t["namespaces"] == {"acme": "http://example.com/acme/"}
    doc = Document(standard())
    assert M.apply_template(doc, t)
    assert xmp_of(doc)["acme:Ref"] == "R-7"
    assert b'xmlns:acme="http://example.com/acme/"' in M.read(doc).xmp_raw


def test_a_template_finds_the_same_property_under_another_prefix(tmp_path):
    t = template(tmp_path, with_xmp(standard()))
    other = with_xmp(standard()).replace(b"acme:", b"corp:").replace(b":acme=", b":corp=") \
        .replace(b"R-7", b"R-1")
    doc = Document(other)
    M.apply_template(doc, t)
    assert xmp_of(doc)["corp:Ref"] == "R-7" and "acme:Ref" not in xmp_of(doc)


def test_a_template_without_addresses_still_loads(tmp_path):
    path = tmp_path / "old.json"
    path.write_text('{"info": {"Title": "New"}, "xmp": {"dc:title": "New"}}', "utf-8")
    doc = Document(with_xmp(standard()))
    M.apply_template(doc, M.load_template(path))
    assert xmp_of(doc)["dc:title"] == "New"
    path.write_text('{"xmp": {"dc:title": "New", "acme:Ref": "R-9"}}', "utf-8")
    t = M.load_template(path)
    M.apply_template(doc, t)            # this file knows the prefix itself
    assert xmp_of(doc)["acme:Ref"] == "R-9"
    plain = Document(standard())
    with pytest.raises(M.MetadataError, match="acme:Ref.*address"):
        M.apply_template(plain, t)
    assert not plain.modified


def test_bad_addresses_in_a_template_are_refused(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"namespaces": {"acme": null}}', "utf-8")
    with pytest.raises(M.MetadataError, match="not a metadata template"):
        M.load_template(path)


def test_importing_a_property_with_an_unusual_prefix_stored_as_an_attribute():
    source = with_xmp(standard()).replace(b"<acme:Ref>R-7</acme:Ref>", b" " * 24) \
        .replace(b'xmp:CreatorTool="Tool A"', b'acme:Ref="R-7"' + b" " * 10)
    doc = Document(standard())
    assert M.import_fields(doc, M.read(Document(source)), ["acme:Ref"])
    assert xmp_of(doc)["acme:Ref"] == "R-7"


# ----------------------------------------------------------------- helpers

def edit(data, old, new, align="auto", page=0):
    """(document, line before, result) after one edit that must be the only visible change."""
    doc = Document(data)
    line = next(ln for ln in doc.page_text(page).lines if old in ln.text)
    result = doc.edit_text(page, line.index, line.text.replace(old, new, 1), align)
    return doc, line, result


def assert_clean(doc, text=None):
    """Nothing changed outside the reported area, and the page reads as it should."""
    rep = compare(doc.base, doc.output(), doc.state.touched)
    assert rep.outside == 0 and rep.problems == [] and rep.objects_added == []
    assert rep.same_keys and rep.same_order
    assert sum(p.inside for p in rep.pages) > 0
    if text is not None:
        assert text in render.text(render.open_pdf(doc.output())[0])


def handmade(*bodies, header=b"%PDF-1.4\n") -> bytes:
    """A file of exactly these objects, numbered from 1; the first is the catalog."""
    out, at = header, []
    for i, body in enumerate(bodies, 1):
        at.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    n = len(bodies) + 1
    return (out + b"xref\n0 %d\n0000000000 65535 f \n" % n
            + b"".join(b"%010d 00000 n \n" % o for o in at)
            + b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (n, len(out)))


def stream(data: bytes, keys=b"") -> bytes:
    return b"<<%s/Length %d>>\nstream\n" % (keys, len(data)) + data + b"\nendstream"


def with_font(font: bytes, text: bytes, *extra) -> bytes:
    """A page whose one font is the given dictionary; extra objects are numbered from 6."""
    return handmade(b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
                    b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 300]/Contents 4 0 R"
                    b"/Resources<</Font<</F1 5 0 R>>>>>>", stream(text), font, *extra)


# --------------------------------------------------------------------- clips

CLIPPED = (b"q 20 20 200 260 re W* n BT /F1 12 Tf 30 250 Td (Short line) Tj ET Q "
           b"BT /F1 12 Tf 30 100 Td (Free line) Tj ET")


@pytest.mark.parametrize("text", [
    CLIPPED, CLIPPED.replace(b"q 20 20 200 260 re", b"q .5 0 0 .5 0 0 cm 40 40 400 520 re")
    .replace(b"n BT", b"n 2 0 0 2 0 0 cm BT"),
    CLIPPED.replace(b"W* n", b"0 0 390 290 re W n q 0 0 220 290 re W n").replace(b"Q", b"Q Q"),
    CLIPPED.replace(b"20 20 200 260 re", b"0 1 -1 0 300 0 cm 20 80 260 200 re")
    .replace(b"n BT", b"n 0 -1 1 0 0 300 cm BT")])
def test_text_that_a_clip_would_hide_counts_as_off_the_page(text):
    doc = Document(raw_pdf(text))
    with pytest.raises(EditError, match="cut off"):
        doc.edit_text(0, 0, "Short line that goes on past the right side of the clip")
    assert not doc.modified
    doc.edit_text(0, 0, "Short line, longer but inside")
    assert_clean(doc, "longer but inside")
    free = next(ln for ln in doc.page_text(0).lines if ln.text == "Free line")
    doc.edit_text(0, free.index, "Free line that goes on past the right side of the clip")


def test_a_form_hides_what_leaves_its_box():
    with pikepdf.open(io.BytesIO(raw_pdf(b"q 1 0 0 1 20 200 cm /X Do Q"))) as pdf:
        res = pdf.pages[0].Resources
        res.XObject = pikepdf.Dictionary(X=pdf.make_stream(
            b"BT /F1 12 Tf 10 10 Td (In a form) Tj ET", Type=pikepdf.Name.XObject,
            Subtype=pikepdf.Name.Form, BBox=[0, 0, 150, 40], Resources=res))
        buf = io.BytesIO()
        pdf.save(buf)
    doc = Document(buf.getvalue())
    with pytest.raises(EditError, match="cut off"):
        doc.edit_text(0, 0, "In a form that is too narrow for all of this")
    doc.edit_text(0, 0, "In a form, a bit longer")


@pytest.mark.parametrize("clip,new", [
    (b"20 247 300 20 re", "Short gypsy line"),          # descenders are cut off as before
    (b"20 20 62.5 260 re", "Short lind"),               # only the side bearing sticks out
    (b"0 0 m 100 0 l 50 300 l h", "Short lind"),        # not a rectangle
    (b"20 20 40 260 re", "Short linf")])                # reached past the clip already
def test_a_clip_is_no_reason_to_refuse_what_was_fine(clip, new):
    doc = Document(raw_pdf(CLIPPED.replace(b"20 20 200 260 re", clip)))
    line = next(ln for ln in doc.page_text(0).lines if ln.text == "Short line")
    assert not doc.edit_text(0, line.index, new).off_page


def test_text_is_not_written_where_a_clip_of_another_form_hides_it():
    doc = Document(raw_pdf(CLIPPED.replace(b"20 20 200 260 re", b"0 0 m 100 0 l 50 300 l h")))
    line = next(ln for ln in doc.page_text(0).lines if ln.text == "Short line")
    with pytest.raises(EditError, match="cut off"):
        doc.edit_text(0, line.index, "Short line that goes on and on")


# ------------------------------------------------- where letters really are drawn

def test_letters_that_reach_out_of_their_box_are_inside_the_reported_area():
    """An italic f reaches far to both sides of the width it takes up."""
    doc, *_ = edit(with_font(b"<</Type/Font/Subtype/Type1/BaseFont/Times-Italic"
                             b"/Encoding/WinAnsiEncoding>>",
                             b"BT /F1 90 Tf 40 150 Td (free) Tj ET"), "free", "erf")
    assert_clean(doc)


TYPE3 = (b"<</Type/Font/Subtype/Type3/FontMatrix[%s]/FontBBox[%s]/FirstChar 97/LastChar 98"
         b"/Widths[50 50]/CharProcs<</a 6 0 R/b 7 0 R>>/Resources<<>>"
         b"/Encoding<</Type/Encoding/Differences[97/a/b]>>>>")


@pytest.mark.parametrize("matrix,box,tm,y", [
    (b".01 0 0 -.01 0 0", b"0 0 1 -1", b"1 0 0 1", b"-"),       # the box is in the wrong unit
    (b"1 0 0 -1 0 0", b"0 -10 50 80", b".01 0 0 -.01", b"")])   # mirrored twice, so upright
def test_fonts_made_of_drawings_get_a_box_around_the_drawing(matrix, box, tm, y):
    data = with_font(TYPE3 % (matrix, box), b"BT /F1 40 Tf " + tm + b" 40 150 Tm (abba) Tj ET",
                     stream(b"50 0 d0 5 0 40 " + y + b"70 re f"),
                     stream(b"50 0 d0 5 0 40 " + y + b"40 re f"))
    doc, line, _ = edit(data, "abba", "baba")
    assert line.main.height == pytest.approx(40, rel=0.4)
    assert line.bbox[1] < 151 and line.bbox[3] > 170
    assert_clean(doc)


# ----------------------------------------------- fonts that are not in the file

def test_unlisted_widths_are_those_of_the_letter_that_is_drawn():
    """The text map says one letter, the encoding draws another; the drawn one sets the width."""
    cmap = (b"1 begincodespacerange <00> <FF> endcodespacerange\n"
            b"2 beginbfchar <57> <0069> <69> <FFFD> endbfchar")
    data = with_font(b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding"
                     b"/ToUnicode 6 0 R>>", b"BT /F1 20 Tf 40 150 Td (WiWiWi end) Tj ET",
                     stream(cmap))

    doc = Document(data)
    line = doc.page_text(0).lines[0]
    assert misplaced(render.open_pdf(data)[0], [line], [line.bbox]) == []
    assert line.chars[0].x1 - line.chars[0].x0 == pytest.approx(0.944 * 20)
    doc.edit_text(0, 0, line.text + " and 8 more")
    assert_clean(doc)


def test_letters_on_the_page_keep_the_width_they_are_spaced_by():
    """Only the space has a width here; every other letter takes the font's fallback width."""
    data = with_font(b"<</Type/Font/Subtype/TrueType/BaseFont/Arial-ItalicMT/FirstChar 32"
                     b"/LastChar 32/Widths[278]/FontDescriptor 6 0 R>>",
                     b"BT /F1 12 Tf 40 150 Td (Hello, 864847) Tj ET",
                     b"<</Type/FontDescriptor/FontName/Arial-ItalicMT/Flags 4/MissingWidth 750"
                     b"/FontBBox[0 0 625 625]/ItalicAngle 0/Ascent 625/Descent 0/CapHeight 625"
                     b"/StemV 93>>")
    doc = Document(data)
    result = doc.edit_text(0, 0, "Hello, 748468")
    assert len(result.objects) == 1         # the page, and nothing about the font
    chars = doc.page_text(0).lines[0].chars
    assert chars[-1].x1 - chars[-1].x0 == pytest.approx(9)
    assert_clean(doc)


def test_an_unknown_font_is_measured_as_it_is_shown():
    data = raw_pdf(b"BT /F1 12 Tf 40 150 Td (No such font exists) Tj ET", (b"Zanzibarico",))
    line = Document(data).page_text(0).lines[0]
    assert misplaced(render.open_pdf(data)[0], [line], [line.bbox]) == []
    doc, *_ = edit(data, "exists", "exists and 8 more")
    assert_clean(doc)


@pytest.mark.parametrize("name,code,text", [
    (b"ZapfDingbats", b"\\135!4", "✽✁✔"), (b"Symbol", b"abG\\267", "αβΓ•"),
    (b"Symbol,Bold", b"ab", "αβ"), (b"Wingdings", b"ab", "\ufffd\ufffd")])
def test_symbol_fonts_do_not_draw_ordinary_letters(name, code, text):
    data = raw_pdf(b"BT /F1 20 Tf 40 150 Td (" + code + b") Tj ET", (name,))
    data = data.replace(b"/Encoding/WinAnsiEncoding", b" " * 25)
    doc = Document(data)
    assert doc.page_text(0).lines[0].text == text
    with pytest.raises(EditError, match="has no “a”"):
        doc.edit_text(0, 0, text + "a")
    if len(text) > 2:
        doc.edit_text(0, 0, text[::-1])
        assert_clean(doc)


def test_the_tables_for_symbol_fonts_are_right():
    enc = pytest.importorskip("reportlab.pdfbase._fontdata_enc_symbol").SymbolEncoding
    from samesamepdf.fonts import SYMBOL, ZAPF, glyph_text
    for code, name in enumerate(enc):
        if not name or name.endswith(("serif", "sans")):
            continue
        # The glyph names of three Greek letters stand for the signs made from them.
        want = {"Delta": "Δ", "Omega": "Ω", "mu": "μ"}.get(name) or agl.toUnicode(name)
        assert glyph_text(SYMBOL[code]) == want, (hex(code), name)

    enc = pytest.importorskip("reportlab.pdfbase._fontdata_enc_zapfdingbats").ZapfDingbatsEncoding
    for code, name in enumerate(enc):
        if name:
            assert glyph_text(ZAPF[code]) == agl.toUnicode(name, True), (hex(code), name)


# ------------------------------------------------ which operator takes new letters

def test_new_letters_are_never_drawn_with_the_font_of_a_space():
    """The space after the number is set in another font, where codes mean other letters."""
    other = (b"<</Type/Font/Subtype/Type1/BaseFont/Courier/Encoding<</Type/Encoding"
             b"/Differences[97/z/y/x/w/v/u/t/s/r/q/p/o/n/m/l/k/j/i/h/g/f/e/d/c/b/a]>>>>")
    data = handmade(b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
                    b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 300]/Contents 4 0 R"
                    b"/Resources<</Font<</F1 5 0 R/F2 6 0 R>>>>>>",
                    stream(b"BT /F1 12 Tf 40 150 Td (See 23) Tj /F2 12 Tf ( ) Tj ET"),
                    b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>",
                    other)
    doc = Document(data)
    result = doc.edit_text(0, 0, "See 23 and 8 more")
    assert_clean(doc, "See 23 and 8 more")
    line = doc.page_text(0).lines[0]
    assert line.text == "See 23 and 8 more"
    assert {c.op.font.family for c in line.chars if c.text.strip()} == {"Helvetica"}
    assert [c.x0 for c in result.line.chars] == pytest.approx([c.x0 for c in line.chars], abs=.05)


def test_new_letters_are_refused_where_no_operator_can_draw_them_alike():
    """Only the raised space could take them, and it would raise them too."""
    with pytest.raises(EditError, match="at this place"):
        Document(raw_pdf(b"BT /F1 12 Tf 40 150 Td (See 23) Tj /F2 9 Tf .9 Ts 40 Tz ( ) Tj ET",
                         (b"Helvetica", b"Courier"))).edit_text(0, 0, "See 23 and more")


def test_spaces_that_are_only_gaps_stay_wide_enough_to_be_read():
    words = b"".join(b"%d 0 Td (word) Tj " % (29 if i else 0) for i in range(6))
    text = (b"BT /F1 12 Tf 40 150 Td " + words + b"ET BT /F1 12 Tf 40 135 Td " + words
            + b"ET BT /F1 12 Tf 40 120 Td " + words + b"ET")
    doc = Document(raw_pdf(text))
    new = "word word word word word wordy"
    result = doc.edit_text(0, 1, new)
    assert doc.page_text(0).lines[1].text == new
    assert result.align == "left"
    with pytest.raises(EditError, match="too different in length"):
        Document(raw_pdf(text)).edit_text(0, 1, new, "width")


# ------------------------------------------------------- pages that share a stream

def shared_pages(second=b"<</Font<</F1 5 0 R>>>>"):
    page = b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 300]/Contents %s/Resources%s>>"
    return handmade(
        b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count 3/Kids[3 0 R 6 0 R 7 0 R]>>",
        page % (b"4 0 R", b"<</Font<</F1 5 0 R>>>>"),
        stream(b"BT /F1 12 Tf 40 150 Td (On every page) Tj ET"),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>",
        page % (b"[4 0 R]", second), page % (b"8 0 R", b"<</Font<</F1 5 0 R>>>>"),
        stream(b"BT /F1 12 Tf 40 150 Td (Not here) Tj ET"),
        b"<</Type/Font/Subtype/Type1/BaseFont/Courier/Encoding/WinAnsiEncoding>>")


def test_an_edit_says_which_other_pages_it_changes():
    doc = Document(shared_pages())
    result = doc.edit_text(0, 0, "On some pages")
    assert result.pages == (1,)
    assert any("page 2" in n for n in result.notes)
    touched = {p: result.boxes for p in (0, *result.pages)}
    assert compare(doc.base, doc.output(), touched).outside == 0
    assert Document(shared_pages()).edit_text(2, 0, "Only here").pages == ()


def test_shared_text_that_another_page_draws_differently_is_refused():
    with pytest.raises(EditError, match="page 2"):
        Document(shared_pages(b"<</Font<</F1 9 0 R>>>>")).edit_text(0, 0, "On some pages")


# ----------------------------------------------------------------- file structure

FONT = b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"
PAGE = (b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 300]/Contents 4 0 R"
        b"/Resources<</Font<</F1 5 0 R>>>>>>")


def one_page(content: bytes, *more, font=FONT, page=PAGE):
    return handmade(b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
                    page, content, font, *more)


def syntax(data):
    with pikepdf.open(io.BytesIO(data)) as pdf:
        return pdf.check_pdf_syntax()


def test_a_packed_object_changes_together_with_a_length_that_is_kept_elsewhere():
    """The container of packed objects can have its /Length in an object of its own."""
    buf = io.BytesIO()
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        pdf.save(buf, object_stream_mode=pikepdf.ObjectStreamMode.generate)
    data = buf.getvalue()
    raw = RawFile(data)
    num, entry = next((n, e) for n, e in raw.entries.items() if e[0] == "c")
    box = raw.object(entry[1])
    size = box.stream[1] - box.stream[0]
    with_ref = write_in_place(raw, Changes().with_({
        raw.size: b"%d" % size,
        entry[1]: patch_dict(box.body[:box.node.end], {b"/Length": b"%d 0 R" % raw.size})
        + box.body[box.node.end:]}))
    assert syntax(with_ref) == []
    raw = RawFile(with_ref)
    longer = patch_dict(raw.object(num).body, {b"/Extra": b"(" + bytes(range(65, 91)) * 9 + b")"})
    out = write_in_place(raw, Changes().with_({num: longer}))
    assert syntax(out) == []
    assert b"XYZABC" in RawFile(out).object(num).body


@pytest.mark.parametrize("parms", [b"<</Predictor 1>>", b"[<</Columns 5>>]", b"[null]", b" null"])
def test_decoding_settings_that_change_nothing_stay_in_the_file(parms):
    text = zlib.compress(b"BT /F1 12 Tf 40 150 Td (Some text) Tj ET")
    doc = Document(one_page(stream(text, b"/Filter/FlateDecode/DecodeParms" + parms)))
    doc.edit_text(0, 0, "Some words")
    assert_clean(doc, "Some words")
    assert b"/DecodeParms" + parms in doc.output()


def test_an_unusual_object_is_no_obstacle_to_checking_an_added_revision():
    """A name with a space in it cannot be read as a dictionary by the book."""
    doc = Document(one_page(b"null", b"<</Name /Some,Unicode MS/Other 1>>",
                            stream(b"BT /F1 12 Tf 40 150 Td (Some text) Tj ET"),
                            page=PAGE.replace(b"4 0 R", b"7 0 R")))
    doc.edit_text(0, 0, "Some words")
    for mode in ("same", "append"):
        rep = compare(doc.base, doc.output(mode), doc.state.touched)
        assert rep.problems == [] and rep.objects_changed == [7]


# ------------------------------------------------------------- damaged and odd parts

def test_metadata_that_cannot_be_decoded_is_reported_and_kept():
    data = handmade(b"<</Type/Catalog/Pages 2 0 R/Metadata 6 0 R>>",
                    b"<</Type/Pages/Count 1/Kids[3 0 R]>>", PAGE, TEXT, FONT,
                    stream(b"<~zzzz\x7f\xff~>",
                           b"/Type/Metadata/Subtype/XML/Filter/ASCII85Decode"))
    doc = Document(data)
    assert "not readable" in M.read(doc).problem
    with pytest.raises(M.MetadataError, match="not readable"):
        M.change(doc, xmp={"dc:title": "New"})
    doc.edit_text(0, 0, "Some words")
    assert_clean(doc, "Some words")


def truetype(change=None):
    """A font with a few letters of its own, its descriptor and its program, which change damages."""
    full = TTFont("C:/Windows/Fonts/arial.ttf")
    sub = Subsetter(Options(notdef_outline=True))
    sub.populate(text="Some text")
    sub.subset(full)
    widths = {ch: round(full["hmtx"][full.getBestCmap()[ord(ch)]][0] * 1000 / 2048)
              for ch in "Some text"}
    buf = io.BytesIO()
    full.save(buf)
    program = change(buf.getvalue()) if change else buf.getvalue()
    listed = b" ".join(b"%d" % widths.get(chr(c), 0) for c in range(32, 127))
    font = (b"<</Type/Font/Subtype/TrueType/BaseFont/ABCDEF+ArialMT/Encoding/WinAnsiEncoding"
            b"/FirstChar 32/LastChar 126/Widths[" + listed + b"]/FontDescriptor 6 0 R>>")
    return font, (b"<</Type/FontDescriptor/FontName/ABCDEF+ArialMT/Flags 32/FontBBox[0 -200 1000 900]"
                  b"/ItalicAngle 0/Ascent 900/Descent -200/CapHeight 700/StemV 80/FontFile2 7 0 R>>"), \
        stream(program, b"/Length1 %d" % len(program))


TEXT = stream(b"BT /F1 12 Tf 40 150 Td (Some text) Tj ET")


def table_at(program: bytes, tag: bytes) -> int:
    k = next(k for k in range(12, len(program), 16) if program[k:k + 4] == tag)
    return int.from_bytes(program[k + 8:k + 12], "big")


def test_a_font_with_a_damaged_letter_map_can_still_be_read():
    def damage(program):
        at = table_at(program, b"cmap")
        return program[:at + 8] + b"\0\0\xff\0" + program[at + 12:]
    font, *more = truetype(damage)
    doc = Document(one_page(TEXT, *more, font=font))
    assert doc.page_text(0).lines[0].text == "Some text"
    doc.edit_text(0, 0, "Some meet")
    assert_clean(doc, "Some meet")
    with pytest.raises(EditError, match="^Arial in this file has no “d”"):
        doc.edit_text(0, 0, "Some deed")
    assert doc.page_text(0).lines[0].text == "Some meet"


def test_letters_are_not_added_to_a_font_that_counts_its_letters_wrong():
    def damage(program):        # three letters more than there are, with widths for them
        at, row = table_at(program, b"maxp"), program.index(b"hmtx") + 12
        count, size = (int.from_bytes(program[a:b], "big")
                       for a, b in ((at + 4, at + 6), (row, row + 4)))
        program = program[:at + 4] + (count + 3).to_bytes(2, "big") + program[at + 6:]
        return program[:row] + (size + 6).to_bytes(4, "big") + program[row + 4:]
    font, *more = truetype(damage)
    doc = Document(one_page(TEXT, *more, font=font))
    with pytest.raises(EditError, match="damaged"):
        doc.edit_text(0, 0, "Some deed")


def test_letters_are_not_added_to_a_font_without_an_object_of_its_own():
    font, *more = truetype()
    doc = Document(one_page(TEXT, *more, page=PAGE.replace(b"5 0 R", font)))
    with pytest.raises(EditError, match="inside another object"):
        doc.edit_text(0, 0, "Some deed")
    doc.edit_text(0, 0, "Some meet")
    assert_clean(doc, "Some meet")


def test_a_page_whose_visible_area_lies_beside_it_can_be_checked():
    crop = PAGE.replace(b"/Contents", b"/CropBox[500 400 600 500]/Contents")
    doc = Document(one_page(TEXT, page=crop))
    page = render.open_pdf(doc.base)[0]
    assert render.image(page, 1).shape == (1, 1, 3)
    assert render.strip(page, 1, 0, 9)[1].shape == (1, 1, 3)
    assert compare(doc.base, doc.base, {}).problems == []
