"""Text in columns is divided into rows by how regular its spacing is, also where no lines are drawn."""
import random

import pytest
from conftest import raw_pdf
from reportlab.pdfbase.pdfmetrics import stringWidth
from test_objects import clean
from test_row_layouts import box, differs, line, text, wrapped
from test_rows_in_text import page, put, row_of

from samesamepdf import rows, spacing
from samesamepdf.arrange import Work
from samesamepdf.content import EditError
from samesamepdf.document import Document

LONG = "Repair of the pump in the cellar with new seals"
ROWS = [["Travel", "12", "Berlin"], [LONG, "7", "Main hall"], ["Pens and ink", "88", "Room 12"],
        ["Care for the plants in the garden", "40", "Second floor of the library"], ["Setup", "3", "Berlin"]]


def words(rows, lead=12, apart=20, at="top", rooms=(110, 40, 70), styles=None):
    """The text of a table by its height, and for each height the first and the last one of its row.

    apart: from the last line of a row to the first one of the next. styles: for each line of the first column.
    """
    found, ends, y = [], [], 700
    for cells in rows:
        parts, x = [wrapped(c, room, 10) if c else [] for c, room in zip(cells, rooms)], 50
        most = max(map(len, parts))
        for n, (part, room) in enumerate(zip(parts, rooms)):
            down = {"top": 0, "middle": (most - len(part)) / 2, "bottom": most - len(part)}[at]
            for k, some in enumerate(part):
                first = some.split()[0]
                found.append(spacing.Text(x, x + 5 * len(some), y - lead * (k + down), 10, 5 * len(first) + 2.5,
                                          some.replace(" ", ""), (styles or "R" * 9)[k] if n == 0 else "R", None))
            x += room + 20
        y -= lead * (most - 1)
        ends.append(y - 1)
        y -= apart
    bands = spacing.heights(found)
    row = [next(k for k, end in enumerate(ends) if band[0].base > end) for band in bands]
    return bands, [(row.index(r), len(row) - 1 - row[::-1].index(r)) for r in row]


def divided(bands):
    """What is said about each height: the first and the last one of its row, or None."""
    return [found and found[:2] for k in range(len(bands)) for block in [spacing.Block(bands, k)]
            for found in [spacing.Ways(block).around(block.at)]]


@pytest.mark.parametrize("at", ["top", "middle", "bottom"])
@pytest.mark.parametrize("lead, apart", [(12, 20), (12, 16), (14, 18), (15, 30)])
def test_cells_can_begin_end_or_have_their_middle_at_one_height(at, lead, apart):
    bands, meant = words(ROWS, lead, apart, at)
    assert divided(bands) == meant


@pytest.mark.parametrize("at", ["top", "middle", "bottom"])
@pytest.mark.parametrize("row, cell", [(0, 1), (1, 1), (1, 2), (2, 2), (3, 1), (4, 1)])
def test_a_cell_can_be_empty(at, row, cell):
    rows = [["" if (k, n) == (row, cell) else c for n, c in enumerate(cells)] for k, cells in enumerate(ROWS)]
    bands, meant = words(rows, at=at)
    assert all(got in (None, want) for got, want in zip(divided(bands), meant))
    assert divided(bands).count(None) <= 2


def test_rows_of_one_line_each_stay_apart():
    bands, meant = words([["Travel", "12", "Berlin"], ["Setup", "7", "Room 12"], ["Lamp", "88", "Berlin"]], apart=12)
    assert divided(bands) == meant == [(0, 0), (1, 1), (2, 2)]


def test_a_heading_close_above_is_no_part_of_the_first_row():
    """Its text is bold, and that of the other rows has nothing like it above them."""
    rows = [["Travel", "12", "Berlin"], ["Setup", "7", "Room 12"], ["Lamp", "88", "Berlin"], ["Paper", "5", "Main hall"]]
    bands, _ = words(rows, apart=22)
    heading = bands[0][0]._replace(base=bands[0][0].base + 16, words="Overview", right=95, style="B")
    assert (0, 1) not in divided([[heading], *bands])


@pytest.mark.parametrize("apart", [12, 20])
def test_a_name_and_the_description_under_it_are_one_row(apart):
    """Each row changes its font in the same way, also if all lines of text are equally far apart."""
    rows = [["Travel by train to the coast", "12", ""], ["Setup of all lamps in the hall", "7", ""],
            ["Paper for the printers upstairs", "88", ""]]
    bands, meant = words(rows, apart=apart, styles="B" + "R" * 8)
    assert divided(bands) == meant


def test_a_number_does_not_go_on_in_the_number_below_it():
    """Both rows have two lines in one cell, but nothing else tells how they belong together."""
    bands, _ = words([["Travel", "12", "80"], ["Setup", "7", "31"], ["Lamp", "88", "9"]], apart=11)
    assert spacing.Ways(spacing.Block(bands, 0)).several() is True


def test_nothing_is_said_about_a_paragraph():
    rows = [["The pump in the cellar", "", ""], ["has new seals and was", "", ""], ["tested twice this week", "", ""]]
    bands, _ = words(rows, apart=12)
    assert spacing.Ways(spacing.Block(bands, 1)).several() is not True


def test_text_as_wide_as_the_table_ends_it():
    bands, _ = words(ROWS, apart=16)
    wide = bands[0][0]._replace(right=300, base=bands[2][0].base + 6, words="Allofthisisfromtheyearbefore")
    block = spacing.Block(sorted([*bands, [wide]], key=lambda b: -b[0].base), 0)
    assert len(block.bands) == 2 and len(block.columns) == 3


def test_a_page_full_of_numbers_is_not_looked_at_as_a_whole():
    """The time for one click does not grow with the table."""
    some = [spacing.Text(50 + 12 * c, 58 + 12 * c, 800 - 9 * r, 8, 4.0, "7", "R", None) for r in range(90) for c in range(40)]
    block = spacing.Block(spacing.heights(some), 45)
    assert sum(map(len, block.bands)) <= spacing.MOST_TEXTS
    assert spacing.Ways(block).around(block.at)[:2] == (block.at, block.at)


# ------------------------------------------------------------------- whole pages

NAMES = ["Travel", "Pens and ink", "Setup", "Garden work", "Weekly review", "Lamp", "Paper", LONG,
         "Care for the plants in the big hall and behind it", "News for the staff and letters to all members of the club"]
PLACES = ["Main hall", "Room 12", "Berlin", "Second floor", "Online", ""]


def drawn(rows, seed):
    """A table as programs draw it, with settings that depend on a number."""
    pick = random.Random(seed)
    size, lead, pad, middle = pick.choice([9, 10, 11]), pick.choice([1.2, 1.4]), pick.choice([3, 5, 7]), pick.random() < 0.5
    rules, shade, rooms = pick.choice(["", "head", "book", "each"]), pick.choice(["", "", ".9 g"]), (130, 50, 90)
    back, out, y, xs = "", "", 285, (40, 178, 236, 334)
    for k, cells in enumerate([["Item", "Count", "Where"], *rows]):
        parts = [wrapped(c, room - 8, size) for c, room in zip(cells, rooms)]
        most = max(map(len, parts))
        high = 2 * pad + size + (most - 1) * lead * size
        back += box(xs[0], y - high, xs[-1], y, shade) if shade and k % 2 else ""
        for x, part in zip(xs, parts):
            down = (most - len(part)) * lead * size / 2 if middle else 0
            out += "".join(text(x + 5, y - pad - 0.8 * size - down - n * lead * size, some, size, 1 + (k == 0)) for n, some in enumerate(part) if some)
        y -= high
        out += line(xs[0], y, xs[-1], y) if rules == "each" or rules and k == 0 or rules == "book" and k == len(rows) else ""
    return raw_pdf((back + out + text(40, y - 34, "Please pay within 14 days.", size)).encode())


@pytest.mark.parametrize("seed", range(16))
@pytest.mark.usefixtures("guessing")
def test_a_row_of_a_random_table_can_be_added_and_deleted(seed):
    """The page looks like one that was drawn with one more row, or without it."""
    pick = random.Random(100 + seed)
    rows = [[name, str(pick.randint(2, 99)), pick.choice(PLACES)] for name in pick.sample(NAMES, 4)]
    doc, k = Document(drawn(rows, seed)), pick.randrange(4)
    ln = next(ln for ln in doc.page_text(0).lines if ln.text.startswith(" ".join(rows[k][0].split()[:2])))
    for what, meant in (("add_row", [*rows[:k + 1], *rows[k:]]), ("remove_row", [r for r in rows if r is not rows[k]])):
        doc.arrange(what, 0, line=(doc._place(0, ln.index), ln.text))
        clean(doc)
        assert not (where := differs(doc.output(), drawn(meant, seed))), (what, rows[k], where)
        doc.undo()


MARK = "/F1 7 Tf -2 Ts (2) Tj 0 Ts /F1 11 Tf"       # a small lowered 2 behind the text before it


def marked_table(above=True) -> bytes:
    """A table whose second row has a small mark in its first cell. above: a line with such a mark stands over
    it, and a letter without any width, as accents of their own often are."""
    out = f"BT /F1 11 Tf 46 285 Td (Heat the CO) Tj {MARK} (, then stir) Tj ET BT /F1 11 Tf 0 Tz 60 268 Td (x) Tj ET\n" * above
    for k, (name, count) in enumerate((("Pump", "12"), ("CO", "7"), ("Setup", "9"))):
        rest = f"{MARK} (-filter) Tj " if name == "CO" else ""
        out += f"BT /F1 11 Tf 46 {240 - 20 * k} Td ({name}) Tj {rest}ET BT /F1 11 Tf 166 {240 - 20 * k} Td ({count}) Tj ET\n"
    return raw_pdf(out.encode() + b"BT /F1 11 Tf 46 60 Td (Thank you.) Tj ET")


@pytest.mark.parametrize("above", [True, False])
def test_a_small_mark_and_a_letter_without_width_do_not_stop_the_search_for_a_row(above):
    doc = Document(marked_table(above))
    lines = doc.page_text(0).lines
    assert any(c.text == "" for ln in lines for c in ln.chars)      # where a mark stands
    assert not above or any(ln.x0 == ln.x1 for ln in lines)
    work, found = Work(doc, 0), {}
    for ln in lines:
        try:
            found[ln.text.strip()] = sorted(o.text.strip() for o in rows.find(work, line=ln).lines)
        except EditError:
            pass
    assert found["Pump"] == found["12"] == ["12", "Pump"]
    assert found["CO-filter"] == found["7"] == ["7", "CO-filter"]


@pytest.mark.parametrize("what", ["add_row", "remove_row"])
def test_a_row_with_a_small_mark_in_a_cell_is_copied_and_deleted_with_it(what):
    doc = Document(marked_table())
    line = next(ln for ln in doc.page_text(0).lines if ln.text == "CO-filter")
    doc.arrange(what, 0, line=(doc._place(0, line.index), line.text))
    clean(doc)
    lines = [ln for ln in doc.page_text(0).lines if 100 < ln.base < 250 and not ln.host]
    times = 2 if what == "add_row" else 0
    assert [ln.text.strip() for ln in lines] == ["Pump", "12", *["CO-filter", "7"] * times, "Setup", "9"]
    assert [[c.text for _, run in ln.marks for c in run] for ln in lines if "filter" in ln.text] == [["2"]] * times
    doc.undo()
    assert doc.output() == marked_table()


def test_text_without_any_width_is_in_no_column():
    doc = Document(raw_pdf(b"BT /F1 11 Tf 0 Tz 46 250 Td (x) Tj 0 -20 Td (y) Tj 0 -20 Td (z) Tj ET"))
    lines = doc.page_text(0).lines
    assert [spacing.texts(ln) for ln in lines] == [[], [], []]
    work = Work(doc, 0)
    for ln in lines:
        try:
            rows.find(work, line=ln)
        except EditError:
            pass


@pytest.mark.usefixtures("guessing")
def test_a_description_of_two_full_lines_belongs_to_its_entry():
    entries = [("Desk lamp", ["With a dimmer, a switch at the foot and", "two spare bulbs"], "2", "118.00"),
               ("Office chair", ["Black, with arms"], "4", "796.00"),
               ("Shelf", ["Oak, five boards, with all the screws that", "are needed for the wall"], "1", "240.00"),
               ("Paper", ["A4, white, ten packs"], "3", "89.70"),
               ("Table", ["Can be set to two heights, white top with", "a hole for the cables"], "5", "1150.00"),
               ("Whiteboard", ["120 by 90 cm, with pens"], "7", "99.00")]
    y, out = 780, put(50, 780, "Item", 2) + put(330, 780, "Count", 2) + put(430, 780, "Price", 2)
    for name, lines, number, price in entries:
        y -= 23
        out += put(50, y, name, 2) + put(330, y, number) + put(460 - stringWidth(price, "Helvetica", 10), y, price)
        for words in lines:
            y -= 11
            out += put(50, y, words, size=9)
    doc = Document(page(out))
    for name, lines, number, price in entries:
        for words in (name, number, price, *lines):
            assert sorted(row_of(doc, words)) == sorted([name, number, price, *lines]), words
