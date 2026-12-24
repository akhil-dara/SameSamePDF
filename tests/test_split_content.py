"""Pages whose content is stored in parts, where a part can end in the middle of an instruction."""
import io

import pikepdf
import pytest
from conftest import paragraphs, raw_pdf

from samesamepdf import render
from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.rawpdf import next_token
from samesamepdf.verify import compare

PAGE = (b"q 1 0 0 1 0 0 cm 0.2 g BT /F1 12 Tf 40 200 Td [(First ) -20 (row)] TJ 0 -20 Td "
        b"(Second row) Tj 1 0 0 1 40 160 Tm [(Third row)] TJ ET Q 40 157 50 1 re f "
        b"BT /F2 12 Tf 40 120 Td (Last row) Tj ET")
ROWS = ["First row", "Second row", "Third row", "Last row"]


def split(content: bytes, *cuts, pages=1, other=None) -> bytes:
    """A file with its content cut into parts. other: which parts the second page has."""
    with pikepdf.open(io.BytesIO(raw_pdf(content))) as pdf:
        ends = [0, *cuts, len(content)]
        parts = [pdf.make_indirect(pikepdf.Stream(pdf, content[a:b]))
                 for a, b in zip(ends, ends[1:])]
        pdf.pages[0].Contents = pikepdf.Array(parts)
        if other is not None:
            pdf.pages.append(pdf.pages[0])
            pdf.pages[1].Contents = pikepdf.Array([parts[i] for i in other])
        out = io.BytesIO()
        pdf.save(out)
        return out.getvalue()


def between(content: bytes) -> list[int]:
    """Every place where two words of the content meet."""
    out, pos = [], 0
    while tok := next_token(content, pos):
        out.append(pos := tok[2])
    return out[:-1]


def rows(doc, page=0):
    return [(ln.text, tuple(round(v, 2) for v in ln.bbox)) for ln in doc.page_text(page).lines]


def look(data):
    return render.image(render.open_pdf(data)[0], 2).tobytes()


@pytest.mark.parametrize("cut", between(PAGE))
def test_a_page_reads_and_changes_the_same_wherever_it_is_cut(cut):
    whole, doc = Document(raw_pdf(PAGE)), Document(split(PAGE, cut))
    assert rows(doc) == rows(whole) and [t for t, _ in rows(doc)] == ROWS
    for k, row in enumerate(ROWS):
        for d in (whole, doc):
            d.edit_text(0, k, row.replace("row", "line, longer"))
        assert rows(doc) == rows(whole)
        assert look(doc.data) == look(whole.data)
        rep = compare(doc.base, doc.data, doc.state.touched)
        assert rep.clean and not rep.objects_added and rep.same_keys
        for d in (whole, doc):
            d.undo()
        assert doc.data == doc.base


def test_only_the_parts_that_hold_the_text_change():
    cut = PAGE.index(b"] TJ ET") + 1            # the words are in one part, TJ in the next
    doc = Document(split(PAGE, cut))
    first, second = (s.objgen[0] for s in doc.pdf.pages[0].Contents)
    for k, parts in ((0, {first}), (1, {first}), (2, {first, second}), (3, {second})):
        old = {n: doc.stream_data(n) for n in (first, second)}
        doc.edit_text(0, k, ROWS[k] + "s")
        changed = {n for n in old if doc.stream_data(n) != old[n]}
        assert changed == parts, ROWS[k]
        if k == 2:                              # and nothing of the old words is left behind
            assert b"Third row)" not in doc.stream_data(first) + doc.stream_data(second)
        doc.undo()


def test_changes_add_up_in_a_page_cut_everywhere():
    doc = Document(split(PAGE, *between(PAGE)))
    whole = Document(raw_pdf(PAGE))
    for d in (whole, doc):
        for k, row in enumerate(ROWS):
            d.edit_text(0, k, "My " + row.lower())
        d.edit_text(0, 1, "My second row again")
    assert rows(doc) == rows(whole) and look(doc.data) == look(whole.data)
    assert compare(doc.base, doc.data, doc.state.touched).clean
    doc.take_back([s for s in doc.steps if s.after == "My third row"])
    whole.take_back([s for s in whole.steps if s.after == "My third row"])
    assert rows(doc) == rows(whole)


@pytest.mark.parametrize("justify", [False, True])
def test_words_move_down_through_a_cut(justify):
    with pikepdf.open(io.BytesIO(paragraphs(justify))) as pdf:
        content = pdf.pages[0].Contents.read_bytes()
    cut = content.index(b"the spending") + len(b"the spending plan should be published before)")
    whole, doc = Document(raw_pdf(content)), Document(split(content, cut))
    for d in (whole, doc):
        line = d.page_text(0).lines[0]
        d.edit_flow(0, 0, line.text.replace("on Tuesday", "on Tuesday and Friday"))
    assert rows(doc) == rows(whole) and look(doc.data) == look(whole.data)
    assert compare(doc.base, doc.data, doc.state.touched).clean


def test_a_part_that_another_page_continues_differently_stays_as_it_is():
    cut = PAGE.index(b"] TJ ET") + 1
    data = split(PAGE, cut, other=[0])          # the second page has the first part only
    doc = Document(data)
    with pytest.raises(EditError, match="another page"):
        doc.edit_text(0, 2, "Third row, changed")
    assert doc.data == doc.base
    doc.edit_text(0, 0, "First row, changed")   # nothing of what is shared by halves
    assert rows(doc)[0][0] == rows(doc, 1)[0][0] == "First row, changed"


# Lines that consist of several instructions, placed in each of the ways that there are.
MIXED = (b"0.2 g BT /F1 12 Tf 40 250 Td (Tax ) Tj /F2 12 Tf (form ) Tj /F1 12 Tf (words) Tj 0 -20 Td "
         b"[(Second ) -30 (row)] TJ ( here) Tj 1 0 0 1 40 200 Tm (Third) Tj 14 TL T* (Fourth) Tj 0 -25 TD "
         b"(Fifth) Tj ( row) Tj 60 0 Td (beside) Tj -60 -20 Td (Last) Tj ET 40 120 90 1 re f")
CUTS = between(MIXED)


def both(*cuts):
    return Document(raw_pdf(MIXED)), Document(split(MIXED, *cuts))


def place(doc, text):
    line = next(ln for ln in doc.page_text(0).lines if text in ln.text)
    return doc._place(0, line.index), line.text


@pytest.mark.parametrize("cut", CUTS)
def test_typing_reaches_over_a_cut_in_a_line(cut):
    whole, doc = both(cut)
    for old, new in (("form", "and other form"), ("Tax", "T"), ("Second", "My second"),
                     ("here", "there"), ("Fifth", "Fif"), ("Last", "Latest")):
        for d in (whole, doc):
            line = next(ln for ln in d.page_text(0).lines if old in ln.text)
            d.edit_text(0, line.index, line.text.replace(old, new))
        assert rows(doc) == rows(whole), new
        assert look(doc.data) == look(whole.data)
        assert compare(doc.base, doc.data, doc.state.touched).clean


@pytest.mark.parametrize("what, cut", [*(("move", c) for c in CUTS), *(("copy", c) for c in CUTS[::4]),
                                       *(("remove", c) for c in CUTS[2::4])])
def test_text_is_arranged_the_same_wherever_the_page_is_cut(what, cut):
    whole, doc = both(cut)
    far = {} if what == "remove" else {"dx": 150, "dy": -30}
    for text in ("form", "Second", "Third", "Fourth", "Fifth", "Last"):
        for d in (whole, doc):
            d.arrange(what, 0, keys=[], lines=[place(d, text)], **far)
        assert sorted(rows(doc)) == sorted(rows(whole)), text
        assert look(doc.data) == look(whole.data)
        rep = compare(doc.base, doc.data, doc.state.touched)
        assert rep.clean and not rep.problems
        for d in (whole, doc):
            d.undo()
        assert doc.data == doc.base


def test_text_is_arranged_in_a_page_cut_everywhere():
    whole, doc = both(*CUTS)
    for text, far in (("Second", (150, 5)), ("Fourth", (0, -60)), ("form", (100, 20)), ("Second", (-9, -9)),
                      ("beside", (30, 60)), ("Third", (200, -100))):
        for d in (whole, doc):
            d.arrange("move", 0, keys=[], lines=[place(d, text)], dx=far[0], dy=far[1])
        assert sorted(rows(doc)) == sorted(rows(whole))
        assert look(doc.data) == look(whole.data)
        assert compare(doc.base, doc.data, doc.state.touched).clean


def test_a_line_can_be_moved_although_its_text_begins_in_the_next_part():
    """Its place is set in one part, and the words follow in the next, also over an empty one."""
    content = b"BT /F1 12 Tf 40 250 Td (Above) Tj 0 -20 Td  0 g  (Words) Tj ( behind) Tj 0 -20 Td (Below) Tj ET"
    a = content.index(b"  0 g") + 1
    for cuts in ((a,), (a, a + 5), (a + 5,), (content.index(b" ( beh"),)):
        doc = Document(split(content, *cuts))
        for text in ("Above", "Words", "Below"):
            before = dict(rows(doc))
            doc.arrange("move", 0, keys=[], lines=[place(doc, text)], dx=30, dy=-70)
            for t, box in rows(doc):
                far = (30, -70, 30, -70) if text in t else (0, 0, 0, 0)
                assert box == pytest.approx([v + w for v, w in zip(before[t], far)], abs=0.02), (cuts, text)
            assert compare(doc.base, doc.data, doc.state.touched).clean
            doc.undo()


@pytest.mark.parametrize("other", [[0], [1]])
def test_a_line_that_another_page_shows_only_half_of_is_not_torn_apart(other):
    cut = MIXED.index(b" /F1 12 Tf (words)") + 1
    doc = Document(split(MIXED, cut, other=other))
    with pytest.raises(EditError, match="Page 2 draws a part of this"):
        doc.edit_text(0, 0, "Tax forms word")
    assert doc.data == doc.base
    for k, new in ((0, "Tax and other form words"), (1, "Second row there")):
        doc.edit_text(0, k, new)                    # that changes one part only
        assert rows(doc)[k][0] == new and not compare(doc.base, doc.data, doc.state.touched).outside


def test_a_column_behind_a_cut_keeps_its_place():
    content = b"BT /F1 12 Tf 40 250 Td (Left) Tj [-9000 (Right) -300 (side)] TJ 0 -20 Td (Below) Tj ET"
    whole = Document(raw_pdf(content))
    assert [t for t, _ in rows(whole)] == ["Left", "Right side", "Below"]
    for new in ("Left hand", "Le"):
        whole.edit_text(0, 0, new)
        for cut in between(content):
            doc = Document(split(content, cut))
            doc.edit_text(0, 0, new)
            assert rows(doc) == rows(whole), cut
            assert compare(doc.base, doc.data, doc.state.touched).clean
        whole.undo()
