"""Lines, boxes, rows and pictures: moved, copied, added, deleted and replaced."""
import io
import re

import numpy as np
import pikepdf
import pytest
from conftest import ROWS, photo, pictured, raw_pdf, standard, table
from PIL import Image
from test_drawn_letters import SAMPLE, scanned

from samesamepdf import pictures, recovery, render
from samesamepdf.arrange import key_of
from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.objects import scene
from samesamepdf.verify import compare, misplaced, moved_wrongly

BOXES = raw_pdf(b"q 0 0 1 rg 50 200 80 40 re f Q\n1 0 0 RG 2 w 40 150 m 300 150 l S\n"
                b"BT /F1 12 Tf 50 100 Td (Some text) Tj ET")


def things(doc, kind=None, page=0):
    return [i for i in scene(doc, page).items if kind in (None, i.kind)]


def texts(doc, page=0):
    return [ln.text.strip() for ln in doc.page_text(page).lines if ln.text.strip()]


def spot(doc, text, page=0):
    ln = next(ln for ln in doc.page_text(page).lines if text in ln.text)
    return doc._place(page, ln.index), ln.text


def clean(doc):
    r = compare(doc.base, doc.output(), doc.state.touched, shared=doc.shared_changes())
    assert r.clean, (r.outside, r.problems)
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        assert not pdf.check_pdf_syntax()


def near(a, b, off=0.2):
    return all(abs(x - y) < off for x, y in zip(a, b))


def pixel(doc, x, y, page=0):
    p = doc.view[page] if hasattr(doc, "view") else render.open_pdf(doc.output())[page]
    return tuple(int(v) for v in render.image(p, 1)[int(p.get_size()[1] - y), int(x)])


# -- single things

def test_a_page_is_taken_apart_into_what_people_see():
    doc = Document(BOXES)
    assert sorted(i.kind for i in things(doc)) == ["box", "line"]
    assert near(things(doc, "box")[0].box, (50, 200, 130, 240))


@pytest.mark.parametrize("kind", ["box", "line"])
def test_move_copy_and_delete_change_nothing_else(kind):
    doc = Document(BOXES)
    old = things(doc, kind)[0]
    doc.arrange("move", 0, keys=[key_of(old)], lines=[], dx=20, dy=-30)
    new = things(doc, kind)
    assert len(new) == 1 and near(new[0].box, [a + b for a, b in zip(old.box, (20, -30) * 2)])
    clean(doc)
    doc.arrange("copy", 0, keys=[key_of(new[0])], lines=[], dx=0, dy=60)
    assert len(things(doc, kind)) == 2
    clean(doc)
    for i in things(doc, kind):
        doc.arrange("remove", 0, keys=[key_of(i)], lines=[])
    assert not things(doc, kind) and len(things(doc)) == 1
    clean(doc)
    while doc.undo_stack:
        doc.undo()
    assert doc.output() == doc.base


def test_a_line_keeps_its_thickness_when_it_gets_longer():
    doc = Document(BOXES)
    ln = things(doc, "line")[0]
    doc.arrange("resize", 0, key=key_of(ln), box=(40, ln.box[1], 360, ln.box[3]))
    new = things(doc, "line")[0]
    assert near(new.box, (40, ln.box[1], 360, ln.box[3])) and b" w" in doc.output()
    clean(doc)


def test_text_can_be_moved_and_edited_afterwards():
    doc = Document(BOXES)
    doc.arrange("move", 0, keys=[], lines=[spot(doc, "Some")], dx=100, dy=20)
    ln = doc.page_text(0).lines[0]
    assert abs(ln.x0 - 150) < 0.2 and abs(ln.base - 120) < 0.2
    doc.edit_text(0, ln.index, "Same text")
    ln = doc.page_text(0).lines[0]
    assert ln.text == "Same text" and abs(ln.x0 - 150) < 0.2
    clean(doc)


def test_a_text_that_lands_beside_another_is_still_known():
    doc = Document(raw_pdf(b"BT /F1 12 Tf 50 100 Td (Left) Tj ET BT /F1 12 Tf 50 200 Td (Other) Tj ET"))
    doc.arrange("move", 0, keys=[], lines=[spot(doc, "Other")], dx=60, dy=-99.7)
    doc.edit_text(0, next(n.index for n in doc.page_text(0).lines if "Other" in n.text),
                  next(n.text for n in doc.page_text(0).lines if "Other" in n.text)
                  .replace("Other", "Otter"))
    assert "Otter" in " ".join(texts(doc))


def celled(tagged=False) -> bytes:
    """Text that is only seen inside a frame, as in the cells of many tables."""
    text = b"BT /F1 12 Tf 60 206 Td (In a cell) Tj ET"
    text = b"/P<</MCID 0>>BDC " + text + b" EMC" if tagged else text
    data = raw_pdf(b"q 50 200 120 20 re W n " + text + b" Q\nBT /F1 12 Tf 50 100 Td (Below) Tj ET")
    if not tagged:
        return data
    with pikepdf.open(io.BytesIO(data)) as pdf:
        root = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.StructTreeRoot))
        p = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.StructElem, S=pikepdf.Name.P,
                                                 P=root, Pg=pdf.pages[0].obj, K=0))
        root.K, root.ParentTree = [p], pikepdf.Dictionary(Nums=[0, pikepdf.Array([p])])
        pdf.pages[0].obj.StructParents, pdf.Root.StructTreeRoot = 0, root
        buf = io.BytesIO()
        pdf.save(buf)
    return buf.getvalue()


def ink(doc, box, page=0):
    img = render.image(render.open_pdf(doc.output())[page], 2)[..., :3]
    x0, y0, x1, y1 = box
    return int((img[int(2 * (300 - y1)):int(2 * (300 - y0)), int(2 * x0):int(2 * x1)] < 128).sum())


@pytest.mark.parametrize("tagged", [False, True])
@pytest.mark.parametrize("dx, dy", [(150, -60), (100, 0), (3, 2)])
def test_moved_text_is_seen_outside_of_the_frame_it_was_in(tagged, dx, dy):
    doc = Document(celled(tagged))
    before = ink(doc, (55, 200, 160, 220))
    doc.arrange("move", 0, keys=[], lines=[spot(doc, "In a cell")], dx=dx, dy=dy)
    after = ink(doc, (55 + dx, 200 + dy, 160 + dx, 220 + dy))
    assert before > 100 and abs(before - after) < 0.15 * before
    assert ink(doc, (40, 190, 400, 290)) < 1.15 * before or dy < 0
    assert sorted(texts(doc)) == ["Below", "In a cell"]
    clean(doc)
    if tagged:
        with pikepdf.open(io.BytesIO(doc.output())) as pdf:
            root = pdf.Root.StructTreeRoot
            (p,), owners = root.K, root.ParentTree.Nums[1]
            number = int(p.K if isinstance(p.K, int) else p.K[0])
            assert owners[number].objgen == p.objgen
            assert b"/MCID %d" % number in pdf.pages[0].Contents.read_bytes()
    doc.edit_text(0, spot_index(doc, "In a cell"), "In a call")
    assert ink(doc, (55 + dx, 200 + dy, 160 + dx, 220 + dy)) > 100
    doc.take_back([doc.steps[0]])
    assert abs(ink(doc, (55, 200, 160, 220)) - before) < 0.1 * before


def spot_index(doc, text):
    return next(ln.index for ln in doc.page_text(0).lines if text in ln.text)


# -- rows

@pytest.mark.parametrize("rules, step", [("all", 20), ("ends", 20), ("ends", 13)])
def test_a_row_is_added_with_its_text_and_line(rules, step):
    doc = Document(table(rules, step=step))
    lines = len(things(doc, "line"))
    low = min(ln.base for ln in doc.page_text(0).lines)
    plan = doc.arrange("add_row", 0, line=spot(doc, "Pens"))
    assert [ln.text for ln, _ in plan.row] == ["Pens", "2", "12.90"]
    now = texts(doc)
    assert now.count("Pens") == 2 and now.count("Paper") == now.count("Lamp") == 1
    assert len(things(doc, "line")) == lines + (rules == "all")
    assert abs(low - step - min(ln.base for ln in doc.page_text(0).lines)) < 0.2
    assert doc.steps[-1].after == "Pens · 2 · 12.90"
    clean(doc)
    doc.arrange("remove_row", 0, line=spot(doc, "Lamp"))
    assert "Lamp" not in texts(doc) and texts(doc).count("Pens") == 2
    clean(doc)


@pytest.mark.parametrize("rules", ["all", "ends"])
def test_the_last_line_of_a_table_gives_the_row_above_it(rules):
    doc = Document(table(rules))
    last = min(things(doc, "line"), key=lambda i: i.box[1])
    doc.arrange("add_row", 0, key=key_of(last))
    assert texts(doc).count("Lamp") == 2
    assert min(i.box[1] for i in things(doc, "line")) == pytest.approx(last.box[1] - 20, abs=0.2)
    clean(doc)


def test_a_cell_whose_text_wraps_is_one_row():
    wrapped = (ROWS[0], ("A long name here", "with a wide", "third cell text"),
               ("goes on in line two", "value as well", "goes on also"))
    doc = Document(table("ends", wrapped, step=12))
    doc.arrange("add_row", 0, line=spot(doc, "A long"))
    assert texts(doc).count("goes on in line two") == texts(doc).count("A long name here") == 2


def test_without_room_for_a_row_nothing_changes():
    doc = Document(table(rows=ROWS * 2, step=20, under="End"))
    count = 0
    with pytest.raises(EditError, match="no room for another row"):
        while count < 20:
            before = doc.output()
            doc.arrange("add_row", 0, line=spot(doc, "Pens"))
            count += 1
    assert doc.output() == before
    clean(doc)


# -- the structure of tagged files

def structure(data):
    """[(kind, text of its marks)] of all rows, and whether both directions of the tree agree."""
    with pikepdf.open(io.BytesIO(data)) as pdf:
        page, root = pdf.pages[0].obj, pdf.Root.StructTreeRoot
        body = page.Contents.read_bytes()
        said = {int(m[1]): m[2].decode() for m in re.finditer(
            rb"/MCID (\d+)>>BDC(?:(?!EMC).)*?\((.*?)\) ?Tj", body, re.S)}
        owners, rows, seen = root.ParentTree.Nums[1], [], {}

        def walk(e):
            out = []
            for kid in e.get("/K", []):
                if isinstance(kid, int):
                    assert kid not in seen and owners[kid].objgen == e.objgen
                    seen[kid] = e
                    out.append(said.get(kid, ""))
                else:
                    assert kid.P.objgen == e.objgen
                    out += walk(kid)
            if e.get("/S") == "/TR":
                rows.append(out)
            return out

        walk(root)
        assert body.count(b"BDC") == body.count(b"EMC")
        assert len(set(re.findall(rb"/MCID (\d+)", body))) == body.count(b"/MCID")
        return rows


def test_a_new_row_has_tags_of_its_own():
    doc = Document(table(tagged=True))
    assert structure(doc.base) == [list(r) for r in ROWS]
    doc.arrange("add_row", 0, line=spot(doc, "Pens"))
    index = max(ln.index for ln in doc.page_text(0).lines if ln.text == "Pens")
    doc.edit_text(0, index, "Ink")
    rows = structure(doc.output())
    assert len(rows) == 5 and rows[:2] == [list(r) for r in ROWS[:2]] and rows[4] == list(ROWS[3])
    assert sorted(r[0] for r in rows[2:4]) == ["Ink", "Pens"]
    clean(doc)


def test_a_deleted_row_leaves_the_structure():
    doc = Document(table(tagged=True))
    doc.arrange("remove_row", 0, line=spot(doc, "Pens"))
    assert structure(doc.output()) == [list(ROWS[k]) for k in (0, 1, 3)]
    clean(doc)


def test_the_structure_says_what_is_one_cell():
    rows = (ROWS[0], ("first", "wide", "text"), ("again", "more", "words"))
    doc = Document(table("ends", rows, step=12, tagged=True))
    doc.arrange("add_row", 0, line=spot(doc, "again"))
    assert texts(doc).count("again") == 2 and texts(doc).count("first") == 1


# -- pictures

def test_a_new_picture_keeps_the_frame_of_the_first():
    doc = Document(pictured())
    frame = things(doc, "picture")[0].box
    for size in ((300, 300), (90, 400), (400, 90)):
        doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]),
                    picture=pictures.load(photo(*size)))
        x0, y0, x1, y1 = things(doc, "picture")[0].box
        assert (x1 - x0) / (y1 - y0) == pytest.approx(size[0] / size[1], rel=0.01)
        assert min(abs(x1 - x0 - 120), abs(y1 - y0 - 60)) < 0.2
        clean(doc)
    doc.arrange("move", 0, keys=[key_of(things(doc, "picture")[0])], lines=[], dx=10, dy=-20)
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]),
                picture=pictures.load(photo(200, 100)))
    assert near(things(doc, "picture")[0].box, (frame[0] + 10, frame[1] - 20, frame[2] + 10,
                                               frame[3] - 20))


@pytest.mark.parametrize("first", [0, 1])
def test_one_of_two_copies_of_a_picture_can_be_deleted(first):
    doc = Document(pictured())
    doc.arrange("copy", 0, keys=[key_of(things(doc, "picture")[0])], lines=[], dx=0, dy=-90)
    places = [i.box for i in things(doc, "picture")]
    doc.arrange("remove", 0, keys=[key_of(things(doc, "picture")[first])], lines=[])
    assert [i.box for i in things(doc, "picture")] == [places[1 - first]]
    clean(doc)
    x0, y0, x1, y1 = places[1 - first]
    assert near(pixel(doc, (x0 + x1) / 2, (y0 + y1) / 2)[:3], (200, 30, 30), 12)
    doc.arrange("remove", 0, keys=[key_of(things(doc, "picture")[0])], lines=[])
    assert b"/DCTDecode" not in doc.output() and not things(doc, "picture")
    clean(doc)


def test_a_picture_that_was_deleted_on_every_page_is_not_in_the_file_any_more():
    doc = Document(pictured(pages=3))
    for page, left in ((0, True), (2, True), (1, False)):
        doc.arrange("remove", page, keys=[key_of(things(doc, "picture", page)[0])], lines=[])
        assert (b"/DCTDecode" in doc.output()) is left


def test_a_shared_picture_changes_here_or_everywhere():
    doc = Document(pictured(pages=3))
    key = key_of(things(doc, "picture")[0])
    assert pictures.shown_on(doc, 0, key) == ([0, 1, 2], True)
    new = pictures.load(photo(color=(0, 0, 250)))
    doc.arrange("replace_picture", 0, key=key, picture=new)
    assert [pixel(doc, 100, 230, p)[2] > 200 for p in range(3)] == [True, False, False]
    clean(doc)
    doc.undo()
    doc.arrange("replace_picture", 0, key=key, picture=new, everywhere=True)
    assert all(pixel(doc, 100, 230, p)[2] > 200 for p in range(3))
    clean(doc)


def test_a_deleted_picture_is_not_in_the_file_any_more():
    doc = Document(pictured())
    doc.arrange("remove", 0, keys=[key_of(things(doc, "picture")[0])], lines=[])
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        assert not [o for o in pdf.objects if isinstance(o, pikepdf.Stream)
                    and o.get("/Subtype") == "/Image"]
    clean(doc)


@pytest.mark.parametrize("kind, color", [("PNG", (10, 90, 200)), ("PNG", (10, 90, 200, 128)),
                                         ("BMP", (1, 2, 3)), ("TIFF", (90, 2, 3)),
                                         ("WEBP", (9, 200, 3)), ("GIF", (0, 0, 255))])
def test_picture_formats(kind, color):
    doc = Document(pictured())
    more = {"lossless": True} if kind == "WEBP" else {}
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]),
                picture=pictures.load(photo(color=color, kind=kind, **more)))
    seen = color[:3] if len(color) == 3 else [c * 128 // 255 + 127 for c in color[:3]]
    assert near(pixel(doc, 100, 230), seen, 3)
    clean(doc)


def test_what_is_no_picture_is_refused():
    for data in (b"", b"%PDF-1.4", photo()[:200], b"<svg xmlns='http://www.w3.org/2000/svg'/>"):
        with pytest.raises(EditError):
            pictures.load(data)


def test_a_photo_loses_what_the_camera_wrote_but_not_its_turn():
    img, exif = Image.new("RGB", (60, 30), (9, 9, 9)), Image.Exif()
    exif[0x0112], exif[0x010F] = 6, "Camera of somebody"
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif.tobytes())
    doc = Document(pictured())
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]),
                picture=pictures.load(buf.getvalue()))
    x0, y0, x1, y1 = things(doc, "picture")[0].box
    assert (y1 - y0) / (x1 - x0) == pytest.approx(2, rel=0.02)
    assert b"Camera of somebody" not in doc.output()


def test_a_picture_can_be_saved_as_a_file():
    doc = Document(BOXES)
    with pytest.raises(EditError):
        pictures.save(doc, 0, key_of(things(doc, "box")[0]))
    doc, mine = Document(pictured()), photo(500, 250, (1, 200, 90))
    key = key_of(things(doc, "picture")[0])
    doc.arrange("replace_picture", 0, key=key, picture=pictures.load(mine))
    end, data = pictures.save(doc, 0, key)
    assert end == ".jpg" and Image.open(io.BytesIO(data)).size == (500, 250)
    for color in ((10, 90, 200), (10, 90, 200, 128)):
        doc.arrange("replace_picture", 0, key=key, picture=pictures.load(
            photo(40, 20, color, "PNG")))
        end, data = pictures.save(doc, 0, key)
        img = Image.open(io.BytesIO(data))
        assert end == ".png" and img.size == (40, 20)
        assert np.abs(np.array(img)[5, 5].astype(int) - color).max() <= 1


# -- as steps

def test_one_change_can_be_taken_back_and_others_stay():
    doc = Document(BOXES)
    box, ln = things(doc, "box")[0], things(doc, "line")[0]
    doc.arrange("move", 0, keys=[key_of(box)], lines=[], dx=100, dy=0)
    doc.arrange("move", 0, keys=[key_of(ln)], lines=[], dx=0, dy=20)
    doc.take_back([doc.steps[0]])
    assert near(things(doc, "box")[0].box, box.box)
    assert near(things(doc, "line")[0].box, [a + b for a, b in zip(ln.box, (0, 20) * 2)])


def test_unsaved_changes_to_things_come_back(tmp_path):
    (tmp_path / "a.pdf").write_bytes(table())
    doc = Document.open(tmp_path / "a.pdf")
    doc.arrange("add_row", 0, line=spot(doc, "Pens"))
    doc.edit_text(0, max(ln.index for ln in doc.page_text(0).lines if ln.text == "Pens"), "Ink")
    recovery.write(tmp_path / "note.json", doc, doc.state)
    back = recovery.restore(recovery.read(tmp_path / "note.json"))
    assert back.output() == doc.output() and "Ink" in texts(back)
    assert [s.label for s in back.steps] == [s.label for s in doc.steps]
    back.edit_text(0, next(ln.index for ln in back.page_text(0).lines if "below" in ln.text),
                   "Text under it")
    back.take_back([back.steps[1]])
    assert texts(back).count("Pens") == 2 and "Text under it" in texts(back)


def test_signed_and_plain_files_without_things():
    doc = Document(standard())
    assert all(i.kind in ("line", "box", "shape", "picture") for i in things(doc))


def test_text_that_only_a_picture_shows_is_left_alone():
    """Moving the hidden text of a scan would leave the picture of it where it is."""
    doc = Document(scanned())
    what = spot(doc, doc.page_text(0).lines[0].text)
    for change, args in (("move", {"lines": [what], "dx": 5}), ("copy", {"lines": [what], "dy": -40}),
                         ("remove", {"lines": [what]}), ("add_row", {"line": what}),
                         ("remove_row", {"line": what})):
        with pytest.raises(EditError, match="invisible"):
            doc.arrange(change, 0, **args)
    assert not doc.modified


def test_bold_letters_drawn_as_shapes_go_along():
    doc = Document(SAMPLE)
    doc.arrange("move", 0, keys=[], lines=[spot(doc, "Room 12")], dx=100, dy=0)
    assert next(ln for ln in doc.page_text(0).lines if "Room 12" in ln.text).x0 > 110
    assert pixel(doc, 30, 124) == (255, 255, 255)
    clean(doc)


def test_letters_that_reach_out_of_their_line_are_part_of_the_change():
    """Signs of an icon font can be drawn far above or below where the font says it is."""
    letters = (b"<</Type/Font/Subtype/Type3/FontBBox[0 0 1 1]/FontMatrix[.001 0 0 .001 0 0]"
               b"/FirstChar 65/LastChar 65/Widths[1000]/Encoding<</Type/Encoding/Differences"
               b"[65/a]>>/CharProcs<</a 7 0 R>>/Resources<<>>>>")
    with pikepdf.open(io.BytesIO(raw_pdf(b"BT /F1 20 Tf 50 200 Td (A) Tj ET"))) as pdf:
        sign = pdf.make_stream(b"1000 0 0 -900 1000 2500 d1 0 -900 1000 3400 re f")
        font = pikepdf.Object.parse(letters.replace(b"7 0 R", b"null"))
        font.CharProcs = pikepdf.Dictionary(a=sign)
        pdf.pages[0].obj.Resources.Font.F1 = pdf.make_indirect(font)
        buf = io.BytesIO()
        pdf.save(buf)
    doc = Document(buf.getvalue())
    ln = doc.page_text(0).lines[0]
    doc.arrange("move", 0, keys=[], lines=[(doc._place(0, 0), ln.text)], dx=100, dy=-20)
    clean(doc)


def test_a_letter_that_the_other_reader_leaves_out_does_not_stop_a_copy():
    """PDFium takes a narrow letter close to the same one for a second print of it."""
    line = b"BT /F1 18 Tf 50 200 Td [(We wil) 165 (l tell you)] TJ ET"
    doc = Document(raw_pdf(line))
    old, page = doc.page_text(0).lines, render.open_pdf(doc.base)[0]
    assert [c.text for c in misplaced(page, old)] == ["l"]
    doc.arrange("copy", 0, keys=[], lines=[spot(doc, "tell")], dx=0, dy=-60)
    clean(doc)
    # All others are still looked at.
    off = render.open_pdf(raw_pdf(line.replace(b"50 200", b"58 140")))[0]
    copy = doc.page_text(0).lines[1]
    assert {c.text for c in moved_wrongly(off, [copy], [copy.bbox], page, old)} == set("Wewityou")


def test_text_under_a_mask_stays_where_the_mask_is():
    with pikepdf.open(io.BytesIO(raw_pdf(
            b"q /GS0 gs BT /F1 12 Tf 50 200 Td (Masked words) Tj ET Q "
            b"q /GS1 gs BT /F1 12 Tf 50 100 Td (Free words) Tj ET Q"))) as pdf:
        shape = pdf.make_stream(b"1 g 40 190 200 30 re f", Type=pikepdf.Name.XObject,
                                Subtype=pikepdf.Name.Form, BBox=[0, 0, 400, 300],
                                Group=pikepdf.Dictionary(S=pikepdf.Name.Transparency, CS=pikepdf.Name.DeviceGray))
        pdf.pages[0].Resources.ExtGState = pikepdf.Dictionary(
            GS0=pikepdf.Dictionary(SMask=pikepdf.Dictionary(S=pikepdf.Name.Luminosity, G=shape)),
            GS1=pikepdf.Dictionary(SMask=pikepdf.Name("/None")))
        buf = io.BytesIO()
        pdf.save(buf)
    doc = Document(buf.getvalue())
    for what in ("move", "copy", "add_row"):
        for text in ("Masked", "Free"):
            at = spot(doc, text)
            how = {"line": at} if what == "add_row" else {"keys": [], "lines": [at], "dx": 0, "dy": -40}
            if text == "Masked":        # nobody would see it anywhere else
                with pytest.raises(EditError, match="A mask lies on it"):
                    doc.arrange(what, 0, **how)
            else:
                doc.arrange(what, 0, **how)
                clean(doc)
                doc.undo()
    doc.edit_text(0, 0, "Masked text")
    clean(doc)
    doc.arrange("remove", 0, keys=[], lines=[spot(doc, "Masked")])
    clean(doc)


AFTER = b" BT 0 Tr 0 g /F1 12 Tf 50 30 Td (Free words) Tj ET"


def gradient(content) -> bytes:
    """A page with a gradient P1 that ends above and below the first line."""
    with pikepdf.open(io.BytesIO(raw_pdf(content))) as pdf:
        name, d = pikepdf.Name, pikepdf.Dictionary
        colours = d(FunctionType=2, Domain=[0, 1], C0=[1, 0, 0], C1=[0, 0, 1], N=1)
        pdf.pages[0].Resources.Pattern = d(P1=pdf.make_indirect(d(PatternType=2, Shading=d(
            ShadingType=2, ColorSpace=name.DeviceRGB, Coords=[50, 190, 50, 240], Function=colours))))
        pdf.pages[0].Resources.ColorSpace = d(Cs1=name.Pattern)
        buf = io.BytesIO()
        pdf.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("look", [
    b"/Pattern cs /P1 scn", b"/Cs1 cs /P1 scn", b"/Pattern CS /P1 SCN 1 Tr", b"/Cs1 CS /P1 SCN 2 Tr"],
    ids=["fill", "named", "outline", "both"])
def test_letters_with_a_gradient_stay_where_the_gradient_is(look):
    """The gradient would stay, and they would not be seen at another place."""
    doc = Document(gradient(b"q %s BT /F1 40 Tf 50 200 Td (Gradient) Tj ET Q" % look + AFTER))
    at, down = spot(doc, "Gradient"), {"dx": 0, "dy": -90}
    for what in ("move", "copy"):
        with pytest.raises(EditError, match="gradient or a pattern"):
            doc.arrange(what, 0, keys=[], lines=[at], **down)
    with pytest.raises(EditError, match="gradient or a pattern"):
        doc.arrange("add_row", 0, line=at)
    doc.edit_text(0, 0, "Gradients")
    clean(doc)
    doc.arrange("remove", 0, keys=[], lines=[spot(doc, "Gradient")])
    clean(doc)
    # A row above would push them down.
    doc = Document(gradient(b"BT /F1 12 Tf 50 270 Td (Heading) Tj ET q %s BT /F1 40 Tf 50 200 Td "
                            b"(Gradient) Tj ET Q" % look + AFTER.replace(b"50 30 Td", b"50 90 Td")))
    with pytest.raises(EditError, match="below this row cannot be moved. It is filled with a gradient"):
        doc.arrange("add_row", 0, line=spot(doc, "Heading"))


@pytest.mark.parametrize("content", [
    b"BT /F1 40 Tf 2 Tr 1 0 0 RG 3 w .8 g 50 200 Td (Outlined) Tj 0 0 1 RG .2 w 1 j ET",
    b"BT /F1 40 Tf 2 Tr 1 0 0 RG 3 w .8 g 50 200 Td (Out) Tj 0 0 1 RG .5 w (lined) Tj 0 1 0 RG 5 w ET",
    b"1 0 0 RG 1 w [3 2] 0 d BT /F1 40 Tf 1 Tr 50 200 Td (Outlined) Tj [] 0 d ET",
    b"/DeviceCMYK CS 0 1 1 0 SCN 1 j 3 w BT /F1 40 Tf 1 Tr 50 200 Td (Outlined) Tj 0 j 1 1 0 0 SCN ET",
    b"q 2 0 0 2 0 0 cm 1 0 0 RG 1.5 w BT /F1 20 Tf 1 Tr 25 100 Td (Outlined) Tj 9 w ET Q",
    b"q 2 0 0 2 0 0 cm q 0 90 200 30 re W n 1 0 0 RG 1.5 w BT /F1 20 Tf 1 Tr 25 100 Td (Outlined) Tj ET "
    b"50 95 m 60 95 l S Q Q 0 1 0 RG",
    b"0 1 0 RG q 2 0 0 -2 0 300 cm 0 40 200 20 re W n 1 0 0 RG 1.5 w BT 1 0 0 -1 25 50 Tm /F1 20 Tf 1 Tr "
    b"(Outlined) Tj ET BT /F1 5 Tf 1 0 0 -1 25 55 Tm (x) Tj ET Q",
    b"q 3 0 0 1 0 0 cm 1 0 0 RG 1.5 w BT .3333333 0 0 1 16.66667 200 Tm /F1 40 Tf 1 Tr (Outlined) Tj ET Q"],
    ids=["later colour", "two parts", "dashed", "colour space", "enlarged", "other block", "flipped",
         "stretched"])
def test_a_copy_of_outlined_letters_has_their_outline(content):
    doc = Document(raw_pdf(content + AFTER))
    doc.arrange("copy", 0, keys=[], lines=[spot(doc, "Out")], dx=0, dy=-90)
    clean(doc)
    page = np.asarray(render.image(render.open_pdf(doc.output())[0], 2)).astype(int)[..., :3]
    h = page.shape[0]
    old, new = (page[h - 2 * (y + 45):h - 2 * (y - 12), 2 * 45:2 * 250] for y in (200, 110))
    assert (abs(old - new).max(axis=2) > 60).sum() < 12


@pytest.mark.parametrize("inline", [False, True], ids=["named", "inline"])
def test_a_picture_of_one_colour_keeps_its_colour(inline):
    """A stencil takes its colour from what is set where it stands, and that can be a gradient."""
    def page(colour):
        draw = (b"q 80 0 0 40 50 195 cm BI /W 8 /H 1 /IM true ID \x55 EI Q" if inline else
                b"q 80 0 0 40 50 195 cm /Im1 Do Q")
        with pikepdf.open(io.BytesIO(gradient(colour + b" " + draw + b" 0 0 1 rg" + AFTER))) as pdf:
            pdf.pages[0].Resources.XObject = pikepdf.Dictionary(Im1=pdf.make_stream(
                b"\x55", Type=pikepdf.Name.XObject, Subtype=pikepdf.Name.Image, Width=8, Height=1,
                ImageMask=True, BitsPerComponent=1))
            buf = io.BytesIO()
            pdf.save(buf)
        return Document(buf.getvalue())
    doc = page(b"/Pattern cs /P1 scn")
    key = key_of(things(doc, "picture")[0])
    for what in ("move", "copy"):
        with pytest.raises(EditError, match="gradient or a pattern"):
            doc.arrange(what, 0, keys=[key], lines=[], dx=0, dy=-90)
    doc.arrange("replace_picture", 0, key=key, picture=pictures.load(photo(80, 40)))
    clean(doc)
    doc.undo()
    doc.arrange("remove", 0, keys=[key], lines=[])
    clean(doc)
    for colour in b"1 0 0 rg", b"/Pattern cs /P1 scn 1 0 0 rg":
        key = key_of(things(page(colour), "picture")[0])
        page(colour).arrange("move", 0, keys=[key], lines=[], dx=0, dy=-90)
    doc = page(b"1 0 0 rg")
    doc.arrange("copy", 0, keys=[key_of(things(doc, "picture")[0])], lines=[], dx=0, dy=-90)
    clean(doc)
    assert pixel(doc, 55, 125) == pixel(doc, 55, 215) == (255, 0, 0)


def layered(content, off=False) -> bytes:
    """A page with a layer MC0, and with the blend modes GS0 (none) and GS1 (darker)."""
    with pikepdf.open(io.BytesIO(raw_pdf(content))) as pdf:
        name, d = pikepdf.Name, pikepdf.Dictionary
        layer, res = pdf.make_indirect(d(Type=name.OCG, Name="Layer")), pdf.pages[0].Resources
        res.Properties = d(MC0=layer, MC1=layer)
        res.ExtGState = d(GS0=d(BM=name.Normal), GS1=d(BM=name.Multiply))
        pdf.Root.OCProperties = d(OCGs=[layer], D=d(Order=[layer], OFF=[layer] if off else []))
        buf = io.BytesIO()
        pdf.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("content", [
    b"/OC /MC0 BDC BT /F1 20 Tf 50 250 Td (Layered) Tj ET EMC",
    b"/OC /MC0 BDC q BT /F1 20 Tf 50 250 Td (Lay) Tj ET Q EMC /OC /MC1 BDC BT /F1 20 Tf 82 250 Td (ered) Tj ET EMC",
    b"/OC /MC0 BDC /Span <</MCID 0>> BDC BT /F1 20 Tf 50 250 Td (Layered) Tj ET EMC EMC"],
    ids=["one", "two parts", "with a tag"])
@pytest.mark.parametrize("what", ["copy", "add_row"])
def test_a_copy_of_text_stays_in_its_layer(content, what):
    """Where the layer is switched off, nothing of it may be seen."""
    shown = []
    for off in (False, True):
        doc = Document(layered(content + AFTER, off))
        text = next(ln for ln in doc.page_text(0).lines if ln.text.startswith("Lay"))
        at = doc._place(0, text.index), text.text
        doc.arrange(what, 0, **{"line": at} if what == "add_row" else
                    {"keys": [], "lines": [at], "dx": 0, "dy": -60})
        page = render.image(render.open_pdf(doc.output())[0], 1)[..., :3]
        shown.append(int((page[:250].min(axis=2) < 128).sum()))
        assert sum("Lay" in t for t in texts(doc)) == 2
    assert shown[0] > 200 and shown[1] == 0


def test_a_damaged_mark_does_not_put_the_layers_out_of_step():
    doc = Document(layered(b"BDC EMC /OC BDC EMC /OC /MC0 BDC BT /F1 20 Tf 50 250 Td (Layered) Tj ET EMC" + AFTER))
    lines = {ln.text.strip(): ln.ops[0].layer for ln in doc.page_text(0).lines}
    assert lines == {"Layered": (b"/OC /MC0 BDC",), "Free words": ()}


def test_a_copy_does_not_get_another_blend_mode():
    doc = Document(layered(b"q 1 .8 0 rg 0 0 400 300 re f Q BT /GS1 gs 0 0 1 rg /F1 40 Tf 50 200 Td "
                           b"(Darker) Tj /GS0 gs ET" + AFTER))
    with pytest.raises(EditError, match="look different"):
        doc.arrange("copy", 0, keys=[], lines=[spot(doc, "Darker")], dx=0, dy=-90)
    doc = Document(layered(b"q 1 .8 0 rg 0 0 400 300 re f Q q /GS1 gs BT 0 0 1 rg /F1 40 Tf 50 200 Td "
                           b"(Darker) Tj ET Q" + AFTER))
    doc.arrange("copy", 0, keys=[], lines=[spot(doc, "Darker")], dx=0, dy=-90)
    clean(doc)
    assert pixel(doc, 55, 120) == pixel(doc, 55, 210) == (0, 0, 0)


SEEN_THROUGH = (b"q BT /F1 20 Tf %d Tr 0 0 1 rg 50 250 Td (Seen through) Tj ET "
                b"1 0 0 rg 40 240 200 16 re f Q BT 0 g /F1 12 Tf 50 100 Td (Free words) Tj ET")


@pytest.mark.parametrize("mode", [4, 5, 6, 7])
def test_letters_that_a_colour_shows_through_stay_where_they_are(mode):
    """Without them the colour would cover more, and a copy of them would show none of it."""
    doc = Document(raw_pdf(SEEN_THROUGH % mode))
    at, down = spot(doc, "Seen"), {"dx": 0, "dy": -60}
    for what, how in ("move", down), ("copy", down), ("remove", {}):
        with pytest.raises(EditError, match="shows through its letters"):
            doc.arrange(what, 0, keys=[], lines=[at], **how)
    for what in ("add_row", "remove_row"):
        with pytest.raises(EditError, match="shows through"):
            doc.arrange(what, 0, line=at)
    colour = next(i for i in scene(doc, 0).items if i.kind != "text")
    for what, how in ("move", down), ("copy", down), ("remove", {}):
        with pytest.raises(EditError, match="shows through letters"):
            doc.arrange(what, 0, keys=[key_of(colour)], lines=[], **how)
    with pytest.raises(EditError, match="shows through letters"):
        doc.arrange("resize", 0, key=key_of(colour), box=(40, 240, 90, 256))
    assert not doc.modified
    doc.edit_text(0, 0, "Seen by all")
    clean(doc)
    doc.arrange("move", 0, keys=[], lines=[spot(doc, "Free")], dx=0, dy=-60)
    clean(doc)


def test_the_last_letter_that_a_colour_shows_through_cannot_be_deleted():
    one = SEEN_THROUGH % 7
    two = one.replace(b"(Seen through) Tj", b"(Seen) Tj 0 -30 Td (through) Tj")
    doc = Document(raw_pdf(one))
    for text in ("", "   "):
        with pytest.raises(EditError, match="leave at least one"):
            doc.edit_text(0, 0, text)
    doc.edit_text(0, 0, "S")
    clean(doc)
    doc = Document(raw_pdf(two))
    doc.edit_text(0, 0, "")             # the other word still limits the colour
    clean(doc)
    with pytest.raises(EditError, match="leave at least one"):
        doc.edit_text(0, 0, "")


def in_block(box) -> bytes:
    """A page with its heading in a reusable block of its own, as many programs store headers."""
    with pikepdf.open(io.BytesIO(raw_pdf(b"/Head Do\nBT /F1 12 Tf 50 100 Td (Page text) Tj ET"))) as pdf:
        res = pdf.pages[0].Resources
        res.XObject = pikepdf.Dictionary(Head=pdf.make_stream(
            b"BT /F1 14 Tf 50 250 Td (Header text) Tj ET", Type=pikepdf.Name.XObject, BBox=box,
            Subtype=pikepdf.Name.Form, Resources=pikepdf.Dictionary(Font=res.Font)))
        buf = io.BytesIO()
        pdf.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("what", ["copy", "add_row"])
def test_text_that_is_alone_in_a_reusable_block_can_be_copied(what):
    doc = Document(in_block([0, 0, 400, 300]))
    at = spot(doc, "Header")
    doc.arrange(what, 0, **({"line": at} if what == "add_row" else
                            {"keys": [], "lines": [at], "dx": 0, "dy": -30}))
    assert texts(doc) == ["Header text", "Header text", "Page text"]
    clean(doc)
    copy = [ln for ln in doc.page_text(0).lines if "Header" in ln.text][1]
    doc.edit_text(0, copy.index, "Another text")
    assert texts(doc) == ["Header text", "Another text", "Page text"]
    clean(doc)


def test_a_copy_that_a_reusable_block_would_cut_off_is_refused_with_the_reason():
    doc = Document(in_block([40, 240, 300, 270]))
    with pytest.raises(EditError, match="would cut off a copy"):
        doc.arrange("copy", 0, keys=[], lines=[spot(doc, "Header")], dx=0, dy=-30)
    assert doc.output() == doc.base


@pytest.mark.parametrize("then", [
    b"-8.28 -2.08 Td (Second) Tj", b"-8.28 -2.08 TD (Second) Tj T* (Third) Tj",
    b"2.08 TL T* (Second) Tj T* (Third) Tj", b"2.08 TL (Second) ' (Third) '",
    b'2.08 TL 0 0 (Second) " T* (Third) Tj'], ids=["Td", "TD", "T*", "quote", "double quote"])
@pytest.mark.parametrize("dx, dy", [(-30, 14), (-7.3, -11.5), (12, 33)])
def test_text_after_a_moved_line_stays_to_the_last_digit(then, dx, dy):
    """A hair's breadth would be enough to draw its letters one pixel further left."""
    doc = Document(raw_pdf(b"q 5 TL Q BT /F1 1 Tf 12 0 0 12 72 208.72 Tm (First ) Tj 8.28 0 Td (line) Tj "
                           + then + b" ET"))
    before = {ln.text.strip(): (ln.x0, ln.base) for ln in doc.page_text(0).lines}
    line = next(ln for ln in doc.page_text(0).lines if "First" in ln.text)
    doc.arrange("move", 0, keys=[], lines=[(doc._place(0, line.index), line.text)], dx=dx, dy=dy)
    after = {ln.text.strip(): (ln.x0, ln.base) for ln in doc.page_text(0).lines}
    for text, (x, y) in before.items():
        d = (dx, dy) if "First" in text else (0, 0)
        assert after[text] == pytest.approx((x + d[0], y + d[1]), abs=1e-4 if any(d) else 2e-6)
    clean(doc)


@pytest.mark.parametrize("then", [b"-8.28 -2.08 Td (Second) Tj", b"-8.28 -2.08 TD (Second) Tj T* (Third) Tj"],
                         ids=["Td", "TD"])
@pytest.mark.parametrize("align", ["center", "right"])
def test_text_after_a_line_with_new_words_stays_to_the_last_digit(then, align):
    doc = Document(raw_pdf(b"BT /F1 1 Tf 12 0 0 12 72 208.72 Tm (First) Tj 8.28 0 Td (line) Tj " + then + b" ET"))
    before = {ln.text.strip(): (ln.x0, ln.base) for ln in doc.page_text(0).lines}
    for words in ("Fir", "First of all", "Firsts", "Fi rst"):
        doc.edit_text(0, spot_index(doc, "First"), words, align=align)
        after = {ln.text.strip(): (ln.x0, ln.base) for ln in doc.page_text(0).lines}
        for text in before.keys() - {"First"}:
            assert after[text] == pytest.approx(before[text], abs=2e-6), (text, words)
        clean(doc)
        doc.undo()


def read(data) -> list:
    """The lines of a page as another program reads them, in the order of the file."""
    found = render.open_pdf(data)[0].get_textpage().get_text_range()
    return [" ".join(t.split()) for t in found.splitlines() if t.strip()]


@pytest.mark.parametrize("how", ["plain", "framed", "in a layer", "each cell in a layer"])
def test_a_new_row_is_read_after_the_old_one_and_as_a_whole(how):
    with pikepdf.open(io.BytesIO(table())) as pdf:
        body = pdf.pages[0].Contents.read_bytes()
    if how == "framed":     # each cell with a clip of its own, as Word writes them
        body = re.sub(rb"BT (/F1 10 Tf (\d+) (\d+) Td .*?) ET", lambda m: b"q %d %d 90 14 re W n BT %s ET Q"
                      % (int(m[2]) - 5, int(m[3]) - 4, m[1]), body)
    elif how == "in a layer":
        body = b"/OC /MC0 BDC " + body + b" EMC"
    elif how != "plain":
        body = re.sub(rb"BT .*? ET", lambda m: b"/OC /MC0 BDC " + m[0] + b" EMC", body)
    doc = Document(layered(body))
    assert read(doc.base) == [*map(" ".join, ROWS), "Text below"]
    doc.arrange("add_row", 0, line=spot(doc, "Pens"))
    rows = [" ".join(r) for r in ROWS]
    assert read(doc.output()) == [*rows[:3], rows[2], rows[3], "Text below"]
    clean(doc)
