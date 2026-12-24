"""A copy looks like its original, and what could not look the same elsewhere stays where it is."""
import io
import re
import tracemalloc

import numpy as np
import pikepdf
import pytest
from conftest import quick, raw_pdf, table
from pikepdf import Array, Dictionary, Name
from PIL import Image
from test_objects import clean, key_of, spot, things

from samesamepdf import pictures, render
from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.objects import scene

FREE = b" BT 0 Tr 0 g /F1 12 Tf 50 30 Td (Free words) Tj ET"
OUTLINED = b"BT /F1 40 Tf 2 Tr 1 0 0 RG 1 w .8 g 50 200 Td (Outlined) Tj ET"
BLOCK = b"q /GS1 gs /Fm0 Do Q" + FREE


def page(content, change=None, streams=None) -> Document:
    """A page. change: adds to its resources. streams: its content, if it is stored in parts."""
    with pikepdf.open(io.BytesIO(raw_pdf(content))) as pdf:
        if change:
            change(pdf, pdf.pages[0].Resources)
        if streams:
            pdf.pages[0].Contents = Array([pdf.make_stream(s) for s in streams])
        buf = io.BytesIO()
        pdf.save(buf)
    return Document(buf.getvalue())


def form(pdf, content, **more):
    return pdf.make_stream(content, Type=Name.XObject, Subtype=Name.Form, BBox=[0, 0, 400, 300], **more)


def picture(data, box):
    x0, y0, x1, y1 = (round(2 * v) for v in box)
    return np.asarray(render.image(render.open_pdf(data)[0], 2)).astype(int)[600 - y1:600 - y0, x0:x1, :3]


def alike(doc, box=(45, 188, 300, 245), dy=-90) -> bool:
    """Whether what is there now, this far away, looks like the original did."""
    old = picture(doc.base, box)
    new = picture(doc.output(), (box[0], box[1] + dy, box[2], box[3] + dy))
    assert (old.min(axis=2) < 200).sum() > 40       # there is something to see
    return (abs(old - new).max(axis=2) > 60).sum() < 12


def copied(doc, text, dy=-90, what="copy"):
    doc.arrange(what, 0, keys=[], lines=[spot(doc, text)], dx=0, dy=dy)


# -- outlines

@pytest.mark.parametrize("content", [
    b"q [3 2] 0 d 40 290 m 300 290 l S Q " + OUTLINED,
    b"BT /F1 12 Tf 50 270 Td (Conseil d'administration) Tj ET " + OUTLINED,
    b"[] 0.0 d q 2 0 0 2 0 0 cm 0 90 200 40 re W n 1 0 0 RG 1 w BT /F1 20 Tf 1 Tr 25 100 Td (Outlined) Tj ET "
    b"150 125 m 160 125 l S Q",
    b"3.8637 M " + OUTLINED,
    b"1 0 0 RG 0 1 0 SC BT 1 Tr 1 w /F1 40 Tf 50 200 Td (Outlined) Tj ET",
    b".4 SC BT 1 Tr 1 w /F1 40 Tf 50 200 Td (Outlined) Tj ET 1 0 0 RG",
    b"BT /F1 40 Tf 2 Tr [3 2] 0 d 1 0 0 RG 1 w .8 g 50 200 Td (Outlined) Tj ET [] 0 d"],
    ids=["dashed line before", "words before", "solid", "mitre", "RG and SC", "SC alone", "dashes"])
def test_outlined_text_can_be_copied_whatever_stands_around_it(content):
    doc = page(content + FREE)
    copied(doc, "Outlined")
    clean(doc)
    assert alike(doc)


def test_outlined_text_of_a_block_and_of_a_table_can_be_copied():
    def change(pdf, res):
        res.XObject = Dictionary(Fm0=form(pdf, OUTLINED, Resources=Dictionary(Font=res.Font)))
    doc = page(b"/Fm0 Do" + FREE, change)
    copied(doc, "Outlined")
    clean(doc)
    assert alike(doc)
    with pikepdf.open(io.BytesIO(table())) as pdf:
        bold = re.sub(rb"BT (/F1 10 Tf \d+ \d+ Td .*?) ET", rb"BT 2 Tr .3 w 0 g 0 G \1 0 Tr ET",
                      pdf.pages[0].Contents.read_bytes())
    doc = page(b"q [3 2] 0 d 40 15 m 300 15 l S Q " + bold)
    doc.arrange("add_row", 0, line=spot(doc, "Pens"))
    clean(doc)


def test_a_name_of_the_page_can_mean_another_colour_in_a_block():
    def change(pdf, res):
        lab = Array([Name.Lab, Dictionary(WhitePoint=[0.95, 1, 1.09], Range=[-100, 100, -100, 100])])
        res.ColorSpace = Dictionary(Cs1=Name.DeviceRGB)
        res.XObject = Dictionary(Fm0=form(pdf, b"BT 1 Tr /F1 40 Tf 50 200 Td (Outlined) Tj ET", Resources=Dictionary(
            Font=res.Font, ColorSpace=Dictionary(Cs1=lab))))
    for dash in b"", b"[] 0 d ":
        doc = page(dash + b"/Cs1 CS 1 0 0 SCN 1 w /Fm0 Do 0 G" + FREE, change)
        with pytest.raises(EditError, match="outline of this text"):
            copied(doc, "Outlined")
        copied(doc, "Outlined", what="move")        # there it keeps the colour that is set
        clean(doc)
        assert alike(doc)


@pytest.mark.parametrize("content", [
    b".6 sc BT /F1 40 Tf 50 200 Td (Coloured) Tj 0 0 1 rg ET",
    b"1 0 0 rg 0 .5 0 sc BT /F1 40 Tf 50 200 Td (Coloured) Tj 0 g ET",
    b"0 1 1 0 k 1 0 0 0 scn BT /F1 40 Tf 50 200 Td (Coloured) Tj 0 g ET",
    b"/DeviceRGB cs 0 .5 0 sc BT /F1 40 Tf 50 200 Td (Coloured) Tj 0 g ET"],
    ids=["sc", "rg and sc", "k and scn", "cs and sc"])
def test_a_colour_without_the_name_of_its_kind_is_copied(content):
    doc = page(content + FREE)
    copied(doc, "Coloured")
    clean(doc)
    assert alike(doc)


@pytest.mark.parametrize("content", [
    b"[ 1 0 0 RG ] 0 d ", b"<< /A 1 0 0 RG >> 0 0 1 RG 5 w << /A 1 0 0 RG >> ", b"[3 2 0 d ] 0 d ",
    b"[[3 2] 0 d ] 0 d ", b"(Q EMC ET \\) ]) 1 0 0 RG ", b"1 0 0 % ] Q ET\n RG ", b"[ 1 2 ] 1 0 0 RG "])
def test_instructions_in_a_list_are_none(content):
    """No viewer follows them, so a copy that did would look different."""
    doc = page(content + b"BT /F1 40 Tf 2 Tr 1 w .8 g 50 200 Td (Outlined) Tj ET" + FREE)
    try:
        copied(doc, "Outlined")
    except EditError:
        return
    clean(doc)
    assert alike(doc)


# -- masks

def masked(content, group=True):
    """GS1 is a mask that shows what lies from 190 to 220, and GS0 takes it off. Fm0 is the content."""
    def change(pdf, res):
        shape = form(pdf, b"1 g 40 190 260 30 re f", Group=Dictionary(S=Name.Transparency, CS=Name.DeviceGray))
        res.ExtGState = Dictionary(GS0=Dictionary(SMask=Name("/None")),
                                   GS1=Dictionary(SMask=Dictionary(S=Name.Luminosity, G=shape)))
        more = {"Group": Dictionary(S=Name.Transparency)} if group else {}
        res.XObject = Dictionary(Fm0=form(pdf, content, Resources=Dictionary(
            Font=res.Font, ExtGState=res.ExtGState), **more))
    return change


@pytest.mark.parametrize("group", [True, False])
@pytest.mark.parametrize("own", [b"", b"/GS0 gs "])
def test_a_mask_lies_on_a_whole_block_whatever_is_set_in_it(own, group):
    words = own + b"BT /F1 20 Tf 50 200 Td (Masked words) Tj ET 1 0 0 rg 250 195 30 20 re f"
    doc = page(BLOCK, masked(words, group))
    box = {"keys": [key_of(things(doc, "box")[0])], "lines": []}
    for what in ("move", "copy"):
        for chosen in box, {"keys": [], "lines": [spot(doc, "Masked")]}:
            with pytest.raises(EditError, match="A mask lies on it"):
                doc.arrange(what, 0, **chosen, dx=0, dy=-90)
    copied(doc, "Free", dy=60)          # the mask ends with the block
    clean(doc)


@pytest.mark.parametrize("content", [
    b"BT /F1 20 Tf 50 250 Td (Header) Tj /GS1 gs /F1 12 Tf 0 -50 Td (Masked) Tj ET /GS0 gs",
    b"/Artifact BMC BT /F1 20 Tf 50 250 Td (Header) Tj ET /GS1 gs 1 0 0 rg 40 190 200 30 re f EMC /GS0 gs",
    b"q BT 0 g /F1 20 Tf 50 250 Td (Header) Tj 7 Tr 0 -60 Td (Cut) Tj ET 1 0 0 rg 40 180 200 30 re f Q"],
    ids=["mask in the text", "mask in the tag", "letters"])
def test_a_copy_is_written_where_it_can_be_seen(content):
    doc = page(content + FREE, masked(b""))
    copied(doc, "Header", dy=-120)
    clean(doc)
    assert alike(doc, (45, 245, 200, 270), -120)


# -- layers

def layered(content, streams=None):
    def change(pdf, res):
        layer = pdf.make_indirect(Dictionary(Type=Name.OCG, Name="Layer"))
        res.Properties, res.ExtGState = Dictionary(MC0=layer), Dictionary(Half=Dictionary(ca=0.5))
        pdf.Root.OCProperties = Dictionary(OCGs=[layer], D=Dictionary(Order=[layer], OFF=[]))
    return page(content, change, streams)


def dark(data, box, off=False) -> int:
    """How much is drawn in an area of the page. off: without the layer."""
    if off:
        with pikepdf.open(io.BytesIO(data)) as pdf:
            pdf.Root.OCProperties.D.OFF = [pdf.Root.OCProperties.OCGs[0]]
            buf = io.BytesIO()
            pdf.save(buf)
        data = buf.getvalue()
    return int((picture(data, box).min(axis=2) < 200).sum())


@pytest.mark.parametrize("inside", [
    b"/OC /MC0 BDC 1 0 0 rg 50 200 80 30 re f EMC", b"/OC /MC0 BDC " + OUTLINED + b" EMC",
    b"/Span BMC /OC /MC0 BDC /Artifact BMC 1 0 0 rg 50 200 80 30 re f EMC EMC EMC",
    b"/OC /MC0 BDC /Half gs BT /F1 40 Tf 0 g 50 200 Td (Outlined) Tj ET EMC"],
    ids=["box", "outlined", "tags", "half opaque"])
def test_what_is_copied_with_its_layer_stays_in_a_layer(inside):
    doc = layered(b"q " + inside + b" Q" + FREE)
    box = things(doc, "box")
    doc.arrange("copy", 0, keys=[key_of(b) for b in box], lines=[] if box else [spot(doc, "Outlined")], dx=0, dy=-90)
    clean(doc)
    new = (45, 98, 300, 155)
    assert alike(doc) and dark(doc.output(), new) > 100
    assert not dark(doc.output(), new, off=True)


def test_a_layer_is_seen_without_a_space_in_its_mark():
    doc = layered(b"", [b"/OC/MC0 BDC " + OUTLINED, b" EMC" + FREE])
    copied(doc, "Outlined")
    clean(doc)
    assert alike(doc) and not dark(doc.output(), (45, 98, 300, 155), off=True)


# -- letters that something shows through

def test_text_that_is_seen_through_letters_stays():
    doc = page(b"q BT 7 Tr /F1 100 Tf 50 190 Td (HHH) Tj ET BT 0 Tr 1 0 0 rg /F1 12 Tf 58 240 Td (tiny) Tj ET Q" + FREE)
    for what in ("move", "copy"):
        with pytest.raises(EditError, match="shows through letters"):
            copied(doc, "tiny", what=what)
        copied(doc, "Free", dy=60, what=what)
        clean(doc)
        doc.undo()


def test_words_that_are_seen_through_can_be_typed_with_a_space_of_their_own():
    parts = [b"q BT 7 Tr /F1 20 Tf %.1f 200 Td (%s) Tj ET 1 0 0 rg 40 190 200 30 re f Q" % x
             for x in ((50, b"Hello"), (95.6, b" "), (101.2, b"World"))]
    for new in ("Hallo World", "Hello World!"):
        doc = page(b" ".join(parts) + FREE)
        doc.edit_text(0, 0, new)
        clean(doc)
        assert doc.page_text(0).lines[0].text == new


TWO = b"q BT 7 Tr /F1 20 Tf 50 250 Td (Seen) Tj 0 -30 Td (through) Tj ET 1 0 0 rg 40 200 200 80 re f Q"


def test_only_the_last_letters_that_something_shows_through_cannot_be_deleted():
    doc = page(TWO + FREE)
    doc.arrange("remove", 0, keys=[], lines=[spot(doc, "Seen")])
    clean(doc)
    assert not dark(doc.output(), (45, 240, 200, 275)) and dark(doc.output(), (45, 210, 200, 235)) > 100
    with pytest.raises(EditError, match="shows through its letters"):
        doc.arrange("remove", 0, keys=[], lines=[spot(doc, "through")])


@pytest.mark.parametrize("mode", [4, 5, 6])
def test_letters_with_nothing_behind_them_are_like_others(mode):
    doc = page(b"1 0 0 rg 0 G 1 w q BT %d Tr /F1 20 Tf 50 200 Td (Alone) Tj ET Q" % mode + FREE)
    for what in ("move", "copy"):
        copied(doc, "Alone", what=what)
        clean(doc)
        assert alike(doc)
        doc.undo()
    doc.edit_text(0, next(ln.index for ln in doc.page_text(0).lines if "Alone" in ln.text), "")
    clean(doc)
    doc.undo()
    doc.arrange("remove", 0, keys=[], lines=[spot(doc, "Alone")])
    clean(doc)


def test_a_picture_that_is_seen_through_letters_can_be_replaced():
    def change(pdf, res):
        res.XObject = Dictionary(Im0=pdf.make_stream(
            bytes([200, 30, 30]) * 4, Type=Name.XObject, Subtype=Name.Image, Width=2, Height=2,
            ColorSpace=Name.DeviceRGB, BitsPerComponent=8))
    doc = page(b"q BT 7 Tr /F1 60 Tf 50 200 Td (Photo) Tj ET q 300 0 0 80 40 185 cm /Im0 Do Q Q" + FREE, change)
    blue = io.BytesIO()
    Image.new("RGB", (300, 80), (0, 0, 200)).save(blue, "PNG")
    key = key_of(things(doc, "picture")[0])
    doc.arrange("replace_picture", 0, key=key, picture=pictures.load(blue.getvalue()))
    clean(doc)
    now = picture(doc.output(), (45, 190, 300, 250)).reshape(-1, 3)
    assert (now == (0, 0, 200)).all(axis=1).sum() > 1000 and not (now == (200, 30, 30)).all(axis=1).any()
    assert (now == 255).all(axis=1).sum() > 1000        # only the letters show it
    with pytest.raises(EditError, match="shows through letters"):
        doc.arrange("remove", 0, keys=[key], lines=[])


# -- small files that ask for much

def test_layers_inside_each_other_do_not_fill_the_memory():
    doc = page(b"/OC /MC0 BDC " * 6000 + b"BT /F1 12 Tf 50 200 Td (x) Tj ET" + b" EMC" * 6000)
    tracemalloc.start()
    doc.page_text(0), scene(doc, 0)
    most = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert most < 40e6


@pytest.mark.parametrize("name", ["cs", "CS", "Tf", "gs", "Do"])
def test_a_name_without_an_end_is_not_kept_for_each_letter(name):
    long, more = b"/" + b"A" * 80_000, {"cs": b" .1 sc", "CS": b" .1 SC", "Tf": b" 12 Tf", "gs": b"", "Do": b""}[name]
    doc = page(b"BT /F1 12 Tf 1 Tr 50 200 Td " + (b"" if name == "Tf" else long + b" %s " % name.encode())
               + (long if name == "Tf" else b"") + (more + b" (x) Tj") * 300 + b" ET")
    tracemalloc.start()
    doc.page_text(0), scene(doc, 0)
    most = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert most < 6e6


def test_long_lists_in_the_settings_are_not_gone_through_each_time():
    def change(pdf, res):
        res.ExtGState = Dictionary(G=Dictionary(D=[Array([1] * 5000), 0], BM=Array([Name.Normal] * 5000)))
    doc = page(b"/G gs " * 1000 + FREE, change)
    with quick(1 / 10):
        doc.page_text(0), scene(doc, 0)


# -- what stands around a thing

ROUND = (b"60 180 m 230 180 l 235.5 180 240 184.5 240 190 c 240 270 l 240 275.5 235.5 280 230 280 c 60 280 l 54.5 280 50 275.5 "
         b"50 270 c 50 190 l 50 184.5 54.5 180 60 180 c h ")
CIRCLE = (b"150 200 m 150 227.6 127.6 250 100 250 c 72.4 250 50 227.6 50 200 c 50 172.4 72.4 150 100 150 c 127.6 150 150 172.4 "
          b"150 200 c h ")
CELL = b"q %d 200 60 20 re W n BT 0 g /F1 12 Tf %d 206 Td (%s) Tj ET Q "


@pytest.mark.parametrize("content, text, kinds, box, d", [
    (b"q 1 .9 .5 rg 50 200 120 20 re f BT 0 g /F1 12 Tf 60 206 Td (In a cell) Tj ET Q", "In a cell", ["box"],
     (48, 198, 172, 222), -60),
    (b"q 1 1 .4 rg 48 202 62 14 re f 0 g BT /F1 12 Tf 50 205 Td (Coloured) Tj ET Q", "Coloured", ["box"],
     (46, 200, 112, 218), -60),
    (CELL % (50, 52, b"A long text that is cut") + CELL % (110, 112, b"Next"), "A long", [], (48, 200, 109, 222), -60),
    (b"q " + CIRCLE + b"W n 1 .9 .6 rg 0 0 400 300 re f BT 0 g /F1 12 Tf 70 196 Td (In a circle) Tj ET Q",
     "In a circle", [], None, 38)],
    ids=["box and text in one group", "coloured text", "cut off by its cell", "at the edge of a round clip"])
def test_a_copy_does_not_depend_on_what_the_original_stands_in(content, text, kinds, box, d):
    doc = page(content + FREE)
    keys = [key_of(things(doc, k)[0]) for k in kinds]
    doc.arrange("copy", 0, keys=keys, lines=[spot(doc, text)], dx=0, dy=d)
    clean(doc)
    assert sum(text in ln.text for ln in doc.page_text(0).lines) == 2
    assert box is None or alike(doc, box, d)


@pytest.mark.parametrize("content, text, d", [
    (b"q 50 200 m 170 200 l 170 220 l 50 220 l h W n BT 0 g /F1 12 Tf 60 206 Td (In a cell) Tj ET "
     b"BT /F1 12 Tf 120 206 Td (Other) Tj ET Q", "In a cell", -60),
    (b"q " + ROUND + b"W n .9 .95 1 rg 50 180 200 100 re f BT 0 g /F1 14 Tf 65 255 Td (Card title) Tj ET "
     b"BT 0 g /F1 12 Tf 65 230 Td (Words on the card) Tj ET Q", "Card title", -120)], ids=["cell", "round card"])
def test_text_can_be_moved_out_of_what_limits_it(content, text, d):
    doc = page(content + FREE)
    was = next(ln for ln in doc.page_text(0).lines if text in ln.text)
    ink = picture(doc.base, (was.x0, was.base - 3, was.x1, was.base + 11))
    copied(doc, text, d, "move")
    clean(doc)
    now = picture(doc.output(), (was.x0, was.base - 3 + d, was.x1, was.base + 11 + d))
    assert (abs(ink - now).max(axis=2) > 90).sum() < 12         # the background can be another one there


def test_a_row_is_not_added_where_it_could_not_be_seen():
    rows = b"".join(b"BT 0 g /F1 12 Tf 50 %d Td (%s) Tj ET " % (228 - 14 * k, w) for k, w in enumerate((b"First", b"Second", b"Third")))
    doc = page(b"q 40 196 m 200 196 l 200 290 l 40 290 l h W n " + rows + b"Q BT /F1 12 Tf 50 160 Td (Below) Tj ET" + FREE)
    with pytest.raises(EditError, match="cut it off"):
        doc.arrange("add_row", 0, line=spot(doc, "Third"))
    assert doc.output() == doc.base and not doc.modified


def test_new_text_over_a_white_box_stays_over_it():
    old = (b"BT 0 g /F1 12 Tf 50 200 Td (Old price 100) Tj ET 1 g 45 195 100 16 re f "
           b"BT 0 g /F1 12 Tf 50 200 Td (New: 90) Tj ET")
    doc = page(old + FREE)
    doc.arrange("copy", 0, keys=[], lines=[spot(doc, "New")], dx=0, dy=-60)
    clean(doc)
    assert alike(doc, (48, 196, 110, 212), -60)
    assert not (picture(doc.output(), (112, 136, 150, 152)).min(axis=2) < 200).any()       # nothing of the old price


def test_a_box_keeps_the_width_of_its_line_when_it_grows_out_of_a_clip():
    doc = page(b"q 49 199 82 42 re W n .5 w 50 200 80 40 re S Q" + FREE)
    doc.arrange("resize", 0, key=key_of(things(doc, "box")[0]), box=(49.75, 159.75, 210.25, 240.25))
    clean(doc)
    meant = page(b".5 w 50 160 160 80 re S" + FREE)
    area = (40, 150, 220, 250)
    assert (abs(picture(doc.output(), area) - picture(meant.base, area)).max(axis=2) > 60).sum() < 12


def test_a_box_that_also_limits_what_follows_is_not_in_the_way_of_a_row():
    doc = page(b"BT 0 g /F1 12 Tf 50 250 Td (Heading) Tj ET q 1 .9 .5 rg 40 200 120 20 re W f Q "
               b"BT 0 g /F1 12 Tf 50 206 Td (In a cell) Tj ET" + FREE)
    plan = doc.arrange("add_row", 0, line=spot(doc, "Heading"))
    clean(doc)
    assert alike(doc, (38, 198, 162, 222), plan.row[0][1][1])


def test_a_box_and_its_outline_are_one_thing():
    doc = page(b"1 .9 .6 rg 60 150 120 60 re f 0 0 .6 RG 2 w 60 150 120 60 re S" + FREE)
    assert [i.kind for i in things(doc)] == ["box"]
    doc.arrange("move", 0, keys=[key_of(things(doc)[0])], lines=[], dx=0, dy=-60)
    clean(doc)
    assert alike(doc, (57, 147, 183, 213), -60) and len(things(doc)) == 1


def test_words_on_both_sides_of_a_line_are_not_one_text():
    doc = page(b".5 w 100 190 m 100 220 l S BT 0 g /F1 12 Tf 50 200 Td (Left) Tj ET BT /F1 12 Tf 106 200 Td (Right) Tj ET"
               + FREE)
    assert {"Left", "Right"} <= {ln.text.strip() for ln in doc.page_text(0).lines}
