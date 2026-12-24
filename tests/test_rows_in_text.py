"""Pages that are no table, or hold more than one: the row of a line is not more, and not less, than a reader sees."""
import random

import pytest
from conftest import raw_pdf
from reportlab.pdfbase.pdfmetrics import stringWidth
from test_objects import clean
from test_random_tables import differs

from samesamepdf import rows
from samesamepdf.arrange import Work
from samesamepdf.document import Document

pytestmark = pytest.mark.usefixtures("either")      # no way of finding a row may take more than a reader sees
WORDS = ("the plan for a garden behind house was made by two people who like to work with plants and trees in their free "
         "time so that children can play there while older ones sit under roof and talk about what they have seen").split()
HEAVY = {1: "Helvetica", 2: "Helvetica-Bold"}


def put(x, y, words, font=1, size=10):
    return f"BT 0 g /F{font} {size:g} Tf {x:.2f} {y:.2f} Td ({words}) Tj ET\n"


def page(content) -> bytes:
    return raw_pdf(content.encode("cp1252")).replace(b"/MediaBox[0 0 400 300]", b"/MediaBox[0 0 595 842]")


def lines_of(text, room, size=10, font=1) -> list[str]:
    out = [""]
    for w in text.split():
        if out[-1] and stringWidth(f"{out[-1]} {w}", HEAVY[font], size) > room:
            out.append("")
        out[-1] = f"{out[-1]} {w}".strip()
    return out


def justified(x, y, words, room, font=1, size=10):
    """A line of text that is as wide as its column, as most programs set running text."""
    gaps = words.count(" ")
    more = (room - stringWidth(words, HEAVY[font], size)) / gaps if gaps else 0
    return f"BT 0 g /F{font} {size:g} Tf {more:.3f} Tw {x:.2f} {y:.2f} Td ({words}) Tj ET\n"


def prose(seed, count) -> str:
    r = random.Random(seed)
    text = " ".join(r.choice(WORDS) for _ in range(count))
    return text[0].upper() + text[1:] + "."


def row_of(doc, words) -> list[str]:
    line = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == words)
    return [ln.text.strip() for ln in rows.find(Work(doc, 0), line=line).lines]


@pytest.mark.parametrize("shift", [0, 4, 5])
def test_two_columns_of_prose_are_no_row(shift):
    left, right = (lines_of(prose(seed, 150), 235) for seed in (1, 2))
    doc = Document(page("".join(put(50, 760 - 12 * k, w) for k, w in enumerate(left))
                        + "".join(put(310, 760 - shift - 12 * k, w) for k, w in enumerate(right))))
    for words in (*left[2:12], *right[2:12]):
        assert row_of(doc, words) == [words]


def test_two_paragraphs_with_the_same_middle_are_no_row():
    left, right = lines_of(prose(3, 40), 235)[:2], lines_of(prose(4, 120), 235)
    doc = Document(page(put(50, 760, "Keywords", 2) + "".join(put(50, 705 - 12 * k, w) for k, w in enumerate(left))
                        + "".join(put(310, 747 - 12 * k, w) for k, w in enumerate(right))))
    for words in (*left, *right[2:6]):
        assert row_of(doc, words) == [words]


def test_prose_beside_the_labels_of_a_drawing_is_no_row():
    left = lines_of(prose(5, 160), 235)
    labels = [(330, 712, "abort"), (330, 705, "recording"), (400, 709, "Monitor"), (460, 709, "compiled trace"), (460, 702, "ready"),
              (332, 690, "Record"), (332, 683, "a trace"), (400, 676, "loop edge")]
    doc = Document(page("".join(put(50, 760 - 12 * k, w) for k, w in enumerate(left)) + "".join(put(*t, size=6) for t in labels)))
    for words in left[1:9]:
        assert row_of(doc, words) == [words]


def test_columns_of_a_timetable_that_end_early_do_not_join_its_last_rows():
    bands = [["The Lamps", "21:00", "Old Garden", "20:35", "North Gate", "21:20"], ["Seven Seas", "19:15", "Paper Hats", "19:10", "Blue Door", "20:15"],
             ["Dust", "17:45", "Lost Coins", "18:00", "Yard Birds", "19:05"], ["Cold Tea", "16:35", "Good Morning", "17:00", "Voices", "18:20"],
             ["", "", "Steam", "13:00", "Hunting Hats", "14:20"], ["", "", "", "", "Bleak Winter", "13:35"], ["", "", "", "", "Sleepers", "13:10"]]
    xs = (50, 130, 190, 270, 330, 420)
    doc = Document(page("".join(put(x, 700 - 11.3 * k, w, size=8) for k, band in enumerate(bands) for x, w in zip(xs, band) if w)))
    for band in bands:
        for words in filter(None, band):
            assert sorted(row_of(doc, words)) == sorted(filter(None, band)), words


def test_codes_that_all_look_alike_are_entries():
    codes = [f"a{160 + k} [x27{90 + k}]" for k in range(14)]
    doc = Document(page("".join(put(50, 700 - 13 * k, "+") + put(70, 700 - 13 * k, w) for k, w in enumerate(codes))
                        + put(250, 700 - 13 * 3, "+") + put(270, 700 - 13 * 3, "a96 [xF8E4]")))
    for k, words in enumerate(codes):
        assert sorted(row_of(doc, words)) == sorted(["+", words, *(["+", "a96 [xF8E4]"] if k == 3 else [])])


def test_the_second_line_of_an_entry_with_a_bullet_belongs_to_it():
    entries = [("Bold text:", "Used for strong emphasis and for keywords. For example, Mount", "Everest is the highest mountain."),
               ("Italic text:", "Used for foreign words, or for the titles of works. For", "example, The Himalayas are a vast range."),
               ("Underlined text:", "Used less often now, for emphasis or for links. For", "example, Aconcagua is a mountain in the Andes.")]
    out, y = "", 700
    for _, first, second in entries:
        out += put(50, y, "\\225") + put(68, y, first) + put(68, y - 13, second)
        y -= 26
    doc = Document(page(out))
    for _, first, second in entries:
        assert len(row_of(doc, first)) == len(row_of(doc, second)) == 3


@pytest.mark.parametrize("size", [10, 11, 12])
def test_the_second_line_of_an_entry_belongs_to_it_when_its_bullet_is_close(size):
    """The bullet stands so close to the text that both are one line of text. All lines are equally far apart."""
    entries = [("Web design", "including the pictures"), ("Hosting", "for a whole year"), ("Support", "by mail and phone")]
    content = "".join(put(40, 270 - 28 * k, "\\225", size=size) + put(54, 270 - 28 * k, first, size=size)
                      + put(54, 256 - 28 * k, second, size=size) for k, (first, second) in enumerate(entries))
    doc = Document(page(content + put(40, 172, "Words below the list, as wide as that", size=size)))
    for first, second in entries:
        for words in (next(ln.text.strip() for ln in doc.page_text(0).lines if first in ln.text), second):
            assert [t.lstrip("\u2022 ") for t in row_of(doc, words)] == [first, second], words


def test_an_entry_with_a_bullet_ends_before_the_next_heading():
    """All lines are equally far apart, as on many web pages."""
    first = ["Opens a page and moves to its end and back to the top, and measures the time", "that this takes."]
    second = ["Fills the list with thousands of entries and measures the time that it takes to", "find one of them."]
    after = ["Other tests", "The other tests are for the whole window. They click on buttons and look at what", "is seen then, and they need more time."]
    out = put(50, 722, "What the tests do", 2, 12) + put(50, 700, "\\225", size=12) + put(50, 656, "\\225", size=12) + "".join(
        put(72, 700 - 22 * k, w, 2 if w == after[0] else 1, 12) for k, w in enumerate([*first, *second, *after]))
    doc = Document(page(out))
    for some in (first, second):
        for words in some:
            assert row_of(doc, words)[1:] == some
    for words in after:
        assert row_of(doc, words) == [words]


def test_columns_of_text_with_uneven_ends_are_no_row():
    columns = [lines_of(prose(seed, 190), 155, 8)[:30] for seed in (21, 22, 23)]
    doc = Document(page("".join(put(x, 720 - 9.6 * k, w, size=8) for x, some in zip((40, 220, 400), columns) for k, w in enumerate(some))))
    for some in columns:
        for words in some[4:24]:
            assert row_of(doc, words) == [words]


def test_prose_beside_numbered_lines_of_code_is_no_row():
    left = lines_of(prose(8, 170), 235)
    code = ["for i in range(2, 100):", "    if not primes[i]:", "        continue", "    for k in range(i, 100, i):", "        primes[k] = False", "print(primes)"]
    doc = Document(page("".join(put(50, 760 - 12 * k, w) for k, w in enumerate(left)) + "".join(
        put(310, 736 - 12 * k, str(k + 1)) + put(335, 736 - 12 * k, w.replace("(", "\\(").replace(")", "\\)")) for k, w in enumerate(code))))
    for words in left[1:11]:
        assert row_of(doc, words) == [words]


@pytest.mark.parametrize("gap", [20, 30])
def test_a_date_beside_a_long_paragraph_is_one_entry(gap):
    entries = [("2019 to 2021", lines_of(prose(11, 130), 380)), ("2016 to 2019", lines_of(prose(12, 100), 380)), ("2014 to 2016", lines_of(prose(13, 60), 380))]
    y, out = 700, put(50, 730, "Work", 2, 14)
    for date, lines in entries:
        out += put(50, y, date) + "".join(put(150, y - 12.5 * k, w) for k, w in enumerate(lines))
        y -= 12.5 * (len(lines) - 1) + gap
    doc = Document(page(out))
    assert max(len(lines) for _, lines in entries) > 7
    for date, lines in entries:
        assert sorted(row_of(doc, date)) == sorted([date, *lines])


NAMES = "Desk lamp,Office chair,Shelf,Paper,Printer,Ink,Screen,Keyboard,Table,Whiteboard,Cable,Clock".split(",")


def price_list(count, gap, seed) -> tuple[list, callable]:
    """A list with a bold name and one or two smaller lines under it, as on many invoices."""
    r = random.Random(seed)
    items = [(NAMES[k], [f"{r.choice(WORDS).title()} {' '.join(r.choice(WORDS) for _ in range(6))} n{k}",
                         *([f"{' '.join(r.choice(WORDS) for _ in range(3))} m{k}"] if r.random() < 0.5 else [])],
              str(10 + k), f"{r.randint(10, 999)}.{k:02d}") for k in range(count)]

    def draw(some):
        y = 780
        out = put(50, y, "Item", 2) + put(330, y, "Count", 2) + put(430, y, "Price", 2)
        for name, lines, number, price in some:
            y -= gap
            out += put(50, y, name, 2) + put(330, y, number) + put(460 - stringWidth(price, "Helvetica", 10), y, price)
            for words in lines:
                y -= 11
                out += put(50, y, words, size=9)
        return page(out)
    return items, draw


@pytest.mark.parametrize("gap", [22, 24, 28])
@pytest.mark.parametrize("count", [4, 12])
def test_a_name_and_its_description_are_one_entry_in_a_long_list_too(count, gap):
    items, draw = price_list(count, gap, gap)
    doc = Document(draw(items))
    for name, lines, number, price in items:
        for words in (name, number, price, *lines):
            assert sorted(row_of(doc, words)) == sorted([name, number, price, *lines]), words


def test_an_entry_of_a_long_list_is_copied_and_deleted_as_a_whole():
    items, draw = price_list(12, 24, 7)
    doc = Document(draw(items))
    for k in (0, 7, 11):
        line = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == items[k][0])
        for what, meant in (("add_row", [*items[:k + 1], *items[k:]]), ("remove_row", [*items[:k], *items[k + 1:]])):
            doc.arrange(what, 0, line=(doc._place(0, line.index), line.text))
            clean(doc)
            assert not differs(doc.output(), draw(meant))
            doc.undo()


@pytest.mark.parametrize("foot", [("Place, date", "Signature", 350), ("Total", "8 people", 385), ("Plan of the club", "Page 1 of 2", 375)])
@pytest.mark.parametrize("lead, gap", [(11, 18), (12, 18), (12, 20)])
def test_a_line_below_a_table_does_not_join_its_last_rows(foot, lead, gap):
    tasks = ["Opens the hall at eight, puts up the chairs and checks that the lamps and the screen work",
             "Brings the food from the kitchen and sets the tables in the garden before the guests arrive",
             "Welcomes the guests at the door", "Plays the piano",
             "Cleans the kitchen with two helpers and brings all of the empty boxes back to the cellar", "Locks the doors",
             "Takes the keys to the office"]
    items = [(n, lines_of(t, 280)) for n, t in zip(("Anna", "Bernd", "Clara", "David", "Felix", "Greta", "Hans"), tasks)]
    y, out = 780, put(50, 780, "Name", 2) + put(150, 780, "Task", 2)
    for name, lines in items:
        y -= gap
        out += put(50, y, name)
        for k, words in enumerate(lines):
            y -= lead * (k > 0)
            out += put(150, y, words)
    doc = Document(page(out + put(50, y - gap - 9, foot[0]) + put(foot[2], y - gap - 9, foot[1])))
    for name, lines in items:
        assert sorted(row_of(doc, name)) == sorted([name, *lines])


def test_a_title_far_above_the_first_line_of_a_page():
    rule = "0.3 G .5 w 60 {0} m 535 {0} l S\n"
    doc = Document(page(put(60, 780, "Annual report", 2, 20) + rule.format(450) + put(60, 370, "Prepared for the members of the club.")
                        + put(60, 355, "Berlin, March 2026") + rule.format(60) + put(60, 45, "Page 1 of 9", size=8)))
    line = doc.page_text(0).lines[0]
    for what in ("add_row", "remove_row"):
        doc.arrange(what, 0, line=(doc._place(0, line.index), line.text))
        clean(doc)
        doc.undo()


PLACES = [("Paper", "Berlin"), ("Support", "Online"), ("Travel", "Main hall"), ("Lamp", "Room 12"), ("Chairs", "Town library")]


def web_table(some, grey, rule=1.0, bare=0.0, layers=False, total=False) -> bytes:
    """As browsers draw a table: for each row its background, its text and the line at its foot. The line under
    the heading is 2 points thick, and bare points of it are left out of the heading's background."""
    y, fills, rest = 740, "", ""
    out = f".8 .88 .95 rg 60 {740 + bare} 300 {20 - bare} re f\n" + put(66, 746, "Item", 2) + put(260, 746, "Where", 2) \
        + ".3 g 60 740 300 2 re f\n"
    for k, (a, b) in enumerate(some):
        fill = f".93 g 60 {y - 20 + rule} 300 {20 - rule} re f\n" if grey(k) else ""
        row = put(66, y - 14, a) + put(260, y - 14, b) + f".3 g 60 {y - 20} 300 {rule} re f\n"
        fills, rest = (fills + fill, rest + row) if layers else (fills, rest + fill + row)
        y -= 20
    out += fills + rest
    if total:
        out += f".3 g 60 {y - 1.5} 300 1.5 re f\n" + put(66, y - 16, "Total", 2) + put(260, y - 16, "2310.45", 2)
        y -= 22
    return page(out + put(60, y - 40, "Please pay within 14 days."))


@pytest.mark.parametrize("layers", [False, True])
@pytest.mark.parametrize("odd", [False, True])
@pytest.mark.parametrize("how", [{"rule": 0.5}, {"rule": 0.5, "bare": 2}, {"rule": 1.0, "bare": 2}, {"rule": 1.0, "total": True}])
def test_thick_lines_under_a_heading_and_over_a_total_stay_where_they_belong(how, odd, layers):
    def draw(some):
        return web_table(some, lambda k: k % 2 != odd, layers=layers, **how)
    doc = Document(draw(PLACES))
    for k in (0, 1, 4):
        line = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == PLACES[k][0])
        for what, meant in (("add_row", [*PLACES[:k + 1], *PLACES[k:]]), ("remove_row", [*PLACES[:k], *PLACES[k + 1:]])):
            doc.arrange(what, 0, line=(doc._place(0, line.index), line.text))
            clean(doc)
            assert not (where := differs(doc.output(), draw(meant))), (k, what, where)
            doc.undo()



def beside_a_table():
    """(page, lines of the text) of a column of text that ends beside a table with lines around its rows. One row
    of the table has two entries under each other, and the lines of the text are at other heights than they."""
    left = [*lines_of(prose(6, 60).lower(), 255, size=8)[:5], "and so it ends."]
    content = "".join(put(36, 571.3 - 9 * k, w, size=8) for k, w in enumerate(left))
    content += put(36, 508.4, "Penalties", 2, 12) + put(36, 495.3, "Failure to say so in time has a price that grows.", size=8)
    content += put(320.8, 566.3, "IF the entity on line 1", 2, 8) + put(450.4, 566.3, "THEN check the box for . . .", 2, 8)
    content += put(320.8, 557.3, "is a(n) . . .", 2, 8)
    cells = [(543.3, "Corporation", "Corporation."), (531.3, "Individual or", "Individual/sole proprietor."),
             (519.3, "Sole proprietorship", ""), (507.3, "LLC classified as a partnership", "Limited liability company and"),
             (498.3, "", "enter the appropriate tax")]
    for y, entry, words in cells:
        content += (put(318.8, y, f"\u2022  {entry}", size=8) if entry else "") + (put(450.4, y, words, size=8) if words else "")
    content += "".join(f"{width} w 316 {y} m 576 {y} l S\n" for y, width in ((576, 1), (552, 0.5), (540, 0.5), (516, 0.5), (492, 0.5)))
    content += "".join(f"0.5 w {x} 492 m {x} 576 l S\n" for x in (317, 446.5, 576))
    return page(content), left


def test_text_beside_a_table_of_another_column_is_no_row():
    data, left = beside_a_table()
    doc = Document(data)
    for words in left:
        assert row_of(doc, words) == [words]


def note_in_the_margin():
    """(page, lines of the paragraph, lines of the note): the note is in a larger font and nearly touches the text."""
    left = lines_of(prose(7, 170), 358)
    note = [("Another note", 3.7), ("rather longer", 1.8), ("in fact a lot", -1.8), ("longer this", -1.7), ("time around", -4.5)]
    content = "".join((justified(127, 500 - 13 * k, w, 358) if k < len(left) - 1 else put(127, 500 - 13 * k, w)) for k, w in enumerate(left))
    content += "".join(put(127 + 358 + 8.8, 500 - 13 * (3 + k) + up, w, size=12) for k, (w, up) in enumerate(note))
    return page(content), left, [w for w, _ in note]


def test_a_note_in_the_margin_close_to_a_paragraph_is_no_row():
    data, left, note = note_in_the_margin()
    doc = Document(data)
    for words in (*left[1:10], *note):
        assert row_of(doc, words) == [words]


def notes_beside_a_form():
    """(page, the notes): the middle line of a note of three lines is as high as one line of the form, by chance."""
    form = [(15, "Subtract line 14 from line 11b"), (16, "Tax, see instructions"), (17, "Amount from Schedule 2, line 3"),
            (18, "Add lines 16 and 17"), (19, "Child tax credit or credit for other dependents"), (20, "Amount from Schedule 3, line 8"),
            (21, "Add lines 19 and 20")]
    content = ""
    for k, (n, words) in enumerate(form):
        y = 700 - 12 * k
        content += put(120, y, str(n), 2, 9) + put(150, y, words, size=9) + "".join(put(370 + 9 * i, y, ".", size=9) for i in range(15))
        content += put(520, y, str(n), size=9)
    notes = [("Qualifying", 709), ("surviving", 701.4), ("spouse,", 693.8), ("$32,200", 686.2), ("Head of", 672), ("household,", 664),
             ("$24,150", 656), ("If you checked", 641.5), ("a box on line", 633.5), ("12a, see inst.", 625.5)]
    return page(content + "".join(put(40, y, w, size=7) for w, y in notes)), [w for w, _ in notes]


def test_a_note_beside_the_lines_of_a_form_is_no_row():
    data, notes = notes_beside_a_form()
    doc = Document(data)
    for words in notes:
        assert row_of(doc, words) == [words]


def first_line_in_pieces():
    """(page, the pieces of the first line, the other lines): the words of a justified line can be far apart."""
    body = lines_of(prose(8, 110).lower(), 215, size=8)
    first = [(70, "Self-employed persons.", 2), (178, "If", 1), (199, "you", 1), (228, "are", 1), (255, "now", 1)]
    content = "".join(put(x, 700, w, font, 8) for x, w, font in first)
    content += "".join((justified(54, 690.5 - 9.5 * k, w, 215, size=8) if k < len(body) - 1 else put(54, 690.5 - 9.5 * k, w, size=8))
                       for k, w in enumerate(body))
    return page(content), [w for _, w, _ in first], body


def test_a_first_line_in_pieces_does_not_make_its_paragraph_a_row():
    data, first, body = first_line_in_pieces()
    doc = Document(data)
    for words in first:
        assert set(row_of(doc, words)) <= set(first), words
    for words in body[1:8]:
        assert row_of(doc, words) == [words]
