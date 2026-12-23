"""Unsaved changes that are kept in case the program or the computer stops."""
import io
import json
import time

import pikepdf
import pytest
from conftest import paragraphs, standard, with_xmp

from samesamepdf import metadata as M
from samesamepdf import recovery
from samesamepdf.document import Document


def again(doc, tmp_path):
    """The document as another session finds it."""
    file = tmp_path / "note.json"
    recovery.write(file, doc, doc.state)
    note = recovery.read(file)
    assert note.path == doc.path and abs(note.when - time.time()) < 60
    return recovery.restore(note)


def opened(tmp_path, data, name="a.pdf"):
    (tmp_path / name).write_bytes(data)
    return Document.open(tmp_path / name)


def line(doc, text, page=0):
    return next(ln.index for ln in doc.page_text(page).lines if text in ln.text)


def told(doc):
    return [(s.kind, s.label, s.page, s.place, s.before, s.after, s.align) for s in doc.steps]


def test_every_kind_of_change_comes_back(tmp_path):
    other = Document(with_xmp(standard()))
    M.change(other, {"Title": "From elsewhere"}, {"dc:title": "From elsewhere",
                                                  "xmp:CreatorTool": "Another program"})
    doc = opened(tmp_path, with_xmp(standard()))
    doc.edit_text(0, line(doc, "March"), "Statement for June (page one)")
    M.change(doc, {"Author": "Zoë Ødegård", "ModDate": "D:20240102030405Z"}, {})
    wanted = other.metadata.xmp.properties()
    M.change(doc, {"Subject": "Copied"}, {k: wanted[k] for k in ("dc:title", "xmp:CreatorTool")},
             "Import metadata")
    back = again(doc, tmp_path)
    assert back.data == doc.data and told(back) == told(doc) and back.modified
    assert back.state.touched == doc.state.touched and back.state.dates_set
    # each change can still be taken back alone, as before
    for d in (doc, back):
        d.take_back([d.steps[1]])
    assert back.data == doc.data and back.metadata.info["Author"] == b"(Ann)"
    for d in (doc, back):
        d.take_back([d.steps[0]])
        assert line(d, "March") is not None
    assert back.data == doc.data
    back.undo(), back.undo(), back.undo()
    assert not back.modified and back.data == (tmp_path / "a.pdf").read_bytes()


def test_moved_words_and_matches_come_back(tmp_path):
    doc = opened(tmp_path, paragraphs())
    first = doc.page_text(0).lines[0]
    doc.edit_flow(0, 0, first.text.replace(" ", " really ", 1))
    a, b = (doc.page_text(0).lines[k].text.split() for k in (0, 1))
    split = next(h for h in doc.find_on(0, f"{a[-1]} {b[0]}") if h.next_line is not None)
    doc.replace_match(split, "one two")
    assert [s.label for s in doc.steps][-1] == "Text over two lines"
    back = again(doc, tmp_path)
    assert back.data == doc.data and told(back) == told(doc)
    for d in (doc, back):
        d.take_back([d.steps[-1]])
    assert back.data == doc.data


def test_changes_after_saving_come_back(tmp_path):
    """The file on the disk is not the one that the changes were made to any more."""
    doc = opened(tmp_path, standard())
    doc.edit_text(0, line(doc, "March"), "Statement for June (page one)")
    doc.save()
    doc.edit_text(0, line(doc, "June"), "Statement for July (page one)")
    back = again(doc, tmp_path)
    assert back.base == doc.base and back.data == doc.data and not back.changed_elsewhere()
    note = recovery.read(tmp_path / "note.json")
    assert note.original.exists()
    recovery.remove(note.file)
    assert not note.original.exists() and not note.file.exists()


def test_a_rebuilt_file_comes_back(tmp_path):
    data = standard()
    at = data.rindex(b"startxref")
    doc = opened(tmp_path, data[:at] + b"startxref\n12\n%%EOF")
    assert doc.repaired
    doc.edit_text(0, line(doc, "March"), "Statement for June (page one)")
    back = again(doc, tmp_path)
    assert back.repaired and back.data == doc.data


def test_changes_are_not_put_into_another_file(tmp_path):
    doc = opened(tmp_path, standard())
    doc.edit_text(0, line(doc, "March"), "Statement for June (page one)")
    recovery.write(tmp_path / "n.json", doc, doc.state)
    doc.path.write_bytes(with_xmp(standard()))
    with pytest.raises(recovery.Gone, match="a.pdf"):
        recovery.restore(recovery.read(tmp_path / "n.json"))
    doc.path.unlink()
    with pytest.raises(recovery.Gone):
        recovery.restore(recovery.read(tmp_path / "n.json"))


@pytest.mark.parametrize("text", [
    "", "{", "[]", "null", "{}", '{"format": 2}', '{"format": 1, "path": 3}', "\x00" * 50,
    '{"format": 1, "path": "a", "when": "x", "digest": "", "repaired": false, "seen": null}'])
def test_other_files_are_not_notes(tmp_path, text):
    (tmp_path / "n.json").write_text(text, encoding="utf8")
    assert recovery.read(tmp_path / "n.json") is None


def test_a_note_calls_nothing_but_the_known_steps(tmp_path):
    doc = opened(tmp_path, standard())
    doc.edit_text(0, line(doc, "March"), "Statement for June (page one)")
    file = tmp_path / "n.json"
    recovery.write(file, doc, doc.state)
    head, body = (json.loads(x) for x in file.read_text(encoding="utf8").splitlines())
    assert body["steps"][0][2]["again"][0] == "_type_again"
    for name in ("system", "__import__", "eval", "write_file"):
        body["steps"][0][2]["again"][0] = name
        file.write_text(json.dumps(head) + "\n" + json.dumps(body), encoding="utf8")
        with pytest.raises(KeyError):
            recovery.restore(recovery.read(file))


def test_the_restored_file_saves_like_the_first(tmp_path):
    doc = opened(tmp_path, standard())
    doc.edit_text(0, line(doc, "March"), "Statement for June (page one)")
    back = again(doc, tmp_path)
    back.save(tmp_path / "b.pdf")
    with pikepdf.open(io.BytesIO((tmp_path / "b.pdf").read_bytes())) as pdf:
        assert len(pdf.pages) == doc.page_count
    assert "June" in Document.open(tmp_path / "b.pdf").page_text(0).lines[0].text
