"""Main window."""
from __future__ import annotations

import os
import sys
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QRect, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from . import theme
from .keeper import Keeper
from .preferences import Preferences
from .widgets import (
    Elided,
    Message,
    announce,
    button,
    label,
    plain_box,
    reason,
    recolor,
    row,
    some,
    tip,
    tool,
)

PDFS = "PDF files (*.pdf)"


class Start(QWidget):
    """First screen: open a file or go back to a recent one."""

    def __init__(self, window):
        super().__init__(objectName="page")
        self.window_ = window
        outer = QVBoxLayout(self)
        outer.addStretch(2)
        box = QWidget()
        box.setFixedWidth(480)
        v = QVBoxLayout(box)
        v.setSpacing(10)
        mark = QLabel(pixmap=app_icon().pixmap(48, 48), alignment=Qt.AlignmentFlag.AlignLeft)
        mark.setAccessibleName("SameSamePDF")
        v.addWidget(mark)
        v.addSpacing(4)
        v.addWidget(label("Open a PDF to edit it", "title"))
        v.addWidget(label("Change text, tables, pictures and metadata. The rest of the file stays as "
                          "it was.", "muted"))
        v.addSpacing(8)
        self.open_btn = button("Open PDF…", "primary", "open", "Ctrl+O", window.choose)
        v.addLayout(row(self.open_btn, None))
        v.addWidget(label("You can also drop a file anywhere in this window.", "muted"))
        self.message = Message()
        v.addWidget(self.message)
        self.kept = QWidget()
        self.kept.setLayout(QVBoxLayout())
        self.kept.layout().setContentsMargins(0, 16, 0, 0)
        self.kept.layout().setSpacing(6)
        v.addWidget(self.kept)
        v.addSpacing(16)
        self.recent_title = label("Recent files", "heading")
        v.addWidget(self.recent_title)
        self.recent = QVBoxLayout()
        self.recent.setSpacing(2)
        v.addLayout(self.recent)
        outer.addWidget(box, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(3)
        outer.addWidget(label(f"SameSamePDF {__version__}", "muted"), 0,
                        Qt.AlignmentFlag.AlignHCenter)

    def show_kept(self, notes):
        """Offer the unsaved changes that closed sessions have left."""
        lay = self.kept.layout()
        while lay.count():
            lay.takeAt(0).widget().deleteLater()
        self.kept.setVisible(bool(notes))
        if notes:
            lay.addWidget(label("Unsaved changes", "heading"))
            lay.addWidget(label("The program closed before these were saved.", "muted"))
        for note in notes[:4]:
            name, line = Elided("", Qt.TextElideMode.ElideMiddle, 60), QWidget()
            name.setText(f"{note.path.name}, {moment(note.when)}")
            name.setToolTip(tip(str(note.path)))
            yes, no = button("Restore"), button("Delete…", "link")
            for b, what, slot in ((yes, "Restore", self.window_.restore),
                                  (no, "Delete", self.window_.forget)):
                b.setAccessibleName(f"{what} the changes to {note.path.name}")
                b.clicked.connect(lambda _=False, slot=slot, note=note: slot(note))
            line.setLayout(row(name, yes, no))
            line.layout().setStretch(0, 1)
            lay.addWidget(line)

    def refresh(self, paths):
        while self.recent.count():
            self.recent.takeAt(0).widget().deleteLater()
        files = named(paths[:6])
        self.recent_title.setVisible(bool(files))
        for name, p in files:
            self.recent.addWidget(button(name, "recent", tip=tip(p),
                                         slot=lambda p=p: self.window_.open(p)))


def named(paths) -> list[tuple[str, str]]:
    """(name for a button or a menu, path), with the folder where two files have one name."""
    names = [Path(p).name for p in paths]
    return [((n if names.count(n) < 2 else f"{n}  in {Path(p).parent.name}").replace("&", "&&"), p)
            for n, p in zip(names, paths)]


def moment(when: float) -> str:
    t = time.localtime(when)
    if t[:3] == time.localtime()[:3]:
        return time.strftime("today at %H:%M", t)
    return f"{t.tm_mday} {time.strftime('%B %Y at %H:%M', t)}"


TITLE_BAR = 40      # room for the title bar and the edge of the window


def app_icon() -> QIcon:
    return QIcon(str(Path(__file__).parent / "assets" / "samesamepdf.ico"))


def app_settings() -> QSettings:
    """The user's settings. The portable copy keeps them beside the program instead."""
    here = Path(sys.executable).with_name("portable.ini")
    if getattr(sys, "frozen", False) and here.exists():
        return QSettings(str(here), QSettings.Format.IniFormat)
    return QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                     "SameSamePDF", "SameSamePDF")


def first_place(room: QRect) -> QRect:
    """Where the window opens the first time: in the middle, with nothing behind the taskbar."""
    w, h = min(1320, room.width() - 24), min(860, room.height() - TITLE_BAR - 8)
    return QRect(room.x() + (room.width() - w) // 2,
                 room.y() + TITLE_BAR + (room.height() - TITLE_BAR - h) // 2, w, h)


class Window(QMainWindow):
    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.fault = ""
        self.settings = settings or app_settings()
        self.prefs = Preferences(self.settings, self)
        self.doc, self.level = None, ""
        self.keeper = Keeper(Path(self.settings.fileName()).with_name("unsaved"), self)
        self.keeper.on = self.prefs.on("recovery")
        self.setWindowTitle("SameSamePDF")
        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)
        room = self.screen().availableGeometry()
        self.setMinimumSize(min(760, room.width()), min(520, room.height() - TITLE_BAR))
        if not self.restoreGeometry(self.settings.value("window", b"")):
            self.setGeometry(first_place(room))
        root = QWidget()
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self._topbar())
        self.stack = QStackedWidget()
        v.addWidget(self.stack, 1)
        self.start = Start(self)
        self.stack.addWidget(self.start)
        self.edit = self.meta = self.check = None
        foot = QWidget(objectName="foot")
        foot.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        f = QHBoxLayout(foot)
        f.setContentsMargins(14, 3, 14, 3)
        self.status = Elided()
        self.status.setMinimumHeight(18)    # as high as its icon, which comes and goes
        self.status_icon = label("")
        f.addWidget(self.status_icon)
        f.addWidget(self.status, 1)
        self.said = QTimer(self, singleShot=True, interval=9000, timeout=lambda: self.say(""))
        foot.setFixedHeight(42)         # on every screen and with any message, so that nothing jumps
        self.foot = foot
        v.addWidget(foot)
        foot.hide()
        self._shortcuts()
        if not self.prefs.on("recent"):
            self.settings.remove("recent")      # another window may have written there after all
        self.start.refresh(self._recent())
        self.start.show_kept(self.keeper.left())
        self.start.open_btn.setFocus()
        self._update()
        self.prefs.changed.connect(self._set)
        self.dressing = False
        QApplication.instance().styleHints().colorSchemeChanged.connect(self._theme)

    def _load_views(self):
        """The PDF engine takes a moment to load, so it loads after the window shows."""
        if self.edit:
            return
        from .check_view import CheckView
        from .edit_view import EditView
        from .metadata_view import MetadataView
        self.edit, self.meta, self.check = EditView(self.prefs), MetadataView(
            self.settings, self.prefs), CheckView()
        for w in (self.edit, self.meta, self.check):
            self.stack.addWidget(w)
        self.foot.layout().addWidget(self.edit.foot)
        for w in (self.edit, self.meta):
            w.changed.connect(self._changed)
            w.status.connect(self.say)
        self._mode_changed()
        self.edit.metadataWanted.connect(lambda: self.show_tab(2))
        self.edit.field.textEdited.connect(lambda _: self._update_save())
        self.edit.settled.connect(self._update_save)
        c = self.edit.canvas
        for keys, slot in (("Ctrl++", lambda: c.set_zoom(c.zoom * 1.2)),
                           ("Ctrl+=", lambda: c.set_zoom(c.zoom * 1.2)),
                           ("Ctrl+-", lambda: c.set_zoom(c.zoom / 1.2)),
                           ("Ctrl+0", lambda: c.set_zoom(None))):
            QShortcut(QKeySequence(keys), self.edit, slot)

    def _topbar(self):
        bar = QWidget(objectName="topbar")
        bar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(6)
        self.name = Elided("heading", Qt.TextElideMode.ElideMiddle, 60)
        self.dot = label("", "muted")
        left = QWidget()
        self.open_more = tool("down", "Recent files", "Open a recent file")
        self.open_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.recent_menu = QMenu(self.open_more)
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        self.open_more.setMenu(self.recent_menu)
        left.setLayout(row(tool("open", "Open", "Open a PDF (Ctrl+O)", self.choose),
                           self.open_more, self.name, self.dot, None, spacing=4))
        left.layout().setStretch(4, 1)
        lay.addWidget(left, 1)
        self.tabs = QButtonGroup(self)
        for i, (name, about) in enumerate((("Edit", "Change text on the page"),
                                         ("Metadata", "Title, author, dates and other fields"),
                                         ("Check", "See everything that changed"))):
            b = button(name, "tab", tip=f"{about} (Ctrl+{i + 1})")
            b.setCheckable(True)
            self.tabs.addButton(b, i + 1)
            lay.addWidget(b)
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, lambda i=i: self.show_tab(i + 1))
        self.tabs.idClicked.connect(self.show_tab)
        self.undo_btn = tool("undo", "Undo", "Undo (Ctrl+Z)", self.undo)
        self.redo_btn = tool("redo", "Redo", "Redo (Ctrl+Y)", self.redo)
        self.save_btn = button("Save", "primary", tip="Save (Ctrl+S)", slot=self.save)
        self.save_more = tool("down", "Save options", "Save options")
        self.save_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.save_more)
        menu.addAction("Save as…\tCtrl+Shift+S", self.save_as)
        menu.addAction("Save a copy of the original…", self.save_original)
        menu.addSeparator()
        modes = QActionGroup(self)
        self.same = QAction("Keep the original structure", self, checkable=True, checked=True)
        self.append = QAction("Add the changes at the end, keep every original byte", self, checkable=True)
        for a in (self.same, self.append):
            modes.addAction(a)
            menu.addAction(a)
        modes.triggered.connect(lambda _: self._mode_changed())
        menu.addSeparator()
        self.touch = QAction("Set the modified date to now, if the file has one", self,
                             checkable=True)
        self.touch.setChecked(self.prefs.on("set_modified_date"))
        self.touch.toggled.connect(lambda on: self.prefs.turn("set_modified_date", on))
        self.touch.toggled.connect(lambda _: self._mode_changed())
        menu.addAction(self.touch)
        self.save_more.setMenu(menu)
        self.settings_btn = tool("settings", "Settings", "Settings (Ctrl+,)", self.show_settings)
        self.help_btn = tool("help", "Help", "Help (F1)", self.show_help)
        right = QWidget()
        right.setLayout(row(None, self.undo_btn, self.redo_btn, self.save_btn, self.save_more,
                            self.settings_btn, self.help_btn, spacing=6))
        lay.addWidget(right, 1)
        return bar

    def _shortcuts(self):
        for keys, slot in ((QKeySequence.StandardKey.Open, self.choose),
                           (QKeySequence.StandardKey.Save, self.save),
                           (QKeySequence("Ctrl+Shift+S"), self.save_as),
                           (QKeySequence.StandardKey.Undo, self.undo),
                           (QKeySequence.StandardKey.Redo, self.redo),
                           (QKeySequence("Ctrl+Shift+Z"), self.redo),
                           (QKeySequence("Ctrl+,"), self.show_settings),
                           (QKeySequence("F1"), self.show_help)):
            QShortcut(QKeySequence(keys), self, slot)

    def show_help(self, page: int = 0):
        """The help window, on one of its pages. Asking again brings the open one forward."""
        from .help import Help
        box = next((h for h in self.findChildren(Help) if h.isVisible()), None) or Help(self)
        box.turn_to(page)
        box.open()
        box.raise_()

    def show_settings(self):
        """The settings, beside the work: what is changed there shows at once."""
        from .settings import Settings
        box = next((s for s in self.findChildren(Settings) if s.isVisible()), None) or Settings(
            self.prefs, self)
        box.show()
        box.raise_()
        box.activateWindow()

    def _set(self, name: str):
        """A setting was changed, here or in the window for that."""
        if name == "appearance":
            self._theme()
        elif name == "save":
            self._usual_mode()
            self._mode_changed()
        elif name == "set_modified_date":
            self.touch.setChecked(self.prefs.on(name))
        elif name == "recovery":
            self.keeper.on = self.prefs.on(name)
            self.keeper.follow(self.doc)
        elif name == "recent" and not self.prefs.on(name):
            self.settings.remove("recent")
            self.open_more.setEnabled(False)
            self.start.refresh([])
            self._update()
        if name == "units" and self.doc:
            self.meta.reload()
        if self.edit:
            self.edit.follow(name)

    def _usual_mode(self):
        """Save the open file the usual way. A signed one can only have changes at its end."""
        at_end = self.prefs["save"] == "append" or bool(self.doc and self.doc.signatures())
        (self.append if at_end else self.same).setChecked(True)

    # -- state

    def _opened(self) -> list:
        """Files opened last, also those on a drive that is not connected now."""
        v = self.settings.value("recent", []) if self.prefs.on("recent") else []
        return [v] if isinstance(v, str) else list(v or [])

    def _recent(self) -> list:
        """Files opened last that are there. Asking a server that is gone takes too long."""
        return [p for p in self._opened() if p.startswith(("\\\\", "//")) or Path(p).exists()]

    def _others(self) -> list:
        """The recent files except the one that is open."""
        return [p for p in self._recent() if not self.doc or Path(p) != self.doc.path]

    def _fill_recent(self):
        self.recent_menu.clear()
        for name, p in named(self._others()[:8]):
            self.recent_menu.addAction(name, lambda p=p: self.open(p)).setToolTip(p)

    def unexpected(self, kind, exc, trace):
        """A fault in this program: say so, since the packaged app has no console to show it."""
        log = self._log(kind, exc, trace)
        self.say("Something went wrong in this program, and the last step may not be complete. "
                 "Details are in errors.txt.", "error")
        self.status.setToolTip(str(log))

    def _log(self, kind, exc, trace) -> Path:
        """Write what went wrong to a file on this computer, for whoever wants to report it."""
        said = "".join(traceback.format_exception(kind, exc, trace))
        if sys.stderr:
            sys.stderr.write(said)
        log = Path(self.settings.fileName()).with_name("errors.txt")
        if said != self.fault:          # a fault while drawing comes back many times
            self.fault = said
            try:
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text(f"{sys.platform}, Python {sys.version}\n\n{said}", encoding="utf8")
            except OSError:
                pass
        return log

    def say(self, text: str, role: str = "muted"):
        name = {"ok": "check", "warn": "warn", "error": "error", "hint": "info"}.get(role)
        self.status_icon.setPixmap(theme.pixmap(name, theme.c.get(role, theme.c["accent"]), 18)
                                   if name else QPixmap())
        self.status_icon.setVisible(bool(name))
        self.status.setText(text)
        self.status.setToolTip("")
        announce(self.status, text, role)
        self.level = role
        self.said.stop()
        if text and role in ("ok", "muted", "hint"):
            self.said.start()

    def _update_save(self):
        d = self.doc
        typing = bool(d and self.edit.pending)
        self.save_btn.setEnabled(bool(d and not d.locked and (d.modified or typing)))
        self.undo_btn.setEnabled(bool(d and (d.undo_stack or typing)))      # it takes back typing, too
        self.save_more.setEnabled(bool(d and not d.locked))

    def _update(self):
        d = self.doc
        self.keeper.follow(d)
        for b in self.tabs.buttons():
            b.setVisible(bool(d))
        for b in (self.undo_btn, self.redo_btn, self.save_btn, self.save_more):
            b.setVisible(bool(d))
        self.open_more.setVisible(bool(d) and self.open_more.isEnabled())
        dirty = bool(d and d.modified)
        self._update_save()
        self.redo_btn.setEnabled(bool(d and d.redo_stack))
        self.name.setText(d.path.name if d else "")
        self.name.setToolTip(str(d.path.parent) if d else "")
        self.dot.setText("Not saved" if dirty else "")
        self.setWindowTitle(f"{d.path.name} - SameSamePDF" if d else "SameSamePDF")
        self.foot.setVisible(bool(d))
        if d:
            signed = d.signatures()
            self.append.setChecked(self.append.isChecked() or bool(signed))
            self.same.setEnabled(not signed)
        if self.edit:
            self.edit._place_bar()          # what it offered can be over

    def _changed(self):
        self._update()
        if self.stack.currentWidget() is self.check:
            self.check.run()

    def _mode_changed(self):
        if self.check:
            self.check.mode, self.check.touch = self.mode, self.touch.isChecked()
            self.meta.touch = self.touch.isChecked()
            if self.stack.currentWidget() is self.check:
                self.check.run()
            elif self.stack.currentWidget() is self.meta:
                self.meta.reload()

    @property
    def mode(self) -> str:
        return "append" if self.append.isChecked() else "same"

    def show_tab(self, i: int):
        if not self.doc:
            return
        if self.edit.canvas.active and not self.edit.finish():
            self.tabs.button(1).setChecked(True)
            self.say("Finish this line first: change it, or press Esc to put it back.", "hint")
            return
        self.tabs.button(i).setChecked(True)
        if i != self.stack.currentIndex():
            self.edit.check_now()       # its message belongs to the screen being left
            if self.level not in ("warn", "error"):
                self.say("")
        self.stack.setCurrentIndex(i)
        self.edit.foot.setVisible(i == 1)
        if i == 1:
            self.edit.canvas.setFocus()     # so that the page keys work right away
        elif i == 2:
            self.meta.reload()
            self.meta.currentWidget().setFocus()
        elif i == 3:
            self._mode_changed()
            self.check.changes.setFocus()

    # -- files

    def choose(self):
        folder = str(self.doc.path.parent) if self.doc else ""
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", folder, PDFS)
        if path:
            self.open(path)

    def open(self, path):
        if not self._may_leave():
            return
        path = os.path.abspath(path)
        for note in [n for n in self.keeper.left() if n.path == Path(path)]:
            how = self._ask("Unsaved changes", f"Your changes to {note.path.name} from "
                            f"{moment(note.when)} were not saved, because the program closed. "
                            "Do you want them back?", "Restore them", "Delete them")
            if how == 1:
                self.keeper.discard(note)
                continue
            if how == 0:
                self.restore(note)
            return
        from ..document import Document, ReadOnly
        from ..rawpdf import DamagedPdf
        before = self.doc
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._load_views()
            self._take(Document.open(path))
        except Exception as exc:
            if self.doc is not before:      # it failed half way in: go back to where we were
                self._leave(before)
            why = reason(exc) if isinstance(exc, OSError) else str(exc)
            if not isinstance(exc, (ReadOnly, DamagedPdf, OSError)):
                why = "It is damaged in a way that this program cannot handle."
                self._log(type(exc), exc, exc.__traceback__)
            text = f"{Path(path).name} could not be opened. {why}"
            QApplication.restoreOverrideCursor()
            if self.doc:
                box = plain_box(QMessageBox.Icon.Warning, "Open PDF", text, self)
                box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
                box.open()
            else:
                self.start.message.say(text, "error")
            return
        QApplication.restoreOverrideCursor()
        self._opened_now(path)
        self.say("")

    def _remember(self, path: str):
        """Put a file at the top of the recent ones, whichever way its path was written."""
        if not self.prefs.on("recent"):
            self.open_more.setEnabled(False)
            return
        same = os.path.normcase(path)
        recent = [path, *(p for p in self._opened()
                          if os.path.normcase(os.path.normpath(p)) != same)][:12]
        self.settings.setValue("recent", recent)
        self.open_more.setEnabled(bool(self._others()))

    def _opened_now(self, path: str):
        self._remember(os.path.normpath(path))
        self.start.message.say()
        self._update()
        self.show_tab(1)

    def restore(self, note):
        """Open a file with the unsaved changes that a closed session has left."""
        from .. import recovery
        before, why = self.doc, ""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        say = self.say if self.doc else self.start.message.say
        say(f"Bringing back your changes to {note.path.name}…", "muted")
        self.repaint()                  # each change is made again, which can take a moment
        try:
            self._load_views()
            doc = recovery.restore(note)
            self._take(doc)
            self.keeper.adopt(note, doc)
        except recovery.Gone as exc:
            why = str(exc)
        except Exception as exc:
            if self.doc is not before:
                self._leave(before)
            self._log(type(exc), exc, exc.__traceback__)
            why = f"The changes to {note.path.name} could not be restored."
        finally:
            QApplication.restoreOverrideCursor()
        if why:
            say(why, "error")
            return
        self.start.message.say()
        self._opened_now(str(note.path))
        self.say(f"Your changes to {note.path.name} are back. They are not saved yet.", "ok")

    def forget(self, note):
        """Delete the unsaved changes that a closed session has left."""
        if self._ask("Unsaved changes", f"Delete the unsaved changes to {note.path.name}? This "
                     "cannot be undone.", "Keep them", "Delete them", cancel=False) == 1:
            self.keeper.discard(note)
            self.start.show_kept(self.keeper.left())

    def _take(self, doc):
        """Show a document on every screen."""
        self.doc = doc
        self._usual_mode()
        for view in (self.edit, self.meta, self.check):
            view.set_document(doc)
        self._update()

    def _leave(self, before):
        """Return to the document that was open, or to the first screen."""
        try:
            if before:
                self._take(before)
                return
        except Exception as exc:
            self._log(type(exc), exc, exc.__traceback__)
        self.doc = None
        self._update()
        self.stack.setCurrentWidget(self.start)

    def save(self, path=None) -> bool:
        if not self.doc:
            return False
        self.edit.canvas.picker.settle()        # arrow keys that were only just pressed
        if self.edit.canvas.active and not self.edit.finish():
            self.say("Not saved. The line you are editing cannot stay like this: change it, or press "
                     "Esc to put it back.", "warn")
            return False
        state = self.doc.state
        self.edit.check_now()       # no edit goes into a file before it has been checked
        if self.doc.state is not state:
            return False            # it was taken back, and the line at the bottom says why
        if not path and (self.doc.locked or not self.doc.modified):
            self.say(self.doc.locked or "Nothing has changed since the file was last saved.")
            return not self.doc.locked
        if not path and self.doc.changed_elsewhere():
            how = self._ask("Save changes", f"{self.doc.path.name} was changed by another program "
                            "after you opened it. Saving here replaces what that program wrote.",
                            "Save as…", "Replace it")
            if how != 1:
                return self.save_as() if how == 0 else False
        from ..document import ReadOnly
        from ..metadata import MetadataError
        from ..rawpdf import DamagedPdf
        try:
            self.doc.save(path, self.mode, self.touch.isChecked())
        except (ReadOnly, DamagedPdf, MetadataError) as exc:
            self.say(str(exc), "error")
            return False
        except OSError as exc:
            self.say(f"The file was not saved. {reason(exc)} Save as writes to another place.",
                     "error")
            return False
        self._remember(os.path.normpath(self.doc.path))
        self._update()
        self.meta.reload()          # with the date that saving has set
        if self.stack.currentWidget() is self.check:
            self.check.run()
        self.say(f"Saved {self.doc.path.name}. Undo still works, and Check compares with the file "
                 "as you opened it.", "ok")
        return True

    def save_original(self):
        """Write the file as it was opened, for whoever saved over it."""
        path = self.doc.path.with_stem(self.doc.path.stem + " (original)")
        path, _ = QFileDialog.getSaveFileName(self, "Save a copy of the original", str(path), PDFS)
        if path:
            from ..document import write_file
            try:
                write_file(Path(path), self.doc.base)
            except OSError as exc:
                self.say(f"The copy was not saved. {reason(exc)}", "error")
                return
            self.say(f"Saved the original as {Path(path).name}.", "ok")

    def save_as(self) -> bool:
        if not self.doc:
            return False
        path, _ = QFileDialog.getSaveFileName(self, "Save as", str(self.doc.path), PDFS)
        return bool(path) and self.save(path)

    def undo(self):
        self._history("undo")

    def redo(self):
        self._history("redo")

    def _history(self, what):
        if not self.doc:
            return
        self.edit.canvas.picker.settle()
        if self.edit.canvas.active:
            if self.edit.pending:
                self.edit.cancel()
                return
            self.edit.cancel()
        self.edit.check_now()       # it may take back the edit, which is an undo too
        if not getattr(self.doc, f"{what}_stack"):
            return
        before = self.doc.steps
        getattr(self.doc, what)()
        self.edit.reload()
        self.meta.reload()
        self._changed()
        self._say_history("Undone" if what == "undo" else "Done again", before, self.doc.steps)

    def _say_history(self, what, before, after):
        """Say what an undo or redo was about, and go to where it shows."""
        def key(s):
            return s.kind, s.label, s.page, s.place, s.before, s.after
        old, new = ({key(s): s for s in steps} for steps in (before, after))
        steps = [s for k, s in {**old, **new}.items() if (k in old) != (k in new)]
        pages = sorted({s.page for s in steps if s.page is not None})
        if not steps:
            self.say("")
            return
        if not pages:
            self.say(f"{what}: {steps[-1].label}." if len(steps) == 1 else
                     f"{what}: {len(steps)} changes to the metadata.")
            return
        n = sum(s.page is not None for s in steps)
        self.say(f"{what} on page {pages[0] + 1}." if n == 1 else
                 f"{what}: {n} changes on page{'s' * (len(pages) > 1)} "
                 f"{some([p + 1 for p in pages])}.")
        here = self.edit.canvas.current
        page = here if here in pages else pages[0]
        step = next(s for s in reversed(steps) if s.page == page)
        if self.stack.currentWidget() is self.edit:
            self.edit.show_step(step)

    def _may_leave(self) -> bool:
        if self.doc:
            self.edit.canvas.picker.settle()
        if not self.doc or not (self.doc.modified or self.edit.pending):
            return True
        how = self._ask("Save changes", f"Save your changes to {self.doc.path.name}?",
                        "Save", "Discard changes")
        return self.save() if how == 0 else how == 1

    def _ask(self, title, text, good, other, cancel=True) -> int:
        """0 for the first answer, 1 for the one that gives something up, -1 for neither."""
        ask = plain_box(QMessageBox.Icon.NoIcon, title, text, self)
        answers = [ask.addButton(good, QMessageBox.ButtonRole.AcceptRole),
                   ask.addButton(other, QMessageBox.ButtonRole.DestructiveRole)]
        ask.setDefaultButton(answers[0])
        if cancel:
            ask.addButton(QMessageBox.StandardButton.Cancel)
        else:
            ask.setEscapeButton(answers[0])
        ask.exec()
        return next((k for k, b in enumerate(answers) if b is ask.clickedButton()), -1)

    def closeEvent(self, e):
        e.setAccepted(self._may_leave())
        if e.isAccepted():
            self.keeper.drop()
            self.keeper.release()
            self.settings.setValue("window", self.saveGeometry())
            if self.edit:
                if self.doc:
                    self.settings.setValue("zoom", self.edit.canvas.fit or f"{self.edit.canvas.zoom:.3f}")
                self.edit.dismiss()
                self.check.set_document(None)

    def dragEnterEvent(self, e):
        if any(u.toLocalFile().lower().endswith(".pdf") for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if u.toLocalFile().lower().endswith(".pdf"):
                self.open(u.toLocalFile())
                break

    def _theme(self):
        if self.dressing:               # Windows answers to what is being set here
            return
        self.dressing = True
        try:
            theme.apply(QApplication.instance(), self.prefs["appearance"])
        finally:
            self.dressing = False
        recolor(self)
        if self.doc:
            self.meta.reload()
            self.edit._list_changes()
            self.edit._show_hits()


def main() -> int:
    sys.setswitchinterval(0.001)     # background work gives way to typing sooner
    app = QApplication(sys.argv)
    app.setApplicationName("SameSamePDF")
    settings = app_settings()
    theme.apply(app, Preferences(settings)["appearance"])
    w = Window(settings)
    sys.excepthook = w.unexpected
    w.show()
    if len(sys.argv) > 1:
        QTimer.singleShot(0, lambda: w.open(sys.argv[1]))
    else:
        QTimer.singleShot(50, w._load_views)
    return app.exec()
