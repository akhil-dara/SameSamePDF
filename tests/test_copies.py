"""Text that a page draws more than once at the same place, to look bold or to have a shadow."""
import pytest
from conftest import raw_pdf
from test_follow import place, wide

from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.verify import compare

ROW = "Total due by Friday"
TWICE = {
    "shifted": b"BT /F1 12 Tf 40 200 Td (%s) Tj 0.4 0 Td (%s) Tj ET",
    "three times": b"BT /F1 12 Tf 40 200 Td (%s) Tj .3 0 Td (%s) Tj .3 0 Td (%s) Tj ET",
    "shadow": b"BT 0.7 g /F1 12 Tf 41 199 Td (%s) Tj 1 0 0 rg -1 1 Td (%s) Tj ET",
    "own objects": b"BT /F1 12 Tf 40 200 Td (%s) Tj ET BT /F1 12 Tf 40.3 200 Td (%s) Tj ET",
    "outlined": b"BT /F1 12 Tf 40 200 Td (%s) Tj 0 0 Td 1 Tr (%s) Tj 0 Tr ET",
}


def lettered() -> bytes:
    """Every letter drawn twice before the next one."""
    out, x = b"BT /F1 12 Tf ", 40.0
    for ch in ROW:
        for dx in (0, 0.4):
            out += b"1 0 0 1 %.3f 200 Tm (%s) Tj " % (x + dx, ch.encode())
        x += wide(ch)
    return raw_pdf(out + b"ET")


def in_one_operator() -> bytes:
    parts = b""
    for ch in ROW:
        back = wide(ch) / 12 * 1000 - 30
        parts += b"(%s) %.3f (%s) 30 " % (ch.encode(), back, ch.encode())
    return raw_pdf(b"BT /F1 12 Tf 40 200 Td [" + parts + b"] TJ ET")


def make(kind) -> bytes:
    if kind == "letters":
        return lettered()
    if kind == "one operator":
        return in_one_operator()
    row = TWICE[kind]
    return raw_pdf(row % ((ROW.encode(),) * row.count(b"%s")))


def shifts(line):
    """How far each copy lies from its letter."""
    return [{(round(c.copies[n].x0 - c.x0, 2), round(c.copies[n].op.base - c.op.base, 2))
             for c in line.chars if c.op and c.text.strip()} for n in range(len(line.chars[0].copies))]


@pytest.mark.parametrize("kind", [*TWICE, "letters", "one operator"])
@pytest.mark.parametrize("new", ["Total due by Monday noon", "Sum due by Friday", "Total by Friday",
                                 "Total due by Friday!"])
def test_all_copies_change_together(kind, new):
    doc = Document(make(kind))
    line, = doc.page_text(0).lines
    assert line.text == ROW
    before = shifts(line)
    assert len(before) == (2 if kind == "three times" else 1)
    assert all(len(s) == 1 for s in before)
    doc.edit_text(0, 0, new)
    line, = doc.page_text(0).lines
    assert line.text == new and shifts(line) == before
    rep = compare(doc.base, doc.data, doc.state.touched)
    assert rep.clean and rep.same_keys and not rep.objects_added
    doc.undo()
    assert doc.data == doc.base


def test_a_shadow_keeps_its_color():
    doc = Document(make("shadow"))
    doc.edit_text(0, 0, "Total due by Monday")
    line, = doc.page_text(0).lines
    assert {c.op.fill for c in line.chars} == {b"1 0 0 rg"}       # what lies on top
    assert {c.copies[0].op.fill for c in line.chars} == {b"0.7 g"}


def test_a_doubled_word_moves_with_a_line_that_is_drawn_once():
    row = b"BT /F1 12 Tf 40 200 Td (Pay the ) Tj %.3f 0 Td (full) Tj 0.4 0 Td (full) Tj %.3f 0 Td ( sum) Tj ET"
    doc = Document(raw_pdf(row % (wide("Pay the "), wide("full") - 0.4)))
    line, = doc.page_text(0).lines
    assert line.text == "Pay the full sum"
    doc.edit_text(0, 0, "Pay us the full sum")
    line, = doc.page_text(0).lines
    assert line.text == "Pay us the full sum"
    assert [c.text for c in line.chars if c.copies] == list("full")
    assert {round(c.copies[0].x0 - c.x0, 2) for c in line.chars if c.copies} == {-0.4}
    doc.edit_text(0, 0, "Pay us the whole sum")
    line, = doc.page_text(0).lines
    assert [c.text for c in line.chars if c.copies] == list("whole")
    assert place(doc, "whole")[0] == pytest.approx(40 + wide("Pay us the ") + 0.4, abs=0.05)


def test_double_letters_are_not_copies():
    doc = Document(raw_pdf(b"BT /F1 12 Tf 40 200 Td (all ill fall... iiii) Tj 0 -20 Td "
                           b"-0.5 Tc (all ill fall... iiii) Tj ET"))
    for line in doc.page_text(0).lines:
        assert line.text == "all ill fall... iiii" and not any(c.copies for c in line.chars)


def test_a_letter_under_a_longer_word_is_not_a_copy():
    doc = Document(raw_pdf(b"BT /F1 12 Tf 40 200 Td (T) Tj 0 0 Td (Total) Tj ET"))
    assert not any(c.copies for ln in doc.page_text(0).lines for c in ln.chars)


def test_doubled_text_is_found_once():
    doc = Document(make("shifted"))
    assert len(doc.find_on(0, "due by")) == 1
    doc.replace_all("Friday", "Monday")
    assert doc.page_text(0).lines[0].text == "Total due by Monday"


def test_doubled_words_are_not_moved_to_another_line(monkeypatch):
    from samesamepdf import flow
    row = b"BT /F1 12 Tf 14 TL 40 200 Td (one two) Tj 0.4 0 Td (one two) Tj -0.4 0 Td T* (three) Tj ET"
    doc = Document(raw_pdf(row))
    monkeypatch.setattr(flow, "paragraph", lambda lines, i: ([0, 1], 40 + wide("one more two")))
    with pytest.raises(EditError, match="drawn twice"):
        doc.edit_flow(0, 0, "one more big two")
    assert doc.data == doc.base


def test_doubled_text_becomes_bold_in_every_copy():
    row = b"BT /F2 12 Tf 40 220 Td (abcdefghijklmnopqrstuvwxyz) Tj /F1 12 Tf 0 -20 Td (one two) Tj 0.4 0 Td (one two) Tj ET"
    doc = Document(raw_pdf(row))
    line = next(ln for ln in doc.page_text(0).lines if ln.text == "one two")
    doc.style_text(0, line.index, 4, 7, bold=True)
    line = next(ln for ln in doc.page_text(0).lines if ln.text == "one two")
    fonts = [(c.op.font.name, c.copies[0].op.font.name) for c in line.chars if c.text.strip()]
    assert fonts == [("Helvetica",) * 2] * 3 + [("Helvetica-Bold",) * 2] * 3


OUTLINED = (b"16 w 1 J BT /F1 40 Tf 1 Tr 40 200 Td (HALLO) Tj ET "
            b"0 100 m 5 100 l S BT 0 Tr 0.5 0 0 rg /F1 40 Tf 40 200 Td (HALLO) Tj ET")


@pytest.mark.parametrize("row", [
    OUTLINED, OUTLINED.replace(b"16 w", b"/Wide gs"),
    b"16 w 0 0 m 9 9 l S " + OUTLINED[5:],
    b"q 2 0 0 2 0 0 cm " + OUTLINED.replace(b"16 w", b"8 w").replace(b"/F1 40", b"/F1 20")
    .replace(b"40 200", b"20 100") + b" Q",
    b"BT 16 w 1 Tr /F1 40 Tf 40 200 Td (HALLO) Tj ET"])
def test_the_outline_of_letters_counts_as_part_of_them(row):
    """Otherwise the check reports the edge of the old outline as a change somewhere else."""
    import re
    raw = raw_pdf(row)
    if b"/Wide" in row:
        raw = re.sub(rb"/Font ?<<", b"/ExtGState<</Wide<</LW 16>>>>/Font<<", raw, count=1)
    doc = Document(raw)
    line, = doc.page_text(0).lines
    layers = [line.main, *(c.op for c in line.chars[0].copies)]
    assert max(op.outline for op in layers) == pytest.approx(16)
    doc.edit_text(0, 0, "HAL")
    assert compare(doc.base, doc.data, doc.state.touched).clean


def test_a_filled_letter_has_no_outline():
    doc = Document(raw_pdf(b"16 w BT /F1 40 Tf 40 200 Td (HALLO) Tj ET"))
    assert doc.page_text(0).lines[0].main.outline == 0


def test_the_area_of_a_line_covers_its_shadow_and_outline():
    from samesamepdf.edit import changed_area
    doc = Document(raw_pdf(b"8 w BT 1 Tr 0.7 g /F1 60 Tf 46 194 Td (Wide) Tj "
                           b"0 Tr 0 g -6 6 Td (Wide) Tj ET"))
    line, = doc.page_text(0).lines
    assert line.text == "Wide" and line.chars[0].copies
    top, below = changed_area(line)
    assert top == pytest.approx(line.bbox)
    assert below == pytest.approx((top[0] + 6 - 8, top[1] - 6 - 8, top[2] + 6 + 8, top[3] - 6 + 8))


def with_a_stray_space(row: str, k: int, x=40, y=200) -> bytes:
    """A row whose space k is drawn once more by itself, as some programs do between two pieces."""
    left = x + sum(wide(c) for c in row[:k])
    return b"1 0 0 1 %.3f %d Tm ( ) Tj 1 0 0 1 %d %d Tm (%s) Tj " % (left, y, x, y, row.encode())


@pytest.mark.parametrize("new", ["Total sum due by Friday", "Totals due by Friday",
                                 "Total due by Friday!", "Totaldue by Friday"])
def test_text_beside_a_doubled_space_is_drawn_once(new):
    doc = Document(raw_pdf(b"BT /F1 12 Tf " + with_a_stray_space(ROW, 5) + b"ET"))
    line, = doc.page_text(0).lines
    assert line.text == ROW and line.chars[5].copies
    doc.edit_text(0, 0, new)
    line, = doc.page_text(0).lines
    assert line.text == new and not any(c.copies for c in line.chars if c.text.strip())
    assert compare(doc.base, doc.data, doc.state.touched).clean
