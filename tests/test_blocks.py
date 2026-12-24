"""Reusable blocks that a page draws more than once, and content that several pages draw."""
import io

import numpy as np
import pikepdf
import pytest
from conftest import photo, pictured, quick, raw_pdf, standard, table
from pikepdf import Dictionary, Name
from test_objects import clean, spot, texts, things

from samesamepdf import pictures, render
from samesamepdf.arrange import key_of
from samesamepdf.document import Document
from samesamepdf.edit import EditError
from samesamepdf.objects import pictures_on
from samesamepdf.verify import compare

HEADER = (b"0 0 1 rg 30 180 60 20 re f 0 g 1 w 30 150 m 120 150 l S q 40 0 0 20 130 200 cm /Logo Do Q "
          b"BT /F1 14 Tf 30 210 Td (Header) Tj 0 -45 Td (Second) Tj ET")
TWICE = b"/Head Do\nq 1 0 0 1 190 0 cm /Head Do Q\nBT /F1 12 Tf 50 100 Td (Page text) Tj ET"
ONCE = b"/Head Do\nBT /F1 12 Tf 50 100 Td (Page text) Tj ET"


def blocks(page: bytes, pages=1, nested=False, own=True) -> bytes:
    """Pages that draw one block. nested: it stands in another one. own: whether it says which fonts
    and pictures its names mean."""
    with pikepdf.open(io.BytesIO(raw_pdf(page))) as pdf:
        def form(data, **more):
            return pdf.make_stream(data, Type=Name.XObject, Subtype=Name.Form,
                                   BBox=[0, 0, 400, 300], **more)
        fonts = pdf.pages[0].Resources.Font
        logo = pdf.make_stream(photo(), Type=Name.XObject, Subtype=Name.Image, Width=60, Height=30,
                               ColorSpace=Name.DeviceRGB, BitsPerComponent=8, Filter=Name.DCTDecode)
        names = Dictionary(Font=fonts, XObject=Dictionary(Logo=logo))
        head = form(HEADER, **({"Resources": names} if own else {}))
        if nested:
            head = form(b"/In Do", Resources=Dictionary(XObject=Dictionary(In=head)))
        for n in range(pages):
            if n:
                pdf.pages.append(pdf.pages[0])
                pdf.pages[n].Contents = pdf.make_stream(page.replace(b"Page", b"Other"))
            pdf.pages[n].Resources = Dictionary(Font=fonts, XObject=Dictionary(
                Head=head, **({} if own else {"Logo": logo})))
        buf = io.BytesIO()
        pdf.save(buf)
    return buf.getvalue()


def changes(doc):
    """(what is done, the change) for all that can be done with what the first block draws."""
    for text in ("Header", "Second"):
        line = spot(doc, text)
        index = next(ln.index for ln in doc.page_text(0).lines if ln.text == text)
        yield "move text", lambda at=line: doc.arrange("move", 0, keys=[], lines=[at], dx=4, dy=-12)
        yield "copy text", lambda at=line: doc.arrange("copy", 0, keys=[], lines=[at], dx=4, dy=-12)
        yield "delete text", lambda at=line: doc.arrange("remove", 0, keys=[], lines=[at])
        yield "add row", lambda at=line: doc.arrange("add_row", 0, line=at)
        yield "delete row", lambda at=line: doc.arrange("remove_row", 0, line=at)
        yield "edit", lambda i=index: doc.edit_text(0, i, "New words")
        yield "make bold", lambda i=index: doc.style_text(0, i, 0, 6, bold=True)
    for kind in ("line", "box", "picture"):
        key = key_of(things(doc, kind)[0])
        yield f"move {kind}", lambda k=key: doc.arrange("move", 0, keys=[k], lines=[], dx=4, dy=-12)
        yield f"copy {kind}", lambda k=key: doc.arrange("copy", 0, keys=[k], lines=[], dx=4, dy=-12)
        yield f"delete {kind}", lambda k=key: doc.arrange("remove", 0, keys=[k], lines=[])
    yield "replace picture", lambda: doc.arrange(
        "replace_picture", 0, key=key, picture=pictures.load(photo(color=(20, 160, 60))))


@pytest.mark.parametrize("nested", [False, True])
def test_what_a_page_draws_twice_is_left_alone_with_the_reason(nested):
    doc = Document(blocks(TWICE, nested=nested))
    for what, change in changes(doc):
        with pytest.raises(EditError, match="draws more than once"):
            change()
            pytest.fail(what)
    assert not doc.undo_stack and doc.output() == doc.base
    assert "more than once" in doc.can_style(0, 0, 0, 6, bold=True)
    doc.edit_text(0, texts(doc).index("Page text"), "Other words")
    clean(doc)


@pytest.mark.parametrize("nested", [False, True])
def test_a_second_copy_of_a_block_is_one_thing(nested):
    doc = Document(blocks(TWICE, nested=nested))
    for what in ("move", "copy", "remove"):
        copy = things(doc, "shape")[0]
        doc.arrange(what, 0, keys=[key_of(copy)], lines=[], **(
            {} if what == "remove" else {"dx": 5, "dy": -40}))
        clean(doc)
    assert texts(doc) == ["Header", "Second", "Page text"]


@pytest.mark.parametrize("nested", [False, True])
def test_a_change_in_a_block_shows_on_every_page_that_draws_it(nested):
    doc = Document(blocks(ONCE, pages=3, nested=nested))
    for what, change in changes(doc):
        start = doc.state
        if "row" in what:       # the text below it is not the same on the other pages
            with pytest.raises(EditError, match="Page 2 draws a part of this"):
                change()
            assert doc.state is start
            continue
        change()
        assert "page 2, 3," in doc.elsewhere(start, 0), what
        found = compare(doc.base, doc.output(), doc.state.touched, shared=doc.shared_changes())
        assert found.clean and found.also == [1, 2], what
        doc.undo()
    doc.edit_text(0, texts(doc).index("Page text"), "Other words")
    assert not doc.elsewhere(doc.undo_stack[-1], 0)


def test_several_changes_in_a_shared_block_are_all_known_on_the_other_page():
    doc = Document(blocks(ONCE, pages=2))
    doc.edit_text(0, texts(doc).index("Header"), "Heading")
    for kind in ("line", "picture"):
        doc.arrange("move", 0, keys=[key_of(things(doc, kind)[0])], lines=[], dx=4, dy=-12)
    doc.arrange("remove", 0, keys=[key_of(things(doc, "box")[0])], lines=[])
    found = compare(doc.base, doc.output(), doc.state.touched, shared=doc.shared_changes())
    assert found.clean and found.also == [1]
    # What is only on the other page is not known from this one.
    with pikepdf.open(io.BytesIO(doc.output())) as pdf:
        pdf.pages[1].Contents = pdf.make_stream(ONCE.replace(b"50 100", b"50 130"))
        buf = io.BytesIO()
        pdf.save(buf)
    found = compare(doc.base, buf.getvalue(), doc.state.touched, shared=doc.shared_changes())
    assert not found.clean and found.outside


def test_a_row_moves_in_a_block_that_only_one_page_draws():
    doc = Document(blocks(ONCE))
    for _, change in changes(doc):
        change()
        clean(doc)
        doc.undo()


def one_content(pages=2, bold=False) -> bytes:
    """Pages with the same content, but with lists of their own for the names in it."""
    with pikepdf.open(io.BytesIO(pictured(box=(50, 200, 120, 60)))) as pdf:
        for n in range(1, pages):
            pdf.pages.append(pdf.pages[0])
            pdf.pages[n].Contents = pdf.pages[0].Contents
        for page in pdf.pages:
            old = page.Resources
            page.Resources = Dictionary({k: Dictionary({n: old[k][n] for n in old[k].keys()})
                                         for k in ("/Font", "/XObject")})
        if bold:
            page = pdf.add_blank_page(page_size=(400, 400))
            page.Resources = Dictionary(Font=Dictionary(FB=pdf.make_indirect(Dictionary(
                Type=Name.Font, Subtype=Name.Type1, BaseFont=Name("/Helvetica-Bold"),
                Encoding=Name.WinAnsiEncoding))))
            page.Contents = pdf.make_stream(b"BT /FB 12 Tf 50 100 Td (Bold words) Tj ET")
        buf = io.BytesIO()
        pdf.save(buf)
    return buf.getvalue()


def looks(doc, page) -> np.ndarray:
    return render.image(render.open_pdf(doc.output())[page], 1)


def test_a_new_picture_reaches_all_pages_with_the_same_content():
    doc = Document(one_content())
    before = looks(doc, 1)
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]),
                picture=pictures.load(photo(30, 60, color=(20, 160, 60))))
    assert (looks(doc, 0) == looks(doc, 1)).all() and (looks(doc, 1) != before).any()
    assert tuple(looks(doc, 1)[400 - 230, 110])[:3] != (255, 255, 255)
    clean(doc)


def test_a_new_font_reaches_all_pages_with_the_same_content():
    doc = Document(one_content(bold=True))
    before = looks(doc, 1)
    doc.style_text(0, 0, 0, 4, bold=True)
    assert (looks(doc, 0) == looks(doc, 1)).all() and (looks(doc, 1) != before).any()
    clean(doc)


def test_a_name_that_means_another_font_elsewhere_is_not_used():
    data = one_content(bold=True)
    with pikepdf.open(io.BytesIO(data)) as pdf:
        bold = pdf.pages[2].Resources.Font.FB
        pdf.pages[0].Resources.Font.FX = bold       # the second page has no such name
        buf = io.BytesIO()
        pdf.save(buf)
    doc = Document(buf.getvalue())
    doc.style_text(0, 0, 0, 4, bold=True)
    assert (looks(doc, 0) == looks(doc, 1)).all()
    clean(doc)


def test_a_block_without_names_of_its_own_gets_nothing_new():
    doc = Document(blocks(ONCE, pages=2, own=False))
    with pytest.raises(EditError, match="no list of fonts and pictures of its own"):
        doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]),
                    picture=pictures.load(photo(color=(20, 160, 60))))
    assert doc.output() == doc.base
    alone = Document(blocks(ONCE, own=False))       # here it can only mean this page's
    alone.arrange("replace_picture", 0, key=key_of(things(alone, "picture")[0]),
                  picture=pictures.load(photo(color=(20, 160, 60))))
    clean(alone)


# -- which page draws what

@pytest.mark.parametrize("make, how", [
    (standard, {}), (table, {}), (one_content, {}), (blocks, {"page": TWICE}),
    (blocks, {"page": TWICE, "nested": True}), (blocks, {"page": ONCE, "pages": 3, "nested": True}),
    (blocks, {"page": ONCE, "pages": 2, "own": False})])
def test_what_pages_draw_is_known_without_reading_them(make, how):
    doc = Document(make(**how))
    for page in range(doc.page_count):
        assert doc.drawing.on(page) == frozenset(doc.page_text(page).ops)
        assert doc.drawing.on(page) <= doc.drawing.may(page)


def test_a_block_that_draws_itself_does_not_go_on_for_ever():
    with pikepdf.open(io.BytesIO(blocks(ONCE, pages=2, nested=True))) as pdf:
        head = pdf.pages[0].Resources.XObject.Head
        head.Resources.XObject.Me = head
        head.write(b"/In Do /Me Do")
        buf = io.BytesIO()
        pdf.save(buf)
    doc = Document(buf.getvalue())
    assert doc.drawing.on(0) == frozenset(doc.page_text(0).ops)
    with pytest.raises(EditError, match="draws more than once"):
        doc.edit_text(0, 0, "New words")


def test_pictures_of_a_page_that_was_not_opened_are_found():
    doc = Document(blocks(TWICE, pages=2))
    assert doc.known_text(1) is None
    found = pictures_on(doc, 1)
    assert len(found) == 1 and "more than once" in found[0].held


def test_many_blocks_in_each_other_stay_quick():
    with pikepdf.open(io.BytesIO(raw_pdf(b"/B Do " * 3000 + ONCE))) as pdf:
        fonts, inner = pdf.pages[0].Resources.Font, {}
        for _ in range(6):
            data = b" ".join(b"/B%d Do" % n for n in range(len(inner))) * 3 if inner else \
                b"0 0 1 1 re f"
            names = Dictionary({f"/B{n}": x for n, x in enumerate(inner.values())})
            inner = {n: pdf.make_stream(data, Type=Name.XObject, Subtype=Name.Form,
                                        BBox=[0, 0, 400, 300], Resources=Dictionary(XObject=names))
                     for n in range(120)}
        pdf.pages[0].Resources = Dictionary(Font=fonts, XObject=Dictionary(B=inner[0], Head=inner[1]))
        buf = io.BytesIO()
        pdf.save(buf)
    with quick():
        doc = Document(buf.getvalue())
        doc.page_text(0)
        things(doc)
        doc.drawing.on(0)
