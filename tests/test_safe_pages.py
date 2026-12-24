"""Pages that are made to mislead: what is moved or deleted takes nothing else along."""
import contextlib
import io

import pikepdf
import pytest
from conftest import quick, raw_pdf
from pikepdf import Array, Dictionary, Name

from samesamepdf import metadata, tags
from samesamepdf.arrange import SAID, key_of
from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.flow import paragraph
from samesamepdf.objects import MIXED, UNKNOWN, scene
from samesamepdf.rawpdf import DamagedPdf, take
from samesamepdf.verify import compare

NOTE = b" BT /F1 12 Tf 60 40 Td (Pay 100) Tj ET"


def build(content, box=(400, 300), **more):
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=box).obj
    page.Resources = Dictionary(
        Font=Dictionary(F1=Dictionary(Type=Name.Font, Subtype=Name.Type1, BaseFont=Name.Helvetica,
                                      Encoding=Name.WinAnsiEncoding)),
        XObject=Dictionary(), Properties=Dictionary())
    page.Contents = pdf.make_stream(content)
    for name, make in more.items():
        page.Resources.XObject[f"/{name}"] = make(pdf)
    return pdf, page


def opened(pdf):
    buf = io.BytesIO()
    pdf.save(buf)
    return Document(buf.getvalue())


def made(content, **more):
    return opened(build(content, **more)[0])


def dot(pdf):
    return pdf.make_stream(b"\xd0\x20\x20", Type=Name.XObject, Subtype=Name.Image, Width=1, Height=1,
                           ColorSpace=Name.DeviceRGB, BitsPerComponent=8)


def first(doc, kind=None):
    return key_of(next(i for i in scene(doc, 0).items if kind in (None, i.kind)))


def line(doc, text):
    found = next(ln for ln in doc.page_text(0).lines if text in ln.text)
    return doc._place(0, found.index), found.text


def clean(doc):
    rep = compare(doc.base, doc.output(), doc.state.touched, shared=doc.shared_changes())
    assert rep.clean, (rep.outside, rep.problems, rep.unsure)


def content(doc):
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        return pdf.pages[0].Contents.read_bytes()


def everything(doc):
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        return b"\n".join(
            o.stream_dict.unparse(resolved=True) + o.read_bytes() if isinstance(o, pikepdf.Stream)
            else o.unparse(resolved=True) for o in pdf.objects if isinstance(o, pikepdf.Object))


# -- settings between the parts of a drawing

@pytest.mark.parametrize("inside", [b"0 g", b"/G gs", b"1 0 0 rg", b"q", b"Q", b"2 0 0 2 0 0 cm",
                                    b"0 Tr", b"/Im Do", b"/F1 30 Tf", b"0.2 0.4 0.9 rg % x\n"])
@pytest.mark.parametrize("act", ["remove", "move", "copy", "resize"])
def test_a_frame_does_not_take_the_colour_of_the_next_text_along(inside, act):
    doc = made(b"0 g 1 g 0.5 w 30 100 340 150 re " + inside + b" S" + NOTE, Im=dot)
    how = {"key": first(doc, "box"), "box": (30, 100, 200, 200)} if act == "resize" else {
        "keys": [first(doc, "box")], **({} if act == "remove" else {"dy": 9.0})}
    with pytest.raises(EditError, match=MIXED[:40]):
        doc.arrange(act, 0, **how)
    assert doc.output() == doc.base and not doc.steps


def test_a_mark_between_the_parts_of_a_drawing_is_no_setting():
    doc = made(b"0.5 w /Artifact BMC 30 100 340 150 re EMC S" + NOTE)
    doc.arrange("remove", 0, keys=[first(doc)])
    assert not scene(doc, 0).items and content(doc).count(b"EMC") == 1
    clean(doc)


def test_settings_that_end_with_the_drawing_do_not_matter():
    doc = made(b"q 30 100 340 150 re 1 0 0 RG S Q" + NOTE)
    doc.arrange("remove", 0, keys=[first(doc)])
    assert not scene(doc, 0).items
    clean(doc)


# -- what cannot be read

def odd_block(pdf):
    return pdf.make_stream(b"0 0 1 rg 5 5 50 50 re f", Type=Name.XObject, Subtype=Name.Form,
                           BBox=[0, 0, 400, 300], Matrix=[1])


@pytest.mark.parametrize("inner", [
    b"/Fm Do", b"100 100 %\n120 80 re f", b"/Gone Do", b"/Fm % x\n Do"],
    ids=["a short matrix", "a remark among numbers", "a name without a thing", "both"])
def test_a_frame_goes_alone_if_something_beside_it_cannot_be_read(inner):
    doc = made(b"q 0.5 w 40 60 300 200 re S " + inner + b" Q" + NOTE, Fm=odd_block)
    assert scene(doc, 0).unknown[0].held == UNKNOWN
    doc.arrange("remove", 0, keys=[first(doc, "box")])
    assert inner in content(doc) and b"300 200 re" not in content(doc)
    clean(doc)


def test_a_picture_with_a_remark_before_its_operator_is_seen():
    doc = made(b"q 0.5 w 40 60 300 200 re S q 120 0 0 80 100 100 cm /Im%\nDo Q Q" + NOTE, Im=dot)
    assert [i.kind for i in scene(doc, 0).items] == ["box", "picture"]
    doc.arrange("remove", 0, keys=[first(doc, "box")])
    assert [i.kind for i in scene(doc, 0).items] == ["picture"]
    clean(doc)


def test_the_text_of_a_remark_is_never_run():
    doc = made(b"BT /F1 12 Tf 14 TL 60 214 Td 0 0 % () Tj 1 0 0 rg /Im Do\n<48656C6C6F> \" ET"
               + NOTE, Im=dot)
    doc.arrange("copy", 0, lines=[line(doc, "Hello")], dx=50.0, dy=-60.0)
    assert content(doc).count(b"/Im Do") == 1 and not scene(doc, 0).items
    clean(doc)


def test_a_page_that_takes_apart_the_name_of_a_tag_keeps_it_whole():
    pdf, page = build(b"/P%x<<\n<</MCID 0>>BDC BT /F1 12 Tf 60 214 Td (Hello) Tj ET EMC" + NOTE)
    tagged(pdf, page, ["Hello"])
    doc = opened(pdf)
    doc.arrange("copy", 0, lines=[line(doc, "Hello")], dx=0.0, dy=-60.0)
    assert b"/P<</MCID 1>>BDC" in content(doc)
    clean(doc)


# -- links and notes

@pytest.mark.parametrize("rect, goes", [
    ((0, 0, 400, 300), False), ((146, 147, 254, 153), True), ((190, 100, 210, 200), False)])
def test_only_a_link_that_lies_on_what_moves_goes_along(rect, goes):
    pdf, page = build(b"1 w 150 150 m 250 150 l S" + NOTE)
    page.Annots = Array([pdf.make_indirect(Dictionary(
        Type=Name.Annot, Subtype=Name.Link, Rect=list(rect), Border=[0, 0, 0]))])
    doc = opened(pdf)
    doc.arrange("move", 0, keys=[first(doc)], dx=0.0, dy=-25.0)
    with pikepdf.open(io.BytesIO(doc.output())) as saved:
        now = [round(float(v)) for v in saved.pages[0].Annots[0].Rect]
    assert now == [rect[0], rect[1] - 25 * goes, rect[2], rect[3] - 25 * goes]
    clean(doc)


# -- the structure of tagged files

def tagged(pdf, page, said, kids=None, **more):
    """One paragraph for each text, marked 0, 1 and so on."""
    root = pdf.make_indirect(Dictionary(Type=Name.StructTreeRoot))
    top = pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.Document, P=root))
    paras = [pdf.make_indirect(Dictionary(Type=Name.StructElem, S=Name.P, P=top, Pg=page, K=k,
                                          **more)) for k, _ in enumerate(said)]
    top.K = Array(paras)
    root.K = top
    root.ParentTree = pdf.make_indirect(Dictionary(Nums=[0, Array(paras)]))
    page.StructParents = 0
    pdf.Root.StructTreeRoot = root
    return top, paras


def marked(*texts):
    return b"\n".join(b"/P<</MCID %d>>BDC BT /F1 12 Tf 60 %d Td (%s) Tj ET EMC" % (
        k, 200 - 40 * k, t.encode()) for k, t in enumerate(texts))


@pytest.mark.parametrize("other", ["page", "font", "stream", "brother"])
def test_only_what_belongs_to_deleted_text_is_deleted(other):
    pdf, page = build(marked("Goes away", "Stays here"))
    top, (one, two) = tagged(pdf, page, ["Goes away", "Stays here"])
    pdf.add_blank_page()
    target = {"page": lambda: pdf.pages[1].obj, "font": lambda: pdf.make_indirect(
        Dictionary(Type=Name.Font, S=Name.P)), "brother": lambda: two,
        "stream": lambda: pdf.make_stream(b"important", S=Name.Span, P=one)}[other]()
    one.K = Array([0, target])
    doc = opened(pdf)
    doc.arrange("remove", 0, lines=[line(doc, "Goes away")])
    with pikepdf.open(io.BytesIO(doc.output())) as saved:
        assert len(saved.pages) == 2 and saved.pages[1].obj.Type == Name.Page
        kids = saved.Root.StructTreeRoot.K.K
        held = [k for e in kids for k in (e.K if isinstance(e.K, Array) else [e.K])]
        assert all(v is not None for v in held)
        if other == "stream":
            assert any(isinstance(v, pikepdf.Stream) and v.read_bytes() == b"important"
                       for v in held)
    clean(doc)


@pytest.mark.parametrize("where", ["inline", "element", "only child", "around"])
def test_deleted_text_is_not_left_for_reading_it_aloud(where):
    secret = "IBAN DE12 3456"
    texts = (secret,) if where == "only child" else (secret, "Stays here")
    code = marked(*texts)
    if where == "inline":
        code = code.replace(b"<</MCID 0>>", b"<</MCID 0/ActualText(IBAN DE12 3456)>>")
    pdf, page = build(code + NOTE)
    top, paras = tagged(pdf, page, texts)
    if where in ("element", "only child"):
        paras[0].ActualText = secret
    if where == "around":
        top.Alt = f"A letter with {secret} in it"
    doc = opened(pdf)
    plan = doc.arrange("remove", 0, lines=[line(doc, "IBAN")])
    left = secret.encode() in everything(doc)
    assert left == (where == "around") == (plan.left == SAID)
    clean(doc)


def test_a_list_of_names_with_the_text_is_reported():
    pdf, page = build(marked("IBAN DE12", "Stays").replace(b"<</MCID 0>>", b" /M0 "))
    page.Resources.Properties.M0 = Dictionary(MCID=0, ActualText="IBAN DE12")
    doc = opened(pdf)
    assert doc.arrange("remove", 0, lines=[line(doc, "IBAN")]).left == SAID


def test_moved_text_keeps_what_is_read_aloud():
    pdf, page = build(marked("IBAN DE12", "Stays"))
    _, paras = tagged(pdf, page, ("IBAN DE12", "Stays"))
    paras[0].ActualText = "I B A N"
    doc = opened(pdf)
    plan = doc.arrange("move", 0, lines=[line(doc, "IBAN")], dx=30.0, dy=5.0)
    assert not plan.left and b"I B A N" in everything(doc)


@pytest.mark.parametrize("how", ["reference", "kids", "elements"])
def test_a_structure_that_leads_in_circles_ends(how):
    pdf, page = build(marked("One", "Two"))
    top, paras = tagged(pdf, page, ("One", "Two"))
    if how == "reference":
        root = pdf.Root.StructTreeRoot
        a, b = pdf.make_indirect(Array([])), pdf.make_indirect(Dictionary())
        b.Kids = Array([b, b, b])
        a.append(b)
        root.ParentTree = pdf.make_indirect(Dictionary(Kids=Array([b])))
    elif how == "kids":
        pdf.Root.StructTreeRoot.ParentTree.Kids = Array([pdf.Root.StructTreeRoot.ParentTree] * 3)
        del pdf.Root.StructTreeRoot.ParentTree["/Nums"]
    else:
        paras[0].K = Array([0, paras[1], paras[0]])
        paras[1].K = Array([1, paras[0], paras[1]])
        paras[1].P = paras[0]
        paras[0].P = paras[1]
    doc = opened(pdf)
    with quick():
        try:
            doc.arrange("remove", 0, lines=[line(doc, "One")])
        except EditError:
            pass


# -- pages that would take very long

def many(kind):
    if kind == "open blocks":
        return b"q " * 40_000 + b"1 0 0 RG 10 10 m 90 10 l S " * 60_000
    if kind == "blocks":
        return b"q Q " * 400_000 + b"10 10 m 90 10 l S"
    if kind == "shapes":
        return b"".join(b"%d %d m %d %d %d %d %d %d c S " % (
            v := 10 + k % 300, 20, v + 5, 40, v + 9, 60, v + 3, 90) for k in range(5_900))
    if kind == "joining lines":
        return b"BT /F1 9 Tf 20 106 Td (A row) Tj ET 0.5 w " + b"".join(
            b"%d %d m %d %d l S " % (x, y, x + 1, y) for y in (100, 120) for x in (
                *range(0, 5800, 8), *range(4, 5800, 8)))
    if kind == "same words":
        return b"".join(b"BT /F1 1 Tf %d %d Td (a) Tj ET " % (5 + 3 * (k % 130), 105 + 2 * (k // 130))
                        for k in range(3000)) + b"10 10 m 90 10 l S"
    return b"BT /F1 6 Tf 10 280 Td " + b"0 -7 Td (Some words in a line) Tj " * 38 + b"ET " + b"".join(
        b"%d %d m %d %d l S " % (k % 390, k % 290, k % 390 + 1, k % 290 + 3) for k in range(50_000))


@pytest.mark.parametrize("kind", ["open blocks", "blocks", "shapes", "joining lines", "same words",
                                  "lines between text"])
def test_a_page_made_to_take_very_long_does_not(kind):
    doc = made(many(kind) + NOTE)
    with quick():
        found = scene(doc, 0)
        if found.items and not found.full:
            act = "add_row" if kind == "joining lines" else "move"
            how = {"key": first(doc)} if act == "add_row" else {
                "keys": [first(doc)], "lines": [line(doc, "a")] if kind == "same words" else []}
            try:
                doc.arrange(act, 0, **how, **({} if act == "add_row" else {"dy": 0.5}))
            except EditError:
                pass
        if kind == "lines between text":
            with contextlib.suppress(EditError):
                doc.edit_flow(0, 0, "Some words in a line that is longer")


def behind(kind):
    """Text whose background takes long to tell, if every box is held against every other one."""
    size, rows = 9, [280 - 10 * k for k in range(6)]
    text = b"BT /F1 9 Tf " + b" ".join(b"1 0 0 1 40 %d Tm (Line %02d of this text is as wide as all others) Tj" % (y, k)
                                       for k, y in enumerate(rows)) + b" ET\n"
    if kind == "a colour without end":
        return text + b"/DeviceGray cs " + b"1 " * 300_000 + b"scn " + b"1 1 9 9 re f " * 100
    if kind == "a number without end":
        return text + b"0." + b"5" * 300_000 + b" g " + b"1 1 9 9 re f " * 100
    if kind == "one edge many times":
        return text + b"0 0 1 rg " + b"".join(
            b"1 1 398 %g re f " % (y + 4) * 1999 + b"1 %g 398 90 re f " % (y + 5.5) for y in rows[1:])
    return text + b"".join(b"0 0 .%03d rg 1 1 398 %g re f " % (k % 1000, 210 + k * 0.008) for k in range(size * 1000))


@pytest.mark.parametrize("kind", ["a colour without end", "a number without end", "one edge many times", "many colours"])
def test_what_lies_behind_the_text_is_told_quickly(kind):
    doc = made(behind(kind) + NOTE)
    with quick(1 / 4):
        pt = doc.page_text(0)
        for _ in range(10):                 # it is asked for with every letter that is typed
            for k in range(len(pt.lines)):
                paragraph(pt.lines, k)
        assert len(pt.lines) > 5 or pt.problem


def test_a_drawing_takes_no_more_room_for_its_colour():
    """All that is kept for each drawing is where it is. What they have in common is kept once."""
    pt = made(b"0 0 9 9 re f Q " * 500 + NOTE).page_text(0)
    first, last = pt.drawings[0], pt.drawings[-3]
    assert len(pt.drawings) > 400 and all(a is b for a, b in zip(first[3:], last[3:]))


def test_blocks_that_draw_each_other_many_times_are_opened_once(monkeypatch):
    from samesamepdf import objects
    opened_, real = [], objects._only_a_picture
    monkeypatch.setattr(objects, "_only_a_picture", lambda x: opened_.append(1) or real(x))

    def unit(pdf):
        return pdf.make_stream(b" " * 5000 + b"0 0 1 1 re f", Type=Name.XObject, Subtype=Name.Form,
                               BBox=[0, 0, 1, 1])
    doc = made(b"q 20 0 0 20 50 50 cm /Fm Do Q " * 400 + NOTE, Fm=unit)
    assert scene(doc, 0).items and len(opened_) == 1


def test_drawings_nested_too_deeply_are_refused():
    doc = made(b"q " * 1500 + b"10 10 m 90 10 l S 20 20 m 90 20 l S " + b"Q " * 1500 + NOTE)
    for act, how in (("move", {"dy": 5.0}), ("copy", {"dy": 5.0}), ("remove", {})):
        try:
            doc.arrange(act, 0, keys=[first(doc)], **how)
            clean(doc)
            doc.undo()
        except EditError as exc:
            assert "too deeply" in str(exc)
    assert doc.output() == doc.base


def test_the_limits_of_the_structure_are_far_above_what_real_files_need():
    assert tags.MOST_STEPS >= 100_000 and tags.MOST_READ >= 16 << 20


def test_a_damaged_stream_whose_bytes_are_no_text_is_only_damaged():
    """The message about it quotes such a byte, and is no text either."""
    def damage(stream):
        stream.write(b"41 \xa9\xa9>", filter=pikepdf.Name.ASCIIHexDecode)
    with pikepdf.open(io.BytesIO(raw_pdf(b"BT /F1 12 Tf 50 100 Td (Some text) Tj ET"))) as pdf:
        pdf.Root.Extra = pdf.make_stream(b"")
        damage(pdf.Root.Extra)
        whole = io.BytesIO()
        pdf.save(whole)
        damage(pdf.pages[0].obj.Contents)
        page = io.BytesIO()
        pdf.save(page)
    with pikepdf.open(io.BytesIO(whole.getvalue())) as pdf, pytest.raises(DamagedPdf):
        take(pdf.Root.Extra, 1000)
    clean, _ = metadata.scrub(whole.getvalue())     # it stays, as nobody can read it
    assert Document(clean).page_text(0).lines[0].text == "Some text"
    for data in (page.getvalue(), metadata.scrub(page.getvalue())[0]):
        with contextlib.suppress(DamagedPdf):
            assert not Document(data).page_text(0).lines
