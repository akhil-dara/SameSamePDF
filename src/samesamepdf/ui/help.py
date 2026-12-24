"""The help window: first steps, every keyboard shortcut, and about the program."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from .widgets import button, label, row

HOME = "https://github.com/akhil-dara/SameSamePDF"
SUPPORT = "https://buymeacoffee.com/akhildara1l"
STEPS = (
    ("Change text", "Click a line on the page and type. Enter keeps the change, Esc puts the line "
                    "back. The new words keep the font, size and colour of the line."),
    ("Bold and italic", "Select words in the line and press Ctrl+B or Ctrl+I. The file has to "
                        "contain the bold or italic letters already."),
    ("Add a table row", "Click a cell, then choose Row and Add row above or below. Type over the copy. "
                        "What stands below moves down. Options in the bar does the same in another way. "
                        "In a table without lines the button can read Line: then only that text is sure, "
                        "and Options offers the whole row."),
    ("Lines and pictures", "Click a line, a box or a picture. Drag it to move it, hold Ctrl to copy "
                           "it, and pull a corner to resize it. Replace puts another picture in "
                           "its place. Draw a frame from an empty place to select several things."),
    ("Find and replace", "Press Ctrl+F and type. You can replace one match or all of them."),
    ("Edit metadata", "The Metadata tab holds the title, author, dates, PDF version, language and "
                      "every other field that the file has. Double-click a value, or press Enter, to "
                      "change it. What you do not change stays as it is, dates included. "
                      "Import copies fields from another PDF."),
    ("See what changed", "The Check tab compares the file with how you opened it: look, text, "
                         "structure and metadata. Hold F8 on a page to see the original. To take "
                         "back one change and keep the others, select it in the list beside the page."),
    ("Save", "Save (Ctrl+S) writes your changes and leaves the rest of the file as it was. The arrow "
             "beside it saves under another name, or saves a copy of the original."),
    ("Make it yours", "Settings (Ctrl+,) holds the appearance, the unit of length, how a file opens, and what "
                      "a new row or a new picture does unless you choose something else."))
LIMITS = ("Scanned pages are pictures, so their text can be searched at most, not edited. Encrypted "
          "files can be viewed, but not changed. Editing a signed file makes its signature show as "
          "changed.")
KEYS = (
    ("On the page", (
        ("Enter or F2", "Edit the match, the last line, or the first line in view"),
        ("Page Up, Page Down, Space", "Scroll by a screen"),
        ("Home, End", "Go to the start or end of the document"),
        ("Ctrl+G", "Go to a page"),
        ("Ctrl + and Ctrl -", "Zoom in and out"),
        ("Ctrl+0", "Fit the page width"),
        ("Hold F8", "See the original page"))),
    ("While editing a line", (
        ("Enter", "Keep the change"),
        ("Esc", "Put the line back"),
        ("Up, Down", "Keep it and go to the line above or below"),
        ("Tab, Shift+Tab", "Keep it and go to the next or previous piece of text"),
        ("Ctrl+B, Ctrl+I", "Bold, italic"),
        ("Ctrl+Enter", "Move extra words down"),
        ("Alt+Down", "Choose which side stays in place"))),
    ("Lines, boxes and pictures", (
        ("F7", "Select the first one in view"),
        ("Tab, Shift+Tab", "Select the next or previous one"),
        ("Ctrl+A", "Select everything on the page"),
        ("Arrow keys", "Move it a little, with Shift ten times as far"),
        ("Ctrl+D", "Duplicate it, or add a row below a cell"),
        ("Enter", "Replace the picture, or edit the text"),
        ("Ctrl+V", "Replace the picture with a copied one"),
        ("Delete", "Delete it"),
        ("Hold Ctrl", "Copy while dragging"),
        ("Hold Shift", "Keep it straight while dragging"),
        ("Hold Alt", "Ignore the guides while dragging"),
        ("Alt+O", "Do the last change in another way"))),
    ("Search", (
        ("Ctrl+F, Ctrl+H", "Find, replace"),
        ("Enter or F3", "Next match"),
        ("Shift+Enter or Shift+F3", "Previous match"),
        ("Esc", "Back to the page"))),
    ("Changes list", (
        ("Enter", "Go to the change"),
        ("Shift or Ctrl", "Select more than one"),
        ("Delete", "Take back what is selected"))),
    ("Metadata", (
        ("Enter or F2", "Change the selected value"),
        ("Left, Right", "Choose between document information and XMP"),
        ("Delete", "Remove the field"))),
    ("File", (
        ("Ctrl+O", "Open"),
        ("Ctrl+S, Ctrl+Shift+S", "Save, Save as"),
        ("Ctrl+Z, Ctrl+Y", "Undo, redo"),
        ("Ctrl+1, 2, 3", "Edit, Metadata, Check"),
        ("Ctrl+,", "Settings"))))


def _text(words: str, role=None) -> QLabel:
    w = label(words, role)
    w.setWordWrap(True)
    w.setMaximumWidth(660)      # longer lines are hard to follow
    return w


def _open(url: str):
    QDesktopServices.openUrl(QUrl(url))


def _open_file(name: str, online: str):
    """A text that comes with the Windows downloads, or the same one on the project page."""
    here = Path(sys.executable).with_name(name)
    if getattr(sys, "frozen", False) and here.exists():
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(here)))
    else:
        _open(f"{HOME}/blob/main/{online}")


class Help(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent, windowTitle="Help")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 16, 24, 18)
        v.setSpacing(16)
        self.pages, self.tabs = QStackedWidget(), QButtonGroup(self)
        head = row(spacing=4)
        for i, (name, page) in enumerate((("Getting started", self._steps()),
                                          ("Shortcuts", self._keys()), ("About", self._about()))):
            b = button(name, "tab")
            b.setCheckable(True)
            b.setAutoDefault(False)
            self.tabs.addButton(b, i)
            head.addWidget(b)
            area = QScrollArea(widgetResizable=True)        # for screens with little room
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setWidget(page)
            self.pages.addWidget(area)
        head.addStretch(1)
        self.tabs.idClicked.connect(self.turn_to)
        v.addLayout(head)
        v.addWidget(self.pages, 1)
        self.close_btn = button("Close", slot=self.close)
        v.addLayout(row(
            button("Report a problem", icon="link", tip="Opens the project page in your browser",
                   slot=lambda: _open(f"{HOME}/issues")),
            button("Website", icon="link", tip="Opens the project page in your browser",
                   slot=lambda: _open(HOME)),
            None, self.close_btn))
        room = (parent or self).screen().availableGeometry().size()
        want = QSize(76, 140)
        for i in range(self.pages.count()):
            want = want.expandedTo(self.pages.widget(i).widget().sizeHint() + QSize(76, 140))
        self.resize(min(max(want.width(), 860), room.width() - 40),
                    min(max(want.height(), 500), room.height() - 70))

    def turn_to(self, page: int):
        self.tabs.button(page).setChecked(True)
        self.pages.setCurrentIndex(page)
        self.tabs.button(page).setFocus()

    def _steps(self) -> QWidget:
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(20)
        g.setVerticalSpacing(12)
        g.setColumnStretch(1, 100)      # as wide as is easy to read; what is left stays empty
        g.setColumnStretch(2, 1)
        top = Qt.AlignmentFlag.AlignTop
        for i, (name, what) in enumerate((*STEPS, ("Good to know", LIMITS))):
            g.addWidget(label(name, "heading"), i, 0, top)
            g.addWidget(_text(what, "muted"), i, 1, top)
        g.setRowStretch(len(STEPS) + 1, 1)
        return w

    def _keys(self) -> QWidget:
        w = QWidget()
        halves = QHBoxLayout(w)
        halves.setContentsMargins(0, 0, 0, 0)
        halves.setSpacing(36)
        for part in (KEYS[:1] + KEYS[3:4] + KEYS[5:], KEYS[1:3] + KEYS[4:5]):
            grid = QGridLayout()
            grid.setHorizontalSpacing(18)
            grid.setVerticalSpacing(7)
            grid.setColumnStretch(1, 1)
            for name, keys in part:
                if grid.count():
                    grid.setRowMinimumHeight(grid.rowCount(), 10)
                grid.addWidget(label(name, "heading"), grid.rowCount(), 0, 1, 2)
                for key, what in keys:
                    k = grid.rowCount()
                    grid.addWidget(label(key), k, 0, Qt.AlignmentFlag.AlignTop)
                    grid.addWidget(_text(what, "muted"), k, 1)
            grid.setRowStretch(grid.rowCount(), 1)
            halves.addLayout(grid)
        return w

    def _about(self) -> QWidget:
        from .app import app_icon
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        mark = QLabel(pixmap=app_icon().pixmap(56, 56))
        mark.setAccessibleName("SameSamePDF")
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addStretch(1)
        names.addWidget(label("SameSamePDF", "title"))
        names.addWidget(label(f"Version {__version__}", "muted"))
        names.addStretch(1)
        v.addLayout(row(mark, names, None, spacing=14))
        v.addSpacing(4)
        v.addWidget(_text("Edit the text, tables, pictures and metadata of a PDF and keep "
                          "everything else the same."))
        v.addWidget(_text("Your files stay on this computer. SameSamePDF does not use the internet; "
                          "the buttons in this window open your browser."))
        v.addSpacing(4)
        v.addWidget(label("Copyright © 2026 Akhil Dara"))
        v.addWidget(_text("SameSamePDF is free software. You may share and change it under the GNU "
                          "Affero General Public License, version 3. It comes without any warranty.",
                          "muted"))
        v.addSpacing(4)
        v.addLayout(row(
            button("Licence", slot=lambda: _open_file("LICENSE.txt", "LICENSE")),
            button("Components and their licences", slot=lambda: _open_file(
                "THIRD-PARTY-LICENSES.txt", "THIRD-PARTY-NOTICES.md")),
            button("Support the project", tip="Opens Buy Me a Coffee in your browser",
                   slot=lambda: _open(SUPPORT)), None))
        v.addStretch(1)
        return w
