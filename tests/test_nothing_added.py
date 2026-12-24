"""A field that a PDF does not have is neither shown nor written, unless somebody adds it."""
import io

import pikepdf
import pytest
from conftest import raw_pdf, standard, with_xmp

from samesamepdf import metadata as M
from samesamepdf.document import Document


def made(change, data=None) -> bytes:
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(data or standard())) as pdf:
        change(pdf)
        pdf.save(out)
    return out.getvalue()


def present(data) -> tuple[set, set, set]:
    m = M.read_pdf(data)
    return set(m.info), set(m.xmp.properties() if m.xmp else ()), set(m.about)


def row(doc, key):
    return next(r for r in M.rows(M.read(doc), standard=False) if r.key == key)


def only(info: dict, xmp: dict | None = None) -> bytes:
    """A file with exactly these fields."""
    def change(pdf):
        if "/Info" in pdf.trailer:
            del pdf.trailer["/Info"]
        for k, v in info.items():
            pdf.docinfo["/" + k] = v
        if xmp is None:
            return
        packet = M.Xmp()
        for k, v in xmp.items():
            packet.set(k, v, "")
        pdf.Root.Metadata = pdf.make_stream(packet.to_bytes())
        pdf.Root.Metadata.Type, pdf.Root.Metadata.Subtype = pikepdf.Name.Metadata, pikepdf.Name.XML
    return made(change)


def test_only_what_is_there_is_listed():
    doc = Document(only({"Title": "", "Producer": "P"}))
    assert [(r.key, r.info) for r in M.rows(M.read(doc), standard=False)] == [
        ("Title", ""), ("Producer", "P"), ("File: PDF version", doc.raw.version)]


@pytest.mark.parametrize("info, xmp, key", [
    ({"Title": "A"}, {"dc:creator": "B"}, "Title"), ({"Title": "A"}, {"dc:creator": "B"}, "Author"),
    ({"Keywords": "a, b"}, {"dc:title": "T"}, "Keywords"), ({}, {"pdf:Producer": "P"}, "Producer")])
def test_a_field_is_changed_only_where_it_is(info, xmp, key):
    doc = Document(only(info, xmp))
    before = present(doc.base)
    M.set_field(doc, row(doc, key), "New")
    out = doc.output()
    assert present(out) == before
    r = next(r for r in M.rows(M.read_pdf(out)) if r.key == key)
    assert "New" in (r.info, r.xmp)


def test_it_is_still_changed_in_both_places_if_both_have_it():
    doc = Document(only({"Title": "A"}, {"dc:title": "A"}))
    M.set_field(doc, row(doc, "Title"), "New")
    r = row(doc, "Title")
    assert (r.info, r.xmp) == ("New", "New")


def test_typing_in_the_other_place_adds_it_there():
    doc = Document(only({"Title": "A"}, {"dc:creator": "B"}))
    M.set_field(doc, row(doc, "Title"), "New", "both", "", "xmp")
    r = row(doc, "Title")
    assert (r.info, r.xmp) == ("New", "New")


def test_an_added_field_goes_to_one_place():
    doc = Document(only({"Producer": "P"}, {"dc:creator": "B"}))
    M.add_field(doc, "Title", "T")
    assert (row(doc, "Title").info, row(doc, "Title").xmp) == ("T", None)
    M.add_field(doc, "dc:rights", "R")
    assert row(doc, "dc:rights").xmp == "R"


def test_the_language_and_the_tagged_mark_can_be_added_and_go_away_again():
    doc = Document(standard())
    before = present(doc.base)
    M.add_field(doc, "Text language", "en")
    M.add_field(doc, "tagged", "yes")
    assert present(doc.output())[2] == {"PDF version", "Text language", "Tagged"}
    for key in ("File: Text language", "File: Tagged"):
        M.remove_field(doc, row(doc, key))
    assert present(doc.output()) == before
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        assert "/MarkInfo" not in pdf.Root and "/Lang" not in pdf.Root


def test_removing_the_mark_keeps_the_others():
    doc = Document(made(lambda pdf: pdf.Root.__setitem__(
        "/MarkInfo", pikepdf.Dictionary(Marked=True, Suspects=False))))
    M.remove_field(doc, row(doc, "File: Tagged"))
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        assert list(pdf.Root.MarkInfo.keys()) == ["/Suspects"]


@pytest.mark.parametrize("mode", ["same", "append"])
def test_editing_text_adds_no_metadata(mode):
    for data in (raw_pdf(b"BT /F1 12 Tf 20 20 Td (Hi) Tj ET"), with_xmp(standard())):
        doc = Document(data)
        doc.edit_text(0, 0, doc.page_text(0).lines[0].text + " there")
        out = doc.output(mode)
        assert present(out) == present(data)
        with pikepdf.open(io.BytesIO(data)) as a, pikepdf.open(io.BytesIO(out)) as b:
            assert set(a.Root.keys()) == set(b.Root.keys())
            assert ("/ID" in a.trailer) == ("/ID" in b.trailer)


def test_a_damaged_file_gets_no_file_id():
    data = raw_pdf(b"BT /F1 12 Tf 20 20 Td (Hi) Tj ET")
    data = data[:data.rindex(b"startxref")] + b"startxref\n7\n%%EOF\n"
    doc = Document(data)
    assert doc.repaired and b"/ID" not in doc.base
    doc.edit_text(0, 0, "Hello")
    assert b"/ID" not in doc.output() and Document(doc.output()).page_text(0).lines[0].text == "Hello"
