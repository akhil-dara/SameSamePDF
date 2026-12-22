"""A missing letter may only come from the very font that the file has a part of."""
import io

import pikepdf
import pytest
from conftest import ARIAL, arial_pdf
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._g_l_y_f import GlyphCoordinates

from samesamepdf import cli, fonts
from samesamepdf.document import Document
from samesamepdf.edit import EditError

pytestmark = pytest.mark.skipif(not ARIAL.exists(), reason="needs Arial")
TEXT = "Total due 2024"


def version(path, number=None, moved="", wider=""):
    """A copy of Arial in which some letters are drawn a little differently or are wider."""
    font = TTFont(ARIAL)
    cmap = font.getBestCmap()
    for ch in moved:
        g = font["glyf"][cmap[ord(ch)]]
        g.coordinates = GlyphCoordinates([(x, y + 9) for x, y in g.coordinates])
    for ch in wider:
        w, left = font["hmtx"][cmap[ord(ch)]]
        font["hmtx"][cmap[ord(ch)]] = w + 60, left
    if number:
        font["head"].fontRevision = number
    font.save(path)
    return path


@pytest.fixture
def installed(monkeypatch, tmp_path):
    """Say which copies of Arial there are. They are looked at in this order."""
    def use(*copies):
        paths = [version(tmp_path / f"{i}.ttf", **c) for i, c in enumerate(copies)]
        monkeypatch.setattr(fonts, "installed_faces", lambda family: [(p, 0) for p in paths])
        monkeypatch.setattr(fonts, "_own_fonts", dict)
        monkeypatch.setattr(fonts, "_known", {})
        return paths
    return use


def type_letter(letter, text=TEXT):
    doc = Document(arial_pdf(text, "word"))
    notes = doc.edit_text(0, 0, text + letter)
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        font = pdf.pages[0].Resources.Font.F.DescendantFonts[0].FontDescriptor.FontFile2
        return TTFont(io.BytesIO(font.read_bytes())), notes


def shapes(font):
    glyf = font["glyf"]
    return {tuple(glyf[n].coordinates) for n in font.getGlyphOrder()
            if glyf[n].numberOfContours > 0}


def shape(path, ch):
    font = TTFont(path)
    return tuple(font["glyf"][font.getBestCmap()[ord(ch)]].coordinates)


def test_the_same_version_comes_first(installed):
    older, same = installed({"number": 3.0, "moved": "Q"}, {})
    font, _ = type_letter("Q")
    assert shape(same, "Q") in shapes(font) and shape(older, "Q") not in shapes(font)


def test_versions_that_disagree_about_a_letter_are_not_used(installed):
    installed({"number": 3.0, "moved": "Q"}, {"number": 4.0})
    with pytest.raises(EditError, match="does not tell which one is right"):
        type_letter("Q")
    font, _ = type_letter("Z")          # on this one they agree
    assert shape(ARIAL, "Z") in shapes(font)


def test_builds_with_the_same_number_can_differ_too(installed):
    installed({"moved": "Q"}, {})
    with pytest.raises(EditError, match="does not tell which one is right"):
        type_letter("Q")


def test_the_order_of_the_points_does_not_matter(tmp_path):
    font = TTFont(ARIAL)
    before = fonts._outline(font, "eight"), fonts._outline(font, "Q")
    glyph = font["glyf"]["eight"]
    points, ends, flags = list(glyph.coordinates), glyph.endPtsOfContours, list(glyph.flags)
    starts = [0, *(e + 1 for e in ends[:-1])]
    order = [i for s, e in reversed(list(zip(starts, ends, strict=True)))
             for i in [*range(s + 3, e + 1), *range(s, s + 3)]]
    glyph.coordinates = GlyphCoordinates([points[i] for i in order])
    glyph.flags = bytearray(flags[i] for i in order)
    sizes = [e - s + 1 for s, e in reversed(list(zip(starts, ends, strict=True)))]
    glyph.endPtsOfContours = [sum(sizes[:n + 1]) - 1 for n in range(len(sizes))]
    font.save(tmp_path / "a.ttf")
    font = TTFont(tmp_path / "a.ttf")
    assert (fonts._outline(font, "eight"), fonts._outline(font, "Q")) == before
    assert before[0] != before[1]


def test_another_version_is_named(installed):
    installed({"number": 4.0})
    doc = Document(arial_pdf(TEXT, "word"))
    said = str(doc.edit_text(0, 0, TEXT + "Q"))
    assert "another version of the font. All 11 letters" in said


@pytest.mark.parametrize("change", [{"moved": "4"}, {"wider": "4"}])
def test_one_letter_of_a_few_that_differs_is_enough(installed, change):
    installed(change)
    with pytest.raises(EditError, match="different version"):
        type_letter("Q")


@pytest.mark.parametrize("change", [{"moved": "4"}, {"wider": "4"}])
def test_one_letter_of_many_may_differ_and_is_told(installed, change):
    many = "abcdefghijklmnopqrstuvwxyz4"
    installed(change)
    doc = Document(arial_pdf(many, "word"))
    said = str(doc.edit_text(0, 0, many + "Q"))
    assert "another version of the font. 26 of the 27 letters" in said


def test_the_better_fit_is_used(installed):
    many = "abcdefghijklmnopqrstuvwxyz4"
    _, better = installed({"number": 3.0, "moved": "4Q"}, {"number": 4.0})
    font, _ = type_letter("Q", many)
    assert shape(better, "Q") in shapes(font)


def test_a_few_letters_do_not_prove_another_version(installed):
    installed({"number": 4.0})
    with pytest.raises(EditError, match="too few letters"):
        type_letter("Q", "ab")
    installed({})
    type_letter("Q", "ab")

@pytest.mark.parametrize("change, said", [
    ({"number": 4.0}, "another version of the font. All 11 letters"),
    ({}, "Added “Q” to Arial from the same version of the font.")])
def test_replace_all_names_the_version_too(installed, tmp_path, capsys, change, said):
    installed(change)
    doc, notes = Document(arial_pdf(TEXT, "word")), {}
    assert doc.replace_all(TEXT[:3], "Q", said=notes)[0] == 1
    assert len(notes) == 1 and said in next(iter(notes))

    path = tmp_path / "a.pdf"
    path.write_bytes(arial_pdf(TEXT, "word"))
    assert not cli.main(["replace", TEXT[:3], "Q", str(path), "-o", str(tmp_path / "b.pdf")])
    assert said in capsys.readouterr().out


def test_replace_all_names_no_letter_that_was_not_needed(installed):
    installed({"number": 4.0})
    data = arial_pdf(TEXT, "word")
    doc, notes = Document(data), {}
    assert doc.replace_all(TEXT[:3], "Q" * 400, said=notes)[0] == 0
    assert not notes and doc.data == data
