"""PDF version, text language and the tagged mark: stored in the file, so they can be changed."""
import io

import pikepdf
import pytest
from conftest import raw_pdf, standard

from samesamepdf import metadata as M
from samesamepdf import recovery
from samesamepdf.document import Document, ReadOnly

PAGE = b"BT /F1 12 Tf 20 20 Td (Hi) Tj ET"


def made(change=lambda pdf: None, **kw) -> bytes:
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        change(pdf)
        pdf.save(out, **kw)
    return out.getvalue()


def field(doc, label):
    return next(r for r in M.rows(M.read(doc)) if r.group == "File" and r.label == label)


def put(doc, label, text):
    return M.set_field(doc, field(doc, label), text)


def said(data) -> dict:
    return {r.label: r.info for r in M.rows(M.read_pdf(data)) if r.group == "File"}


def reopened(data):
    return pikepdf.open(io.BytesIO(data))


def test_they_are_listed_and_a_missing_language_is_not_made_up():
    doc = Document(made(force_version="1.4"))
    assert said(doc.base) == {"PDF version": "1.4", "Text language": None, "Tagged": None}
    assert [r.label for r in M.rows(M.read(doc), standard=False) if r.group == "File"] == ["PDF version"]


@pytest.mark.parametrize("streams", [False, True])
@pytest.mark.parametrize("new", ["1.3", "1.7", "2.0"])
def test_the_version_is_changed_where_it_is_stored(new, streams):
    mode = pikepdf.ObjectStreamMode.generate if streams else pikepdf.ObjectStreamMode.disable
    data = made(force_version="1.5", object_stream_mode=mode)
    doc = Document(data)
    assert put(doc, "PDF version", new)
    out = doc.output()
    assert out.startswith(b"%PDF-" + new.encode()) and said(out)["PDF version"] == new
    with reopened(out) as pdf:
        assert "/Version" not in pdf.Root           # nothing is added for it
    assert len(out) == len(data)
    assert doc.page_text(0).lines                   # and the file is still read as before


def test_a_version_in_the_catalog_is_changed_there():
    def newer(pdf):
        pdf.Root.Version = pikepdf.Name("/1.7")
    data = made(newer, force_version="1.4")
    doc = Document(data)
    assert field(doc, "PDF version").info == "1.7"
    put(doc, "PDF version", "1.6")
    with reopened(doc.output()) as pdf:
        assert (pdf.pdf_version, str(pdf.Root.Version)) == ("1.4", "/1.6")
    put(doc, "PDF version", "1.3")                  # below the first line, so that has to follow
    with reopened(doc.output()) as pdf:
        assert (pdf.pdf_version, str(pdf.Root.Version)) == ("1.3", "/1.3")


def test_an_added_revision_can_only_raise_the_version():
    data = made(force_version="1.4")
    doc = Document(data)
    put(doc, "PDF version", "1.7")
    out = doc.output("append")
    assert out.startswith(data) and said(out)["PDF version"] == "1.7"
    put(doc, "PDF version", "1.2")
    with pytest.raises(ReadOnly, match="lower"):
        doc.output("append")
    assert said(doc.output())["PDF version"] == "1.2"


def test_typing_the_old_version_leaves_the_file_as_it_was():
    doc = Document(made(force_version="1.4"))
    put(doc, "PDF version", "1.7")
    put(doc, "PDF version", "1.4")
    assert doc.output() == doc.base


def test_a_signed_file_says_so_before_the_save():
    def sign(pdf):
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=[pikepdf.Dictionary(
            T="S", FT=pikepdf.Name.Sig, V=pikepdf.Dictionary(Name="A"))])
    doc = Document(made(sign, force_version="1.4"))
    with pytest.raises(M.MetadataError, match="signed"):
        put(doc, "PDF version", "1.3")
    assert put(doc, "PDF version", "1.6") and said(doc.output("append"))["PDF version"] == "1.6"


def test_the_language_is_added_changed_and_removed():
    doc = Document(made())
    put(doc, "Text language", "en-IN")
    assert str(reopened(doc.output()).Root.Lang) == "en-IN"
    put(doc, "Text language", "hi")
    assert str(reopened(doc.output()).Root.Lang) == "hi"
    M.remove_field(doc, field(doc, "Text language"))
    assert "/Lang" not in reopened(doc.output()).Root


@pytest.mark.parametrize("label, text", [
    ("Text language", "English"), ("Text language", "en IN"), ("PDF version", "1.8"),
    ("PDF version", "new"), ("PDF version", ""), ("Tagged", "maybe")])
def test_what_makes_no_sense_is_refused(label, text):
    doc = Document(made())
    with pytest.raises(M.MetadataError):
        put(doc, label, text)
    assert not doc.modified


def test_the_tagged_mark():
    doc = Document(made())
    put(doc, "Tagged", "yes")
    assert not put(doc, "Tagged", "Yes")            # it says so already, so nothing is written
    assert bool(reopened(doc.output()).Root.MarkInfo.Marked) is True
    put(doc, "Tagged", "No")
    assert bool(reopened(doc.output()).Root.MarkInfo.Marked) is False


@pytest.mark.parametrize("apart", [False, True])
def test_other_marks_beside_it_stay(apart):
    def change(pdf):
        info = pikepdf.Dictionary(Marked=True, Suspects=True)
        pdf.Root.MarkInfo = pdf.make_indirect(info) if apart else info
    doc = Document(made(change))
    put(doc, "Tagged", "No")
    with reopened(doc.output()) as pdf:
        mark = pdf.Root.MarkInfo
        assert (bool(mark.Marked), bool(mark.Suspects), mark.is_indirect) == (False, True, apart)


def test_nothing_else_changes():
    data = raw_pdf(PAGE)
    doc = Document(data)
    put(doc, "Text language", "en")
    a, b = Document(data).raw, Document(doc.output()).raw
    root = doc.pdf.Root.objgen[0]
    assert set(a.entries) == set(b.entries)
    assert [n for n in a.entries if a.object(n).body.strip() != b.object(n).body.strip()] == [root]


def test_undo_and_taking_one_back():
    doc = Document(made(force_version="1.4"))
    put(doc, "PDF version", "1.7")
    put(doc, "Text language", "en")
    put(doc, "Tagged", "Yes")
    assert [(s.label, s.before, s.after) for s in doc.steps] == [
        ("Edit PDF version", "1.4", "1.7"), ("Edit Text language", "", "en"),
        ("Edit Tagged", "", "Yes")]
    doc.take_back([doc.steps[0]])
    assert said(doc.output()) == {"PDF version": "1.4", "Text language": "en", "Tagged": "Yes"}
    doc.undo()
    assert said(doc.output())["PDF version"] == "1.7"
    doc.redo()
    assert said(doc.output())["PDF version"] == "1.4"


def test_text_and_these_fields_change_together():
    doc = Document(raw_pdf(PAGE))
    put(doc, "PDF version", "1.6")
    doc.edit_text(0, 0, "Hello")
    put(doc, "Tagged", "Yes")
    doc.edit_text(0, 0, "Hello you")
    out = doc.output()
    again = Document(out)
    assert again.page_text(0).lines[0].text == "Hello you"
    assert (said(out)["PDF version"], said(out)["Tagged"]) == ("1.6", "Yes")


def test_they_can_come_from_another_file():
    def other(pdf):
        pdf.Root.Lang = "de-DE"
        pdf.Root.MarkInfo = pikepdf.Dictionary(Marked=True)
        pdf.docinfo["/Title"] = "New"
    source, doc = M.read_pdf(made(other, force_version="1.6")), Document(made(force_version="1.4"))
    plan = {i.row.label: i for i in M.import_plan(M.read(doc), source)}
    assert plan["Title"].default and not any(
        plan[k].default for k in ("PDF version", "Text language", "Tagged"))
    M.import_fields(doc, source, [i.row.key for i in plan.values() if i.differs])
    assert said(doc.output()) == {"PDF version": "1.6", "Text language": "de-DE", "Tagged": "Yes"}
    assert len(doc.steps) == 1


def test_an_import_does_not_touch_them_unasked():
    source = M.read_pdf(made(lambda pdf: pdf.docinfo.__setitem__("/Title", "T"), force_version="1.7"))
    doc = Document(made(force_version="1.4"))
    M.import_fields(doc, source, [i.row.key for i in M.import_plan(M.read(doc), source) if i.default])
    assert said(doc.output())["PDF version"] == "1.4"


def test_a_comparison_names_them():
    doc = Document(made(force_version="1.4"))
    put(doc, "PDF version", "1.7")
    put(doc, "Text language", "en")
    assert M.differences(M.read_pdf(doc.base), M.read_pdf(doc.output())) == [
        ("PDF version", "1.4", "1.7", ""), ("Text language", None, "en", "")]


def test_they_survive_a_crash(tmp_path):
    path = tmp_path / "a.pdf"
    path.write_bytes(made(force_version="1.4"))
    doc = Document.open(path)
    put(doc, "PDF version", "1.7")
    put(doc, "Tagged", "Yes")
    note = tmp_path / "note.json"
    recovery.write(note, doc, doc.state)
    back = recovery.restore(recovery.read(note))
    assert said(back.output()) == {"PDF version": "1.7", "Text language": None, "Tagged": "Yes"}
    back.take_back([back.steps[0]])
    assert said(back.output())["PDF version"] == "1.4"


def test_a_field_of_the_same_name_is_another_one():
    doc = Document(made(lambda pdf: pdf.docinfo.__setitem__("/Tagged", "by hand")))
    assert field(doc, "Tagged").info is None
    assert next(r.info for r in M.rows(M.read(doc)) if r.key == "Tagged") == "by hand"


@pytest.mark.parametrize("key, value", [
    ("MarkInfo", 5), ("Lang", 7), ("Version", "x"), ("MarkInfo", [1])])
def test_wrong_entries_can_be_put_right(key, value):
    doc = Document(made(lambda pdf: pdf.Root.__setitem__(f"/{key}", value), force_version="1.4"))
    for label, text in (("PDF version", "1.6"), ("Text language", "en"), ("Tagged", "Yes")):
        put(doc, label, text)
    assert said(doc.output()) == {"PDF version": "1.6", "Text language": "en", "Tagged": "Yes"}
