"""Selecting things by hand: what is under the pointer is meant, and nothing is lost or done twice."""
import io
import re

import pikepdf
import pytest
from conftest import pictured, raw_pdf, standard, table
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog
from test_ui import app, wait, win  # noqa: F401 - fixtures
from test_ui_objects import ALT, BOXES, CTRL, KEY, NO, SHIFT, near, page  # noqa: F401 - fixtures

from samesamepdf.document import Document
from samesamepdf.objects import scene
from samesamepdf.ui import arranging

LEFT = Qt.MouseButton.LeftButton


def texts(page):  # noqa: F811
    return [ln.text for ln in page.doc.page_text(0).lines]


def turned(content: bytes, rotate: int) -> bytes:
    with pikepdf.open(io.BytesIO(raw_pdf(content))) as pdf:
        pdf.pages[0].obj.Rotate = rotate
        out = io.BytesIO()
        pdf.save(out)
    return out.getvalue()


def size(box):
    return box[2] - box[0], box[3] - box[1]


# -- moving is not resizing

def test_a_click_on_a_handle_does_not_hold_it(page):  # noqa: F811
    page.open(BOXES)
    box = page.items("box")[0]
    page.click(page.at(box.box))
    page.click(page.at(box.box, 1, 1))
    a = page.at(box.box)
    page.drag(a, a + QPointF(60, 45), ALT)
    now = page.items("box")[0].box
    assert near(size(now), size(box.box)) and now[0] > box.box[0] + 5
    assert page.doc.steps[-1].label.startswith("Move")


def test_a_line_that_was_clicked_twice_near_its_end_is_moved(page):  # noqa: F811
    page.open(BOXES)
    ln = page.items("line")[0]
    end = page.at(ln.box, 0.02)
    page.click(end)
    page.click(end)
    a = page.at(ln.box)
    page.drag(a, a + QPointF(0, 40), ALT)
    now = page.items("line")[0].box
    assert near((now[0], now[2]), (ln.box[0], ln.box[2])) and now[1] < ln.box[1] - 5


def test_a_right_click_beside_a_corner_does_not_hold_it(page):  # noqa: F811
    page.open(BOXES)
    box = page.items("box")[0]
    page.click(page.at(box.box))
    r = page.picker.area()
    for m in page.menu(QPointF(r.right() + 6, r.bottom() + 6))[1]:
        m.close()
    a = page.at(box.box)
    if page.names != ["box"]:
        page.click(a)
    page.drag(a, a + QPointF(50, 0), ALT)
    assert near(size(page.items("box")[0].box), size(box.box))


@pytest.mark.parametrize("wide", [9, 14, 24])
def test_a_small_box_is_moved_by_its_middle(page, wide):  # noqa: F811
    page.open(raw_pdf(b"0.5 w 50 200 %d %d re S BT /F1 10 Tf 90 201 Td (Yes) Tj ET" % (wide, wide)))
    box = page.items("box")[0]
    page.click(page.at(box.box, 0, 0.5))
    a = page.at(box.box)
    page.drag(a, a + QPointF(50, 0), ALT)
    now = page.items("box")[0].box
    assert near(size(now), size(box.box)) and now[0] > box.box[0] + 5
    corner = page.at(now, 1, 1)             # its corner still makes it larger
    page.drag(corner, corner + QPointF(40, 40), ALT)
    assert size(page.items("box")[0].box)[0] > wide + 5


def test_shift_from_the_start_of_a_drag_keeps_it_straight(page):  # noqa: F811
    page.open(BOXES)
    ln = page.items("line")[0]
    a = page.at(ln.box)
    page.click(a)
    page.send(QEvent.Type.MouseButtonPress, a, LEFT, SHIFT)
    for k in (0.4, 1.0):
        page.send(QEvent.Type.MouseMove, a + QPointF(3, 40) * k, LEFT, SHIFT)
    page.send(QEvent.Type.MouseButtonRelease, a + QPointF(3, 40), Qt.MouseButton.NoButton, SHIFT)
    now = page.items("line")[0].box
    assert page.names == ["line"] and now[1] < ln.box[1] - 5 and near(now[::2], ln.box[::2], 0.05)
    page.click(page.at(now), SHIFT)         # a click with Shift alone still takes it out
    assert page.names == []


# -- a move that arrow keys have shown

def nudged(page):  # noqa: F811
    page.open(BOXES)
    ln = page.items("line")[0]
    page.click(page.at(ln.box))
    page.key(KEY.Key_Down, SHIFT)
    return ln.box[1] - 10


def test_saving_right_after_the_arrow_keys_saves_the_move(page):  # noqa: F811
    y = nudged(page)
    assert page.win.save()
    saved = Document.open(page.doc.path)
    assert next(i for i in scene(saved, 0).items if i.kind == "line").box[1] == pytest.approx(y, abs=0.1)
    QTest.qWait(700)
    assert not page.doc.modified


def test_undo_right_after_the_arrow_keys_undoes_only_them(page):  # noqa: F811
    page.open(BOXES)
    page.click(page.at(page.items("box")[1].box))
    page.key(KEY.Key_Delete)
    ln = page.items("line")[0]
    page.click(page.at(ln.box))
    page.key(KEY.Key_Down, SHIFT)
    page.win.undo()
    QTest.qWait(700)
    assert near(page.items("line")[0].box, ln.box) and len(page.items("box")) == 1
    assert len(page.doc.undo_stack) == 1


def test_closing_right_after_the_arrow_keys_asks(page, monkeypatch):  # noqa: F811
    nudged(page)
    asked = []
    monkeypatch.setattr(page.win, "_ask", lambda *a, **k: asked.append(a) or -1)
    assert not page.win._may_leave() and len(asked) == 1 and page.doc.modified


def test_escape_right_after_the_arrow_keys_keeps_the_move(page):  # noqa: F811
    y = nudged(page)
    page.key(KEY.Key_Escape)
    assert page.names == [] and page.items("line")[0].box[1] == pytest.approx(y, abs=0.1)


# -- what is meant is what is under the pointer

def test_a_right_click_on_text_puts_the_line_down(page):  # noqa: F811
    page.open(table())
    top = max(page.items("line"), key=lambda i: i.box[1])
    page.click(page.at(top.box))
    count = len(page.items("line"))
    names, open_menus = page.menu(page.at(page.text("Pens").bbox))
    for m in open_menus:
        m.close()
    assert page.names == [] and not page.e.things_bar.isVisible() and page.e.field.text() == "Pens"
    page.e.field.selectAll()
    QTest.keyClicks(page.e.field, "Ink")
    page.key(KEY.Key_D, CTRL)
    assert texts(page).count("Ink") == 2 and "Pens" not in texts(page)
    assert len(page.items("line")) == count + 1     # the one of the new row


def test_a_right_click_means_the_thing_under_it(page):  # noqa: F811
    page.open(BOXES)
    one, two = page.items("box")
    page.click(page.at(one.box))
    page.click(page.at(page.items("line")[0].box, 0.9), SHIFT)
    assert len(page.names) == 2
    names, open_menus = page.menu(page.at(two.box))
    names["Delete"].trigger()
    for m in open_menus:
        m.close()
    assert [i.box for i in page.items("box")] == [one.box] and len(page.items("line")) == 1


def test_a_right_click_on_one_of_several_means_them_all(page):  # noqa: F811
    page.open(BOXES)
    one, two = page.items("box")
    page.click(page.at(one.box))
    page.click(page.at(two.box), SHIFT)
    names, open_menus = page.menu(page.at(one.box))
    names["Delete"].trigger()
    for m in open_menus:
        m.close()
    assert not page.items("box") and len(page.items("line")) == 1


def test_an_underline_belongs_to_its_words_on_a_turned_page_too(page):  # noqa: F811
    def at(x, y):
        return 300 - y, x
    line = b"0.6 w %.1f %.1f m %.1f %.1f l S\n" % (*at(50, 98.4), *at(104, 98.4))
    page.open(turned(b"BT /F1 12 Tf 0 1 -1 0 %.1f %.1f Tm (Some text) Tj ET\n" % at(50, 100) + line, 90))
    page.click(page.at(page.items("line")[0].box, 0.3))
    assert page.names == [] and page.e.field.text() == "Some text"


# -- pages

def test_opening_a_file_puts_down_what_was_selected(page):  # noqa: F811
    page.open(BOXES)
    page.click(page.at(page.items("line")[0].box))
    assert page.e.things_bar.isVisible()
    page.open(standard())
    assert page.names == [] and not page.e.things_bar.isVisible()


@pytest.mark.parametrize("where", ["next page", "gap", "far left"])
def test_nothing_is_dragged_off_its_page(page, where):  # noqa: F811
    page.open(pictured(pages=3))
    page.c.set_zoom(0.6)
    page.c.verticalScrollBar().setValue(0)
    QTest.qWait(20)
    old = page.items("picture")[0].box
    a = page.at(old)
    high = page.c.sizes[0][1] * page.c.scale
    b = {"next page": page.c.origin(1) + QPointF(120, 120),
         "gap": QPointF(a.x(), page.c.origin(0).y() + high + 40),
         "far left": QPointF(page.c.origin(0).x() - 150, a.y())}[where]
    page.click(a)
    page.drag(a, b, ALT)
    now = page.items("picture")
    assert len(now) == 1 and len(page.items("picture", 1)) == 1
    x0, y0, x1, y1 = now[0].box
    wide, tall = page.c.sizes[0]
    assert x1 > 5 and y1 > 5 and x0 < wide - 5 and y0 < tall - 5


def test_keys_do_nothing_to_what_is_out_of_view(page):  # noqa: F811
    page.open(pictured(pages=3))
    old = page.items("picture")[0].box
    page.click(page.at(old))
    page.c.go_to(2)
    QTest.qWait(20)
    for key in (KEY.Key_Down, KEY.Key_Delete):
        page.key(key)
        page.picker.settle()
        assert not page.doc.modified
        page.c.go_to(2)
        QTest.qWait(20)
    page.c.go_to(0)
    QTest.qWait(20)
    if not page.names:
        page.click(page.at(old))
    page.key(KEY.Key_Delete)
    assert not page.items("picture")


def test_a_drag_follows_the_pointer_while_the_page_scrolls(page):  # noqa: F811
    page.open(BOXES)
    c = page.c
    c.set_zoom(3.0)
    c.verticalScrollBar().setValue(0)
    QTest.qWait(20)
    a = page.at(page.items("box")[0].box)
    page.click(a)
    page.send(QEvent.Type.MouseButtonPress, a, LEFT)
    page.send(QEvent.Type.MouseMove, a + QPointF(0, 20), LEFT, ALT)
    v, was = c.viewport(), c.verticalScrollBar().value()
    QApplication.sendEvent(v, QWheelEvent(a, QPointF(v.mapToGlobal(a)), QPoint(0, -120), QPoint(0, -120), LEFT, NO,
                                          Qt.ScrollPhase.NoScrollPhase, False))
    assert c.verticalScrollBar().value() > was
    end = a + QPointF(0, 21)
    page.send(QEvent.Type.MouseMove, end, LEFT, ALT)
    page.send(QEvent.Type.MouseButtonRelease, end, Qt.MouseButton.NoButton, ALT)
    moved = min(page.items("box"), key=lambda i: i.box[0])
    assert abs(page.at(moved.box).y() - end.y()) < 3


# -- the bar, the search and the list

def test_a_click_on_the_bar_is_not_one_on_the_page(page):  # noqa: F811
    rows = b"\n".join(b"BT /F1 10 Tf 40 %d Td (Row number %d of the text on this page) Tj ET" % (y, y)
                      for y in range(20, 280, 14))
    page.open(raw_pdf(rows + b"\n40 285 m 300 285 l S"))
    page.c.set_zoom(2.0)
    page.c.verticalScrollBar().setValue(0)
    QTest.qWait(20)
    page.click(page.at(page.items("line")[0].box))
    bar = page.e.things_bar
    for pos in (bar.name.geometry().center(), QPoint(3, 3)):
        QTest.mouseClick(bar, LEFT, pos=pos)
        assert page.names == ["line"] and page.c.active is None


def test_a_click_on_an_empty_place_puts_down(page):  # noqa: F811
    y = nudged(page)
    page.click(page.at((330, 20, 340, 30)))
    assert page.names == [] and not page.e.things_bar.isVisible()
    assert page.items("line")[0].box[1] == pytest.approx(y, abs=0.1)


TWO = raw_pdf(b"BT /F1 12 Tf 50 100 Td (Some text) Tj ET\nBT /F1 12 Tf 50 60 Td (Other) Tj ET")


@pytest.mark.parametrize("what", ["frame", "row", "move"])
def test_a_cleared_line_does_not_lead_to_its_neighbour(page, what):  # noqa: F811
    page.open(TWO)
    page.click(page.at(page.text("Some").bbox))
    page.e.field.selectAll()
    page.key(KEY.Key_Delete)
    QTest.qWait(60)
    if what == "frame":
        r = page.c.area()
        page.click(QPointF(r.left() - 4, r.center().y()))
    elif what == "row":
        page.key(KEY.Key_D, CTRL)
    else:
        page.e.pick_text()
    assert texts(page).count("Other") == 1 and not any(
        t.text and t.text[1] == "Other" for t in page.picker.things)


def test_a_replaced_text_can_be_edited_from_its_frame(page):  # noqa: F811
    page.open(BOXES)
    page.click(page.at(page.text("Some").bbox))
    page.e.pick_text()
    page.e.focus_find()
    QTest.keyClicks(page.e.find_field, "Some")
    wait(lambda: page.e.at is not None or "1" in page.e.count.text())
    page.e.with_field.setText("Lots of")
    page.e.replace_one()
    QTest.qWait(30)
    assert texts(page) == ["Lots of text"]
    page.c.setFocus()
    page.key(KEY.Key_Return)
    assert page.e.field.text() == "Lots of text"


def test_enter_after_a_search_edits_the_match(page, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: asked.append(a) or ("", ""))
    page.open(pictured(pages=3))
    page.click(page.at(page.items("picture")[0].box))
    page.key(KEY.Key_F, CTRL)
    QTest.keyClicks(page.e.find_field, "Page 2")
    QTest.qWait(400)
    page.key(KEY.Key_Return)
    QTest.qWait(50)
    page.key(KEY.Key_Escape)
    page.key(KEY.Key_Return)
    assert not asked and page.c.active and page.c.active[0] == 1


def test_the_entry_of_a_moved_picture_leads_to_where_it_is(page):  # noqa: F811
    page.open(pictured())
    a = page.at(page.items("picture")[0].box)
    page.click(a)
    page.drag(a, a + QPointF(60, 160), ALT)
    now = page.items("picture")[0].box
    page.e.changes.setCurrentRow(0)
    page.e._go_to_change()
    marked = page.c.flash_box
    assert marked[0] == 0 and near(marked[1], now, 3)


def test_letters_do_not_say_that_nothing_is_selected(page):  # noqa: F811
    page.open(BOXES)
    page.click(page.at(page.items("line")[0].box))
    page.key(KEY.Key_A)
    assert "No line is selected" not in page.win.status.text() and page.names == ["line"]


@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_text_on_turned_pages_stays_selected(page, rotate):  # noqa: F811
    m = {90: b"0 1 -1 0", 180: b"-1 0 0 -1", 270: b"0 -1 1 0"}[rotate]
    page.open(turned(b"BT /F1 12 Tf %s 200 150 Tm (Some text) Tj ET" % m, rotate))
    page.click(page.at(page.text("Some").bbox))
    page.e.pick_text()
    first = page.at(page.text("Some").bbox)
    for _ in range(2):
        page.key(KEY.Key_Down, SHIFT)
        page.picker.settle()
        assert page.names == ["text"] and page.e.things_bar.isVisible()
    now = page.at(page.text("Some").bbox)
    assert now.y() - first.y() == pytest.approx(20 * page.c.scale, abs=1.5) and abs(now.x() - first.x()) < 1.5


def test_the_bar_comes_back_after_cancel(page, monkeypatch):  # noqa: F811
    page.open(BOXES)
    a = page.at(page.items("box")[0].box)
    page.click(a)
    monkeypatch.setattr(arranging, "may_change", lambda *a: False)
    page.drag(a, a + QPointF(40, 40))
    QTest.qWait(20)
    assert page.names == ["box"] and page.e.things_bar.isVisible() and not page.doc.modified


# -- the Check screen

def checked(page):  # noqa: F811
    page.win.show_tab(3)
    wait(lambda: page.win.check.result is not None)
    return page.win.check


def test_check_lists_what_was_moved(page, tmp_path):  # noqa: F811
    page.open(BOXES)
    a = page.at(page.items("line")[0].box)
    page.click(a)
    page.drag(a, a + QPointF(0, 40), ALT)
    ch = checked(page)
    groups = [ch.changes.topLevelItem(i) for i in range(ch.changes.topLevelItemCount())]
    assert [g.text(0) for g in groups if g.childCount()] and "Layout" in " ".join(g.text(0) for g in groups)
    ch.write_report(str(tmp_path / "r.html"))
    said = re.sub(r"<[^>]+>+", " ", (tmp_path / "r.html").read_text(encoding="utf8"))
    assert "Move line" in said or "Line" in said


def test_check_lists_text_and_things_together(page):  # noqa: F811
    page.open(pictured())
    a = page.at(page.items("picture")[0].box)
    page.click(a)
    page.drag(a, a + QPointF(20, 60), ALT)
    ln = page.text("Page 1")
    page.doc.edit_text(0, ln.index, "Page one")
    page.e.reload()
    page.win._changed()
    ch = checked(page)
    groups = {ch.changes.topLevelItem(i).text(0): ch.changes.topLevelItem(i).childCount()
              for i in range(ch.changes.topLevelItemCount())}
    assert len(groups) >= 2 and all(groups.values()), groups


def test_the_page_stays_where_it_is_when_a_row_is_added(page):  # noqa: F811
    page.open(table())
    page.c.set_zoom(3.0)
    bar, line = page.c.horizontalScrollBar(), page.text("Pens")
    bar.setValue(bar.value() + int(page.at(line.bbox, 0).x()) - 14)      # near the edge, all in view
    was = bar.value()
    page.click(page.at(line.bbox))
    page.key(KEY.Key_D, CTRL)
    assert texts(page).count("Pens") == 2 and page.e.field.selectedText() == "Pens" and bar.value() == was
    page.key(KEY.Key_Escape)
    bar.setValue(was + 60)                  # part of it is out of view now
    page.e.select(0, page.text("Pens").index, 0, 4)
    assert bar.value() < was


def test_very_many_things_are_moved_together(page):  # noqa: F811
    from test_many_things import crowded
    page.open(crowded())
    page.key(KEY.Key_A, CTRL)
    p = page.picker
    assert len(p.things) == 750
    page.win.grab()                 # shown as one frame, not as 750
    first = {t.key for t in p.things if t.key}
    page.key(KEY.Key_Right, SHIFT)
    p.settle()
    assert len(p.things) == 750 and len(page.doc.undo_stack) == 1
    page.win.undo()
    assert len(p.things) == 750 and {t.key for t in p.things if t.key} == first
