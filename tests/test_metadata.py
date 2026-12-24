import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pikepdf
import pytest
from conftest import XMP, embedded, standard, with_xmp

from samesamepdf import cli, dates
from samesamepdf import metadata as M
from samesamepdf.document import Document
from samesamepdf.rawpdf import DamagedPdf, RawFile
from samesamepdf.verify import compare


def test_information_that_is_really_another_part_of_the_file_is_left_alone(tmp_path):
    """The trailer of this file names the page tree as its document information."""
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        tree = pdf.Root.Pages.objgen[0]
        old = pdf.trailer.Info.objgen[0] if "/Info" in pdf.trailer else None
    data = standard()
    data = data.replace(b"/Info %d 0 R" % old, b"/Info %d 0 R" % tree) if old else \
        data.replace(b"/Root", b"/Info %d 0 R /Root" % tree)
    doc = Document(data)
    assert M.read(doc).info == {} == M.read_pdf(data).info
    M.change(doc, {"Title": "Yearly report"}, {}, "title")
    doc.save(tmp_path / "out.pdf")
    with pikepdf.open(tmp_path / "out.pdf") as pdf:
        assert str(pdf.docinfo["/Title"]) == "Yearly report" and len(pdf.pages) == doc.page_count
        assert "/Title" not in pdf.Root.Pages


def test_a_save_that_does_not_read_back_is_refused(monkeypatch):
    doc = Document(standard())
    M.change(doc, {"Title": "x"}, {}, "title")
    monkeypatch.setattr("samesamepdf.document.pikepdf.open",
                        lambda *a, **k: (_ for _ in ()).throw(pikepdf.PdfError("no pages")))
    with pytest.raises(DamagedPdf, match="nothing was written"):
        doc.output()


@pytest.fixture
def doc():
    return Document(with_xmp(standard()))


def row(doc, key):
    return next(r for r in M.rows(M.read(doc)) if r.key == key)


def informed(data: bytes, **info) -> bytes:
    """The file with this document information and no other."""
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        if info:
            pdf.trailer.Info = pdf.make_indirect(
                pikepdf.Dictionary(**{k: pikepdf.String(v) for k, v in info.items()}))
        elif "/Info" in pdf.trailer:
            del pdf.trailer["/Info"]
        pdf.save(out)
    return out.getvalue()


def reopen(doc, **kw):
    return M.read_pdf(doc.output(**kw))


def test_reads_both_stores(doc):
    t = row(doc, "Title")
    assert (t.info, t.xmp, t.conflict) == ("Sample", "Old title", True)
    assert row(doc, "Author").xmp == "Ann; Bo"
    assert not row(doc, "ModDate").conflict
    assert row(doc, "Department").info == "Sales"
    assert row(doc, "acme:Ref").xmp == "R-7"


@pytest.mark.parametrize("value", ["Plain", "Brackets (a) \\ b", "Żółć हिन्दी 😀", ""])
def test_values_round_trip(doc, value):
    M.set_field(doc, row(doc, "Title"), value)
    for mode in ("same", "append"):
        m = reopen(doc, mode=mode)
        assert m.info_text()["Title"] == value
        assert m.xmp.properties()["dc:title"].text == value


def test_editing_one_field_leaves_the_rest_alone(doc):
    M.change(doc, {"Title": "New"}, {"dc:title": "New"})
    out = doc.output(touch_date=False)
    rep = compare(doc.base, out, {})
    assert rep.clean and not rep.text_changes and not rep.objects_added
    assert len(rep.objects_changed) == 2 and rep.same_keys and rep.same_order
    packet = M.read_pdf(out).xmp_raw
    assert len(packet) == len(XMP)      # padding absorbs the difference
    assert packet.replace(b"New", b"Old title").replace(b" ", b"") == XMP.replace(b" ", b"")


def test_nothing_is_stamped_on_the_file(doc):
    M.change(doc, {"Title": "New"})
    m = reopen(doc, touch_date=False)
    assert set(m.info_text()) == {"Title", "Author", "Department", "ModDate"}
    assert m.info_text()["ModDate"] == "D:20200102030405+05'30'"


@pytest.mark.parametrize("mode", ["same", "append"])
def test_saving_leaves_every_date_as_it_is(mode):
    """Another date only ever comes from the user."""
    d = Document(informed(with_xmp(standard()), Title="Old", ModDate="D:20261222170556+00'00'"))
    before = M.read(d)
    M.change(d, {"Title": "New"})
    after = reopen(d, mode=mode)
    assert after.info == {**before.info, "Title": M.encode_info("Title", "New")}
    assert after.xmp_raw == before.xmp_raw


def test_nothing_is_added_to_a_file_without_dates_or_metadata():
    d = Document(informed(standard()))
    assert not M.read(d).info
    d.edit_text(0, 0, d.page_text(0).lines[0].text.replace("a", "e"))
    for touch in (False, True):
        m = reopen(d, touch_date=touch)
        assert not m.info and m.xmp is None
    M.set_field(d, row(d, "Title"), "Only this")
    for touch in (False, True):
        assert reopen(d, touch_date=touch).info_text() == {"Title": "Only this"}


@pytest.mark.parametrize("old, new", [
    ("D:20200102030405+00'00'", "D:20261223055434+00'00'"),
    ("D:20200102030405Z", "D:20261223055434Z"),
    ("D:20200102030405-08'00", "D:20261222215434-08'00"),
    ("D:20200102030405", "D:20261223055434"), ("D:20200102", "D:20261223")])
def test_a_date_set_by_saving_looks_like_the_one_before(old, new):
    """In the time zone of the file: that of this computer has no place in it."""
    d = Document(informed(standard(), ModDate=old))
    M.change(d, {"Title": "New"})
    now = datetime(2026, 12, 23, 11, 24, 34, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert M.read_pdf(d.output(touch_date=True, when=now)).info_text()["ModDate"] == new


def test_a_typed_date_is_stored_the_way_the_file_does_it():
    d = Document(informed(standard(), ModDate="D:20261222170556Z00'00'"))
    r = row(d, "ModDate")
    M.set_field(d, r, dates.read("21 December 2026, 17:05:56", M.date_before(M.read(d), r)))
    assert reopen(d).info_text()["ModDate"] == "D:20261221170556Z00'00'"
    r = row(d, "CreationDate")              # it has none, so the other date shows how
    M.set_field(d, r, dates.read("20 December 2026, 08:00", M.date_before(M.read(d), r)))
    assert reopen(d).info_text()["CreationDate"] == "D:20261220080000Z00'00'"


def test_modified_date_policy(doc):
    M.change(doc, {"Title": "New"})
    m = reopen(doc, touch_date=True)
    assert m.info_text()["ModDate"] > "D:2026" and m.info_text()["ModDate"].endswith("+05'30'")
    assert not next(r for r in M.rows(m) if r.key == "ModDate").conflict
    M.set_field(doc, row(doc, "ModDate"), "2021-05-06T07:08:09+05:30")
    m = reopen(doc)     # a date the user chose is kept
    assert m.info_text()["ModDate"] == "D:20210506070809+05'30'"
    with pytest.raises(M.MetadataError):
        M.set_field(doc, row(doc, "ModDate"), "yesterday")


def test_sync(doc):
    assert M.sync(doc, "xmp")
    assert row(doc, "Title").info == "Old title" and not row(doc, "Author").conflict
    assert not M.sync(doc, "xmp")


def test_remove_and_add(doc):
    M.change(doc, {"Department": None, "Cost centre": "42"}, {"acme:Ref": None, "dc:rights": "Me"})
    m = reopen(doc)
    assert "Department" not in m.info and m.info_text()["Cost centre"] == "42"
    p = m.xmp.properties()
    assert "acme:Ref" not in p and p["dc:rights"].kind == "Alt"
    with pytest.raises(M.MetadataError):
        M.change(doc, {}, {"nope:Thing": "x"})


def test_import_everything_copies_values_exactly(doc):
    target = Document(standard())
    source = M.read(doc)
    plan = M.import_plan(M.read(target), source)
    M.import_fields(target, source, [i.row.key for i in plan if i.differs])
    m = reopen(target)
    assert m.info == source.info
    assert m.xmp.properties().keys() == source.xmp.properties().keys()
    assert {k: p.text for k, p in m.xmp.properties().items()} == \
        {k: p.text for k, p in source.xmp.properties().items()}
    rep = compare(target.base, target.output(), {})
    assert rep.clean and not rep.text_changes


def test_import_suggestion_skips_identity_and_claims():
    with pikepdf.open(io.BytesIO(with_xmp(standard()))) as pdf:
        pdf.Root.Metadata.write(XMP.replace(b"<acme:Ref>R-7</acme:Ref>", b"""
<m:DocumentID xmlns:m="http://ns.adobe.com/xap/1.0/mm/">uuid:1</m:DocumentID>
<pdfaid:part xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/">2</pdfaid:part>"""))
        buf = io.BytesIO()
        pdf.save(buf, fix_metadata_version=False)
    plan = M.import_plan(M.read_pdf(standard()), M.read_pdf(buf.getvalue()))
    default = {i.row.key: i.default for i in plan}
    assert default["Title"] or default["Author"]
    assert not default["xmpMM:DocumentID"] and not default["pdfaid:part"]


def test_file_without_any_metadata():
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        del pdf.trailer["/Info"]
        buf = io.BytesIO()
        pdf.save(buf, fix_metadata_version=False)
    d = Document(buf.getvalue())
    M.set_field(d, row(d, "Title"), "First")
    assert reopen(d).info_text() == {"Title": "First"}
    M.change(d, {}, {"dc:subject": "a; b"})
    for mode in ("same", "append"):
        assert reopen(d, mode=mode).xmp.properties()["dc:subject"].text == "a; b"


def test_unreadable_xmp_is_not_destroyed():
    with pikepdf.open(io.BytesIO(with_xmp(standard()))) as pdf:
        pdf.Root.Metadata.write(b"<x:xmpmeta>broken")
        buf = io.BytesIO()
        pdf.save(buf, fix_metadata_version=False)
    d = Document(buf.getvalue())
    with pytest.raises(M.MetadataError):
        M.change(d, {}, {"dc:title": "x"})
    M.change(d, {"Title": "still works"})
    assert reopen(d).xmp_raw == b"<x:xmpmeta>broken"


def test_xmp_does_not_expand_entities():
    evil = b'<!DOCTYPE a [<!ENTITY e SYSTEM "file:///C:/Windows/win.ini">]>'
    body = XMP.replace(b"R-7", b"&e;").replace(b"<x:xmpmeta", evil + b"<x:xmpmeta", 1)
    try:
        text = M.Xmp(body).properties().get("acme:Ref")
    except M.MetadataError:
        return
    assert "fonts" not in (text.text if text else "")


def test_scrub(doc):
    M.change(doc, {"Title": "Secret name"})
    data, rep = M.scrub(doc.output("append"))
    assert rep.removed and not rep.remaining
    assert b"Secret name" not in data and b"Old title" not in data and b"Sales" not in data
    assert len(RawFile(data).sections) == 1
    r = compare(doc.base, data, {})
    assert r.outside == 0 and not r.text_changes


def test_strip_jpeg_keeps_colour_and_pixels():
    seg = lambda m, d: bytes([0xFF, m]) + (len(d) + 2).to_bytes(2, "big") + d  # noqa: E731
    keep = (seg(0xE0, b"JFIF\0\1\1\0\0\1\0\1\0\0"), seg(0xEE, b"Adobe\0d\0\0\0\0\1"),
            seg(0xDB, b"q"))
    tail = seg(0xDA, b"s") + b"pixels\xff\xd9"
    dirty = b"\xff\xd8" + keep[0] + seg(0xE1, b"Exif GPS") + keep[1] + seg(0xFE, b"note") \
        + seg(0xE2, b"MPF\0") + keep[2] + tail
    clean = b"\xff\xd8" + b"".join(keep) + tail
    assert M.strip_jpeg(dirty) == (clean, True)
    # A filler byte before the marker, and a second picture with camera data after the first.
    odd = dirty.replace(b"\xff\xe1", b"\xff\xff\xe1")
    assert M.strip_jpeg(odd + b"\xff\xd8" + seg(0xE1, b"Exif GPS")) == (clean, True)
    # Several rounds of pixels, with camera data between them.
    rounds = clean[:-2] + seg(0xE1, b"Exif GPS") + seg(0xC4, b"t") + tail
    assert M.strip_jpeg(rounds) == (clean[:-2] + seg(0xC4, b"t") + tail, True)
    assert not M.strip_jpeg(b"\xff\xd8" + seg(0xE1, b"Exif GPS") + b"junk")[1]


def test_command_line(tmp_path, capsys):
    a, b, t = tmp_path / "a.pdf", tmp_path / "b.pdf", tmp_path / "t.json"
    a.write_bytes(standard())
    b.write_bytes(with_xmp(embedded()))
    before = a.read_bytes()
    assert cli.main(["import", str(a), "--from", str(b), "--all", "--dry-run"]) == 0
    assert "Department" in capsys.readouterr().out and a.read_bytes() == before
    assert cli.main(["import", str(a), "--from", str(b), "--all"]) == 0
    assert M.read_pdf(a.read_bytes()).info_text()["Department"] == "Sales"
    t.write_text(json.dumps({"info": {"Title": "{filename}, {page_count} pages"}}))
    assert cli.main(["apply", str(t), str(a), str(b), "--out-dir", str(tmp_path / "o")]) == 0
    assert M.read_pdf((tmp_path / "o/a.pdf").read_bytes()).info_text()["Title"] == "a, 2 pages"
    assert cli.main(["replace", "March", "April", str(a), "-o", str(tmp_path / "c.pdf")]) == 0
    assert "only the edited lines changed" in capsys.readouterr().out
    assert cli.main(["apply", str(t), str(tmp_path / "?.pdf"), "--dry-run"]) == 0
    printed = capsys.readouterr().out
    assert "a.pdf" in printed and "b.pdf" in printed
    t.write_text("[1]")
    assert cli.main(["apply", str(t), str(a)]) == 1


def test_scrub_warns_about_names_and_not_about_the_language():
    sample = Path(__file__).parent.parent / "samples/annual-review-2025.pdf"
    out, report = M.scrub(sample.read_bytes())
    assert [r for r in report.remaining if "Annual Review 2025" in r]       # the first heading
    assert not [r for r in report.remaining if "“en”" in r]
    assert not M.read_pdf(out).xmp_raw


def test_a_field_that_is_there_is_not_replaced_by_adding_it(doc):
    before = doc.data
    for name in ("Title", "title", " Title ", "Department", "dc:title", "acme:Ref"):
        with pytest.raises(M.MetadataError, match="already"):
            M.add_field(doc, name, "x")
    for name in ("", "  ", "nope:Thing"):
        with pytest.raises(M.MetadataError):
            M.add_field(doc, name, "x")
    assert doc.data == before
    assert M.add_field(doc, "Cost centre", "42") and M.add_field(doc, "dc:rights", "Me")
    m = reopen(doc)
    assert m.info_text()["Cost centre"] == "42" and m.xmp.properties()["dc:rights"].text == "Me"


def test_adding_a_usual_field_works_like_editing_it(doc):
    M.remove_field(doc, row(doc, "Title"))
    M.add_field(doc, "Title", "New")
    assert (row(doc, "Title").info, row(doc, "Title").xmp) == ("New", None)
    with pytest.raises(M.MetadataError, match="date"):
        M.add_field(doc, "CreationDate", "soon")


def test_a_value_typed_for_xmp_goes_there_even_if_the_file_has_none():
    d = Document(standard())
    M.set_field(d, row(d, "Title"), "Both")
    assert M.read(d).xmp is None                # editing never adds a second place by itself
    M.set_field(d, row(d, "Title"), "Now in XMP too", typed="xmp")
    m = reopen(d)
    assert m.info_text()["Title"] == m.xmp.properties()["dc:title"].text == "Now in XMP too"


def test_a_saved_date_is_not_turned_back(doc, tmp_path):
    """Once a save has set the modified date, leaving the date alone means leaving that one."""
    path = tmp_path / "a.pdf"
    M.change(doc, {"Title": "One"})
    doc.save(path, touch_date=False)
    assert M.read_pdf(path.read_bytes()).info_text()["ModDate"] == "D:20200102030405+05'30'"
    M.change(doc, {"Title": "Two"})
    doc.save(path, touch_date=True)
    saved = M.read_pdf(path.read_bytes())
    assert saved.info_text()["ModDate"] > "D:2026"
    M.change(doc, {"Title": "Three"})
    assert M.read_pdf(doc.output(touch_date=False)).info == {
        **saved.info, "Title": M.encode_info("Title", "Three")}
    doc.save(path, touch_date=False)
    now = M.read_pdf(path.read_bytes())
    for r in M.rows(now):
        if r.key in ("ModDate", "xmp:MetadataDate"):
            assert (r.info, r.xmp) == next((q.info, q.xmp) for q in M.rows(saved) if q.key == r.key)
    M.set_field(doc, row(doc, "ModDate"), "2021-05-06T07:08:09+05:30")
    doc.save(path, touch_date=False)            # a date the user typed still wins
    assert M.read_pdf(path.read_bytes()).info_text()["ModDate"] == "D:20210506070809+05'30'"


def test_templates_leave_out_what_belongs_to_one_document():
    d = Document(with_xmp(standard()))
    M.change(d, {}, {"xmpMM:DocumentID": "uuid:1", "xmpMM:InstanceID": "uuid:2",
                     "pdf:PDFVersion": "1.7", "dc:rights": "Me"},
             namespaces={"xmpMM": M.NAMESPACES["xmpMM"]})
    kept = M.export_template(M.read(d))
    assert kept["xmp"]["dc:rights"] == "Me" and kept["info"]["Title"]
    assert not {"xmpMM:DocumentID", "xmpMM:InstanceID", "pdf:PDFVersion"} & set(kept["xmp"])


def test_the_version_of_another_file_is_not_suggested():
    d = Document(with_xmp(standard()))
    M.change(d, {}, {"pdf:PDFVersion": "1.7"})
    plan = {i.row.key: i for i in M.import_plan(M.read(Document(standard())), M.read(d))}
    assert not plan["pdf:PDFVersion"].default and plan["Title"].default


def test_a_cleaned_copy_cannot_be_traced_by_its_identifier(doc):
    with pikepdf.open(io.BytesIO(doc.data)) as pdf:
        pdf.trailer.ID = pikepdf.Array([pikepdf.String(b"A" * 16), pikepdf.String(b"B" * 16)])
        buf = io.BytesIO()
        pdf.save(buf, fix_metadata_version=False)
    with pikepdf.open(io.BytesIO(buf.getvalue())) as pdf:
        old = {bytes(v) for v in pdf.trailer.ID}
    data, _ = M.scrub(buf.getvalue())
    with pikepdf.open(io.BytesIO(data)) as pdf:
        new = {bytes(v) for v in pdf.trailer.get("/ID", [])}
    assert old and not old & new and b"A" * 16 not in data and (b"41" * 16) not in data
