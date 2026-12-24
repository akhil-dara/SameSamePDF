import io

import pikepdf
import pytest
from conftest import raw_pdf, standard

from samesamepdf import cli, details
from samesamepdf.document import Document


def said(data: bytes, unit="mm") -> dict:
    return dict(Document(data).details(unit))


def made(change, **kw) -> bytes:
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        change(pdf)
        pdf.save(out, **kw)
    return out.getvalue()


def test_what_is_said_about_a_file():
    data = standard()
    assert said(data) == {
        "Pages": "2", "Page size": "141 × 141 mm",
        "File size": f"{len(data) / 1024:.1f} KB ({len(data):,} bytes)",
        "Fonts": "Helvetica, Times-Roman", "Fast web view": "No",
        "Encrypted": "No"}


@pytest.mark.parametrize("w, h, unit, text", [
    (594.96, 841.92, "mm", "A4, 210 × 297 mm"), (842, 595, "mm", "A4 landscape, 297 × 210 mm"),
    (612, 792, "in", "Letter, 8.5 × 11 in"), (300, 500, "mm", "106 × 176 mm"), (300, 500.5, "pt", "300 × 500.5 pt")])
def test_page_sizes_have_names(w, h, unit, text):
    assert details.paper(w, h, unit) == text


def test_pages_of_several_sizes():
    def change(pdf):
        pdf.pages[0].mediabox = [0, 0, 595, 842]
        pdf.pages[1].mediabox = [0, 0, 595, 842]
        for _ in range(2):
            pdf.pages.append(pdf.pages[0])
        pdf.pages[1].obj.Rotate = 90                # a sheet that is shown turned
        pdf.pages[3].obj.UserUnit = 2               # one that is twice as large as its numbers say
    assert said(made(change))["Page size"] == (
        "A4, 210 × 297 mm (2 pages); A4 landscape, 297 × 210 mm (1 page); 420 × 594 mm (1 page)")


def test_the_turn_can_be_said_for_all_pages_together():
    def change(pdf):
        pdf.Root.Pages.Rotate = 270
        for p in pdf.pages:
            p.mediabox = [0, 0, 612, 792]
            del p.obj["/Rotate"]
    assert said(made(change), "in")["Page size"] == "Letter landscape, 11 × 8.5 in"


def test_what_only_some_files_have():
    def change(pdf):
        pdf.Root.Extensions = pikepdf.Dictionary(ADBE=pikepdf.Dictionary(
            BaseVersion=pikepdf.Name("/1.7"), ExtensionLevel=8))
        pdf.attachments["a.txt"] = b"hello"
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=[pikepdf.Dictionary(T="Name", FT=pikepdf.Name.Tx)])
        pdf.Root.OpenAction = pikepdf.Dictionary(S=pikepdf.Name.JavaScript, JS="1")
    got = said(made(change))
    assert {k: got[k] for k in ("Extension level", "Attachments", "Form fields", "JavaScript")} == {
        "Extension level": "8", "Attachments": "1", "Form fields": "Yes", "JavaScript": "Yes"}


def test_fast_web_view_ends_when_the_length_changes():
    data = made(lambda pdf: None, linearize=True)
    assert said(data)["Fast web view"] == "Yes"
    assert said(data + b"\n")["Fast web view"] == "No"


def test_an_encrypted_file():
    got = said(made(lambda pdf: None, encryption=pikepdf.Encryption(owner="x", user="", R=6)))
    assert got["Encrypted"] == "Yes, 256-bit" and got["Pages"] == "2"


@pytest.mark.parametrize("key, value", [
    ("MarkInfo", 5), ("AcroForm", "text"), ("Lang", 7), ("Names", 1), ("Version", "x"),
    ("OpenAction", [1]), ("MarkInfo", [1])])
def test_wrong_entries_do_no_harm(key, value):
    def change(pdf):
        pdf.Root[f"/{key}"] = value
        pdf.pages[0].obj.Rotate = "up"
        pdf.pages[1].obj.UserUnit = "big"
    got = said(made(change))
    assert got["Pages"] == "2" and "File size" in got


def test_the_command_line_says_it_too(tmp_path, capsys):
    path = tmp_path / "a.pdf"
    path.write_bytes(raw_pdf(b"BT /F1 12 Tf 20 20 Td (Hi) Tj ET"))
    assert cli.main(["show", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Pages: 1" in out and "Fonts: Helvetica, Helvetica-Bold" in out
    assert out.count("PDF version: ") == 1 and "Tagged" not in out and "Text language" not in out


def test_the_command_line_leaves_the_date_alone(tmp_path):
    def change(pdf):
        pdf.docinfo["/ModDate"] = "D:20200102030405Z"
        pdf.docinfo["/Title"] = "Old"
    source, path = tmp_path / "s.pdf", tmp_path / "a.pdf"
    source.write_bytes(made(lambda pdf: pdf.docinfo.__setitem__("/Title", "New")))
    for options, same in (((), True), (("--keep-date",), True), (("--update-date",), False)):
        path.write_bytes(made(change))
        assert cli.main(["import", str(path), "--from", str(source), "--fields", "Title",
                         *options]) == 0
        with pikepdf.open(path) as pdf:
            assert pdf.docinfo["/Title"] == "New"
            assert (pdf.docinfo["/ModDate"] == "D:20200102030405Z") is same


def test_the_second_end_that_word_writes_is_no_earlier_version():
    from conftest import raw_pdf

    from samesamepdf.details import earlier_versions
    data = raw_pdf(b"BT /F1 12 Tf 50 100 Td (x) Tj ET")
    at = int(data.rsplit(b"startxref", 1)[1].split()[0])
    word = data + b"\nxref\r\n0 0\r\ntrailer\r\n<</Size 9/Root 1 0 R/Prev %d>>\r\n" % at
    word += b"startxref\r\n%d\r\n%%%%EOF" % (len(data) + 1)
    assert earlier_versions(data) == earlier_versions(word) == 0
    changed = data + b"\n4 0 obj\n<<>>\nendobj\nxref\n4 1\n%010d 00000 n\r\ntrailer\n" \
        b"<</Size 9/Root 1 0 R/Prev %d>>\nstartxref\n%d\n%%%%EOF" % (
            len(data) + 1, at, len(data) + 21)
    assert earlier_versions(changed) == 1


def test_a_changed_word_file_holds_no_earlier_version_unless_it_is_kept():
    from conftest import raw_pdf

    from samesamepdf.details import earlier_versions
    from samesamepdf.document import Document
    data = raw_pdf(b"BT /F1 12 Tf 50 100 Td (Some text) Tj ET")
    at = int(data.rsplit(b"startxref", 1)[1].split()[0])
    word = data + b"\nxref\r\n0 0\r\ntrailer\r\n<</Size 9/Root 1 0 R/Prev %d>>\r\n" % at
    word += b"startxref\r\n%d\r\n%%%%EOF" % (len(data) + 1)
    for start in (data, word):
        doc = Document(start)
        doc.edit_text(0, 0, "Other text")
        assert earlier_versions(doc.output()) == 0
        assert earlier_versions(doc.output("append")) == 1
