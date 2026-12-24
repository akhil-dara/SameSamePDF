"""What the app takes as a row by itself is sure: the text at one height, and lines below it only where they are
closer together than the rows are. Each of these pages once gave a row with text of another row or of a paragraph."""
import random

import pytest
from reportlab.pdfbase.pdfmetrics import stringWidth
from test_objects import clean
from test_random_tables import differs
from test_rows_in_text import HEAVY, justified, lines_of, page, prose, put, row_of

from samesamepdf.document import Document


def table(top, step, rows, xs, head=True, size=10) -> str:
    return "".join(put(x, top - step * k, w, 2 if head and k == 0 else 1, size)
                   for k, r in enumerate(rows) for x, w in zip(xs, r) if w)


@pytest.mark.parametrize("gap", [18, 24, 36])
def test_a_sentence_under_a_numbered_table_is_no_part_of_its_last_row(gap):
    rows = [("No.", "Task", "Who"), ("1.", "Open the hall", "Anna"), ("2.", "Set the tables", "Bernd"),
            ("3.", "Play the piano", "Clara"), ("4.", "Lock the doors", "David")]
    doc = Document(page(table(740, 18, rows, (50, 80, 300)) + put(50, 668 - gap, "Please tell us if you cannot come.")))
    assert row_of(doc, "Please tell us if you cannot come.") == ["Please tell us if you cannot come."]
    assert row_of(doc, "Lock the doors") == ["4.", "Lock the doors", "David"]


def test_a_name_that_begins_with_an_initial_is_no_entry_of_a_list():
    rows = [("Name", "Town"), ("A. Meier", "Berlin"), ("B. Schulz", "Hamburg"), ("Dr. Weber", ""), ("C. Vogel", "Bonn"),
            ("D. Kaiser", "Kiel")]
    doc = Document(page(table(740, 18, rows, (50, 200))))
    assert row_of(doc, "Dr. Weber") == ["Dr. Weber"]
    assert row_of(doc, "B. Schulz") == ["B. Schulz", "Hamburg"]


@pytest.mark.parametrize("columns", [2, 3])
def test_a_row_with_one_filled_cell_is_no_second_line_of_the_row_above(columns):
    """The names nearly fill their column, so that the next name would have had no room in the line above."""
    crew = [("Name", "Role", "Town"), ("Christopher Anderson", "Driver", "Berlin"), ("Alexandra Hamilton", "", ""),
            ("Maximilian Bergmann", "Cook", "Hamburg"), ("Bernadette Fischer", "", ""), ("Konstantin Schneider", "Guide", "Bonn")]
    if columns == 2:
        crew = [(name, town) for name, _, town in crew]
    doc = Document(page(table(740, 16, crew, (50, 160, 230)[:columns])))
    assert row_of(doc, "Alexandra Hamilton") == ["Alexandra Hamilton"]
    assert "Alexandra Hamilton" not in row_of(doc, "Christopher Anderson")


def test_a_line_of_a_form_with_one_field_is_no_second_line_of_the_fields_above():
    form = [("First name: Anna", "Last name: Berger"), ("Street: Lindenweg",), ("Town: Hamburg", "Country: Germany"),
            ("Occupation: Teacher",)]
    doc = Document(page("".join(put(x, 710 - 16 * k, w) for k, r in enumerate(form) for x, w in zip((50, 300), r))))
    assert row_of(doc, "Street: Lindenweg") == ["Street: Lindenweg"]
    assert row_of(doc, "First name: Anna") == ["First name: Anna", "Last name: Berger"]


def test_a_heading_with_a_letter_takes_no_line_of_the_paragraph_below():
    """The first line of the paragraph is indented, as a second line of an entry of a list would be."""
    body = lines_of(prose(3, 70), 240)
    content = put(50, 760, "C. Localization of images", 2, 12) + put(62, 742, body[0])
    content += "".join(put(50, 742 - 12 * k, w) for k, w in enumerate(body[1:], 1))
    doc = Document(page(content))
    assert row_of(doc, "C. Localization of images") == ["C. Localization of images"]


def test_a_note_in_the_margin_takes_no_more_than_the_line_beside_it():
    body = lines_of(prose(5, 330), 330)[:24]
    notes = {4: "Steel beams", 10: "Three wells", 15: "Costs", 19: "Archive"}
    content = "".join(put(170, 760 - 13 * k, w) for k, w in enumerate(body))
    content += "".join(put(50, 760 - 13 * k, w, size=8) for k, w in notes.items())
    doc = Document(page(content))
    for k, w in notes.items():
        assert set(row_of(doc, w)) <= {w, body[k]}, w
    for k in (5, 6, 11, 21):
        assert row_of(doc, body[k]) == [body[k]]


@pytest.mark.parametrize("step", [13, 16, 20])
def test_an_entry_of_a_table_of_contents_is_a_row_of_its_own(step):
    """The title, the dots and the page number of an entry are one text."""
    entries = [(50, "1. Introduction", 3), (70, "Background", 4), (70, "Aims of the work", 6), (50, "2. Methods", 8),
               (70, "Choice of the site", 9), (70, "Measurements", 11), (70, "Limits", 12), (50, "3. Results", 14)]

    def dotted(x, words, number):
        dots = 0
        while x + stringWidth(f"{words} {'.' * (dots + 1)} {number}", "Helvetica", 10) < 540:
            dots += 1
        return f"{words} {'.' * dots} {number}"
    texts = [dotted(*e) for e in entries]
    doc = Document(page("".join(put(x, 700 - step * k, w) for k, ((x, _, _), w) in enumerate(zip(entries, texts)))))
    for w in texts:
        assert row_of(doc, w) == [w]


def instructions(seed, x, top, room):
    """(content, its lines) of a column as the instructions of a form have it: short paragraphs and entries with a
    bullet, so that many lines end early."""
    r, content, lines, y = random.Random(seed), "", [], top
    for k, count in enumerate((2, 1, 3, 2, 1, 2, 3, 1, 2)):
        words = lines_of(prose(100 * seed + k, 40), room, size=8)[:count]
        words[-1] = " ".join(words[-1].split()[:r.choice((5, 6))])
        if count == 1:
            words[0] = "\\225 " + words[0]
        for w in words:
            content += put(x, y, w, size=8)
            lines.append(w.replace("\\225", "\u2022"))
            y -= 9
        y -= 3
    return content, lines


def test_two_columns_of_short_paragraphs_on_one_grid_are_no_rows():
    """Both columns have their lines at the same heights, one point apart, and in neither of them the text flows
    on from line to line throughout."""
    left, a = instructions(1, 36, 700, 250)
    right, b = instructions(2, 317, 699, 250)
    doc = Document(page(left + right))
    for words in a + b:
        assert row_of(doc, words) == [words]


def groups_of_rows():
    """(page, the rows of each group) of a table as papers have them: lines are drawn only between groups of rows,
    the name of a group stands in the middle of its height, and a row has numbers only where it differs."""
    heads = ((110, "N"), (170, "width"), (240, "loss"), (300, "score"), (360, "size"))
    content = put(60, 760, "set") + "".join(put(x, 760, w) for x, w in heads) + "50 756 m 400 756 l S\n"
    y, groups = 760, {}
    for g, (name, count) in enumerate((("A", 3), ("B", 7), ("C", 4))):
        top, groups[name] = y, []
        for k in range(count):
            y -= 12
            row = [str(2 ** k) if k < 3 else str(128 * 2 ** (k - 3)), f"{5 + g}.{k + 10}", f"2{g}.{k}", str(30 + 9 * k + g)]
            content += "".join(put(x, y, w) for x, w in zip((110 if k < 3 else 170, 240, 300, 360), row))
            groups[name].append(row)
        content += put(60, (top - 12 + y) / 2, f"({name})") + f"50 {y - 4} m 400 {y - 4} l S\n"
    return page(content), groups


def test_rows_between_two_drawn_lines_are_rows_of_their_own():
    """Numbers under each other are no text that wraps, also where other cells of their rows are empty."""
    data, groups = groups_of_rows()
    doc = Document(data)
    for name, rows in groups.items():
        for row in rows:
            for words in row[1:]:
                assert set(row_of(doc, words)) - {f"({name})"} == set(row), (name, words)


PRICES = [("Desk lamp", "2", "118.00", "with a dimmer and a switch"), ("Office chair", "4", "796.00", ""),
          ("Shelf", "1", "240.00", "oak, five boards"), ("Paper", "3", "89.70", ""), ("Table", "5", "99.00", "white top")]


def price_list(entries, under) -> bytes:
    """A list with 24 pt from one entry to the next and a description under some of the names. Its heading is closer
    to the first entry than the entries are to each other."""
    content, y = table(740, 0, [("Item", "Count", "Price")], (50, 250, 400)), 740 - under
    for name, count, price, more in entries:
        content += put(50, y, name) + put(250, y, count) + put(400, y, price)
        if more:
            y -= 11
            content += put(50, y, more, size=9)
        y -= 24
    return page(content)


@pytest.mark.parametrize("under", [14, 18, 24])
def test_a_heading_that_is_closer_than_the_next_entry_does_not_tell_how_high_a_row_is(under):
    doc = Document(price_list(PRICES, under))
    pick = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == "Desk lamp")
    for what, meant in (("add_row", [PRICES[0], *PRICES]), ("remove_row", PRICES[1:])):
        doc.arrange(what, 0, line=(doc._place(0, pick.index), pick.text))
        clean(doc)
        assert not (where := differs(doc.output(), price_list(meant, under))), (what, where)
        doc.undo()


CARE = ("Care for the plants in the big hall and the garden", "2", "40.00", "80.00")
PUMP = ("Repair of the pump in the cellar with new seals", "1", "80.00", "80.00")
EXTRA, HOSTING, SUPPORT = ("Extra work", "", "", ""), ("Hosting", "1", "15.00", "180.00"), ("Support", "5", "60.00", "300.00")


def invoice(rows, pad, line) -> bytes:
    """A table as programs for invoices draw it: no lines between its rows, and each cell in the middle of the height
    of its row, so that a number stands between the two lines of the text beside it."""
    size, lead, lefts, widths = 11, 13.4, (60, 230, 300, 380), (170, 70, 80, 90)
    content, y = put(60, 740, "Invoice 2024-17", 2, size), 700
    for k, row in enumerate([("Item", "Count", "Price", "Amount"), *rows]):
        font = 2 if k == 0 else 1
        cells = [lines_of(words, wide - 12, size, font) if words else [] for words, wide in zip(row, widths)]
        most = max(map(len, cells))
        for x, wide, cell in zip(lefts, widths, cells):
            for n, words in enumerate(cell):
                at = x + 6 if x == lefts[0] else x + wide - 6 - stringWidth(words, HEAVY[font], size)
                content += put(at, y - pad - 10 - (most - len(cell)) * lead / 2 - n * lead, words, font, size)
        y -= 2 * pad + lead * most
        if k == 0 and line:
            content += f"q 0.48 w 0 G 60 {y:.2f} m 470 {y:.2f} l S Q\n"
    return page(content + put(60, y - 30, "Please pay within 14 days.", size=size) + put(60, y - 44, "Thank you for your order.", size=size))


@pytest.mark.parametrize("line", [True, False])
@pytest.mark.parametrize("pad", [4, 1.5])
@pytest.mark.parametrize("rows", [[CARE, HOSTING, EXTRA, PUMP, SUPPORT], [HOSTING, EXTRA, PUMP]], ids=["five", "three"])
def test_the_cells_of_the_next_row_stay_together(rows, pad, line):
    """The row has one filled cell, so it is only as wide as that. All cells of the row below it move with it, also
    the numbers that stand at another height than the two lines of the text beside them."""
    doc, k = Document(invoice(rows, pad, line)), rows.index(EXTRA)
    pick = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == "Extra work")
    for what, meant in (("add_row", [*rows[:k + 1], *rows[k:]]), ("remove_row", [*rows[:k], *rows[k + 1:]])):
        doc.arrange(what, 0, line=(doc._place(0, pick.index), pick.text))
        clean(doc)
        assert not (where := differs(doc.output(), invoice(meant, pad, line))), (what, where)
        doc.undo()


def beside_a_small_table():
    """(page, lines of the running text, rows of the table): a paper with a table in its second column, whose rows
    are as far apart as the lines of the text beside it. A heading of the table begins left of its other cells."""
    body = lines_of(prose(7, 200).lower(), 236)[:12]
    content = "".join(justified(50, 710 - 12 * k, w, 236) for k, w in enumerate(body))
    names = ["Maxout [10]", "NIN [25]", "DSN [24]", "FitNet [35]", "Highway [42]", "ResNet 20", "ResNet 32", "ResNet 44",
             "ResNet 56", "ResNet 110", "ResNet 1202"]
    table = [(name, f"{9.38 - 0.31 * k:.2f}") for k, name in enumerate(names)]
    content += put(320, 710, "method") + put(470, 710, "error (%)")
    content += "".join(put(368, 698 - 12 * k, name) + put(478, 698 - 12 * k, value) for k, (name, value) in enumerate(table))
    return page(content), body, table


def test_a_line_of_running_text_is_no_cell_of_the_table_beside_it():
    data, body, table = beside_a_small_table()
    doc = Document(data)
    for name, value in table:
        assert row_of(doc, name) == [name, value]
    for words in body[1:]:
        assert row_of(doc, words) == [words]
