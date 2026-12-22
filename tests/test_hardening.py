"""Files made to do harm: they may be refused, but never freeze the program or fool the user."""
import io
import time
import zlib
from functools import lru_cache

import pikepdf
import pytest
from conftest import paragraphs, raw_pdf, resave, standard, with_xmp
from fontTools.fontBuilder import FontBuilder
from fontTools.misc.psCharStrings import T2CharString
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from pikepdf import Array, Dictionary, Name
from PySide6.QtCore import QBuffer
from PySide6.QtGui import QImage

from samesamepdf import cli, dates, render, verify
from samesamepdf import metadata as M
from samesamepdf.diffing import opcodes
from samesamepdf.document import Document, ReadOnly
from samesamepdf.fonts import MOST_KEPT, CMap, FontCache, FontsFull, _tame, _Width
from samesamepdf.rawpdf import DamagedPdf, RawFile


@pytest.fixture(autouse=True)
def soon():
    """Each of these files once took minutes, or for ever."""
    start = time.perf_counter()
    yield
    assert time.perf_counter() - start < 120        # without a limit it would be hours


@lru_cache
def bomb() -> bytes:
    """300 MB of spaces, packed into a few hundred kilobytes."""
    z = zlib.compressobj(1)
    part = b" " * (1 << 20)
    return b"".join(z.compress(part) for _ in range(300)) + z.flush()


def saved(pdf) -> bytes:
    buf = io.BytesIO()
    pdf.save(buf, fix_metadata_version=False, stream_decode_level=pikepdf.StreamDecodeLevel.none)
    return buf.getvalue()


def packed(pdf, data: bytes, **keys):
    s = pikepdf.Stream(pdf, b"")
    s.write(data, filter=Name.FlateDecode)
    for k, v in keys.items():
        s[f"/{k}"] = v
    return pdf.make_indirect(s)


# ------------------------------------------------------------------ out of proportion

def test_page_content_that_unpacks_for_ever():
    pdf = pikepdf.open(io.BytesIO(raw_pdf(b"BT /F1 12 Tf 40 200 Td (Text) Tj ET")))
    pdf.pages[0].obj.Contents = packed(pdf, bomb())
    text = Document(saved(pdf)).page_text(0)
    assert not text.lines and text.problem


def test_xmp_that_unpacks_for_ever():
    pdf = pikepdf.open(io.BytesIO(standard()))
    pdf.Root.Metadata = packed(pdf, bomb(), Type=Name.Metadata, Subtype=Name.XML)
    doc = Document(saved(pdf))
    assert doc.metadata.problem
    M.change(doc, {"Title": "New"})         # the other place can still be edited
    assert M.read_pdf(doc.output("same")).info_text()["Title"] == "New"


def test_blocks_that_draw_each_other_many_times():
    pdf = pikepdf.open(io.BytesIO(raw_pdf(b"/X Do")))
    fonts = pdf.pages[0].obj.Resources.Font
    form = pdf.make_stream(b"BT /F1 9 Tf (deep) Tj ET", Type=Name.XObject, Subtype=Name.Form,
                           BBox=[0, 0, 99, 99], Resources=Dictionary(Font=fonts))
    for _ in range(9):          # drawn 20 to the power of 9 times
        form = pdf.make_stream(b"/X Do " * 20, Type=Name.XObject, Subtype=Name.Form,
                               BBox=[0, 0, 99, 99], Resources=Dictionary(XObject=Dictionary(X=form)))
    pdf.pages[0].obj.Resources.XObject = Dictionary(X=form)
    assert "deep" in Document(saved(pdf)).page_text(0).lines[0].text


def test_a_page_of_scattered_letters():
    text = b"BT " + b"".join(b"/F1 %d Tf 1 0 0 1 %d %d Tm (a) Tj " % (
        5 + i % 40, i * 7 % 390, i * 13 % 290) for i in range(20_000)) + b"ET"
    text = Document(raw_pdf(text)).page_text(0)
    assert text.lines or text.problem


def test_index_that_lists_more_than_there_is():
    data = resave(standard(), object_stream_mode=pikepdf.ObjectStreamMode.generate)
    index = b"/Index [ 0 "
    assert b"/Type /XRef" in data or b"/Type/XRef" in data
    at = data.rindex(b"/XRef")
    broken = data[:at + 5] + index + b"8000000 ]" + data[at + 5:]
    with pytest.raises(DamagedPdf):
        RawFile(broken)


@pytest.mark.parametrize("ranges", [
    b"1 begincidrange <00000000> <FFFFFFFF> 0 endcidrange",
    b"1 beginbfrange <0000> <FFFFFFFFFF> <0041> endbfrange",
    b"1 begincodespacerange <00> <FFFFFFFFFFFFFFFF> endcodespacerange"])
def test_character_maps_with_endless_ranges(ranges):
    CMap(ranges * 3)


def test_long_runs_do_not_make_reading_slow():
    for noise in (b" " * 400_000, b"%" * 400_000, b"(" * 50_000, b"<" * 50_000, b"\\" * 100_000,
                  b"1" * 100_000):
        try:
            RawFile(standard() + noise)
        except DamagedPdf:
            pass
        Document(raw_pdf(b"BT /F1 12 Tf (x) Tj ET " + noise)).page_text(0)


def test_endless_dates():
    for text in ("1" * 100_000, " " * 100_000 + "x", "1 January " * 9000):
        with pytest.raises(dates.BadDate):
            dates.read(text, "")
    assert M.parse_date("D:20250101000000+99'99") is None


def test_huge_pages_are_drawn_coarser(monkeypatch):
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(14_400, 14_400))
    page = render.open_pdf(saved(pdf))[0]
    assert render.image(page, 0.01).shape == (144, 144, 3)
    assert render.fitting(page, 0.01) == 0.01
    fine = render.fitting(page, 20)
    assert 0.98 < (14_400 * fine) ** 2 / render.MOST_PIXELS <= 1.001


def test_comparing_lists_stays_exact_where_it_matters():
    a, b = list("abcdefgh"), list("abXdefYgh")
    for most in (1, 1_000_000):
        out = []
        for tag, i, j, k, m in opcodes(a, b, most):
            assert tag != "equal" or a[i:j] == b[k:m]
            out += b[k:m]
        assert out == b
    assert opcodes(a, a) == [("equal", 0, 8, 0, 8)] and opcodes([], []) == []
    words = [str(i) for i in range(200_000)]
    assert opcodes(words, words[::-1])[-1][2::2] == (200_000, 200_000)


@pytest.mark.parametrize("n", [600, 5000])
def test_comparing_texts_that_share_every_second_word(n):
    """The time difflib takes for these grows with the third power of their length."""
    a, b = ([w for i in range(n) for w in ("the", f"{side}{i}")] for side in "ab")
    start, out = time.perf_counter(), []
    for tag, i, j, k, m in opcodes(a, b):
        assert tag != "equal" or a[i:j] == b[k:m]
        out += b[k:m]
    assert out == b and time.perf_counter() - start < 60


# ------------------------------------------------------------------ circles

def signed(depth=0) -> pikepdf.Pdf:
    pdf = pikepdf.open(io.BytesIO(standard()))
    sig = Dictionary(Type=Name.Sig, Name="Ann", ByteRange=[0, 1, 2, 3])
    field = pdf.make_indirect(Dictionary(T="S", V=sig))
    top = pdf.make_indirect(Dictionary(FT=Name.Sig, T="All", Kids=Array([field])))
    field.Kids = Array([top])
    pdf.Root.AcroForm = pdf.make_indirect(Dictionary(Fields=Array([top, 5, top])))
    return pdf


def test_form_fields_in_a_circle():
    """The field takes its kind from the one above it, which is also below it."""
    found = Document(saved(signed())).signatures()
    assert [s.name for s in found] == ["Ann"]


def test_pages_in_a_circle_are_drawn():
    pdf = pikepdf.open(io.BytesIO(standard()))
    data = saved(pdf)
    assert verify.pages_to_draw(data, data, verify._Pair(data, data)) == set()
    kids = pdf.Root.Pages.Kids
    twice = data.replace(b"/Kids [ %d 0 R" % kids[0].objgen[0], b"/Kids [ %d 0 R"
                         % pdf.Root.Pages.objgen[0])
    assert twice != data
    try:
        assert verify.pages_to_draw(twice, twice, verify._Pair(twice, twice)) is None
    except Exception as exc:        # refusing it is just as good
        assert not isinstance(exc, (RecursionError, MemoryError))


# ------------------------------------------------------------------ hiding a change

def with_picture(name: str, shade: int) -> bytes:
    pdf = pikepdf.open(io.BytesIO(raw_pdf(b"q 200 0 0 200 50 50 cm /%s Do Q" % name.encode())))
    pic = pdf.make_stream(bytes([shade]) * 4, Type=Name.XObject, Subtype=Name.Image, Width=2,
                          Height=2, BitsPerComponent=8, ColorSpace=Name.DeviceGray)
    pdf.pages[0].obj.Resources.XObject = Dictionary({f"/{name}": pic})
    return saved(pdf)


@pytest.mark.parametrize("name", ["Parent", "Names", "Dests", "Metadata", "P1"])
def test_a_picture_cannot_hide_behind_its_name(name):
    before, after = with_picture(name, 40), with_picture(name, 200)
    assert verify.compare(before, after, {}).outside > 1000


def test_other_files_are_compared_from_end_to_end():
    data = standard()
    *_, own = verify.compare_steps(data, data, {})
    *steps, other = verify.compare_steps(data, data, {}, own=False)
    assert not any(p.drawn for p in own.pages) and all(p.drawn for p in other.pages)
    assert {done for done, _ in steps} == {0, 1, 2}


# ------------------------------------------------------------------ metadata

def test_import_takes_values_and_nothing_else():
    """A value is written into another file, so it must not bring structure along."""
    pdf = pikepdf.open(io.BytesIO(standard()))
    pdf.docinfo["/Custom"] = Dictionary(A=pdf.pages[0].obj, B=Array([1, 2]))
    pdf.docinfo["/Plain"] = pdf.make_indirect(pikepdf.String("Text"))
    source = M.read_pdf(saved(pdf))
    doc = Document(paragraphs())
    M.import_fields(doc, source, [r.key for r in M.rows(source)])
    out = pikepdf.open(io.BytesIO(doc.output("same")))
    assert isinstance(out.docinfo["/Custom"], pikepdf.String) and out.docinfo["/Plain"] == "Text"
    assert not out.check_pdf_syntax()
    assert M._portable("X", b"(a) /Evil 1 0 R").startswith((b"(", b"<"))
    for fine in (b"(a)", b"<4142>", b"/True", b"12", b"true"):
        assert M._portable("X", fine) == fine


def dirty() -> bytes:
    pdf = pikepdf.open(io.BytesIO(with_xmp(standard())))
    page = pdf.pages[0].obj
    script = Dictionary(S=Name.JavaScript, JS="app.alert(1)")
    held = Dictionary(Type=Name.Filespec, F="secret.txt",
                      EF=Dictionary(F=pdf.make_stream(b"attached secret")))
    page.Annots = pdf.make_indirect(Array([
        pdf.make_indirect(Dictionary(Type=Name.Annot, Subtype=Name.FileAttachment,
                                     Rect=[0, 0, 9, 9], FS=held)),
        pdf.make_indirect(Dictionary(Type=Name.Annot, Subtype=Name.Link, Rect=[0, 0, 9, 9],
                                     A=Dictionary(S=Name.URI, URI="https://example.com",
                                                  Next=script), AA=Dictionary(E=script))),
        pdf.make_indirect(Dictionary(Type=Name.Annot, Subtype=Name.Text, Rect=[0, 0, 9, 9],
                                     T="Reviewer", Contents="A comment"))]))
    page.AF = Array([held])
    page.Group = Dictionary(S=Name.Transparency, PieceInfo=Dictionary(App="private"))
    pdf.Root.OpenAction = script
    pdf.Root.Names = Dictionary(EmbeddedFiles=Dictionary(Names=["a", held]),
                                JavaScript=Dictionary(Names=["b", script]))
    return saved(pdf)


def test_cleaning_reaches_every_corner():
    data, rep = M.scrub(dirty())
    pdf = pikepdf.open(io.BytesIO(data))
    everything = b"".join(o.unparse(resolved=True) if not isinstance(o, pikepdf.Stream)
                          else o.stream_dict.unparse() + o.read_raw_bytes() for o in pdf.objects)
    for gone in (b"secret", b"app.alert", b"PieceInfo", b"JavaScript", b"/AF", b"/EF"):
        assert gone not in everything, gone
    assert b"example.com" in everything and b"A comment" in everything
    assert not rep.remaining and "1 comment" in rep.kept[0]


def test_cleaning_says_what_it_could_not_remove():
    pdf = pikepdf.open(io.BytesIO(standard()))
    pdf.docinfo["/Author"] = "Ann Example"
    with pdf.open_outline() as o:
        o.root.append(pikepdf.OutlineItem("By Ann Example", 0))
    pic = pdf.make_stream(b"\x00\x00\x00\x0cjP  ", Type=Name.XObject, Subtype=Name.Image, Width=1,
                          Height=1, Filter=Name.JPXDecode)
    pdf.pages[0].obj.Resources.XObject = Dictionary(P=pic)
    _, rep = M.scrub(saved(pdf))
    said = " ".join(rep.remaining)
    assert "Ann Example" in said and "1 picture" in said


def test_cleaning_removes_information_that_is_no_dictionary():
    data = standard()
    at = data.rindex(b"/Info ")
    odd = data[:at] + b"/Info " + b"7 7 R".ljust(data.index(b"R", at) + 1 - at - 6) \
        + data[data.index(b"R", at) + 1:]
    out, rep = M.scrub(odd)
    assert b"/Info" not in out


# ------------------------------------------------------------------ the command line

def test_control_characters_are_not_sent_to_the_terminal(tmp_path, capsys):
    pdf = pikepdf.open(io.BytesIO(standard()))
    pdf.docinfo["/Title"] = "a\x1b[2Jb"
    path = tmp_path / "a.pdf"
    path.write_bytes(saved(pdf))
    assert cli.main(["show", str(path)]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\\x1b[2Jb" in out


def test_files_with_one_name_do_not_replace_each_other(tmp_path):
    for folder in "ab":
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "x.pdf").write_bytes(standard())
    with pytest.raises(SystemExit):
        cli.main(["set", str(tmp_path / "a/x.pdf"), str(tmp_path / "b/X.pdf"), "--title", "T",
                  "--out-dir", str(tmp_path / "out")])


def test_noise_in_a_whole_document():
    """Flip bytes all over: opening and reading either works or gives one of the known errors."""
    import random
    rnd = random.Random(11)
    base = resave(with_xmp(standard()))
    for _ in range(250):
        d = bytearray(base)
        for _ in range(6):
            d[rnd.randrange(len(d))] = rnd.randrange(256)
        try:
            doc = Document(bytes(d))
        except (DamagedPdf, ReadOnly):
            continue
        for i in range(min(doc.page_count, 5)):
            doc.page_text(i)
        assert isinstance(M.rows(doc.metadata), list)
        doc.signatures()


# ------------------------------------------------------- many small parts instead of a big one

def with_fonts(n: int, **shared) -> pikepdf.Pdf:
    """A page with n fonts that all use the same parts."""
    pdf = pikepdf.open(io.BytesIO(raw_pdf(b"BT /F1 12 Tf 40 200 Td (Text) Tj ET")))
    below = pdf.make_indirect(Dictionary(
        Type=Name.Font, Subtype=Name.CIDFontType2, BaseFont=Name.X, DW=1000,
        CIDSystemInfo=Dictionary(Registry="Adobe", Ordering="Identity", Supplement=0),
        W=Array([0, 65535, 500])))
    pdf.pages[0].obj.Resources.Font = Dictionary({f"/F{i}": pdf.make_indirect(Dictionary(
        Type=Name.Font, Subtype=Name.Type0, BaseFont=Name.X, Encoding=Name("/Identity-H"),
        DescendantFonts=Array([below]), **{k: v(pdf) for k, v in shared.items()}))
        for i in range(n)})
    return pdf


def test_fonts_share_their_parts():
    kept = []

    def words(pdf):
        kept[:] = kept or [pdf.make_stream(b"1 beginbfrange <0000> <FFFF> <0041> endbfrange")]
        return kept[0]
    pdf = with_fonts(40, ToUnicode=words)
    cache = FontCache()
    fonts = [cache.get(f) for _, f in pdf.pages[0].obj.Resources.Font.items()]
    assert all(f.to_unicode is fonts[0].to_unicode and f._widths is fonts[0]._widths
               for f in fonts)
    assert cache.shared.left > MOST_KEPT - 200_000


def test_all_character_maps_together_have_a_limit():
    def words(pdf):
        return pdf.make_stream(b"1 beginbfrange <0000> <FFFF> <0041> endbfrange")
    pdf = with_fonts(200, ToUnicode=words)
    cache = FontCache()
    fonts = [f for _, f in pdf.pages[0].obj.Resources.Font.items()]
    assert cache.get(fonts[0])
    with pytest.raises(FontsFull):      # and it is said, each time
        [cache.get(f) for f in fonts]
    with pytest.raises(FontsFull):
        cache.get(fonts[-1])


@pytest.mark.parametrize("text", [
    b"1 beginbfrange <0000> <0FFF> <" + b"0041" * 4000 + b"> endbfrange",
    b"1 beginbfchar <0000> <" + b"0041" * 4000 + b"> endbfchar",
    b"200 begincodespacerange " + b"<0000> <0001> " * 200 + b"endcodespacerange"])
def test_character_maps_no_program_writes(text):
    with pytest.raises(DamagedPdf):
        CMap(text)


def test_a_ligature_is_no_endless_text():
    word = "\ufdfa is one letter".encode("utf-16-be").hex().encode()
    assert CMap(b"1 beginbfchar <0001> <" + word + b"> endbfchar").uni == {
        b"\0\1": "\ufdfa is one letter"}


def test_a_letter_that_never_draws_has_no_width():
    class Private:
        nominalWidthX, defaultWidthX, Subrs = 500, 250, []

    def width(program):
        shape = T2CharString(program=program, private=Private, globalSubrs=[])
        return _Width.of(shape)
    assert width([20, 0, 0, "rmoveto", 1, 2, "rlineto", "endchar"]) == 520
    assert width([0, 0, "rmoveto", "endchar"]) == 250
    assert width(["endchar"]) == 250
    with pytest.raises(DamagedPdf):
        width([1] * 5000 + ["endchar"])


def test_a_letter_of_many_heavy_parts():
    def build(points: int, parts: int):
        fb = FontBuilder(1000, isTTF=True)
        fb.setupGlyphOrder([".notdef", "A", "B"])
        pen = TTGlyphPen(None)
        pen.moveTo((0, 0))
        for i in range(points):
            pen.lineTo((i % 1000, i * 7 % 1000))
        pen.closePath()
        both = TTGlyphPen({"A": None})
        for i in range(parts):
            both.addComponent("A", (1, 0, 0, 1, i, 0))
        fb.setupGlyf({".notdef": TTGlyphPen(None).glyph(), "A": pen.glyph(), "B": both.glyph()})
        fb.setupHorizontalMetrics({n: (500, 0) for n in (".notdef", "A", "B")})
        fb.setupHorizontalHeader()
        fb.setupCharacterMap({65: "A", 66: "B"})
        fb.setupPost()
        buf = io.BytesIO()
        fb.save(buf)
        return TTFont(io.BytesIO(buf.getvalue()))
    assert _tame(build(400, 3)) and _tame(build(30_000, 0))     # a picture is fine once
    assert not _tame(build(5000, 5)) and not _tame(build(4, 250))


def test_a_page_pays_for_what_it_makes_the_program_unpack():
    """Spaces cost nothing to pack, and a page can name the same stream again and again."""
    pdf = pikepdf.open(io.BytesIO(raw_pdf(b"")))
    z = zlib.compress(b" " * (200 << 20), 1)
    parts = []
    for _ in range(6):
        s = pikepdf.Stream(pdf, b"")
        s.write(z, filter=Name.FlateDecode)
        parts.append(pdf.make_indirect(s))
    pdf.pages[0].obj.Contents = Array(parts)
    text = Document(saved(pdf)).page_text(0)
    assert text.problem


def test_many_letters_cost_more_than_a_few():
    line = b"BT /F1 12 Tf 40 200 Td (" + b"x" * 1000 + b") Tj ET\n"
    assert not Document(raw_pdf(line * 100)).page_text(0).problem
    assert Document(raw_pdf(line * 1200)).page_text(0).problem


def test_a_path_without_end_is_no_clip():
    path = b"0 0 m " + b"1 1 l " * 200_000 + b"0 0 9 9 re W n "
    text = Document(raw_pdf(path + b"BT /F1 12 Tf 40 200 Td (Seen) Tj ET")).page_text(0)
    assert [ln.text for ln in text.lines] == ["Seen"]


# --------------------------------------------------------------------- the file's structure

def test_fields_that_all_share_their_children():
    pdf = pikepdf.open(io.BytesIO(standard()))
    kids = pdf.make_indirect(Array([]))
    for i in range(3000):
        kids.append(pdf.make_indirect(Dictionary(T=f"f{i}", Kids=kids)))
    pdf.Root.AcroForm = Dictionary(Fields=kids)
    start = time.perf_counter()
    assert Document(saved(pdf)).signatures() == []
    assert time.perf_counter() - start < 120        # without a limit it would never end


def index_file(rows: int, w=b"[1 0 0]", content: bytes | None = None, **parms) -> bytes:
    data = zlib.compress(content if content is not None else b"\0" * rows)
    extra = b"".join(b"/%s %s" % (k.encode(), v) for k, v in parms.items())
    head = b"%PDF-1.5\n1 0 obj\n<</Type/Catalog>>\nendobj\n"
    return head + b"2 0 obj\n<</Type/XRef/Size %d/W%s/Root 1 0 R/Filter/FlateDecode%s/Length %d>>" \
        b"\nstream\n" % (rows, w, extra, len(data)) + data + \
        b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % len(head)


def test_an_index_with_more_rows_than_the_file_has_bytes():
    with pytest.raises(DamagedPdf):
        RawFile(index_file(4_000_000))


def test_rows_that_have_to_be_unpacked_one_by_one():
    with pytest.raises(DamagedPdf, match="too much"):
        RawFile(index_file(1, content=b"\4" * (6 << 20),
                           DecodeParms=b"<</Predictor 15/Columns 7>>"))


def test_streams_that_lie_on_top_of_each_other():
    out, at = bytearray(b"%PDF-1.4\n"), []
    n, end = 60, 0
    for _ in range(2):          # the lengths are known in the second round
        out, at = bytearray(b"%PDF-1.4\n"), []
        for i in range(1, n + 1):
            at.append(len(out))
            head = b"%d 0 obj\n<</Length %09d>>\nstream\n" % (i, max(0, end - len(out) - 40))
            out += head
        end = len(out)
        out += b"\nendstream\nendobj\n"
    exact = bytearray(out)
    for p in at:
        s = exact.index(b"stream\n", p) + 7
        k = exact.index(b"/Length ", p) + 8
        exact[k:k + 9] = b"%09d" % (end - s)
    x = len(exact)
    exact += b"xref\n0 %d\n0000000000 65535 f \n" % (n + 1) + b"".join(
        b"%010d 00000 n \n" % p for p in at) + b"trailer\n<</Size %d/Root 1 0 R>>\n" % (n + 1) \
        + b"startxref\n%d\n%%%%EOF\n" % x
    raw = RawFile(bytes(exact))
    with pytest.raises(DamagedPdf, match="runs into"):
        raw.object(1)
    assert raw.object(n).stream


# ------------------------------------------------------------------------------- metadata

def packet(fields: str, names: str = "") -> bytes:
    return (f'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="{M.RDF}">'
            f'<rdf:Description rdf:about="" xmlns:a="urn:a" {names}>{fields}</rdf:Description>'
            "</rdf:RDF></x:xmpmeta>").encode()


def test_more_metadata_fields_than_anybody_can_read():
    assert len(M.Xmp(packet("".join(f"<a:f{i}>1</a:f{i}>" for i in range(500)))).properties()) == 500
    for fields, names in (
            ("".join(f"<a:f{i}>1</a:f{i}>" for i in range(20_000)), ""),
            ("", " ".join(f'a:f{i}="1"' for i in range(20_000))),
            ("", " ".join(f'xmlns:n{i}="urn:{i}"' for i in range(20_000)))):
        with pytest.raises(M.MetadataError, match="too many"):
            M.Xmp(packet(fields, names))


def test_cleaning_reaches_scripts_of_media_and_reports_xfa_forms():
    pdf = pikepdf.open(io.BytesIO(standard()))
    pdf.pages[0].obj.Annots = Array([pdf.make_indirect(Dictionary(
        Type=Name.Annot, Subtype=Name.Link, Rect=[0, 0, 9, 9],
        A=Dictionary(S=Name.Rendition, OP=0, JS="app.alert(1)")))])
    pdf.Root.AcroForm = Dictionary(Fields=Array([]), XFA=pdf.make_stream(b"<xdp/>"))
    data, rep = M.scrub(saved(pdf))
    assert b"app.alert" not in data and any("Scripts" in r for r in rep.removed)
    assert any("XFA" in r for r in rep.remaining)


@pytest.mark.parametrize("camera", [True, False])
def test_photos_written_into_a_page_are_reported(camera):
    picture, buf = QImage(8, 8, QImage.Format.Format_RGB888), QBuffer()
    picture.fill(255)
    picture.save(buf, "JPEG")
    data, _ = M.strip_jpeg(bytes(buf.data()))
    if camera:
        data = data[:2] + b"\xff\xe1\x00\x13Exif\0\0Some camera" + data[2:]
    page = b"q 9 0 0 9 0 0 cm BI /W 8 /H 8 /CS /RGB /BPC 8 /F /DCT ID " + data + b" EI Q"
    _, rep = M.scrub(raw_pdf(page))
    assert any("camera" in r for r in rep.remaining) is camera


def test_looking_for_old_values_everywhere_stays_quick():
    pdf = pikepdf.open(io.BytesIO(standard()))
    for i in range(2000):
        pdf.docinfo[f"/K{i}"] = "aaaaaaaaaa" * 20 + f"{i}"
    pdf.Root.Outlines = pdf.make_indirect(Dictionary(Title="a" * 2_000_000))
    start = time.perf_counter()
    _, rep = M.scrub(saved(pdf))
    assert time.perf_counter() - start < 60 and any("too much text" in r for r in rep.remaining)
