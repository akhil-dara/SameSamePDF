"""Spaces that stand alone, as some programs write them into each empty cell and empty line."""
import pytest
from conftest import raw_pdf
from test_objects import clean

from samesamepdf.document import Document

ROWS = [("Design", "Ana", "3 May"), ("Build", "", "9 May"), ("Test", "Chloe", ""), ("Training", "", ""), ("Release", "Dev", "20 May")]
PLACES = (46, 166, 286)


def table(rows, one=False, step=20):
    """A table in which each empty cell holds a space. one: in a single text object."""
    out, at = "BT /F1 11 Tf\n" if one else "", (0, 0)
    for k, row in enumerate(rows):
        for x, words in zip(PLACES, row):
            y = 270 - step * k
            if one:
                out += f"{x - at[0]} {y - at[1]} Td ({words or ' '}) Tj\n"
                at = x, y
            else:
                out += f"BT /F1 11 Tf 1 0 0 1 {x} {y} Tm ({words or ' '}) Tj ET\n"
    return raw_pdf((out + "ET\n" * one + "BT /F1 11 Tf 46 60 Td (Thank you.) Tj ET").encode())


def words(doc):
    return [ln.text.strip() for ln in doc.page_text(0).lines]


def by_place(doc) -> list:
    """The words as a reader finds them that sorts all characters by their place, also spaces."""
    rows, out = {}, ""
    for some in doc.page_text(0).ops.values():
        for op in some:
            rows.setdefault(round(op.base), []).extend((i[1].x0, i[1].x1, i[1].text) for i in op.items if i[0] == "char")
    for y in sorted(rows, reverse=True):
        end = 0
        for x0, x1, t in sorted(rows[y]):
            out += " " * (x0 > end + 2) + t
            end = x1
        out += " "
    return out.split()


def spaces(doc):
    return sorted((round(op.base), round(op.items[0][1].x0)) for some in doc.page_text(0).ops.values() for op in some
                  if all(i[1].text == " " for i in op.items if i[0] == "char"))


@pytest.mark.parametrize("one", [False, True])
@pytest.mark.parametrize("k", range(5))
@pytest.mark.parametrize("what", ["add_row", "remove_row"])
def test_the_space_of_an_empty_cell_goes_along_with_its_row(what, k, one):
    doc = Document(table(ROWS, one))
    line = next(ln for ln in doc.page_text(0).lines if ln.text == ROWS[k][0])
    doc.arrange(what, 0, line=(doc._place(0, line.index), line.text))
    clean(doc)
    meant = [*ROWS[:k + 1], *ROWS[k:]] if what == "add_row" else [*ROWS[:k], *ROWS[k + 1:]]
    said = [w for row in meant for cell in row for w in cell.split()] + ["Thank", "you."]
    assert by_place(doc) == said
    assert [w for t in words(doc) for w in t.split()] == said
    empty = [(270 - 20 * n, x) for n, row in enumerate(meant) for x, t in zip(PLACES, row) if not t]
    copied = [(270 - 20 * (k + 1), x) for x, t in zip(PLACES, ROWS[k]) if not t] if what == "add_row" else []
    assert spaces(doc) == sorted(p for p in empty if p not in copied)       # an empty cell needs none
    before = doc.output()
    doc.undo()
    assert doc.output() == table(ROWS, one) != before


def test_the_space_of_a_column_that_stays_does_not_move():
    page = table(ROWS).replace(b"(Thank you.) Tj ET", b"(Thank you.) Tj ET BT /F1 11 Tf 420 100 Td (A) Tj ET")
    doc = Document(page)
    doc.arrange("remove_row", 0, line=(doc._place(0, 0), "Design"))
    clean(doc)
    assert by_place(doc)[:4] == ["Build", "9", "May", "Test"]


@pytest.mark.parametrize("content, meant", [
    # in an empty line that text was moved to
    ("46 270 Td (Chloe) Tj ET BT /F1 11 Tf 46 270 Td ( ) Tj", ["Chloe"]),
    ("46 270 Td ( ) Tj ET BT /F1 11 Tf 46 270 Td (Chloe) Tj", ["Chloe"]),
    ("46 270 Td (Chloe) Tj ET BT /F1 11 Tf 55.4 270 Td ( ) Tj", ["Chloe"]),
    ("46 270 Td (9 May) Tj ET BT /F1 11 Tf 46 270 Td ( ) Tj ET BT /F1 11 Tf 51 270 Td ( ) Tj", ["9 May"]),
    ("46 270 Td (5) Tj ET BT /F1 11 Tf 46 270 Td ( ) Tj", ["5"]),
    # these ones separate words
    ("46 270 Td (Ana) Tj ( ) Tj (Lee) Tj", ["Ana Lee"]),
    ("46 270 Td (Ana) Tj 19.6 0 Td ( ) Tj 1.2 0 Td (Lee) Tj", ["Ana Lee"]),
    ("46 270 Td (Ana) Tj 19.6 0 Td ( ) Tj (Lee) Tj ( ) Tj (Ray) Tj", ["Ana Lee Ray"]),
    ("46 270 Td [(Ana) -278 (Lee)] TJ 19.6 0 Td ( ) Tj", ["Ana Lee"]),
])
def test_a_space_that_lies_on_a_word_does_not_tear_it(content, meant):
    doc = Document(raw_pdf(f"BT /F1 11 Tf {content} ET".encode()))
    assert words(doc) == meant
    line = doc.page_text(0).lines[0]
    doc.edit_text(0, line.index, "x" + line.text.rstrip())
    clean(doc)
    assert words(doc) == ["x" + meant[0]]
    assert by_place(doc) == ("x" + meant[0]).split()        # and for others it does not either: the text has moved


def test_text_that_grows_into_an_empty_cell_takes_the_place_of_its_space():
    doc = Document(table([("Setup", "Ana", ""), ("Build", "", "")]))
    line = next(ln for ln in doc.page_text(0).lines if ln.text == "Ana")
    doc.edit_text(0, line.index, "Ana and the two new people")
    clean(doc)
    assert "Ana and the two new people" in words(doc)
    assert by_place(doc) == "Setup Ana and the two new people Build Thank you.".split()
    assert spaces(doc) == [(250, 166), (250, 286)]          # those of the other row stay
    doc.undo()
    assert len(spaces(doc)) == 3


def test_text_that_is_moved_to_an_empty_line_takes_the_place_of_its_space():
    page = "".join(f"BT /F1 11 Tf 1 0 0 1 46 {y} Tm ({t}) Tj ET\n" for y, t in ((270, "Chloe"), (250, " "), (230, "Release")))
    for what in ("move", "copy"):
        doc = Document(raw_pdf(page.encode()))
        line = doc.page_text(0).lines[0]
        doc.arrange(what, 0, lines=[(doc._place(0, line.index), line.text)], dx=-9, dy=-20)
        clean(doc)
        assert by_place(doc) == ["Chloe"] * (what == "copy") + ["Chloe", "Release"]
        assert spaces(doc) == []


def test_a_space_that_places_other_text_stays():
    """The text behind it begins where it ends."""
    page = raw_pdf(b"BT /F1 11 Tf 46 270 Td (Ana) Tj ET BT /F1 11 Tf 166 270 Td [( ) -4000] TJ (Chloe) Tj ET")
    doc = Document(page)
    was = [(ln.text.strip(), round(ln.chars[-1].x1, 2)) for ln in doc.page_text(0).lines]
    doc.edit_text(0, 0, "Ana and two others from it")
    now = [(ln.text.strip(), round(ln.chars[-1].x1, 2)) for ln in doc.page_text(0).lines]
    assert now[-1] == was[-1] and spaces(doc) == [(270, 166)]


@pytest.mark.parametrize("x", [90, 92, 94.5])
@pytest.mark.parametrize("new", ["Chloe Smith", "Dr Chloe", "Cloe"])
def test_a_word_on_a_run_of_spaces_stays_whole_when_it_is_edited(x, new):
    """A blank in a form can be drawn as many spaces, and the word stands on them."""
    page = f"BT /F1 11 Tf 46 270 Td (Name:) Tj ET BT /F1 11 Tf 90 270 Td ({' ' * 20}) Tj ET BT /F1 11 Tf {x} 270 Td (Chloe) Tj ET"
    doc = Document(raw_pdf(page.encode()))
    line = next(ln for ln in doc.page_text(0).lines if "Chloe" in ln.text)
    assert " ".join(words(doc)) == "Name: Chloe"
    doc.edit_text(0, line.index, line.text.replace("Chloe", new))
    clean(doc)
    assert " ".join(words(doc)).split() == ["Name:", *new.split()] == by_place(doc)
    drawn = [i[1] for some in doc.page_text(0).ops.values() for op in some for i in op.items if i[0] == "char" and i[1].text.strip()]
    assert all(b.x0 - a.x1 > -0.1 for a, b in zip(drawn, drawn[1:]))       # in the order of reading, none on another
    doc.undo()
    assert doc.output() == raw_pdf(page.encode())


def test_spaces_between_words_stay_part_of_the_line():
    page = b"BT /F1 11 Tf 46 270 Td (Name:) Tj (   ) Tj (Chloe) Tj (  ) Tj (Reed) Tj ET"
    doc = Document(raw_pdf(page))
    assert words(doc) == ["Name:   Chloe  Reed"]


def test_a_sign_that_its_font_calls_a_space_stays():
    """Check boxes of some fonts say that they are spaces. They are seen all the same."""
    import io

    import pikepdf
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def /CMapType 2 def 1 begincodespacerange "
            b"<00> <FF> endcodespacerange 1 beginbfchar <6E> <0020> endbfchar endcmap CMapName currentdict /CMap defineresource pop end end")
    page = b"BT /F1 11 Tf 46 270 Td (Setup) Tj ET BT /F2 11 Tf 150 270 Td (n) Tj ET BT /F1 11 Tf 46 250 Td (Build) Tj ET"
    with pikepdf.open(io.BytesIO(raw_pdf(page, (b"Helvetica", b"ZapfDingbats")))) as pdf:
        font = pdf.pages[0].Resources.Font.F2
        del font.Encoding
        font.ToUnicode = pdf.make_stream(cmap)
        out = io.BytesIO()
        pdf.save(out, static_id=True)
    doc = Document(out.getvalue())
    doc.edit_text(0, 0, "Setup of all the rooms now")
    assert b"(n) Tj" in doc.stream_data(doc.page_text(0).parts[0])
