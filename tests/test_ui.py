import io
import itertools
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", ""), "Fonts"))

import pikepdf
import pytest
from conftest import ARIAL, arial_pdf, paragraphs, raw_pdf, standard, with_xmp
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSettings, Qt, QTimer
from PySide6.QtGui import QKeyEvent, QScreen
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStyleOptionViewItem,
    QWidget,
)
from test_drawn_letters import SAMPLE, scanned
from test_partly_shared import invoices
from test_shared import letterhead

from samesamepdf import fonts
from samesamepdf import metadata as M
from samesamepdf.document import Document
from samesamepdf.ui import theme
from samesamepdf.ui.app import Window
from samesamepdf.ui.metadata_view import NOTE, ROLE
from samesamepdf.ui.widgets import HTML, Elided, Message


@pytest.fixture(scope="session")
def app():
    a = QApplication.instance() or QApplication([])
    theme.apply(a)
    return a


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    path = tmp_path / "a.pdf"
    path.write_bytes(standard())
    w = Window(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    faults = []         # Qt carries on after an error in a handler, so a test would not notice
    monkeypatch.setattr(sys, "excepthook", lambda *e: faults.append(e))
    w.show()
    w.open(str(path))
    QTest.qWait(30)
    yield w
    w.doc = None
    w.close()
    assert not faults, "".join(traceback.format_exception(*faults[0]))


def click(win, text):
    """Click the first letter of a line on the page itself."""
    c = win.edit.canvas
    line = next(ln for ln in win.doc.page_text(0).lines if text in ln.text)
    q = c.quad(0, line, line.x0, line.x0 + 1).boundingRect().center()
    QTest.mouseClick(c.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(int(q.x()), int(q.y())))
    return line


def test_type_on_the_page_and_save(win):
    click(win, "March")
    f = win.edit.field
    assert f.text() == "Statement for March (page one)"
    f.selectAll()
    QTest.keyClicks(f, "Statement for April")
    win.edit._preview()
    assert win.edit.canvas.preview and not win.doc.modified
    QTest.keyClick(f, Qt.Key.Key_Return)
    assert win.doc.modified and win.edit.canvas.active is None
    win.edit.check_now()        # runs by itself a moment later
    assert win.status.text() == "Page 1 checked: only that line changed."
    assert win.save()
    assert "Statement for April" in [ln.text for ln in Document.open(win.doc.path)
                                     .page_text(0).lines]


def test_escape_restores_and_undo_works(win):
    click(win, "March")
    QTest.keyClicks(win.edit.field, "X")
    QTest.keyClick(win.edit.field, Qt.Key.Key_Escape)
    assert not win.doc.modified and win.edit.canvas.active is None
    click(win, "March")
    QTest.keyClicks(win.edit.field, "X")
    click(win, "98.10")     # clicking away keeps the edit
    assert win.doc.modified and "98.10" in win.edit.field.text()
    win.undo()
    assert not win.doc.modified


def test_impossible_edit_is_explained_and_kept_open(win):
    click(win, "March")
    win.edit.field.setText("Zażółć")
    assert not win.edit.finish()
    assert "ż" in win.edit.message.text() and win.edit.canvas.active
    win.show_tab(2)
    assert win.stack.currentWidget() is win.edit
    win.edit.cancel()


def test_words_can_flow_into_the_next_line(win, tmp_path):
    path = tmp_path / "p.pdf"
    path.write_bytes(paragraphs())
    win.open(str(path))
    click(win, "committee")
    e = win.edit
    e.field.setCursorPosition(4)
    QTest.keyClicks(e.field, "finance ")
    e._preview()
    assert e.bar.flow.isVisible() and "wider" in e.message.text()
    e.bar.flow.click()
    e.check_now()
    assert win.status.text() == "Page 1 checked: only that paragraph changed."
    assert len(win.doc.undo_stack) == 1 and e.canvas.active is None


def test_the_bar_is_large_enough_to_use(win):
    """Qt calls a widget one pixel high visible, so look at the buttons themselves."""
    e = win.edit
    for text in ("March", "98.10"):
        click(win, text)
        QTest.qWait(30)
        for b in (*e.bar.styles.values(), e.bar.align, e.bar.row_btn, e.bar.done):
            assert b.visibleRegion().boundingRect().height() >= 24
        e.field.setText("\U0001F600")
        e._typed()
        e._preview()
        assert e.message.visibleRegion().boundingRect().height() == e.message.height() > 20
        e.cancel()


def faults(win) -> list:
    """Labels, buttons and fields that leave the window, are cut off or lie over each other."""
    bar, seen, out = win.edit.bar, [], []
    for w in win.findChildren(QWidget):
        if isinstance(w, (QLabel, QAbstractButton, QLineEdit)) and w.isVisible() \
                and not w.visibleRegion().isEmpty() and w is not win.edit.field \
                and not isinstance(w.parent(), QLineEdit):
            seen.append((w, QRect(w.mapTo(win, QPoint(0, 0)), w.size()), bar.isAncestorOf(w)))
    for w, box, _ in seen:
        text = w.text()
        room = True
        if isinstance(w, QAbstractButton) and text:
            room = w.width() >= w.minimumSizeHint().width() - 1
        elif isinstance(w, QLabel) and not isinstance(w, Elided) and text:
            room = w.heightForWidth(w.width()) <= w.height() + 1 if w.wordWrap() \
                else w.sizeHint().width() <= w.width() + 1
        if not room or not win.rect().contains(box):
            out.append(("cut off", text, box.getRect()))
    for (a, x, i), (b, y, k) in itertools.combinations(seen, 2):
        both = x & y        # the bar floats over the page on purpose
        if i == k and not a.isAncestorOf(b) and not b.isAncestorOf(a) and both.width() > 1 \
                and both.height() > 1:
            out.append(("overlap", a.text(), b.text()))
    return out


@pytest.mark.parametrize("size", [(1440, 900), (1000, 700), (760, 520)])
def test_nothing_overlaps_or_is_cut_off(win, size):
    def look(state):
        assert wait(lambda: not faults(win)), (state, faults(win))

    win.resize(*size)
    look("open")
    click(win, "March")
    look("line")
    win.edit.field.setText("\U0001F600")
    win.edit._typed()
    win.edit._preview()
    look("refused")
    win.edit.field.setText("Statement for April")
    win.edit.finish()
    win.edit.find_field.setText("cell")
    assert wait(lambda: win.edit.at)
    look("find")
    win.edit.with_field.setText("box")
    win.edit.replace_all()
    look("replaced")
    assert win.edit.find_message.height() < 60
    win.show_tab(2)
    look("metadata")
    win.show_tab(3)
    assert wait(lambda: win.check.result)
    look("check")


def test_the_same_lines_stay_in_view_when_the_window_changes(win):
    c = win.edit.canvas
    c.set_zoom(3)
    c.go_to(1)
    c.verticalScrollBar().setValue(c.verticalScrollBar().value() + 200)
    before = c._anchor(0)
    c.set_zoom(None)
    c.set_zoom(3)
    win.resize(900, 620)
    win.resize(1300, 860)
    QTest.qWait(30)
    page, depth = c._anchor(0)
    assert page == before[0] == 1 and c.current == 1


def test_an_encrypted_file_shows_its_real_metadata(win, tmp_path):
    path = tmp_path / "locked.pdf"
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        pdf.docinfo["/Title"] = "Readable title"
        pdf.save(path, encryption=pikepdf.Encryption(owner="o", user=""))
    win.open(str(path))
    win.show_tab(2)
    assert field(win, "Title").text(1) == "Readable title"
    assert "not changed" in win.edit.hint.text()


def test_caret_follows_the_mouse(win):
    line = click(win, "March")
    c = win.edit.canvas
    e = line.edges()
    p = c.quad(0, line, e[5], e[5]).boundingRect().center()
    assert c.position(0, line, QPointF(p)) == 5


def field(win, name):
    t = win.meta.table
    return next(t.topLevelItem(g).child(i) for g in range(t.topLevelItemCount())
                for i in range(t.topLevelItem(g).childCount())
                if t.topLevelItem(g).child(i).text(0) == name)


def wait(until, seconds=60):
    """Goes on as soon as it is true. The limit only has to be enough for a slow computer."""
    end = time.monotonic() + seconds
    while not until():
        if time.monotonic() > end:
            return False
        QTest.qWait(20)
    return True


def rows(win):
    t = win.check.changes
    return [[t.topLevelItem(g).child(i).text(k) for k in range(3)]
            for g in range(t.topLevelItemCount()) for i in range(t.topLevelItem(g).childCount())]


def test_metadata_edit_import_and_check(win, tmp_path):
    other = tmp_path / "b.pdf"
    other.write_bytes(with_xmp(standard()))
    win.show_tab(2)
    m = win.meta
    field(win, "Title").setText(1, "Typed title")
    assert M.read(win.doc).info_text()["Title"] == "Typed title"
    m.load_source(str(other))
    assert m.currentIndex() == 1 and m.go.isEnabled()
    m._pick(lambda i: i.differs)
    m.run_import()
    assert M.read(win.doc).info_text()["Department"] == "Sales"
    win.show_tab(3)
    assert wait(lambda: not win.check.timer.isActive())
    assert win.check.summary.text().startswith("Only what you edited is different")
    listed = {r[0].split(" (")[0]: r[1:] for r in rows(win)}
    assert listed["Department"][1] == "Sales" and "Title" in listed


def test_an_import_shows_what_each_field_will_hold(win, tmp_path):
    other = tmp_path / "b.pdf"
    other.write_bytes(with_xmp(standard()))
    m = win.meta
    win.show_tab(2)
    m.load_source(str(other))
    item = next(it for _, it in m._items() if it.text(0) == "Department")
    item.setCheckState(0, Qt.CheckState.Checked)
    assert item.text(2) == "Sales"
    item.setCheckState(0, Qt.CheckState.Unchecked)
    assert item.text(1) == "" and item.text(2) == "Not copied: Sales"


def test_an_import_does_not_leave_the_old_keyword_list_behind(win, tmp_path):
    for name, words, listed in (("mine", "old", "old"), ("other", "new, words", None)):
        doc = Document(with_xmp(standard()))
        M.change(doc, {"Keywords": words}, {"pdf:Keywords": words, "dc:subject": listed})
        (tmp_path / f"{name}.pdf").write_bytes(doc.data)
    win.open(str(tmp_path / "mine.pdf"))
    win.show_tab(2)
    assert field(win, "Keywords (list)").text(2) == "old"
    win.meta.load_source(str(tmp_path / "other.pdf"))
    win.meta.run_import()
    now = M.read(win.doc)
    assert now.info_text()["Keywords"] == "new, words"
    assert "dc:subject" not in now.xmp.properties()


def test_dates_are_read_the_way_people_write_them(win):
    win.show_tab(2)
    field(win, "Created").setText(1, "14 January 2025, 09:30 UTC")
    assert M.read(win.doc).info_text()["CreationDate"].startswith("D:20250114093000")
    assert field(win, "Created").text(1) == "14 January 2025, 09:30 UTC"
    field(win, "Created").setText(1, "30 February 2025")
    assert "no 30 February" in win.meta.message.text()
    assert field(win, "Created").text(1) == "14 January 2025, 09:30 UTC"


def test_dates_in_numbers_can_be_typed(win):
    win.show_tab(2)
    field(win, "Created").setText(1, "14/03/2024")
    assert field(win, "Created").text(1).startswith("14 March 2024, 00:00")


def test_a_wrong_date_is_marked_where_it_was_typed(win):
    win.show_tab(2)
    field(win, "Created").setText(1, "soon")
    assert wait(lambda: win.meta.table.viewport().findChild(QLineEdit))
    typed = win.meta.table.viewport().findChild(QLineEdit)
    assert typed.text() == "soon" and typed.property("bad")


def select(win, name, column=0):
    win.meta.table.setCurrentItem(field(win, name), column)
    win.meta.table.setFocus()


def test_the_metadata_table_can_be_used_with_the_keyboard(win, tmp_path):
    show(win, tmp_path, with_xmp(standard()))
    win.show_tab(2)
    t = win.meta.table

    def key(k):
        QTest.keyClick(t, k)
        QTest.qWait(10)

    def type_in(text):
        ed = t.viewport().findChild(QLineEdit)
        ed.selectAll()
        QTest.keyClicks(ed, text)
        QTest.keyClick(ed, Qt.Key.Key_Return)
        QTest.qWait(20)
    win.activateWindow()
    win.meta.both.setChecked(False)
    select(win, "Title")
    key(Qt.Key.Key_F2)                      # on the name, which cannot change: the value then
    type_in("One")
    assert t.hasFocus() and t.currentItem().text(0) == "Title"
    for _ in range(3):
        key(Qt.Key.Key_Right)
    assert t.currentColumn() == 2
    key(Qt.Key.Key_Return)
    type_in("Two")
    assert t.hasFocus() and t.currentColumn() == 2
    key(Qt.Key.Key_Down)
    assert t.currentItem().text(0) == "Author"
    r = next(r for r in M.rows(M.read(win.doc)) if r.key == "Title")
    assert (r.info, r.xmp) == ("One", "Two")


def test_the_table_says_what_saving_does_to_the_date(win, tmp_path):
    def shown():
        t = win.meta.table
        opt = QStyleOptionViewItem()
        t.itemDelegate().initStyleOption(opt, t.indexFromItem(field(win, "Modified"), 1))
        return opt.text
    show(win, tmp_path, with_xmp(standard()))
    win.show_tab(2)
    before = shown()
    field(win, "Title").setText(1, "Old")
    assert shown() == before                                # it stays, so there is nothing to say
    assert win.save() and shown() == before
    win.touch.setChecked(True)
    field(win, "Title").setText(1, "New")
    assert shown() == before + "  (set to now when you save)"
    assert field(win, "Modified").text(1) == before         # not part of the value
    assert win.save() and "(" not in shown() and shown() != before
    saved = shown()
    win.touch.setChecked(False)
    field(win, "Title").setText(1, "Newer")
    assert shown() == f"{before}  (stays {saved}, as saved)"
    assert win.save() and shown() == saved


def test_xmp_is_added_only_where_somebody_types_it(win):
    win.show_tab(2)
    t = win.meta.table
    assert t.isColumnHidden(2) and t.headerItem().text(1) == "Value"
    assert not win.meta.both.isVisible() and "XMP" not in win.meta.about.text()
    field(win, "Title").setText(1, "Plain")
    assert not M.read(win.doc).xmp and t.isColumnHidden(2)
    t.setFocus()
    t.setCurrentItem(field(win, "Title"), 1)
    QTest.keyClick(t, Qt.Key.Key_Right)
    assert t.currentColumn() == 1
    assert win.meta.xmp_action.isVisible()
    win.meta.xmp_action.trigger()
    assert not t.isColumnHidden(2) and t.headerItem().text(1) == "Document information"
    assert win.meta.both.isVisible() and "has no XMP" in win.meta.about.text()
    field(win, "Title").setText(2, "In both")
    now = M.read(win.doc)
    assert now.info_text()["Title"] == now.xmp.properties()["dc:title"].text == "In both"
    assert "has no XMP" not in win.meta.about.text() and not win.meta.xmp_action.isVisible()
    for _ in range(2):
        win.undo()
    win.open(str(win.doc.path))
    assert t.isColumnHidden(2)


def test_what_the_file_says_about_itself_can_be_changed(win, tmp_path):
    show(win, tmp_path, standard())
    win.show_tab(2)
    t = win.meta.table
    heads = [t.topLevelItem(i).text(0) for i in range(t.topLevelItemCount())]
    assert heads == ["Description", "Dates and software", "File",
                     "Read from the file, view only"]
    before = field(win, "PDF version").text(1)

    def pick(name, value):
        t.setFocus()
        t.setCurrentItem(field(win, name), 1)
        assert win.status.text() and win.meta.remove_btn.isEnabled() is (name == "Tagged")
        QTest.keyClick(t, Qt.Key.Key_Return)
        box, = (b for b in t.viewport().findChildren(QComboBox) if b.isVisible())
        assert box.currentText() == field(win, name).text(1)
        box.setCurrentText(value)
        box.activated.emit(box.currentIndex())
        QApplication.processEvents()
        assert field(win, name).text(1) == value and t.state() != t.State.EditingState
        assert not any(b.isVisible() for b in t.viewport().findChildren(QComboBox))
    pick("PDF version", "1.7")
    with pytest.raises(StopIteration):
        field(win, "Tagged")                        # the file does not say, so neither does the list
    assert win.meta._do(M.add_field, "Tagged", "No")
    assert win.meta._do(M.add_field, "Text language", "de")
    pick("Tagged", "Yes")
    it = field(win, "Text language")
    t.setCurrentItem(it, 1)
    it.setText(1, "English")
    QApplication.processEvents()
    assert "code" in win.meta.message.text() and t.viewport().findChild(QLineEdit).text() == "English"
    t.viewport().findChild(QLineEdit).setText("en-IN")
    QTest.keyClick(t.viewport().findChild(QLineEdit), Qt.Key.Key_Return)
    QApplication.processEvents()                    # Qt takes over what was typed a moment later
    it = field(win, "Text language")
    assert it.text(1) == "en-IN" and it.data(1, NOTE) == "English"
    with pikepdf.open(io.BytesIO(win.doc.output())) as pdf:
        assert (pdf.pdf_version, str(pdf.Root.Lang), pdf.Root.MarkInfo.Marked) == ("1.7", "en-IN", True)
    t.setCurrentItem(it, 1)
    win.meta.remove_field()
    with pytest.raises(StopIteration):
        field(win, "Text language")
    for _ in range(6):
        win.undo()
    assert field(win, "PDF version").text(1) == before and not win.doc.modified


def test_the_list_holds_only_what_the_file_has(win, tmp_path):
    from test_nothing_added import only
    show(win, tmp_path, only({"Title": "", "Producer": "P"}))
    win.show_tab(2)
    t = win.meta.table
    names = [t.topLevelItem(g).child(i).text(0) for g in range(3)
             for i in range(t.topLevelItem(g).childCount())]
    assert names == ["Title", "Producer", "PDF version"]
    assert field(win, "Title").text(1) == "" and field(win, "Title").data(1, ROLE + 1) == "Empty"
    show(win, tmp_path, only({}))
    win.show_tab(2)
    assert "no title, dates or other metadata" in win.meta.about.text()

    def fill():
        d = QApplication.activeModalWidget()
        box = d.findChild(QComboBox)
        offered.extend(box.itemText(i) for i in range(box.count()))
        box.setCurrentText("Author")
        d.findChildren(QLineEdit)[-1].setText("Someone")
        next(b for b in d.findChildren(QPushButton) if b.text() == "Add field").click()
    offered = []
    QTimer.singleShot(0, fill)
    win.meta.add_field()
    assert {"Title", "Author", "Created", "Text language", "Tagged"} <= set(offered)
    assert "PDF version" not in offered
    assert M.read(win.doc).info_text() == {"Author": "Someone"}
    assert "no title" not in win.meta.about.text()


def test_a_custom_field_with_one_of_those_names_is_an_ordinary_one(win, tmp_path):
    show(win, tmp_path, standard())
    win.show_tab(2)
    M.change(win.doc, {"Tagged": "by hand"})
    win.meta.reload()
    t = win.meta.table
    it = next(i for i in t.findItems("Tagged", Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive)
              if i.text(1) == "by hand")
    t.setCurrentItem(it, 1)
    assert win.meta.remove_btn.isEnabled()
    win.meta.remove_field()
    assert "Tagged" not in M.read(win.doc).info_text()


def test_the_table_also_says_what_the_file_is(win, tmp_path):
    win.prefs["units"] = "mm"           # not what this computer is set to: in the USA it would be inches
    show(win, tmp_path, with_xmp(standard()))
    win.show_tab(2)
    t = win.meta.table
    assert field(win, "Pages").text(1) == "2" and field(win, "Page size").text(1) == "141 × 141 mm"
    assert f"({len(win.doc.base):,} bytes)" in field(win, "File size").text(1)
    assert field(win, "Fonts").text(1) == "Helvetica, Times-Roman"
    it = field(win, "Pages")
    t.setCurrentItem(it, 1)
    assert "cannot be typed over" in win.status.text() and not win.meta.remove_btn.isEnabled()
    QTest.keyClick(t, Qt.Key.Key_Return)
    assert t.state() != t.State.EditingState
    win.meta.row_menu(it).actions()[0].trigger()
    assert QApplication.clipboard().text() == "2"
    field(win, "Title").setText(1, "A much longer title " * 90)
    assert t.currentItem().text(0) == "Pages"       # still chosen after the table is filled again
    assert win.save()
    size = win.doc.path.stat().st_size
    assert f"({size:,} bytes)" in field(win, "File size").text(1) and size != len(win.doc.base)
    win.meta.export_to(str(tmp_path / "m.csv"))
    assert 'Pages,2,,"Read from the file, view only"' in (tmp_path / "m.csv").read_text("utf-8-sig")


def test_adding_a_field_never_replaces_one(win, tmp_path, monkeypatch):
    show(win, tmp_path, with_xmp(standard()))
    win.show_tab(2)
    before = win.doc.data

    def fill(name, value):
        def run(dialog):
            seen.append(dialog)
            a, b = dialog.findChildren(QLineEdit)
            a.setText(name)
            b.setText(value)
            ok = next(x for x in dialog.findChildren(QPushButton) if x.text() == "Add field")
            said.append((ok.isEnabled(), dialog.findChild(Message).text()))
            ok.click()
            said.append(dialog.findChild(Message).text())
            return dialog.result()
        monkeypatch.setattr(QDialog, "exec", run)
        win.meta.add_field()
    seen, said = [], []
    fill("title", "x")
    assert said == [(False, "This file already has the field Title. Change its value in the list."),
                    "This file already has the field Title. Change its value in the list."]
    assert win.doc.data == before
    said.clear()
    fill("nope:Thing", "x")
    assert said[0] == (True, "") and "nope" in said[1] and win.doc.data == before
    fill("Cost centre", "42")
    assert M.read(win.doc).info_text()["Cost centre"] == "42"
    assert win.meta.table.currentItem().text(0) == "Cost centre"


def test_a_template_does_not_bring_dates_along(win, tmp_path):
    t = tmp_path / "Lift.json"
    t.write_text(json.dumps(M.export_template(M.read(Document(with_xmp(standard()))))))
    win.show_tab(2)
    win.meta.load_template(str(t))
    ticked = {win.meta.plan[k].row.label for k in win.meta._chosen()}
    assert "Title" in ticked and not {"Created", "Modified"} & ticked


def test_a_template_is_shown_before_it_is_applied(win, tmp_path):
    t = tmp_path / "Lift.json"
    t.write_text(json.dumps({**M.export_template(M.read(Document(with_xmp(standard()))))}))
    win.show_tab(2)
    data = win.doc.data
    win.meta.load_template(str(t))
    assert win.meta.currentIndex() == 1 and win.doc.data == data and not win.doc.undo_stack
    win.meta.run_import()
    assert win.doc.modified
    win.meta._fill_templates()
    assert win.meta.template_menu.actions()[0].text() == "Lift"


def test_check_lists_the_words_and_writes_a_report(win, tmp_path):
    click(win, "March")
    win.edit.field.setText("Statement for April (page one)")
    win.edit.finish()
    win.show_tab(3)
    c = win.check
    assert wait(lambda: c.result)
    text = [r for r in rows(win) if r[0] == "Page 1"]
    assert text and "March" in text[0][1] and "April" in text[0][2]
    assert c.compare.focus_box and c.whole.isEnabled()
    c.grab()
    c.write_report(tmp_path / "r.html")
    page = (tmp_path / "r.html").read_text(encoding="utf8")
    assert "March" in page and "April" in page and "SHA-256" in page
    c.compare_with(("other.pdf", with_xmp(standard())))
    assert wait(lambda: c.result)
    assert "differ" in c.summary.text() and any(r[0] == "Department" for r in rows(win))


def test_check_and_undo_survive_saving(win):
    click(win, "March")
    win.edit.field.setText("Statement for April (page one)")
    assert win.save() and not win.doc.modified and not win.save_btn.isEnabled()
    win.show_tab(3)
    assert wait(lambda: win.check.result) and rows(win)
    win.undo()
    assert win.doc.modified and win.save_btn.isEnabled()


def test_find_and_replace(win):
    e = win.edit
    e.find_field.setText("cell")
    assert e.count.text() == "Searching…" and wait(lambda: e.at)
    assert wait(lambda: e.count.text() == "1 of 2") and e.results.count() == 2   # the first hit shows before the end
    e.find_next()
    assert e.count.text() == "2 of 2"
    e.find_next()
    e.with_field.setText("box")
    e.replace_one()
    assert "Left box" in [ln.text for ln in win.doc.page_text(0).lines] or any(
        "Left box" in ln.text for ln in win.doc.page_text(0).lines)
    assert wait(lambda: e.count.text() == "1 of 1") and len(win.doc.undo_stack) == 1
    e.replace_all()
    assert e.find_message.text().startswith("Replaced 1 on 1 page")
    assert e.changes.count() >= 1


def test_words_over_two_lines_are_found_and_replaced(win, tmp_path):
    path = tmp_path / "p.pdf"
    path.write_bytes(paragraphs())
    win.open(str(path))
    e = win.edit
    e.find_field.setText("review the budget")
    assert wait(lambda: e.at) and e.at.next_line == 1 and len(e.canvas.hits[0][0].pieces) == 2
    e.with_field.setText("see the plan")
    e.replace_one()
    assert "see the plan" in " ".join(ln.text for ln in win.doc.page_text(0).lines)


def test_long_search_runs_in_slices(win, monkeypatch):
    from samesamepdf.ui import edit_view
    clock = iter(range(1000))
    monkeypatch.setattr(edit_view, "perf_counter", lambda: next(clock) / 40)    # pages are slow
    e = win.edit
    e.find_field.setText("page")
    e.find_wait.stop()
    e._find_begin()
    assert e.count.text() == "1 so far, searching…"
    assert wait(lambda: not e.todo) and "of 2" in e.count.text()
    e.find_field.clear()
    assert not e.finder.isVisible() and not e.find_timer.isActive()


def test_bad_file_is_reported(win, tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    name = win.doc.path
    win.open(str(bad))
    box = win.findChild(QMessageBox)
    assert "could not be opened" in box.text() and win.doc.path == name
    box.close()


def test_a_file_that_fails_half_way_in_leaves_the_open_one(win, tmp_path, monkeypatch):
    before, other = win.doc, tmp_path / "other.pdf"
    other.write_bytes(before.base)
    take = win.meta.set_document
    monkeypatch.setattr(win.meta, "set_document",
                        lambda d: take(d) if d is before else 1 / 0)
    win.open(str(other))
    assert win.doc is before and win.edit.doc is before and win.check.doc is before
    assert not QApplication.overrideCursor()
    box = win.findChild(QMessageBox)
    assert "damaged in a way" in box.text() and box.textFormat() == Qt.TextFormat.PlainText
    box.close()


def test_emoji_and_pasted_lines_do_not_break_typing(win):
    click(win, "March")
    f = win.edit.field
    f.setText("a\U0001F600b")
    f.pick(2, 2)
    assert f.caret() == 2 and f.cursorPosition() == 3 and win.edit._range() == (0, 3)
    f.pick(1, 2)
    assert f.selectedText() == "\U0001F600"
    win.edit._typed()
    win.edit._preview()
    assert not win.edit.finish() and "\U0001F600" in win.edit.message.text()
    win.edit.cancel()
    click(win, "March")
    f.selectAll()
    QApplication.clipboard().setText("Statement\r\nfor May")
    f.paste()
    assert f.text() == "Statement for May"
    win.edit.cancel()


def test_text_that_leaves_the_page_is_not_kept(win):
    click(win, "March")
    e = win.edit
    e.field.setText("March " * 40)
    e._typed()
    e._preview()
    assert "cut off" in e.message.text() and not e.bar.done.isEnabled()
    assert not e.finish() and not win.doc.modified and e.canvas.active
    e.cancel()


def test_keys_follow_the_look_of_the_page(win):
    e, f = win.edit, win.edit.field
    click(win, "March")
    seen = [f.text()]
    for _ in range(3):
        QTest.keyClick(f, Qt.Key.Key_Tab)
        assert f.selectedText() == f.text()
        seen.append(f.text())
    boxes = e.canvas._line_boxes(0)
    order = [next(i for i, ln in enumerate(win.doc.page_text(0).lines) if ln.text == t)
             for t in seen]
    tops = [boxes[i][1] for i in order]
    assert tops == sorted(tops) and len(set(order)) == 4
    QTest.keyClick(f, Qt.Key.Key_Backtab)
    assert f.text() == seen[2]
    QTest.keyClick(f, Qt.Key.Key_Up)
    assert boxes[e.canvas.active[1]][1] < boxes[order[2]][1]
    QTest.keyClick(f, Qt.Key.Key_Escape)
    QTest.keyClick(e.canvas, Qt.Key.Key_Return)     # back to where editing was
    assert e.canvas.active


def test_one_change_is_taken_back_from_the_list(win):
    e = win.edit
    for old, new in (("March", "April"), ("Left cell", "Left box")):
        line = click(win, old)
        e.field.setText(line.text.replace(old, new))
        assert e.finish()
    assert e.changes.count() == 2 and "April" in e.changes.item(0).text()
    e.changes.setCurrentRow(0)
    e._go_to_change()
    assert e.canvas.flash
    e.take_back()
    text = " ".join(ln.text for ln in win.doc.page_text(0).lines)
    assert "March" in text and "Left box" in text and e.changes.count() == 1
    win.undo()
    assert e.changes.count() == 2


def test_several_changes_are_taken_back_at_once(win):
    e = win.edit
    for old, new in (("March", "April"), ("Left cell", "Left box"), ("Right cell", "Right box")):
        line = click(win, old)
        e.field.setText(line.text.replace(old, new))
        assert e.finish()
    e.check_now()
    assert e.changes.count() == 3
    e.changes.setFocus()
    e.changes.setCurrentRow(0)
    assert e.back_btn.text() == "Take back"
    QTest.keyClick(e.changes, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    assert e.back_btn.text() == "Take back 2"
    last = e.changes.item(2).text()
    QTest.keyClick(e.changes, Qt.Key.Key_Delete)
    assert e.changes.count() == 1 and e.changes.item(0).text() == last
    assert "2 changes" in win.status.text()
    win.undo()
    assert e.changes.count() == 3
    e.changes.setFocus()
    QTest.keyClick(e.changes, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(e.changes, Qt.Key.Key_Delete)
    assert not win.doc.modified and win.doc.data == win.doc.base and e.canvas.hasFocus()


def test_an_unexpected_error_is_shown_and_written_down(win, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", win.unexpected)
    timer = QTimer(win, singleShot=True)
    timer.timeout.connect(lambda: 1 / 0)
    timer.start(0)
    assert wait(lambda: "errors.txt" in win.status.text())
    assert "ZeroDivisionError" in (tmp_path / "errors.txt").read_text(encoding="utf8")


def test_a_page_without_a_size_does_not_stop_the_others(win, tmp_path):
    path = tmp_path / "sizeless.pdf"
    with pikepdf.open(io.BytesIO(standard())) as pdf:
        pdf.pages[1].obj.CropBox = pikepdf.Array([400, 400, 600, 600])      # only a corner
        pdf.save(path)
    win.open(str(path))
    assert wait(lambda: not win.edit.thumb_queue)
    win.edit.canvas.go_to(1)
    QTest.qWait(50)
    win.edit.canvas.go_to(0)
    line = click(win, "March")
    win.edit.field.setText(line.text.replace("March", "April"))
    assert win.edit.finish()
    win.show_tab(3)
    assert wait(lambda: win.check.result) and win.check.result.clean


def test_an_unseen_space_at_the_end_does_not_get_in_the_way(win, tmp_path):
    path = tmp_path / "word.pdf"
    path.write_bytes(raw_pdf(b"BT /F1 12 Tf 40 200 Td (Built the main site ) Tj ET"))
    win.open(str(path))
    line = click(win, "main")
    f, end = win.edit.field, len("Built the main site")
    assert f.text() == "Built the main site "
    for _ in range(3):
        QTest.keyClick(f, Qt.Key.Key_End)
        assert f.caret() == end
    QTest.keyClick(f, Qt.Key.Key_Right)
    QTest.keyClick(f, Qt.Key.Key_End)
    assert f.caret() == end + 1
    QTest.keyClick(f, Qt.Key.Key_Home)
    QTest.keyClick(f, Qt.Key.Key_End, Qt.KeyboardModifier.ShiftModifier)
    assert f.span() == (0, end) and f.caret() == end
    c = win.edit.canvas
    q = c.quad(0, line, line.x1 - 0.2, line.x1).boundingRect().center()
    QTest.mouseClick(c.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(int(q.x()), int(q.y())))
    QTest.keyClicks(f, "s")
    QTest.keyClick(f, Qt.Key.Key_End)
    QTest.keyClicks(f, " ")
    QTest.keyClick(f, Qt.Key.Key_End)       # a space just typed counts, unlike the one of the file
    QTest.keyClicks(f, "x")
    assert f.text() == "Built the main sites x "
    for _ in range(2):
        QTest.keyClick(f, Qt.Key.Key_Backspace)
    assert f.text() == "Built the main sites " and win.edit.finish()
    assert win.doc.page_text(0).lines[0].text.strip() == "Built the main sites"


def test_the_page_stays_put_while_editing_and_saving(win):
    c = win.edit.canvas

    def where():
        QTest.qWait(30)
        return c.mapTo(win, QPoint(0, 0)), c.size()
    before = where()
    click(win, "March")
    assert where() == before
    QTest.keyClicks(win.edit.field, "x")
    assert where() == before
    assert win.edit.finish() and where() == before
    assert win.save() and where() == before


def test_the_date_set_by_saving_is_shown(win):
    line = click(win, "March")
    win.edit.field.setText(line.text.replace("March", "April"))
    assert win.edit.finish()
    win.show_tab(2)
    before = field(win, "Modified").text(1)
    assert win.save() and field(win, "Modified").text(1) == before      # saving alone changes none
    win.touch.setChecked(True)
    field(win, "Title").setText(1, "New")
    assert win.save()
    shown = field(win, "Modified").text(1)
    with pikepdf.open(win.doc.path) as pdf:
        saved = str(pdf.docinfo["/ModDate"])
    assert shown != before and saved[2:6] in shown and saved[10:12] + ":" + saved[12:14] in shown
    win.undo()
    win.undo()
    assert field(win, "Modified").text(1) == before


@pytest.mark.parametrize("room", [(0, 0, 1536, 816), (0, 0, 1366, 728), (0, 0, 1280, 672),
                                  (0, 0, 1024, 560), (1920, 40, 2560, 1400), (0, 0, 853, 432)])
def test_the_window_opens_inside_the_screen(room):
    from samesamepdf.ui.app import TITLE_BAR, first_place
    room = QRect(*room)
    place = first_place(room)
    assert room.contains(place) and place.top() - room.top() >= TITLE_BAR
    assert place.width() >= min(1320, room.width() - 24)


def test_the_window_opens_as_it_was_left(app, tmp_path):
    from samesamepdf.ui.app import Window
    store = QSettings(str(tmp_path / "w.ini"), QSettings.Format.IniFormat)
    first = Window(store)
    assert first.screen().availableGeometry().contains(first.geometry())
    first.show()
    first.resize(780, 540)
    first.close()
    store.sync()
    again = Window(QSettings(str(tmp_path / "w.ini"), QSettings.Format.IniFormat))
    assert (again.width(), again.height()) == (780, 540)
    again.close()


def modified_in_check(win) -> list:
    win.show_tab(3)
    assert wait(lambda: win.check.result)
    return [f for f in win.check.fields if f[0] == "Modified"]


def test_check_shows_the_date_that_was_saved(win):
    win.touch.setChecked(True)
    line = click(win, "March")
    win.edit.field.setText(line.text.replace("March", "April"))
    assert win.edit.finish() and modified_in_check(win)
    QTest.qWait(1100)
    assert win.save() and wait(lambda: win.check.result)     # while the check is on screen
    saved = win.doc.path.read_bytes()
    assert win.check.after == saved
    win.show_tab(1)
    QTest.qWait(1100)
    assert modified_in_check(win) and win.check.after == saved
    win.undo()
    win.redo()
    assert win.doc.result(touch_date=True) == saved


def test_check_leaves_the_date_alone_if_saving_does(win):
    line = click(win, "March")
    win.edit.field.setText(line.text.replace("March", "April"))
    assert win.edit.finish() and not modified_in_check(win)
    assert "the lines below" in win.check.summary.text()
    assert win.save() and win.check.after == win.doc.path.read_bytes()
    win.touch.setChecked(True)
    assert wait(lambda: win.check.result) and modified_in_check(win)


def test_the_app_starts_with_its_slow_parts_side_by_side(tmp_path):
    """In a process of its own: the real entry point opens a window and closes again."""
    code = ("import sys, runpy; from PySide6.QtCore import QSettings as S, QTimer\n"
            "import PySide6.QtWidgets as W\n"
            f"S.setPath(S.Format.IniFormat, S.Scope.UserScope, {str(tmp_path)!r})\n"
            "run = W.QApplication.exec\n"
            "def quit(*_):\n"
            "    QTimer.singleShot(300, W.QApplication.closeAllWindows); return run()\n"
            "W.QApplication.exec = quit; sys.argv = ['samesamepdf']\n"
            "runpy.run_module('samesamepdf', run_name='__main__')")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=240,
                          env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    assert done.returncode == 0, done.stderr


def test_changes_are_listed_in_the_order_of_the_page(win):
    e = win.edit
    for old, new in (("Left cell", "Left box"), ("March", "April")):    # the lower line first
        line = click(win, old)
        e.field.setText(line.text.replace(old, new))
        assert e.finish()
    said = [e.changes.item(i).text() for i in range(e.changes.count())]
    assert "April" in said[0] and "box" in said[1]


def test_an_edit_with_letters_in_the_wrong_place_is_taken_back(win, monkeypatch):
    from samesamepdf.ui import edit_view
    line = click(win, "March")
    win.edit.field.setText("Statement for April")
    assert win.edit.finish()
    monkeypatch.setattr(edit_view, "moved_wrongly", lambda *a: line.chars[:1])
    win.edit.check_now()
    assert not win.doc.modified and not win.doc.redo_stack
    assert "taken back" in win.status.text()


def test_a_frame_shows_which_row_the_keyboard_is_on(win):
    from samesamepdf.ui import theme
    click(win, "March")
    win.edit.field.setText("Statement for April (page one)")
    assert win.edit.finish()
    win.activateWindow()
    win.show_tab(3)
    assert wait(lambda: win.check.result) and rows(win)
    t = win.check.changes
    assert t.hasFocus() and t.currentItem()

    def framed(x):
        """Whether the frame passes through the middle of the row at some place."""
        place, image = t.visualItemRect(t.currentItem()), t.viewport().grab().toImage()
        scale = image.devicePixelRatio()
        seen = {image.pixelColor(round((x + d) * scale), round(place.center().y() * scale)).name()
                for d in range(-3, 3)}
        return theme.c["accent"].lower() in seen
    wide = t.viewport().width()
    assert framed(4) and framed(wide - 4)       # one frame around the row,
    assert not framed(t.columnWidth(0))         # and none around the first cell


def test_the_original_shows_while_a_key_is_held(win):
    click(win, "March")
    win.edit.field.setText("Statement for April")
    win.edit.finish()
    c = win.edit.canvas
    now = c.grab().toImage()
    QTest.keyPress(c, Qt.Key.Key_F8)
    assert c.showing_old and c.grab().toImage() != now
    QTest.keyRelease(c, Qt.Key.Key_F8)
    assert not c.showing_old and c.grab().toImage() == now


def test_go_to_page_and_open_at_the_top(win):
    e = win.edit
    e.page_box.setText("2")
    e._go_to_page()
    assert e.canvas.current == 1
    win.open(str(win.doc.path))
    assert e.canvas.verticalScrollBar().value() == 0 and e.page_box.text() == "1"


def test_save_is_offered_only_when_there_is_something_to_save(win):
    assert not win.save_btn.isEnabled() and win.save_more.isEnabled()
    click(win, "March")
    QTest.keyClicks(win.edit.field, "X")
    assert win.save_btn.isEnabled()


def test_program_starts_as_a_script_and_as_a_module(monkeypatch):
    """The packaged app runs __main__.py as a plain script, where relative imports fail."""
    import runpy

    from samesamepdf.ui import app
    started = []
    monkeypatch.setattr(app, "main", lambda: started.append(1) or 0)
    script = Path(app.__file__).parents[1] / "__main__.py"
    for start in (lambda: runpy.run_path(str(script), run_name="__main__"),
                  lambda: runpy.run_module("samesamepdf", run_name="__main__")):
        with pytest.raises(SystemExit) as done:
            start()
        assert done.value.code == 0
    assert len(started) == 2


def long_file(tmp_path, pages=4):
    data = Document(paragraphs()).data
    pdf = pikepdf.open(io.BytesIO(data))
    for _ in range(pages - 1):
        pdf.pages.append(pdf.pages[0])
    pdf.save(tmp_path / "long.pdf")
    return str(tmp_path / "long.pdf")


def test_keys_scroll_the_page(win, tmp_path):
    win.resize(900, 600)
    win.open(long_file(tmp_path, 12))
    c = win.edit.canvas
    bar = c.verticalScrollBar()
    assert c.hasFocus()
    step = c.viewport().height() - 48
    for key, mod, at in ((Qt.Key.Key_PageDown, 0, step), (Qt.Key.Key_Space, 0, 2 * step),
                         (Qt.Key.Key_Space, 1, step), (Qt.Key.Key_PageUp, 0, 0),
                         (Qt.Key.Key_End, 0, None), (Qt.Key.Key_Home, 0, 0)):
        QTest.keyClick(c, key, Qt.KeyboardModifier.ShiftModifier if mod
                       else Qt.KeyboardModifier.NoModifier)
        assert bar.value() == (bar.maximum() if at is None else min(at, bar.maximum())), key


def test_search_works_without_the_mouse(win, tmp_path):
    win.open(long_file(tmp_path))
    e = win.edit
    e.focus_find()
    QTest.keyClicks(e.find_field, "butter")
    e.find_wait.stop()
    e._find_begin()
    while e.todo:
        e._find_slice()
    assert e.count.text() == "1 of 4"
    QTest.keyClick(e.find_field, Qt.Key.Key_Return)
    assert e.count.text() == "2 of 4"
    QTest.keyClick(e.find_field, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert e.count.text() == "1 of 4"
    QTest.keyClick(e.find_field, Qt.Key.Key_Escape)
    assert e.canvas.hasFocus() and e.canvas.active is None
    QTest.keyClick(e.canvas, Qt.Key.Key_Return)
    assert e.field.selectedText() == "butter"


def test_saving_says_why_it_waits(win):
    click(win, "March")
    e = win.edit
    e.field.setText("Invoice 漢")
    e._typed()
    e._preview()
    assert not win.save() and "Not saved" in win.status.text() and win.level == "warn"
    assert e.canvas.active and e.canvas.draft
    QTest.keyClick(e.field, Qt.Key.Key_Escape)
    assert not win.save_btn.isEnabled()


def test_the_page_keeps_its_font_while_a_letter_is_missing(win):
    line = click(win, "March")
    e, c = win.edit, win.edit.canvas
    e.field.setText(line.text.replace("March", "M漢rch"))
    e._typed()
    e._preview()
    assert c.draft[1] == {"漢"} and c.preview
    assert len(c.edges()) == len(e.field.text()) + 1
    assert c.drawn() is None            # it must not stand in for the saved page
    win.grab()
    e.field.setText(line.text.replace("March", "April"))
    e._typed()
    e._preview()
    assert not c.draft and c.preview and e.bar.done.isEnabled()


def test_the_bar_does_not_hide_the_line_or_move(win, tmp_path):
    win.open(long_file(tmp_path))
    e, c = win.edit, win.edit.canvas
    win.resize(1000, 700)
    for text in ("The committee", "Eggs"):
        at = c.verticalScrollBar().value()
        click(win, text)
        assert c.verticalScrollBar().value() == at      # a click does not make the page jump
        QTest.qWait(10)
        place = e.bar.geometry()
        assert not place.intersects(c.area().toRect())
        QTest.keyClicks(e.field, "some more")
        e._preview()
        assert (e.bar.x(), e.bar.width()) == (place.x(), place.width())
        e.cancel()


def test_zooming_keeps_the_line_in_view(win):
    line = click(win, "March")
    c = win.edit.canvas
    for zoom in (3.0, 5.0, 0.8, 2.5):
        c.set_zoom(zoom)
        assert QRect(0, 0, c.viewport().width(), c.viewport().height()).contains(
            c._caret_line().p1().toPoint()), zoom
    assert c.line().text == line.text


def test_a_form_box_is_explained(win, tmp_path):
    pdf = pikepdf.open(io.BytesIO(raw_pdf(b"BT /F1 12 Tf 40 250 Td (Name) Tj ET")))
    box = pdf.make_indirect(pikepdf.Dictionary(
        Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget, FT=pikepdf.Name.Tx,
        T=pikepdf.String("name"), Rect=[100, 240, 300, 262]))
    pdf.pages[0].obj.Annots = pikepdf.Array([box])
    pdf.save(tmp_path / "form.pdf")
    win.open(str(tmp_path / "form.pdf"))
    c = win.edit.canvas
    o = c.origin(0)
    spot = QPoint(int(o.x() + 200 * c.scale), int(o.y() + 50 * c.scale))
    QTest.mouseClick(c.viewport(), Qt.MouseButton.LeftButton, pos=spot)
    assert "form box" in win.status.text() and win.level == "hint"


def test_check_lists_styles_and_shows_the_right_place(win, tmp_path):
    win.open(long_file(tmp_path, 1))
    e = win.edit
    line = click(win, "Bread")
    e.field.pick(0, 5)
    e.style_text("bold")
    e.finish()
    click(win, "Milk")
    e.field.setText("Milk and eggs")
    e._typed()
    e.finish()
    win.show_tab(3)
    for _ in range(200):
        QTest.qWait(10)
        if win.check.result:
            break
    tree = win.check.changes
    groups = {tree.topLevelItem(i).text(0): tree.topLevelItem(i)
              for i in range(tree.topLevelItemCount())}
    assert {"Text", "Bold and italic"} <= set(groups)
    tree.setCurrentItem(groups["Text"].child(0))
    milk = next(ln for ln in win.doc.page_text(0).lines if "Milk" in ln.text)
    assert win.check.compare.focus_box == pytest.approx(milk.bbox)
    tree.setCurrentItem(groups["Bold and italic"].child(0))
    assert win.check.compare.focus_box[1] == pytest.approx(line.bbox[1], abs=1)


def test_hundreds_of_changes_are_listed_a_few_at_a_time(win, tmp_path):
    """Laying out a long list in one go would hold up the window."""
    lines = b"".join(b"BT /F1 3 Tf %d %.1f Td (Total %d kg) Tj ET " % (
        10 + 78 * (i % 5), 290 - 4.4 * (i // 5), i) for i in range(320))
    path = tmp_path / "long.pdf"
    path.write_bytes(raw_pdf(lines))
    win.open(str(path))
    e = win.edit
    e.find_field.setText("kg")
    e.with_field.setText("lb")
    e.replace_all()
    assert e.changes.count() == 320
    assert not e.changes.visualItemRect(e.changes.item(319)).isValid()
    assert "kg became lb" in e.changes.item(0).text()
    assert wait(lambda: e.changes.visualItemRect(e.changes.item(319)).isValid())
    click(win, "Total 319 ")
    e.field.setText("Total 319 oz")
    e._typed()
    e.finish()
    assert wait(lambda: e.changes.verticalScrollBar().value() > 0)     # the newest is in view
    win.show_tab(3)
    assert wait(lambda: win.check.result)
    assert len(rows(win)) >= 64 and rows(win)[0][2].startswith("Total 0 lb")


def test_the_window_works_while_replace_all_waits(win, monkeypatch):
    """A page can take seconds, and Qt's progress box alone would sit still for all of them."""
    ticks = []
    timer = QTimer(interval=0, timeout=lambda: ticks.append(1))

    def slow(query, new, case, progress, pages, helpers, *_):
        timer.start()
        for _ in range(20):
            progress(0, 5)
        timer.stop()
        return 0, []
    monkeypatch.setattr(win.doc, "replace_all", slow)
    win.edit.find_field.setText("Milk")
    win.edit.replace_all()
    assert len(ticks) >= 15


def test_an_overlap_is_said_before_and_after(win, tmp_path):
    path = tmp_path / "row.pdf"
    path.write_bytes(raw_pdf(b"BT /F1 12 Tf 40 250 Td (Rent) Tj 100 0 Td (98.10) Tj ET"))
    win.open(str(path))
    click(win, "Rent")
    e = win.edit
    e.field.setText("Rent and heat and water and light")
    e._typed()
    e._preview()
    assert "runs into “98.10”" in e.message.text()
    e.finish()
    e.check_now()
    assert "runs into “98.10”" in win.status.text() and win.level == "warn"


def test_help_is_one_click_away(win, monkeypatch):
    from samesamepdf.ui import help as page
    win.help_btn.click()
    box = win.findChild(page.Help)
    assert box.isVisible() and box.pages.currentIndex() == 0
    win.show_help(1)
    assert len(win.findChildren(page.Help)) == 1 and box.pages.currentIndex() == 1
    said = {w.text() for w in box.pages.currentWidget().findChildren(QLabel)}
    assert {"Ctrl+G", "Hold F8", "Move extra words down"} <= said
    box.tabs.button(2).click()
    said = " ".join(w.text() for w in box.pages.currentWidget().findChildren(QLabel))
    assert "Akhil Dara" in said and "Version 1" in said and "without any warranty" in said
    # Nothing is opened before somebody asks for it, and then only the project's own pages.
    opened = []
    monkeypatch.setattr(page.QDesktopServices, "openUrl", lambda u: opened.append(u.toString()))
    for b in box.findChildren(type(box.close_btn)):
        if b is not box.close_btn:
            b.click()
    assert len(opened) == 5 and all(u.startswith((page.HOME, page.SUPPORT)) for u in opened)
    box.close()


def test_help_before_a_file_is_open(app, tmp_path):
    w = Window(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    w.show()
    w.activateWindow()
    assert QTest.qWaitForWindowActive(w)
    QTest.keyClick(w, Qt.Key.Key_F1)
    box = next(b for b in w.findChildren(QWidget) if b.windowTitle() == "Help")
    assert w.help_btn.isVisible() and box.isVisible()
    box.close()
    w.close()


def test_metadata_that_cannot_be_read_is_not_called_empty(win, tmp_path):
    from test_real_cases import FONT, PAGE, TEXT, handmade, stream
    path = tmp_path / "broken.pdf"
    path.write_bytes(handmade(b"<</Type/Catalog/Pages 2 0 R/Metadata 6 0 R>>",
                              b"<</Type/Pages/Count 1/Kids[3 0 R]>>", PAGE, TEXT, FONT,
                              stream(b"<x:xmpmeta><dc:title>No prefix</dc:title></x:xmpmeta>",
                                     b"/Type/Metadata/Subtype/XML")))
    win.open(str(path))
    win.show_tab(2)
    assert "not readable" in win.meta.message.text()
    M.add_field(win.doc, "Title", "Old")
    win.meta.reload()
    title = field(win, "Title")
    assert title.data(1, ROLE + 1) is None and title.data(2, ROLE + 1) == "Not readable"
    before = win.doc.data
    title.setText(1, "New title")
    assert M.read(win.doc).info_text()["Title"] == "New title" and win.doc.data != before


# -- files that mean harm

def with_info(tmp_path, name="odd.pdf", **info):
    pdf = pikepdf.open(io.BytesIO(standard()))
    for k, v in info.items():
        pdf.docinfo[f"/{k}"] = v
    pdf.save(tmp_path / name)
    return tmp_path / name


def test_text_of_a_file_is_never_taken_for_html(win, tmp_path):
    from samesamepdf.ui.widgets import tip
    evil = '<img src="file://host/share/x.png">Title & more'
    assert "<img" not in tip(evil) and "&lt;img" in tip(evil) and "&amp; more" in tip(evil)
    assert tip("Plain text") == "Plain text" and tip("") == "" and tip(None) == ""
    assert len(tip("word " * 5000)) < 2000
    win.open(str(with_info(tmp_path, Title=evil)))
    win.show_tab(2)
    t = win.meta.table
    tips = [t.topLevelItem(g).child(i).toolTip(c) for g in range(t.topLevelItemCount())
            for i in range(t.topLevelItem(g).childCount()) for c in range(3)]
    assert any("&lt;img" in s for s in tips) and not any("<img" in s for s in tips)


def test_exported_values_are_not_formulas(win, tmp_path):
    import csv
    win.open(str(with_info(tmp_path, Title='=HYPERLINK("http://x")', Subject="-1+1", Author="Ann")))
    win.meta.export_to(str(tmp_path / "m.csv"))
    rows = list(csv.reader((tmp_path / "m.csv").open(encoding="utf-8-sig", newline="")))
    cells = [c for r in rows for c in r]
    assert "'=HYPERLINK(\"http://x\")" in cells and "'-1+1" in cells and "Ann" in cells


def test_a_value_too_long_for_its_cell_is_left_alone(win, tmp_path):
    win.open(str(with_info(tmp_path, Title="long " * 9000)))
    win.show_tab(2)
    m = win.meta
    it = next(m.table.topLevelItem(0).child(i) for i in range(9)
              if m.table.topLevelItem(0).child(i).text(0) == "Title")
    assert len(it.text(1)) < 21_000
    m._edit_value(it, m.rows[it.data(0, Qt.ItemDataRole.UserRole)])
    assert "too long to edit" in m.message.text() and not win.doc.modified
    assert m.table.state() != m.table.State.EditingState


def test_thumbnails_are_drawn_where_somebody_looks(win, tmp_path):
    from samesamepdf.ui.edit_view import THUMBS_NEAR
    pdf = pikepdf.new()
    for _ in range(400):
        pdf.add_blank_page(page_size=(200, 200))
    pdf.save(tmp_path / "many.pdf")
    win.open(str(tmp_path / "many.pdf"))
    e = win.edit

    def rest():
        while e.thumb_timer.isActive():
            e._next_thumb()
    rest()
    assert len(e.thumbs_drawn) <= THUMBS_NEAR + 1 + 30 and 399 not in e.thumbs_drawn
    e.canvas.go_to(399)
    e.thumb_timer.start()
    rest()
    assert 399 in e.thumbs_drawn and len(e.thumbs_drawn) + len(e.thumb_queue) == 400


def test_a_poster_is_shown_at_its_size(win):
    from samesamepdf import render
    from samesamepdf.ui.canvas import to_pixmap
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(14_400, 14_400))
    buf = io.BytesIO()
    pdf.save(buf)
    pic = to_pixmap(render.open_pdf(buf.getvalue())[0], 2.0, 1.0)
    assert pic.width() * pic.height() <= render.MOST_PIXELS * 1.01
    assert abs(pic.deviceIndependentSize().width() - 28_800) < 10


def other_file(win, tmp_path, data: bytes):
    c = win.check
    win.show_tab(3)
    c.compare_with(("other.pdf", data))
    while c.timer.isActive():
        c._advance()
    return c


def test_files_that_cannot_be_compared_are_not_called_the_same(win, tmp_path):
    pdf = pikepdf.open(io.BytesIO(win.doc.base))
    pdf.add_blank_page()
    buf = io.BytesIO()
    pdf.save(buf)
    c = other_file(win, tmp_path, buf.getvalue())
    assert "Not compared" in c.values[0].text() and "Not compared" in c.values[1].text()
    assert "pages were not compared" in c.summary.text() and "same" not in c.summary.text()


def test_unreadable_metadata_counts_as_a_difference(win, tmp_path):
    path = tmp_path / "x.pdf"
    path.write_bytes(with_xmp(standard()))
    win.open(str(path))
    data = path.read_bytes()
    broken = data.replace(b"</rdf:RDF>", b"</rdf:XXX>")
    assert broken != data
    c = other_file(win, tmp_path, broken)
    assert "not readable" in c.summary.text() and "the same" not in c.summary.text()


def test_no_edit_is_saved_before_it_was_checked(win, monkeypatch):
    from samesamepdf.ui import edit_view
    before = Path(win.doc.path).read_bytes()
    first = itertools.count()
    monkeypatch.setattr(edit_view, "moved_wrongly", lambda page, lines, *_:
                        lines[0].chars[:1] if next(first) == 0 else [])
    click(win, "March")
    win.edit.field.setText("Statement for April (page one)")
    win.edit._typed()
    win.edit._preview()
    assert not win.save()
    assert "taken back" in win.status.text() and Path(win.doc.path).read_bytes() == before


def test_an_edit_on_shared_content_is_checked_on_every_page(win, tmp_path):
    pdf = pikepdf.open(io.BytesIO(standard()))
    pdf.pages[1].obj.Contents = pdf.pages[0].obj.Contents
    pdf.save(tmp_path / "shared.pdf")
    win.open(str(tmp_path / "shared.pdf"))
    click(win, "March")
    win.edit.field.setText("Statement for April (page one)")
    win.edit.finish()
    assert list(win.edit.unchecked[-1]) == [1]
    win.edit.check_now()
    assert "also" in win.status.text() or "changes there too" in win.status.text()


def test_replacing_text_in_a_signed_file_asks_first(win, tmp_path, monkeypatch):
    from samesamepdf.ui import widgets
    pdf = pikepdf.open(io.BytesIO(standard()))
    sig = pikepdf.Dictionary(Type=pikepdf.Name.Sig, Name="Ann", ByteRange=[0, 1, 2, 3])
    pdf.Root.AcroForm = pikepdf.Dictionary(Fields=[pdf.make_indirect(
        pikepdf.Dictionary(FT=pikepdf.Name.Sig, T="S", V=sig))])
    pdf.save(tmp_path / "signed.pdf")
    win.open(str(tmp_path / "signed.pdf"))
    assert "does not verify" in win.edit.banner.text()
    asked = []
    monkeypatch.setattr(widgets.QMessageBox, "warning", lambda *a: asked.append(a))
    e = win.edit
    e.find_field.setText("page")
    e._find_now()
    e.with_field.setText("sheet")
    e.replace_all()
    e.find_next()
    e.replace_one()
    assert len(asked) == 2 and not win.doc.modified


def test_replacing_a_header_that_every_page_draws(win, tmp_path):
    path = tmp_path / "letter.pdf"
    path.write_bytes(letterhead())
    win.open(str(path))
    e = win.edit
    e.find_field.setText("report")
    assert wait(lambda: not e.looking and "of 4" in e.count.text())
    e.with_field.setText("reports")
    e.replace_all()
    assert "Replaced 4 on 4 pages." in e.find_message.text()
    assert {win.doc.page_text(p).lines[0].text for p in range(4)} == {"Draft reports"}
    win.show_tab(3)
    assert wait(lambda: win.check.result)
    assert win.check.summary.text().startswith("Only what you edited is different")


def test_one_replacement_in_a_shared_header_is_done_for_all_pages(win, tmp_path):
    path = tmp_path / "letter.pdf"
    path.write_bytes(letterhead())
    win.open(str(path))
    e = win.edit
    e.find_field.setText("Draft")
    e.with_field.setText("Final")
    assert wait(lambda: not e.looking and "of 4" in e.count.text())
    e.replace_one()
    assert wait(lambda: not e.looking) and e.count.text() == "No matches"
    e.replace_one()
    assert win.doc.page_text(3).lines[0].text == "Final report"


def test_a_page_that_reads_differently_elsewhere_is_found(win, tmp_path):
    path = tmp_path / "read.pdf"
    path.write_bytes(raw_pdf(b"BT /F1 12 Tf 40 250 Td (Signed by ) Tj /Span <</ActualText (X)>> "
                             b"BDC (Alice) Tj EMC ( Smith) Tj ET"))
    win.open(str(path))
    win.edit.find_field.setText("Alice Smith")
    assert wait(lambda: not win.edit.looking and win.edit.hits)


def test_a_report_does_not_claim_what_was_not_compared(win, tmp_path):
    win.show_tab(3)
    c = win.check
    c.compare_with(("three.pdf", letterhead(3)))
    assert wait(lambda: c.result) and not c.result.compared
    c.write_report(tmp_path / "r.html")
    page = (tmp_path / "r.html").read_text(encoding="utf8")
    assert "All text reads the same" not in page and "Not compared." in page


def test_every_kind_of_edit_says_that_shared_text_changed_elsewhere(win, tmp_path):
    path = tmp_path / "letter.pdf"
    path.write_bytes(letterhead(4, contents=True))
    win.open(str(path))
    e = win.edit
    say = "drawn on page 2, 3, 4"
    e.select(0, 1)
    e.field.setText("Body of the page")
    e.finish()
    assert wait(lambda: say in win.status.text())
    win.undo()
    e.find_field.setText("Body")
    e.with_field.setText("Text")
    assert wait(lambda: not e.looking and e.at)
    e.replace_one()
    assert wait(lambda: say in win.status.text())
    assert wait(lambda: not e.thumb_queue) and {0, 1, 2, 3} <= e.thumbed | set(e.doc.state.touched)


def test_replace_all_says_where_an_added_letter_comes_from(win, tmp_path):
    if not ARIAL.exists():
        pytest.skip("needs Arial")
    path = tmp_path / "a.pdf"
    path.write_bytes(arial_pdf("Total for the year", "word"))
    win.open(str(path))
    e = win.edit
    e.find_field.setText("Total")
    e.with_field.setText("Quiz")
    QTest.qWait(300)
    e.replace_all()
    said = e.find_message.text()
    assert said.startswith("Replaced 1 on 1 page. Added “Q”") and said.endswith("version of the font.")


def test_check_names_the_other_pages_that_draw_the_same_text(win, tmp_path):
    path = tmp_path / "shared.pdf"
    path.write_bytes(letterhead(3))
    win.open(str(path))
    win.doc.edit_text(0, 0, "Final report")
    win.edit.reload()
    win.show_tab(3)
    assert wait(lambda: win.check.summary.text().startswith("Only what you edited"))
    assert "Pages 2, 3 use the same text" in win.check.summary.text()


def test_replace_all_leaves_a_line_that_other_pages_share_in_part(win, tmp_path):
    path = tmp_path / "invoices.pdf"
    path.write_bytes(invoices())
    win.open(str(path))
    e = win.edit
    e.find_field.setText("Invoice 2024")
    e.with_field.setText("Bill 2025")
    assert wait(lambda: not e.looking and e.hits)
    e.replace_all()
    said = e.find_message.text()
    assert said.startswith("Nothing was replaced. 3 lines could not be changed")
    assert "also used on page 2" in said and not win.doc.modified


def test_search_says_which_pages_it_could_not_read(win, monkeypatch):
    monkeypatch.setattr(Document, "not_read", lambda self: [0, 3])
    e = win.edit
    e.find_field.setText("nothing like this")
    assert wait(lambda: "The text of pages 1, 4 cannot be read" in e.find_message.text())


def show(win, tmp_path, data):
    path = tmp_path / "b.pdf"
    path.write_bytes(data)
    win.open(str(path))
    QTest.qWait(30)
    return win.edit


def press_at(win, line):
    """Click the middle of a line, whether or not it can be edited."""
    c = win.edit.canvas
    q = c.quad(0, line, line.x0, line.x1).boundingRect().center().toPoint()
    QTest.mouseMove(c.viewport(), q)
    QTest.mouseClick(c.viewport(), Qt.MouseButton.LeftButton, pos=q)


def test_a_scan_says_what_can_be_done_with_it(win, tmp_path):
    e = show(win, tmp_path, scanned())
    assert "probably scans" in e.hint.text() and "Metadata" in e.hint.text()
    press_at(win, win.doc.page_text(0).lines[0])
    assert e.canvas.active is None and e.canvas.hover is None
    assert "picture of text" in win.status.text()
    for key in (Qt.Key.Key_Return, Qt.Key.Key_X):       # to begin with the keyboard, to type
        e.status.emit("", "muted")
        e.canvas.setFocus()
        QTest.keyClick(e.canvas, key)
        assert e.canvas.active is None and "picture of text" in win.status.text()
    e.find_field.setText("March")
    e._find_now()
    assert e.count.text() == "1 of 1"                   # it can still be searched


def test_real_text_on_a_scan_can_be_edited(win, tmp_path):
    with pikepdf.open(io.BytesIO(scanned())) as pdf:
        page, out = pdf.pages[0], io.BytesIO()
        page.Resources.Font.F9 = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica))
        page.contents_add(b"BT 0 Tr /F9 12 Tf 1 0 0 1 60 60 Tm (Received) Tj ET")
        pdf.save(out)
    e = show(win, tmp_path, out.getvalue())
    assert "Click any text" in e.hint.text()
    e.canvas.setFocus()
    QTest.keyClick(e.canvas, Qt.Key.Key_Return)
    assert e.field.text() == "Received"
    QTest.keyClick(e.field, Qt.Key.Key_Tab)             # there is nothing else to go to
    assert e.field.text() == "Received"


def boxes(monkeypatch, press):
    """Answer the program's own questions with the button of this name; returns what they said."""
    said = []

    def run(box):
        said.append(box.text())
        b = next(b for b in box.buttons() if b.text().replace("&", "") == press)
        b.click()
        return 0
    monkeypatch.setattr(QMessageBox, "exec", run)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: next(
        b for b in box.buttons() if b.text().replace("&", "") == press))
    return said


def test_a_file_changed_by_another_program_is_not_overwritten_unasked(win, monkeypatch):
    path = Path(win.doc.path)
    click(win, "March")
    win.edit.field.setText("Statement for April")
    assert win.edit.finish()
    theirs = path.read_bytes() + b"\n% another program"
    path.write_bytes(theirs)
    said = boxes(monkeypatch, "Cancel")
    assert not win.save() and path.read_bytes() == theirs and win.doc.modified
    assert "another program" in said[0]
    said = boxes(monkeypatch, "Replace it")
    assert win.save() and path.read_bytes() != theirs and len(said) == 1
    click(win, "April")
    win.edit.field.setText("Statement for May")
    assert win.edit.finish() and win.save() and len(said) == 1      # its own saving is known


def test_a_file_that_was_only_touched_is_saved_without_a_question(win, monkeypatch):
    path = Path(win.doc.path)
    click(win, "March")
    win.edit.field.setText("Statement for April")
    assert win.edit.finish()
    os.utime(path, (1, 1))
    said = boxes(monkeypatch, "Cancel")
    assert win.save() and not said


def test_undo_shows_what_it_changed(win, tmp_path):
    e = show(win, tmp_path, invoices(("2021", "2022", "2023", "2024", "2025", "2026")))
    c = e.canvas
    line = next(ln for ln in win.doc.page_text(0).lines if ln.text.strip())
    e.select(0, line.index)
    e.field.setText(line.text + "s")
    assert e.finish()
    c.verticalScrollBar().setValue(c.verticalScrollBar().maximum())
    assert c.current > 0
    win.undo()
    assert c.current == 0 and c.flash and c.flash[0] == 0
    assert win.status.text() == "Undone on page 1."
    win.show_tab(2)
    win.redo()
    assert win.status.text() == "Done again on page 1." and win.stack.currentWidget() is win.meta
    assert win.meta._do(M.add_field, "Title", "Another title")
    win.undo()
    assert win.status.text() == "Undone: Add Title."


def test_letters_that_look_bold_show_as_bold(win, tmp_path):
    sample = Path(__file__).with_name("data") / "bold-as-shapes.pdf"
    e = show(win, tmp_path, sample.read_bytes())
    bold = next(ln for ln in win.doc.page_text(0).lines
                if ln.chars[0].op.unseen and ln.chars[0] not in win.doc.pictured(0))
    e.select(0, bold.index)
    b = e.bar.styles["bold"]
    assert b.isChecked() and not b.isEnabled() and "drawn" in b.toolTip()
    before = win.doc.data
    e.style_text("bold")                    # Ctrl+B
    assert win.doc.data == before and "drawn" in e.message.text()


def test_a_refused_letter_comes_with_a_way_out(win):
    line = click(win, "March")
    e = win.edit
    e.field.setText(line.text[:8] + "ż")
    e._typed()
    e._preview()
    assert "“ż”" in e.message.text() and "Word the text without it." in e.message.text()
    assert not e.bar.tight                  # that was about the text before
    one = e.message.fontMetrics().height() + 2 * e.message.inset
    assert e.message.height() < 2 * one     # no empty room around one line of text


def test_recent_files_can_be_opened_while_one_is_open(win, tmp_path):
    first = win.doc.path
    assert not win.open_more.isVisible()
    show(win, tmp_path, standard())
    assert win.open_more.isVisible()
    win.recent_menu.aboutToShow.emit()
    names = [a.text() for a in win.recent_menu.actions()]
    assert names == [first.name]
    win.recent_menu.actions()[0].trigger()
    assert win.doc.path == first


def test_the_whole_page_can_be_fitted(win):
    c = win.edit.canvas
    c.set_zoom("page")
    room, (w, h) = c.viewport().size(), c.sizes[0]
    assert h * c.scale <= room.height() and w * c.scale <= room.width()
    win.resize(win.width(), win.height() - 60)
    QTest.qWait(20)
    assert h * c.scale <= c.viewport().height()     # it goes on fitting
    names = [a.text() for a in win.edit.zoom_menu.actions() if a.text()]
    assert names[:2] == ["Fit page width\tCtrl+0", "Fit whole page"] and "100%" in names
    next(a for a in win.edit.zoom_menu.actions() if a.text() == "100%").trigger()
    assert c.zoom == 1 and win.edit.zoom_btn.text() == "100%"


def test_messages_are_announced_to_screen_readers(win, monkeypatch):
    from samesamepdf.ui import widgets
    said = []
    monkeypatch.setattr(widgets.QAccessible, "isActive", lambda: True)
    monkeypatch.setattr(widgets.QAccessible, "updateAccessibility",
                        lambda e: said.append((e.message(), e.politeness())))
    kinds = widgets.QAccessible.AnnouncementPoliteness
    win.say("Saved.", "ok")
    win.say("")
    win.edit.find_message.say("It failed.", "error")
    win.edit.find_message.say("It failed.", "error")
    assert said == [("Saved.", kinds.Polite), ("It failed.", kinds.Assertive)]


def test_the_modified_date_explains_itself(win, tmp_path):
    show(win, tmp_path, with_xmp(standard()))
    win.show_tab(2)
    win.touch.setChecked(True)

    def pick(name):
        win.say("")
        win.meta.table.setCurrentItem(field(win, name), 1)
    pick("Modified")
    assert "Saving sets this date" in win.status.text()
    pick("Title")
    assert not win.status.text()
    win.touch.setChecked(False)
    pick("Modified")
    assert not win.status.text()


def test_ctrl_h_goes_to_the_replacement(win):
    e = win.edit
    e.focus_replace()
    e.find_field.setText("page")
    assert e.finder.isVisibleTo(e)
    seen = []
    e.with_field.setFocus = lambda: seen.append(1)
    e.focus_replace()
    assert seen


def test_recent_files_keep_their_full_path(win, tmp_path, monkeypatch):
    """A name from the command line means another file, or none, once the folder is another."""
    (tmp_path / "from here.pdf").write_bytes(standard())
    monkeypatch.chdir(tmp_path)
    win.open("from here.pdf")
    assert win.doc.path == tmp_path / "from here.pdf"
    monkeypatch.chdir(tmp_path.parent)
    assert Path(win._recent()[0]) == tmp_path / "from here.pdf"


def test_recent_files_list_each_file_once_and_saved_copies_too(win, tmp_path):
    path = tmp_path / "Some file.pdf"
    path.write_bytes(standard())
    win.open(str(path))
    win.open(str(path).replace("\\", "/").upper())
    assert [Path(p).name.lower() for p in win._opened()].count("some file.pdf") == 1
    click(win, "March")
    win.edit.field.setText("April")
    assert win.save(str(tmp_path / "copy.pdf"))
    assert Path(win._opened()[0]) == tmp_path / "copy.pdf" == win.doc.path
    assert "some file.pdf" in [Path(p).name.lower() for p in win._others()]


def test_recent_files_on_a_missing_drive_come_back(win, tmp_path):
    away = tmp_path / "away.pdf"
    win.settings.setValue("recent", [str(away)])
    show(win, tmp_path, standard())
    assert str(away) not in win._recent()
    away.write_bytes(standard())
    assert str(away) in win._recent()


def crash(win):
    """End a window the way a power cut does: nothing is tidied up."""
    win.keeper.write()
    win.keeper.job.join()
    kept = win.keeper.file
    win.keeper.lock.unlock()
    win.keeper.timer.stop()
    win.keeper.doc = win.keeper.file = None
    win.doc = None
    return kept


def change_a_line(win, text="Statement for April"):
    click(win, "March")
    win.edit.field.selectAll()
    QTest.keyClicks(win.edit.field, text)
    assert win.edit.finish()


def test_unsaved_changes_survive_a_crash(win, monkeypatch):
    settings, path, k = win.settings, win.doc.path, win.keeper
    assert not k.timer.isActive()
    change_a_line(win)
    assert k.timer.isActive()
    wanted = win.doc.data
    other = Window(settings)
    k.write()
    k.job.join()
    assert not other.keeper.left()              # that window is still open
    kept = crash(win)
    w = Window(settings)
    w.show()
    try:
        texts = [x.text() for x in w.start.kept.findChildren(Elided)]
        assert len(texts) == 1 and texts[0].startswith("a.pdf, today at ")
        restore, delete = w.start.kept.findChildren(QPushButton)
        assert restore.accessibleName() == "Restore the changes to a.pdf"
        restore.click()
        assert w.doc.path == path and w.doc.data == wanted and w.save_btn.isEnabled()
        assert "are back" in w.status.text() and w.keeper.file == kept and kept.exists()
        assert w.save() and not kept.exists()
        assert "April" in Document.open(path).page_text(0).lines[0].text
    finally:
        w.doc = None
        w.close()
        other.close()


@pytest.mark.parametrize("answer", ["Restore them", "Delete them", "Cancel"])
def test_opening_a_file_asks_about_its_unsaved_changes(win, monkeypatch, answer):
    settings, path = win.settings, win.doc.path
    change_a_line(win)
    kept = crash(win)
    seen = boxes(monkeypatch, answer)
    w = Window(settings)
    w.show()
    try:
        w.open(str(path))
        assert len(seen) == 1 and "a.pdf" in seen[0]
        if answer == "Cancel":
            assert w.doc is None and kept.exists()
        else:
            assert ("April" in w.doc.page_text(0).lines[0].text) == (answer == "Restore them")
            assert kept.exists() == (answer == "Restore them")
    finally:
        w.doc = None
        w.close()


def test_nothing_is_kept_once_the_changes_are_gone(win, monkeypatch):
    k = win.keeper

    def empty():        # a virus scanner can put a file of its own there for a moment
        return wait(lambda: not list(k.folder.iterdir()), 5)

    def keep():
        change_a_line(win)
        k.write()
        k.job.join()
        assert k.file.exists()
        return k.file
    file = keep()
    win.undo()
    assert not file.exists() and empty()
    file = keep()
    boxes(monkeypatch, "Discard changes")
    win.open(str(win.doc.path))
    assert not file.exists() and not win.doc.modified
    file = keep()
    assert win.close() and empty()


def test_a_place_that_cannot_be_written_does_not_stop_the_work(win, tmp_path):
    (tmp_path / "taken").write_text("a file, not a folder")
    win.keeper.folder = tmp_path / "taken"
    change_a_line(win)
    win.keeper.write()
    assert win.keeper.file is None and win.doc.modified and win.keeper.left() == []


def test_changes_to_a_missing_file_say_so(win, tmp_path):
    settings, path = win.settings, win.doc.path
    change_a_line(win)
    kept = crash(win)
    path.unlink()
    w = Window(settings)
    w.show()
    try:
        w.start.kept.findChildren(QPushButton)[0].click()
        assert w.doc is None and "a.pdf is not there" in w.start.message.text()
        assert kept.exists()
    finally:
        w.close()


def test_deleting_unsaved_changes_asks_first(win, monkeypatch):
    settings = win.settings
    change_a_line(win)
    kept = crash(win)
    w = Window(settings)
    w.show()
    try:
        for answer, there in (("Keep them", True), ("Delete them", False)):
            said = boxes(monkeypatch, answer)
            w.start.kept.findChildren(QPushButton)[1].click()
            assert "a.pdf" in said[0] and kept.exists() == there
            assert w.start.kept.isVisible() == there
    finally:
        w.close()


@pytest.fixture
def no_fonts(monkeypatch):
    """No complete copy of any font, so a letter that the file lacks is refused."""
    monkeypatch.setattr(fonts, "_known", {})
    monkeypatch.setattr(fonts, "installed_faces", lambda family: [])
    monkeypatch.setattr(fonts, "_own_fonts", lambda: {})


@pytest.mark.skipif(not ARIAL.exists(), reason="needs Arial")
@pytest.mark.parametrize("typed", ["9", "99 9", " 9"])
def test_a_line_whose_only_letters_are_refused_can_be_drawn(win, tmp_path, no_fonts, typed):
    """Nothing visible is left of the line then, and drawing it must not fail over and over."""
    show(win, tmp_path, arial_pdf("6", "word"))
    click(win, "6")
    f = win.edit.field
    f.selectAll()
    QTest.keyClicks(f, typed)
    QTest.qWait(80)
    assert "“9”" in win.edit.message.text() and win.edit.canvas.draft
    win.edit.canvas.grab()
    QTest.keyClick(f, Qt.Key.Key_Escape)
    assert not win.doc.modified and not win.edit.canvas.active


def test_an_error_while_drawing_is_told_once_and_does_not_block(win, monkeypatch):
    c, told = win.edit.canvas, []
    monkeypatch.setattr(sys, "excepthook", lambda *e: told.append(e))
    click(win, "March")
    with monkeypatch.context() as m:
        m.setattr(c, "edges", lambda: [][0])
        for _ in range(4):
            c.viewport().repaint()
            QTest.qWait(20)
        assert len(told) == 1 and told[0][0] is IndexError
    QTest.qWait(20)
    c.viewport().repaint()
    QTest.keyClicks(win.edit.field, "X")
    assert win.edit.finish() and win.doc.modified and len(told) == 1


@pytest.mark.skipif(not ARIAL.exists(), reason="needs Arial")
def test_typing_never_goes_into_another_line_than_the_one_clicked(win, tmp_path, no_fonts):
    with pikepdf.open(io.BytesIO(arial_pdf("Total 2024", "word"))) as pdf:
        page = pdf.pages[0]
        page.Contents = pdf.make_stream(page.Contents.read_bytes()
                                        + b" " + page.Contents.read_bytes().replace(b"150", b"90"))
        buf = io.BytesIO()
        pdf.save(buf)
    show(win, tmp_path, buf.getvalue())
    e, c = win.edit, win.edit.canvas
    first, second = win.doc.page_text(0).lines

    def press(line):
        q = c.quad(0, line, line.x0, line.x0 + 1).boundingRect().center()
        QTest.mouseClick(c.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(int(q.x()), int(q.y())))
    press(first)
    e.field.setText("Total Q")
    press(second)
    assert c.active == (0, first.index) and "Finish this line first" in e.message.text()
    press(second)
    assert e.message.text().count("Finish this line first") == 1 and "“Q”" in e.message.text()
    e.canvas.setFocus()
    QTest.keyClicks(c, "42")
    assert e.field.text() == "Total Q" and "Finish the marked line first" in win.status.text()
    QTest.keyClick(c, Qt.Key.Key_Escape)
    assert not c.active and not win.doc.modified
    press(second)
    assert c.active == (0, second.index)
    e.cancel()


def test_imitated_bold_is_not_called_missing(win):
    win.open(str(Path(__file__).parent / "data" / "bold-as-shapes.pdf"))
    line = click(win, "Room 12")
    why = win.doc.can_style(0, line.index, 0, 4, bold=True)
    assert "drawn as shapes" in why and "This PDF has no bold" not in why
    win.edit.cancel()


def test_the_table_border_that_a_line_crosses_is_named(win, tmp_path):
    show(win, tmp_path, raw_pdf(b"BT /F1 12 Tf 60 100 Td (1,250.00) Tj ET 130 90 1 30 re f"))
    click(win, "1,250")
    win.edit.field.setText("987,654,321.00")
    win.edit._preview()
    assert win.edit.message.text() == "This now crosses the border beside it. Shorten it."
    assert win.edit.finish()
    win.edit.check_now()
    assert win.status.text() == "The line you just changed crosses the border beside it."


def test_undo_works_right_after_replacing_all(win):
    e = win.edit
    e.find_field.setText("March")
    assert wait(lambda: e.hits and not e.looking)
    e.with_field.setText("April")
    e.all_btn.setFocus()
    e.replace_all()
    assert win.doc.modified and e.canvas.hasFocus()
    QTest.keyClick(e.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert not win.doc.modified
    win.redo()
    e.page_box.setFocus()
    QTest.keyClick(e.page_box, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert not win.doc.modified
    win.redo()
    assert win.doc.modified
    # Also from the page number, where there is never any typing worth undoing.
    e.page_box.setFocus()
    e.page_box.insert("1")
    for where, taken in ((e.page_box, False), (e.with_field, True)):
        where.setFocus()
        if taken:
            QTest.keyClicks(where, "x")
        k = QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_Z,
                      Qt.KeyboardModifier.ControlModifier)
        k.ignore()
        QApplication.sendEvent(where, k)
        assert k.isAccepted() is taken
    e.page_box.setFocus()
    QTest.keyClick(e.page_box, Qt.Key.Key_Escape)
    assert e.canvas.hasFocus() and e.page_box.text() == "1"


def test_the_list_of_matches_follows_the_current_one(win, tmp_path):
    lines = b" ".join(b"BT /F1 6 Tf %d %d Td (word %d) Tj ET" % (20 + 60 * (i % 6), 190 - 3 * (i // 6), i)
                      for i in range(330))
    e = show(win, tmp_path, raw_pdf(lines))
    e.find_field.setText("word")
    assert wait(lambda: e.hits and not e.looking)
    assert e.results.count() == 200 and e.results.currentRow() == 0

    def fits():
        h = e.results.currentItem().data(Qt.ItemDataRole.UserRole)
        assert h == e.at and e.results.visualItemRect(e.results.currentItem()).intersects(
            e.results.viewport().rect())
    for _ in range(205):
        e.find_next()
    assert e.count.text() == "206 of 330"
    fits()
    e.find_next(-1)
    fits()
    for _ in range(206):
        e.find_next(-1)
    assert e.count.text() == "329 of 330"       # around the start and on from the end
    fits()


def test_help_fits_on_a_small_screen(win, monkeypatch):
    from samesamepdf.ui import help as page
    monkeypatch.setattr(QScreen, "availableGeometry", lambda _: QRect(0, 0, 853, 432))
    box = page.Help(win)
    box.show()
    QTest.qWait(30)
    assert box.width() <= 853 and box.height() <= 432
    for i in range(3):
        box.turn_to(i)
        assert box.rect().contains(box.close_btn.geometry())
        QTest.qWait(30)
        area = box.findChild(QScrollArea)
        assert area.horizontalScrollBar().maximum() == 0        # the words wrap
    box.close()


def test_a_line_that_is_as_it_was_is_no_change(win):
    line = click(win, "March")
    win.edit.field.setText("Something else")
    assert win.edit.finish() and win.edit.changes.count() == 1
    click(win, "Something else")
    win.edit.field.setText(line.text)
    assert win.edit.finish()
    assert win.edit.changes.count() == 0 and win.edit.changes_title.text() == "Changes"
    win.undo()
    assert win.edit.changes.count() == 1


def test_what_an_import_would_do_follows_the_file(win, tmp_path):
    other = Document(with_xmp(standard()))
    M.set_field(other, next(r for r in M.rows(M.read(other)) if r.key == "Author"), "Bo")
    other.save(tmp_path / "other.pdf")
    m = win.meta
    M.change(win.doc, {"Title": "Changed title"})
    win._changed()
    win.show_tab(2)
    m.load_source(tmp_path / "other.pdf")

    def shown():
        return {it.text(0): (it.text(1), it.checkState(0) == Qt.CheckState.Checked)
                for _, it in m._items() if not it.isHidden()}
    assert shown()["Title"] == ("Changed title", True) and shown()["Author"][1]
    next(it for _, it in m._items() if it.text(0) == "Author").setCheckState(
        0, Qt.CheckState.Unchecked)
    win.undo()
    assert m.currentIndex() == 1 and shown()["Title"] == ("Sample", True)
    assert not shown()["Author"][1]     # what was unticked stays so
    # Nothing is left to import once the files agree.
    M.import_fields(win.doc, m.source, list(m.plan))
    m.reload()
    assert m.currentIndex() == 0 and "same metadata" in m.message.text()


def test_the_changes_stay_in_sight_in_a_low_window(win):
    e = win.edit
    win.resize(780, 560)
    e.find_field.setText("centred")
    assert wait(lambda: e.count.text() not in ("", "Searching…"))
    assert len(e.rows) < 2 and e.ledger.isVisibleTo(e)
    e.find_field.setText("e")
    assert wait(lambda: len(e.rows) > 1)
    assert not e.ledger.isVisibleTo(e)      # the list of matches needs the room
    e.dismiss()
    e.find_field.clear()
    assert e.ledger.isVisibleTo(e)


def test_arrow_keys_pass_over_the_headings_of_the_metadata(win, tmp_path):
    show(win, tmp_path, with_xmp(standard()))
    win.show_tab(2)
    t = win.meta.table
    rows = [t.topLevelItem(g).child(k) for g in range(t.topLevelItemCount())
            for k in range(t.topLevelItem(g).childCount()) if not t.topLevelItem(g).isHidden()]
    assert t.topLevelItemCount() > 1
    t.setCurrentItem(rows[0], 1)
    for it in rows[1:]:
        QTest.keyClick(t, Qt.Key.Key_Down)
        assert t.currentItem() is it
    QTest.keyClick(t, Qt.Key.Key_Down)
    assert t.currentItem() is rows[-1]
    for it in rows[-2::-1]:
        QTest.keyClick(t, Qt.Key.Key_Up)
        assert t.currentItem() is it
    QTest.keyClick(t, Qt.Key.Key_Up)
    assert t.currentItem() is rows[0]


def test_file_choosers_start_beside_the_open_file(win, tmp_path, monkeypatch):
    from samesamepdf.ui import metadata_view
    show(win, tmp_path, with_xmp(standard()))
    asked = []

    def chosen(_parent, title, start="", *_):
        asked.append((title, Path(start)))
        return "", ""
    monkeypatch.setattr(metadata_view.QFileDialog, "getOpenFileName", chosen)
    monkeypatch.setattr(metadata_view.QFileDialog, "getSaveFileName", chosen)
    m, folder = win.meta, win.doc.path.parent
    for ask in (m.choose_source, m.apply_template, m.save_template, m.export):
        ask()
    assert len(asked) == 4
    assert all(p == folder or p.parent == folder for _, p in asked)


def test_the_bold_button_stays_pressed_for_new_letters_that_look_bold(win, tmp_path):
    show(win, tmp_path, SAMPLE)
    e = win.edit
    line = win.doc.page_text(0).lines[0]
    e.select(0, line.index)
    bold = e.bar.styles["bold"]

    def pressed(at):
        e.field.setCursorPosition(at)
        assert wait(lambda: not e.timer.isActive())
        e._show_styles()
        return bold.isChecked()
    assert pressed(1)
    e.field.setSelection(0, len(e.field.text().split()[0]))
    e.field.insert("Eight")
    assert pressed(2) and pressed(len(e.field.text()) - 1)


def test_a_change_that_runs_into_other_text_is_marked_in_the_list(win, tmp_path):
    show(win, tmp_path, raw_pdf(b"BT /F1 12 Tf 40 200 Td (Total amount) Tj 90 0 Td (1,250.00) Tj ET"))
    e = win.edit

    def change(row, new):
        e.select(0, next(ln.index for ln in win.doc.page_text(0).lines if row in ln.text))
        e.field.selectAll()
        e.field.insert(new)
        assert e.finish()

    def marked():
        return ["Runs into other text" in e.changes.item(i).data(HTML)
                for i in range(e.changes.count())]
    change("Total", "Total amount with every tax")
    assert marked() == [True]
    change("1,250", "99.00")
    assert marked() == [True, False]
    change("99.00", "")                     # nothing is in its way any more
    assert marked() == [False, False]
    win.undo()
    assert marked() == [True, False]
    change("Total", "Total due")
    assert not any(marked())


def test_page_stays_readable_on_a_small_screen(win, tmp_path):
    """A display of 1366 x 768 at 150 % leaves 910 pixels for the window."""
    win.show_tab(1)
    e, size = win.edit, win.size()
    try:
        win.resize(910, 520)
        assert wait(lambda: win.width() == 910)
        QTest.qWait(50)
        assert win.doc.page_count > 1 and not e.thumbs.isVisible()
        assert e.canvas.viewport().width() > 600
        win.resize(1200, 760)
        assert wait(lambda: e.thumbs.isVisible())
    finally:
        win.resize(size)


def test_changed_lines_of_a_paragraph_share_one_frame(win):
    """A frame around each line would run through the text of the next one."""
    from samesamepdf.ui.check_view import _frames, _together
    line = (100, 700, 400, 712)
    below, shorter, far = (100, 687, 420, 699), (100, 674, 250, 686), (100, 500, 300, 512)
    place = [(x0, 800 - y1, x1, 800 - y0) for x0, y0, x1, y1 in (line, below, shorter, far)]
    assert len(_frames(place).toSubpathPolygons()) == 2
    assert len(_frames(place[:1] + place[3:]).toSubpathPolygons()) == 2
    assert _together(line, [line, below, shorter, far]) == (100, 674, 420, 712)
    assert _together(far, [line, below, shorter, far]) == far
    assert _together(line, []) == line
