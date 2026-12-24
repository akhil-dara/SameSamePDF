"""Page editing: thumbnails, the page itself, search, and the list of changes."""
from __future__ import annotations

import re
from functools import cache, partial
from html import escape
from threading import Thread
from time import perf_counter

from PySide6.QtCore import QEvent, QPointF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QActionGroup, QIcon, QIntValidator, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressDialog,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import flow, objects, rows
from ..document import OFF_PAGE, ReadOnly, to_say
from ..edit import EditError, alignment
from ..fonts import prepare
from ..rawpdf import DamagedPdf
from ..verify import difference_steps, moved_wrongly
from ..workers import LONG, Helpers, may_have, plain
from . import theme
from .arranging import Arranging, Bar, Ways
from .canvas import Canvas, to_pixmap
from .preferences import Preferences
from .widgets import (
    HTML,
    Elided,
    Entry,
    Message,
    Rich,
    button,
    keep_room,
    label,
    marked,
    may_change,
    only_here,
    opens,
    pieces,
    row,
    shorten,
    some,
    tip,
    tool,
)

ERRORS = (EditError, ReadOnly, DamagedPdf)
STAYS = {"left": "Left edge stays", "center": "Middle stays", "right": "Right edge stays",
         "width": "Both edges stay"}
TIPS = {"left": "", "center": "", "right": "", "width": "The gaps between words take up the change"}
TIGHT = 90              # percent of its room from which on it matters how much a line takes up
THUMB = QSize(92, 122)
MANY = 200              # changes that the list lays out in one go
THUMBS_NEAR = 30        # pages on both sides of what is in view that get their picture early
BOXES = {"form": "This is a form box. This version cannot fill in forms yet, only change the text "
                 "printed on the page.",
         "note": "This is a stamp or a comment on top of the page. This version cannot change "
                 "those yet, only the text of the page.",
         "scan": "This is a picture of text, as on a scanned page. This version can search it, but "
                 "not change it.",
         "nothing": "There are no lines, boxes or pictures on this page."}
ROLE = Qt.ItemDataRole.UserRole
MOST_ROWS = 200
ALONE = 8               # pages that are replaced sooner than helpers could be asked


class LineBar(Bar):
    def __init__(self, parent, view):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 7, 8, 7)
        v.setSpacing(7)
        self.styles = {}
        for which, name, key in (("bold", "B", "Ctrl+B"), ("italic", "I", "Ctrl+I")):
            b = button(name, "seg", tip=f"{which.title()} ({key}). For the selection, or the word "
                                        "at the caret.",
                       slot=lambda which=which: view.style_text(which))
            b.setAccessibleName(which.title())
            b.setCheckable(True)
            b.setFixedWidth(32)
            font = b.font()
            font.setBold(which == "bold")
            font.setItalic(which == "italic")
            b.setFont(font)
            self.styles[which] = b
        self.font_label = Elided("muted", Qt.TextElideMode.ElideMiddle, 70)
        self.align = QToolButton()
        self.align.setIconSize(QSize(20, 20))
        self.align.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu, group = QMenu(self.align), QActionGroup(self)
        self.choices = {}
        for key, name in (("auto", "Automatic"), *STAYS.items()):
            a = menu.addAction(name)
            a.setCheckable(True)
            a.setToolTip(TIPS.get(key, ""))
            group.addAction(a)
            a.triggered.connect(lambda _, key=key: view.set_align(key))
            self.choices[key] = a
        opens(self.align, menu)
        self.row_btn = QToolButton()
        self.row_btn.setText("Row")
        self.row_btn.setAccessibleName("Row")
        self.row_btn.setProperty("icon_name", "row")
        self.row_btn.setIcon(theme.icon("row"))
        self.row_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.row_btn.setToolTip("Add or delete a row, or move this text")
        rows = QMenu(self.row_btn)
        rows.aboutToShow.connect(lambda: (rows.clear(), view._row_actions(rows)))
        opens(self.row_btn, rows)
        self.fit = label("", "muted")
        self.done = button("Done", "primary", tip="Keep this change (Enter). Esc puts the line back.",
                           slot=view.finish)
        self.ways = Ways(view)
        v.addLayout(row(*self.styles.values(), self.font_label, self.fit, None, self.ways, self.align,
                        self.row_btn, self.done, spacing=6))
        self.message = Message(margin=7)
        self.flow = button("Move extra words down", icon="wrap", slot=view.flow,
                           tip="Uses the lines this paragraph already has (Ctrl+Enter)")
        under = QHBoxLayout()
        under.setSpacing(6)
        under.addWidget(self.message, 1)
        under.addWidget(self.flow)
        v.addLayout(under)
        self.flow.hide()
        for b in (*self.styles.values(), self.row_btn, self.align, self.done, self.flow):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)        # typing goes on after a click
        self.tight = False          # whether the line takes up nearly all the room it has

    def fit_in(self, wide: int):
        self.fit.setVisible(self.tight)     # one of the two: the font, or how little room is left
        self.font_label.hide()
        self.font_label.setVisible(not self.tight and wide - self.needs() > 76)
        self.row_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly if wide > 540
                                        else Qt.ToolButtonStyle.ToolButtonIconOnly)


class Foot(QWidget):
    """What the window shows at its bottom edge. A key that nothing there needs is for the screen."""

    def __init__(self, view):
        super().__init__()
        self.view = view

    def keyPressEvent(self, e):
        self.view.keyPressEvent(e)

    def keyReleaseEvent(self, e):
        self.view.keyReleaseEvent(e)


class EditView(Arranging, QWidget):
    changed = Signal()
    status = Signal(str, str)       # text, role
    metadataWanted = Signal()
    settled = Signal()              # no line is being edited any more

    def __init__(self, prefs: Preferences | None = None):
        super().__init__()
        self.doc, self.prefs = None, prefs or Preferences()
        self.pending = False
        self.wrong = ""                 # why the typed text cannot be written
        self.canvas = Canvas()
        self.field = self.canvas.field      # typing goes into the page itself
        self.thumbs = QListWidget(objectName="thumbs")
        self.thumbs.setViewMode(QListWidget.ViewMode.IconMode)
        self.thumbs.setFlow(QListWidget.Flow.TopToBottom)
        self.thumbs.setWrapping(False)
        self.thumbs.setMovement(QListWidget.Movement.Static)
        self.thumbs.setIconSize(THUMB)
        self.thumbs.setSpacing(6)
        self.thumbs.setFixedWidth(138)
        self.thumbs.setAccessibleName("Pages")
        self.thumbs.currentRowChanged.connect(self._thumb_chosen)
        self.thumb_timer = QTimer(self, interval=0, timeout=self._next_thumb)
        self.thumb_queue: set = set()
        self.thumbs_drawn: set = set()
        self.thumbs.verticalScrollBar().valueChanged.connect(lambda _: self.thumb_timer.start())

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.thumbs)
        lay.addWidget(self.canvas, 1)
        lay.addWidget(self._panel())
        self.bar = LineBar(self.canvas.viewport(), self)
        self.message = self.bar.message
        self._start_arranging()

        self.timer = QTimer(self, singleShot=True, interval=0, timeout=self._preview)
        self.find_wait = QTimer(self, singleShot=True, interval=160, timeout=self._find_begin)
        self.find_timer = QTimer(self, singleShot=True, interval=1, timeout=self._find_slice)
        self.check_timer = QTimer(self, singleShot=True, interval=30, timeout=self._check_on)
        self.checking = None        # the check of that edit, once it has begun
        self.styles: dict = {}      # why a piece of text cannot be bold or italic
        self.unchecked = None       # (file before, page, areas, what) of the edit just kept
        self.align = "auto"
        self.last = None            # (page, line) edited last, where the keyboard goes back to
        self.column = None          # where the caret was before moving up or down
        self.hits: dict = {}        # page -> matches
        self.at = None              # the match being looked at
        self.todo: list = []        # pages still to search
        self.order: list = []       # all pages in the order they are searched
        self.asked: dict = {}       # question to a helper -> the pages it is about
        self.later: list = []       # pages that are not likely to have a match, read last
        self.closely = False        # whether it is their turn
        self.alone: set = set()     # pages that helpers could not read
        self.jump = False           # whether to go to the first match
        self.rows: list = []        # the matches that are listed
        self.begin = 0              # how many come before them
        self.shown_at = 0.0
        self.plain: dict = {}       # page -> its text without spaces, to skip pages quickly
        self.helpers: Helpers | None = None
        self.rest_timer = QTimer(self, singleShot=True, interval=60_000, timeout=self._rest)
        self.entries: dict = {}     # changes -> how they are listed
        self.clashes: dict = {}     # what a line ran into when it was kept, see _clash
        self.newest = None          # the row to scroll to once it has a place
        c = self.canvas
        c.linePressed.connect(self._press)
        c.lineDragged.connect(self._drag)
        c.emptyPressed.connect(self.finish)
        c.menuRequested.connect(self._menu)
        c.startRequested.connect(self._start)
        c.typedNowhere.connect(self._typed_nowhere)
        c.boxPressed.connect(lambda kind: self.status.emit(BOXES[kind], "hint"))
        c.placed.connect(self._place_bar)
        c.pageChanged.connect(self._page_changed)
        f = self.field
        f.textEdited.connect(self._typed)
        f.cursorPositionChanged.connect(self._caret)
        f.selectionChanged.connect(self._caret)
        f.returnPressed.connect(self.finish)
        f.cancel.connect(self.cancel)
        f.move.connect(self._move)
        f.hop.connect(self._hop)
        f.moveWords.connect(lambda: self.flow() if self.bar.flow.isVisibleTo(self.bar) else
                            self.finish())
        f.alignMenu.connect(self.bar.align.showMenu)
        for keys, slot in (("Ctrl+F", self.focus_find), ("Ctrl+H", self.focus_replace),
                           ("F3", self.find_next),
                           ("Shift+F3", lambda: self.find_next(-1)),
                           ("Ctrl+G", self.focus_page),
                           ("Ctrl+B", lambda: self.style_text("bold")),
                           ("Ctrl+I", lambda: self.style_text("italic")),
                           *self._arranging_keys()):
            QShortcut(QKeySequence(keys), self, slot)      # not while another screen is shown

    def _panel(self) -> QWidget:
        side = QWidget(objectName="side")
        side.setFixedWidth(312)
        outer = QVBoxLayout(side)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        inner = QWidget()
        outer.addWidget(inner, 1)
        v = QVBoxLayout(inner)
        v.setContentsMargins(16, 14, 16, 12)
        v.setSpacing(8)
        self.banner = Message()
        v.addWidget(self.banner)

        self.find_field = QLineEdit(placeholderText="Find in this document")
        self.find_field.setAccessibleName("Find")
        self.find_field.setClearButtonEnabled(True)
        self.find_field.textChanged.connect(self._find_changed)
        self.find_field.returnPressed.connect(self.find_next)
        v.addWidget(self.find_field)
        # The rest of the search appears with something to search for.
        self.finder = QWidget()
        fv = QVBoxLayout(self.finder)
        fv.setContentsMargins(0, 0, 0, 0)
        fv.setSpacing(8)
        self.count = label("", "muted")
        self.prev_btn = tool("up", "Previous match", "Previous match (Shift+F3)",
                             lambda: self.find_next(-1))
        self.next_btn = tool("down", "Next match", "Next match (F3)", self.find_next)
        self.case = button("Aa", "seg", tip="Match case: tell capital and small letters apart")
        self.case.setAccessibleName("Match case")
        self.case.setCheckable(True)
        self.case.setFixedWidth(34)
        self.case.toggled.connect(self._find_changed)
        fv.addLayout(row(self.count, None, self.case, self.prev_btn, self.next_btn, spacing=2))
        self.results = QListWidget(objectName="rows")
        self.results.setAccessibleName("Matches")
        self.results.setItemDelegate(Rich(self.results, wrap=False))
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.setMinimumHeight(64)
        self.results.setMaximumHeight(190)
        self.results.itemClicked.connect(lambda it: self._look_at(it.data(ROLE)))
        self.results.itemActivated.connect(lambda it: self._look_at(it.data(ROLE)))
        fv.addWidget(self.results)
        self.with_field = QLineEdit(placeholderText="Replace with")
        self.with_field.setAccessibleName("Replace with")
        self.with_field.returnPressed.connect(self.replace_one)
        for f in (self.find_field, self.with_field):
            f.installEventFilter(self)
        self.find_field.setToolTip("Enter goes to the next match, Shift+Enter to the previous one, "
                                   "Esc to the page")
        fv.addWidget(self.with_field)
        self.one_btn = button("Replace", tip="Replace this match and go to the next (Enter)",
                              slot=self.replace_one)
        self.all_btn = button("Replace all", slot=self.replace_all)
        fv.addLayout(row(self.one_btn, self.all_btn, None))
        v.addWidget(self.finder)
        self.finder.hide()
        self.side = side
        self.find_message = Message()
        v.addWidget(self.find_message)

        self.ledger = QWidget()
        v.addWidget(self.ledger, 1)
        v.addStretch(0)
        v = QVBoxLayout(self.ledger)
        v.setContentsMargins(0, 8, 0, 0)
        v.setSpacing(8)
        self.changes_title = label("Changes", "heading")
        self.back_btn = button("Take back", tip="Undo only this change and keep the others (Delete)",
                               slot=self.take_back)
        keep_room(self.back_btn)
        v.addLayout(row(self.changes_title, None, self.back_btn))
        self.hint = label("", "muted", True)
        v.addWidget(self.hint)
        self.changes = QListWidget(objectName="rows")
        self.changes.setAccessibleName("Changes")
        self.changes.setItemDelegate(Rich(self.changes))
        self.changes.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.changes.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.changes.setBatchSize(40)
        self.changes.verticalScrollBar().rangeChanged.connect(self._show_newest)
        self.changes.itemClicked.connect(self._go_to_change)
        self.changes.itemActivated.connect(self._go_to_change)
        self.changes.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.changes.itemSelectionChanged.connect(self._can_take_back)
        only_here("Del", self.changes, self.take_back)
        v.addWidget(self.changes, 1)
        self.changes_message = Message()
        v.addWidget(self.changes_message)
        v.addStretch(0)

        c = self.canvas
        self.zoom_btn = button("100%", "link", tip="Choose a zoom")
        self.zoom_btn.setAccessibleName("Zoom")
        self.zoom_btn.setMinimumWidth(50)
        self.zoom_menu = QMenu(self.zoom_btn)
        self.zoom_menu.addAction("Fit page width\tCtrl+0", lambda: c.set_zoom(None))
        self.zoom_menu.addAction("Fit whole page", lambda: c.set_zoom("page"))
        self.zoom_menu.addSeparator()
        for n in (50, 75, 100, 125, 150, 200, 400):
            self.zoom_menu.addAction(f"{n}%", lambda n=n: c.set_zoom(n / 100))
        self.zoom_btn.setMenu(self.zoom_menu)
        c.zoomChanged.connect(lambda z: self.zoom_btn.setText(f"{z * 100:.0f}%"))
        # The window shows these at its bottom edge while this screen is open.
        self.foot = Foot(self)
        fl = QHBoxLayout(self.foot)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(2)
        self.page_box = QLineEdit()
        self.page_box.setAccessibleName("Go to page")
        self.page_box.setToolTip("Go to page (Ctrl+G)")
        self.page_box.setFixedWidth(46)
        self.page_box.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.page_box.returnPressed.connect(self._go_to_page)
        self.page_box.installEventFilter(self)
        self.page_label = label("", "muted")
        self.old_btn = tool("eye", "Show the original", "Hold to see the original page (hold F8)")
        self.old_btn.pressed.connect(lambda: c.show_original(True))
        self.old_btn.released.connect(lambda: c.show_original(False))
        fl.addWidget(self.old_btn)
        fl.addWidget(self.page_box)
        fl.addWidget(self.page_label)
        fl.addSpacing(10)
        fl.addWidget(tool("minus", "Zoom out", "Zoom out (Ctrl+-)",
                          lambda: c.set_zoom(c.zoom / 1.2)))
        fl.addWidget(self.zoom_btn)
        fl.addWidget(tool("plus", "Zoom in", "Zoom in (Ctrl++)", lambda: c.set_zoom(c.zoom * 1.2)))
        fl.addWidget(tool("fit", "Fit page width", "Fit page width (Ctrl+0)",
                          lambda: c.set_zoom(None)))
        return side

    # -- document

    def set_document(self, doc):
        self.dismiss()
        self.canvas.picker.clear()
        self.alone = set()
        self.doc, self.pending = doc, False
        for t in (self.timer, self.find_timer, self.find_wait, self.check_timer):
            t.stop()
        self.unchecked = self.checking = self.last = self.at = None
        self._deselect()
        self.canvas.picker.on = not doc.locked
        self._start_zoom()
        self.canvas.set_document(doc)
        self.prepared, self.plain, self.clashes = set(), {}, {}
        QTimer.singleShot(300, lambda: self._prepare(0) if self.doc is doc else None)
        self._thumbs()
        self.find_field.clear()
        self.with_field.clear()
        self._find_changed()
        self.page_label.setText(f"of {doc.page_count}")
        self.page_label.setMinimumWidth(self.page_label.sizeHint().width())
        for w in (self.page_box, self.page_label):
            w.setVisible(doc.page_count > 1)
        self.page_box.setValidator(QIntValidator(1, doc.page_count, self.page_box))
        signed = doc.signatures()
        if doc.locked:
            self.banner.say(doc.locked, "warn")
        elif signed:
            self.banner.say(f"Signed by {shorten(signed[0].name, 80)}, says the file. This program "
                            "does not verify signatures. Any edit will make the signature show as "
                            "changed. The signed version stays inside the saved file.", "warn")
        elif doc.repaired:
            self.banner.say("This file's index was damaged, so it was rebuilt while opening. "
                            "Its internal structure will differ from the original.", "warn")
        else:
            self.banner.say()
        first = [doc.page_text(i) for i in range(min(doc.page_count, 3))]
        scan = any(map(doc.pictured, range(len(first))))
        empty = not any(len(p.lines) > len(doc.pictured(i)) for i, p in enumerate(first))
        problem = empty and (next((p.problem for p in first if p.problem), "") or any(
            p.lost for p in first) and "Its font is missing from the file.")
        self.hint.setText(
            "This file can be read and searched, but not changed." if doc.locked else
            f"The text on these pages cannot be edited. {problem}" if problem else
            "These pages are pictures, probably scans. You can search their text, but this version "
            "cannot change it. Metadata can be edited." if empty and scan else
            "No text was found on these pages. They are probably scans, and this version cannot "
            "change the text in a picture. The pictures and the metadata can be changed."
            if empty and any(objects.pictures_on(doc, i) for i in range(len(first))) else
            "These pages have no text. Metadata can be edited." if empty else
            "Click any text, line, box or picture on the page to change it. Your changes are listed here.")
        self._page_changed(0)
        self._list_changes()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._room()

    def follow(self, name: str = ""):
        """Do as the settings say, after one of them or any may have changed."""
        p, picker = self.prefs, self.canvas.picker
        picker.step, picker.lines_up = p.step(), p.on("guides")
        if name in ("", "previews"):
            self._room()
        if name == "units" and picker.things:
            self._show_things()

    def _start_zoom(self):
        """The zoom for the next document. The last one is what is set now, or what another day was."""
        want, c = self.prefs["zoom"], self.canvas
        if want == "last" and c.view:
            return
        if want == "last" and self.prefs.store:
            want = str(self.prefs.store.value("zoom", "width"))
        try:
            c.begin_with(str(float(want) / 100) if want == "100" else want)
        except ValueError:
            c.begin_with("width")

    def _room(self):
        """The page comes first: in a narrow window the thumbnails give way."""
        wide = self.width() > 1000
        self.thumbs.setVisible(wide and self.prefs.on("previews") and bool(self.doc)
                               and self.doc.page_count > 1)
        self.side.setFixedWidth(312 if wide else 288)
        # In a low window a list of matches needs the height; the changes come back after it.
        self.ledger.setVisible(self.height() > 560 or not self.finder.isVisibleTo(self)
                               or not self.results.isVisibleTo(self))

    def _prepare(self, page):
        """Look up the page's fonts in the background, before a new letter needs them."""
        if page not in self.prepared and not self.doc.locked:
            self.prepared.add(page)
            Thread(target=prepare, args=(self.doc.base, page), daemon=True).start()

    def reload(self):
        """Show the document again after something other than typing changed it."""
        self.check_now()
        self._deselect()
        bars = self.canvas.verticalScrollBar(), self.canvas.horizontalScrollBar()
        at = [b.value() for b in bars]
        self.canvas.reload()
        for b, v in zip(bars, at):
            b.setValue(v)
        self._select_again()
        self._offered()                 # one that is undone cannot be made in another way
        self._show_things()
        self.plain.clear()
        self.find_message.say()         # it was about the document as it was
        self._find_again()
        self._thumbs(False)
        self._list_changes()

    def _thumbs(self, reset=True):
        if reset:
            self.thumbs.blockSignals(True)      # or the page would follow the list being filled
            self.thumbs.clear()
            blank = QPixmap(THUMB)
            blank.fill(Qt.GlobalColor.white)
            for i in range(self.doc.page_count):
                it = QListWidgetItem(QIcon(blank), str(i + 1))
                it.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
                self.thumbs.addItem(it)
            self.thumbs.blockSignals(False)
            self.thumb_queue, self.thumbs_drawn = set(range(self.doc.page_count)), set()
            self.thumbed = set()
        else:
            # Where a reusable block is drawn is not known, so all that is on show is redrawn.
            now = set(self.doc.state.touched) | (
                self.thumbs_drawn if self.doc.shared_changes() else set())
            self.thumb_queue |= now | self.thumbed
            self.thumbed = now
        self._room()
        self.thumb_timer.start()

    def _next_thumb(self):
        if not self.thumb_queue or not self.canvas.view:
            self.thumb_timer.stop()
            return
        at = self.thumbs.indexAt(self.thumbs.viewport().rect().center()).row()
        near = {self.canvas.current, at if at >= 0 else self.canvas.current}

        def far(i):
            return min(abs(i - k) for k in near)
        i = min(self.thumb_queue, key=far)
        if far(i) > THUMBS_NEAR:        # the others are drawn when somebody scrolls to them
            self.thumb_timer.stop()
            return
        self.thumb_queue.remove(i)
        self.thumbs_drawn.add(i)
        if len(self.thumbs_drawn) > 6 * THUMBS_NEAR:
            old = max(self.thumbs_drawn, key=far)
            self.thumbs_drawn.remove(old)
            self.thumb_queue.add(old)
            blank = QPixmap(THUMB)
            blank.fill(Qt.GlobalColor.white)
            self.thumbs.item(old).setIcon(QIcon(blank))
        w, h = self.canvas.sizes[i]
        s = min(THUMB.width() / w, THUMB.height() / h)
        pic = to_pixmap(self.canvas.view[i], s, self.devicePixelRatioF())
        icon = QIcon(pic)
        icon.addPixmap(pic, QIcon.Mode.Selected)        # the page keeps its own colours
        self.thumbs.item(i).setIcon(icon)

    def _thumb_chosen(self, i):
        if i >= 0 and i != self.canvas.current:
            self.canvas.go_to(i)

    def _page_changed(self, i):
        if not self.page_box.hasFocus():
            self.page_box.setText(str(i + 1))
        self.thumbs.blockSignals(True)
        self.thumbs.setCurrentRow(i)
        self.thumbs.blockSignals(False)

    def focus_page(self):
        self.page_box.setFocus()
        self.page_box.selectAll()

    def _go_to_page(self):
        self.canvas.go_to(int(self.page_box.text()) - 1)
        self.canvas.setFocus()

    def eventFilter(self, w, e):
        """Keys that leave the search or go back in it, and undo where there is no typing to undo."""
        if e.type() == QEvent.Type.FocusIn and w is self.find_field:
            self._call_helpers()        # they are ready by the time there is a word to look for
        if e.type() == QEvent.Type.ShortcutOverride and w in (
                self.find_field, self.with_field, self.page_box):
            typed = w is not self.page_box
            if e.matches(QKeySequence.StandardKey.Undo) and not (typed and w.isUndoAvailable()) \
                    or e.matches(QKeySequence.StandardKey.Redo) \
                    and not (typed and w.isRedoAvailable()):
                e.ignore()              # then it is for the document
                return True
        if e.type() == QEvent.Type.KeyPress and w is self.page_box \
                and e.key() == Qt.Key.Key_Escape:
            self.page_box.setText(str(self.canvas.current + 1))
            self.canvas.setFocus()
            return True
        if e.type() == QEvent.Type.KeyPress and w in (self.find_field, self.with_field):
            if e.key() == Qt.Key.Key_Escape:
                self.canvas.setFocus()      # Enter then edits at the match
                return True
            if w is self.find_field and e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                    and e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.find_next(-1)
                return True
        return super().eventFilter(w, e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_F8:
            self.canvas.show_original(True)
        elif e.key() == Qt.Key.Key_Escape and self.offer:
            self.end_offer()
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key.Key_F8 and not e.isAutoRepeat():
            self.canvas.show_original(False)
        else:
            super().keyReleaseEvent(e)

    def changeEvent(self, e):
        if e.type() == QEvent.Type.ActivationChange:
            self.canvas.show_original(False)        # the key was let go in another window
        super().changeEvent(e)

    # -- selecting

    def _same(self, page, line) -> int:
        """The line at the same place; keeping an edit can regroup and renumber lines."""
        return min(self.doc.page_text(page).lines, key=lambda x: (
            abs(x.angle - line.angle) + abs(x.base - line.base) + abs(x.x0 - line.x0))).index

    def _press(self, page, index, at, how=""):
        """A click on a line: place the caret, or select a word, the line or up to here."""
        if self.canvas.active != (page, index):
            old = self.doc.page_text(page).lines[index]
            if self.canvas.active and not self.finish():
                # What is typed next was meant for the other line, so it must not go into this one.
                self.canvas._reveal(*self.canvas.active)
                more = self.bar.flow.isVisibleTo(self.bar)
                self._say(f"Finish this line first, or press Esc to put it back. "
                          f"{self.message.text()}", "error")
                self.bar.flow.setVisible(more)
                self._place_bar()
                self.canvas.setFocus()
                return
            index = self._same(page, old)
            self.select(page, index, at)
            if self.canvas.active != (page, index):
                return
        self.field.setFocus()
        if how == "line":
            self.field.selectAll()
        elif how == "word":
            self.field.pick(*self._word(at))
        elif how == "extend":
            self.field.pick(self.canvas.anchor, at)
        else:
            self.field.pick(at, at)

    def _word(self, at) -> tuple[int, int]:
        """(start, end) of the word, gap or punctuation at a letter."""
        for m in re.finditer(r"\w+|\s+|[^\w\s]+", self.field.text()):
            if m.start() <= at < m.end():
                return m.span()
        return at, at

    def _start(self):
        """Begin editing from the keyboard: the match, the last line, or the first in view."""
        c = self.canvas
        if self.at and self.at in self.hits.get(self.at.page, ()):
            self.select(self.at.page, self.at.line, self.at.start, self.at.end)
            return
        page, view = c.current, c.verticalScrollBar().value()
        rows = c.in_rows(page)

        def seen(page, i):
            top = c.tops[page] + c._line_boxes(page)[i][1] * c.scale
            return view <= top <= view + c.viewport().height() - 20
        if self.last and self.last[0] < len(c.tops) and self.doc.page_text(self.last[0]).lines:
            i = self._same(*self.last)
            if seen(self.last[0], i):
                self.select(self.last[0], i, 0)
                return
        if rows:
            self.select(page, next((i for i in rows if seen(page, i)), rows[0]), 0)
        else:
            self.status.emit(self._nothing_here(), "hint")

    def _typed_nowhere(self):
        said = "No line is selected. Click a line, or press Enter to go to one."
        if self.canvas.active:
            said = "Finish the marked line first: click it to go on, or press Esc to put it back."
        elif self.canvas.picker.things:
            said = "Press Enter to edit this text." if self.canvas.picker.text else \
                "Click some text to type."
        elif not self.canvas.in_rows(self.canvas.current):
            said = self._nothing_here()
        self.status.emit(said, "hint")

    def _nothing_here(self) -> str:
        """Why no line of this page can be selected."""
        return BOXES["scan"] if self.doc.pictured(self.canvas.current) else \
            "This page has no text that can be edited."

    def _menu(self, at):
        menu = self.field.createStandardContextMenu()
        menu.addSeparator()
        for which, b in self.bar.styles.items():
            a = menu.addAction(f"{which.title()}\tCtrl+{b.text()}",
                               lambda which=which: self.style_text(which))
            a.setCheckable(True)
            a.setChecked(b.isChecked())
        menu.addSeparator()
        self._row_actions(menu)
        self._pop(menu, at)

    def _drag(self, at):
        self.field.pick(self.canvas.anchor, at)

    def select(self, page, index, at=0, end=None):
        if self.doc.locked:
            self.status.emit(self.doc.locked, "warn")
            return
        if not may_change(self, self.doc):
            return
        if index in self.doc.pictured(page):
            self.status.emit(BOXES["scan"], "hint")
            return
        text = self.doc.page_text(page)
        line = text.lines[index]
        self.offer = None               # whoever goes on with something else is content with it
        self.bar.ways.show_for(None)
        self.field.setText(line.text)
        self._prepare(page)
        self.last = page, line
        faces = {(ch.op.font.typeface, round(ch.op.height, 1)) for ch in line.chars
                 if ch.op and not ch.text.isspace()}
        op = line.main
        found = self._row_of(None, index, page)
        what = "Row" if found and rows.name(found) == "row" else "Line"
        self.bar.row_btn.setText(what)
        self.bar.row_btn.setAccessibleName(what)
        self.bar.row_btn.setToolTip(f"Add or delete a {what.lower()}, or move this text")
        self.bar.font_label.setText(
            f"{op.font.typeface}, {round(op.height, 1):g} pt" if len(faces) < 2 else
            "Mixed fonts")
        self.bar.font_label.setToolTip(tip(
            "\n".join(f"{f}, {h:g} pt" for f, h in sorted(faces)[:20])
            + ("" if op.font.embedded else "\nNot stored in this file")))
        self.auto = alignment(line, text)
        self.bar.choices["auto"].setText(f"Automatic ({STAYS[self.auto].lower()})")
        self.align = "auto"
        self._show_align()
        self._show_fit(line)
        self.pending = False
        self.canvas.set_active((page, index), at)
        self.field.pick(at, at if end is None else end)
        self._say()
        self._show_styles()

    def _deselect(self):
        self.canvas.set_active(None)
        self.bar.hide()
        self.pending = False
        self.timer.stop()
        self.settled.emit()

    def _move(self, step):
        """To the line above or below, in the same column and keeping the caret's place in it."""
        c = self.canvas
        page, index = c.active
        x = c._caret_line().x1() if self.column is None else self.column
        to = c.below(page, index, step)
        if self._leave_for((page, to) if to is not None else self._over_page(page, step), x):
            self.column = x

    def _hop(self, step):
        """To the next piece of text along the row, then the next row, as in a table."""
        page, index = self.canvas.active
        rows = self.canvas.in_rows(page)
        k = rows.index(index) + step if index in rows else 0
        self._leave_for((page, rows[k]) if 0 <= k < len(rows) else self._over_page(page, step))

    def _over_page(self, page, step):
        while 0 <= (page := page + step) < self.doc.page_count:
            if rows := self.canvas.in_rows(page):
                return page, rows[0 if step > 0 else -1]
        return None

    def _leave_for(self, target, x=None) -> bool:
        """Keep this line and edit another: at x, or with all of its text selected."""
        if target is None:
            return False
        page, line = target[0], self.doc.page_text(target[0]).lines[target[1]]
        if not self.finish():
            return False
        index = self._same(page, line)
        line = self.doc.page_text(page).lines[index]
        if x is None:
            self.select(page, index, 0, len(line.text))
        else:
            y = self.canvas.spot(page, line, line.x0).y()
            self.select(page, index, self.canvas.position(page, line, QPointF(x, y)))
        return True

    # -- typing

    def _caret(self):
        self.column = None
        if not self.canvas.active or self.timer.isActive():
            return      # after typing, the caret moves together with the text
        at, (a, b) = self.field.caret(), self.field.span()
        self.canvas.set_caret(at, a if at == b else b)
        self._show_styles()

    def _typed(self):
        if not self.canvas.active:
            return
        text = self.field.text()
        if re.search(r"[\r\n\t\u2028\u2029]", text):        # pasted lines become one
            at = self.field.caret()
            flat = re.sub(r"\s*[\r\n\u2028\u2029]\s*|\t", " ", text)
            self.field.setText(flat)
            at = max(0, at - len(text) + len(flat))
            self.field.pick(at, at)
        self.pending = self.field.text() != self._original()
        if not self.canvas.seen():
            self.canvas._reveal(*self.canvas.active)
        if not self.timer.isActive():       # while typing fast, keep showing what is there
            self.timer.start()

    # -- bold and italic

    def _range(self) -> tuple[int, int]:
        """The selection, or the word at the caret."""
        a, b = self.field.span()
        text = self.field.text()
        if a == b:
            while a and not text[a - 1].isspace():
                a -= 1
            while b < len(text) and not text[b].isspace():
                b += 1
        return a, b

    def _faces(self) -> list:
        """(bold, italic) of every letter the style buttons would change, as they look."""
        line, (a, b), pos, out = self.canvas.line(), self._range(), 0, []
        page, index = self.canvas.active
        looks = {}
        if thick := self.doc.thickened(page):
            # The page is read again with every change, so letters are known by their place.
            chars, last, fresh = self.doc.page_text(page).lines[index].chars, None, []
            own = set(chars)
            thick = {(c.text, round(c.x0, 1)) for c in chars if c in thick}
            for c in line.chars:
                known = c if c in own else c.was
                if c.text.isspace():
                    continue
                if known is None:       # a new letter looks like the one beside it
                    fresh.append(c)
                    continue
                last = looks[c] = (known.text, round(known.x0, 1)) in thick
                looks.update(dict.fromkeys(fresh, last))
                fresh = []
            looks.update(dict.fromkeys(fresh, bool(last)))
        for c in line.chars:
            if c.op and a < pos + len(c.text) and pos < b and not c.text.isspace():
                bold, italic = c.op.font.style[1:]
                out.append((bold or looks.get(c, False), italic))
            pos += len(c.text)
        return out

    def _show_styles(self):
        faces = self._faces()
        for k, which in enumerate(("bold", "italic")):
            b = self.bar.styles[which]
            on = bool(faces) and all(f[k] for f in faces)
            b.setChecked(on)
            why = self._no_style(which, not on) if faces else ""
            b.setEnabled(bool(faces) and not why)
            b.setToolTip(tip(why) or f"{which.title()} (Ctrl+{b.text()}). For the selection, or the "
                                "word at the caret.")

    def _no_style(self, which, want) -> str:
        """Why the file cannot show this text that way, if that is known already."""
        page, index = self.canvas.active
        line = self.doc.page_text(page).lines[index]
        if self.field.text() != line.text:
            return ""
        a, b = self._range()
        key = page, index, a, b, which, want, id(self.doc.state)
        if key not in self.styles:
            if len(self.styles) > 200:
                self.styles.clear()
            self.styles[key] = self.doc.can_style(page, index, a, b, **{which: want})
        return self.styles[key]

    def style_text(self, which: str):
        """Switch bold or italic for the selection, using a font the file already has."""
        if not self.canvas.active:
            return
        (page, index), (a, b) = self.canvas.active, self._range()
        faces, k = self._faces(), ("bold", "italic").index(which)
        if not faces:
            return
        want, align = not all(f[k] for f in faces), self.align
        at, picked = self.field.caret(), self.field.hasSelectedText()
        self.timer.stop()
        seen, lines = len(self.doc.state.touched.get(page, [])), self.doc.page_text(page).lines
        text = self.field.text()
        try:
            if text != self._original():        # keep what was typed first
                self.doc.edit_text(page, index, text, align)
        except ERRORS as exc:
            self._refuse(exc)
            return
        why = ""
        try:
            notes = self.doc.style_text(page, index, a, b, **{which: want})
        except ERRORS as exc:
            why, notes = str(exc), []
        boxes = self.doc.state.touched.get(page, [])[seen:]
        if boxes:
            self._kept(page, boxes, "that line", lines)
        self.select(page, index, a if picked else at, b if picked else None)
        if why:
            self._say(why, "warn")
        elif notes:
            self._say(" ".join(notes), "ok" if all(n.startswith("Added") for n in notes)
                      else "warn")

    # -- place and width

    def set_align(self, key: str):
        self.align = key
        self._show_align()
        if self.canvas.active and self.field.text() != self._original():
            self.pending = True
            self._preview()
        self.field.setFocus()

    def _show_align(self):
        self.bar.choices[self.align].setChecked(True)
        way, b = self.auto if self.align == "auto" else self.align, self.bar.align
        b.setProperty("icon_name", f"stays_{way}")
        b.setIcon(theme.icon(f"stays_{way}"))
        b.setAccessibleName(STAYS[way])
        b.setToolTip(f"{STAYS[way]} when the line gets longer or shorter. Choose what stays (Alt+Down)")

    def _show_fit(self, line):
        """How much of the column's width the line takes, when other lines show that width."""
        page, index = self.canvas.active or (self.last[0], line.index)
        lines = self.doc.page_text(page).lines
        found, cell = flow.fit(lines, line, index), rows.cell(self.doc, page, lines[index])
        if cell and len(flow.paragraph(lines, index)[0]) < 2:
            used, room = line.x1 - line.x0, cell[1] - cell[0]
            percent = round(100 * used / room)
            self.bar.tight = percent >= TIGHT
            self.bar.fit.setText(f"Cell {percent}% full")
            self.bar.fit.setToolTip(f"The text takes up {percent}% of the width between the lines "
                                    "beside it")
            return
        self.bar.tight = False
        if found:
            used, room, _ = found
            percent = round(100 * used / room) if room > 0 else 100
            self.bar.tight = percent >= TIGHT
            self.bar.fit.setText(f"Line {percent}% full")
            of = "its paragraph" if len(flow.paragraph(lines, index)[0]) > 1 else \
                "the widest line above or below it"
            self.bar.fit.setToolTip(f"The line takes up {percent}% of the width of {of}")

    def _original(self) -> str:
        page, index = self.canvas.active
        return self.doc.page_text(page).lines[index].text

    def _say(self, text="", role="muted"):
        """What needs attention goes next to the line, everything else to the status bar."""
        urgent, self.wrong = role in ("warn", "error"), text if role == "error" else ""
        self.message.say(text if urgent else "", role)
        if text and not urgent:
            self.status.emit(text, role)
        self.bar.done.setEnabled(role != "error")
        self.bar.flow.hide()
        self._place_bar()

    def _place_bar(self):
        picker, view = self.canvas.picker, self.canvas.viewport().rect()
        gone = not self.canvas.active and self._offered() and self.offer.what == "remove_row"
        self.things_bar.setVisible(bool((picker.things or gone) and not picker.dragging))
        if self.things_bar.isVisibleTo(self.canvas.viewport()):
            self.things_bar.put(picker.area(), view)
            self.things_bar.raise_()
        if not self.canvas.active:
            self.bar.hide()
            return
        self.bar.put(self.canvas.area(), self.canvas.viewport().rect())
        self.bar.show()
        self.bar.raise_()

    def _refuse(self, exc):
        """Leave the typed text on the page, marked, with the reason beside it."""
        self.timer.stop()
        if str(exc) == OFF_PAGE:
            self._preview()         # the page shows best where the text goes
        else:
            self.canvas.set_draft(self.field.text(), *self._without(exc))
            self._caret()
            self.bar.tight = False      # what it showed was the width of the text before
            self._say(str(exc), "error")
        self.field.setFocus()

    def _without(self, exc) -> tuple:
        """(letters that cannot be drawn, the page with others in their place) for a failed edit."""
        letters, text = set(getattr(exc, "chars", ())), self.field.text()
        # A wide letter keeps the room; the page view covers it with the one that was typed.
        old = self._original()
        stand = next((ch for ch in "mMwWnoe" if ch in old and ch not in letters), " ")
        for _ in range(3 if letters else 0):    # each font names only the letters it lacks
            blank = "".join(stand if ch in letters else ch for ch in text)
            try:
                data, result = self.doc.preview_text(*self.canvas.active, blank, self.align)
            except ERRORS as more:
                new = set(getattr(more, "chars", ())) - letters
                if not new:
                    break
                letters |= new
                continue
            if len(result.line.edges()) == len(text) + 1:
                return letters, (data, result.line, result.boxes)
            break
        return letters, None

    def _preview(self):
        """Show the edited page as the saved file will draw it."""
        if not self.canvas.active:
            return
        self.timer.stop()
        text, (page, index) = self.field.text(), self.canvas.active
        if text == self._original():
            self.canvas.set_preview(None)
            self._caret()
            self._show_fit(self.canvas.line())
            self._say()
            return
        try:
            data, result = self.doc.preview_text(page, index, text, self.align)
        except ERRORS as exc:
            self._refuse(exc)
            return
        self.canvas.set_preview(data, result.line, result.boxes)
        self._caret()
        self._show_fit(result.line)
        if not text.strip():
            self._say("Deleting a whole line leaves a gap; other lines do not move up.", "warn")
            return
        notes, lines = result.notes, self.doc.page_text(page).lines
        wide, into = flow.overflows(lines, result.line, index), flow.runs_into(
            lines, result.line, index)
        if result.off_page:
            self.canvas.bad = True
            self._say("Part of this line would be cut off. Shorten the text or move the extra "
                      "words down." if wide else OFF_PAGE, "error")
        else:
            if wide:
                notes = [*to_say(notes),
                         "The words on this line are now close together."
                         if result.align == "width" else
                         "This line is now wider than its paragraph."]
            if into:
                notes = [n for n in notes if not n.startswith("The line now runs into")]
                notes = [*notes, f"It runs into “{shorten(into.text.strip(), 24)}”."
                         if wide else f"This now runs into “{shorten(into.text.strip(), 24)}”. "
                                      "Shorten it."]
            elif flow.crosses(self.doc, self.doc.page_text(page), result.line, index):
                notes = [*notes, "This now crosses the border beside it. Shorten it."]
            warn = [n for n in notes if not n.startswith("Added")]
            self._say(" ".join(notes), "warn" if warn else "ok")
        if wide:
            self.bar.flow.show()
            self._place_bar()

    def finish(self) -> bool:
        """Keep the current edit. Returns False if it cannot be made."""
        self.canvas.picker.settle()
        if not self.canvas.active:
            return True
        # What is on screen can stand in for the saved page only if it shows the latest typing.
        shown = None if self.timer.isActive() else self.canvas.drawn()
        self.timer.stop()
        text, (page, index) = self.field.text(), self.canvas.active
        lines = self.doc.page_text(page).lines
        if text == lines[index].text:
            self._deselect()
            return True
        was = self.doc.page_text(page)
        flow.crosses(self.doc, was, was.lines[index], index)    # finds the rules while they are there
        try:
            result = self.doc.edit_text(page, index, text, self.align)
        except ERRORS as exc:
            self._refuse(exc)
            return False
        said = ""
        if result.line:
            clash = ""
            if into := flow.runs_into(lines, result.line, index):
                said = f"The line you just changed runs into “{shorten(into.text.strip(), 24)}”."
                clash = "Runs into other text"
            elif flow.crosses(self.doc, was, result.line, index):
                said = "The line you just changed crosses the border beside it."
                clash = "Crosses a border"
            if clash and self.doc.steps:
                self.clashes[self._clash_key(self.doc.steps[-1])] = clash
            elif result.align != "width" and flow.overflows(lines, result.line, index):
                said = "The line you just changed is wider than its paragraph."
        self._kept(page, result.boxes, "that line", lines, shown, said)
        return True

    def flow(self):
        """Keep the edit and carry the words that do not fit into the following lines."""
        page, index = self.canvas.active
        self.timer.stop()
        seen, lines = len(self.doc.state.touched.get(page, [])), self.doc.page_text(page).lines
        try:
            self.doc.edit_flow(page, index, self.field.text())
        except ERRORS as exc:
            # Trying does not make the line itself any better than it was.
            self._say(str(exc), "error" if self.canvas.bad else "warn")
            self.field.setFocus()
            return
        self._kept(page, self.doc.state.touched[page][seen:], "that paragraph", lines)

    def cancel(self):
        if self.canvas.active:
            self._deselect()
            self.canvas.setFocus()
            self.status.emit("", "muted")       # whatever it said was about this line

    def _kept(self, page, boxes, what, lines, shown=None, said=""):
        """Show the new page at once, then check it against the one before.

        said: what is worth knowing about the edit even if that check finds nothing.
        """
        self.check_now()
        self._deselect()
        old = self.canvas.view
        self.canvas.view = None
        self.canvas.reload(shown)
        # Pages can share their content, and then the same edit shows on all of them.
        before = self.doc.undo_stack[-1] if self.doc.undo_stack else None
        was = before.touched if before else {}
        if before:
            said = f"{self.doc.elsewhere(before, page)} {said}".strip()
        also = {p: b[len(was.get(p, [])):] for p, b in self.doc.state.touched.items()
                if p != page and len(b) > len(was.get(p, []))}
        self.unchecked = old, page, boxes, what, lines, self.doc.state, said, also
        self.check_timer.start()
        self.status.emit("", "muted")
        self._find_again(page)
        self._thumbs(False)
        self._list_changes()
        self.changed.emit()

    def _check_on(self):
        """Do the next piece of the check, so that typing never has to wait for all of it."""
        if self.unchecked:
            self.checking = self.checking or self._check()
            if next(self.checking, True) is None:
                self.check_timer.start(0)

    def check_now(self):
        """Finish the check of the last edit before anything else happens to the document."""
        self.check_timer.stop()
        if self.unchecked:
            for _ in self.checking or self._check():
                pass

    def _check(self):
        """Compare the page with how it looked before the last edit.

        Nothing outside the edit may differ, and PDFium, which reads the file on its own, must
        put every letter where this program does. If it does not, the edit is taken back.
        """
        old, page, boxes, what, lines, state, said, also = self.unchecked
        now = self.canvas.page(page)
        outside, _, _ = yield from difference_steps(old[page], now, boxes, 1.5)
        for p, b in list(also.items())[:20]:
            yield
            outside += (yield from difference_steps(old[p], self.canvas.page(p), b, 1.5))[0]
        yield
        wrong = moved_wrongly(now, self.doc.page_text(page).lines, boxes, old[page], lines) \
            if self.doc.state is state else None
        self.unchecked = self.checking = None
        old.close()
        if wrong:
            self.doc.undo()
            self.doc.redo_stack.pop()
            self.reload()
            self.changed.emit()
            letters = "”, “".join(dict.fromkeys(ch.text for ch in wrong[:4]))
            self.status.emit(f"That change was taken back: “{letters}” would have been drawn in "
                             "the wrong place.", "error")
        elif outside:
            self.status.emit(f"Page {page + 1}: something outside {what} looks different. Open "
                             "Check to see where.", "warn")
        elif said:
            self.status.emit(said, "warn")
        else:
            self.status.emit(f"Page {page + 1} checked: only {what} changed.", "ok")

    # -- the list of changes

    def _list_changes(self):
        """One entry per line of the page, however often it was edited, and per other change."""
        by_place, newest = {}, None
        for i, s in enumerate(self.doc.steps):
            # What was moved, copied or added stays a change of its own: the next one builds on it.
            newest = by_place.setdefault(s.place if s.place and s.kind != "object" else i, [])
            newest.append(s)
        # A line that reads and looks as it did at first is no change any more.
        groups = [g for g in by_place.values() if any(s.kind != "text" for s in g)
                  or g[0].before != g[-1].after]
        # In the order of the pages, as they are read; metadata comes last. The text of a line that
        # was added comes right after that change, not where the line was that it was made from.
        added = {s.again.keywords["mark"]: s.place for s in self.doc.steps if s.kind == "object"}

        def height(s):
            p = s.place or (0, 0, 0, 0)
            new = [added[m] for m in p[4:] if m in added] if s.kind != "object" else []
            return p[1], 0.01 - new[-1][2] if new else -p[2], p[3]
        groups.sort(key=lambda g: (g[0].page is None, g[0].page or 0, *height(g[0])))
        self.groups = groups
        self.newest = None
        self.changes.clear()
        self.changes_message.say()
        n = len(groups)
        # Thousands of rows are laid out a few at a time. The scroll bar is there from the start
        # then, because its arrival would make the rows narrower and begin the work again.
        many = n > MANY
        self.changes.setLayoutMode(QListWidget.LayoutMode.Batched if many
                                   else QListWidget.LayoutMode.SinglePass)
        self.changes.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn if many else Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        known, self.entries = self.entries, {}
        for g in groups:
            clash = self._clash(g[-1])
            key = theme.c["ok"], clash, *g  # the colours of the text come from the theme
            self.entries[key] = say = known.get(key) or cache(partial(self._entry, g, clash))
            it = Entry(say)
            self.changes.addItem(it)
            if g is newest:
                self.newest = it
        self.changes_title.setText(f"Changes ({n})" if n else "Changes")
        self.hint.setVisible(not n)
        self.changes.setVisible(bool(n))
        self.old_btn.setVisible(bool(n))        # or it looks the same
        self._can_take_back()
        self._show_newest()

    def _show_newest(self, *_):
        """Scroll to the change that was just made, as soon as its row has a place."""
        if self.newest and self.changes.visualItemRect(self.newest).isValid():
            it, self.newest = self.newest, None
            self.changes.scrollToItem(it)

    @staticmethod
    def _clash_key(step) -> tuple:
        return step.page, step.place, step.after

    def _clash(self, step) -> str:
        """What a line that was changed still runs into, if it did when it was kept."""
        clash = self.clashes.get(self._clash_key(step), "")
        if clash.startswith("Runs") and (index := self.doc.locate(step)) is not None:
            lines = self.doc.page_text(step.page).lines
            line = lines[index]
            if not any(o is not line and o.host is not line and o.text.strip()
                       and abs(o.angle - line.angle) < 0.01
                       and abs(o.base - line.base) < 0.6 * line.main.height
                       and o.x0 < line.x1 and line.x0 < o.x1 for o in lines):
                return ""       # the other text has changed since
        return clash

    @staticmethod
    def _entry(g, clash="") -> tuple[str, str, str]:
        """(what a screen reader says, rich text, tooltip) for the changes to one line."""
        texts = [s for s in g if s.kind == "text"]
        styles = ", ".join(dict.fromkeys(s.label for s in g if s.kind == "style"))
        where = f"Page {g[0].page + 1}" if g[0].page is not None else g[0].label
        if texts:
            before, after = texts[0].before, texts[-1].after
            body = marked(before, after)
            said = f"{where}: " + ", ".join(
                f"{old.strip() or 'nothing'} became {new.strip() or 'nothing'}"
                for kind, old, new in pieces(before, after) if kind == "changed")
            where += f", {styles.lower()}" if styles else ""
        elif g[0].kind == "style":
            body, said = escape(g[0].after), f"{where}: {styles}, {g[0].after}"
            where += f", {styles.lower()}"
        elif g[0].kind == "object":
            body, what = escape(g[0].label), shorten(g[0].after, 60)
            said = f"{where}: {body}" + (f", {what}" if what else "")
            body += f' <span class="muted">{escape(what)}</span>' if what else ""
        else:
            body = marked(g[0].before, g[0].after) if g[0].before != g[0].after else ""
            said = f"{where}: {g[0].after}"
        about = tip("\n".join(filter(None, (shorten(g[0].before, 400), "↓",
                                            shorten(texts[-1].after, 400))))) if texts else ""
        if clash:
            said += f". {clash}"
            body += f'<br><span style="color:{theme.c["warn"]}">{escape(clash)}</span>'
        return said, f'<span class="muted">{escape(where)}</span><br>{body}', about

    def _chosen(self) -> list:
        """The rows of the changes that are selected."""
        return sorted(i.row() for i in self.changes.selectionModel().selectedRows())

    def _can_take_back(self):
        n = len(self._chosen())
        self.back_btn.setVisible(n > 0)
        self.back_btn.setText(f"Take back {n:,}" if n > 1 else "Take back")
        self.back_btn.setToolTip(
            "Undo these changes and keep the others (Delete)" if n > 1 else
            "Undo only this change and keep the others (Delete)")

    def _go_to_change(self, _=None):
        rows = self._chosen()
        if len(rows) != 1:          # more are being selected
            return
        if self.canvas.active and not self.finish() or rows[0] >= len(self.groups):
            return
        step = self.groups[rows[0]][0]
        if step.page is None:
            self.metadataWanted.emit()
            return
        self.show_step(step)

    def show_step(self, step):
        """Go to the line that a change was made in and mark it for a moment."""
        index = self.doc.locate(step)
        if step.kind == "object" and step.place:
            # A thing that was moved is marked where it is, unless the move was just undone.
            there = step.place[6:] and any(s is step for s in self.doc.steps)
            self.canvas.point_at(step.page, step.place[6:] if there else step.place[:6])
        elif index is None:
            self.canvas.go_to(step.page)
        else:
            self.canvas.point_out(step.page, index)

    def take_back(self):
        """Remove the selected changes and keep all the others."""
        self.canvas.picker.settle()
        if not (rows := self._chosen()):
            return
        steps = [s for i in rows for s in self.groups[i]]
        if len(rows) == len(self.groups):
            steps = self.doc.steps          # with those that only led back to the first text
        if self.canvas.active and not self.finish():
            return
        try:
            self.doc.take_back(steps)
        except ERRORS as exc:
            self.changes_message.say(str(exc), "warn")
            return
        self.reload()
        self.changed.emit()
        if self.groups:
            self.changes.setCurrentRow(min(rows[0], len(self.groups) - 1))
        else:
            self.canvas.setFocus()          # the list is gone
        self.status.emit("Taken back. Undo brings the change back." if len(rows) == 1 else
                         f"{len(rows):,} changes taken back. Undo brings them back.", "ok")

    # -- find and replace

    def focus_find(self):
        self.canvas.picker.settle()
        if self.canvas.active and self.field.hasSelectedText():
            self.find_field.setText(self.field.selectedText())
        self.find_field.setFocus()
        self.find_field.selectAll()

    def focus_replace(self):
        """To what comes in instead, or to what to look for if there is nothing yet."""
        if self.finder.isVisibleTo(self) and not self.field.hasSelectedText():
            self.with_field.setFocus()
            self.with_field.selectAll()
        else:
            self.focus_find()

    def _find_changed(self, *_):
        """A different search: wait for a pause in the typing, then look."""
        q = self.find_field.text()
        self.finder.setVisible(bool(q.strip()))
        self._room()
        self.find_message.say()
        self.find_timer.stop()
        self.find_wait.stop()
        self._ask_nobody()
        self.hits, self.at, self.todo, self.later, self.jump = {}, None, [], [], True
        self._show_hits()
        if q.strip() and self.doc:
            self.count.setText("Searching…")
            self.find_wait.start()

    def _call_helpers(self):
        """Have other processes ready to read a long document, for as long as it is searched."""
        if self.doc and self.doc.page_count >= LONG:
            self.helpers = self.helpers or Helpers(self.doc)
            self.rest_timer.start()

    def dismiss(self):
        """End the helpers. A search that is going on finishes without them."""
        self._ask_nobody()
        if self.helpers:
            self.helpers.close()
        self.helpers = None

    def _rest(self):
        """Nobody has searched for a while, so give the memory back."""
        if self.asked:
            self.rest_timer.start()
        else:
            self.dismiss()

    def _ask_nobody(self):
        """Take back the pages that helpers have not answered for yet."""
        for f, pages in self.asked.items():
            f.cancel()
            self.todo += pages
        self.asked = {}

    def _find_begin(self):
        here = self.canvas.current
        self.order = [*range(here, self.doc.page_count), *range(here)]
        self.asked, self.todo, self.later, self.closely = {}, list(self.order), [], False
        self._call_helpers()
        self._find_slice()

    def _find_again(self, page=None):
        """Search again after an edit: only the page it was on, if that is known.

        Pages can share content, and then all that draw what was edited are searched again.
        """
        if page is not None:
            open_ = {*self.todo, *self.later, *(p for ps in self.asked.values() for p in ps)}
            again = [page, *(p for p in self.doc.unread() if p != page and p not in open_)]
            for p in again:
                self.plain.pop(p, None)
        if not self.find_field.text().strip() or self.find_wait.isActive():
            return
        self._ask_nobody()
        if page is None:
            self.hits, self.later, self.closely = {}, [], False
            self.todo = list(range(self.doc.page_count))
        else:
            for p in again:
                self.hits.pop(p, None)
            self.later = [p for p in self.later if p != page]
            self.todo = [*again, *(p for p in self.todo if p != page)]
        self.jump = False
        self.find_timer.start(1)

    def _may_have(self, page, query) -> bool:
        if page not in self.plain:
            self.plain[page] = plain(self.canvas.page(page))
        return may_have(self.plain[page], query)

    def _find_slice(self):
        """Search for a moment, then let the window breathe, so long files never freeze it."""
        q, case, had = self.find_field.text(), self.case.isChecked(), bool(self.hits)
        until, ask = perf_counter() + (0.04 if self.doc.page_count < LONG else 0.012), []
        for f in [f for f in self.asked if f.done()]:
            pages, answer = self.asked.pop(f), self.helpers.answer(f)
            for page, words in answer or ():
                if words:
                    self.doc.learn(page, words)
                    self._found(page, self.doc.find_on(page, q, case))
                else:
                    self.later.append(page)
            if answer is None:          # whatever was wrong, this process will see it too
                self.alone.update(pages)
                self.todo = pages + self.todo
        while (self.todo or not ask and self._last_ones()) and perf_counter() < until:
            page = self.todo.pop(0)
            found = self.doc.find_on(page, q, case, read=False)
            if found is None and self.helpers and self.helpers.ready and page not in self.alone:
                ask.append(page)
                continue
            if found is None:
                if not self.closely and not self._may_have(page, q):
                    self.later.append(page)
                    continue
                found = self.doc.find_on(page, q, case)
            self._found(page, found)
        if ask:
            asked = self.helpers.search(self.doc, ask, q, case, self.closely)
            self.asked |= asked
            self.todo += [] if asked else ask
        if self.looking:
            self.find_timer.start(15 if self.asked and not self.todo else 1)
        if self.at and self.at not in self.hits.get(self.at.page, ()):
            self.at = None
        if self.jump and self.hits:
            self._jump_to_first()
        now = perf_counter()
        if not self.looking or not had or now > self.shown_at + 0.5:
            self._show_hits()
        elif now > self.shown_at + 0.1:
            self._show_count()
        if not self.looking and not self.find_message.text() and (bad := self.doc.not_read()):
            self.find_message.say(f"The text of page{'s' * (len(bad) > 1)} "
                                  f"{some([p + 1 for p in bad])} cannot be read, so "
                                  "nothing is found there.", "warn")

    @property
    def looking(self) -> bool:
        """Whether a search is not finished yet."""
        return bool(self.todo or self.asked or self.later)

    def _last_ones(self) -> bool:
        """When all other pages are done, go on with those that are not likely to have a match."""
        if self.later and not self.asked:
            self.todo, self.later, self.closely = sorted(self.later), [], True
        return bool(self.todo)

    def _found(self, page, found):
        if found:
            self.hits[page] = found
        else:
            self.hits.pop(page, None)

    def _jump_to_first(self):
        """Go to the first match from here on, as soon as no page before it is still open."""
        still = {*self.todo, *(p for pages in self.asked.values() for p in pages)}
        for page in self.order:
            if page in still:
                return
            if page in self.hits:
                self.jump, self.at = False, self.hits[page][0]
                self.canvas.picker.clear()      # what is done next is meant for the match
                self.canvas.point_out(page, self.at.line, self.at.start, self.at.end, False)
                return

    def _flat(self) -> list:
        return [h for page in sorted(self.hits) for h in self.hits[page]]

    def _position(self) -> int:
        """The number of the current match, or 0 if there is none."""
        if not self.at or self.at not in (here := self.hits.get(self.at.page, [])):
            return 0
        return here.index(self.at) + 1 + sum(
            len(found) for page, found in self.hits.items() if page < self.at.page)

    def _show_hits(self):
        self._list_hits(self._position())
        self._show_count()
        self.shown_at = perf_counter()

    def _list_hits(self, at: int):
        """List as many matches as there is room for: the first ones, or those around number at."""
        half = MOST_ROWS // 2
        begin, before, listed = max(0, (max(at, 1) - 1) // half - 1) * half, 0, []
        for page in sorted(self.hits):
            found = self.hits[page]
            if before + len(found) > begin:
                listed += found[max(0, begin - before):]
            before += len(found)
            if len(listed) >= MOST_ROWS:
                break
        rows = [(h, self.doc.words(h.page).lines[h.line]) for h in listed[:MOST_ROWS]]
        if rows != self.rows:
            self.rows = rows
            self._fill_results()
        self.begin = begin

    def _fill_results(self):
        self.results.clear()
        for h, text in self.rows:
            front, found = text[:h.start], text[h.start:h.end]
            back = text[h.end:]
            if h.next_line is not None:
                more = self.doc.words(h.page).lines[h.next_line]
                found, back = f"{found} {more[:h.next_end].strip()}", more[h.next_end:]
            it = QListWidgetItem(f"Page {h.page + 1}: {text}")
            it.setData(HTML, f'<span class="muted">{h.page + 1}</span>&nbsp; '
                             f"{escape(shorten(front, 14, 'left'))}<b>{escape(found)}</b>"
                             f"{escape(shorten(back, max(6, 21 - len(found))))}")
            it.setData(ROLE, h)
            self.results.addItem(it)
        self.results.setVisible(len(self.rows) > 1)
        self.results.setFixedHeight(min(176, 34 * len(self.rows) + 4))
        self._room()

    def _show_count(self):
        q, n, at = self.find_field.text().strip(), sum(map(len, self.hits.values())), \
            self._position()
        if not q:
            text = ""
        elif self.looking:
            text = f"{n:,} so far, searching…"
        elif not n:
            text = "No matches"
        else:
            text = f"{at:,} of {n:,}" if at else f"{n:,} match" + "es" * (n > 1)
        self.count.setText(text)
        free = bool(self.doc) and not self.doc.locked
        for b in (self.prev_btn, self.next_btn):
            b.setEnabled(bool(n))
        for b in (self.one_btn, self.all_btn):
            b.setEnabled(bool(n) and free)
        self.with_field.setEnabled(free)
        self.canvas.hits, self.canvas.hit_now = self.hits, self.at
        self.canvas.viewport().update()
        if at and not 0 < at - self.begin <= len(self.rows):
            self._list_hits(at)
        if at and at - self.begin <= self.results.count():
            self.results.setCurrentRow(at - self.begin - 1)

    def _look_at(self, hit):
        """Go to a match without starting to edit it."""
        if self.canvas.active and not self.finish():
            return
        self.canvas.picker.put_down()
        self._find_now()
        if hit in self.hits.get(hit.page, ()):
            self.at = hit
            self.canvas.point_out(hit.page, hit.line, hit.start, hit.end, False)
        self._show_count()

    def _find_now(self):
        """Finish searching the page that was just edited, so matches are where they say."""
        if self.find_wait.isActive():
            self.find_wait.stop()
            self._find_begin()
        elif len(self.todo) == 1 and not self.later and self.find_timer.isActive():
            self.find_timer.stop()
            self._find_slice()

    def find_next(self, step=1):
        if not self.find_field.text().strip() or (self.canvas.active and not self.finish()):
            return
        fresh = self.find_wait.isActive()
        self._find_now()
        flat = self._flat()
        if not flat:
            return
        if self.at in flat:
            k = flat.index(self.at) + (0 if fresh else step)
        else:
            here = [i for i, h in enumerate(flat) if h.page >= self.canvas.current]
            k = here[0] if here else 0
        self._look_at(flat[k % len(flat)])

    def replace_one(self):
        """Replace the match being looked at, then show the next one."""
        if not self.one_btn.isEnabled() or (self.canvas.active and not self.finish()):
            return
        if not may_change(self, self.doc):
            return
        self._find_now()
        if not self.at:
            self.find_next()
            return
        hit, new = self.at, self.with_field.text()
        page = hit.page
        if hit not in self.doc.find_on(page, self.find_field.text(), self.case.isChecked()):
            self._find_again(page)          # something else changed it since it was found
            return
        seen, lines = len(self.doc.state.touched.get(page, [])), self.doc.page_text(page).lines
        try:
            notes = self.doc.replace_match(hit, self.doc.cased(
                hit, self.find_field.text(), new, self.case.isChecked()))
        except ERRORS as exc:
            self.find_message.say(str(exc), "error")
            return
        focus = self.with_field.hasFocus()
        self._kept(page, self.doc.state.touched.get(page, [])[seen:], "that text", lines)
        self.canvas.picker.renew()
        self.hits[page] = self.doc.find_on(page, self.find_field.text(), self.case.isChecked())
        if not self.hits[page]:
            del self.hits[page]
        self.todo = [p for p in self.todo if p != page]
        self.later = [p for p in self.later if p != page]
        after = (page, hit.line, hit.start + len(new))
        flat = self._flat()
        self.at = next((h for h in flat if (h.page, h.line, h.start) >= after),
                       flat[0] if flat else None)
        if self.at:
            self.canvas.point_out(self.at.page, self.at.line, self.at.start, self.at.end, False)
        self._show_hits()
        warn = [n for n in notes if not n.startswith("Added")]
        self.find_message.say(" ".join(notes), "warn" if warn else "ok")
        if focus:
            self.with_field.setFocus()

    def replace_all(self):
        if self.canvas.active and not self.finish() or not may_change(self, self.doc):
            return
        self.check_now()
        self._find_now()
        pages = sorted(self.hits) if not self.looking else None
        self.find_timer.stop()
        self._ask_nobody()
        n = self.doc.page_count if pages is None else len(pages)
        helpers = self.helpers if self.helpers and self.helpers.ready and n > ALONE else None
        box = QProgressDialog("Replacing text", "Stop", 0, n, self)
        box.setWindowTitle("Replace all")
        box.setWindowModality(Qt.WindowModality.WindowModal)
        box.setMinimumDuration(500)

        def progress(done, total):
            box.setLabelText(f"Replacing text, page {done + 1} of {total}")
            if box.value() != done:
                box.setValue(done)
            else:       # the box only lets the window work when the number is a new one
                QApplication.processEvents()
            return not box.wasCanceled()
        done: set = set()
        said: dict = {}
        try:
            n, failed = self.doc.replace_all(
                self.find_field.text(), self.with_field.text(), self.case.isChecked(), progress,
                pages, helpers, done, said)
        except (ReadOnly, DamagedPdf) as exc:
            self.find_message.say(str(exc), "error")
            return
        finally:
            stopped = box.wasCanceled()
            box.close()
            box.deleteLater()
        self.reload()
        if stopped:
            self.find_message.say("Stopped. Nothing was replaced.")
            return
        self.changed.emit()
        text = f"Replaced {n} on {len(done)} page{'s' * (len(done) != 1)}." if n else \
            "Nothing was replaced."
        if failed := [f for f in failed if f[1]]:       # the others are pages without any text
            many = len(failed) > 1
            text += f" {len(failed)} line{'s' * many} could not be changed and " \
                    f"{'are' if many else 'is'} still in the list. " \
                    f"Page {failed[0][0] + 1}: {failed[0][2]}"
        text = " ".join([text, *list(said)[:3]])
        warn = failed or any(not s.startswith("Added") for s in said)
        self.find_message.say(text, "warn" if warn else "ok")
        self.canvas.setFocus()      # the buttons are off now; undo has to work from here
        if n:
            self.status.emit("Open Check to see every replaced line and that nothing else changed.",
                             "muted")
