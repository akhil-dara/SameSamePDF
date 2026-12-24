"""A page with one more row, or with one row fewer, looks as if it had been drawn that way."""
import io
import re
from collections import Counter

import numpy as np
import pikepdf
import pytest
from conftest import raw_pdf
from pikepdf import Array, Dictionary, Name
from reportlab.pdfbase.pdfmetrics import stringWidth
from test_objects import clean

from samesamepdf import objects, render
from samesamepdf import rows as finder
from samesamepdf.arrange import Work
from samesamepdf.document import Document
from samesamepdf.edit import EditError

ENTRIES = ["First entry", "Second entry", "Third entry", "Fourth entry"]
TOP = 285


def text(x, y, words, size=11, font=1, ink="0 g"):
    return f"BT {ink} /F{font} {size} Tf {x:g} {y:g} Td ({words}) Tj ET\n"


def box(x0, y0, x1, y1, fill):
    return f"{fill} {x0:g} {y0:g} {x1 - x0:g} {y1 - y0:g} re f\n"


def line(x0, y0, x1, y1, width=0.5):
    return f"{width:g} w {x0:g} {y0:g} m {x1:g} {y1:g} l S\n"


def circle(x, y, r):
    k = 0.5523 * r
    return (f"{x + r:g} {y:g} m {x + r:g} {y + k:g} {x + k:g} {y + r:g} {x:g} {y + r:g} c "
            f"{x - k:g} {y + r:g} {x - r:g} {y + k:g} {x - r:g} {y:g} c "
            f"{x - r:g} {y - k:g} {x - k:g} {y - r:g} {x:g} {y - r:g} c "
            f"{x + k:g} {y - r:g} {x + r:g} {y - k:g} {x + r:g} {y:g} c h ")


def card(x0, y0, x1, y1, r):
    k = 0.45 * r
    return (f"{x0 + r:g} {y0:g} m {x1 - r:g} {y0:g} l {x1 - k:g} {y0:g} {x1:g} {y0 + k:g} {x1:g} {y0 + r:g} c "
            f"{x1:g} {y1 - r:g} l {x1:g} {y1 - k:g} {x1 - k:g} {y1:g} {x1 - r:g} {y1:g} c "
            f"{x0 + r:g} {y1:g} l {x0 + k:g} {y1:g} {x0:g} {y1 - k:g} {x0:g} {y1 - r:g} c "
            f"{x0:g} {y0 + r:g} l {x0:g} {y0 + k:g} {x0 + k:g} {y0:g} {x0 + r:g} {y0:g} c h ")


def each(how, step=20, tail=30):
    """A page with the same drawing for each entry. how: draws one, from its lower edge and its words."""
    def draw(words):
        return "".join(how(TOP - step * (k + 1), w) for k, w in enumerate(words)) \
            + text(40, TOP - step * len(words) - tail, "Words below")
    return draw


def cells(y, w):
    return "".join(f".6 w {a} {y:g} {b - a} 20 re S\n" for a, b in ((40, 150), (150, 240))) \
        + text(46, y + 6, w) + text(156, y + 6, "x")


def two_boxes(y, w):
    return f"0 g 40 {y:g} 100 20 re 41 {y + 1:g} 98 18 re f*\n" + text(46, y + 6, w)


def outlines(y, w):
    """The background and the borders of a cell as polygons, as Office writes them."""
    def flat(x0, y0, x1, y1):
        return f"{x0:g} {y0:g} m {x1:g} {y0:g} l {x1:g} {y1:g} l {x0:g} {y1:g} l h f*\n"
    return ".8 .9 1 rg " + flat(40, y, 240, y + 20) + "0 g " + flat(40, y - 0.25, 240, y + 0.25) + text(46, y + 6, w)


def bullet(y, w):
    return "0 g " + circle(46, y + 9, 2.2) + "f\n" + text(56, y + 5, w)


def tick(y, w):
    return f".8 w 40 {y + 4:g} 9 9 re S\n" + text(56, y + 5, w)


def label_and_box(y, w):
    return text(40, y + 6, w) + f".7 w 130 {y + 1:g} 150 18 re S\n" + text(135, y + 6, "Value of " + w.split()[0])


def bar(y, w):
    return text(40, y + 5, w) + box(200, y + 5, 300, y + 13, ".85 g") + box(200, y + 5, 260, y + 13, ".2 .5 .8 rg")


def numbered(y, w):
    return ".2 .5 .8 rg " + circle(48, y + 9, 8) + "f\n" + text(45, y + 5, "1", 10, 2, "1 g") + text(66, y + 5, w)


def turned(y, w):
    return line(40, y, 240, y) + f"BT 0 g /F1 9 Tf 0 1 -1 0 60 {y + 5:g} Tm ({w.split()[0]}) Tj ET\n" + text(80, y + 14, w)


def striped(colours, heights=(20,), first=False, rules=False):
    """A heading, and rows that take turns in colour. first: all backgrounds come before the text."""
    def draw(words):
        y, back, out = TOP - 20, box(40, TOP - 20, 240, TOP, ".6 .7 .95 rg"), text(46, TOP - 14, "Heading", font=2)
        for k, w in enumerate(words):
            high = heights[ENTRIES.index(w) % len(heights)]
            shade = box(40, y - high, 240, y, colours[k % 2]) if colours[k % 2] else ""
            t = text(46, y - 14, w) + (text(46, y - 27, "goes on") if high > 25 else "") + text(166, y - 14, "x")
            if first:
                back += shade
            else:
                t = shade + t
            y -= high
            out += t
            if rules:       # a line over the background of the next row would be covered by half
                out += line(40, y + 0.3, 240, y + 0.3)
        return back + out + text(40, y - 30, "Words below")
    return draw


def followed(colours, first="Heading", gap=36, size=13):
    """Striped rows, then other text and the next table: the nearest line below the last row is not its own."""
    def draw(words):
        y = TOP - 20 * (len(words) + 1)
        out = "".join(box(40, TOP - 20 * (k + 2), 240, TOP - 20 * (k + 1), colours[k % 2]) if colours[k % 2] else ""
                      for k in range(len(words))) + box(40, TOP - 20, 240, TOP, ".6 .7 .95 rg") + text(46, TOP - 14, "Top", font=2)
        out += "".join(text(46, TOP - 20 * (k + 2) + 6, w) + box(160, TOP - 20 * (k + 2) + 3, 190, TOP - 20 * (k + 2) + 17, ".8 .3 .2 rg")
                       + text(166, TOP - 20 * (k + 2) + 6, "x", ink="1 g") for k, w in enumerate(words))
        return out + text(40, y + 6 - gap, first, size, 2 if size > 11 else 1) + line(40, y - gap - 6, 240, y - gap - 6) \
            + text(46, y - gap - 20, "Another table") + line(40, y - gap - 26, 240, y - gap - 26)
    return draw


def before(words):
    """The same above a table: its first row has no line above it, but the end of the last table."""
    y = TOP - 60
    return line(40, TOP, 240, TOP) + text(40, TOP - 26, "Heading", 13, 2) + "".join(
        (box(40, y - 20 * (k + 1), 240, y - 20 * k, ".9 g") if k % 2 else "") + text(46, y - 20 * k - 14, w)
        + text(166, y - 20 * k - 14, "x") for k, w in enumerate(words)) + text(40, y - 20 * len(words) - 40, "Words below")


def closed(words):
    """Rows of one colour, a line under the heading and one at the end."""
    y = TOP - 20 * (len(words) + 1)
    return box(40, TOP - 20, 240, TOP, ".7 .8 1 rg") + "".join(
        box(40, TOP - 20 * (k + 2), 240, TOP - 20 * (k + 1), "1 .95 .85 rg") for k in range(len(words))) \
        + line(40, TOP - 20, 240, TOP - 20, 1) + line(40, y, 240, y, 1) + text(46, TOP - 14, "Heading", font=2) \
        + "".join(text(46, TOP - 20 * (k + 2) + 6, w) for k, w in enumerate(words)) + text(40, y - 30, "Words below")


def merged(label, way=0):
    """The first column is one cell over all rows, with its words in the middle."""
    def draw(words):
        low, high = TOP - 20 * len(words), TOP
        mid = (low + high) / 2
        out = line(40, high, 280, high) + line(40, low, 280, low) + "".join(
            line(110, high - 20 * k, 280, high - 20 * k) for k in range(1, len(words)))
        out += "".join(line(x, low, x, high) for x in (40, 110, 200, 280))
        if way:
            out += f"BT 0 g /F1 11 Tf 0 1 -1 0 70 {mid - 14:g} Tm ({label[0]}) Tj ET\n"
        else:
            out += "".join(text(44, mid + 6.5 * (len(label) - 1) - 4 - 13 * k, w) for k, w in enumerate(label))
        return out + "".join(text(116, high - 14 - 20 * k, w) + text(206, high - 14 - 20 * k, "x")
                             for k, w in enumerate(words)) + text(40, low - 30, "Words below")
    return draw


def round_frame(words):
    n = len(words)
    return "1 w " + card(40, TOP - 20 * n, 240, TOP, 8) + "S\n" + "".join(
        line(40, TOP - 20 * k, 240, TOP - 20 * k) for k in range(1, n)) + "".join(
        text(50, TOP - 14 - 20 * k, w) for k, w in enumerate(words)) + text(40, TOP - 20 * n - 30, "Words below")


def quotation(words):
    low = TOP - 18 * len(words) - 4
    return box(40, low, 43, TOP, ".7 g") + "".join(text(54, TOP - 16 - 18 * k, w) for k, w in enumerate(words)) \
        + text(40, low - 24, "Words below")


def over_a_chart(words):
    """What follows a list is not always under it."""
    out, y = "".join(text(40, TOP - 14 - 18 * k, w) for k, w in enumerate(words)), TOP - 14 - 18 * len(words)
    out += text(150, y - 14, "Sales per month", font=2) + line(60, y - 100, 340, y - 100, 1) + line(60, y - 100, 60, y - 26, 1)
    return out + "".join(box(80 + 60 * k, y - 100, 110 + 60 * k, y - 100 + h, ".3 .5 .8 rg") + text(
        88 + 60 * k, y - 96 + h, str(h), 9) for k, h in enumerate((40, 55, 45, 60)))


def watermarked(words):
    draft = "BT .85 g /F2 50 Tf .7071 .7071 -.7071 .7071 120 70 Tm (DRAFT) Tj ET\n"
    return draft + each(lambda y, w: line(60, y, 260, y) + text(66, y + 6, w))(words)


def roomy(words):
    """Rows that are much higher than their text, which stands close under the line."""
    return line(40, TOP, 240, TOP) + text(46, TOP - 11, "Heading", font=2) + line(40, TOP - 24, 240, TOP - 24) + "".join(
        text(46, TOP - 35 - 24 * k, w) + text(166, TOP - 35 - 24 * k, "x") + line(40, TOP - 48 - 24 * k, 240, TOP - 48 - 24 * k)
        for k, w in enumerate(words)) + text(40, TOP - 24 * len(words) - 70, "Words below")


def under_a_heading(words):
    """No lines, and the heading is closer to the first row than the rows are to each other."""
    return text(40, TOP - 14, "Heading", font=2) + "".join(
        text(40, TOP - 30 - 22 * k, w) + text(166, TOP - 30 - 22 * k, "x") for k, w in enumerate(words)) \
        + text(40, TOP - 22 * len(words) - 52, "Words below")


def parted(head=0.0, grid=False, colours=("",), small=False):
    """Lines between the rows, but none under the last one, as web pages print their tables.

    head: how thick the line under a heading is. small: with a description under each name."""
    def draw(words):
        fills, out, y, high = "", "", TOP, 34 if small else 20
        for k, w in enumerate([*(["Heading"] if head else []), *words]):
            first, f = k == bool(head), 2 if head and k == 0 else 1
            if (fill := colours[(k - bool(head)) % len(colours)]) and f == 1:
                fills += box(40, y - high, 240, y, fill)
            out += (line(40, y, 240, y, head if head and first else 0.5) if k or grid else "") \
                + text(46, y - 13, w, font=f) + text(166, y - 13, "x", font=f) \
                + text(46, y - 26, f"about the {w[:3]}", 8) * small \
                + "".join(line(x, y, x, y - high) for x in (40, 160, 240)) * grid
            y -= high
        return fills + out + text(40, y - 30, "Words below")
    return draw


def bordered(inside, colours=(".9 g", "")):
    """Coloured rows with borders that are thin boxes: at the top of each row, or between two of them."""
    def draw(words):
        fills, out, y = "", "", TOP
        for k, w in enumerate(words):
            if k:
                out += box(40, y - 0.75, 240, y, ".5 g")
                y -= 0 if inside else 0.75
            if fill := colours[k % len(colours)]:
                fills += box(40, y - 20, 240, y, fill)
            out += text(46, y - 13, w) + text(166, y - 13, "x")
            y -= 20
        return fills + out + text(40, y - 30, "Words below")
    return draw


LAYOUTS = {
    "borders inside coloured rows": bordered(True), "borders inside, even rows coloured": bordered(True, ("", ".9 g")),
    "borders between coloured rows": bordered(False), "borders between, all coloured": bordered(False, (".9 g",)),
    "lines between rows": parted(), "lines between rows and a heading": parted(head=0.5),
    "lines between rows, a thicker one first": parted(head=1.5), "cells without an end": parted(head=0.5, grid=True),
    "lines between rows, every other coloured": parted(colours=(".9 g", "")), "every even coloured": parted(
        colours=("", ".9 g")), "lines between coloured rows": parted(head=1.5, colours=(".9 .95 1 rg",)),
    "lines between rows with a description": parted(small=True),
    "rows with much room": roomy, "a heading close above": under_a_heading,
    "lines": each(lambda y, w: line(40, y, 240, y) + text(46, y + 6, w) + text(180, y + 6, "x")),
    "cells": each(cells), "cells drawn as two boxes": each(two_boxes, 22), "polygons": each(outlines),
    "cells with gaps": each(lambda y, w: box(41, y + 1, 139, y + 19, ".8 .9 1 rg") + box(141, y + 1, 239, y + 19, ".8 .9 1 rg")
                            + text(46, y + 6, w) + text(146, y + 6, "x")),
    "cards": each(lambda y, w: ".8 .9 1 rg " + card(40, y + 5, 240, y + 35, 6) + "f\n" + text(50, y + 15, w), 40),
    "bullets": each(bullet, 18), "boxes to tick": each(tick, 18), "labels and boxes": each(label_and_box, 24),
    "bars": each(bar, 18), "numbers in circles": each(numbered, 24), "turned words": each(turned, 36),
    "colours": striped((".95 .9 .8 rg", ".85 .92 1 rg")),
    "colours, backgrounds first": striped((".95 .9 .8 rg", ".85 .92 1 rg"), first=True),
    "colours, rows of any height": striped((".95 .9 .8 rg", ".85 .92 1 rg"), (20, 33)),
    "colours and lines": striped((".95 .9 .8 rg", ".85 .92 1 rg"), rules=True),
    "every other row": striped((".9 g", "")), "every other row, first": striped((".9 g", ""), first=True),
    "every even row": striped(("", ".9 g")), "every other row, then a heading": followed((".9 g", "")),
    "every even row, then a heading": followed(("", ".9 g"), gap=26),
    "every other row, then a sentence": followed((".9 g", ""), "Some words about it", 30, 11), "after another table": before,
    "one colour": closed, "round frame": round_frame, "quotation": quotation, "chart": over_a_chart,
    "watermark": watermarked, "merged cell": merged(["Group"]), "merged cell, 3 lines": merged(["All of", "these are", "here"]),
    "merged cell, turned": merged(["Group"], 1)}


def look(data):
    return np.asarray(render.image(render.open_pdf(data)[0], 2)).astype(int)[..., :3]


def differs(data, want) -> str:
    """Where a page looks different from another one: letters and lines, or a pale background."""
    gap = abs(look(data) - look(want)).max(axis=2)
    for least, most in ((40, 12), (12, 300)):
        if (other := gap > least).sum() >= most:
            return f"{other.sum()} pixels at {np.argwhere(other)[[0, -1]].tolist()}"
    return ""


@pytest.mark.parametrize("what", ["add_row", "remove_row"])
@pytest.mark.parametrize("name", LAYOUTS)
def test_a_changed_page_looks_as_if_it_had_been_drawn_that_way(name, what):
    draw = LAYOUTS[name]
    for k, words in enumerate(ENTRIES):
        doc = Document(raw_pdf(draw(ENTRIES).encode()))
        place = next((doc._place(0, ln.index), ln.text) for ln in doc.page_text(0).lines if words in ln.text)
        doc.arrange(what, 0, line=place)
        clean(doc)
        meant = [*ENTRIES[:k + 1], *ENTRIES[k:]] if what == "add_row" else [w for w in ENTRIES if w != words]
        assert not (where := differs(doc.output(), raw_pdf(draw(meant).encode()))), f"{words}: {where}"
        doc.undo()
        assert doc.output() == doc.base


@pytest.mark.parametrize("what", ["add_row", "remove_row"])
@pytest.mark.parametrize("name", [n for n, draw in LAYOUTS.items() if "(Words below)" in draw(ENTRIES)])
def test_what_follows_a_table_can_stay_where_it_is(name, what):
    """All rows move, however much room there is in them, and nothing else does."""
    y = float(re.search(r"([\d.]+) Td \(Words below", LAYOUTS[name](ENTRIES))[1]) - 40

    def draw(words):
        return raw_pdf(re.sub(r"[\d.]+(?= Td \(Words below)", f"{y:g}", LAYOUTS[name](words)).encode())
    for k, words in enumerate(ENTRIES):
        doc = Document(draw(ENTRIES))
        place = next((doc._place(0, ln.index), ln.text) for ln in doc.page_text(0).lines if words in ln.text)
        doc.arrange(what, 0, line=place, stay=True)
        clean(doc)
        meant = [*ENTRIES[:k + 1], *ENTRIES[k:]] if what == "add_row" else [w for w in ENTRIES if w != words]
        assert not (where := differs(doc.output(), draw(meant))), f"{words}: {where}"


@pytest.mark.parametrize("rules", [True, False])
@pytest.mark.parametrize("after", [{46: "Thank you."}, {40: "Words below"}, {46: "Notes about it"}, {46: "Total", 166: "1,200"}],
                         ids=["thanks", "words", "notes", "a total"])
@pytest.mark.parametrize("font", [1, 2])
def test_the_only_row_under_a_heading_is_as_high_as_that(rules, after, font):
    """The text below the table begins where a cell does, and is further away than another row would be."""
    def draw(n):
        out = "".join(text(at, TOP - 13, w, font=2) for at, w in ((46, "Item"), (166, "Price")))
        out += (line(40, TOP, 240, TOP) + line(40, TOP - 20, 240, TOP - 20)) * rules
        for k in range(n):
            out += text(46, TOP - 33 - 20 * k, "Talks") + text(166, TOP - 33 - 20 * k, "1,200")
        return raw_pdf((out + "".join(text(x, TOP - 50 - 20 * n, w, font=font) for x, w in after.items())).encode())
    doc = Document(draw(1))
    for n in (2, 3):
        place = [(doc._place(0, ln.index), ln.text) for ln in doc.page_text(0).lines if "Talks" in ln.text][-1]
        doc.arrange("add_row", 0, line=place)
        clean(doc)
        assert not (where := differs(doc.output(), draw(n))), (n, where)


@pytest.mark.parametrize("rules", [True, False])
@pytest.mark.parametrize("gap", [22, 26, 40])
@pytest.mark.parametrize("below", [1, 2, 3])
@pytest.mark.parametrize("item", ["Consulting in October", "Consulting in October and in the first week of November"])
def test_the_words_below_a_bill_with_one_item_are_no_part_of_it(rules, gap, below, item):
    """Its next word would have had no room behind the name of the item, but it is too far away."""
    def draw(n):
        out = "".join(text(x, TOP - 13, w, font=2) for x, w in ((46, "Item"), (200, "Hours"), (270, "Price")))
        out += (line(40, TOP, 320, TOP, 1) + line(40, TOP - 21, 320, TOP - 21)) * rules
        y = TOP - 13
        for _ in range(n):
            y -= 23
            out += text(200, y, "4") + text(270, y, "480.00")
            for k, part in enumerate(wrapped(item, 140)):
                y -= 13 * (k > 0)
                out += text(46, y, part)
        return raw_pdf((out + "".join(text(46, y - gap - 14 * k, w) for k, w in enumerate(
            ("Please pay within 14 days.", "Thank you.", "Our bank is in the town.")[:below]))).encode())
    doc = Document(draw(1))
    for pick in ("Consulting", "480.00"):
        ln = next(ln for ln in doc.page_text(0).lines if ln.text.startswith(pick))
        for what, n in (("add_row", 2), ("remove_row", 0)):
            doc.arrange(what, 0, line=(doc._place(0, ln.index), ln.text))
            clean(doc)
            assert not (where := differs(doc.output(), draw(n))), (what, pick, where)
            doc.undo()


def between_lines(words, at, under=11, last=True, columns=2, grid=False, total=""):
    """Rows of 24 points between lines, a paragraph, and the first line of another table.

    last: whether the last row has a line under it. total: a bold last row without a line under it."""
    out = "".join(text(40, at - 14 * k, w) for k, w in enumerate(("A paragraph about it", "with a second line")))
    out += line(40, at - 40, 240, at - 40)
    for k, w in enumerate([*words, total] if total else words):
        y, font = TOP - 24 * k, 2 if total and k == len(words) else 1
        out += text(46, y - under, w, font=font) + text(166, y - under, "x", font=font) * (columns - 1) if w else ""
        out += "".join(line(x, y, x, y - 24) for x in (40, 160, 240)) if grid else ""
        out += line(40, y - 24, 240, y - 24) if k < len(words) - (not last) else ""
    return raw_pdf((line(40, TOP, 240, TOP) + out).encode())


@pytest.mark.parametrize("words, how", [
    (ENTRIES, {}), (ENTRIES, {"last": False}), (ENTRIES, {"under": 20}), (ENTRIES, {"columns": 1}),
    ([ENTRIES[0], "", *ENTRIES[1:]], {}), (ENTRIES, {"grid": True}), (ENTRIES, {"grid": True, "under": 20}),
    (ENTRIES, {"total": "All of them"})],
    ids=["a line at the end", "none at the end", "text low in its row", "one column", "an empty row",
         "upright lines", "upright lines, text low", "a total"])
@pytest.mark.parametrize("below", [12, 18, 40])
def test_lines_show_where_a_table_ends(words, how, below):
    """What stands close below the last line is no part of the table, and what is between lines is."""
    at = TOP - 24 * (len(words) + ("total" in how)) - below
    for k, w in enumerate(words):
        if w and (k < len(words) - 1 or how.get("last", True)):
            doc = Document(between_lines(words, at, **how))
            place = next((doc._place(0, ln.index), ln.text) for ln in doc.page_text(0).lines if w in ln.text)
            doc.arrange("remove_row", 0, line=place, stay=True)
            clean(doc)
            meant = between_lines(words[:k] + words[k + 1:], at, **how)
            assert not (where := differs(doc.output(), meant)), f"{w}: {where}"


@pytest.mark.parametrize("high", [16, 24, 70])
@pytest.mark.parametrize("below", [12, 40])
def test_a_heading_between_rows_is_part_of_the_table(high, below):
    """Its row has another height and another font than the others."""
    at = TOP - 96 - high - below

    def draw(words):
        y, out = TOP, line(40, TOP, 240, TOP) + text(40, at, "A paragraph about it") + line(40, at - 20, 240, at - 20)
        for w in words:
            bold = w == "Group"
            out += text(46, y - 11, w, font=2 if bold else 1) + text(166, y - 11, "x") * (not bold)
            y -= high if bold else 24
            out += line(40, y, 240, y)
        return raw_pdf(out.encode())
    words = [*ENTRIES[:2], "Group", *ENTRIES[2:]]
    for w in ENTRIES:
        doc = Document(draw(words))
        place = next((doc._place(0, ln.index), ln.text) for ln in doc.page_text(0).lines if w in ln.text)
        doc.arrange("remove_row", 0, line=place, stay=True)
        clean(doc)
        assert not (where := differs(doc.output(), draw([v for v in words if v != w]))), f"{w}: {where}"


@pytest.mark.parametrize("words", [["One", "Two", "Three with/a second line"], ["One", "Two with/a second line", "Three"],
                                   ["One", "Two with/a second line", "Three with/a second line"]], ids=str)
@pytest.mark.parametrize("middle", [False, True, 2], ids=["top", "middle", "foot"])
@pytest.mark.parametrize("step", [13, 16])
def test_the_text_of_a_cell_can_have_several_lines(words, middle, step):
    """The last row has no line under it, and moves with all of its lines and the one above it. The
    other cells can be in the middle of its height, so that they are on no line with its text, or at its foot,
    beside its last line."""
    def draw(words):
        out, y = "", TOP
        for k, w in enumerate(words):
            more = step * w.count("/")
            out += (line(40, y, 240, y) if k else "") + "".join(
                text(46, y - 13 - step * n, part) for n, part in enumerate(w.split("/"))) \
                + text(166, y - 13 - more / 2 * middle, "x")
            y -= 20 + more
        return raw_pdf((out + text(40, y - 40, "Words below")).encode())
    doc = Document(draw(words))
    for k, w in enumerate(words):
        for part in w.split("/"):
            place = [(doc._place(0, ln.index), ln.text) for ln in doc.page_text(0).lines if part in ln.text]
            place = place[-1 if k == 2 else 0]
            for what, meant in (("add_row", [*words[:k + 1], *words[k:]]), ("remove_row", [*words[:k], *words[k + 1:]])):
                doc.arrange(what, 0, line=place)
                clean(doc)
                assert not (where := differs(doc.output(), draw(meant))), (what, part, where)
                doc.undo()


def lined(rows, y=TOP, step=20, size=11, first=True, last=True, right=240):
    """Rows of two cells with lines between them."""
    return "".join(text(46, y - 13 - step * k, a, size) + text(166, y - 13 - step * k, b, size)
                   + line(40, y - step * k, right, y - step * k) * (k > 0 or first) for k, (a, b) in enumerate(rows)) \
        + line(40, y - step * len(rows), right, y - step * len(rows)) * last


def wrapped(words, room, size=11):
    lines, now = [], ""
    for w in words.split():
        if now and stringWidth(f"{now} {w}", "Helvetica", size) > room:
            lines.append(now)
            now = ""
        now = f"{now} {w}".strip()
    return [*lines, now]


@pytest.mark.parametrize("step", [13, 16])
@pytest.mark.parametrize("after", ["Words below", "Thank you."])
@pytest.mark.parametrize("above", ["Writing and checking of long texts|News for the staff and letters to the members of the club",
                                   "Writing|News for the staff"], ids=["long", "short"])
def test_the_text_of_all_cells_of_the_last_row_can_wrap(step, after, above):
    """Where it goes on, the next word had no room. Text after the table is no part of it."""
    rows = ["Planning|Weekly talks with all of the teams about what comes next", above,
            "Care for the plants in the big hall|Water them twice a week and count what is left of them in spring"]

    def draw(some):
        out, y = "", TOP
        for k, w in enumerate(some):
            cells = [wrapped(c, room) for c, room in zip(w.split("|"), (104, 180))]
            out += line(40, y, 350, y) * (k > 0) + "".join(
                text(x, y - 13 - step * n, part) for x, c in zip((46, 164), cells) for n, part in enumerate(c))
            y -= 20 + step * (max(map(len, cells)) - 1)
        return raw_pdf((out + text(46, y - 20, after)).encode())
    doc = Document(draw(rows))
    for pick in ("Care for", "big hall", "Water", "what is left"):
        ln = next(ln for ln in doc.page_text(0).lines if pick in ln.text)
        for what, meant in (("add_row", [*rows, rows[2]]), ("remove_row", rows[:2])):
            doc.arrange(what, 0, line=(doc._place(0, ln.index), ln.text))
            clean(doc)
            assert not (where := differs(doc.output(), draw(meant))), (what, pick, where)
            doc.undo()


@pytest.mark.parametrize("ends", [True, False], ids=["a line at the end", "none"])
@pytest.mark.parametrize("columns", [1, 2])
@pytest.mark.parametrize("after", ["The next list will come in spring", "All prices are without tax"])
def test_colours_that_take_turns_end_with_the_table(ends, columns, after):
    """The last row is coloured, and the words below it stand where one more row would."""
    def draw(words):
        out = line(40, TOP, 240, TOP) * ends
        for k, w in enumerate(words):
            y = TOP - 20 * k
            out += box(40, y - 20, 240, y, ".9 g") * (k % 2) + text(46, y - 13, w) + text(166, y - 13, "x") * (columns - 1)
        y = TOP - 20 * len(words)
        return raw_pdf((out + line(40, y, 240, y) * ends + text(40, y - 16, after) + text(40, y - 30, "Thank you.")).encode())
    doc = Document(draw(ENTRIES))
    for k, words in enumerate(ENTRIES):
        ln = next(ln for ln in doc.page_text(0).lines if words in ln.text)
        for what, meant in (("add_row", [*ENTRIES[:k + 1], *ENTRIES[k:]]), ("remove_row", [w for w in ENTRIES if w != words])):
            doc.arrange(what, 0, line=(doc._place(0, ln.index), ln.text))
            clean(doc)
            assert not (where := differs(doc.output(), draw(meant))), (what, words, where)
            doc.undo()


def table_of(rows, rules="", first="", after=(), gap=0, thin=0.5, y=TOP, step=20, at=(46, 150, 206)):
    """Rows of a table. Every other one is grey, the first or the second of them.

    rules: lines "between" the rows, under "each", only at the "end", or none.
    first: what is grey, "odd" or "even" rows, or nothing.
    after: [(x, words, font)] of what stands below the table, gap further away than one more row would.
    """
    out = "".join(box(40, y - step * k - step, 240, y - step * k, ".9 g") * (first == ("odd", "even")[k % 2]) for k in range(len(rows)))
    for k, row in enumerate(rows):
        out += line(40, y - step, 240, y - step, thin) * (rules == "each" or rules == "between" and k < len(rows) - 1
                                                         or rules == "end" and k == len(rows) - 1)
        out += "".join(text(x, y - step + 7, w) for x, w in zip(at, row) if w)
        y -= step
    return raw_pdf((out + "".join(text(x, y - gap - step + 7, w, font=f) for x, w, f in after)).encode())


def every_row_changed(draw, rows, all_words=False):
    """Add and delete each row, picked at each of its cells, and compare with what is meant."""
    doc = Document(draw(rows))
    for k, row in enumerate(rows):
        for words in filter(None, row if all_words else row[:1]):
            ln = next(ln for ln in doc.page_text(0).lines if words in ln.text)
            for what, meant in (("add_row", [*rows[:k + 1], *rows[k:]]), ("remove_row", [r for r in rows if r is not row])):
                doc.arrange(what, 0, line=(doc._place(0, ln.index), ln.text))
                clean(doc)
                assert not (where := differs(doc.output(), draw(meant))), (what, words, where)
                doc.undo()


THREE = [["Weekly review", "Berlin", "12"], ["Garden work", "Online", "34"], ["Paper and ink", "Room 12", "56"]]


@pytest.mark.parametrize("rules", ["between", "each"])
@pytest.mark.parametrize("after, gap", [
    ([(46, "All prices are without tax.", 1)], 10), ([(40, "Questions are welcome.", 1)], 4), ([], 0),
    ([(46, "Total", 1), (206, "99", 1)], 8), ([(46, "Total", 2), (206, "99", 2)], 0)],
    ids=["words", "words close to it", "nothing", "a total", "a bold total"])
def test_one_coloured_row_of_three_is_enough_to_take_turns(rules, after, gap):
    """Words or a total below the table are no rows, so they do not count as rows without a colour."""
    every_row_changed(lambda rows: table_of(rows, rules, "even", after, gap), THREE)


@pytest.mark.parametrize("over", ["nothing", "a title", "words at the first column"])
@pytest.mark.parametrize("wrapped", [0, 1, 2], ids=["", "the first row", "the second row"])
def test_the_first_row_brings_the_line_under_it(over, wrapped):
    """Only lines between the rows, and no heading: the line under the first row separates it from the next one."""
    rows = [["Weekly review", "Berlin", "12"], ["Garden work", "Online", "34"], ["Paper and ink", "Room 12", "56"], ["Lamp", "Berlin", "78"]]
    if wrapped:
        rows[wrapped - 1][0] = "Care for the plants in / the big hall"

    def draw(rows):
        y, out = TOP, {"nothing": "", "a title": text(40, TOP + 30, "Overview", font=2),
                       "words at the first column": text(46, TOP + 18, "This is what we have agreed on so far.")}[over]
        for k, row in enumerate(rows):
            out += line(40, y, 240, y) * (k > 0)
            for x, words in zip((46, 166, 206), row):
                for n, part in enumerate(words.split(" / ")):
                    out += text(x, y - 13 - 12 * n, part)
            y -= 20 + 12 * row[0].count(" / ")
        return raw_pdf((out + text(40, y - 30, "Thank you for your order.")).encode())
    doc = Document(draw(rows))
    for k, row in enumerate(rows):
        for words in (row[0].split(" / ")[0], row[2]):
            ln = next(ln for ln in doc.page_text(0).lines if words in ln.text)
            for what, meant in (("add_row", [*rows[:k + 1], *rows[k:]]), ("remove_row", [r for r in rows if r is not row])):
                doc.arrange(what, 0, line=(doc._place(0, ln.index), ln.text))
                clean(doc)
                assert not (where := differs(doc.output(), draw(meant))), (what, words, where)
                doc.undo()


SMALL = {      # size of the text, from line to line of it, from a line to the text below and above it, widths of
    # the line under the heading and of the one between the rows, how far away the note is, where it and the second
    # column begin, rows
    "three lines over two": (11, 16.5, 9.92, 4.42, (1.25, 0.75), 12, 46, 206, [
        ["Care for the plants in the big / hall and in the garden behind / it", "50"],
        ["News for the staff and letters / to the members of the club", "57"]]),
    "one line over four": (10, 14, 10.2, 5.2, (1, 0.5), 18, 46, 176, [
        ["Pens and ink", "Berlin"],
        ["Three talks about the plan / for the next year, with / notes for all who could not / come", "Town library"]]),
    "lines of one kind": (8, 9.2, 11.76, 7.76, (1, 1), 12, 40, 176, [
        ["News for the staff and letters to / the members of the club", "995.00"], ["Training for two people", "477.50"]]),
}


def small_table(name, rows):
    size, lead, over, under, widths, gap, at, second, _ = SMALL[name]
    out = text(46, TOP + under, "Item", size, 2) + text(second, TOP + under, "Count", size, 2) + line(40, TOP, 275, TOP, widths[0])
    y = TOP
    for k, (words, count) in enumerate(rows):
        parts = words.split(" / ")
        out += line(40, y, 275, y, widths[1]) * (k > 0) + text(second, y - over, count, size)
        out += "".join(text(46, y - over - lead * n, part, size) for n, part in enumerate(parts))
        y -= over + lead * (len(parts) - 1) + under
    return raw_pdf((out + text(at, y - gap - size, "Please pay within 14 days.", size)).encode())


@pytest.mark.parametrize("name", SMALL)
def test_a_note_close_below_a_table_of_two_rows_is_no_third_row(name):
    """A heading with a line under it, two rows with a line between them, and a note that is nearer than the upper
    row is high. The text under the line between the rows is a row all the same: it stands as the one above it does."""
    rows = SMALL[name][-1]
    doc = Document(small_table(name, rows))
    for k, row in enumerate(rows):
        for words in (row[0].split(" / ")[0], row[1]):
            ln = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == words)
            for what, meant in (("add_row", [*rows[:k + 1], *rows[k:]]), ("remove_row", [r for r in rows if r is not row])):
                doc.arrange(what, 0, line=(doc._place(0, ln.index), ln.text))
                clean(doc)
                assert not (where := differs(doc.output(), small_table(name, meant))), (what, words, where)
                doc.undo()


@pytest.mark.parametrize("first, last", [(True, False), (True, True), (False, True)])
def test_the_last_rows_of_a_long_table_are_far_below_its_lines(first, last):
    """Such a table has two lines around its heading, and only one more after its last row."""
    rows = [[f"Entry {k + 1}", "Berlin"] for k in range(24)]

    def draw(rows):
        out = line(40, 780, 240, 780) * first + text(46, 766, "Item", font=2) + text(166, 766, "Place", font=2) + line(40, 760, 240, 760)
        for k, row in enumerate(rows):
            out += "".join(text(x, 746 - 20 * k, w) for x, w in zip((46, 166), row))
        y = 760 - 20 * len(rows)
        return raw_pdf((out + line(40, y, 240, y) * last + text(46, y - 30, "Thank you.")).encode()).replace(
            b"/MediaBox[0 0 400 300]", b"/MediaBox[0 0 400 800]")
    doc = Document(draw(rows))
    for k in (0, 12, 13, 14, 22, 23):
        ln = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == rows[k][0])
        for what, meant in (("add_row", [*rows[:k + 1], *rows[k:]]), ("remove_row", [r for r in rows if r is not rows[k]])):
            doc.arrange(what, 0, line=(doc._place(0, ln.index), ln.text))
            clean(doc)
            assert not (where := differs(doc.output(), draw(meant))), (what, k, where)
            doc.undo()


@pytest.mark.parametrize("first", ["odd", "even"])
@pytest.mark.parametrize("count", [4, 5])
@pytest.mark.parametrize("words, gap", [(46, 3), (40, 0), (46, 12)])
def test_words_below_a_table_with_a_line_under_each_row_get_no_colour(first, count, words, gap):
    rows = [*THREE, ["Setup", "Berlin", "78"], ["Lamp", "Main hall", "9"]][:count]
    every_row_changed(lambda rows: table_of(
        rows, "each", first, [(words, "Thank you for your order.", 1)], gap), rows)


@pytest.mark.parametrize("rules", ["", "end"])
@pytest.mark.parametrize("bold", [1, 2])
def test_a_total_below_a_table_gets_no_colour(rules, bold):
    """It has the same columns as the rows, but some space above it."""
    rows = [*THREE, ["Setup", "Berlin", "78"]]
    every_row_changed(lambda rows: table_of(rows, rules, "even", [(46, "Total", bold), (206, "2310", bold)], 9), rows)


@pytest.mark.parametrize("gap", [8, 12, 30])
@pytest.mark.parametrize("size", [9, 11])
@pytest.mark.parametrize("colours", ["", "even", "odd"])
def test_the_line_at_the_end_is_not_copied_if_another_table_follows(gap, size, colours):
    """The heading of the next table stands as high above its line as the last row does above its own."""
    def draw(rows):
        y = TOP - 20 * len(rows) - gap
        out = "".join(box(40, TOP - 20 * k - 20, 240, TOP - 20 * k, ".9 g") * (colours == ("odd", "even")[k % 2]) for k in range(len(rows)))
        out += "".join(text(x, TOP - 20 * k - 14, w, size) for k, row in enumerate(rows) for x, w in zip((46, 150, 206), row))
        out += line(40, TOP, 240, TOP) + line(40, TOP - 20 * len(rows), 240, TOP - 20 * len(rows))
        for k, (name, phone) in enumerate((("Name", "Phone"), ("Office", "555 0100"), ("Shop", "555 0133"))):
            out += text(46, y - 20 * k - 14, name, size, 1 + (not k)) + text(150, y - 20 * k - 14, phone, size, 1 + (not k)) \
                + line(40, y - 20 * k - 20, 200, y - 20 * k - 20)
        return raw_pdf(out.encode())
    every_row_changed(draw, [*THREE, ["Lamp", "Main hall", "9"]])


@pytest.mark.parametrize("ends", [True, False])
def test_cells_that_stand_close_together_are_still_columns(ends):
    """Between a number at the right of its cell and the words in the next one is not more than a space or two."""
    rows = [["Weekly review", "998.00", "Main hall"], ["Garden work", "71.95", "Second floor"],
            ["Setup", "346.00", "Online"], ["Paper", "1050.00", "Berlin"]]

    def draw(rows):
        out = ""
        for k, (a, b, c) in enumerate(rows):
            y = TOP - 20 * k
            out += text(46, y - 14, a) + text(160 - stringWidth(b, "Helvetica", 11), y - 14, b) + text(168, y - 14, c)
            out += line(40, y - 20, 240, y - 20) * (ends or k < len(rows) - 1)
        return raw_pdf((out + text(46, TOP - 20 * len(rows) - 26, "Thank you for your order.")).encode())
    every_row_changed(draw, rows)


@pytest.mark.parametrize("step", [13, 16])
def test_a_cell_of_three_lines_can_stand_beside_one_in_the_middle(step):
    rows = ["Planning|Weekly talks", "Writing|News for the staff",
            "Care for the plants in the big hall and in all gardens|Once a day"]

    def draw(some):
        out, y = "", TOP
        for k, w in enumerate(some):
            cells = [wrapped(c, 104) for c in w.split("|")]
            most = max(map(len, cells))
            out += line(40, y, 290, y) * (k > 0) + "".join(
                text(x, y - 13 - step * (n + (most - len(c)) / 2), part)
                for x, c in zip((46, 164), cells) for n, part in enumerate(c))
            y -= 20 + step * (most - 1)
        return raw_pdf((out + text(46, y - 20, "Words below")).encode())
    doc = Document(draw(rows))
    for pick in ("Care for", "the big", "gardens", "Once"):
        ln = next(ln for ln in doc.page_text(0).lines if pick in ln.text)
        for what, meant in (("add_row", [*rows, rows[2]]), ("remove_row", rows[:2])):
            doc.arrange(what, 0, line=(doc._place(0, ln.index), ln.text))
            clean(doc)
            assert not (where := differs(doc.output(), draw(meant))), (what, pick, where)
            doc.undo()


@pytest.mark.parametrize("columns", [((46, "Name"), (166, "Value")), ((46, "Town"), (110, "Street"), (180, "Number"))])
@pytest.mark.parametrize("bold", [True, False])
@pytest.mark.parametrize("heading", ["Next table", ""])
def test_the_last_row_of_a_table_ends_before_the_next_one(columns, bold, heading):
    """Both tables are as wide as the page allows, and have lines between their rows only."""
    def draw(words, font=1 + bold):
        y = TOP - 20 * len(words)
        out = "".join(text(46, TOP - 13 - 20 * k, w) + text(166, TOP - 13 - 20 * k, "x")
                      + line(40, TOP - 20 * k, 240, TOP - 20 * k) * (k > 0) for k, w in enumerate(words))
        out += text(40, y - 25, heading, 13 if bold else 11, font) if heading else ""
        for k in range(3):
            out += "".join(text(x, y - 50 - 20 * k, w if k == 0 else f"{w[:2]}{k}", font=font if k == 0 else 1)
                           for x, w in columns) + line(40, y - 57 - 20 * k, 240, y - 57 - 20 * k) * (k < 2)
        return raw_pdf(out.encode())
    words = ["Alpha", "Beta", "Gamma"]
    doc = Document(draw(words))
    place = next((doc._place(0, ln.index), ln.text) for ln in doc.page_text(0).lines if "Gamma" in ln.text)
    for what, meant in (("add_row", [*words, "Gamma"]), ("remove_row", words[:-1])):
        doc.arrange(what, 0, line=place)
        clean(doc)
        assert not (where := differs(doc.output(), draw(meant))), (what, where)
        doc.undo()


TABLE = [("Red", "12"), ("Blue", "7"), ("Green", "31")]
GRID = "".join(line(x, TOP, x, TOP - 60) for x in (40, 160, 240))
UNDER_A_LINE = {       # a page, and the text on it that is no last row of a table
    "rows under a plain heading": (line(40, TOP, 240, TOP) + lined([("Name", "Value")], first=False, step=17) + "".join(
        text(46, TOP - 30 - 12 * k, a) + text(166, TOP - 30 - 12 * k, b) for k, (a, b) in enumerate(TABLE))
        + line(40, TOP - 60, 240, TOP - 60), "Blue"),
    "rows far apart under a heading": (line(40, TOP, 240, TOP) + lined([("Name", "Value")], first=False, step=17) + "".join(
        text(46, TOP - 30 - 30 * k, a) + text(166, TOP - 30 - 30 * k, b) for k, (a, b) in enumerate(TABLE)), "Red"),
    "the sums of a bill": (lined(TABLE) + "".join(text(46, TOP - 73 - 13 * k, a) + text(166, TOP - 73 - 13 * k, b)
                                                  for k, (a, b) in enumerate((("Sum", "50"), ("Tax", "10"), ("To pay", "60")))), "Tax"),
    "a mean under cells": (lined(TABLE) + GRID + text(46, TOP - 73, "Mean") + text(166, TOP - 73, "17"), "Mean"),
    "a note under a table": (lined(TABLE) + text(46, TOP - 73, "Our own counts"), "Our own"),
    "a sentence between tables": (lined(TABLE) + text(46, TOP - 73, "The next year") + lined(TABLE, TOP - 92), "The next"),
    "parts with a line between": ("".join(
        line(40, TOP - 60 * k, 240, TOP - 60 * k) * (k > 0) + text(46, TOP - 15 - 60 * k, w, font=2)
        + text(46, TOP - 32 - 60 * k, "They open at nine") + text(46, TOP - 45 - 60 * k, "and close at five")
        for k, w in enumerate(("Opening", "Tickets", "Parking"))), "Parking"),
    "headings with a line under them": ("".join(
        text(46, TOP - 13 - 46 * k, w, font=2) + line(40, TOP - 17 - 46 * k, 240, TOP - 17 - 46 * k)
        + text(46, TOP - 31 - 46 * k, some) for k, (w, some) in enumerate((
            ("Summary", "Ten years of work"), ("Languages", "Three of them"), ("Hobbies", "Old maps")))), "Old maps"),
    "lines to write on": ("".join(text(46, TOP - 13 - 36 * k, w) + line(40, TOP - 33 - 36 * k, 240, TOP - 33 - 36 * k)
                                  for k, w in enumerate(("Name", "Town", "Born on"))) + text(46, TOP - 121, "In capitals"), "In capitals"),
    "a paragraph right below rows close together": (lined(TABLE, step=14, first=False, last=False) + text(46, TOP - 55, "Some words about it")
                                                    + text(46, TOP - 69, "that go on here"), "Some words"),
    "a sum right below rows close together": (lined(TABLE, step=14, first=False, last=False) + text(46, TOP - 55, "Sum")
                                              + text(166, TOP - 55, "50"), "Sum"),
    "a list": ("".join(text(40, TOP - 13 - 20 * k, w) + line(40, TOP - 20 - 20 * k, 240, TOP - 20 - 20 * k)
                       for k, w in enumerate(ENTRIES)) + text(40, TOP - 93, "Some words about it")
               + text(40, TOP - 107, "that go on here"), "Some words"),
}


@pytest.mark.parametrize("words", ["Two", "x2", "Three"])
@pytest.mark.parametrize("lower", [9, 27])
def test_a_coloured_strip_that_fits_no_row_does_not_stop_a_row_from_coming_or_going(words, lower):
    """A narrow coloured strip between two cells begins at the upper edge of a row and ends somewhere in the rows
    below it, as the border of a cell that is drawn as a filled box does. It is the background of no row."""
    rows = [("One", "x1"), ("Two", "x2"), ("Three", "x3"), ("Four", "x4")]
    plain = "".join(text(46, TOP - 13 - 20 * k, a) + text(166, TOP - 13 - 20 * k, b) for k, (a, b) in enumerate(rows))
    doc = Document(raw_pdf(plain.encode()))
    row = finder.find(Work(doc, 0), line=next(ln for ln in doc.page_text(0).lines if ln.text.strip() == "Two"))
    strip = box(100, row.bottom - lower, 105, row.top + 0.5, "0.55 0.7 0.89 rg")
    doc = Document(raw_pdf((strip + plain).encode()))
    pick = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == words)
    for what in ("add_row", "remove_row"):
        try:
            doc.arrange(what, 0, line=(doc._place(0, pick.index), pick.text))
        except EditError as exc:
            assert str(exc)
            continue
        doc.undo()


@pytest.mark.parametrize("below", [13, 15, 17])
def test_a_small_caption_right_below_a_table_is_no_part_of_its_last_row(below):
    """The table has lines between its rows and none under the last one. Its caption, in smaller letters, is closer
    to the last row than the rows are to each other. The last row still comes and goes with the line above it."""
    rows = [("One", "x1"), ("Two", "x2"), ("Three", "x3")]

    def draw(some):
        return raw_pdf((lined(some, first=False, last=False) + text(40, TOP - 13 - 20 * (len(some) - 1) - below,
                                                                  "Table 1: some values", size=8)).encode())
    doc = Document(draw(rows))
    pick = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == "Three")
    for what, meant in (("add_row", [*rows, rows[2]]), ("remove_row", rows[:2])):
        doc.arrange(what, 0, line=(doc._place(0, pick.index), pick.text))
        clean(doc)
        assert not (where := differs(doc.output(), draw(meant))), (what, where)
        doc.undo()


@pytest.mark.parametrize("name", UNDER_A_LINE)
def test_not_all_that_stands_under_a_line_is_the_last_row_of_a_table(name):
    """If it comes or goes, the line above it and all other text stay."""
    page, pick = UNDER_A_LINE[name]
    doc = Document(raw_pdf(page.encode()))

    def seen():
        words = Counter(ln.text.strip() for ln in doc.page_text(0).lines)
        return words, sum(p.kind == "line" and p.box[2] - p.box[0] > 12 for p in objects.scene(doc, 0).pieces)
    ln = next(ln for ln in doc.page_text(0).lines if pick in ln.text)
    own = Counter(o.text.strip() for o in doc.page_text(0).lines if abs(o.base - ln.base) < 1)
    place, (words, lines) = (doc._place(0, ln.index), ln.text), seen()
    for what, meant in (("add_row", words + own), ("remove_row", words - own)):
        doc.arrange(what, 0, line=place)
        assert seen() == (meant, lines), what
        doc.undo()


def test_rows_of_two_kinds_in_turn_keep_their_backgrounds():
    """A coloured label over each value is no pattern of colours."""
    def draw(words):
        return "".join(box(40, TOP - 20 * (k + 1), 240, TOP - 20 * k, ".9 g") * (k % 2 == 0) + text(
            46, TOP - 14 - 20 * k, w, font=2 if k % 2 == 0 else 1) for k, w in enumerate(words))
    doc = Document(raw_pdf(draw(["Name", "Anna", "Town", "Oslo"]).encode()))
    line_ = next(ln for ln in doc.page_text(0).lines if "Town" in ln.text)
    doc.arrange("add_row", 0, line=(doc._place(0, line_.index), line_.text))
    seen = look(doc.output())
    shades = [int(seen[2 * (300 - TOP + 20 * k + 4), 400, 0]) for k in range(5)]
    assert [s < 240 for s in shades] == [True, False, True, True, False]


def test_text_from_top_to_bottom_is_not_left_behind():
    data = raw_pdf(("".join(text(40, 260 - 18 * k, w) for k, w in enumerate(ENTRIES))
                    + "BT /F2 12 Tf 60 150 Td <00240025> Tj ET").encode())
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.pages[0].Resources.Font.F2 = pdf.make_indirect(Dictionary(
            Type=Name.Font, Subtype=Name.Type0, BaseFont=Name.AB, Encoding=Name("/Identity-V"),
            DescendantFonts=Array([Dictionary(
                Type=Name.Font, Subtype=Name.CIDFontType2, BaseFont=Name.AB, DW=600,
                CIDSystemInfo=Dictionary(Registry=b"Adobe", Ordering=b"Identity", Supplement=0))])))
        buf = io.BytesIO()
        pdf.save(buf)
    doc = Document(buf.getvalue())
    line_ = next(ln for ln in doc.page_text(0).lines if "Second" in ln.text)
    with pytest.raises(EditError, match="from top to bottom"):
        doc.arrange("add_row", 0, line=(doc._place(0, line_.index), line_.text))
    assert doc.output() == doc.base
