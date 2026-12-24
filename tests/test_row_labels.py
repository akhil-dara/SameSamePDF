"""Rows with something small and coloured in them: a label with a word, a bar, a field.

Its edges are no limits of the row, wherever it stands, and it goes with the row.
"""
import pytest
from conftest import raw_pdf
from test_objects import clean
from test_row_layouts import TOP, box, card, differs, line, text

from samesamepdf.document import Document

ORDERS = ["Order 1", "Order 2", "Order 3", "Order 4"]
GREEN, BLUE, SAND = ".15 .6 .3 rg", ".88 .93 1 rg", ".96 .94 .88 rg"
HIGH = 24


def square(y, x=180, wide=46, high=13, words="Paid"):
    low = y + (HIGH - high) / 2
    return box(x, low, x + wide, low + high, GREEN) \
        + (text(x + (wide - 17) / 2, low + high / 2 - 2.9, words, 8, ink="1 g") if words else "")


def rounded(y):
    low = y + 5.5
    return GREEN + " " + card(180, low, 226, low + 13, 5) + "f\n" + text(194.5, low + 3.6, "Paid", 8, ink="1 g")


def outlined(y):
    """Only the outline, as four thin boxes."""
    low = y + 5.5
    return "".join(box(*b, GREEN) for b in ((180, low, 226, low + 0.7), (180, low + 12.3, 226, low + 13), (
        180, low, 180.7, low + 13), (225.3, low, 226, low + 13))) + text(194.5, low + 3.6, "Paid", 8)


def framed(y):
    """A background with a border around it, each drawn by itself."""
    low = y + 5.5
    return box(180, low, 226, low + 13, ".85 .95 .88 rg") + f".15 .6 .3 RG .7 w 180.35 {low + 0.35:g} 45.3 12.3 re S 0 G\n" \
        + text(194.5, low + 3.6, "Paid", 8)


INNER = {
    "a label": square, "a narrow label": lambda y: square(y, wide=21), "a rounded label": rounded,
    "an outlined label": outlined, "a label with a border": framed,
    "two labels": lambda y: square(y, 160, 30) + square(y, 193.5, 30, words="Sent"),
    "a bar": lambda y: box(180, y + 8, 230, y + 16, ".85 g") + box(180, y + 8, 210, y + 16, GREEN),
    "a field": lambda y: f".7 w 170 {y + 3:g} 66 18 re S\n" + text(175, y + 9, "Yes", 9)}


def orders(words, inner, colours=("", ""), rules=False):
    out = ""
    for k, w in enumerate(words):
        y = TOP - HIGH * (k + 1)
        out += (box(40, y, 300, y + HIGH, colours[k % 2]) if colours[k % 2] else "") + text(46, y + 8.4, w, 10) \
            + inner(y) + text(250, y + 8.4, "9.50", 10) + (line(40, y, 300, y) if rules else "")
    return raw_pdf((out + text(40, TOP - HIGH * len(words) - 45, "Words below")).encode())


AROUND = {"lines": dict(rules=True), "every other row": dict(colours=(BLUE, "")), "two colours": dict(colours=(BLUE, SAND)),
          "nothing": dict()}


@pytest.mark.parametrize("what", ["add_row", "remove_row"])
@pytest.mark.parametrize("around", AROUND)
@pytest.mark.parametrize("name", INNER)
def test_a_row_is_more_than_the_label_in_it(name, around, what):
    inner, how = INNER[name], AROUND[around]
    doc = Document(orders(ORDERS, inner, **how))
    for k, words in enumerate(ORDERS):
        meant = [*ORDERS[:k + 1], *ORDERS[k:]] if what == "add_row" else [w for w in ORDERS if w != words]
        want = orders(meant, inner, **how)
        lines = doc.page_text(0).lines
        own = next(ln for ln in lines if words in ln.text)
        beside = [ln for ln in lines if abs(ln.base - own.base) < 3] if k == 1 else [own]
        for place in [(doc._place(0, ln.index), ln.text) for ln in beside]:     # from any text in it
            doc.arrange(what, 0, line=place)
            if k == 1 and place[1] == words:
                clean(doc)
            assert not (where := differs(doc.output(), want)), f"{words}, by “{place[1]}”: {where}"
            doc.undo()
    assert doc.output() == doc.base


def test_a_label_under_a_name_is_a_part_of_the_row():
    def draw(words):
        out = ""
        for k, w in enumerate(words):
            y = TOP - 40 * (k + 1)
            out += text(46, y + 24, w, 10) + box(46, y + 5, 90, y + 18, GREEN) + text(59, y + 8.6, "Paid", 8, ink="1 g") \
                + text(250, y + 16, "9.50", 10) + line(40, y, 300, y)
        return raw_pdf((out + text(40, TOP - 40 * len(words) - 45, "Words below")).encode())
    for words, k in (("Order 1", 0), ("Order 2", 1), ("Order 3", 2)):
        doc = Document(draw(ORDERS[:3]))
        own = next(ln for ln in doc.page_text(0).lines if words in ln.text)
        doc.arrange("add_row", 0, line=(doc._place(0, own.index), own.text))
        assert not (where := differs(doc.output(), draw([*ORDERS[:k + 1], *ORDERS[k:3]]))), f"{words}: {where}"
