"""Text of which other pages use only a part, and limits that must not go unsaid."""
import io

import pikepdf
import pytest
from conftest import raw_pdf
from pikepdf import Dictionary, Name
from test_shared import helvetica

from samesamepdf import follow, fonts, metadata, verify
from samesamepdf.document import Document
from samesamepdf.rawpdf import Changes, RawFile, write_incremental


def saved(pdf) -> bytes:
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def invoices(own=("2024",) * 3, twice=False) -> bytes:
    """A block with "Invoice " that every page draws, and a number that each page adds itself."""
    pdf = pikepdf.new()
    res = Dictionary(Font=helvetica(pdf))
    form = pdf.make_stream(b"BT /F1 14 Tf 40 250 Td (Invoice ) Tj ET", Type=Name.XObject,
                           Subtype=Name.Form, BBox=[0, 0, 400, 300], Resources=res)
    for i, text in enumerate(own):
        page = pdf.add_blank_page(page_size=(400, 300)).obj
        page.Resources = Dictionary(Font=res.Font, XObject=Dictionary(H=form))
        page.Contents = pdf.make_stream(
            b"/H Do " + (b"q 1 0 0 1 0 -100 cm /H Do Q " if twice and i == 0 else b"")
            + b"BT /F1 14 Tf 90.24 250 Td (%s) Tj ET" % text.encode())
    return saved(pdf)


def firsts(doc):
    return [doc.page_text(p).lines[0].text for p in range(doc.page_count)]


def test_a_match_that_starts_in_shared_text_is_replaced_on_every_page():
    doc = Document(invoices())
    assert firsts(doc) == ["Invoice 2024"] * 3
    count, failed = doc.replace_all("Invoice 2024", "Invoice 2025")
    assert (count, failed) == (3, []) and firsts(doc) == ["Invoice 2025"] * 3
    assert firsts(Document(doc.output())) == ["Invoice 2025"] * 3


def test_a_failure_on_one_page_does_not_keep_others_from_being_replaced():
    doc = Document(invoices(twice=True))
    count, failed = doc.replace_all("Invoice 2024", "Invoice 2025")
    good = sum(t == "Invoice 2025" for t in firsts(doc))
    assert good == count >= 2 and len(failed) == 3 - count


@pytest.mark.parametrize("own", [("2024",) * 3, ("2024", "2023", "2022")])
@pytest.mark.parametrize("query, new", [
    ("Invoice 2024", "Bill 2025"), ("Invoice 2024", "Bill 2024"), ("Invoice", "Invoice number")])
def test_other_pages_never_get_only_a_part_of_a_replacement(own, query, new):
    data = invoices(own)
    doc = Document(data)
    hits = len(doc.find(query))
    count, failed = doc.replace_all(query, new)
    assert not count and len(failed) == hits and "also used on page" in failed[0][2]
    assert firsts(doc) == [f"Invoice {t}" for t in own] and doc.output() == data


def test_text_of_one_page_in_a_block_of_its_own_is_replaced():
    doc = Document(invoices(("2024",)))
    assert doc.replace_all("Invoice 2024", "Bill 2025") == (1, [])
    assert firsts(doc) == ["Bill 2025"]


def two_faced(kind="type3") -> bytes:
    """A block that takes its font from the page, where another page has quite another font."""
    pdf = pikepdf.new()
    form = pdf.make_stream(b"BT /F1 12 Tf 40 250 Td (1) Tj ET", Type=Name.XObject,
                           Subtype=Name.Form, BBox=[0, 0, 400, 300])
    draw = {b"1": b"500 0 0 0 500 700 d1 0 0 400 100 re f",
            b"7": b"510 0 0 0 500 700 d1 0 600 400 100 re f"}
    cmap = pdf.make_stream(
        b"/CIDInit /ProcSet findresource begin begincmap 1 begincodespacerange <00> <ff> "
        b"endcodespacerange 2 beginbfchar <31> <0078> <37> <0078> endbfchar endcmap end")
    other = pdf.make_indirect(Dictionary(
        Type=Name.Font, Subtype=Name.Type3, FontBBox=[0, 0, 500, 700],
        FontMatrix=[0.001, 0, 0, 0.001, 0, 0], FirstChar=49, LastChar=55,
        Widths=[500, 0, 0, 0, 0, 0, 510], ToUnicode=cmap,
        CharProcs=Dictionary(a=pdf.make_stream(draw[b"1"]), b=pdf.make_stream(draw[b"7"])),
        Encoding=Dictionary(Differences=[49, Name.a, 55, Name.b]), Resources=Dictionary()))
    for font in (helvetica(pdf), Dictionary(F1=other)):
        page = pdf.add_blank_page(page_size=(400, 300)).obj
        page.Resources = Dictionary(Font=font, XObject=Dictionary(H=form))
        page.Contents = pdf.make_stream(b"/H Do")
    return saved(pdf)


def check(doc):
    return verify.compare(doc.base, doc.output(), doc.state.touched, shared=doc.shared_changes())


def test_shared_text_that_looks_different_on_another_page_is_not_passed_over():
    doc = Document(two_faced())
    doc.edit_text(0, 0, "7")
    report = check(doc)
    assert not report.clean and report.pages[1].outside


def test_pages_where_shared_text_changes_are_named():
    doc = Document(invoices(("2024", "2024")))
    doc.edit_text(0, 0, "Invoice 2025")
    assert check(doc).clean
    pdf = pikepdf.open(io.BytesIO(invoices(("", "", ""))))
    doc = Document(saved(pdf))
    doc.edit_text(0, 0, "Invoices")
    report = check(doc)
    assert report.clean and report.also == [1, 2]


@pytest.mark.parametrize("more", [
    {"/Type": Name.Annot}, {"/Kids": "form"}, {"/Rect": [0, 0, 1, 1]}, {"/FT": Name.Tx}])
@pytest.mark.parametrize("place", ["resources", "appearance"])
def test_a_picture_cannot_hide_behind_the_name_of_a_page_key(more, place):
    pdf = pikepdf.open(io.BytesIO(raw_pdf(b"BT /F1 12 Tf 40 100 Td (Own) Tj ET /P Do")))
    form = pdf.make_stream(b"0 0 50 50 re f", Type=Name.XObject, Subtype=Name.Form,
                           BBox=[0, 0, 400, 300])
    names = pdf.make_indirect(Dictionary({"/P": form} | {
        k: pikepdf.Array([form]) if v == "form" else v for k, v in more.items()}))
    if place == "resources":
        pdf.pages[0].Resources.XObject = names
    else:
        pdf.pages[0].obj.Annots = pikepdf.Array([pdf.make_indirect(Dictionary(
            Type=Name.Annot, Subtype=Name.Widget, Rect=[0, 0, 400, 300], AS=Name.P,
            AP=Dictionary(N=names)))])
    before = saved(pdf)
    raw = RawFile(before)
    num = next(n for n in raw.entries if b"/Form" in raw.object(n).body)
    body = raw.object(num).body
    assert b"400 300" in body
    after = write_incremental(raw, Changes({num: body.replace(b"400 300", b"400 200")}))
    assert verify.pages_to_draw(before, after) == {0}


def test_a_page_whose_fonts_are_too_large_to_read_is_named(monkeypatch):
    monkeypatch.setattr(fonts, "MOST_KEPT", -1)
    pdf = pikepdf.open(io.BytesIO(raw_pdf(b"BT /F1 12 Tf 40 100 Td (Own words) Tj ET")))
    pdf.pages[0].Resources.Font.F1.ToUnicode = pdf.make_stream(
        b"begincmap 1 begincodespacerange <00> <ff> endcodespacerange 1 beginbfchar <41> <0041> "
        b"endbfchar endcmap")
    doc = Document(saved(pdf))
    assert not doc.find("words") and doc.not_read() == [0]
    assert "font" in doc.page_text(0).problem
    count, failed = doc.replace_all("words", "letters")
    assert not count and [p for p, *_ in failed] == [0]


def test_old_metadata_that_could_not_be_read_is_not_passed_over(monkeypatch):
    pdf = pikepdf.open(io.BytesIO(raw_pdf(b"BT /F1 12 Tf 40 100 Td (Own words) Tj ET")))
    pdf.Root.Metadata = pdf.make_stream(
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf'
        b'-syntax-ns#"><rdf:Description xmlns:q="urn:q" q:a="1" q:b="2" q:c="3" q:d="4"/></rdf:RDF>'
        b"</x:xmpmeta>", Type=Name.Metadata, Subtype=Name.XML)
    data = saved(pdf)
    monkeypatch.setattr(metadata, "MOST_FIELDS", 2)
    out, report = metadata.scrub(data)
    assert any("XMP" in r and "not" in r for r in report.remaining)
    assert b"xmpmeta" not in out


def test_underlines_that_were_not_looked_at_are_mentioned(monkeypatch):
    data = raw_pdf(b"BT /F1 12 Tf 40 100 Td (Own words here) Tj ET 40 98 50 0.6 re f")
    doc = Document(data)
    assert not any("underline" in n.lower() for n in doc.edit_text(0, 0, "Our own words here").notes)
    monkeypatch.setattr(follow, "MOST_COMPARED", 3)
    doc = Document(data)
    assert any("underline" in n.lower() for n in doc.edit_text(0, 0, "Our own words here").notes)
