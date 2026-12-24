"""Metadata that is not typed over stays what it is: its form, its precision and its time zone."""
import io
import json

import pikepdf
import pytest
from conftest import standard

from samesamepdf import cli, dates
from samesamepdf import metadata as M
from samesamepdf.document import Document
from samesamepdf.rawpdf import Changes, RawFile, write_in_place

SPACES = {"rdf": M.RDF, "x": "adobe:ns:meta/"} | {
    p: M.NAMESPACES[p] for p in ("dc", "pdf", "xmp", "xmpMM", "xmpRights")} | {
    "xmpTPg": "http://ns.adobe.com/xap/1.0/t/pg/",
    "stRef": "http://ns.adobe.com/xap/1.0/sType/ResourceRef#",
    "stDim": "http://ns.adobe.com/xap/1.0/sType/Dimensions#",
    "stEvt": "http://ns.adobe.com/xap/1.0/sType/ResourceEvent#",
    "pdfaid": "http://www.aiim.org/pdfa/ns/id/"}


def packet(body: str) -> bytes:
    names = " ".join(f'xmlns:{p}="{a}"' for p, a in SPACES.items())
    return (f'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta {names}><rdf:RDF>'
            f'<rdf:Description rdf:about="">{body}</rdf:Description></rdf:RDF></x:xmpmeta>'
            '<?xpacket end="w"?>').encode()


def made(info: bytes | None = None, xmp: str | None = None) -> bytes:
    """A file with this document information, written as it stands here, and this XMP."""
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        if "/Info" in pdf.trailer:
            del pdf.trailer["/Info"]
        if info is not None:
            pdf.trailer.Info = pdf.make_indirect(pikepdf.Object.parse(b"<<" + info + b">>"))
        if xmp is not None:
            pdf.Root.Metadata = pdf.make_stream(packet(xmp), Type=pikepdf.Name.Metadata,
                                                Subtype=pikepdf.Name.XML)
        out = io.BytesIO()
        pdf.save(out, compress_streams=False, fix_metadata_version=False)
    return out.getvalue()


def row(doc, key):
    return next(r for r in M.rows(M.read(doc)) if r.key == key)


def both(doc, key):
    r = row(doc, key)
    return r.info, r.xmp


# -- templates

def test_a_template_holds_no_dates_and_no_claims():
    data = made(b"/Title(Plan)/CreationDate(D:20200101)/ModDate(D:20200102)/Subject()",
                "<xmp:CreateDate>2020-01-01</xmp:CreateDate><xmp:MetadataDate>2020-01-02</xmp:MetadataDate>"
                "<pdfaid:part>2</pdfaid:part><pdf:Producer>Tool</pdf:Producer>")
    t = M.export_template(M.read_pdf(data))
    assert t["info"] == {"Title": "Plan"} and t["xmp"] == {"pdf:Producer": "Tool"}


def test_a_template_that_says_the_same_changes_nothing(tmp_path):
    info = b"/Title<FEFF" + "Übung".encode("utf-16-be").hex().encode() + b">/Count 7/Checked true/Trapped/False"
    data = made(info, "<dc:creator><rdf:Seq><rdf:li>Ann;Bo</rdf:li></rdf:Seq></dc:creator>")
    doc = Document(data)
    t = M.export_template(M.read(doc))
    assert t["info"]["Count"] == "7" and t["xmp"]["dc:creator"] == "Ann;Bo"
    M.apply_template(doc, t)
    assert not doc.modified and doc.output() == data


# -- values that have parts

STRUCTURED = [
    ('<pdf:Producer rdf:parseType="Resource"><rdf:value>Tool</rdf:value></pdf:Producer>', "pdf:Producer"),
    ('<xmpMM:DerivedFrom stRef:instanceID="a" stRef:documentID="b"/>', "xmpMM:DerivedFrom"),
    ('<xmpTPg:MaxPageSize stDim:w="210" stDim:h="297"/>', "xmpTPg:MaxPageSize"),
    ('<xmpMM:History><rdf:Seq><rdf:li stEvt:action="saved"/></rdf:Seq></xmpMM:History>', "xmpMM:History"),
    ('<dc:creator><rdf:Seq><rdf:li rdf:parseType="Resource"><rdf:value>Ann</rdf:value></rdf:li></rdf:Seq>'
     '</dc:creator>', "dc:creator"),
    ('<xmpRights:WebStatement rdf:resource="http://example.com/r"/>', "xmpRights:WebStatement")]


@pytest.mark.parametrize("body, name", STRUCTURED, ids=[n for _, n in STRUCTURED])
def test_a_value_with_parts_is_not_empty_and_not_typed_over(body, name):
    doc = Document(made(None, body))
    prop = M.read(doc).xmp.properties()[name]
    assert prop.kind == "struct" and prop.text.strip("; ")
    assert name not in M.export_template(M.read(doc))["xmp"]
    with pytest.raises(M.MetadataError, match="structured"):
        M.change(doc, {}, {name: "new"}, "x")
    assert not doc.modified


def test_an_address_is_shown():
    doc = Document(made(None, STRUCTURED[-1][0]))
    assert M.read(doc).xmp.properties()["xmpRights:WebStatement"].text == "http://example.com/r"


def test_matching_leaves_a_value_with_parts_out():
    doc = Document(made(b"/Producer(Real)/Author(Ann)", STRUCTURED[0][0] + STRUCTURED[4][0]))
    assert not row(doc, "Producer").conflict and not row(doc, "Author").conflict
    M.sync(doc, "xmp")
    M.sync(doc, "info")
    assert not doc.modified and row(doc, "Producer").info == "Real"


def test_an_author_is_not_written_into_a_value_with_parts():
    doc = Document(made(b"/Author(Ann)", STRUCTURED[4][0]))
    with pytest.raises(M.MetadataError, match="structured"):
        M.set_field(doc, row(doc, "Author"), "Bo", "both", typed="info")
    assert not doc.modified


# -- dates

@pytest.mark.parametrize("text, info, xmp", [
    ("D:2023", "D:2023", "2023"), ("2023", "D:2023", "2023"),
    ("D:202311", "D:202311", "2023-11"), ("2023-11", "D:202311", "2023-11")])
def test_a_date_without_a_day_gets_none(text, info, xmp):
    assert (M.pdf_date(text), M.iso_date(text)) == (info, xmp)
    assert dates.show(text) == ("November 2023" if "11" in text else "2023")
    assert dates.read(dates.show(text)) == xmp
    doc = Document(made(b"/CreationDate(" + info.encode() + b")",
                        "<xmp:CreateDate>2020-05-01T10:00:00Z</xmp:CreateDate>"))
    M.sync(doc, "info", "CreationDate")
    assert both(doc, "CreationDate") == (info, xmp)
    doc = Document(made(b"/CreationDate(D:20200501100000Z)", f"<xmp:CreateDate>{xmp}</xmp:CreateDate>"))
    M.sync(doc, "xmp", "CreationDate")
    assert both(doc, "CreationDate") == (info, xmp)


ZONED = "<xmp:CreateDate>2024-05-31T14:30:00+05:30</xmp:CreateDate>"


def test_each_place_keeps_its_own_time_zone():
    data = made(b"/CreationDate(D:20240531143000)", ZONED)
    doc = Document(data)
    assert not row(doc, "CreationDate").conflict
    M.set_field(doc, row(doc, "CreationDate"), "2024-05-31T14:35:00", "both", typed="info")
    assert both(doc, "CreationDate") == ("D:20240531143500", "2024-05-31T14:35:00+05:30")
    doc = Document(data)
    M.set_field(doc, row(doc, "CreationDate"), "2024-05-31T14:35:00+05:30", "both", typed="xmp")
    assert both(doc, "CreationDate") == ("D:20240531143500", "2024-05-31T14:35:00+05:30")


def test_a_typed_time_zone_goes_to_both_places():
    doc = Document(made(b"/CreationDate(D:20240531143000)", ZONED))
    M.set_field(doc, row(doc, "CreationDate"), "2024-05-31T14:35:00+02:00", "both", typed="xmp")
    assert both(doc, "CreationDate") == ("D:20240531143500+02'00'", "2024-05-31T14:35:00+02:00")


def test_a_typed_metadata_date_stays_when_saving_sets_dates(tmp_path):
    doc = Document(made(None, "<xmp:MetadataDate>2020-01-02T10:00:00Z</xmp:MetadataDate>"))
    M.set_field(doc, row(doc, "xmp:MetadataDate"), "2021-03-04T05:06:07Z")
    doc.save(tmp_path / "x.pdf", "same", True)
    out = M.read_pdf((tmp_path / "x.pdf").read_bytes())
    assert out.xmp.properties()["xmp:MetadataDate"].text == "2021-03-04T05:06:07Z"


def test_saving_fills_no_empty_date(tmp_path):
    doc = Document(made(b"/Title(a)/ModDate()/CreationDate()"))
    M.change(doc, {"Title": "b"}, {}, "x")
    doc.save(tmp_path / "x.pdf", "same", True)
    assert M.read_pdf((tmp_path / "x.pdf").read_bytes()).info_text() == {
        "Title": "b", "ModDate": "", "CreationDate": ""}


# -- what XMP cannot hold

def test_characters_that_xml_does_not_know_are_left_out():
    doc = Document(made(b"/Title(Plan\\000)", "<dc:title><rdf:Alt><rdf:li xml:lang='x-default'>Old</rdf:li>"
                                               "</rdf:Alt></dc:title>"))
    M.sync(doc, "info", "Title")
    assert row(doc, "Title").xmp == "Plan" and not row(doc, "Title").conflict
    M.set_field(doc, row(doc, "Title"), "One\x0btwo", "xmp")
    assert row(doc, "Title").xmp == "Onetwo"


# -- the ways that files hold document information

def direct() -> bytes:
    data = made()
    return write_in_place(RawFile(data), Changes(trailer={b"/Info": b"<</Title(Yearly)/Author(Ann)>>"}))


def test_information_in_the_trailer_itself_is_shown_and_kept():
    doc = Document(direct())
    assert M.read(doc).info_text() == {"Title": "Yearly", "Author": "Ann"} == M.read_pdf(
        doc.data).info_text()
    M.change(doc, {"Subject": "Numbers"}, {}, "x")
    want = {"Title": "Yearly", "Author": "Ann", "Subject": "Numbers"}
    assert M.read(doc).info_text() == want == M.read_pdf(doc.output()).info_text()
    doc.undo()
    assert M.read(doc).info_text() == {"Title": "Yearly", "Author": "Ann"}


def test_null_is_no_field():
    data = made(b"/Title(xxxx)/Subject(12345678)/Author(Ann)")
    data = data.replace(b"(xxxx)", b" null ").replace(b"(12345678)", b" 9999 0 R ")
    doc = Document(data)
    assert set(M.read_pdf(data).info) == {"Author"}
    assert set(M.read(doc).info) == {"Author"}


def test_a_name_from_an_encrypted_file_stays_a_name():
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(made(b"/Trapped/True/Title(Plan)"))) as pdf:
        pdf.save(out, encryption=pikepdf.Encryption(owner="x", user=""))
    source = M.read_pdf(out.getvalue())
    assert source.info["Trapped"] == b"/True" and source.info_text()["Title"] == "Plan"
    doc = Document(made(b"/Title(Other)"))
    M.import_fields(doc, source, {"Trapped"})
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        assert isinstance(pdf.docinfo["/Trapped"], pikepdf.Name) and pdf.docinfo["/Trapped"] == "/True"


# -- authors, and fields that are there twice

def test_authors_without_a_space_agree():
    doc = Document(made(b"/Author(Ann;Bo)",
                        "<dc:creator><rdf:Seq><rdf:li>Ann;Bo</rdf:li></rdf:Seq></dc:creator>"))
    assert not row(doc, "Author").conflict
    M.set_field(doc, row(doc, "Author"), "Ann;Cy", "both", typed="info")
    assert not row(doc, "Author").conflict and row(doc, "Author").info == "Ann;Cy"


def test_a_field_that_is_there_twice_is_changed_as_one():
    doc = Document(made(None, "<pdf:Producer>One</pdf:Producer><pdf:Producer>Two</pdf:Producer>"))
    M.set_field(doc, row(doc, "Producer"), "New")
    assert row(doc, "Producer").xmp == "New" and b"Two" not in doc.output()
    other = M.read_pdf(made(None, "<pdf:Producer>Three</pdf:Producer>"))
    doc.undo()
    M.import_fields(doc, other, {"Producer"})
    assert doc.output().count(b"<pdf:Producer>") == 1 and row(doc, "Producer").xmp == "Three"


# -- a copy without metadata, and the command line

def test_a_cleaned_copy_has_no_file_id():
    data, _ = M.scrub(made(b"/Title(a)"))
    assert b"/ID" not in data
    with pikepdf.open(io.BytesIO(data)) as pdf:
        assert "/ID" not in pdf.trailer and len(pdf.pages) and not pdf.check_pdf_syntax()


def test_a_dry_run_tells_empty_from_missing(tmp_path, capsys):
    (tmp_path / "a.pdf").write_bytes(made(b"/Title(Old)/Subject()"))
    (tmp_path / "t.json").write_text(json.dumps({"info": {"Title": "", "Subject": "Now", "Author": "Ann"},
                                                 "xmp": {}}))
    cli.main(["apply", str(tmp_path / "t.json"), str(tmp_path / "a.pdf"), "--dry-run"])
    said = capsys.readouterr().out
    assert "Title: Old -> (empty)" in said and "Subject: (empty) -> Now" in said
    assert "Author: (not set) -> Ann" in said
