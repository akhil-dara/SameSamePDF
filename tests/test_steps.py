"""The list of changes, and taking single ones back."""
import pytest
from conftest import paragraphs, standard, with_xmp

from samesamepdf import metadata as M
from samesamepdf.document import Document
from samesamepdf.edit import EditError


def line(doc, text, page=0):
    return next(x for x in doc.page_text(page).lines if text in x.text)


def edit(doc, old, new, page=0):
    x = line(doc, old, page)
    return doc.edit_text(page, x.index, x.text.replace(old, new, 1))


def field(doc, key):
    return next(r for r in M.rows(M.read(doc)) if r.key == key)


def test_each_change_is_listed_with_its_text():
    doc = Document(with_xmp(standard()))
    edit(doc, "March", "April")
    edit(doc, "Second", "Next", 1)
    M.set_field(doc, field(doc, "Title"), "New title")
    assert [(s.kind, s.page) for s in doc.steps] == [("text", 0), ("text", 1), ("metadata", None)]
    assert "March" in doc.steps[0].before and "April" in doc.steps[0].after
    assert doc.steps[2].after == "New title"
    doc.undo()
    assert len(doc.steps) == 2


def test_one_change_can_be_taken_back_without_the_others():
    doc = Document(with_xmp(standard()))
    edit(doc, "March", "April")
    edit(doc, "Second", "Next", 1)
    M.set_field(doc, field(doc, "Title"), "New title")
    before = doc.data
    doc.take_back([doc.steps[0]])
    assert line(doc, "March") and line(doc, "Next", 1)
    assert field(doc, "Title").info == "New title"
    only = Document(doc.base)
    edit(only, "Second", "Next", 1)
    M.set_field(only, field(only, "Title"), "New title")
    assert doc.data == only.data
    doc.undo()
    assert doc.data == before and len(doc.steps) == 3


def test_taking_everything_back_gives_the_original_bytes():
    doc = Document(standard())
    edit(doc, "March", "April")
    edit(doc, "April", "May")
    doc.take_back(doc.steps)
    assert doc.output("same") == doc.base and not doc.steps


def test_typing_the_first_text_again_gives_the_original_bytes():
    doc = Document(standard())
    edit(doc, "March", "Apr")
    edit(doc, "Second", "Next", 1)
    edit(doc, "Apr", "March")
    assert len(doc.steps) == 1
    doc.take_back(doc.steps)
    edit(doc, "March", "Apr")
    edit(doc, "Apr", "March")
    assert doc.output("same") == doc.base


def test_a_change_that_others_build_on_stays():
    doc = Document(standard())
    edit(doc, "March", "April")
    edit(doc, "April", "May")
    state = doc.state
    with pytest.raises(EditError, match="later change"):
        doc.take_back([doc.steps[0]])
    assert doc.state is state and line(doc, "May")


def test_moved_words_are_one_change():
    doc = Document(paragraphs())
    x = doc.page_text(0).lines[0]
    first = [ln.text for ln in doc.page_text(0).lines]
    doc.edit_flow(0, x.index, x.text.replace("on Tuesday", "on Tuesday and Friday"))
    assert len(doc.steps) == 1
    doc.take_back(doc.steps)
    assert [ln.text for ln in doc.page_text(0).lines] == first
    assert doc.output("same") == doc.base


def test_undo_works_after_saving(tmp_path):
    doc = Document(standard())
    edit(doc, "March", "April")
    path = doc.save(tmp_path / "a.pdf")
    assert not doc.modified and doc.undo_stack
    doc.undo()
    assert doc.modified and line(doc, "March")
    doc.save(path)
    assert path.read_bytes() == doc.base


def test_text_may_not_leave_the_page():
    doc = Document(standard())
    state = doc.state
    with pytest.raises(EditError, match="cut off"):
        edit(doc, "March", "March " * 20)
    assert doc.state is state
    x = line(doc, "March")
    assert doc.preview_text(0, x.index, x.text + " more" * 20)[1].off_page
    assert not doc.preview_text(0, x.index, x.text + " more")[1].off_page


def test_a_file_with_everything_taken_back_is_not_changed():
    doc = Document(standard())
    for old, new in (("March", "April"), ("Left cell", "Left box")):
        ln = line(doc, old)
        doc.edit_text(0, ln.index, ln.text.replace(old, new))
    doc.take_back(doc.steps[:1])
    assert doc.modified
    doc.take_back(doc.steps)
    assert not doc.modified and doc.data == doc.base
    doc.undo()
    assert doc.modified
