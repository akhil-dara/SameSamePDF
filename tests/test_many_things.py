"""Very many things on one page: they are found as by looking at each of them, only much faster."""
import random
from types import SimpleNamespace as Some

import pytest
from conftest import raw_pdf

from samesamepdf import arrange, content
from samesamepdf.document import Document
from samesamepdf.objects import Item, Scene, scene


def crowded(lines=600, words=150) -> bytes:
    ops = b"".join(b"%d %d m %d %d l S\n" % (20 + i % 40 * 8, 30 + i // 40 * 9, 26 + i % 40 * 8, 30 + i // 40 * 9)
                   for i in range(lines))
    return raw_pdf(ops + b"BT /F1 5 Tf " + b"".join(
        b"1 0 0 1 %d %d Tm (word %d) Tj " % (30 + i % 6 * 50, 33 + i // 6 * 9, i % 20) for i in range(words)) + b"ET")


def test_a_thing_is_found_by_its_place():
    dice = random.Random(5)

    def box(near=None):
        if near:
            return tuple(v + dice.uniform(-0.45, 0.45) for v in near)
        x, y = (dice.choice((dice.uniform(-40, 60), dice.randrange(-3, 9) + 0.5)) for _ in "xy")
        return x, y, x + dice.choice((0.5, 4, 30)), y + dice.choice((0.5, 3))
    items = [Item(dice.choice(("line", "box")), [], box()) for _ in range(400)]
    items += [Item(i.kind, [], box(i.box)) for i in items[:200]]
    all_of_it = Scene(items)
    for i in items:
        for key in (i.box, box(i.box)):
            assert all_of_it.at(i.kind, key) == [o for o in items if o.kind == i.kind and all(
                abs(a - b) < 0.35 for a, b in zip(o.box, key))]
    assert Scene([Item("box", [], (float("inf"), float("nan"), 1e300, 0))]).at("box", (0, 0, 1, 1)) == []


def test_what_stands_on_text_is_found_by_its_height():
    dice = random.Random(6)
    items = []
    for _ in range(300):
        x, y = dice.uniform(0, 200), dice.uniform(0, 200)
        items.append(Item(dice.choice(("line", "shape", "picture")), [],
                          (x, y, x + dice.uniform(0, 40), y + dice.uniform(0, 12))))
    text = [Some(bbox=(x, y, x + 80, y + 10), main=Some(height=10.0))
            for x, y in ((dice.uniform(0, 160), dice.uniform(0, 190)) for _ in range(60))]
    taken = dice.sample(items, 20)
    plain, known = [], list(taken)
    for ln in text:
        x0, y0, x1, y1 = ln.bbox
        found = [i for i in items if i not in known and i.kind != "picture" and i.box[0] >= x0 - 3.5
                 and i.box[2] <= x1 + 3.5 and i.box[1] >= y0 - 4.5 and i.box[3] <= y1 + 2]
        plain += found
        known += found
    assert arrange.standing(Some(scene=Some(items=items)), text, taken) == plain != []


def test_the_effort_grows_with_the_number_of_things(monkeypatch):
    asked = []
    text = content.Line.text.fget
    monkeypatch.setattr(content.Line, "text", property(lambda self: asked.append(1) or text(self)))
    doc = Document(crowded())
    lines, items = doc.page_text(0).lines, scene(doc, 0).items
    keys = [arrange.key_of(i) for i in items]
    places = [(doc._place(0, ln.index), text(ln)) for ln in lines]
    asked.clear()
    plan = doc.arrange("move", 0, keys=keys, lines=places, dx=2.0, dy=3.0)
    assert len(asked) < 40 * len(lines)
    assert len(plan.chosen) == len(items) == 600 and len(plan.lines) == len(lines) == 150
    now = scene(doc, 0).items
    assert [i.box for i in now] == [pytest.approx(arrange.moved(i.box, (2, 3)), abs=0.02) for i in items]
