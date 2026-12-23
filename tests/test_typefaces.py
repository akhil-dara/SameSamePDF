"""The fonts that come with the program: complete, free to embed, and used only for their own text."""
import io
from pathlib import Path

import pikepdf
import pytest
from conftest import ARIAL, arial_pdf
from fontTools import subset
from fontTools.ttLib import TTFont
from pikepdf import Array, Dictionary, Name

from samesamepdf import fonts
from samesamepdf.document import Document
from samesamepdf.edit import EditError

FOLDER = Path(fonts.__file__).with_name("typefaces")
RELEASES = sorted(p for p in FOLDER.iterdir() if p.is_dir())
TEXT = "Total amount due 2024"


def regular(folder):
    return next(p for p in sorted(folder.glob("*.ttf"))
                if p.stem.lower().endswith("-regular") or "-" not in p.stem)


def web_pdf(path, name, text=TEXT):
    """A page the way browsers write it: a cut-down CID TrueType font, Identity-H, ToUnicode."""
    full = TTFont(path)
    cmap = full.getBestCmap()
    part = TTFont(path)
    options = subset.Options(retain_gids=True, hinting=False, layout_features=[])
    cut = subset.Subsetter(options)
    cut.populate(text=text)
    cut.subset(part)
    data = io.BytesIO()
    part.save(data)
    unit = full["head"].unitsPerEm
    gid = {c: full.getGlyphID(cmap[ord(c)]) for c in sorted(set(text))}
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(500, 200)).obj
    desc = pdf.make_indirect(Dictionary(
        Type=Name.FontDescriptor, FontName=Name("/" + name), Flags=4, Ascent=900, Descent=-200,
        CapHeight=700, ItalicAngle=0, StemV=80, FontBBox=[-500, -300, 2000, 1000],
        FontFile2=pdf.make_stream(data.getvalue())))
    rows = "".join(f"<{g:04x}> <{ord(c):04x}>\n" for c, g in gid.items())
    page.Resources = Dictionary(Font=Dictionary(F=pdf.make_indirect(Dictionary(
        Type=Name.Font, Subtype=Name.Type0, BaseFont=Name("/" + name), Encoding=Name("/Identity-H"),
        DescendantFonts=[pdf.make_indirect(Dictionary(
            Type=Name.Font, Subtype=Name.CIDFontType2, FontDescriptor=desc, DW=0,
            BaseFont=Name("/" + name), CIDToGIDMap=Name.Identity,
            CIDSystemInfo=Dictionary(Registry="Adobe", Ordering="Identity", Supplement=0),
            W=Array([x for c, g in gid.items() for x in (
                g, Array([round(full["hmtx"][cmap[ord(c)]][0] * 1000 / unit)]))])))],
        ToUnicode=pdf.make_stream((
            "/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
            "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
            f"{len(gid)} beginbfchar\n{rows}endbfchar\nendcmap end end").encode())))))
    show = "".join(f"{gid[c]:04x}" for c in text)
    page.Contents = pdf.make_stream(f"BT /F 13 Tf 40 150 Td <{show}> Tj ET".encode())
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


@pytest.fixture(autouse=True)
def nothing_installed(monkeypatch):
    monkeypatch.setattr(fonts, "installed_faces", lambda family: [])
    monkeypatch.setattr(fonts, "_known", {})


@pytest.mark.parametrize("folder", RELEASES, ids=lambda p: p.name)
def test_each_release_is_complete(folder):
    assert list(folder.glob("*.txt")), "every font needs its licence"
    assert f"`{folder.name}`" in (FOLDER / "README.md").read_text("utf-8")
    for path in folder.glob("*.ttf"):
        font = TTFont(path)
        assert "glyf" in font and "fvar" not in font, path.name
        assert font["OS/2"].fsType == 0, path.name


@pytest.mark.parametrize("folder", RELEASES, ids=lambda p: p.name)
def test_a_missing_letter_comes_from_the_same_release(folder):
    path = regular(folder)
    name = TTFont(path)["name"].getDebugName(6)
    doc = Document(web_pdf(path, "AAAAAA+" + name))
    result = doc.edit_text(0, 0, TEXT + " XQ")
    assert "from the same version of the font" in str(result)
    assert doc.page_text(0).lines[0].text == TEXT + " XQ"
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        font = pdf.pages[0].Resources.Font.F
        assert str(font.BaseFont) == "/AAAAAA+" + name
        program = font.DescendantFonts[0].FontDescriptor.FontFile2.read_bytes()
    had, full = TTFont(io.BytesIO(program)), TTFont(path)
    drawn = [fonts._outline(had, g) for g in had.getGlyphOrder()]
    for letter in TEXT.replace(" ", "") + "XQ":
        assert fonts._outline(full, full.getBestCmap()[ord(letter)]) in drawn


@pytest.mark.parametrize("name, known", [
    ("/ABCDEF+SourceSans3-Bold", "Source Sans 3"), ("/DejaVuSansMono", "DejaVu Sans Mono"),
    ("/IBMPlexMono-Regular", "IBM Plex Mono"), ("/TimesNewRomanPS-BoldMT", "Times New Roman"),
    ("/ArialMT", "Arial"), ("/PTSans-Italic", "PT Sans"), ("/Calibri,Bold", "Calibri")])
def test_font_names_are_written_as_people_know_them(name, known):
    pdf = pikepdf.new()
    font = pdf.make_indirect(Dictionary(Type=Name.Font, Subtype=Name.TrueType, BaseFont=Name(name),
                                        Encoding=Name.WinAnsiEncoding))
    assert fonts.FontCache().get(font).typeface == known


def test_roboto_as_web_pages_name_it():
    doc = Document(web_pdf(FOLDER / "roboto-2.136" / "Roboto-Regular.ttf", "AAAAAA+RobotoRegular"))
    assert "same version of the font" in str(doc.edit_text(0, 0, "Total amount due 2025, for Zoë & Max"))
    assert doc.page_text(0).lines[0].text == "Total amount due 2025, for Zoë & Max"


def test_a_font_with_another_name_is_left_alone():
    path = FOLDER / "roboto-2.136" / "Roboto-Regular.ttf"
    doc = Document(web_pdf(path, "AAAAAA+SomethingElse"))
    with pytest.raises(EditError, match="not installed"):
        doc.edit_text(0, 0, TEXT + " XQ")


def two_entries() -> bytes:
    """One font program with two entries, as Word writes it: one of them is only for a space."""
    with pikepdf.open(io.BytesIO(arial_pdf("Sample text 2024", "word"))) as pdf:
        there = pdf.pages[0].Resources.Font
        there["/A"] = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.TrueType, FirstChar=32, LastChar=32,
            BaseFont=pikepdf.Name("/ABCDEF+ArialMT"), Encoding=pikepdf.Name.WinAnsiEncoding,
            Widths=[278], FontDescriptor=there.F.DescendantFonts[0].FontDescriptor))
        buf = io.BytesIO()
        pdf.save(buf)
        return buf.getvalue()


@pytest.mark.skipif(not ARIAL.exists(), reason="needs Arial")
@pytest.mark.parametrize("ahead", [False, True])
def test_an_entry_without_letters_does_not_speak_for_the_other(monkeypatch, ahead):
    """What is known about a font program must not depend on which entry was looked at first."""
    monkeypatch.setattr(fonts, "installed_faces", lambda family: [(ARIAL, 0)])
    data = two_entries()
    if ahead:
        fonts.prepare(data, 0)
    with pikepdf.open(io.BytesIO(data)) as pdf:
        cache, there = fonts.FontCache(), pdf.pages[0].Resources.Font
        copy, why = fonts.find_installed(cache.get(there.A))
        if not copy:
            assert "too few letters" in why and "different version" not in why
        copy, why = fonts.find_installed(cache.get(there.F))
        assert copy and copy.exact and not why
    doc = Document(data)
    doc.edit_text(0, 0, "Sample journal 2024")
    assert doc.page_text(0).lines[0].text == "Sample journal 2024"
