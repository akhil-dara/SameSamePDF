"""Lines, boxes, rows and pictures on the page itself, with the mouse and the keys."""
import pytest
from conftest import photo, pictured, raw_pdf, table
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QContextMenuEvent, QDragEnterEvent, QDropEvent, QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox
from test_drawn_letters import scanned
from test_spacing import marked_table
from test_ui import app, wait, win  # noqa: F401 - fixtures

from samesamepdf.document import Document
from samesamepdf.objects import scene
from samesamepdf.ui.widgets import HTML, marked

NO, CTRL = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ControlModifier
SHIFT, ALT = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.AltModifier
KEY = Qt.Key
BOXES = raw_pdf(b"q 0 0 1 rg 50 200 80 40 re f Q\n1 0 0 RG 2 w 40 150 m 300 150 l S\n"
                b"0 0.5 0 rg 220 200 40 40 re f\nBT /F1 12 Tf 50 100 Td (Some text) Tj ET")


@pytest.fixture
def page(win, tmp_path):  # noqa: F811
    """Opens a file and works on its first page as a hand does."""
    class Page:
        def open(self, data):
            win.prefs["units"] = "pt"       # not what this computer is set to
            (tmp_path / "x.pdf").write_bytes(data)
            win.open(str(tmp_path / "x.pdf"))
            QTest.qWait(30)
            return self

        win = property(lambda _: win)
        e = property(lambda _: win.edit)
        c = property(lambda _: win.edit.canvas)
        picker = property(lambda _: win.edit.canvas.picker)
        doc = property(lambda _: win.doc)
        names = property(lambda self: [t.kind for t in self.picker.things])

        def items(self, kind=None, n=0):
            return [i for i in scene(win.doc, n).items if kind in (None, i.kind)]

        def at(self, box, fx=0.5, fy=0.5):
            r = self.picker.rect(box, 0)
            return QPointF(r.left() + fx * r.width(), r.top() + fy * r.height())

        def text(self, text):
            return next(ln for ln in win.doc.page_text(0).lines if text in ln.text)

        def send(self, kind, pos, held, keys=NO):
            v = self.c.viewport()
            button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else \
                Qt.MouseButton.LeftButton
            QApplication.sendEvent(v, QMouseEvent(kind, pos, QPointF(v.mapToGlobal(pos)), button,
                                                  held, keys))

        def drag(self, a, b, keys=NO, before=NO):
            """keys: held while dragging. before: already held when the button goes down."""
            left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
            self.send(QEvent.Type.MouseMove, a, none)
            self.send(QEvent.Type.MouseButtonPress, a, left, before)
            for k in (0.3, 0.7, 1.0):
                self.send(QEvent.Type.MouseMove, a + (b - a) * k, left, keys)
            self.send(QEvent.Type.MouseButtonRelease, b, none, keys)

        def click(self, pos, keys=NO):
            left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
            self.send(QEvent.Type.MouseMove, pos, none)
            self.send(QEvent.Type.MouseButtonPress, pos, left, keys)
            self.send(QEvent.Type.MouseButtonRelease, pos, none, keys)

        def key(self, key, keys=NO):
            QTest.keyClick(QApplication.focusWidget() or self.c, key, keys)

        def menu(self, pos):
            """The names in the menu of a place."""
            v, at = self.c.viewport(), pos.toPoint()
            QApplication.sendEvent(v, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at,
                                                        v.mapToGlobal(at)))
            QTest.qWait(20)
            found = [m for m in win.edit.findChildren(QMenu) if m.isVisible()]
            names = {a.text().split("\t")[0]: a for m in found for a in m.actions() if a.text()}
            return names, found

        def clean(self, said="checked"):
            win.edit.check_now()
            assert said in win.status.text() or said == "checked" and "only" in win.status.text(), win.status.text()

    return Page()


def near(a, b, off=0.6):
    return all(abs(x - y) < off for x, y in zip(a, b))


def test_click_a_line_and_drag_it(page):
    page.open(BOXES)
    ln = page.items("line")[0]
    page.click(page.at(ln.box))
    bar = page.e.things_bar
    assert page.names == ["line"] and bar.isVisible() and "260 pt long" in bar.size_label.text()
    a = page.at(ln.box)
    page.drag(a, a + QPointF(0, 37))
    now = page.items("line")[0].box
    assert ln.box[1] - now[1] > 5 and near((now[0], now[2]), (ln.box[0], ln.box[2]))
    assert page.names == ["line"] and page.doc.steps[-1].kind == "object"
    page.clean()
    page.win.undo()
    assert near(page.items("line")[0].box, ln.box) and not page.doc.modified


def test_a_small_shake_of_the_hand_moves_nothing(page):
    page.open(BOXES)
    a = page.at(page.items("line")[0].box)
    page.click(a)
    page.drag(a, a + QPointF(1, 1))
    assert not page.doc.modified


def test_a_drag_with_ctrl_copies(page):
    page.open(BOXES)
    box = page.items("box")[0]
    a = page.at(box.box)
    page.click(a)
    page.drag(a, a + QPointF(0, 80), CTRL)
    assert len(page.items("box")) == 3 and page.names == ["box"]
    assert not near(page.picker.things[0].box, box.box)
    page.clean()


def test_escape_during_a_drag_changes_nothing(page):
    page.open(BOXES)
    a, left = page.at(page.items("box")[0].box), Qt.MouseButton.LeftButton
    page.click(a)
    page.send(QEvent.Type.MouseButtonPress, a, left)
    page.send(QEvent.Type.MouseMove, a + QPointF(60, 60), left)
    page.key(KEY.Key_Escape)
    page.send(QEvent.Type.MouseButtonRelease, a + QPointF(60, 60), Qt.MouseButton.NoButton)
    assert not page.doc.modified


def test_the_corner_makes_it_larger_and_keeps_its_shape(page):
    page.open(pictured())
    pic = page.items("picture")[0]
    page.click(page.at(pic.box))
    corner = page.at(pic.box, 1, 1)
    page.drag(corner, corner + QPointF(60, 5))
    x0, y0, x1, y1 = page.items("picture")[0].box
    assert x1 - x0 > 125 and (x1 - x0) / (y1 - y0) == pytest.approx(2, rel=0.02)
    assert near((x0, y1), (pic.box[0], pic.box[3]))
    page.clean()


def test_arrow_keys_are_one_step(page):
    page.open(BOXES)
    ln = page.items("line")[0]
    page.click(page.at(ln.box))
    for _ in range(3):
        page.key(KEY.Key_Down)
    page.key(KEY.Key_Down, SHIFT)
    page.picker.settle()
    assert page.items("line")[0].box[1] == pytest.approx(ln.box[1] - 13, abs=0.1)
    assert len(page.doc.undo_stack) == 1


def test_keys_alone_do_everything(page):
    page.open(BOXES)
    page.c.setFocus()
    page.key(KEY.Key_F7)
    seen = set()
    for _ in range(6):
        seen.update(page.names)
        page.key(KEY.Key_Tab)
    assert {"line", "box"} <= seen
    count = len(page.items())
    page.picker.pick(0, [page.picker.find(0, _key(page.items("box")[0]))])
    page.key(KEY.Key_D, CTRL)
    assert len(page.items()) == count + 1
    page.key(KEY.Key_Delete)
    assert len(page.items()) == count and not page.picker.things
    page.key(KEY.Key_Escape)
    page.win.undo()
    page.win.undo()
    assert not page.doc.modified


def _key(item):
    from samesamepdf.arrange import key_of
    return key_of(item)


def test_delete_belongs_to_what_has_the_focus(page):
    """Delete on the page must not take back a change in the list beside it."""
    page.open(BOXES)
    page.click(page.at(page.items("line")[0].box))
    page.key(KEY.Key_Down)
    page.picker.settle()
    page.click(page.at(page.items("box")[0].box))
    page.key(KEY.Key_Delete)
    assert len(page.items("box")) == 1 and len(page.items("line")) == 1
    assert len(page.doc.steps) == 2


def test_several_things_move_together(page):
    page.open(BOXES)
    one, two = (i.box for i in page.items("box"))
    page.click(page.at(one))
    page.click(page.at(two), SHIFT)
    assert page.names == ["box", "box"] and "2 selected" in page.e.things_bar.name.text()
    page.key(KEY.Key_Up, SHIFT)
    page.picker.settle()
    assert all(near(i.box, [v + 10 * (k % 2) for k, v in enumerate(b)])
               for i, b in zip(page.items("box"), (one, two)))
    assert len(page.doc.undo_stack) == 1
    page.clean()


def test_a_row_below_with_its_text_ready_to_type(page):
    page.open(table())
    page.click(page.at(page.text("Pens").bbox))
    page.key(KEY.Key_D, CTRL)
    e = page.e
    assert e.field.text() == "Pens" and e.field.selectedText() == "Pens"
    QTest.keyClicks(e.field, "Ink")
    page.key(KEY.Key_Return)
    texts = [ln.text for ln in page.doc.page_text(0).lines]
    assert texts.count("Ink") == texts.count("Pens") == 1 and texts.count("12.90") == 2
    page.clean()
    assert page.win.save()
    assert "Ink" in [ln.text for ln in Document.open(page.doc.path).page_text(0).lines]


def test_a_line_of_a_table_offers_its_row(page):
    page.open(table())
    low = min(page.items("line"), key=lambda i: i.box[1])
    names, open_menus = page.menu(page.at(low.box))
    assert {"Add row below", "Delete row", "Duplicate", "Delete"} <= set(names)
    names["Add row below"].trigger()
    for m in open_menus:
        m.close()
    assert [ln.text for ln in page.doc.page_text(0).lines].count("Lamp") == 2
    page.clean()


def test_a_line_without_a_row_is_only_a_line(page):
    page.open(BOXES)
    page.click(page.at(page.items("line")[0].box))
    assert not page.e.things_bar.row_btn.isVisible()


def test_no_room_is_said_beside_the_row_and_changes_nothing(page):
    page.open(table(rows=(("a", "b", "c"),) * 11, step=20, under="End"))
    page.click(page.at(page.text("a").bbox))
    before = page.doc.output()
    page.key(KEY.Key_D, CTRL)
    assert "no room for another row" in page.e.message.text() and page.doc.output() == before


def test_each_added_row_has_its_own_entry(page):
    page.open(table())
    for text in ("Pens", "Paper"):
        page.click(page.at(page.text(text).bbox))
        page.key(KEY.Key_D, CTRL)
        page.key(KEY.Key_Escape)
    assert [s.after for s in page.doc.steps] == ["Pens · 2 · 12.90", "Paper · 10 · 4.50"]
    page.doc.take_back([page.doc.steps[0]])
    texts = [ln.text for ln in page.doc.page_text(0).lines]
    assert texts.count("Pens") == 1 and texts.count("Paper") == 2


def test_text_is_moved_from_its_edge(page):
    page.open(BOXES)
    ln = page.text("Some")
    page.click(page.at(ln.bbox))
    page.e.pick_text()
    assert page.names == ["text"]
    a = page.at(ln.bbox)
    page.drag(a, a + QPointF(70, 0), ALT)
    now = page.text("Some")
    assert now.x0 > ln.x0 + 10 and abs(now.base - ln.base) < 0.1 and page.names == ["text"]
    page.key(KEY.Key_Return)            # and it can be edited there
    assert page.e.field.text() == "Some text"


# -- pictures

def drop(page, file, pos):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(file))])
    v = page.c.viewport()
    enter = QDragEnterEvent(pos.toPoint(), Qt.DropAction.CopyAction, mime,
                            Qt.MouseButton.LeftButton, NO)
    QApplication.sendEvent(v, enter)
    assert enter.isAccepted()
    QApplication.sendEvent(v, QDropEvent(
        pos, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, NO))
    QTest.qWait(20)


def test_a_file_dropped_on_a_picture_takes_its_place(page, tmp_path):
    page.open(pictured())
    old = page.items("picture")[0].box
    (tmp_path / "new.png").write_bytes(photo(300, 150, (0, 0, 250), "PNG"))
    drop(page, tmp_path / "new.png", page.at(old))
    assert near(page.items("picture")[0].box, old) and page.doc.steps[-1].kind == "object"
    page.clean()


def test_a_copied_picture_is_pasted_in_place(page):
    page.open(pictured())
    QApplication.clipboard().clear()
    page.click(page.at(page.items("picture")[0].box))
    page.key(KEY.Key_V, CTRL)
    assert "no picture on the clipboard" in page.e.things_bar.message.text()
    img = QImage(40, 20, QImage.Format.Format_RGB32)
    img.fill(0x0000FF)
    QApplication.clipboard().setImage(img)
    page.key(KEY.Key_V, CTRL)
    assert page.doc.modified
    page.clean()
    QApplication.clipboard().clear()


@pytest.mark.parametrize("answer, changed", [("Only here", 1), ("On all 3 pages", 3),
                                             ("Cancel", 0)])
def test_a_picture_on_several_pages_asks_where(page, tmp_path, monkeypatch, answer, changed):
    page.open(pictured(pages=3))
    (tmp_path / "new.jpg").write_bytes(photo(200, 100, (0, 0, 250)))
    asked = []

    def choose(box):
        asked.append(box.text())
        box.clicked = next(b for b in box.buttons() if b.text().replace("&", "") == answer)

    monkeypatch.setattr(QMessageBox, "exec", choose)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: box.clicked)
    drop(page, tmp_path / "new.jpg", page.at(page.items("picture")[0].box))
    assert len(asked) == 1 and "3 pages" in asked[0]
    assert len(page.doc.state.touched) == changed


def test_a_file_that_is_no_picture_is_explained(page, tmp_path):
    page.open(pictured())
    (tmp_path / "bad.png").write_bytes(b"no picture at all")
    drop(page, tmp_path / "bad.png", page.at(page.items("picture")[0].box))
    assert page.e.things_bar.message.text() and not page.doc.modified


def test_a_picture_is_saved_as_a_file(page, tmp_path, monkeypatch):
    page.open(pictured())
    file = tmp_path / "out.jpg"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(file), ""))
    page.click(page.at(page.items("picture")[0].box))
    page.e.save_picture()
    assert file.read_bytes() == photo() and not page.doc.modified
    assert "Saved out.jpg" in page.win.status.text()


def test_a_scan_is_explained_and_not_picked_up(page):
    page.open(scanned())
    box = page.c.quad(0, page.doc.page_text(0).lines[0], page.doc.page_text(0).lines[0].x0,
                      page.doc.page_text(0).lines[0].x1).boundingRect()
    page.click(box.center())
    assert not page.picker.things


def test_a_locked_file_can_be_looked_at_only(page):
    import io

    import pikepdf
    buf = io.BytesIO()
    with pikepdf.open(io.BytesIO(BOXES)) as pdf:
        pdf.save(buf, encryption=pikepdf.Encryption(owner="o", user=""))
    page.open(buf.getvalue())
    page.click(QPointF(QPoint(200, 200)))
    page.key(KEY.Key_Delete)
    page.key(KEY.Key_D, CTRL)
    assert not page.doc.modified


def test_the_hint_about_dragging_goes_when_text_is_edited(page):
    page.open(BOXES)
    page.click(page.at(page.items("line")[0].box))
    assert page.win.status.text().startswith("Drag to move")
    page.click(page.at(page.text("Some").bbox))
    assert page.win.status.text() == ""


def test_a_cell_says_how_full_it_is_itself(page):
    sides = b" 40 200 m 40 284 l S 140 200 m 140 284 l S 220 200 m 220 284 l S 300 200 m 300 284 l S"
    page.open(raw_pdf(pikepdf_content(table()) + sides))
    page.click(page.at(page.text("Paper").bbox))
    percent = int(page.e.bar.fit.text().removeprefix("Cell ").removesuffix("% full"))
    assert 20 < percent < 40            # not compared with the longest word below it


def pikepdf_content(data):
    import io

    import pikepdf
    with pikepdf.open(io.BytesIO(data)) as pdf:
        return pdf.pages[0].Contents.read_bytes()


def test_pages_without_text_are_described_as_what_they_are(page):
    page.open(raw_pdf(b"40 150 m 300 150 l S"))
    assert page.e.hint.text().startswith("These pages have no text")


def test_check_shows_a_new_row_as_one_change_with_room_for_the_page(page):
    page.open(table())
    page.click(page.at(page.text("Pens").bbox))
    page.key(Qt.Key.Key_Escape)
    page.win.doc.arrange("add_row", 0, line=(page.win.doc._place(0, page.text("Pens").index), "Pens"))
    page.win.show_tab(3)
    check = page.win.check
    wait(lambda: check.changes.topLevelItemCount())
    group = check.changes.topLevelItem(0)
    assert group.childCount() == 1
    row = check.changes.currentItem()
    assert "Pens 2 12.90" in row.data(1, HTML)
    assert "No text" in marked("", "Pens", "before") and "Pens" in marked("", "Pens", "after")
    assert "spaces only" in marked(" ", "  ")
    column = check.changes.columnWidth(0)
    assert column >= check.changes.fontMetrics().horizontalAdvance("Page 1") + 12
    assert not check.values[4].isVisible()      # there are no earlier versions in the file


def test_text_without_its_font_is_not_called_missing(page):
    page.open(raw_pdf(b"BT /Gone 12 Tf 50 100 Td (Some text) Tj ET"))
    assert page.e.hint.text() == \
        "The text on these pages cannot be edited. Its font is missing from the file."


def test_help_opens_again_at_once(page):
    from samesamepdf.ui.help import Help
    page.open(BOXES).win.show_help()
    page.win.findChild(Help).close()
    page.win.show_help(1)
    QTest.qWait(50)
    box = next(h for h in page.win.findChildren(Help) if h.isVisible())
    box.close()


def test_a_new_row_is_listed_above_the_changes_in_it(page):
    page.open(table())
    doc, line = page.doc, page.text("Pens")
    doc.arrange("add_row", 0, line=(doc._place(0, line.index), "Pens"))
    new = [ln for ln in doc.page_text(0).lines if ln.text == "Pens"][1]
    doc.edit_text(0, new.index, "Ink")
    page.e._list_changes()
    assert [g[0].kind for g in page.e.groups] == ["object", "text"]


def test_the_row_of_text_is_found_on_a_page_with_small_marks(page):
    page.open(marked_table())
    page.click(page.at(page.text("Pump").bbox))
    assert page.e.bar.row_btn.text() == "Row"
    assert "Helvetica" in page.e.bar.font_label.text()


def test_a_fault_in_the_search_for_a_row_does_not_stop_the_typing(page, monkeypatch):
    page.open(table())
    told = []
    monkeypatch.setattr("sys.excepthook", lambda *e: told.append(e))
    monkeypatch.setattr("samesamepdf.rows.find", lambda *a, **k: 1 / 0)
    page.click(page.at(page.text("Pens").bbox))
    assert page.e.bar.row_btn.text() == "Line" and page.e.field.text() == "Pens"
    assert "pt" in page.e.bar.font_label.text()        # the rest of the bar is filled in
    page.click(page.at(page.text("Text below").bbox))
    QTest.qWait(30)
    assert len(told) == 1 and told[0][0] is ZeroDivisionError       # said once, and not with every click


def test_the_button_says_whether_the_text_is_in_a_table(page):
    page.open(table())
    page.click(page.at(page.text("Pens").bbox))
    assert page.e.bar.row_btn.text() == "Row"
    page.click(page.at(page.text("Text below").bbox))
    assert page.e.bar.row_btn.text() == "Line"
