"""Pages whose instructions stand together without a space, as some programs write them."""
import io

import numpy as np
import pikepdf
import pytest
from conftest import raw_pdf
from pikepdf import Name
from test_choices import file, meant, off, quarters
from test_objects import clean, key_of, spot, things

from samesamepdf import render
from samesamepdf.document import Document
from samesamepdf.pictures import FILL, WHOLE

TIGHT = (b"q 120 0 0 60 50 200 cm/Im1 Do\nQ/P<</MCID 0>>BDC\nBT/F1 12 Tf 50 150 Td[(First words)]TJ 0 -20 Td[(Second words)]TJ "
         b"0 -20 Td(Third words)Tj ET\nEMC q 1 0 0 1 200 100 cm[]0 d .5 w 0 0 m 80 0 l S Q "
         b"q 1 0 0 1 200 40 cm 0 .5 0 rg 0 0 80 30 re f Q")


def tight() -> Document:
    with pikepdf.open(io.BytesIO(raw_pdf(TIGHT))) as pdf:
        px = np.full((20, 40, 3), 90, np.uint8)
        pdf.pages[0].Resources.XObject = pikepdf.Dictionary(Im1=pdf.make_stream(
            px.tobytes(), Type=Name.XObject, Subtype=Name.Image, Width=40, Height=20, BitsPerComponent=8,
            ColorSpace=Name.DeviceRGB))
        out = io.BytesIO()
        pdf.save(out)
    return Document(out.getvalue())


@pytest.mark.parametrize("fit", [WHOLE, FILL])
def test_a_picture_right_behind_another_instruction_is_replaced(fit):
    doc, new = tight(), quarters(80, 160)
    doc.arrange("replace_picture", 0, key=key_of(things(doc, "picture")[0]), picture=file(new), fit=fit)
    seen = render.image(render.open_pdf(doc.output())[0], 1)[:, :, :3].astype(int)
    assert off(seen[300 - 260:300 - 200, 50:170], meant(new, fit)) < 0.06
    clean(doc)


@pytest.mark.parametrize("what, args", [
    ("move", {"dx": 30, "dy": -8}), ("copy", {"dx": 90, "dy": 0}), ("remove", {})])
@pytest.mark.parametrize("words", ["First", "Second", "Third"])
def test_text_right_behind_another_instruction_can_be_arranged(what, args, words):
    doc = tight()
    others = {ln.text for ln in doc.page_text(0).lines if words not in ln.text}
    doc.arrange(what, 0, keys=[], lines=[spot(doc, words)], **args)
    clean(doc)
    now = [ln.text for ln in doc.page_text(0).lines]
    assert others <= set(now) and sum(words in t for t in now) == {"move": 1, "copy": 2, "remove": 0}[what]


@pytest.mark.parametrize("what", ["add_row", "remove_row"])
def test_a_row_of_such_text_comes_and_goes(what):
    doc = tight()
    doc.arrange(what, 0, line=spot(doc, "Second"))
    clean(doc)


@pytest.mark.parametrize("kind", ["picture", "line", "box"])
@pytest.mark.parametrize("what", ["move", "copy", "remove"])
def test_things_right_behind_another_instruction_can_be_arranged(kind, what):
    doc = tight()
    n = len(things(doc))
    doc.arrange(what, 0, keys=[key_of(things(doc, kind)[0])], lines=[], **({} if what == "remove" else {"dx": 12, "dy": -9}))
    clean(doc)
    assert len(things(doc)) == n + {"move": 0, "copy": 1, "remove": -1}[what]


def test_a_line_that_starts_with_its_text_can_be_moved():
    doc = Document(raw_pdf(b"BT/F1 12 Tf 14 TL 50 150 Td(First)Tj(Second)'(Third)' ET"))
    before = {ln.text: ln.bbox for ln in doc.page_text(0).lines}
    doc.arrange("move", 0, keys=[], lines=[spot(doc, "Second")], dx=20, dy=-6)
    clean(doc)
    now = {ln.text: ln.bbox for ln in doc.page_text(0).lines}
    assert now["Second"] == pytest.approx([a + b for a, b in zip(before["Second"], (20, -6, 20, -6))], abs=0.05)
    assert all(now[t] == pytest.approx(before[t], abs=0.05) for t in ("First", "Third"))


@pytest.mark.parametrize("at, typed", [(6, "x"), (4, "x"), (11, "x")])
def test_typing_where_the_colour_changes(at, typed):
    doc = Document(raw_pdf(b"BT/F1 12 Tf 50 150 Td 1 0 0 rg(Red )Tj 0 0 1 rg[(blue)]TJ 0 .5 0 rg( green)Tj ET"))
    text = doc.page_text(0).lines[0].text
    doc.edit_text(0, 0, text[:at] + typed + text[at:])
    clean(doc)
    assert doc.page_text(0).lines[0].text == text[:at] + typed + text[at:]
