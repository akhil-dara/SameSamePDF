"""Rows as people see them: which text belongs to one, and what moves when one comes or goes."""
import io

import pikepdf
import pytest
from conftest import ROWS, arial, raw_pdf, table
from pikepdf import Array, Dictionary, Name
from test_objects import clean, texts, things

from samesamepdf import arrange, rows
from samesamepdf.arrange import key_of
from samesamepdf.document import Document
from samesamepdf.edit import EditError


def text(x, y, words, size=10):
    return b"BT /F1 %d Tf %.2f %.2f Td (%s) Tj ET " % (size, x, y, words.encode())


def page(*parts, size=(400, 300)):
    data = raw_pdf(b"\n".join(parts)).replace(b"/MediaBox[0 0 400 300]", b"/MediaBox[0 0 %d %d]" % size)
    return Document(data)


def rule(x0, x1, y, width=0.5):
    return b"%.2f w %d %.2f m %d %.2f l S " % (width, x0, y, x1, y)


def grid(rows_, xs, top=270, step=20):
    return b"".join(text(x, top - k * step, t) for k, r in enumerate(rows_) for x, t in zip(xs, r) if t)


def find(doc, words, n=0):
    work = arrange.Work(doc, n)
    return rows.find(work, None, next(ln for ln in work.pt.lines if words in ln.text))


def said(doc, words):
    row = find(doc, words)
    return row and sorted(ln.text.strip() for ln in row.lines)


def act(doc, what, words, n=0):
    ln = next(ln for ln in doc.page_text(n).lines if words in ln.text)
    doc.arrange(what, n, line=(doc._place(n, ln.index), ln.text))
    clean(doc)


def at(doc, words, n=0):
    """The heights at which some text stands, from the top."""
    return [round(ln.base) for ln in doc.page_text(n).lines if ln.text.strip() == words]


def flat(doc):
    return sorted({(round((i.box[1] + i.box[3]) / 2), round(i.box[0]), round(i.box[2]),
                    round(i.box[3] - i.box[1], 1)) for i in things(doc, "line") if i.flat}, reverse=True)


GRID = b"".join(rule(40, 300, y) for y in range(204, 285, 20)) + b"".join(
    b"%d 204 m %d 284 l S " % (x, x) for x in (40, 140, 220, 300)) + grid(ROWS, (50, 150, 230))


# -- a table moves as a whole

def test_a_line_above_a_table_moves_all_of_its_columns():
    lines = b"".join(rule(a, b, y) for y in range(164, 245, 20) for a, b in (
        (40, 140), (140, 220), (220, 300))) + b"".join(
            b"%d %d m %d %d l S " % (x, y, x, y + 20) for x in (40, 140, 220, 300) for y in range(164, 244, 20))
    for what, by in (("add_row", -1), ("remove_row", 1)):
        doc = page(text(50, 262, "Prices"), lines, grid(ROWS, (50, 150, 230), 230))
        before = flat(doc)
        act(doc, what, "Prices")
        moved = {round(new[0] - old[0]) for old, new in zip(before, flat(doc))}
        assert len(moved) == 1 and moved.pop() * by > 0
        assert at(doc, "Item") == at(doc, "Qty") == at(doc, "Price") and at(doc, "Item") != [230]


def test_a_line_above_a_table_without_lines_moves_all_of_its_columns():
    doc = page(text(50, 262, "Prices"), grid(ROWS, (50, 150, 230), 240, 16))
    act(doc, "add_row", "Prices")
    assert len(at(doc, "Prices")) == 2 and at(doc, "Item") == at(doc, "Qty") == at(doc, "Price") != [240]


def test_boxes_side_by_side_stay_so():
    cards = b"".join(b"0.9 g %d 180 60 40 re f 0 g " % x for x in (40, 110, 180))
    doc = page(text(50, 262, "Three offers"), cards)
    act(doc, "add_row", "Three offers")
    assert len({round(b.box[1]) for b in things(doc, "box")}) == 1
    assert things(doc, "box")[0].box[1] < 175


# -- and what is beside it stays

TWO = b"".join(rule(a, b, y) for y in range(200, 281, 20) for a, b in ((40, 160), (220, 340))) + grid(
    (("Item", "Qty", "City", "Km"), ("Paper", "10", "Rome", "5"), ("Pens", "2", "Oslo", "7"),
     ("Lamp", "1", "Bern", "9")), (45, 105, 225, 285), 266)
WIDE = text(40, 150, "This text is as wide as both of the tables above it, so it runs to here.")


def test_a_table_beside_it_stays_as_it_is():
    for what, left, below in (("add_row", 206, 130), ("remove_row", 246, 170)):
        doc = page(TWO, WIDE)
        act(doc, what, "Paper")
        assert at(doc, "Pens") == [left] and at(doc, "Rome") == [246] and at(doc, "Oslo") == [226]
        assert [y for y, x0, *_ in flat(doc) if x0 == 220] == [280, 260, 240, 220, 200]
        assert at(doc, "This text is as wide as both of the tables above it, so it runs to here.") == [below]


def test_text_below_does_not_run_into_what_stays():
    doc = page(TWO, text(40, 184, "This text is as wide as both of the tables above it, so it runs to here."))
    act(doc, "remove_row", "Paper")
    assert at(doc, "Pens") == [246]
    assert at(doc, "This text is as wide as both of the tables above it, so it runs to here.") == [184]


NOTES = b"".join(text(220, 268 - 14 * k, t) for k, t in enumerate((
    "Notes on this table that", "stand beside it and run", "over several lines with", "no line between them",
    "until here.")))


def test_notes_that_share_one_height_with_a_row_are_not_part_of_it():
    doc = page(b"".join(rule(40, 160, y) for y in range(200, 281, 20)), grid(
        [r[:2] for r in ROWS], (45, 105), 266), NOTES)
    before = [at(doc, t) for t in ("Notes on this table that", "no line between them", "until here.")]
    act(doc, "remove_row", "Paper")
    assert before == [at(doc, t) for t in (
        "Notes on this table that", "no line between them", "until here.")]


# -- which text is one row

@pytest.mark.parametrize("step", [12, 14])
def test_columns_of_text_are_not_one_row(step):
    left = ["The first column of this page", "holds an ordinary paragraph of", "text that goes on for some",
            "lines and has nothing to do", "with what stands beside it."]
    right = ["Here is the second one which", "is just as long as the other", "and stands at the same heights",
             "because both of them are set", "with the same distance."]
    doc = page(*(text(x, 250 - step * k, t) for x, ls in ((40, left), (215, right)) for k, t in enumerate(ls)))
    assert said(doc, left[2]) == [left[2]]
    act(doc, "add_row", left[2])
    assert at(doc, right[3]) == [250 - 3 * step] and at(doc, left[3]) == [250 - 4 * step]


def test_a_date_at_the_end_of_a_line_belongs_to_it():
    about = ["Kept the books of three shops and wrote", "the yearly reports for all of them together",
             "with a team of four people in two towns"]
    doc = page(text(40, 250, "Northwind Office"), text(300, 250, "Jan 2019"),
               *(text(40, 236 - 12 * k, t) for k, t in enumerate(about)),
               text(40, 190, "Harbour Books"), text(300, 190, "May 2015"),
               *(text(40, 176 - 12 * k, t) for k, t in enumerate(about)))
    assert said(doc, "Harbour Books") == ["Harbour Books", "May 2015"]


def test_columns_that_stand_close_are_two_lines():
    left = "These words fill the whole width of the column on the left"
    wide = arial().getlength(left, 8) if hasattr(arial(), "getlength") else None
    doc = page(*(text(40, 250 - 10 * k, left, 8) + text(260, 250 - 10 * k, "and these stand in the column beside it",
                                                         8) for k in range(6)))
    assert wide is None or wide < 220
    end = max(ln.x1 for ln in doc.page_text(0).lines if ln.text.startswith("These"))
    doc = page(*(text(40, 250 - 10 * k, left, 8) + text(end + 8, 250 - 10 * k,
                                                         "and these stand in the column beside it", 8)
                 for k in range(6)))
    assert len(doc.page_text(0).lines) == 12 and not any(ln.text[0].isspace() for ln in doc.page_text(0).lines)
    # With only a few of them, it is a wide space between words.
    doc = page(*(text(40, 250 - 10 * k, left, 8) + text(end + 8, 250 - 10 * k,
                                                         "and these stand in the column beside it", 8)
                 for k in range(2)))
    assert len(doc.page_text(0).lines) == 2


def test_an_empty_cell_does_not_make_one_row_of_a_table():
    cells = (ROWS[0], ROWS[1], ("Pens", "", "12.90"), ROWS[3])
    doc = page(rule(40, 300, 284), rule(40, 300, 262), rule(40, 300, 210), grid(cells, (50, 150, 230), 270, 18))
    act(doc, "remove_row", "Paper")
    assert at(doc, "Item") == [270] and at(doc, "Pens") == [252] and at(doc, "Lamp") == [234]


WRAPPED = (text(50, 250, "Item") + text(150, 250, "Notes") + text(260, 250, "Price") + text(50, 224, "Paper")
           + text(150, 224, "white and very") + text(260, 224, "4.50") + text(150, 212, "thick")
           + text(50, 198, "Pens") + text(150, 198, "blue") + text(260, 198, "12.90")
           + text(50, 172, "Lamp") + text(150, 172, "small") + text(260, 172, "39.00"))


@pytest.mark.parametrize("words", ["Paper", "white", "thick", "4.50"])
def test_all_lines_of_a_cell_belong_to_its_row(words):
    doc = page(WRAPPED)
    assert said(doc, words) == ["4.50", "Paper", "thick", "white and very"]
    act(doc, "add_row", words)
    assert at(doc, "Paper") == [224, 198] and at(doc, "thick") == [212, 186] and at(doc, "Pens") == [172]
    doc.undo()
    act(doc, "remove_row", words)
    assert not at(doc, "thick") and at(doc, "Pens") == [224] and at(doc, "Lamp") == [198]


def test_the_file_says_what_one_row_is():
    data = table("ends", (("Item", "Notes", "Price"), ("Paper", "white", "4.50"), ("Pens", "blue", "1.90")),
                 step=26, tagged=True)
    with pikepdf.open(io.BytesIO(data)) as pdf:
        c = pdf.pages[0].Contents.read_bytes().replace(b"(white) Tj", b"(white) Tj 0 -12 Td (thick) Tj")
        pdf.pages[0].Contents = pdf.make_stream(b"\n".join(
            part for part in c.split(b"\n") if not part.endswith(b"l S")))
        out = io.BytesIO()
        pdf.save(out)
    doc = Document(out.getvalue())
    assert said(doc, "Paper") == ["4.50", "Paper", "thick", "white"]


@pytest.mark.parametrize("mark", [b"50 228.4 23 0.6 re f ", b"1 1 0 rg 49 227 25 12 re f 0 g "])
def test_an_underlined_word_is_not_a_row(mark):
    doc = page(GRID.replace(b"BT /F1 10 Tf 50.00 230.00", mark + b"BT /F1 10 Tf 50.00 230.00"))
    act(doc, "remove_row", "Pens")
    assert not at(doc, "12.90") and at(doc, "Lamp") == [230]


def test_an_underline_goes_with_its_line_of_text():
    doc = page(text(50, 254, "Opening hours"), text(50, 240, "See our website"), b"50 238 72 0.6 re f ",
               text(50, 226, "or call us"))
    act(doc, "add_row", "See our")
    assert [y for y, *_ in flat(doc)] == [238, 224]
    doc.undo()
    act(doc, "remove_row", "See our")
    assert not flat(doc) and at(doc, "or call us") == [240]


def test_text_between_two_tables_is_no_row_of_them():
    under = b"".join(rule(40, 300, y) for y in (160, 140, 120)) + grid(ROWS[:2], (50, 150, 230), 146)
    doc = page(b"".join(rule(40, 300, y) for y in (280, 260, 240)), grid(ROWS[:2], (50, 150, 230), 266), under,
               text(50, 200, "Bring your books."))
    row = find(doc, "Bring")
    assert not row.ruled and rows.name(row) == "text line" and not row.pieces
    act(doc, "remove_row", "Bring")
    assert len(flat(doc)) == 6


def test_a_list_with_lines_between_its_entries_has_rows():
    doc = page(*(text(50, 250 - 24 * k, t) + rule(40, 300, 242 - 24 * k) for k, t in enumerate(
        ("First entry", "Second entry", "Third entry", "Fourth entry"))))
    assert find(doc, "Third").ruled
    act(doc, "add_row", "Third")
    assert [y for y, *_ in flat(doc)] == [242, 218, 194, 170, 146]


# -- the end of a table, and cells over several rows

@pytest.mark.parametrize("frame", [False, True])
def test_the_thick_line_stays_the_end_of_the_table(frame):
    inner = b"0.6 G " + b"".join(rule(40, 300, y) for y in (264, 244, 224)) + b"0 G "
    around = b"1.5 w 40 204 260 80 re S " if frame else rule(40, 300, 284, 1.5) + rule(40, 300, 204, 1.5)
    doc = page(inner, around, grid(ROWS, (50, 150, 230)), text(50, 170, "Text below"))
    act(doc, "add_row", "Lamp")
    assert at(doc, "Lamp") == [210, 190]
    thin = [264, 244, 224, 204]
    assert [y for y, _, _, w in flat(doc) if w < 1] == thin
    if frame:
        assert round(things(doc, "box")[0].box[1] + 0.75) == 184
    else:
        assert [y for y, _, _, w in flat(doc) if w > 1] == [284, 184]
    doc.undo()
    act(doc, "remove_row", "Lamp")
    assert [y for y, _, _, w in flat(doc) if w < 1] == thin[:2]
    assert at(doc, "Text below") == [190]


def test_a_table_with_a_line_only_under_its_header_gets_no_others():
    doc = page(rule(40, 300, 284, 1), rule(40, 300, 264), rule(40, 300, 244, 1), grid(ROWS[:2], (50, 150, 230)))
    act(doc, "add_row", "Paper")
    assert [y for y, *_ in flat(doc)] == [284, 264, 224] and at(doc, "Paper") == [250, 230]


MERGED = (b"".join(rule(40, 300, y) for y in (280, 260, 200, 180)) + b"".join(
    rule(120, 300, y) for y in (240, 220)) + b"".join(b"%d 180 m %d 280 l S " % (x, x) for x in (
        40, 120, 210, 300)) + grid((("Area", "City", "Price"), ("", "Oslo", "5.00"), ("North", "Bergen", "6.00"),
                                   ("", "Narvik", "7.00"), ("South", "Malmo", "8.00")), (45, 125, 215), 266))


def test_rows_beside_a_cell_that_reaches_over_them():
    doc = page(MERGED)
    act(doc, "add_row", "Narvik")
    assert at(doc, "Narvik") == [206, 186] and at(doc, "North") == [216]     # still in the middle
    assert [(y, x) for y, x, *_ in flat(doc)] == [(280, 40), (260, 40), (240, 120), (220, 120), (200, 120),
                                                  (180, 40), (160, 40)]
    doc.undo()
    act(doc, "remove_row", "Narvik")
    assert [(y, x) for y, x, *_ in flat(doc)] == [(280, 40), (260, 40), (240, 120), (220, 40), (200, 40)]
    assert at(doc, "South") == [206]


def test_the_text_of_such_a_cell_gives_the_row_beside_it():
    doc = page(MERGED)
    assert said(doc, "North") == ["6.00", "Bergen"]


def test_a_frame_around_a_table_is_no_row():
    doc = page(b"40 204 260 80 re S ", b"".join(rule(41, 299, y) for y in (264, 244, 224)),
               grid(ROWS, (50, 150, 230)))
    work = arrange.Work(doc, 0)
    assert rows.find(work, things(doc, "box")[0]) is None
    with pytest.raises(EditError, match="No row"):
        doc.arrange("remove_row", 0, key=key_of(things(doc, "box")[0]))


# -- room, and the foot of the page

LONG = [text(60, 600 - 12.1 * k, f"Line {k} of the long text") for k in range(48)]


def test_a_gap_right_below_is_room_enough():
    doc = page(*(text(60, 740 - 14 * k, f"item {k}") for k in range(3)), *LONG, size=(612, 792))
    act(doc, "add_row", "item 2")
    assert at(doc, "item 2") == [712, 698] and at(doc, "Line 0 of the long text") == [600]


@pytest.mark.parametrize("words, stays", [("7", True), ("Page 7", True), ("7 / 12", True), ("Thank you", False)])
def test_the_number_of_a_page_stays(words, stays):
    doc = page(*(text(60, 700 - 14 * k, f"Line {k} of the text") for k in range(30)), text(300, 120, words),
               text(60, 190, "The last line of the page goes on to the other side of it and further on"),
               size=(612, 792))
    act(doc, "add_row", "The last line")
    assert (at(doc, words) == [120]) == stays


# -- what lies on the page

def noted(content, *notes):
    with pikepdf.open(io.BytesIO(raw_pdf(content))) as pdf:
        pdf.pages[0].obj.Annots = Array([pdf.make_indirect(Dictionary(
            Type=Name.Annot, Subtype=Name("/" + kind), Rect=Array(rect), Contents=pikepdf.String(more)))
            for kind, rect, more in notes])
        out = io.BytesIO()
        pdf.save(out)
    return Document(out.getvalue())


def notes(doc):
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        return [(str(a.Subtype)[1:], round(float(a.Rect[1]))) for a in pdf.pages[0].obj.Annots]


def test_links_go_with_their_row_and_fields_with_their_label():
    form = ("Link", [48, 246, 80, 260], ""), ("Link", [48, 226, 75, 240], ""), ("Widget", [90, 165, 200, 181], "")
    doc = noted(GRID + text(50, 170, "Name:"), *form)
    act(doc, "add_row", "Paper")
    assert notes(doc) == [("Link", 246), ("Link", 206), ("Widget", 145)]
    doc.undo()
    act(doc, "remove_row", "Paper")
    assert notes(doc) == [("Link", 246), ("Widget", 185)]
    doc.undo()
    assert doc.output() == doc.base


def test_a_deleted_text_takes_its_link_along():
    doc = noted(GRID, ("Link", [48, 246, 80, 260], ""), ("Link", [48, 226, 75, 240], ""))
    ln = next(ln for ln in doc.page_text(0).lines if "Paper" in ln.text)
    doc.arrange("remove", 0, lines=[(doc._place(0, ln.index), ln.text)])
    clean(doc)
    assert notes(doc) == [("Link", 226)]


@pytest.mark.parametrize("kind, more, why", [("Widget", "", "form field"), ("Highlight", "Ask Ann", "comment")])
def test_a_row_with_a_field_or_a_comment_is_not_deleted(kind, more, why):
    doc = noted(GRID, (kind, [48, 246, 80, 260], more))
    with pytest.raises(EditError, match=why):
        act(doc, "remove_row", "Paper")
    assert not doc.modified and "Paper" in texts(doc)


def test_a_marking_without_words_goes_with_its_text():
    doc = noted(GRID, ("Highlight", [48, 246, 80, 260], ""))
    act(doc, "remove_row", "Paper")
    assert notes(doc) == []


def marked_lines(first, last):
    """One marking over some lines of a paragraph, drawn with a picture of its own."""
    rows = [262 - 16 * k for k in range(first, last)]

    def add(pdf, pg):
        box = [40, rows[-1] - 3, 236, rows[0] + 11]
        look = pdf.make_stream(b"1 1 .3 rg " + b"".join(b"40 %d 196 14 re f " % (y - 3) for y in rows), Type=Name.XObject,
                               Subtype=Name.Form, BBox=Array(box))
        pg.Annots = Array([pdf.make_indirect(Dictionary(
            Type=Name.Annot, Subtype=Name.Highlight, Rect=Array(box), C=Array([1, 1, .3]), F=4, AP=Dictionary(N=look),
            QuadPoints=Array([v for y in rows for v in (40, y + 11, 236, y + 11, 40, y - 3, 236, y - 3)])))])
    return add


@pytest.mark.parametrize("what, line, marked", [
    ("add_row", "first", [259, 243, 227]), ("add_row", "second", [259, 243]), ("add_row", "third", [259, 243]),
    ("remove_row", "second", [259]), ("remove_row", "fourth", [259, 243])])
def test_a_marking_over_several_lines_follows_each_of_them(what, line, marked):
    content = b"".join(text(50, 262 - 16 * k, f"The {w} line of it") for k, w in enumerate(("first", "second", "third", "fourth")))
    with pikepdf.open(io.BytesIO(raw_pdf(content))) as pdf:
        marked_lines(0, 2)(pdf, pdf.pages[0].obj)
        out = io.BytesIO()
        pdf.save(out)
    doc = Document(out.getvalue())
    act(doc, what, line)
    clean(doc)
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        lows = sorted({round(float(q)) for a in pdf.pages[0].Annots for q in list(a.QuadPoints)[5::8]}, reverse=True)
    assert lows == marked
    doc.undo()
    assert doc.output() == doc.base


def spanning() -> bytes:
    """A tagged table whose first column is one cell over all three rows."""
    at, said, out = [], 0, [b".5 w 40 280 m 300 280 l S 40 220 m 300 220 l S 120 260 m 300 260 l S 120 240 m 300 240 l S",
                            b"40 220 m 40 280 l S 120 220 m 120 280 l S 300 220 m 300 280 l S"]
    for x, y, words in ((50, 246, "Group"), (130, 266, "One"), (130, 246, "Two"), (130, 226, "Three")):
        out.append(b"/P<</MCID %d>>BDC %s EMC" % (said, text(x, y, words)))
        at.append(said)
        said += 1
    with pikepdf.open(io.BytesIO(raw_pdf(b" ".join(out)))) as pdf:
        page = pdf.pages[0].obj

        def element(kind, parent, *kids, **more):
            e = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name("/" + kind), P=parent, Pg=page, K=Array(kids),
                                             **more))
            parent.K.append(e)
            return e
        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot, K=Array(), ParentTree=Dictionary()))
        grid, owners = element("Table", root), {}
        for k in (1, 2, 3):
            line = element("TR", grid)
            if k == 1:
                owners[0] = element("TH", line, 0, A=Dictionary(O=Name.Table, RowSpan=3))
            owners[k] = element("TD", line, k)
        root.ParentTree = pdf.make_indirect(Dictionary(Nums=Array([0, Array([owners[k] for k in at])])))
        page.StructParents, pdf.Root.StructTreeRoot = 0, root
        pdf.Root.MarkInfo = Dictionary(Marked=True)
        buf = io.BytesIO()
        pdf.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("what, rows_, over", [("add_row", 4, 4), ("remove_row", 2, 2)])
def test_a_cell_over_several_rows_says_over_how_many(what, rows_, over):
    doc = Document(spanning())
    act(doc, what, "Two")
    clean(doc)
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        lines = pdf.Root.StructTreeRoot.K[0].K
        assert len(lines) == rows_ and [int(c.A.RowSpan) for ln in lines for c in ln.K if c.S == "/TH"] == [over]
    doc.undo()
    assert doc.output() == doc.base


def test_a_cell_ends_where_the_text_beside_it_begins():
    """In a coloured row nothing is drawn between the columns."""
    boxes = "\n".join(f"0.85 0.92 1 rg 40 {180 + 40 * k} 240 20 re f" for k in range(2))
    words = "".join(f"BT /F1 12 Tf 50 {226 - 20 * k} Td ({a}) Tj 110 0 Td ({b}) Tj ET\n"
                    for k, (a, b) in enumerate((("Pens", "12"), ("Paper", "4"), ("Ink", "39"))))
    doc = Document(raw_pdf(f"{boxes}\n0 g\n{words}".encode()))
    lines = {ln.text: ln for ln in doc.page_text(0).lines}
    left, right = rows.cell(doc, 0, lines["Pens"])
    assert left == pytest.approx(lines["Pens"].x0, abs=0.5) and 140 < right < 160
    left, right = rows.cell(doc, 0, lines["12"])
    assert lines["Pens"].x1 < left < 160 and 260 < right < 280
    assert rows.cell(doc, 0, lines["Paper"]) is None        # this row has no box


def test_a_raised_mark_is_no_cell_beside_its_word():
    lines = "".join(f"{a} m {b} l S " for a, b in (("40 220", "280 220"), ("40 240", "280 240"), ("40 220", "40 240"),
                                                   ("160 220", "160 240"), ("280 220", "280 240")))
    found = []
    for mark in ("", "/F1 7 Tf 4 Ts (1) Tj 0 Ts"):
        doc = Document(raw_pdf(f"{lines} BT /F1 12 Tf 50 226 Td (Paper) Tj {mark} ET BT /F1 12 Tf 170 226 Td (4) Tj ET".encode()))
        lines_ = {ln.text.strip(): ln for ln in doc.page_text(0).lines}
        found += [rows.cell(doc, 0, lines_[w]) for w in ("Paper", "1") if w in lines_]
    assert found[1] == pytest.approx(found[0], abs=0.5) and found[2] == pytest.approx(found[0], abs=5)
