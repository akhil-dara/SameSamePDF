"""Sample files are generated, so the repository holds no one's documents."""
import io
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import pikepdf
import pytest
from fontTools import subset
from fontTools.ttLib import TTFont as Font
from pikepdf import Array, Dictionary, Name, ObjectStreamMode
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ARIAL = Path("C:/Windows/Fonts/arial.ttf")
XMP = b"""<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:acme="http://example.com/acme/" xmp:CreatorTool="Tool A">
   <dc:title><rdf:Alt><rdf:li xml:lang="x-default">Old title</rdf:li></rdf:Alt></dc:title>
   <dc:creator><rdf:Seq><rdf:li>Ann</rdf:li><rdf:li>Bo</rdf:li></rdf:Seq></dc:creator>
   <xmp:ModifyDate>2020-01-02T03:04:05+05:30</xmp:ModifyDate>
   <acme:Ref>R-7</acme:Ref>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
""" + b" " * 600 + b'\n<?xpacket end="w"?>'


@pytest.fixture
def guessing(monkeypatch):
    """Rows as the spacing of the text suggests them. The app takes only what is sure, and offers this as a choice."""
    from samesamepdf.arrange import Work
    monkeypatch.setattr(Work, "guess", True)


@pytest.fixture(params=[False, True], ids=["sure", "guessing"])
def either(request, monkeypatch):
    """Both ways to find the row of a line of text: only what is sure, and what the spacing of the text suggests."""
    from samesamepdf.arrange import Work
    monkeypatch.setattr(Work, "guess", request.param)


def standard() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(400, 400), invariant=1)    # always the same date
    c.setTitle("Sample")
    c.setAuthor("Ann")
    c.setFont("Helvetica", 14)
    c.drawString(40, 350, "Statement for March (page one)")
    c.setFont("Times-Roman", 12)
    for y, t in ((300, "1,204.50"), (284, "98.10"), (268, "7,000.00")):
        c.drawRightString(300, y, t)
    c.drawCentredString(200, 230, "A centred heading")
    c.drawCentredString(200, 214, "with a longer second line")
    c.saveState()
    c.translate(370, 100)
    c.rotate(90)
    c.drawString(0, 0, "Rotated label 12")
    c.restoreState()
    c.drawString(40, 160, "Left cell")
    c.drawString(200, 160, "Right cell")
    c.showPage()
    c.drawString(40, 350, "Second page text")
    c.save()
    return buf.getvalue()


def operators() -> bytes:
    """Every text operator, split content streams, inline image, reused form."""
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(400, 300)).obj
    font = pdf.make_indirect(Dictionary(Type=Name.Font, Subtype=Name.Type1,
                                        BaseFont=Name.Helvetica, Encoding=Name.WinAnsiEncoding))
    fonts = Dictionary(F=font)
    form = pdf.make_stream(b"BT /F 10 Tf 10 10 Td (Inside a form) Tj ET", Type=Name.XObject,
                           Subtype=Name.Form, BBox=[0, 0, 200, 40],
                           Resources=Dictionary(Font=fonts))
    page.Resources = Dictionary(Font=fonts, XObject=Dictionary(X=form))
    page.Contents = pdf.make_indirect(Array([
        pdf.make_stream(b"BT /F 12 Tf 14 TL 50 250 Td (First \\(nested \\(x\\)\\) line) Tj "
                        b"(Second line here) ' 1 .5 (Third line here) \" (one ) Tj (two ) Tj "
                        b"[(th) -20 (ree) 30 ( four)] TJ ET % a comment (with text) Tj\n"),
        pdf.make_stream(b"q 20 0 0 20 300 200 cm BI /W 2 /H 2 /BPC 8 /CS /G ID \x00)EI\xff EI Q "
                        b"q BT /F 12 Tf 80 Tz 50 150 Td <4865782074657874> Tj ET Q "
                        b"q 1 0 0 1 50 60 cm /X Do Q\n")]))
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


@lru_cache
def arial():
    return Font(ARIAL)


@lru_cache
def arial_subset(chars: str) -> bytes:
    font = Font(ARIAL)
    for table in ("GSUB", "GPOS", "GDEF", "kern", "DSIG", "meta", "gasp"):
        if table in font:       # dropping these first makes subsetting quick
            del font[table]
    s = subset.Subsetter(subset.Options(retain_gids=True, notdef_outline=True, hinting=True))
    s.populate(unicodes=[ord(c) for c in chars])
    s.subset(font)
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def _patience() -> float:
    start, x = time.process_time(), 0
    for i in range(1_000_000):
        x += i * i % 7
    return 300 * max(time.process_time() - start, 0.05)


@contextmanager
def quick(share: float = 1):
    """A hostile file must not hold things up. What it may take depends on the computer, which can be
    slow, hot or busy, so its speed is measured before and after."""
    before, start = _patience(), time.process_time()
    yield
    took = time.process_time() - start
    assert took < share * max(before, _patience())


def raw_pdf(text: bytes, fonts=(b"Helvetica", b"Helvetica-Bold"), more=b"") -> bytes:
    """A one-page file written by hand around the given drawing commands. more: other resources."""
    refs = b"".join(b"/F%d %d 0 R" % (i, i + 5) for i in range(1, len(fonts) + 1))
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 300]/Contents 4 0 R"
            b"/Resources<</Font<<" + refs + b">>" + more + b">>>>",
            b"<</Length 5 0 R>>\nstream\n" + text + b"\nendstream", b"%d" % len(text)]
    objs += [b"<</Type/Font/Subtype/Type1/BaseFont/" + f + b"/Encoding/WinAnsiEncoding>>"
             for f in fonts]
    out, at = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        at.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    n = len(objs) + 1
    return (out + b"xref\n0 %d\n0000000000 65535 f \n" % n
            + b"".join(b"%010d 00000 n \n" % o for o in at)
            + b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (n, len(out)))


def paragraphs(justify=False) -> bytes:
    """A wrapped paragraph, set flush left or justified, then a list of short lines."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    rows = ["The committee met on Tuesday to review the", "budget for the whole year and agreed that all",
            "the spending plan should be published before", "the end of the month."]
    out, wide = b"BT /F1 12 Tf 14 TL 40 260 Td ", 245.0
    for i, r in enumerate(rows):
        gap = (wide - stringWidth(r, "Helvetica", 12)) / r.count(" ") if justify and i < 3 else 0
        out += b"%.4f Tw (%s) Tj T* " % (gap, r.encode())
    out += b"0 Tw T* (Milk) Tj T* (Bread and butter) Tj T* (Eggs) Tj T* "
    out += b"(A line with ) Tj /F2 12 Tf (words set in bold at the end) Tj /F1 12 Tf T* "
    return raw_pdf(out + b"(and a plain line that comes next.) Tj ET")


def spaced() -> bytes:
    """Kerned pairs, tracking and stretched word gaps, all stored as small moves.

    Stream lengths are separate objects written right after their streams.
    """
    text = (b"BT /F1 20 Tf 1 0 0 1 40 250 Tm [(A) 90 (V) 90 (A) 30 (T) 70 (A) 30 (R)] TJ "
            b"1 0 0 1 40 200 Tm [(o) -50 (p) -50 (e) -50 (n) -50 (e) -50 (d)] TJ "
            b"1 0 0 1 40 150 Tm [(one ) -200 (two ) -200 (six ) -200 (ten ) -200 (red)] TJ ET")
    return raw_pdf(text, (b"Helvetica",))


def arial_pdf(text: str, style: str, letters: str | None = None,
              measured: str | None = None) -> bytes:
    """One line set in an Arial subset, stored the way common programs do.

    word: compact codes with a map to glyphs; chrome: glyph numbers as codes;
    skia: the same, listing the letters that were left out with a width of 0;
    ranges: the same with widths given for whole ranges; simple: one-byte codes. letters: characters kept in the subset; measured: characters
    whose widths are listed, if not all.
    """
    full = arial()
    cmap = full.getBestCmap()
    chars = sorted(set(letters or text))
    gid = {c: full.getGlyphID(cmap[ord(c)]) for c in chars}
    width = {c: round(full["hmtx"][cmap[ord(c)]][0] * 1000 / 2048) for c in chars
             if c in (measured or chars)}
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(400, 200)).obj
    desc = pdf.make_indirect(Dictionary(
        Type=Name.FontDescriptor, FontName=Name("/ABCDEF+ArialMT"), Flags=32, Ascent=905,
        Descent=-212, CapHeight=716, ItalicAngle=0, StemV=80, FontBBox=[-665, -325, 2000, 1006],
        FontFile2=pdf.make_stream(arial_subset("".join(chars)))))
    if style == "simple":
        codes = {c: c.encode("cp1252") for c in chars}
        lo, hi = min(codes.values())[0], max(codes.values())[0]
        by = {v[0]: width.get(c, 0) for c, v in codes.items()}
        font = Dictionary(Type=Name.Font, Subtype=Name.TrueType, BaseFont=Name("/ABCDEF+ArialMT"),
                          Encoding=Name.WinAnsiEncoding, FirstChar=lo, LastChar=hi,
                          Widths=[by.get(i, 0) for i in range(lo, hi + 1)], FontDescriptor=desc)
    else:
        cid = {c: i + 1 if style == "word" else gid[c] for i, c in enumerate(chars)}
        codes = {c: v.to_bytes(2, "big") for c, v in cid.items()}
        d = Dictionary(Type=Name.Font, Subtype=Name.CIDFontType2, FontDescriptor=desc, DW=1000,
                       BaseFont=Name("/ABCDEF+ArialMT"), CIDToGIDMap=Name.Identity,
                       CIDSystemInfo=Dictionary(Registry="Adobe", Ordering="Identity",
                                                Supplement=0),
                       W=Array([x for c in width for x in (cid[c], Array([width[c]]))]))
        if style == "skia":
            by = {g: width[c] for c, g in gid.items()}
            d.W = Array([0, Array([by.get(g, 0) for g in range(300)])])
        if style == "ranges":
            w, start = [], 0
            for g, c in sorted((g, c) for c, g in gid.items()):
                w += ([start, g - 1, 0] if g > start else []) + [g, g, width[c]]
                start = g + 1
            d.W = Array([*w, start, 299, 0])
        if style == "word":
            d.CIDToGIDMap = pdf.make_stream(
                b"\0\0" + b"".join(gid[c].to_bytes(2, "big") for c in chars))
        rows = "".join(f"<{codes[c].hex()}> <{ord(c):04x}>\n" for c in chars)
        font = Dictionary(
            Type=Name.Font, Subtype=Name.Type0, BaseFont=Name("/ABCDEF+ArialMT"),
            Encoding=Name("/Identity-H"), DescendantFonts=[pdf.make_indirect(d)],
            ToUnicode=pdf.make_stream((
                "/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
                "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
                f"{len(chars)} beginbfchar\n{rows}endbfchar\nendcmap end end").encode()))
    page.Resources = Dictionary(Font=Dictionary(F=pdf.make_indirect(font)))
    show = b"".join(codes[c] for c in text).hex().encode()
    page.Contents = pdf.make_stream(b"BT /F 13 Tf 40 150 Td <" + show + b"> Tj ET")
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def embedded() -> bytes:
    pdfmetrics.registerFont(TTFont("Arial", str(ARIAL)))
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(400, 200), invariant=1)
    c.setFont("Arial", 13)
    c.drawString(40, 150, "Embedded sample 2024")
    c.save()
    return buf.getvalue()


def resave(data: bytes, **kw) -> bytes:
    buf = io.BytesIO()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.save(buf, fix_metadata_version=False, **kw)
    return buf.getvalue()


def with_xmp(data: bytes) -> bytes:
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.Root.Metadata = pdf.make_stream(XMP, Type=Name.Metadata, Subtype=Name.XML)
        pdf.trailer.Info = pdf.make_indirect(Dictionary(
            Title="Sample", Author="Ann", Department="Sales", ModDate="D:20200102030405+05'30'"))
        buf = io.BytesIO()
        pdf.save(buf, compress_streams=False, fix_metadata_version=False)
        return buf.getvalue()


VARIANTS = {
    "table": {},
    "objstm": dict(object_stream_mode=ObjectStreamMode.generate),
    "linear": dict(linearize=True),
    "linear-objstm": dict(linearize=True, object_stream_mode=ObjectStreamMode.generate),
    "plain": dict(compress_streams=False, object_stream_mode=ObjectStreamMode.disable),
}


@pytest.fixture(params=VARIANTS)
def variant(request):
    return lambda data: resave(data, **VARIANTS[request.param])


ROWS = (("Item", "Qty", "Price"), ("Paper", "10", "4.50"), ("Pens", "2", "12.90"),
        ("Lamp", "1", "39.00"))


def table(rules="all", rows=ROWS, step=20, tagged=False, under="Text below") -> bytes:
    """A table with lines around every row, or only above and below the rows ("ends").

    tagged: with the structure that word processors write.
    """
    out, y, number = [b"0.5 w"], 270, 0
    if rules == "all":
        out.append(b"40 %d m 300 %d l S" % (y + 14, y + 14))
    else:
        out.append(b"40 %d m 300 %d l S 40 %d m 300 %d l S" % (y + 14, y + 14, y - 6, y - 6))
    for k, cells in enumerate(rows):
        for x, text in zip((50, 150, 230), cells):
            show = b"BT /F1 10 Tf %d %d Td (%s) Tj ET" % (x, y, text.encode())
            out.append(b"/P<</MCID %d>>BDC %s EMC" % (number, show) if tagged else show)
            number += 1
        if rules == "all" or k == len(rows) - 1:
            out.append(b"40 %d m 300 %d l S" % (y - 6, y - 6))
        y -= step
    show = b"BT /F1 10 Tf 50 %d Td (%s) Tj ET" % (y - 20, under.encode())
    out.append(b"/P<</MCID %d>>BDC %s EMC" % (number, show) if tagged else show)
    data = raw_pdf(b"\n".join(out))
    if not tagged:
        return data
    with pikepdf.open(io.BytesIO(data)) as pdf:
        page, owners = pdf.pages[0].obj, []

        def element(kind, parent, *marks):
            e = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name("/" + kind), P=parent,
                                             Pg=page, K=pikepdf.Array(marks)))
            if "/S" in parent or "/ParentTree" in parent:
                parent.K.append(e)
            owners.extend([e] * len(marks))
            return e

        root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot, K=pikepdf.Array(),
                                            ParentTree=Dictionary()))
        body, number = element("Document", root), 0
        grid = element("Table", body)
        for cells in rows:
            line = element("TR", grid)
            for _ in cells:
                element("P", element("TD", line), number)
                number += 1
        element("P", body, number)
        root.ParentTree = pdf.make_indirect(Dictionary(Nums=[0, pikepdf.Array(owners)]))
        page.StructParents, pdf.Root.StructTreeRoot = 0, root
        pdf.Root.MarkInfo = Dictionary(Marked=True)
        buf = io.BytesIO()
        pdf.save(buf)
    return buf.getvalue()


def photo(width=60, height=30, color=(200, 30, 30), kind="JPEG", **more) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    mode = "RGBA" if len(color) == 4 else "RGB"
    Image.new(mode, (width, height), color).save(buf, kind, **more)
    return buf.getvalue()


def pictured(pages=1, box=(50, 200, 120, 60), kind="JPEG", **more) -> bytes:
    """Pages that all show the same picture, with a line of text on each."""
    from reportlab.lib.utils import ImageReader
    buf, x = io.BytesIO(), ImageReader(io.BytesIO(photo(kind=kind, **more)))
    c = canvas.Canvas(buf, pagesize=(400, 400), invariant=1)
    for n in range(pages):
        c.drawImage(x, *box, mask="auto")
        c.drawString(50, 100, f"Page {n + 1} with a picture")
        c.showPage()
    c.save()
    return buf.getvalue()
