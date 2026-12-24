"""Which lines of text stand on the same background, as somebody sees it who reads the page."""
import io

import pikepdf
import pytest
from conftest import raw_pdf

from samesamepdf.document import Document
from samesamepdf.flow import overflows, paragraph

BLUE, GREY, WHITE = ".85 .92 1 rg", ".95 g", "1 g"
WORDS = ["The committee met on Tuesday to review the", "budget for the whole year and agreed that all",
         "the spending plan should be published before", "the end of the month and sent to everybody",
         "who asked for a copy of it in writing."]
ROWS = ["Printing paper", "Pens and refills", "Ink", "Lamps for desks"]


def box(x0, y0, x1, y1, fill) -> str:
    return f"{fill} {x0:g} {y0:g} {x1 - x0:g} {y1 - y0:g} re f\n"


def polygon(x0, y0, x1, y1, fill) -> str:
    return f"{fill} {x0:g} {y0:g} m {x1:g} {y0:g} l {x1:g} {y1:g} l {x0:g} {y1:g} l h f\n"


def rounded(x0, y0, x1, y1, fill, r=4) -> str:
    k = r * 0.45
    return (f"{fill} {x0 + r:g} {y0:g} m {x1 - r:g} {y0:g} l {x1 - k:g} {y0:g} {x1:g} {y0 + k:g} {x1:g} {y0 + r:g} c "
            f"{x1:g} {y1 - r:g} l {x1:g} {y1 - k:g} {x1 - k:g} {y1:g} {x1 - r:g} {y1:g} c {x0 + r:g} {y1:g} l "
            f"{x0 + k:g} {y1:g} {x0:g} {y1 - k:g} {x0:g} {y1 - r:g} c {x0:g} {y0 + r:g} l "
            f"{x0:g} {y0 + k:g} {x0 + k:g} {y0:g} {x0 + r:g} {y0:g} c h f\n")


def said(x, y, words, size=11) -> str:
    return f"BT 0 g /F1 {size} Tf {x:g} {y:g} Td ({words}) Tj ET\n"


def text(before="", x=60, after="") -> Document:
    """A paragraph of five lines, 14 points apart, the first of them at a height of 230."""
    return Document(raw_pdf((before + "".join(said(x, 230 - 14 * k, w) for k, w in enumerate(WORDS)) + after).encode(),
                            more=b"/ExtGState<</Half<</ca .5>>/None<</ca 0>>/Full<</ca 1>>>>"))


def lines_of(doc) -> list:
    lines = doc.page_text(0).lines
    return paragraph(lines, next(ln.index for ln in lines if ln.text == WORDS[0]))[0]


SAME = {
    "a white page": "",
    "one box behind all of it": box(40, 100, 340, 260, GREY),
    "a white card on a coloured banner": box(0, 200, 400, 300, ".1 .3 .6 rg") + box(40, 100, 340, 260, WHITE),
    "a grey card on it": box(0, 200, 400, 300, ".1 .3 .6 rg") + box(40, 100, 340, 260, GREY),
    "a card with round corners on it": box(0, 200, 400, 300, ".1 .3 .6 rg") + rounded(40, 100, 340, 260, WHITE),
    "a gradient in many strips": "".join(box(0, 288 - 12 * k, 400, 300 - 12 * k, f"{.99 - .003 * k:.3f} {.99 - .003 * k:.3f} 1 rg")
                                         for k in range(25)),
    "a banner that a clip hides": "q 0 0 10 10 re W n " + box(0, 200, 400, 300, ".1 .3 .6 rg") + "Q\n",
    "a banner that nobody can see": "/None gs " + box(0, 200, 400, 300, ".1 .3 .6 rg") + "/Full gs\n",
    "boxes of one colour that touch": "".join(box(40, 226 - 14 * k, 340, 240 - 14 * k, BLUE) for k in range(5)),
    "a badge at the start of a line": rounded(54, 199, 84, 214, BLUE),
    "words that are marked": box(60, 227, 100, 239, "1 1 0 rg") + box(59, 199, 283, 211, "1 1 0 rg"),
    "a thick line under a word": box(60, 226, 100, 228, "0 g"),
}
APART = {
    "a banner behind the first two lines": box(0, 212, 400, 300, GREY),
    "a polygon behind them": polygon(0, 212, 400, 300, GREY),
    "a box with round corners behind them": rounded(30, 212, 400, 300, GREY),
    "a box that lets half through": "/Half gs " + box(0, 212, 400, 300, GREY) + "/Full gs\n",
    "a white card that ends there": box(0, 100, 400, 300, GREY) + box(30, 212, 400, 290, WHITE),
    "cards of one colour with a gap": box(40, 212, 340, 250, BLUE) + box(40, 150, 340, 209, BLUE),
}


@pytest.mark.parametrize("name", SAME)
def test_a_paragraph_stays_one_where_no_change_is_to_be_seen(name):
    doc = text(SAME[name])
    assert lines_of(doc) == [0, 1, 2, 3, 4]
    assert doc.find("published before the end of the month")


@pytest.mark.parametrize("name", APART)
def test_a_paragraph_ends_where_its_background_changes(name):
    assert lines_of(text(APART[name])) == [0, 1]


def separation(data: bytes) -> bytes:
    """/CS0 is a spot colour, of which 1 is all of it and 0 is nothing."""
    pdf, out = pikepdf.open(io.BytesIO(data)), io.BytesIO()
    how = pdf.make_stream(b"{dup .15 mul exch dup .08 mul exch pop 0 0}", FunctionType=4, Domain=[0, 1],
                          Range=[0, 1, 0, 1, 0, 1, 0, 1])
    pdf.pages[0].Resources.ColorSpace = pikepdf.Dictionary(CS0=pikepdf.Array(
        [pikepdf.Name.Separation, pikepdf.Name.Spot, pikepdf.Name.DeviceCMYK, how]))
    pdf.save(out)
    return out.getvalue()


def table(kind: str) -> Document:
    """Rows of 20 points, of which the first and the third are coloured."""
    out = box(40, 174, 240, 254, BLUE) if kind == "white rows" else ""
    for k in range(4):
        low = 234 - 20 * k
        if kind == "white rows":
            out += box(40, low, 240, low + 20, WHITE) if k % 2 else ""
        elif k % 2 == 0:
            out += {"boxes": lambda: box(40, low, 240, low + 20, BLUE), "polygons": lambda: polygon(40, low, 240, low + 20, BLUE),
                    "tight cells": lambda: box(48, low, 130, low + 20, BLUE) + box(130, low, 240, low + 20, BLUE),
                    "a cell full of text": lambda: box(48, low, 123.5, low + 20, BLUE) + box(123.5, low, 240, low + 20, BLUE),
                    "a spot colour": lambda: box(40, low, 240, low + 20, "/CS0 cs 1 scn"),
                    "round corners": lambda: rounded(40, low, 240, low + 20, BLUE)}[kind]()
    data = raw_pdf((out + "".join(said(50, 240 - 20 * k, w) + said(180, 240 - 20 * k, "9.50") for k, w in enumerate(ROWS))).encode())
    return Document(separation(data) if "spot" in kind else data)


@pytest.mark.parametrize("kind", ["boxes", "polygons", "white rows", "tight cells", "a cell full of text", "a spot colour",
                                  "round corners"])
def test_words_do_not_move_into_the_next_row(kind):
    doc = table(kind)
    lines = doc.page_text(0).lines
    at = next(ln.index for ln in lines if ln.text == ROWS[0])
    assert paragraph(lines, at)[0] == [at]
    for new in ("Printing paper in", "Printing paper in white", "Printing paper in white and in blue"):
        assert not overflows(lines, doc.preview_text(0, at, new)[1].line, at)
    doc.replace_all(ROWS[0], ROWS[0] + " in white and in blue", True)
    assert [ln.text for ln in doc.page_text(0).lines if ln.text != "9.50"] == [ROWS[0] + " in white and in blue", *ROWS[1:]]
