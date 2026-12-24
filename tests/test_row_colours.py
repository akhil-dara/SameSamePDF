"""Rows that take turns in colour still do after a row was added or deleted, however they are drawn."""
import pytest
from conftest import raw_pdf
from test_objects import clean
from test_row_layouts import TOP, box, differs, line, text

from samesamepdf.document import Document

ROWS = ["One", "Two", "Three", "Four", "Five"]
BLUE, SAND, GREEN = ".85 .92 1 rg", ".97 .9 .75 rg", ".6 .9 .6 rg"
STATES = b"/ExtGState<</Faint<</ca .12>>/Full<</ca 1>>>>"


def rects(spots, a=40, b=240) -> str:
    return " ".join(f"{a:g} {y0:g} {b - a:g} {y1 - y0:g} re" for y0, y1 in spots)


def every(colours, how=lambda y0, y1, fill: box(40, y0, 240, y1, fill)):
    """The background of each row in front of its text."""
    return lambda spots: ("", [how(*s, colours[k % 2]) if colours[k % 2] else "" for k, s in enumerate(spots)])


def at_once(colours):
    """All backgrounds of one colour in one path, before the text."""
    return lambda spots: ("".join(f"{colour} {rects(spots[k::2])} f\n" for k, colour in enumerate(colours)
                                  if colour and spots[k::2]), [""] * len(spots))


def on_a_table(spots):
    """A box in one colour under the table, and white rows on it."""
    whole = box(40, spots[-1][0], 240, spots[0][1], BLUE)
    return whole, [f"1 g {rects([s])} f\n" if k % 2 else "" for k, s in enumerate(spots)]


def polygon(y0, y1, fill):
    return f"{fill} 40 {y0:g} m 240 {y0:g} l 240 {y1:g} l 40 {y1:g} l h f*\n"


def bordered(y0, y1, fill):
    return f"{fill} .6 G .5 w {rects([(y0, y1)])} B\n"


def in_cells(y0, y1, fill):
    return box(40, y0, 150, y1, fill) + box(150, y0, 240, y1, fill)


WAYS = {
    "one colour": every((BLUE, "")), "the other rows": every(("", BLUE)), "two colours": every((BLUE, SAND)),
    "one colour at once": at_once((BLUE, "")), "two colours at once": at_once((BLUE, SAND)),
    "borders": every((BLUE, "1 g"), bordered), "cells": every((BLUE, ""), in_cells),
    "cells in two colours": every((BLUE, SAND), in_cells), "polygons": every((BLUE, ""), polygon),
    "white rows on a colour": on_a_table,
    "opacity": every(("/Faint gs 0 g", "/Full gs .97 .9 .75 rg")),
    "one kind faint": every(("/Faint gs 0 g", "")),
}
KINDS = ("alike", "a mark in each", "a mark in one", "empty at the end", "bold", "red", "a coloured cell", "higher")


def sheet(words, way, kind="alike", end=False) -> bytes:
    y, spots, out = TOP, [], ""
    for w in words:
        high = 34 if kind == "higher" and w == "Three" else 20
        spots.append((y - high, y))
        y -= high
    before, backs = WAYS[way](spots)
    for w, (y0, y1), back in zip(words, spots, backs):
        own = w == "Three"
        out += back + ("/Full gs\n" if "gs" in back else "")
        if kind == "a coloured cell" and own:
            out += box(150, y0, 240, y1, GREEN)
        if w:
            out += text(46, y1 - 14, w, font=2 if kind == "bold" and own else 1, ink="1 0 0 rg" if kind == "red" and own else "0 g")
            out += text(156, y1 - 14, "x") + (text(46, y1 - 27, "goes on") if y1 - y0 > 30 else "")
        if kind == "a mark in each" or kind == "a mark in one" and w == "Four":
            out += box(200, y1 - 15, 210, y1 - 5, ".8 .2 .2 rg") if w else ""
    return raw_pdf((before + out + (line(40, y, 240, y) if end else "") + text(40, y - 40, "Words below")).encode(),
                   more=STATES)


CASES = [(way, kind) for way in WAYS for kind in KINDS
         if way in ("one colour", "two colours") or kind in ("alike", "a mark in each", "higher")]


@pytest.mark.parametrize("what", ["add_row", "remove_row"])
@pytest.mark.parametrize("way, kind", CASES, ids=lambda v: v)
def test_the_colours_still_take_turns(way, kind, what):
    # Without a line at the end nobody can tell how many empty rows there are.
    for end in (True,) if kind == "empty at the end" else (False, True):
        rows = ROWS[:4] + ["", ""] if kind == "empty at the end" else ROWS
        for k, w in enumerate(filter(None, rows)):
            doc = Document(sheet(rows, way, kind, end))
            place = next((doc._place(0, ln.index), ln.text) for ln in doc.page_text(0).lines if ln.text.startswith(w))
            plan = doc.arrange(what, 0, line=place)
            clean(doc)
            meant = [*rows[:k + 1], *rows[k:]] if what == "add_row" else [r for r in rows if r != w]
            where = differs(doc.output(), sheet(meant, way, kind, end))
            assert not where, f"{w}, line at the end: {end}: {where} {plan.offers}"
            doc.undo()
            assert doc.output() == doc.base
