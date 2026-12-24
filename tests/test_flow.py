import io

import pikepdf
import pytest
from conftest import paragraphs, raw_pdf
from test_follow import wide as width_of

from samesamepdf import flow
from samesamepdf.document import Document
from samesamepdf.edit import EditError, _ink
from samesamepdf.flow import overflows, paragraph
from samesamepdf.verify import compare


def texts(doc):
    return [ln.text for ln in doc.page_text(0).lines]


def add_words(doc, justify):
    line = doc.page_text(0).lines[0]
    return doc.edit_flow(0, 0, line.text.replace("on Tuesday", "on Tuesday and Friday"))


@pytest.mark.parametrize("justify", [False, True])
def test_extra_words_flow_into_the_next_lines(justify):
    doc = Document(paragraphs(justify))
    before = [_ink(ln) for ln in doc.page_text(0).lines]
    words = " ".join(texts(doc)[:4])
    add_words(doc, justify)
    now = texts(doc)
    assert " ".join(now[:4]) == words.replace("on Tuesday", "on Tuesday and Friday")
    assert now[4:] == ["Milk", "Bread and butter", "Eggs",
                       "A line with words set in bold at the end",
                       "and a plain line that comes next."]
    after = [_ink(ln) for ln in doc.page_text(0).lines]
    right = max(x1 for _, x1 in before[:4])
    assert all(a[0] == pytest.approx(b[0], abs=0.05) for a, b in zip(after, before))
    if justify:
        assert all(x1 == pytest.approx(right, abs=0.1) for _, x1 in after[:3])
    assert max(x1 for _, x1 in after[:4]) <= right + 0.6
    assert after[4:] == before[4:]
    for mode in ("same", "append"):
        rep = compare(doc.base, doc.output(mode), doc.state.touched)
        assert rep.clean and not rep.objects_added and rep.same_keys
        assert rep.objects_changed == [4, 5]
    assert len(doc.undo_stack) == 1
    doc.undo()
    assert doc.data == doc.base


def test_no_room_changes_nothing():
    doc = Document(paragraphs())
    base = doc.data
    with pytest.raises(EditError, match="one more line"):
        doc.edit_flow(0, 0, "word " * 60)
    assert doc.data == base and not doc.undo_stack and not doc.modified


def test_separate_lines_are_not_a_paragraph():
    doc = Document(paragraphs())
    lines = doc.page_text(0).lines
    assert paragraph(lines, 0)[0] == [0, 1, 2, 3]
    assert paragraph(lines, 2)[0] == [2, 3]
    for i in (3, 4, 5, 6):
        assert paragraph(lines, i)[0] == [i]


def test_words_keep_their_style_when_they_move(monkeypatch):
    from samesamepdf import flow
    doc = Document(paragraphs())
    monkeypatch.setattr(flow, "paragraph", lambda lines, i: ([7, 8], 260.0))
    doc.edit_flow(0, 7, "A line with some words set in bold at the end")
    first, second = doc.page_text(0).lines[7:9]
    assert (first.text + " " + second.text).split() == ("A line with some words set in bold at the end "
                                                  "and a plain line that comes next.").split()
    moved = [c for c in second.chars if c.op and c.text.strip()]
    assert moved[0].op.font.name == "Helvetica-Bold" and moved[-1].op.font.name == "Helvetica"


def test_offer_appears_when_a_justified_line_gets_tight():
    doc = Document(paragraphs(True))
    lines = doc.page_text(0).lines
    for new, tight in (("on Tuesday to", False), ("on last Tuesday to", True)):
        _, result = doc.preview_text(0, 0, lines[0].text.replace("on Tuesday to", new))
        assert overflows(lines, result.line, 0) is tight


def test_offer_appears_only_when_the_line_is_too_wide():
    doc = Document(paragraphs())
    lines = doc.page_text(0).lines
    for new, wide in (("The committee met", False), (lines[0].text + " whole big budget", True)):
        _, result = doc.preview_text(0, 0, new)
        assert overflows(lines, result.line, 0) is wide
    _, result = doc.preview_text(0, 4, "Milk and a great many other things from the corner shop")
    assert not overflows(lines, result.line, 4)


def test_words_that_run_on_into_the_next_line_are_found():
    doc = Document(paragraphs())
    hits = doc.find_on(0, "review the budget for")
    assert [(h.line, h.next_line) for h in hits] == [(0, 1)]
    lines = doc.page_text(0).lines
    assert lines[0].text[hits[0].start:hits[0].end] == "review the"
    assert lines[1].text[:hits[0].next_end] == "budget for"
    assert len(doc.find_on(0, "THE BUDGET")) == 1 and not doc.find_on(0, "THE BUDGET", True)
    assert not doc.find_on(0, "butter Eggs")      # two items of a list are not one text


@pytest.mark.parametrize("new", ["see the accounts for", "discuss every one of the accounts for",
                                 "x"])
def test_words_over_two_lines_are_replaced(new):
    doc = Document(paragraphs())
    words = " ".join(texts(doc)[:4])
    right = max(_ink(ln)[1] for ln in doc.page_text(0).lines[:4])
    n, failed = doc.replace_all("review the budget for", new)
    assert (n, failed) == (1, []) and len(doc.undo_stack) == 1 and len(doc.steps) == 1
    now = texts(doc)
    assert " ".join(now[:4]) == words.replace("review the budget for", new)
    assert now[4:7] == ["Milk", "Bread and butter", "Eggs"]
    assert max(_ink(ln)[1] for ln in doc.page_text(0).lines[:4]) <= right + 0.6
    rep = compare(doc.base, doc.output(), doc.state.touched)
    assert rep.clean and rep.same_keys and not rep.objects_added
    doc.take_back(doc.steps)
    assert doc.output() == doc.base


def test_replacing_lets_words_flow_on():
    doc = Document(paragraphs())
    right = max(_ink(ln)[1] for ln in doc.page_text(0).lines[:4])
    n, failed = doc.replace_all("Tuesday", "Tuesday and Friday")
    assert (n, failed) == (1, [])
    assert max(_ink(ln)[1] for ln in doc.page_text(0).lines[:4]) <= right + 0.6


def rows(*texts, size=11, leading=14, x=40) -> bytes:
    from conftest import raw_pdf
    out = b"BT /F1 %d Tf %d TL %d 260 Td " % (size, leading, x)
    return raw_pdf(out + b" ".join(b"(%s) Tj T*" % t.encode("cp1252") for t in texts) + b" ET")


@pytest.mark.parametrize("first, second, joined", [
    ("They looked at the numbers on pages 187–", "188 and then went home", "187–188"),
    ("They wanted a rule for all pre-", "and postwar buildings in towns", "pre- and postwar"),
    ("They kept it because of the how-", "ever small chance of some more", "however small")])
def test_words_are_joined_the_way_they_were_broken(first, second, joined):
    doc = Document(rows(first, second, "nearby."))
    word = first.split()[-1]
    doc.edit_flow(0, 0, first.replace("They", "They all really"))
    text = " ".join(t.strip() for t in texts(doc))
    assert joined in text and word not in texts(doc)[0].split()


def test_the_last_line_does_not_stick_out():
    """A justified paragraph that goes on elsewhere ends in a line with stretched word gaps."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    lines = ["The committee met on Tuesday to review", "budget plans for the whole year and agree",
             "that all of the spending be shown soon"]
    out = b"BT /F1 12 Tf 14 TL 40 260 Td "
    for r in lines:
        gap = (245 - stringWidth(r, "Helvetica", 12)) / r.count(" ")
        out += b"%.4f Tw (%s) Tj T* " % (gap, r.encode())
    from conftest import raw_pdf
    doc = Document(raw_pdf(out + b"ET"))
    try:
        doc.edit_flow(0, 0, lines[0].replace("met on", "met up on"))
    except EditError as exc:
        assert "one more line" in str(exc) and doc.data == doc.base
    else:
        assert max(_ink(ln)[1] for ln in doc.page_text(0).lines) <= 285.6


def test_a_wide_gap_after_a_bullet_counts():
    from samesamepdf.flow import _natural
    doc = Document(rows("Rules"))
    from conftest import raw_pdf
    draw = b"BT /F1 12 Tf 40 250 Td [(\x95) -1500 (Keep the door shut)] TJ ET"
    doc = Document(raw_pdf(draw))
    line = doc.page_text(0).lines[0]
    assert line.x0 + _natural(line) == pytest.approx(_ink(line)[1], abs=1)


def test_text_in_the_way_is_noticed():
    from conftest import raw_pdf

    from samesamepdf.flow import runs_into
    draw = b"BT /F1 12 Tf 40 250 Td (Rent) Tj 100 0 Td (98.10) Tj ET"
    doc = Document(raw_pdf(draw))
    lines = doc.page_text(0).lines
    for new, hits in (("Rent and heat", False), ("Rent and heat and water and light", True)):
        _, result = doc.preview_text(0, lines[0].index, new)
        found = runs_into(lines, result.line, lines[0].index)
        assert (found.text if found else None) == ("98.10" if hits else None)


@pytest.mark.parametrize("a, b, two", [
    ("sequence", "aligned", True), ("source", "target", True), ("reason", "able", False),
    ("control", "lable", False), ("how", "ever", False), ("investi", "gations", False),
    ("train", "val", False)])
def test_hyphens_that_belong_to_the_word_are_kept(a, b, two):
    from collections import Counter

    from samesamepdf.flow import _two_words
    known = Counter("the sequence source target reason able control how ever train".split())
    assert _two_words(a, b, known) is two


def tagged(kinds, parents, roles=b"") -> bytes:
    """Three lines, each with a mark of its own, under elements of the given kinds.

    parents: for each line, the number of the block element that it is in.
    """
    lines = (b"The rooms are open until late on", b"weekdays and the desks upstairs can be",
             b"booked for free.")
    marks = b"".join(b"/Span <</MCID %d>> BDC BT /F1 11 Tf 40 %d Td (%s) Tj ET EMC\n"
                     % (i, 220 - 14 * i, s) for i, s in enumerate(lines))
    pdf = pikepdf.open(io.BytesIO(raw_pdf(marks)))
    page = pdf.pages[0].obj
    root = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.StructTreeRoot))
    blocks = [pdf.make_indirect(pikepdf.Dictionary(S=pikepdf.Name("/" + k), P=root)) for k in kinds]
    owners = [pdf.make_indirect(pikepdf.Dictionary(S=pikepdf.Name.Span, P=blocks[n], K=i, Pg=page))
              for i, n in enumerate(parents)]
    root.K = pikepdf.Array(blocks)
    root.ParentTree = pikepdf.Dictionary(Kids=[pikepdf.Dictionary(
        Limits=[0, 0], Nums=[0, pikepdf.Array(owners)])])
    if roles:
        root.RoleMap = pikepdf.Object.parse(roles)
    page.StructParents = 0
    pdf.Root.StructTreeRoot = root
    out = io.BytesIO()
    pdf.save(out)
    return out.getvalue()


@pytest.mark.parametrize("kinds, parents, roles, joined", [
    (("P",), (0, 0, 0), b"", 3),
    (("Body",), (0, 0, 0), b"<</Body /P>>", 3),         # a name of its own for a paragraph
    (("P", "P"), (0, 1, 1), b"", 1),                    # the file says that a new one starts
    (("Sect",), (0, 0, 0), b"", 1),                     # a section can hold many paragraphs
    (("Loop",), (0, 0, 0), b"<</Loop /Loop>>", 1)])
def test_lines_with_marks_of_their_own_form_the_paragraph_the_file_states(
        kinds, parents, roles, joined):
    doc = Document(tagged(kinds, parents, roles))
    members, _ = flow.paragraph(doc.page_text(0).lines, 0)
    assert len(members) == joined
    if joined == 3:
        doc.edit_flow(0, 0, "The rooms and the study hall are open until late on")
        now = [line.text.strip() for line in doc.page_text(0).lines]
        assert " ".join(now) == ("The rooms and the study hall are open until late on weekdays "
                                 "and the desks upstairs can be booked for free.")
        assert len(now) == 3 and compare(doc.base, doc.output("same"), doc.state.touched).clean


def test_a_broken_structure_does_not_get_in_the_way():
    pdf = pikepdf.open(io.BytesIO(tagged(("P",), (0, 0, 0))))
    pdf.Root.StructTreeRoot.ParentTree = pikepdf.Array([1, 2])
    out = io.BytesIO()
    pdf.save(out)
    doc = Document(out.getvalue())
    assert len(flow.paragraph(doc.page_text(0).lines, 0)[0]) == 1


def cell(rules: bytes) -> Document:
    text = b"BT /F1 12 Tf 60 100 Td (Total) Tj 100 0 Td (1,250.00) Tj ET "
    return Document(raw_pdf(text + rules))


@pytest.mark.parametrize("rules, told", [
    (b"150 90 1 30 re f 230 90 1 30 re f", True),           # thin boxes, as browsers and Word draw
    (b"0.5 w 150 90 m 150 120 l S 230 90 m 230 120 l S", True),
    (b"150 90 1 30 re f 330 90 1 30 re f", False),          # far enough away
    (b"150 90 100 0.8 re f", False),                        # a rule under the text, not beside it
    (b"230 130 1 30 re f", False),                          # beside another row
    (b"195 100 1.2 9 re f", False)])                        # part of the text, as a drawn letter is
def test_text_that_crosses_the_border_of_its_cell_is_told(rules, told):
    d = cell(rules)
    pt = d.page_text(0)
    i = next(ln.index for ln in pt.lines if "1,250" in ln.text)
    assert not flow.crosses(d, pt, pt.lines[i], i)
    _, short = d.preview_text(0, i, "1,300.00")
    _, long = d.preview_text(0, i, "987,654,321.00")
    assert not flow.crosses(d, pt, short.line, i) and flow.crosses(d, pt, long.line, i) is told
    _, long = d.preview_text(0, i, "987,654,321.00", "right")
    assert flow.crosses(d, pt, long.line, i) is (b"150 90 1 30" in rules or b"150 90 m" in rules)


@pytest.mark.parametrize("space", [3, 13, 17, 28])
def test_words_move_down_past_a_doubled_space(space):
    data = paragraphs()
    first = b"(The committee met on Tuesday to review the) Tj"
    row = "The committee met on Tuesday to review the"
    assert data.count(first) == 1
    left = 40 + sum(width_of(c) for c in row[:space])
    # The same space once more, by itself: nothing to see, but some programs write it.
    more = b" ET BT /F1 12 Tf 1 0 0 1 %.3f 260 Tm ( ) Tj ET BT /F1 12 Tf 14 TL 40 260 Td " % left
    with pikepdf.open(io.BytesIO(data)) as pdf:
        page = pdf.pages[0]
        old = page.Contents.read_bytes()
        page.Contents.write(old.replace(first, first + more, 1))
        out = io.BytesIO()
        pdf.save(out)
    doc = Document(out.getvalue())
    assert any(c.copies for c in doc.page_text(0).lines[0].chars)
    words = " ".join(texts(doc)[:4]).split()
    add_words(doc, False)
    now = " ".join(texts(doc)[:4]).split()
    assert now == " ".join(words).replace("on Tuesday", "on Tuesday and Friday").split()
    assert compare(doc.base, doc.data, doc.state.touched).clean


def test_rows_with_a_line_between_them_are_no_paragraph():
    """Words that do not fit into a cell must not be offered to the row below."""
    from conftest import table

    from samesamepdf import flow
    rows = (("Paper of the best kind", "10", "4.50"), ("Paper of the usual kind", "2", "1"),
            ("Pens", "1", "39.00"))
    for step in (13, 20):
        lines = Document(table(rows=rows, step=step)).page_text(0).lines
        index = next(ln.index for ln in lines if "best" in ln.text)
        assert flow.paragraph(lines, index)[0] == [index]
        lines = Document(table("ends", rows=rows, step=step)).page_text(0).lines
        assert len(flow.paragraph(lines, index)[0]) < 3


BLUE, GREY = "0.85 0.92 1 rg", "0.9 g"


def shaded(boxes, texts=("One", "Two", "Threes", "Four"), step=20) -> Document:
    """Lines of text on coloured boxes, given as (colour, left, bottom, right, top)."""
    ops = [f"{fill} {a} {b} {c - a} {d - b} re f" for fill, a, b, c, d in boxes]
    ops += ["0 g BT /F1 12 Tf 50 240 Td", *(f"({t}) Tj 0 {-step} Td" for t in texts), "ET"]
    return Document(raw_pdf("\n".join(ops).encode()))


def rows_of(fills, height=20):
    """A box around each line, or none where there is no colour."""
    return [(f, 40, 234 - height * k, 240, 234 - height * (k - 1)) for k, f in enumerate(fills) if f]


@pytest.mark.parametrize("fills", [
    (BLUE, "", BLUE, ""), ("", BLUE, "", BLUE), (BLUE, GREY, BLUE, GREY), (BLUE, "1 g", BLUE, "1 g")])
def test_rows_of_different_colours_are_no_paragraph(fills):
    doc = shaded(rows_of(fills))
    lines = doc.page_text(0).lines
    assert [paragraph(lines, k)[0] for k in range(4)] == [[0], [1], [2], [3]]
    for k in range(4):
        result = doc.edit_text(0, k, lines[k].text + " and some more")
        assert not overflows(lines, result.line, k)
        doc.undo()


@pytest.mark.parametrize("boxes", [
    rows_of([BLUE] * 4),                                    # one behind each line, as Word shades
    rows_of(["1 g"] * 4),                                   # nobody sees white on white
    [(BLUE, 40, 160, 240, 254)],                            # one behind all of them
    [("1 1 0 rg", 50, 236, 71, 250)],                       # a marker pen over the first words
    [("1 1 0 rg", 50, 216, 71, 230), ("1 1 0 rg", 50, 196, 88, 210)],
])
def test_a_paragraph_on_a_coloured_ground_stays_one(boxes):
    plain, doc = shaded([]), shaded(boxes)
    for k in range(4):
        assert paragraph(doc.page_text(0).lines, k) == paragraph(plain.page_text(0).lines, k)
    assert len(paragraph(plain.page_text(0).lines, 2)[0]) == 2      # “Threes” and “Four”


def test_replacing_does_not_push_words_into_the_next_coloured_row():
    doc = shaded(rows_of((BLUE, "", BLUE, "")))
    doc.replace_all("Threes", "Threes and more", True)
    assert texts(doc) == ["One", "Two", "Threes and more", "Four"]
