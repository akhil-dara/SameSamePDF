"""What the program decides by itself can also be asked for in another way."""
import io

import numpy as np
import pikepdf
import pytest
from conftest import raw_pdf
from PIL import Image, ImageOps
from test_objects import clean, key_of, things
from test_picture_sides import UPRIGHT, marked, page, shown
from test_random_tables import differs, draw
from test_random_tables import table as random_table
from test_row_layouts import TOP, box, line, look, text

from samesamepdf import pictures
from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.pictures import FILL, STRETCH, WHOLE

PLACE = (50, 70, 170, 130)          # where the pictures of UPRIGHT are for the reader


def quarters(w, h) -> Image.Image:
    """A picture whose middle can be told from its edges."""
    im = Image.new("RGB", (w, h), (240, 200, 60))
    im.paste((30, 120, 200), (w // 4, h // 4, 3 * w // 4, 3 * h // 4))
    im.paste((200, 30, 30), (0, 0, w // 4, h // 4))
    return im


def file(im) -> dict:
    out = io.BytesIO()
    im.save(out, "PNG")
    return pictures.load(out.getvalue())


def meant(im, fit, size=(120, 60)) -> np.ndarray:
    """The place as it should look, on white."""
    w, h = size
    if fit == STRETCH:
        out = im.resize(size)
    else:
        f = (max if fit == FILL else min)(w / im.width, h / im.height)
        part = im.resize((round(im.width * f), round(im.height * f)))
        out = Image.new("RGB", size, "white")
        out.paste(part, ((w - part.width) // 2, (h - part.height) // 2))
    return np.array(out).astype(int)


def place(data, at=PLACE, high=200) -> np.ndarray:
    x0, y0, x1, y1 = at
    return shown(data)[high - y1:high - y0, x0:x1]


def off(a, b) -> float:
    """How different two pictures are, not counting a pixel at each edge."""
    return float((np.abs(a - b).max(axis=2) > 60).mean())


@pytest.mark.parametrize("fit", [WHOLE, FILL, STRETCH])
@pytest.mark.parametrize("way", [w for w in UPRIGHT if "side" not in w])
def test_a_picture_of_another_shape_goes_into_its_place_as_asked(way, fit):
    doc, new = Document(UPRIGHT[way]), quarters(80, 160)
    plan = doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]), picture=file(new), fit=fit)
    assert plan.offers == ("fit",)
    all_, wanted = shown(doc.output()), meant(new, fit)
    seen = np.argwhere((all_ < 235).any(axis=2))
    (y0, x0), (y1, x1) = seen.min(0), seen.max(0) + 1
    if fit != WHOLE:                    # nothing of it is outside of the place
        assert abs((x1 - x0) - 120) <= 1 and abs((y1 - y0) - 60) <= 1, (x0, y0, x1, y1)
        assert off(all_[y0:y0 + 59, x0:x0 + 119], wanted[:59, :119]) < 0.06
    else:
        assert abs((x1 - x0) - 30) <= 1 and abs((y1 - y0) - 60) <= 1
    clean(doc)
    doc.undo()
    assert doc.output() == doc.base


def test_a_picture_of_the_same_shape_leaves_no_choice():
    doc = Document(UPRIGHT["plain"])
    plan = doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]), picture=file(marked(240, 120)))
    assert plan.offers == ()


@pytest.mark.parametrize("fit", [FILL, STRETCH])
def test_a_picture_that_fills_its_place_is_like_any_other_afterwards(fit):
    doc, new = Document(UPRIGHT["plain"]), quarters(80, 160)
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]), picture=file(new), fit=fit)
    assert things(doc, "picture")[0].box == pytest.approx(PLACE, abs=0.2)
    doc = Document(doc.output())                    # also when it was saved and opened again
    key = lambda: key_of(things(doc, "picture")[0])  # noqa: E731
    doc.arrange("move", 0, keys=[key()], lines=[], dx=60, dy=-40)
    assert off(place(doc.output(), (110, 30, 230, 90)), meant(new, fit)) < 0.06
    doc.arrange("resize", 0, key=key(), box=(110, 30, 170, 60))
    assert off(place(doc.output(), (110, 30, 170, 60)), meant(new, fit, (60, 30))) < 0.12
    doc.arrange("copy", 0, keys=[key()], lines=[], dx=0, dy=80)
    assert off(place(doc.output(), (110, 110, 170, 140)), meant(new, fit, (60, 30))) < 0.12
    doc.arrange("remove", 0, keys=[key()], lines=[])
    doc.arrange("replace_picture", 0, key=key(), picture=file(quarters(160, 40)), fit=WHOLE)
    now = place(doc.output(), (110, 20, 170, 150))
    assert (now < 235).any(axis=2).sum() == pytest.approx(60 * 15, rel=0.12)
    clean(doc)


@pytest.mark.parametrize("fit", [FILL, STRETCH])
def test_a_picture_on_several_pages_goes_everywhere_in_the_same_way(fit):
    with pikepdf.open(io.BytesIO(UPRIGHT["plain"])) as pdf:
        pdf.pages.append(pdf.pages[0])
        out = io.BytesIO()
        pdf.save(out)
    from samesamepdf import render
    doc, new = Document(out.getvalue()), quarters(80, 160)
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]), picture=file(new), everywhere=True,
                fit=fit)
    view = render.open_pdf(doc.output())
    for k in range(2):
        a = render.image(view[k], 1)[:, :, :3].astype(int)
        assert off(a[70:130, 50:170], meant(new, fit)) < 0.06
        a[70:130, 50:170] = 255
        assert a.min() > 250
    clean(doc)


def on_two_pages(data) -> bytes:
    pdf, out = pikepdf.open(io.BytesIO(data)), io.BytesIO()
    pdf.pages.append(pdf.pages[0])
    pdf.save(out)
    return out.getvalue()


@pytest.mark.parametrize("everywhere", [False, True])
@pytest.mark.parametrize("fit", [WHOLE, FILL, STRETCH])
def test_a_picture_is_saved_as_it_was_put_in(fit, everywhere):
    """How it fits its place is a matter of the page, not of the picture."""
    doc, new = Document(on_two_pages(UPRIGHT["plain"])), quarters(80, 160)
    plan = doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]), picture=file(new), fit=fit,
                       everywhere=everywhere)
    assert plan.left.count("cut off") == (fit == FILL), plan.left
    got = Image.open(io.BytesIO(pictures.save(doc, 0, key_of(things(doc, "picture")[0]))[1]))
    assert got.size == new.size and np.array_equal(np.array(got.convert("RGB")), np.array(new))


@pytest.mark.parametrize("everywhere", [False, True])
@pytest.mark.parametrize("way", [3, 6, 8])
def test_a_photo_that_is_stored_turned_is_saved_upright(way, everywhere):
    photo, data, exif = quarters(120, 60), io.BytesIO(), Image.Exif()
    exif[0x0112] = way
    photo.save(data, "JPEG", exif=exif, quality=95)
    doc = Document(on_two_pages(UPRIGHT["plain"]))
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]), picture=pictures.load(data.getvalue()),
                everywhere=everywhere)
    got = Image.open(io.BytesIO(pictures.save(doc, 0, key_of(things(doc, "picture")[0]))[1])).convert("RGB")
    wanted = ImageOps.exif_transpose(Image.open(data)).convert("RGB")
    assert got.size == wanted.size and off(np.array(got).astype(int), np.array(wanted).astype(int)) < 0.02


def test_strips_with_a_clip_of_their_own_are_filled_as_one():
    im, parts = marked(120, 60), []
    for k in range(4):
        parts.append((im.crop((0, 15 * k, 120, 15 * k + 15)), (120, 0, 0, 15, 50, 130 - 15 * (k + 1))))
    data = page([(p, b"%d %d %d %d %d %d" % m) for p, m in parts])
    with pikepdf.open(io.BytesIO(data)) as pdf:
        content = b"\n".join(b"q 50 %d 120 15 re W n q %d %d %d %d %d %d cm /X%d Do Q Q" % (m[5], *m, k)
                             for k, (_, m) in enumerate(parts))
        pdf.pages[0].Contents = pdf.make_stream(content)
        out = io.BytesIO()
        pdf.save(out)
    doc, new = Document(out.getvalue()), quarters(80, 160)
    found = things(doc, "picture")
    assert len(found) == 1 and len(found[0].pieces) == 4
    doc.arrange("replace_picture", 0, key=key_of(found[0]), picture=file(new), fit=FILL)
    a = shown(doc.output())
    assert off(a[70:130, 50:170], meant(new, FILL)) < 0.06
    a[70:130, 50:170] = 255
    assert a.min() > 250
    clean(doc)


# -- rows

def striped(words, below=60) -> bytes:
    """Rows with colours in turn, and more text further down."""
    rows = "".join(box(40, TOP - 20 * (k + 1), 240, TOP - 20 * k, ".85 .92 1 rg" if k % 2 == 0 else "1 g")
                   + text(46, TOP - 14 - 20 * k, w) for k, w in enumerate(words))
    end = TOP - 20 * len(words)
    return raw_pdf((rows + line(40, end, 240, end) + text(40, TOP - 80 - below, "Words below")).encode())


FOUR = ["One", "Two", "Three", "Four"]


def base(doc, words):
    return next(ln.base for ln in doc.page_text(0).lines if words in ln.text)


def change(doc, what, words, **how):
    ln = next(ln for ln in doc.page_text(0).lines if words in ln.text)
    return doc.arrange(what, 0, line=(doc._place(0, ln.index), ln.text), **how)


def shades(doc, n):
    a = look(doc.output())
    return ["tint" if a[2 * (300 - TOP + 20 * k + 4), 400, 0] < 235 else "white" for k in range(n)]


@pytest.mark.parametrize("what, moved", [("add_row", -20), ("remove_row", 20)])
def test_the_rest_of_the_page_moves_or_stays(what, moved):
    doc = Document(striped(FOUR))
    was, last = base(doc, "Words below"), base(doc, "Four")
    plan = change(doc, what, "Two")
    assert set(plan.offers) == {"colour", "rest"}
    assert base(doc, "Words below") == pytest.approx(was + moved)
    doc.undo()
    change(doc, what, "Two", stay=True)
    assert base(doc, "Words below") == pytest.approx(was)
    assert base(doc, "Four") == pytest.approx(last + moved)
    clean(doc)
    doc.undo()
    assert doc.output() == doc.base
    doc.redo()                      # with what was asked for
    assert base(doc, "Words below") == pytest.approx(was)


def test_the_rest_of_the_page_only_stays_where_there_is_room():
    doc = Document(striped(FOUR, below=25))
    with pytest.raises(EditError, match="not enough free space"):
        change(doc, "add_row", "Two", stay=True)
    assert doc.output() == doc.base
    change(doc, "remove_row", "Two", stay=True)         # that one needs none
    clean(doc)


def test_without_anything_below_there_is_nothing_to_choose():
    doc = Document(raw_pdf((line(40, 200, 240, 200) + text(46, 206, "One") + line(40, 180, 240, 180)
                            + text(46, 186, "Two")).encode()))
    assert change(doc, "add_row", "One").offers == ()


@pytest.mark.parametrize("what, turns, same", [
    ("add_row", ["tint", "white", "tint", "white", "tint"], ["tint", "white", "white", "tint", "white"]),
    ("remove_row", ["tint", "white", "tint"], ["tint", "tint", "white"])])
def test_the_colours_of_a_table_take_turns_or_stay(what, turns, same):
    doc = Document(striped(FOUR))
    change(doc, what, "Two")
    assert shades(doc, len(turns)) == turns
    doc.undo()
    change(doc, what, "Two", plain=True)
    assert shades(doc, len(same)) == same
    clean(doc)


@pytest.mark.parametrize("stay", [False, True])
def test_a_page_with_a_changed_row_looks_as_it_was_asked_for(stay):
    doc = Document(striped(FOUR))
    change(doc, "add_row", "Two", stay=stay)
    wanted = striped(["One", "Two", "Two", "Three", "Four"], below=60 if stay else 80)
    other = np.abs(look(doc.output()) - look(wanted)).max(axis=2) > 40
    assert other.sum() < 12, np.argwhere(other)[[0, -1]].tolist()


# -- a line of text, or the whole row that the spacing of the text suggests

def spaced():
    """(what it is made of, its rows) of a table without lines between its rows. A cell of its last row has four
    lines of text, and the other one stands in the middle of them."""
    s = random_table(304)
    return s, s["rows"]


def one(doc, words):
    ln = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == words)
    return {"line": (doc._place(0, ln.index), ln.text)}


def test_only_the_text_that_is_sure_is_taken_and_the_whole_row_is_offered():
    s, rows = spaced()
    doc = Document(draw(s, rows))
    plan = doc.arrange("add_row", 0, **one(doc, "Room 12"))
    said = [ln.text.strip() for ln in doc.page_text(0).lines]
    assert said.count("Room 12") == 2 and said.count("afterwards") == 1
    assert "row" in plan.offers
    clean(doc)


def test_the_whole_row_is_taken_when_it_is_asked_for():
    s, rows = spaced()
    doc = Document(draw(s, rows))
    plan = doc.arrange("add_row", 0, **one(doc, "Room 12"), whole=True)
    assert "row" in plan.offers and not differs(doc.output(), draw(s, [*rows, rows[-1]]))
    clean(doc)
    doc.undo()
    doc.arrange("remove_row", 0, **one(doc, "Room 12"), whole=True)
    assert not differs(doc.output(), draw(s, rows[:-1]))


@pytest.mark.parametrize("words", ["Online", "Garden work"])
def test_no_other_row_is_offered_where_both_ways_find_the_same(words):
    s, rows = spaced()
    doc = Document(draw(s, rows))
    assert "row" not in doc.arrange("add_row", 0, **one(doc, words)).offers
    assert "row" not in doc.arrange("add_row", 0, **one(doc, words), whole=True).offers
