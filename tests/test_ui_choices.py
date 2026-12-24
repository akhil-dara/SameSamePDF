"""What the program decides can be changed on the spot, and what it usually does in the settings."""
import pytest
from conftest import pictured, raw_pdf, table
from PySide6.QtCore import QPointF, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QMenu
from test_choices import FOUR, quarters, striped
from test_picture_sides import UPRIGHT
from test_random_tables import draw
from test_random_tables import table as random_table
from test_row_layouts import box, line, text
from test_ui import app, win  # noqa: F401 - fixtures
from test_ui_objects import CTRL, KEY, NO, SHIFT, page  # noqa: F401 - fixture

from samesamepdf import metadata as M
from samesamepdf.ui import theme
from samesamepdf.ui.app import Window
from samesamepdf.ui.preferences import CHOICES, Preferences, measure
from samesamepdf.ui.settings import GROUPS, Settings

ALT = Qt.KeyboardModifier.AltModifier


def rows(page, words):  # noqa: F811
    return [ln.base for ln in page.doc.page_text(0).lines if words in ln.text]


def start(page, words="Two", data=None):  # noqa: F811
    """A row added below a cell, with its first text ready to be typed over."""
    page.open(data or striped(FOUR))
    page.click(page.at(page.text(words).bbox))
    page.key(KEY.Key_D, CTRL)
    return page.e


def ways(view) -> dict:
    """The entries of the Options menu that is shown."""
    menu = (view.bar if view.bar.ways.isVisible() else view.things_bar).ways.list
    view._fill_ways(menu)
    return {a.text(): a for a in menu.actions() if a.text()}


def say(view, text):
    """Type over the whole line, also with letters that no key has here."""
    view.field.setText(text)
    view._typed()
    QTest.qWait(80)


def ticked(view) -> list:
    return [t for t, a in ways(view).items() if a.isChecked() and a.isEnabled()]


# -- right after a change

def test_a_new_row_can_be_made_in_another_way(page):  # noqa: F811
    e = start(page)
    below = rows(page, "Words below")[0]
    assert e.bar.ways.isVisible()
    assert ticked(e) == ["Keep the row colours alternating", "Move the rest of the page down"]
    ways(e)["Keep the rest of the page where it is"].trigger()
    assert rows(page, "Words below")[0] == pytest.approx(below + 20)
    assert e.field.text() == "Two" and e.field.selectedText() == "Two"
    ways(e)["Give the new row the same colour"].trigger()
    assert ticked(e) == ["Give the new row the same colour", "Keep the rest of the page where it is"]
    assert len(page.doc.undo_stack) == 1 and len(rows(page, "Two")) == 2     # still one step
    page.clean()
    page.win.undo()
    assert not page.doc.modified and not e.bar.isVisible() and e.offer is None


def test_what_was_typed_stays_when_the_way_is_changed(page):  # noqa: F811
    e = start(page)
    QTest.keyClicks(e.field, "Extra")
    ways(e)["Give the new row the same colour"].trigger()
    assert e.field.text() == "Extra" and e.pending and e.bar.ways.isVisible()
    page.key(KEY.Key_Return)
    assert len(rows(page, "Extra")) == 1 and len(rows(page, "Two")) == 1
    assert e.offer is None or not e.bar.ways.isVisible()
    page.clean()


def test_a_way_that_is_not_possible_changes_nothing(page):  # noqa: F811
    e = start(page, data=striped(FOUR, below=25))
    before = page.doc.data
    ways(e)["Keep the rest of the page where it is"].trigger()
    assert page.doc.data == before and "not enough free space" in e.bar.message.text()
    assert e.field.text() == "Two" and "Move the rest of the page down" in ticked(e)


def test_a_way_becomes_the_usual_one(page):  # noqa: F811
    e = start(page)
    assert not ways(e)["Do it like this from now on"].isEnabled()
    ways(e)["Give the new row the same colour"].trigger()
    ways(e)["Do it like this from now on"].trigger()
    assert page.win.prefs["row_colour"] == "same" and not ways(e)["Do it like this from now on"].isEnabled()
    page.key(KEY.Key_Escape)
    page.win.undo()
    e = start(page, "Three")
    assert ways(e)["Give the new row the same colour"].isChecked()


def test_the_rest_of_the_page_moves_after_all_if_there_is_no_room(page):  # noqa: F811
    page.win.prefs["rest"] = "stays"
    e = start(page, data=striped(FOUR, below=25))
    assert len(rows(page, "Two")) == 2 and "There was no room" in e.bar.message.text()
    assert ways(e)["Move the rest of the page down"].isChecked()


def test_the_choice_ends_with_the_next_change(page):  # noqa: F811
    e = start(page)
    page.click(page.at(page.text("Four").bbox))
    assert e.field.text() == "Four" and e.offer is None and not e.bar.ways.isVisible()


def test_only_what_can_be_chosen_is_offered(page):  # noqa: F811
    e = start(page, "Pens", table())        # its rows have no colours
    assert len(ways(e)) == 3 and ways(e)["Move the rest of the page down"].isChecked()


def test_a_deleted_row_leaves_its_choices(page):  # noqa: F811
    page.open(striped(FOUR))
    page.click(page.at(page.text("Two").bbox))
    e = page.e
    e.delete_row()
    assert e.things_bar.isVisible() and e.things_bar.name.text() == "Row deleted" and not e.things_bar.copy.isVisible()
    below = rows(page, "Words below")[0]
    ways(e)["Keep the rest of the page where it is"].trigger()
    assert rows(page, "Words below")[0] == pytest.approx(below - 20) and e.things_bar.isVisible()
    page.clean()
    page.key(KEY.Key_Escape)
    assert not e.things_bar.isVisible() and page.doc.modified
    page.win.undo()
    assert not page.doc.modified and not e.things_bar.isVisible()


def test_a_new_picture_can_fill_its_place(page, tmp_path):  # noqa: F811
    page.open(UPRIGHT["plain"])
    quarters(80, 160).save(tmp_path / "new.png")
    page.click(page.at(page.items("picture")[0].box))
    e = page.e
    e.replace_picture(str(tmp_path / "new.png"))
    assert e.things_bar.ways.isVisible() and ways(e)["Show all of it"].isChecked()
    ways(e)["Fill the space and cut off the edges"].trigger()
    assert ticked(e) == ["Fill the space and cut off the edges"] and len(page.doc.undo_stack) == 1
    assert page.items("picture")[0].box == pytest.approx((50, 70, 170, 130), abs=0.3)
    page.clean("cut off are still stored in the file")
    page.win.prefs["picture"] = "stretch"
    e.replace_picture(str(tmp_path / "new.png"))
    assert ways(e)["Stretch it to the space"].isChecked()
    page.key(KEY.Key_Escape)
    assert not e.things_bar.isVisible()


def test_the_choices_open_with_a_key(page):  # noqa: F811
    e = start(page)
    shown = []
    e.bar.ways.list.aboutToShow.connect(lambda: shown.append(1))
    QTimer.singleShot(50, e.bar.ways.list.close)
    e._open_ways()
    assert shown


def test_a_row_can_be_added_above(page):  # noqa: F811
    page.open(striped(FOUR))
    page.click(page.at(page.text("One").bbox))
    e = page.e
    e.add_row(True)
    QTest.keyClicks(e.field, "Zero")
    page.key(KEY.Key_Return)
    assert rows(page, "Zero")[0] > rows(page, "One")[0] > rows(page, "Two")[0]
    page.clean()
    page.click(page.at(page.text("Three").bbox))
    menu = QMenu()
    e._row_actions(menu)
    assert [a.text().split("\t")[0] for a in menu.actions()][:3] == ["Add row above", "Add row below", "Delete row"]


# -- several things at once

GRID = raw_pdf((box(40, 180, 240, 280, ".9 .95 1 rg") + text(50, 250, "Card title") + text(50, 220, "Words on it")
                + line(50, 240, 230, 240) + text(40, 100, "Outside") + line(40, 90, 240, 90)).encode())


def pull(page, a, b, keys=NO):  # noqa: F811
    """Draw a frame between two points of the page, from the upper left."""
    o, s = page.c.origin(0), page.c.scale
    page.drag(QPointF(o.x() + a[0] * s, o.y() + a[1] * s), QPointF(o.x() + b[0] * s, o.y() + b[1] * s), keys, keys)


def test_a_frame_selects_what_is_in_it(page):  # noqa: F811
    page.open(GRID)
    pull(page, (20, 180), (260, 220))
    assert sorted(page.names) == ["line", "text"] and page.e.things_bar.name.text() == "2 selected"
    pull(page, (20, 10), (260, 130), SHIFT)
    assert sorted(page.names) == ["box", "line", "line", "text", "text", "text"]
    pull(page, (300, 20), (380, 60))
    assert page.names == [] and not page.e.things_bar.isVisible() and not page.doc.modified


def test_a_box_moves_with_what_stands_in_it(page):  # noqa: F811
    page.open(GRID)
    page.click(page.at(page.items("box")[0].box, 0.9, 0.9))
    bar = page.e.things_bar
    assert page.names == ["box"] and bar.with_btn.isVisible()
    bar.with_btn.click()
    assert sorted(page.names) == ["box", "line", "text", "text"] and not bar.with_btn.isVisible()
    title, outside = page.text("Card title").base, page.text("Outside").base
    page.key(KEY.Key_Down, SHIFT)
    page.picker.settle()
    assert page.text("Card title").base == pytest.approx(title - 10) and page.text("Outside").base == outside
    page.clean()


def test_everything_on_the_page_can_be_selected(page):  # noqa: F811
    page.open(raw_pdf(box(0, 0, 400, 300, "1 1 .9 rg").encode() + b"BT /F1 12 Tf 0 g 50 200 Td (Words) Tj ET 1 w 50 100 m 200 100 l S"))
    page.c.setFocus()
    page.key(KEY.Key_A, CTRL)
    assert sorted(page.names) == ["line", "text"]       # not the paper
    page.key(KEY.Key_Escape)
    assert page.names == []


# -- the settings

@pytest.fixture
def box_(win):  # noqa: F811
    win.show_settings()
    return next(iter(win.findChildren(Settings)))


def choose(box_, name, value):
    field = box_.fields[name]
    if isinstance(field, QCheckBox):
        field.click()
    else:
        k = field.findData(value)
        field.setCurrentIndex(k)
        field.activated.emit(k)
    assert box_.prefs[name] == value


def test_every_setting_is_in_the_window_and_can_be_reset(win, box_):  # noqa: F811
    assert {name for _, some in GROUPS for name, *_ in some} == set(CHOICES) == set(box_.fields)
    assert not box_.reset_btn.isEnabled() and all(f.accessibleName() for f in box_.fields.values())
    for name, values in CHOICES.items():
        choose(box_, name, values[-1])
    assert box_.reset_btn.isEnabled()
    again = Preferences(QSettings(win.settings.fileName(), QSettings.Format.IniFormat))
    win.settings.sync()
    assert all(again[name] == values[-1] for name, values in CHOICES.items())
    box_.reset_btn.click()
    assert not win.prefs.own and all(win.prefs[name] == values[0] for name, values in CHOICES.items())
    win.show_settings()
    assert len([s for s in win.findChildren(Settings) if s.isVisible()]) == 1


def test_a_damaged_setting_counts_as_none(tmp_path):
    store = QSettings(str(tmp_path / "x.ini"), QSettings.Format.IniFormat)
    store.setValue("choices/units", "furlong")
    store.setValue("choices/step", ["a", "b"])
    prefs = Preferences(store)
    assert prefs["units"] == "auto" and prefs["step"] == "normal"
    with pytest.raises(ValueError):
        prefs["units"] = "furlong"


def test_the_settings_of_version_1_0_do_not_change_dates_any_more(tmp_path):
    """There, saving set the modified date unless it was told not to."""
    store = QSettings(str(tmp_path / "x.ini"), QSettings.Format.IniFormat)
    store.setValue("touch_date", "true")
    assert not Preferences(store).on("set_modified_date")


def test_the_appearance_changes_at_once(win, box_):  # noqa: F811
    choose(box_, "appearance", "dark")
    assert theme.c["window"] == theme.DARK["window"]
    choose(box_, "appearance", "light")
    assert theme.c["window"] == theme.LIGHT["window"]
    box_.reset_btn.click()


def test_lengths_and_steps_follow_the_unit(page, win):  # noqa: F811
    assert [measure(72, u) for u in ("pt", "mm", "in")] == ["72", "25.4", "1.00"]
    page.open(GRID)
    page.click(page.at(page.items("line")[1].box))
    assert "200 pt long" in page.e.things_bar.size_label.text()
    win.prefs["units"] = "mm"
    assert "70.6 mm long, 0.5 pt thick" in page.e.things_bar.size_label.text()
    win.prefs["step"] = "coarse"
    low = page.items("line")[1].box[1]
    page.key(KEY.Key_Down)
    page.picker.settle()
    assert page.items("line")[1].box[1] == pytest.approx(low - 2 * 72 / 25.4, abs=0.1)


def test_things_only_line_up_if_that_is_wanted(page, win):  # noqa: F811
    page.open(GRID)
    aside = QPointF(2, -60)         # almost straight up, still at the left edge of the box
    left = page.items("line")[1].box[0]
    page.drag(a := page.at(page.items("line")[1].box), a + aside)
    assert page.items("line")[1].box[0] == pytest.approx(left, abs=0.05)
    win.prefs["guides"] = "off"
    page.drag(a := page.at(page.items("line")[1].box), a + aside)
    assert page.items("line")[1].box[0] == pytest.approx(left + 2 / page.c.scale, abs=0.05)


def test_a_file_opens_at_the_zoom_that_was_chosen(page, win, tmp_path):  # noqa: F811
    page.open(GRID)
    assert page.c.fit == "width"
    win.prefs["zoom"] = "100"
    page.open(GRID)
    assert page.c.fit == "" and page.c.zoom == 1
    win.prefs["zoom"] = "page"
    page.open(GRID)
    assert page.c.fit == "page"
    win.prefs["zoom"] = "last"
    page.c.set_zoom(1.5)
    page.open(GRID)
    assert page.c.zoom == 1.5
    win.close()
    again = Window(QSettings(win.settings.fileName(), QSettings.Format.IniFormat))
    again.open(str(tmp_path / "x.pdf"))
    assert again.edit.canvas.zoom == pytest.approx(1.5) and again.edit.canvas.fit == ""
    again.close()


def test_files_are_saved_and_remembered_as_set(page, win):  # noqa: F811
    win.prefs["save"] = "append"
    page.open(GRID)
    assert win.mode == "append" and win._opened()
    win.prefs["save"] = "same"
    assert win.mode == "same"
    win.touch.trigger()
    assert win.prefs.on("set_modified_date")
    win.prefs["set_modified_date"] = "off"
    assert not win.touch.isChecked()
    win.prefs["recent"] = "off"
    assert win._opened() == []
    page.open(GRID)
    assert win._opened() == [] and not win.open_more.isVisible()


def test_unsaved_changes_are_only_kept_if_that_is_wanted(page, win):  # noqa: F811
    e = start(page)
    win.keeper.write()
    win.keeper.job.join()
    assert list(win.keeper.folder.glob("*.json"))
    win.prefs["recovery"] = "off"
    assert not list(win.keeper.folder.glob("*.json"))
    page.key(KEY.Key_Escape)
    e.delete_row() if page.c.active else None
    assert not win.keeper.timer.isActive()


def test_page_pictures_can_be_hidden(page, win):  # noqa: F811
    page.open(pictured(pages=3))
    win.resize(1280, 800)
    QTest.qWait(20)
    assert win.edit.thumbs.isVisible()
    win.prefs["previews"] = "off"
    assert not win.edit.thumbs.isVisible()


def test_an_undo_also_brings_back_what_was_selected(page):  # noqa: F811
    page.open(GRID)
    pull(page, (20, 10), (260, 130))
    names, boxes = page.names, [t.box for t in page.picker.things]
    assert sorted(names) == ["box", "line", "text", "text"]
    page.key(KEY.Key_Down, SHIFT)
    page.picker.settle()
    moved = [t.box for t in page.picker.things]
    assert page.names == names and moved != boxes
    page.win.undo()
    assert page.names == names and [t.box for t in page.picker.things] == [pytest.approx(b, abs=0.4) for b in boxes]
    page.win.redo()
    assert page.names == names and [t.box for t in page.picker.things] == [pytest.approx(b, abs=0.4) for b in moved]
    page.win.undo()
    page.key(KEY.Key_Delete)
    assert page.names == [] and page.items() == [i for i in page.items() if i.kind == "line"]
    page.win.undo()
    assert sorted(page.names) == sorted(names)


# -- what is offered goes with what it was about

def deleted(page, data=None, words="Two"):  # noqa: F811
    page.open(data or striped(FOUR))
    page.click(page.at(page.text(words).bbox))
    page.e.delete_row()
    assert page.e.things_bar.isVisible() and page.e.things_bar.ways.isVisible()
    return page.e


@pytest.mark.parametrize("what", ["another file", "metadata", "replace"])
def test_the_bar_of_a_deleted_row_goes_with_the_next_change(page, win, tmp_path, what):  # noqa: F811
    e = deleted(page)
    if what == "another file":
        assert win.save()
        (tmp_path / "b.pdf").write_bytes(table())
        win.open(str(tmp_path / "b.pdf"))
    elif what == "metadata":
        win.show_tab(2)
        assert win.meta._do(M.add_field, "Title", "New")
        win.show_tab(1)
    else:
        e.find_field.setText("Four")
        e._find_now()
        e.with_field.setText("Vier")
        e.replace_one()
    QTest.qWait(20)
    assert e.offer is None and not e.things_bar.isVisible()


def test_an_undo_selects_only_what_was_selected(page, win):  # noqa: F811
    page.open(pictured())
    page.click(page.at(page.items("picture")[0].box))
    page.key(KEY.Key_Down)
    page.picker.settle()
    page.key(KEY.Key_Escape)                    # the picture is put down
    assert page.names == []
    page.click(page.at(page.text("with a picture").bbox))
    QTest.keyClicks(page.e.field, "x")
    page.key(KEY.Key_Return)
    page.key(KEY.Key_Escape)
    win.undo()
    assert page.names == [] and len(page.doc.steps) == 1    # so Delete and Enter do nothing to it
    win.undo()
    assert page.names == ["picture"]            # which was selected before it moved


def test_an_undo_after_another_way_selects_the_same(page, tmp_path):  # noqa: F811
    quarters(80, 160).save(tmp_path / "new.png")
    page.open(UPRIGHT["plain"])
    page.click(page.at(page.items("picture")[0].box))
    page.e.replace_picture(str(tmp_path / "new.png"))
    ways(page.e)["Fill the space and cut off the edges"].trigger()
    page.win.undo()
    assert page.names == ["picture"] and not page.doc.modified


def test_the_reason_why_a_way_is_not_possible_stays(page):  # noqa: F811
    e = start(page, data=striped(FOUR, below=25))
    QTest.keyClicks(e.field, "Extra")
    ways(e)["Keep the rest of the page where it is"].trigger()
    QTest.qWait(80)
    assert "not enough free space" in e.bar.message.text() and e.field.text() == "Extra" and e.pending
    page.key(KEY.Key_Return)
    assert len(rows(page, "Extra")) == 1
    page.clean()


def test_the_reason_stands_beside_the_line_it_is_about(page):  # noqa: F811
    e = deleted(page, striped(FOUR, below=25))
    page.win.undo()
    page.click(page.at(page.text("Two").bbox))
    page.key(KEY.Key_D, CTRL)
    ways(e)["Keep the rest of the page where it is"].trigger()
    assert "not enough free space" in e.bar.message.text() and e.bar.isVisible()


def test_the_edge_that_stays_is_kept_in_another_way(page):  # noqa: F811
    e = start(page)
    QTest.keyClicks(e.field, "Extra")
    e.set_align("right")
    ways(e)["Give the new row the same colour"].trigger()
    assert e.field.text() == "Extra" and e.align == "right"


def test_an_edge_that_was_chosen_before_typing_is_kept_too(page):  # noqa: F811
    e = start(page)
    e.set_align("right")
    ways(e)["Give the new row the same colour"].trigger()
    assert e.align == "right" and e.field.text() == "Two" and not e.pending
    QTest.keyClicks(e.field, "Extra")
    assert e.align == "right"


@pytest.mark.parametrize("way, why", [("Give the new row the same colour", ""),
                                      ("Keep the rest of the page where it is", "not enough free space")])
def test_why_typed_text_cannot_be_written_is_still_said_in_another_way(page, way, why):  # noqa: F811
    e = start(page, data=striped(FOUR, below=25))
    say(e, "Za\u017c")                          # Helvetica in this file has no such letter
    said = e.bar.message.text()
    assert "\u017c" in said and not e.bar.done.isEnabled()
    for _ in range(2):
        ways(e)[way].trigger()
        assert e.bar.message.text().count(said) == 1 and why in e.bar.message.text()
        assert e.field.text() == "Za\u017c" and not e.bar.done.isEnabled()
    say(e, "Zap")
    assert e.bar.done.isEnabled() and not e.bar.message.text()


def test_text_that_was_taken_away_stays_away_in_another_way(page):  # noqa: F811
    e = start(page)
    say(e, "")
    ways(e)["Give the new row the same colour"].trigger()
    assert e.field.text() == "" and e.pending


def test_only_what_was_chosen_becomes_the_usual_way(page):  # noqa: F811
    """What was not possible this time is no wish for the next time."""
    page.win.prefs["rest"] = "stays"
    e = start(page, data=striped(FOUR, below=25))
    usual = "Do it like this from now on"
    assert ticked(e) == ["Keep the row colours alternating", "Move the rest of the page down"]
    assert not ways(e)[usual].isEnabled() and not ways(e)[usual].isChecked()
    ways(e)["Give the new row the same colour"].trigger()
    ways(e)[usual].trigger()
    assert page.win.prefs["row_colour"] == "same" and page.win.prefs["rest"] == "stays"


def test_what_is_marked_is_what_was_done(page):  # noqa: F811
    """One row is higher than the others here, so the colours cannot take turns."""
    y, out = 300, ""
    for k, (w, high) in enumerate((("One", 20), ("Two", 20), ("Three", 32), ("Four", 20))):
        out += (box(40, y - high, 240, y, ".85 .92 1 rg") if k % 2 == 0 else "") + text(46, y - 14, w)
        y -= high
    e = start(page, "One", raw_pdf((out + line(40, y, 240, y) + text(40, y - 60, "Words below")).encode()))
    fills = [i.box for i in page.items("box")]
    same = [any(b[1] < y + 3 < b[3] for b in fills) for y in rows(page, "One")]
    assert ("Give the new row the same colour" in ticked(e)) == (same[0] == same[1])


def test_a_move_by_keys_is_kept_when_the_contents_are_selected(page):  # noqa: F811
    page.open(GRID)
    page.click(page.at(page.items("box")[0].box, 0.9, 0.9))
    low = page.items("box")[0].box[1]
    page.key(KEY.Key_Down)
    page.e.things_bar.with_btn.click()
    page.picker.settle()
    assert page.items("box")[0].box[1] < low - 0.5 and len(page.names) > 1


def test_moving_on_with_the_keys_ends_the_choice(page, tmp_path):  # noqa: F811
    quarters(80, 160).save(tmp_path / "new.png")
    page.open(UPRIGHT["plain"])
    page.click(page.at(page.items("picture")[0].box))
    page.e.replace_picture(str(tmp_path / "new.png"))
    assert page.e.things_bar.ways.isVisible()
    page.key(KEY.Key_Down)
    assert not page.e.things_bar.ways.isVisible()
    page.picker.settle()
    assert len(page.doc.steps) == 2


# -- settings

def test_enter_closes_the_settings_and_keeps_them(win, box_):  # noqa: F811
    win.prefs["units"], win.prefs["save"] = "in", "append"
    choose(box_, "previews", "off")
    for name in ("previews", "zoom"):
        box_.show()
        QTest.keyClick(box_.fields[name], Qt.Key.Key_Return)
        assert win.prefs["units"] == "in" and win.prefs["save"] == "append" and win.prefs["previews"] == "off"


def test_the_last_zoom_outlives_a_start_without_a_file(page, win, tmp_path):  # noqa: F811
    win.prefs["zoom"] = "last"
    page.open(GRID)
    page.c.set_zoom(1.5)
    win.close()
    for name in ("", "x.pdf"):
        again = Window(QSettings(win.settings.fileName(), QSettings.Format.IniFormat))
        again._load_views()
        if name:
            again.open(str(tmp_path / name))
            assert again.edit.canvas.zoom == pytest.approx(1.5)
        again.close()


def test_no_files_are_listed_if_they_are_not_to_be_remembered(win, tmp_path):  # noqa: F811
    (tmp_path / "a.pdf").write_bytes(table())
    win.settings.setValue("recent", [str(tmp_path / "a.pdf")])      # another window has written it
    win.settings.setValue("choices/recent", "off")
    win.settings.sync()
    again = Window(QSettings(win.settings.fileName(), QSettings.Format.IniFormat))
    again.show()
    assert again._opened() == [] and again.start.recent.count() == 0
    again.open(str(tmp_path / "a.pdf"))
    assert not again.open_more.isVisible()
    again.prefs["recent"] = "on"
    assert again._opened() == []                # what was there does not come back
    again.close()


# -- a line of text, or the whole row

LINE, WHOLE = "Only this line of text", "The whole row, as the spacing of the text suggests"


def spaced() -> bytes:
    """A table without lines between its rows. In its last row one cell has four lines of text, and "Room 12"
    stands in the middle of them."""
    s = random_table(304)
    return draw(s, s["rows"])


def test_the_whole_row_can_be_chosen_after_a_line_of_text_was_added(page):  # noqa: F811
    e = start(page, "Room 12", spaced())
    assert LINE in ticked(e) and len(rows(page, "afterwards")) == 1
    ways(e)[WHOLE].trigger()
    assert WHOLE in ticked(e) and len(rows(page, "afterwards")) == 2
    assert len(page.doc.undo_stack) == 1                # still one step
    page.clean()


def test_the_whole_row_becomes_the_usual_way(page):  # noqa: F811
    e = start(page, "Room 12", spaced())
    ways(e)[WHOLE].trigger()
    ways(e)["Do it like this from now on"].trigger()
    assert page.win.prefs["row_text"] == "whole"
    page.key(KEY.Key_Escape)
    page.win.undo()
    e = start(page, "Room 12", spaced())
    assert WHOLE in ticked(e) and len(rows(page, "afterwards")) == 2


def test_the_message_after_a_change_calls_a_line_of_text_what_it_is(page):  # noqa: F811
    e = start(page, "Room 12", spaced())
    page.clean("only the new text line and what is below it changed")
    ways(e)[WHOLE].trigger()
    page.clean("only the new row and what is below it changed")


def test_the_button_says_whether_a_line_or_a_row_is_added(page):  # noqa: F811
    page.open(spaced())
    page.click(page.at(page.text("Room 12").bbox))
    assert page.e.bar.row_btn.text() == "Line"
    page.key(KEY.Key_Escape)
    page.win.prefs["row_text"] = "whole"
    page.click(page.at(page.text("Room 12").bbox))
    assert page.e.bar.row_btn.text() == "Row"


def test_where_both_ways_find_the_same_nothing_is_offered(page):  # noqa: F811
    e = start(page, "Online", spaced())
    assert LINE not in ways(e) and WHOLE not in ways(e)
