"""A screen shows what applies now, and nothing that could not do anything at the moment."""
import pytest
from conftest import pictured, raw_pdf, standard, table
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QLabel
from test_choices import FOUR, quarters, striped
from test_ui import app, click, field, win  # noqa: F401 - fixtures
from test_ui_objects import CTRL, KEY, page  # noqa: F401 - fixture

from samesamepdf import metadata as M


def shown(widget, kind=QAbstractButton) -> list:
    return [w for w in widget.findChildren(kind) if w.isVisible()]


def test_the_bar_for_typing_has_only_what_is_needed(win):  # noqa: F811
    click(win, "March")
    bar = win.edit.bar
    assert [b.accessibleName() or b.text() for b in shown(bar)] == [
        "Bold", "Italic", "Left edge stays", "Line", "Done"]
    assert [w.text() for w in shown(bar, QLabel)] == [bar.font_label.text()] and "…" not in bar.font_label.text()


def test_typing_can_be_taken_back_with_the_mouse(win):  # noqa: F811
    line = click(win, "March")
    e, before = win.edit, line.text
    assert not win.undo_btn.isEnabled()
    QTest.keyClicks(e.field, "Some words")
    e._preview()
    QTest.mouseClick(win.undo_btn, Qt.MouseButton.LeftButton)
    assert not e.canvas.active and not win.undo_btn.isEnabled() and not win.doc.modified
    assert any(ln.text == before for ln in win.doc.page_text(0).lines)


def test_how_full_a_line_is_only_shows_when_it_matters(page):  # noqa: F811
    page.open(raw_pdf(b"BT /F1 12 Tf 50 250 Td (A line of text that shows the width) Tj 0 -14 Td (Short) Tj "
                      b"0 -14 Td (And one more line) Tj ET"))
    page.click(page.at(page.text("Short").bbox))
    e = page.e
    assert not e.bar.fit.isVisible()
    e.field.setText("Short as this may have been once")
    e._typed()
    e._preview()
    assert e.bar.fit.isVisible() and "full" in e.bar.fit.text()


def test_there_is_one_line_at_the_bottom(win):  # noqa: F811
    e = win.edit
    high = win.foot.height()
    assert e.page_box.isVisible() and win.foot.isAncestorOf(e.page_box) and win.foot.isAncestorOf(e.zoom_btn)
    for tab in (2, 3):
        win.show_tab(tab)
        assert not e.page_box.isVisible() and win.foot.height() == high     # the screens do not jump
        win.say("Something happened", "ok")
        assert win.foot.height() == high >= win.foot.minimumSizeHint().height()
    win.show_tab(1)
    assert e.page_box.isVisible()


def test_the_original_can_be_shown_once_something_differs(win):  # noqa: F811
    e = win.edit
    assert not e.old_btn.isVisible() and not e.back_btn.isVisible()
    e.doc.edit_text(0, 0, e.doc.page_text(0).lines[0].text + "s")
    e.reload()
    assert e.old_btn.isVisible() and not e.back_btn.isVisible()
    e.changes.setCurrentRow(0)
    assert e.back_btn.isVisible() and e.back_btn.text() == "Take back"
    win.undo()
    assert not e.old_btn.isVisible() and not e.back_btn.isVisible()


def test_metadata_only_offers_what_it_can_do(win):  # noqa: F811
    win.show_tab(2)
    m = win.meta
    m.table.setCurrentItem(None)
    assert not m.remove_btn.isVisible() and not m.match_btn.isVisible() and len(m.about.text()) < 90
    m.table.setCurrentItem(field(win, "Pages"))
    assert not m.remove_btn.isVisible()
    assert all(b.isEnabled() for b in shown(m))


@pytest.mark.parametrize("pages", [1, 3])
def test_check_has_page_buttons_only_for_several_pages(page, pages):  # noqa: F811
    page.open(pictured(pages=pages) if pages > 1 else table())
    page.doc.arrange("remove", 0, keys=[page.items()[0].kind and (page.items()[0].kind, *page.items()[0].box)], lines=[])
    page.e.reload()
    page.win.show_tab(3)
    c = page.win.check
    while c.timer.isActive():
        c._advance()
    assert [w.isVisible() for w in (c.prev, c.page_label, c.next)] == [pages > 1] * 3
    assert "Earlier versions inside" not in [w.text() for w in shown(c, QLabel)]


def test_the_size_of_what_is_selected_stays_while_there_is_room(page, tmp_path):  # noqa: F811
    page.win.resize(1300, 800)
    page.open(pictured())
    page.click(page.at(page.items("picture")[0].box))
    bar = page.e.things_bar
    assert "×" in bar.size_label.text() and bar.size_label.isVisible()
    quarters(300, 200).save(tmp_path / "new.png")
    page.e.replace_picture(str(tmp_path / "new.png"))
    assert bar.ways.isVisible() and bar.size_label.isVisible() and bar.width() >= bar.needs()


def test_nothing_that_cannot_be_used_is_shown_beside_the_page(page):  # noqa: F811
    page.open(table())
    page.click(page.at(page.items("line")[0].box, 0.95))
    bar = page.e.things_bar
    assert bar.isVisible() and all(b.isEnabled() for b in shown(bar))
    assert "Clear the selection" not in [b.accessibleName() for b in shown(bar)]
    page.key(KEY.Key_Escape)
    assert not bar.isVisible()


def test_keys_work_after_something_at_the_bottom_was_used(page, win):  # noqa: F811
    page.open(striped(FOUR))
    page.click(page.at(page.text("Two").bbox))
    e = page.e
    e.delete_row()
    for w in (e.canvas, e.zoom_btn, e.page_box):
        w.setFocus()
        QTest.keyPress(w, KEY.Key_F8)
        assert e.canvas.showing_old
        QTest.keyRelease(w, KEY.Key_F8)
        assert not e.canvas.showing_old
    QTest.keyClick(e.zoom_btn, KEY.Key_Escape)
    assert not e.things_bar.isVisible()


def test_a_message_that_has_no_room_can_still_be_read(page, win):  # noqa: F811
    page.open(pictured(pages=12))
    win.resize(win.minimumSize())
    text = "Your changes are not saved, because one line cannot stay like this: change it, or press Esc to put it back."
    win.say(text, "warn")
    QTest.qWait(20)
    assert win.status.width() < win.status.fontMetrics().horizontalAdvance(text)
    assert "press Esc" in win.status.toolTip()


def test_saving_is_only_said_to_set_a_date_that_is_there(page, win):  # noqa: F811
    win.prefs["set_modified_date"] = "on"
    for data, said in ((table(), False), (standard(), True)):
        page.open(data)
        win.show_tab(2)
        assert ("sets the modified date" in win.meta.about.text()) == said
    M.set_field(win.doc, M.named(win.doc, "ModDate"), "D:20200102030405Z")
    win.meta.reload()
    assert "sets the modified date" not in win.meta.about.text()        # the typed one stays


def test_the_name_of_the_font_is_not_cut_while_there_is_room(page, win):  # noqa: F811
    win.resize(1320, 800)
    page.open(table())
    page.click(page.at(page.text("Pens").bbox))
    page.key(KEY.Key_D, CTRL)
    f = page.e.bar.font_label
    assert f.isVisible() and f.width() >= f.fontMetrics().horizontalAdvance(f.text())
