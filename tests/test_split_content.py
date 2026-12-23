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
