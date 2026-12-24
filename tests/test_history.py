"""Undo, taking back and unsaved changes: what was not touched stays as the user left it."""
import io

import pikepdf
import pytest
from conftest import embedded, photo, raw_pdf, standard, table
from test_objects import clean, near, spot, things

from samesamepdf import pictures, recovery
from samesamepdf.arrange import key_of
from samesamepdf.document import Document
from samesamepdf.edit import EditError


def lines(doc):
    return [ln.text.strip() for ln in doc.page_text(0).lines if ln.text.strip()]


def edit(doc, old, new, nth=0):
    ln = [ln for ln in doc.page_text(0).lines if old in ln.text][nth]
    doc.edit_text(0, ln.index, new)


def at(doc, words):
    return [round(ln.base) for ln in doc.page_text(0).lines if ln.text.strip() == words]


def rules(doc):
    return sorted((round(i.box[1]) for i in things(doc, "line")), reverse=True)


def test_typing_the_first_text_again_leaves_the_copied_row_alone():
    doc = Document(table())
    edit(doc, "12.90", "13.50")
    doc.arrange("add_row", 0, line=spot(doc, "Pens"))
    edit(doc, "13.50", "12.90")
    assert lines(doc).count("12.90") == lines(doc).count("13.50") == 1
    assert at(doc, "12.90")[0] > at(doc, "13.50")[0]
    clean(doc)
    doc.undo()
    assert lines(doc).count("13.50") == 2


def test_a_change_from_before_a_row_can_be_taken_back():
    doc = Document(table())
    edit(doc, "Text below", "Words below")
    doc.arrange("add_row", 0, line=spot(doc, "Pens"))
    edit(doc, "Pens", "Ink", 1)
    doc.take_back([doc.steps[0]])
    now = lines(doc)
    assert "Text below" in now and "Words below" not in now and now.count("Pens") == now.count("Ink") == 1
    assert now.index("Ink") > now.index("Pens")
    clean(doc)


def test_typed_text_never_lands_in_another_row():
    doc = Document(table())
    doc.arrange("add_row", 0, line=spot(doc, "Pens"))
    doc.arrange("add_row", 0, line=spot(doc, "Pens"))
    edit(doc, "Pens", "Ink", 2)
    before = lines(doc)
    try:
        doc.take_back([doc.steps[0]])
    except EditError:
        assert lines(doc) == before         # it says that a later change builds on this one
    else:
        assert "Ink" not in lines(doc) or at(doc, "Ink")[0] < at(doc, "Pens")[-1]


FIVE = (("Item", "Qty", "Price"), *((t + str(k), str(k), f"{k}.00") for k, t in enumerate("ABCDE", 1)))


def test_a_deleted_line_stays_the_one_that_was_deleted():
    doc = Document(table(rows=FIVE))
    first = rules(doc)
    doc.arrange("add_row", 0, line=spot(doc, "A1"))
    low = at(doc, "C3")[0]
    gone = max((i for i in things(doc, "line") if i.box[1] < low), key=lambda i: i.box[1])
    doc.arrange("remove", 0, keys=[key_of(gone)], lines=[])
    before = rules(doc)
    try:
        doc.take_back([doc.steps[0]])
    except EditError:
        assert rules(doc) == before
        return
    under = max(y for y in first if y < at(doc, "C3")[0])
    assert rules(doc) == [y for y in first if y != under]


def test_undo_after_unsaved_changes_came_back_is_not_what_is_on_disk(tmp_path):
    f = tmp_path / "e.pdf"
    f.write_bytes(standard())
    doc = Document.open(f)
    edit(doc, "98.10", "98.20")
    doc.save()
    edit(doc, "Left cell", "Left call")
    recovery.write(tmp_path / "n.json", doc, doc.state)
    back = recovery.restore(recovery.read(tmp_path / "n.json"))
    assert back.modified and "Left call" in lines(back)
    back.undo()
    on_disk = lines(Document.open(f))
    assert back.modified == (lines(back) != on_disk)
    while back.undo_stack:
        back.undo()
        assert back.modified == (lines(back) != on_disk)


def test_a_refused_change_keeps_what_can_be_done_again():
    doc = Document(embedded())
    edit(doc, "", "Embedded sample 2042")
    doc.undo()
    with pytest.raises(EditError):
        edit(doc, "", "Quite long text " * 9)
    assert len(doc.redo_stack) == 1 and not doc.modified
    doc.redo()
    assert "Embedded sample 2042" in lines(doc)


@pytest.mark.parametrize("what", ["add_row", "remove_row"])
def test_a_picture_keeps_its_frame_when_rows_come_and_go(what):
    words = b"".join(b"BT /F1 10 Tf 50 %d Td (%s item of the list) Tj ET\n" % (275 - 14 * k, t)
                     for k, t in enumerate((b"One", b"Two", b"Three")))
    doc = Document(below(words))
    old = things(doc, "picture")[0].box
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]), picture=pictures.load(photo(60, 60)))
    doc.arrange(what, 0, line=spot(doc, "Two"))
    moved = things(doc, "picture")[0].box
    assert (moved[1] < things(Document(doc.base), "picture")[0].box[1]) == (what == "add_row")
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]), picture=pictures.load(photo(120, 60)))
    new = things(doc, "picture")[0].box
    assert near((new[2] - new[0], new[3] - new[1]), (old[2] - old[0], old[3] - old[1]), 0.5)
    clean(doc)


def below(words):
    """A page with these words and a picture under them."""
    with pikepdf.open(io.BytesIO(raw_pdf(words + b"q 120 0 0 60 50 150 cm /Im1 Do Q"))) as pdf:
        img = pdf.make_stream(photo(120, 60), Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image,
                              Width=120, Height=60, BitsPerComponent=8, ColorSpace=pikepdf.Name.DeviceRGB,
                              Filter=pikepdf.Name.DCTDecode)
        pdf.pages[0].Resources.XObject = pikepdf.Dictionary(Im1=img)
        out = io.BytesIO()
        pdf.save(out)
    return out.getvalue()
