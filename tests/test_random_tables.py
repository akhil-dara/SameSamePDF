"""Tables of all kinds, made at random. Each row is added and deleted, and the page compared with one drawn that way."""
import random
from collections import Counter

import numpy as np
import pytest
from conftest import raw_pdf
from reportlab.pdfbase.pdfmetrics import stringWidth
from test_objects import clean

from samesamepdf import render
from samesamepdf import rows as finder
from samesamepdf.arrange import Work
from samesamepdf.document import Document

NAMES = ["Consulting in October", "Travel", "Repair of the pump", "Paper", "Pens and ink", "Hosting for one year",
         "Training for two people", "Setup", "Weekly review", "Garden work", "Delivery to the second floor", "Lamp",
         "Chairs, set of four", "Support", "Cleaning of all windows"]
LONG = ["Repair of the pump in the cellar with new seals and a test of the whole line afterwards",
        "Care for the plants in the big hall and in the garden behind it",
        "Three talks about the plan for the next year, with notes for all who could not come",
        "News for the staff and letters to the members of the club"]
PLACES = ["Main hall", "Room 12", "Berlin", "Second floor", "Online", "Town library", "North gate"]
TAIL = ["Please pay within 14 days.", "Thank you for your order.", "All prices are without tax.",
        "Questions are welcome at any time.", "The next list will come in spring."]
FONTS = {1: "Helvetica", 2: "Helvetica-Bold"}
LEFT = 60


def table(number: int) -> dict:
    """How a table looks, and what it says."""
    r = random.Random(number)
    s: dict = {"size": r.choice([8, 9, 10, 10, 11, 11, 12])}
    s["lead"] = round(s["size"] * r.choice([1.15, 1.2, 1.25, 1.4, 1.5]), 2)
    s["padx"], s["pady"] = r.choice([3, 5, 6, 8]), r.choice([2, 3, 4, 6, 9])
    count, columns = r.choice([1, 1, 2, 3, 3, 4, 5, 6]), r.choice([2, 2, 3, 3, 4, 5])
    s["widths"] = [r.choice([130, 160, 200])] + [r.choice([60, 75, 90]) for _ in range(columns - 1)]
    kinds = [r.choice(["number", "money", "place"]) for _ in range(columns - 1)]
    s["align"] = ["l"] + [{"number": r.choice("lrc"), "money": "r", "place": "l"}[k] for k in kinds]
    if len({*s["align"][1:]}) and r.random() < 0.3:
        s["align"] = ["l"] * columns
    s["head"] = r.choice([None, "plain", "bold", "bold", "bold"])
    s["lines"] = r.choice(["none", "head", "head", "book", "all", "all+top", "between", "between", "grid", "frame", "frame+rows"])
    s["ink"], s["width"] = r.choice(["stroke", "stroke", "rect"]), r.choice([0.4, 0.5, 0.75, 1])
    s["thicker"] = r.choice([0, 0, 0.5, 1])         # the line under the heading
    s["colours"] = r.choice(["none", "none", "none", "odd", "even", "head", "same"])
    s["middle"] = r.random() < 0.35
    s["order"] = r.choice(["rows", "layers", "text first"])
    s["rows"], used = [], r.sample(NAMES, 6)
    for k in range(count):
        cells = [r.choice(LONG) if r.random() < 0.3 else used[k]]
        for kind in kinds:
            cells.append("" if r.random() < 0.08 else {
                "number": str(r.randint(1, 90)), "money": f"{r.randint(3, 1900)}.{r.choice(['00', '50', '95'])}",
                "place": r.choice(PLACES)}[kind])
        s["rows"].append(cells)
    s["titles"] = ["Item"] + [{"number": "Count", "money": "Price", "place": "Where"}[k] for k in kinds]
    s["after"] = r.choice(["none", "words", "words", "words", "total", "bold total", "part", "table"])
    s["tail"] = r.sample(TAIL, r.choice([1, 2, 3]))
    s["at"], s["gap"] = r.choice(["cell", "edge"]), r.choice([8, 12, 18, 30])
    s["before"] = r.choice(["none", "title", "words"])
    return s


def wrapped(words, room, size, font):
    out, now = [], ""
    for w in words.split():
        if now and stringWidth(f"{now} {w}", FONTS[font], size) > room:
            out.append(now)
            now = ""
        now = f"{now} {w}".strip()
    return [*out, now] if now else out


def draw(s: dict, rows: list) -> bytes:
    """The page with these rows in the table."""
    size, lead, pad, kind = s["size"], s["lead"], s["pady"], s["lines"]
    xs = [LEFT + sum(s["widths"][:k]) for k in range(len(s["widths"]) + 1)]
    fills, lines, texts, done = [], [], [], []

    def text(x, y, words, font=1, big=size):
        return f"BT 0 g /F{font} {big:g} Tf {x:.3f} {y:.3f} Td ({words}) Tj ET\n"

    def line(y, a=xs[0], b=xs[-1], width=s["width"]):
        if s["ink"] == "rect":
            return f"0.3 g {a:.3f} {y - width / 2:.3f} {b - a:.3f} {width:g} re f\n"
        return f"0.3 G {width:g} w {a:.3f} {y:.3f} m {b:.3f} {y:.3f} l S\n"

    def post(x, a, b):
        if s["ink"] == "rect":
            return f"0.3 g {x - s['width'] / 2:.3f} {a:.3f} {s['width']:g} {b - a:.3f} re f\n"
        return f"0.3 G {s['width']:g} w {x:.3f} {a:.3f} m {x:.3f} {b:.3f} l S\n"

    y, out = 780, ""
    if s["before"] == "title":
        out = text(LEFT, y, "Overview", 2, size + 4)
    elif s["before"] == "words":
        out = text(LEFT, y, "This is what we have agreed on so far.") + text(LEFT, y - lead, "It is valid until the end of the year.")
    if s["before"] != "none":
        y -= 2.2 * lead + 10
    top = y
    if kind in ("book", "all+top", "grid", "frame", "frame+rows"):
        lines.append(line(y))

    def row(cells, font, fill, under=0.0):
        nonlocal y
        parts = [wrapped(c, w - 2 * s["padx"], size, font) for c, w in zip(cells, s["widths"])]
        most = max(1, *map(len, parts))
        high = 2 * pad + 0.94 * size + (most - 1) * lead
        shade = f"{fill} {xs[0]:g} {y - high:.3f} {xs[-1] - xs[0]:g} {high - under:.3f} re f\n" if fill else ""
        words = ""
        for x, w, part, side in zip(xs, s["widths"], parts, s["align"]):
            first = y - pad - 0.72 * size - ((most - len(part)) * lead / 2 if s["middle"] else 0)
            for k, some in enumerate(part):
                wide = stringWidth(some, FONTS[font], size)
                at = {"l": x + s["padx"], "r": x + w - s["padx"] - wide, "c": x + (w - wide) / 2}[side]
                words += text(at, first - k * lead, some, font)
        y -= high
        return shade, words
    if s["head"]:
        shade, words = row(s["titles"], 2 if s["head"] == "bold" else 1, ".85 .9 .95 rg" if s["colours"] == "head" else "")
        fills.append(shade)
        texts.append(words)
        if kind != "none":
            lines.append(line(y, width=s["width"] + s["thicker"]))
    for k, cells in enumerate(rows):
        grey = {"odd": k % 2 == 0, "even": k % 2 == 1, "same": True}.get(s["colours"])
        # Drawn row by row, a background does not cover half of the line above it.
        under = s["width"] / 2 if s["order"] == "rows" and k and kind in ("all", "between") else 0.0
        shade, words = row(cells, 1, ".93 g" if grey else "", under)
        last = k == len(rows) - 1
        rule = line(y) if kind in ("all", "all+top", "grid", "frame+rows") or kind in ("book", "frame") and last \
            or kind == "between" and not last else ""
        fills.append(shade)
        texts.append(words)
        lines.append(rule)
        done.append(shade + words + rule)
    lines += [post(x, y, top) for x in (xs if kind == "grid" else (xs[0], xs[-1]) if kind in ("frame", "frame+rows") else ())]
    if s["order"] == "rows" and not s["head"] and kind not in ("grid", "frame", "frame+rows", "book", "all+top"):
        out += "".join(done)
    else:
        out += "".join(fills + (texts + lines if s["order"] == "text first" else lines + texts))
    return raw_pdf((out + below(s, xs, y - s["gap"], text, line)).encode()).replace(
        b"/MediaBox[0 0 400 300]", b"/MediaBox[0 0 595 842]")


def below(s, xs, y, text, line) -> str:
    """What stands under the table: some words, the next part, a total, or another table."""
    size, out = s["size"], ""
    if s["after"] in ("words", "part"):
        if s["after"] == "part":
            y -= size + 4
            out += text(LEFT, y, "Terms", 2, size + 3)
        for k, words in enumerate(s["tail"]):
            y -= s["lead"] if k else size
            out += text(LEFT + s["padx"] * (s["at"] == "cell"), y, words)
    elif "total" in s["after"]:
        font = 2 if "bold" in s["after"] else 1
        wide = stringWidth("2310.45", FONTS[font], size)
        out += text(LEFT + s["padx"], y - size, "Total", font) + text(
            xs[-1] - s["padx"] - wide if s["align"][-1] == "r" else xs[-2] + s["padx"], y - size, "2310.45", font)
    elif s["after"] == "table":
        y -= 10
        for k, (a, b) in enumerate((("Name", "Phone"), ("Office", "555 0100"), ("Shop", "555 0133"))):
            y -= size + 2 * s["pady"]
            out += text(LEFT + s["padx"], y, a, 1 + (not k)) + text(LEFT + 200, y, b, 1 + (not k))
            out += line(y - s["pady"] - 1, LEFT, LEFT + 300) if s["lines"] != "none" else ""
    return out


def look(data):
    return render.image(render.open_pdf(data)[0], 1.5).astype(int)


def enlarged(data, rows):
    """The part of the page that some rows of look() show, four times as large."""
    return render.strip(render.open_pdf(data)[0], 6, 4 * (min(rows) - 2), 4 * (max(rows) + 3))[1].astype(int)


def differs(data, want) -> str:
    """What is different on a page: its words, where they are, or how it looks."""
    a, b = (sorted((ln.text.strip(), round(ln.base, 1)) for ln in Document(d).page_text(0).lines) for d in (data, want))
    words = [Counter(w for some, _ in page for w in some.split()) for page in (a, b)]
    if words[0] != words[1]:
        return f"{dict(words[0] - words[1])} too much, {dict(words[1] - words[0])} missing"
    if off := [(p, q) for p, q in zip(sorted(y for _, y in a), sorted(y for _, y in b)) if abs(p - q) > 0.6]:
        return f"text at {off[:3]}"
    gap = abs(look(data) - look(want)).max(axis=2)
    for least, most in ((60, 40), (10, 300)):
        if (other := np.argwhere(gap > least)).shape[0] >= most:
            # Where a thin line and a background share a pixel, no difference is left if it is enlarged.
            far = abs(enlarged(data, other[:, 0]) - enlarged(want, other[:, 0])).max(axis=2) > least
            if (far[:-1, :-1] & far[1:, :-1] & far[:-1, 1:] & far[1:, 1:]).any():
                return f"{len(other)} pixels from {other[0].tolist()}"
    return ""


# The first ones cover all settings, and each of the others once had a row torn or a line or colour lost.
# Not among them: 156, 215 and 252, and the last row of 83. A row with text in one cell only that wraps to several
# lines, and a table of two or three rows whose cells stand in the middle of their rows, show too little to tell
# their rows from a paragraph with a note beside it. There the row of a line of text is that line.
@pytest.mark.parametrize("number", [
    2, 5, 9, 17, 31, 20, 47, 80, 100, 110, 136, 143, 155, 164, 165, 174, 193, 195, 206, 228, 237, 238, 240, 248, 251,
    264, 268, 293, 304, 314, 324, 367, 376, 432, 527, 561, 566, 609, 643, 783, 866, 923, 3120, 3196])
@pytest.mark.usefixtures("guessing")
def test_each_row_of_a_table_can_be_added_and_deleted(number):
    s, r = table(number), random.Random(number + 1)
    rows, doc = s["rows"], Document(draw(s, s["rows"]))
    for k in range(len(rows)):
        known = {(ln.text.strip(), round(ln.x0), round(ln.base)) for ln in Document(draw(s, rows[:k])).page_text(0).lines}
        own = {w for c in rows[k] for w in c.split()}
        mine = [ln for ln in doc.page_text(0).lines if ln.text.strip() and set(ln.text.split()) <= own
                and (ln.text.strip(), round(ln.x0), round(ln.base)) not in known]
        first = max(ln.base for ln in mine)
        for what, meant in (("add_row", [*rows[:k + 1], *rows[k:]]), ("remove_row", [*rows[:k], *rows[k + 1:]])):
            if not meant and s["lines"] not in ("none", "head"):
                continue            # a table without rows can keep a line or not
            pick = r.choice([ln for ln in mine if ln.base > first - 0.6 * s["size"]])
            doc.arrange(what, 0, line=(doc._place(0, pick.index), pick.text))
            clean(doc)
            assert not (where := differs(doc.output(), draw(s, meant))), (what, pick.text, where)
            doc.undo()


def test_a_number_beside_its_text_begins_a_row():
    """The text of the next row and its number can be so close that they are one line of text. They are no words
    that go on from the row above."""
    s = table(83)
    rows, doc = s["rows"], Document(draw(s, s["rows"]))
    pick = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == "74")
    for what, meant in (("add_row", [*rows[:2], *rows[1:]]), ("remove_row", [rows[0], *rows[2:]])):
        doc.arrange(what, 0, line=(doc._place(0, pick.index), pick.text))
        clean(doc)
        assert not (where := differs(doc.output(), draw(s, meant))), (what, where)
        doc.undo()


@pytest.mark.usefixtures("guessing")
@pytest.mark.parametrize("above", [
    [["Paper", ""], ["Garden work", ""]],
    [["Care for the plants in the big hall and in the garden behind it", "Main hall and room 12"]]])
def test_cells_in_the_middle_of_a_row_are_found_whatever_the_rows_above_hold(above):
    """The rows above have an empty cell, or two cells that both wrap, so that no line of text stands at the middle
    of the longer one. Neither says that the cells of the last row do not belong together."""
    s = table(304)
    doc = Document(draw(s, [*s["rows"][:3], *above, s["rows"][-1]]))
    pick = next(ln for ln in doc.page_text(0).lines if ln.text.strip() == "Room 12")
    row = finder.find(Work(doc, 0), line=pick)
    assert len(row.lines) == 5, [ln.text.strip() for ln in row.lines]


STRIPED = [["Support", "21", "Online", "58", "Online"], ["Hosting for one year", "4", "North gate", "40", "Berlin"],
           ["News for the staff and letters to the members of the club", "61", "Second floor", "12", "Berlin"]]


@pytest.mark.usefixtures("either")
@pytest.mark.parametrize("row", [0, 1, 2])
def test_the_colour_of_a_last_row_with_several_lines_covers_all_of_it(row):
    """Lines are drawn between the rows, and every other row is coloured. The last row has no line under it, and two
    of its cells wrap, so that its second line holds text of both. When a row above it comes or goes, it takes the
    other colour, behind all of its lines. It comes and goes with all of its lines itself."""
    rows = STRIPED
    s = table(2302)
    s["after"], s["before"] = "words", "none"
    doc = Document(draw(s, rows))
    pick = next(ln for ln in doc.page_text(0).lines if rows[row][0].startswith(ln.text.strip()) and ln.x0 < 100)
    for what, meant in (("add_row", [*rows[:row + 1], *rows[row:]]), ("remove_row", [*rows[:row], *rows[row + 1:]])):
        doc.arrange(what, 0, line=(doc._place(0, pick.index), pick.text))
        clean(doc)
        assert not (where := differs(doc.output(), draw(s, meant))), (what, where)
        doc.undo()


@pytest.mark.parametrize("number", range(300, 400))
def test_without_guessing_a_row_holds_no_text_of_another_row(number):
    """What the app takes as the row of a line of text is that row or a part of it, and never more."""
    s = table(number)
    doc = Document(draw(s, s["rows"]))
    work = Work(doc, 0)

    def place(ln):
        return ln.text.strip(), round(ln.x0), round(ln.base)
    above: set = {place(ln) for ln in Document(draw(s, [])).page_text(0).lines}
    for k, cells in enumerate(s["rows"]):
        # Where the table ends with this row, the row is what is new and made of its words.
        upto = {place(ln) for ln in Document(draw(s, s["rows"][:k + 1])).page_text(0).lines}
        own = {w for c in cells for w in c.split()}
        mine = {p for p in upto - above if set(p[0].split()) <= own}
        above = upto
        for ln in doc.page_text(0).lines:
            if place(ln) in mine:
                found = finder.find(work, line=ln)
                assert {place(x) for x in found.lines} <= mine, (k, ln.text, [x.text for x in found.lines])
