"""What can be done with lines, boxes, pictures and rows on the Edit screen."""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt, QTimer
from PySide6.QtGui import QActionGroup, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QMenu,
    QMessageBox,
    QVBoxLayout,
)

from .. import arrange, pictures, rows
from ..document import ReadOnly, write_file
from ..edit import EditError
from ..rawpdf import DamagedPdf
from .canvas import PICTURES
from .preferences import measure
from .widgets import (
    Button,
    Message,
    button,
    label,
    may_change,
    opens,
    plain_box,
    row,
    shorten,
    tool,
)

ERRORS = (EditError, ReadOnly, DamagedPdf)
CHANGED = {"move": "what you moved", "copy": "the copy", "remove": "what you deleted",
           "resize": "what you resized", "replace_picture": "that picture",
           "add_row": "the new row and what is below it",
           "remove_row": "that row and what was below it"}
HINT = "Drag to move, or press the arrow keys. Hold Ctrl while you drag to copy."
ASIDE = 12.0        # points between a thing and its copy
WIDE = 480          # pixels of the bars, so that they stay as they are while a message comes and goes

# What a change does unless something else is chosen:
# offer -> (argument of the change, setting, value of the setting -> value of the argument).
WAYS = {"colour": ("plain", "row_colour", {"turns": False, "same": True}),
        "rest": ("stay", "rest", {"moves": False, "stays": True}),
        "row": ("whole", "row_text", {"line": False, "whole": True}),
        "fit": ("fit", "picture", {"whole": pictures.WHOLE, "fill": pictures.FILL,
                                   "stretch": pictures.STRETCH})}
# (offer, value) -> what it is called after a row was added, and after one was deleted.
CHOOSE = {("colour", "turns"): ("Keep the row colours alternating",) * 2,
          ("colour", "same"): ("Give the new row the same colour", "Leave every row its colour"),
          ("rest", "moves"): ("Move the rest of the page down", "Move the rest of the page up"),
          ("rest", "stays"): ("Keep the rest of the page where it is",) * 2,
          ("row", "line"): ("Only this line of text",) * 2,
          ("row", "whole"): ("The whole row, as the spacing of the text suggests",) * 2,
          ("fit", "whole"): ("Show all of it",),
          ("fit", "fill"): ("Fill the space and cut off the edges",),
          ("fit", "stretch"): ("Stretch it to the space",)}
NO_ROOM = "There was no room to keep the rest of the page where it was, so it moved."


@dataclass
class Offer:
    """A change that was just made and that can be made in another way."""
    what: str
    page: int
    args: dict
    about: tuple        # what can be chosen, see WAYS
    chosen: list        # keys of the things that are selected afterwards
    row: list           # the new row: [(line, distance from it)]
    state: object       # of the document. The offer ends with the next change
    note: str = ""      # why it was not made as it is set
    picked: tuple = ()  # the names of the ways that were chosen for it
    above: bool = False     # the upper one of the two rows is typed over

    def way(self, name: str) -> str:
        argument, _, values = WAYS[name]
        return next(v for v, a in values.items() if a == self.args.get(argument, a))

    def words(self, name: str, value: str) -> str:
        return CHOOSE[name, value][-1 if self.what == "remove_row" else 0]


class Ways(Button):
    """Comes up after a change that could be made in another way, and lists these ways."""

    def __init__(self, view):
        super().__init__("Options")
        self.setToolTip("Do this in another way (Alt+O)")
        self.setAccessibleName("Options for this change")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list = QMenu(self)
        self.list.aboutToShow.connect(lambda: view._fill_ways(self.list))
        opens(self, self.list)
        self.hide()

    def show_for(self, offer: Offer | None):
        self.setVisible(bool(offer and offer.about))


class Bar(QFrame):
    """Controls for what is selected on the page and what needs attention.

    It keeps its place at the bottom of the page view, so it neither covers what is around the
    selection nor moves while somebody works on it. For something down there it sits at the top.
    """

    def __init__(self, parent):
        super().__init__(parent, objectName="linebar")
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.hide()

    def put(self, box, area):
        room = area.width() - 24
        self.fit_in(room)
        w = min(max(WIDE, self.needs()), room)
        self.layout().activate()
        self.setFixedWidth(w)
        # Only wrapped text depends on the width. Without any, Qt answers 1 here.
        h = self.layout().totalHeightForWidth(w)
        h = h if h > 1 else self.minimumSizeHint().height()
        # Judged with room for a message, so that one coming up does not send it to the top.
        need = max(h, 96) + 20
        under, over = area.height() - need - box.bottom(), box.top() - need
        above = under < 3 * min(box.height(), 40) and over > under      # and the next lines show
        self.setGeometry((area.width() - w) // 2, 12 if above else area.height() - h - 12, w, h)

    def needs(self) -> int:
        """The width of what is shown in its row of buttons."""
        edges, buttons = self.layout().contentsMargins(), self.layout().itemAt(0)
        buttons.invalidate()            # Qt still knows the size from before something came or went
        return buttons.sizeHint().width() + edges.left() + edges.right()

    def fit_in(self, wide: int):
        """Show what there is room for."""

    # A click beside its buttons is not meant for the page behind it.

    def mousePressEvent(self, e):
        e.accept()

    def mouseDoubleClickEvent(self, e):
        e.accept()

    def contextMenuEvent(self, e):
        e.accept()


class ThingBar(Bar):
    def __init__(self, parent, view):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 7, 8, 7)
        v.setSpacing(7)
        self.name, self.size_label = label("", "name"), label("", "muted")
        self.with_btn = button("With contents", tip="Also select what stands in it, so that it all moves "
                                                    "as one", slot=view.canvas.picker.with_contents)
        self.row_btn = button("Add row below", icon="row", slot=lambda: view.add_row())
        self.swap = button("Replace…", icon="picture", slot=lambda: view.replace_picture(),
                           tip="Put another picture in this place (Enter). You can also drop a "
                               "picture file on it, or paste one.")
        self.copy = button("Duplicate", icon="copy", slot=view.duplicate, tip="Duplicate (Ctrl+D)")
        self.copy.setAccessibleName("Duplicate")
        self.delete = tool("trash", "Delete", "Delete (Del)", view.delete_things)
        self.ways, self.message = Ways(view), Message(margin=7)
        v.addLayout(row(self.name, self.size_label, None, self.ways, self.with_btn, self.row_btn, self.swap,
                        self.copy, self.delete, spacing=6))
        v.addWidget(self.message)
        for b in (self.with_btn, self.row_btn, self.swap, self.copy, self.delete):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)        # the keys stay with the page

    def fit_in(self, wide: int):
        self.size_label.hide()
        self.copy.setText("Duplicate")
        if self.needs() > wide:
            self.copy.setText("")
        self.size_label.setVisible(wide - self.needs() > self.size_label.sizeHint().width() + 6)


class Arranging:
    """The part of the Edit screen that works on things instead of the letters of a line."""
    row_fault = ""      # what went wrong the last time a row was looked for

    def _start_arranging(self):
        c, p = self.canvas, self.canvas.picker
        self.things_bar = ThingBar(c.viewport(), self)
        self.taught = False         # whether the hint about dragging was shown
        self.said_last = ""
        self.status.connect(lambda text, _: setattr(self, "said_last", text))
        self.last_refusal = self.picture_folder = ""
        self.asked_where = False        # which pages the last new picture is for
        self.offer: Offer | None = None
        self._gone = ""                 # what is said about a row that was deleted
        self.picks: dict = {}           # what was selected in the states before and after a change
        p.typed = lambda: self.field.text()
        p.picked.connect(self._note_selection)
        p.picked.connect(self._show_things)
        p.nudged.connect(self.end_offer)
        p.moved.connect(self._moved)
        p.resized.connect(lambda box: self._arrange("resize", key=p.things[0].key, box=box))
        p.wanted.connect(self._wanted)
        p.menuWanted.connect(self._things_menu)
        c.pictureDropped.connect(self._dropped)
        c.emptyPressed.connect(self.end_offer)
        self.follow()

    # -- the bar

    def _show_things(self):
        p, bar = self.canvas.picker, self.things_bar
        bar.message.say()
        if not p.things or p.dragging:
            if self.said_last == HINT:
                self.status.emit("", "muted")
            gone = self._offered() if not p.dragging and not self.canvas.active else None
            if gone and gone.what == "remove_row":      # nothing is left to be selected
                bar.name.setText(self._gone)
                bar.size_label.setText("")
                for b in (bar.with_btn, bar.row_btn, bar.swap, bar.copy, bar.delete):
                    b.hide()
            bar.ways.show_for(gone if gone and gone.what == "remove_row" else None)
            self._place_bar()
            return
        one = p.things[0] if len(p.things) == 1 else None
        offer = self._offered()
        keys = {t.key for t in p.things if t.key}
        bar.ways.show_for(offer if offer and offer.page == p.page and keys
                          and keys == {t.key for k in offer.chosen if (t := p.find(p.page, k))} else None)
        bar.copy.show()
        bar.delete.show()
        bar.with_btn.setVisible(bool(p.contents()))
        found = self._row_of(one) if one else None
        bar.name.setText(one.name if one else f"{len(p.things)} selected")
        bar.size_label.setText(self._size(one))
        bar.row_btn.setVisible(bool(found))
        if found:
            name = rows.name(found)
            bar.row_btn.setText(f"Add {name} below")
            bar.row_btn.setToolTip(f"Copies this {name} and moves what is below it down")
        bar.swap.setVisible(bool(one) and one.kind == "picture")
        self._place_bar()
        if not self.taught:
            self.taught = True
            self.status.emit(HINT, "hint")

    def _size(self, one) -> str:
        w, h = self.canvas.picker.size()
        unit = self.prefs.unit
        if one and one.kind == "text":
            return f"“{shorten(one.text[1].strip(), 28)}”"
        if one and one.kind == "line":
            return f"{measure(max(w, h) - one.thick, unit)} {unit} long, {min(w, h):.2g} pt thick"
        return f"{measure(w, unit)} × {measure(h, unit)} {unit}"

    def _row_of(self, thing=None, index: int | None = None, page: int | None = None):
        """The row on the page that a thing or a line of text belongs to, if there is one."""
        if page is None:
            page = self.canvas.active[0] if index is not None else self.canvas.picker.page
        try:
            work = arrange.Work(self.doc, page)
            work.guess = self.prefs["row_text"] == "whole"
            if thing and thing.text:
                index = self.doc._find(page, *thing.text)
            if index is not None:
                return rows.find(work, None, work.pt.lines[index])
            return rows.find(work, arrange.item_at(self.doc, page, thing.key))
        except ERRORS:
            return None
        except Exception as exc:        # a fault in this search is told once, and does not stop the typing
            if self.row_fault != repr(exc):
                self.row_fault = repr(exc)
                QTimer.singleShot(0, partial(sys.excepthook, *sys.exc_info()))
            return None

    # -- the change itself

    def _usual(self, what: str) -> dict:
        """The arguments of a change as the settings want it."""
        names = {"add_row": ("colour", "rest", "row"), "remove_row": ("colour", "rest", "row"),
                 "replace_picture": ("fit",)}[what]
        return {WAYS[n][0]: WAYS[n][2][self.prefs[WAYS[n][1]]] for n in names}

    def _made(self, what: str, page: int, args: dict, usual: dict):
        """(plan, arguments, what to add) of a change. Where there is no room it is made without what
        only the settings ask for."""
        try:
            return self.doc.arrange(what, page, **{**usual, **args}), {**usual, **args}, ""
        except ERRORS:
            if not usual.get("stay") or "stay" in args:
                raise
        args = {**usual, **args, "stay": False}
        return self.doc.arrange(what, page, **args), args, NO_ROOM

    def _arrange(self, what: str, page: int | None = None, usual: dict | None = None, **args):
        """Make a change, show it at once and select what it was about."""
        p = self.canvas.picker
        page = p.page if page is None else page
        old = list(p.things)
        if not may_change(self, self.doc):
            p.pick(page, old)
            return None
        self.check_now()
        lines = self.doc.page_text(page).lines
        try:
            plan, args, note = self._made(what, page, args, usual or {})
        except ERRORS as exc:
            self.last_refusal = str(exc)
            p.pick(page, old)
            self._cannot(str(exc))
            return None
        if plan.uneven:                 # what is marked in the list is what was done
            args, note = {**args, "plain": True}, plan.uneven
        # Who chose to replace a picture on one page only knows that others still show it.
        chosen = args.get("everywhere") is False and self.asked_where
        left = plan.left.replace(pictures.STAYS, "").strip() if chosen else plan.left
        self._kept(page, plan.boxes, CHANGED[what].replace("row", plan.named or "row"), lines, said=left)
        self.offer = Offer(what, page, args, plan.offers, plan.chosen, plan.row, self.doc.state,
                           note) if plan.offers else None
        found = [t for t in (p.find(page, k) for k in plan.chosen) if t]
        if what in ("move", "copy"):
            wanted = {t.text[1] for t in old if t.text}
            if all(t.text for t in old):        # a line under the text has only come along
                found = []
            found += [p.line_of_text(page, i) for line, d, new in plan.lines
                      if new == (what == "copy") and d != (0.0, 0.0)
                      and line.text in wanted
                      and (i := self._line_at(page, line, d)) is not None]
        p.pick(page, found)
        self.canvas.setFocus()
        return plan

    def _note_selection(self):
        """Remember what is selected in this state of the document, for when it comes back."""
        doc, p = self.doc, self.canvas.picker
        if doc and not p.dragging:
            kept = {id(s) for s in (doc.state, *doc.undo_stack, *doc.redo_stack)}
            self.picks = {k: v for k, v in self.picks.items() if k in kept}
            self.picks[id(doc.state)] = doc.state, p.page, list(p.things)

    def _select_again(self):
        """Select what is still there, or after an undo what was selected at that time."""
        state, page, things = self.picks.get(id(self.doc.state), (None, 0, []))
        if state is self.doc.state:
            self.canvas.picker.pick(page, things)
        self.canvas.picker.renew()

    # -- the same change in another way

    def _offered(self) -> Offer | None:
        """The last change, as long as nothing has happened since that could stand on it."""
        if self.offer and (not self.doc or self.doc.state is not self.offer.state):
            self.offer = None
        return self.offer

    def end_offer(self):
        """What was done stays as it is."""
        self.offer = None
        self.bar.ways.show_for(None)
        self.things_bar.ways.show_for(None)
        self._place_bar()

    def _fill_ways(self, menu: QMenu):
        """The ways to make the last change, with the present ones marked."""
        menu.clear()
        o = self._offered()
        for name in o.about if o else ():
            group = QActionGroup(menu)
            for value in WAYS[name][2]:
                a = menu.addAction(o.words(name, value),
                                   lambda name=name, value=value: self.another_way(name, value))
                a.setCheckable(True)
                a.setChecked(value == o.way(name))
                group.addAction(a)
            menu.addSeparator()
        if o:
            a = menu.addAction("Do it like this from now on", self.keep_ways)
            a.setCheckable(True)
            a.setChecked(all(self.prefs[WAYS[n][1]] == o.way(n) for n in o.about))
            a.setEnabled(any(self.prefs[WAYS[n][1]] != o.way(n) for n in o.picked))

    def keep_ways(self):
        """Make what was chosen for the last change the usual way."""
        if o := self._offered():
            for n in o.picked:
                self.prefs[WAYS[n][1]] = o.way(n)
            self.status.emit("It is done like this from now on. Settings can change it back.", "hint")

    def another_way(self, name: str, value: str):
        """Make the last change again in another way. It stays one step for undo."""
        self.check_now()
        o, c = self._offered(), self.canvas
        if not o or o.way(name) == value:
            return
        typed = self.field.text() if c.active and self.pending else None
        stays, picks = self.align if c.active else "auto", self.picks
        self._deselect()
        self.doc.undo()
        self.canvas.reload()
        plan = self._arrange(o.what, o.page, **{**o.args, WAYS[name][0]: WAYS[name][2][value]})
        why = "" if plan else self.last_refusal
        if not plan:                    # it stays as it was
            self.picks = picks
            self.doc.redo()
            self.reload()
            o.state, self.offer = self.doc.state, o
        elif self.offer:
            now = self.offer
            now.above = o.above
            now.picked = (*(n for n in o.picked if n != name), *([name] if now.way(name) == value else []))
        self._after_row(typed, stays)
        if why:
            self._cannot(why)

    def _after_row(self, typed: str | None = None, stays="auto"):
        """Go to where one goes on after a row was added or deleted. typed: text that was there before,
        stays: the edge that was chosen to stay where it is."""
        o, c = self.offer, self.canvas
        if o and o.what == "add_row" and o.row:
            line, d = o.row[0]
            self.select(o.page, self._line_at(o.page, line, (0.0, 0.0) if o.above else d), 0, len(line.text))
            if typed is not None and c.active:
                self.field.setText(typed)
                self.field.pick(len(typed), len(typed))
            if c.active:
                self.set_align(stays)
                self.timer.stop()       # the page shows it, and what is said next has to stay
            self.offer = o
            self.bar.ways.show_for(o)
            if o.note:
                self._also(o.note, "hint")
            self._place_bar()
        elif o and not c.picker.things and o.chosen:
            c.picker.pick(o.page, [t for t in (c.picker.find(o.page, k) for k in o.chosen) if t])
        else:
            self._show_things()
            if o and o.note:
                self.things_bar.message.say(o.note, "hint")
                self._place_bar()

    def _also(self, text: str, role: str):
        """Say something beside the edited line, together with why its text cannot be written."""
        self.message.say(f"{text} {self.wrong}".strip(), "error" if self.wrong else role)
        self._place_bar()

    def _cannot(self, why: str):
        """Say why something was not done, next to what it was about."""
        self.status.emit("", "muted")
        if self.canvas.picker.things or self.things_bar.ways.isVisibleTo(self.things_bar):
            self.things_bar.message.say(why, "warn")
            self._place_bar()
        elif self.canvas.active:
            self._also(why, "warn")
        else:
            self.status.emit(why, "warn")

    def _line_at(self, page: int, line, d) -> int | None:
        """The number of the line that stands a distance away from where another one stood."""
        lines = self.doc.page_text(page).lines
        cos, sin = math.cos(line.angle), math.sin(line.angle)       # along the text and across it
        x, y = line.x0 + d[0] * cos + d[1] * sin, line.base + d[1] * cos - d[0] * sin
        near = min(self.doc.page_text(page).saying(line.text), default=None,
                   key=lambda o: abs(o.x0 - x) + abs(o.base - y))
        if near is None or abs(near.x0 - x) + abs(near.base - y) > line.main.height:
            # Beside other text on the same height it has become part of that line.
            near = next((o for o in lines if line.text.strip() in o.text and abs(o.base - y) < 2
                         and o.x0 - 1 <= x <= o.x1), None)
        return near.index if near else None

    def _moved(self, dx: float, dy: float, copy: bool):
        keys, lines = self.canvas.picker.args()
        self._arrange("copy" if copy else "move", keys=keys, lines=lines, dx=dx, dy=dy)

    def _wanted(self, what: str):
        p = self.canvas.picker
        if what == "delete":
            self.delete_things()
        elif what == "paste":
            self.paste_picture()
        elif what == "edit":
            t = next(t for t in p.things if t.text)
            page = p.page
            p.clear()
            self.select(page, self.doc._find(page, *t.text))
        elif len(p.things) == 1 and p.things[0].kind == "picture":
            self.replace_picture()

    def duplicate(self):
        """Copy what is selected and select the copy. For text that is edited, add a row."""
        p = self.canvas.picker
        p.settle()
        if not p.things:
            if self.canvas.active:
                self.add_row()
            return
        keys, lines = p.args()
        t, dx, dy = p.things[0], ASIDE, -ASIDE
        if len(p.things) == 1 and (t.kind == "line" or t.text):
            found = self._row_of(t)
            pitch = found.pitch if found else 0.0
            if t.kind == "line" and not t.flat:
                dy = 0.0
            elif t.kind == "line":
                # Where the next row ends, unless there is a line already.
                low = [o.box for o, _, _ in p._seen(p.page) if o.kind == "line" and o.flat
                       and o.box[0] < t.box[2] and t.box[0] < o.box[2]]
                free = not any(abs(t.box[1] - pitch - b[1]) < 3 for b in low)
                dx, dy = 0.0, -(pitch if pitch and free else min(ASIDE, pitch / 2 or ASIDE))
            else:
                dx, dy = 0.0, -(pitch or 1.3 * (t.box[3] - t.box[1]))
        if min(o.box[1] for o in p.things) + dy < self.doc.page_text(p.page).box[1]:
            dy = -dy                # there is no room below
        self._arrange("copy", keys=keys, lines=lines, dx=dx, dy=dy)

    def delete_things(self):
        p = self.canvas.picker
        p.settle()
        if p.things:
            keys, lines = p.args()
            self._arrange("remove", keys=keys, lines=lines)

    # -- rows

    def _row_spot(self):
        """(page, what to tell the document) for the row of the selection or the edited line."""
        c = self.canvas
        if c.active:
            page, index = c.active
            line, gone = self.doc.page_text(page).lines[index], not self.field.text().strip()
            if not self.finish() or gone:
                return None
            index = self._same(page, line)
            return page, {"line": (self.doc._place(page, index),
                                   self.doc.page_text(page).lines[index].text)}
        c.picker.settle()
        if len(c.picker.things) != 1:
            return None
        t = c.picker.things[0]
        return c.picker.page, {"line": t.text} if t.text else {"key": t.key}

    def add_row(self, above: bool = False):
        """Add a copy of the row and select its first text, ready to be typed over.

        The copy is always the lower one of the two. For a new row above, the upper one is typed over,
        and the other goes on saying what it said.
        """
        if spot := self._row_spot():
            plan = self._arrange("add_row", spot[0], self._usual("add_row"), **spot[1])
            if not plan:
                self._back_to(spot)
                return
            self.offer = self.offer or Offer("add_row", spot[0], {}, (), plan.chosen, plan.row, self.doc.state)
            self.offer.above = above
            self._after_row()
            if not self.offer.about:
                self.end_offer()

    def delete_row(self):
        spot, found = self._row_spot(), None
        if spot:
            t = spot[1].get("line")
            try:
                found = self._row_of(None, self.doc._find(spot[0], *t), spot[0]) if t else self._row_of(
                    self.canvas.picker.things[0])
            except ERRORS:
                pass            # the change itself says why
            self._gone = f"{rows.name(found).capitalize()} deleted" if found else "Row deleted"
            if self._arrange("remove_row", spot[0], self._usual("remove_row"), **spot[1]):
                self._after_row()
            else:
                self._back_to(spot)

    def _back_to(self, spot):
        """Go on editing the line whose row could not be changed, with the reason beside it."""
        why = self.last_refusal
        if "line" in spot[1] and not self.canvas.picker.things and why:
            self.select(spot[0], self.doc._find(spot[0], *spot[1]["line"]))
            self._say(why, "warn")

    # -- pictures

    def _dropped(self, found, file: str):
        page, thing = found
        self.canvas.emptyPressed.emit()
        if not self.canvas.active:
            self.canvas.picker.pick(page, [self.canvas.picker.find(page, thing.key) or thing])
            self.replace_picture(file)

    @staticmethod
    def _copied() -> bool:
        """Whether the clipboard holds a picture, or one file that is a picture."""
        held = QApplication.clipboard().mimeData()
        return bool(held) and (held.hasImage() or len(held.urls()) == 1 and held.urls()[0]
                               .toLocalFile().lower().endswith(PICTURES))

    def paste_picture(self) -> bool:
        """Put a picture from the clipboard in the place of the selected one."""
        p, clip = self.canvas.picker, QApplication.clipboard()
        held = clip.mimeData()
        if len(p.things) != 1 or p.things[0].kind != "picture":
            return False
        files = [u.toLocalFile() for u in held.urls()] if held and held.hasUrls() else []
        if len(files) == 1 and files[0].lower().endswith(PICTURES):
            self.replace_picture(files[0])
        elif not clip.image().isNull():
            box = QBuffer()
            box.open(QIODevice.OpenModeFlag.WriteOnly)
            clip.image().save(box, "PNG")
            self.replace_picture(data=bytes(box.data()))
        else:
            self._cannot("There is no picture on the clipboard.")
        return True

    def replace_picture(self, file: str = "", data: bytes = b""):
        p = self.canvas.picker
        p.settle()
        if len(p.things) != 1 or p.things[0].kind != "picture":
            return
        page, key = p.page, p.things[0].key
        if not file and not data:
            file, _ = QFileDialog.getOpenFileName(
                self, "Choose a picture", self.picture_folder,
                f"Pictures ({' '.join('*' + e for e in PICTURES)})")
            if not file:
                return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if file:
                self.picture_folder = str(Path(file).parent)
                data = Path(file).read_bytes()
            picture = pictures.load(data)
            shown, complete = pictures.shown_on(self.doc, page, key)
        except (OSError, *ERRORS) as exc:
            self._cannot(str(exc) if isinstance(exc, ERRORS) else "This file cannot be read.")
            return
        finally:
            QApplication.restoreOverrideCursor()
        everywhere, self.asked_where = False, complete and len(shown) > 1
        if self.asked_where:
            everywhere = self._ask_where(len(shown))
            if everywhere is None:
                return
        self._arrange("replace_picture", None, self._usual("replace_picture"), key=key, picture=picture,
                      everywhere=everywhere)

    def save_picture(self):
        """Write the selected picture to a file of its own. The PDF is not changed."""
        p = self.canvas.picker
        p.settle()
        page, key = p.page, p.things[0].key
        try:
            end, data = pictures.save(self.doc, page, key)
        except ERRORS as exc:
            self._cannot(str(exc))
            return
        name = f"{Path(self.doc.path).stem if self.doc.path else 'picture'} page {page + 1}{end}"
        folder = self.picture_folder or (str(Path(self.doc.path).parent) if self.doc.path else "")
        file, _ = QFileDialog.getSaveFileName(self, "Save picture as", str(Path(folder) / name),
                                              f"Picture (*{end})")
        if not file:
            return
        self.picture_folder = str(Path(file).parent)
        try:
            write_file(Path(file), data)
        except OSError:
            self._cannot("The picture could not be saved there. Choose another folder.")
            return
        self.status.emit(f"Saved {Path(file).name}.", "ok")

    def _ask_where(self, count: int) -> bool | None:
        box = plain_box(QMessageBox.Icon.Question, "Replace picture",
                        f"{count:,} pages show this picture. Where do you want to replace it?", self)
        here = box.addButton("Only here", QMessageBox.ButtonRole.AcceptRole)
        every = box.addButton(f"On all {count:,} pages", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(here)
        box.exec()
        return None if box.clickedButton() not in (here, every) else box.clickedButton() is every

    # -- menus

    def _things_menu(self, at):
        p, menu = self.canvas.picker, QMenu(self)
        one = p.things[0] if len(p.things) == 1 else None
        if one and one.kind == "picture":
            menu.addAction("Replace picture…\tEnter", self.replace_picture)
            if self._copied():
                menu.addAction("Replace with the copied picture\tCtrl+V", self.paste_picture)
            menu.addAction("Save picture as…", self.save_picture)
            menu.addSeparator()
        if one and one.text:
            menu.addAction("Edit text\tEnter", lambda: self._wanted("edit"))
            menu.addSeparator()
        if found := one and self._row_of(one):
            if self._has_words(found):
                menu.addAction(f"Add {rows.name(found)} above", lambda: self.add_row(True))
            menu.addAction(f"Add {rows.name(found)} below", lambda: self.add_row())
            menu.addAction(f"Delete {rows.name(found)}", self.delete_row)
            menu.addSeparator()
        if p.contents():
            menu.addAction("Select what stands in it, too", p.with_contents)
        menu.addAction("Duplicate\tCtrl+D", self.duplicate)
        menu.addAction("Delete\tDel", self.delete_things)
        self._pop(menu, at)

    def _row_actions(self, menu: QMenu):
        """What can be done with the row of the line that is being edited."""
        found = self._row_of(None, self.canvas.active[1]) if self.canvas.active else None
        name = rows.name(found) if found else "row"
        for text, slot in ((f"Add {name} above", lambda: self.add_row(True)),
                           (f"Add {name} below\tCtrl+D", lambda: self.add_row()),
                           (f"Delete {name}", self.delete_row)):
            menu.addAction(text, slot).setEnabled(bool(found))
        menu.addSeparator()
        menu.addAction("Move or copy this text", self.pick_text)

    @staticmethod
    def _has_words(found) -> bool:
        return any(ln.text.strip() for ln in found.lines)

    def pick_text(self):
        """Select the edited line as a thing, to move it or copy it."""
        page, index = self.canvas.active
        line, gone = self.doc.page_text(page).lines[index], not self.field.text().strip()
        if self.finish() and not gone:
            self.canvas.picker.pick(page, [self.canvas.picker.line_of_text(
                page, self._same(page, line))])
            self.canvas.setFocus()

    @staticmethod
    def _pop(menu: QMenu, at):
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(at)

    def _open_ways(self):
        bar = next((b for b in (self.bar, self.things_bar) if b.ways.isVisibleTo(self)), None)
        if bar:
            bar.ways.showMenu()

    def _arranging_keys(self):
        return ((QKeySequence("Ctrl+D"), self.duplicate), (QKeySequence("Alt+O"), self._open_ways))
