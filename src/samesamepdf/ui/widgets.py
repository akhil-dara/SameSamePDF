"""Small shared widgets."""
from __future__ import annotations

import errno
import re
from html import escape

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import (
    QAccessible,
    QAccessibleAnnouncementEvent,
    QKeySequence,
    QPainter,
    QShortcut,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QWidget,
)

from ..diffing import opcodes
from . import theme


def restyle(w):
    w.style().unpolish(w)
    w.style().polish(w)


def tip(text: str, most: int = 900) -> str:
    """Text of a file for a tooltip. Without this Qt would obey HTML that a file contains."""
    text = "".join(c if c.isprintable() or c == "\n" else " " for c in shorten(text or "", most))
    if not re.search(r"[<&]|[^\n]{90}", text):
        return text
    return f'<p style="white-space:pre-wrap;margin:0">{escape(text)}</p>'


def _wrap(w: QLabel):
    w.setWordWrap(True)
    p = QSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
    p.setHeightForWidth(True)
    w.setSizePolicy(p)


def label(text="", role=None, wrap=False) -> QLabel:
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        w.setProperty("role", role)
    if wrap:
        _wrap(w)
    return w


class Elided(QLabel):
    """One line of text that ends in "…" when there is no room, with all of it in the tooltip."""

    def __init__(self, role=None, where=Qt.TextElideMode.ElideRight, least=48):
        super().__init__()
        self.where, self.least, self.tip = where, least, ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        if role:
            self.setProperty("role", role)

    def _wide(self) -> int:
        return self.fontMetrics().horizontalAdvance(self.text()) + 4

    def setText(self, text):
        super().setText(text)
        self._explain()

    def setToolTip(self, tip):
        self.tip = tip
        self._explain()

    def _explain(self):
        cut = self._wide() > self.width() and self.isVisible()
        super().setToolTip(tip("\n".join(filter(None, (self.text() if cut else "", self.tip)))))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._explain()

    def sizeHint(self):
        return QSize(self._wide(), super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(min(self.least, self._wide()), super().sizeHint().height())

    def paintEvent(self, _):
        p = QPainter(self)
        text = self.fontMetrics().elidedText(self.text(), self.where, self.width())
        p.setPen(self.palette().color(self.foregroundRole()))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


class Button(QPushButton):
    """Answers to Enter as well as Space when it has the focus."""

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(e)


def button(text, kind=None, icon=None, tip=None, slot=None) -> QPushButton:
    b = Button(text)
    if kind:
        b.setProperty("kind", kind)
    if icon:
        b.setProperty("icon_name", icon)
        b.setIcon(theme.icon(icon, "on_accent" if kind == "primary" else "text"))
        b.setIconSize(QSize(18, 18))
    if tip:
        b.setToolTip(tip)
    if slot:
        b.clicked.connect(lambda: slot())
    return b


def tool(icon, name, tip=None, slot=None, checkable=False) -> QToolButton:
    b = QToolButton()
    b.setProperty("kind", "bare")
    b.setProperty("icon_name", icon)
    b.setIcon(theme.icon(icon))
    b.setIconSize(QSize(20, 20))
    b.setAccessibleName(name)
    b.setToolTip(tip or name)
    b.setCheckable(checkable)
    if slot:
        b.clicked.connect(lambda: slot())
    return b


def only_here(keys: str, w: QWidget, slot) -> QShortcut:
    """A key that counts only while this widget has the focus.

    PySide ignores the context if it is given together with the slot, and the key would then work
    in the whole window.
    """
    s = QShortcut(QKeySequence(keys), w, slot)
    s.setContext(Qt.ShortcutContext.WidgetShortcut)
    return s


def opens(b, menu: QMenu):
    """Give a button a menu, and the arrow that says so."""
    b.setMenu(menu)
    b.setProperty("opens", "menu")
    return b


def recolor(root: QWidget):
    """Redraw icons after the Windows theme changes."""
    for b in [*root.findChildren(QPushButton), *root.findChildren(QToolButton)]:
        name = b.property("icon_name")
        if name:
            b.setIcon(theme.icon(name, "on_accent" if b.property("kind") == "primary" else "text"))


def announce(w: QWidget, text: str, role: str):
    """Have a screen reader say what has just appeared, since nothing else draws it there."""
    if text and QAccessible.isActive():
        e = QAccessibleAnnouncementEvent(w, text)
        if role == "error":
            e.setPoliteness(QAccessible.AnnouncementPoliteness.Assertive)
        QAccessible.updateAccessibility(e)


class Message(QLabel):
    """Inline status text that hides itself when empty."""

    def __init__(self, margin=9):
        super().__init__()
        self.inset = margin
        self.setTextFormat(Qt.TextFormat.PlainText)
        _wrap(self)
        self.hide()

    def say(self, text="", role="muted"):
        if text != self.text():
            announce(self, text, role)
        self.setText(text)
        self.setProperty("role", role)
        self.setMargin(self.inset if role in ("ok", "warn", "error") else 0)
        restyle(self)
        self.setVisible(bool(text))


def keep_room(w: QWidget):
    """Nothing moves when this comes or goes."""
    policy = w.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    w.setSizePolicy(policy)


def row(*items, spacing=8, margins=(0, 0, 0, 0)) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for i in items:
        if i is None:
            lay.addStretch(1)
        elif isinstance(i, QWidget):
            lay.addWidget(i)
        else:
            lay.addLayout(i)
    return lay


# -- showing what changed

HTML = Qt.ItemDataRole.UserRole + 2


def some(pages: list) -> str:
    """Page numbers as text."""
    return ", ".join(map(str, pages[:8])) + (" and more" if len(pages) > 8 else "")


def shorten(text: str, most: int, end: str = "right") -> str:
    """Cut text at a space so that about this many characters stay, and mark the cut."""
    if len(text) <= most:
        return text
    if end == "left":
        kept = text[-most:]
        return "…" + (kept.split(" ", 1)[1] if " " in kept.rstrip() else kept)
    kept = text[:most]
    return (kept.rsplit(" ", 1)[0] if " " in kept.lstrip() else kept) + "…"


MOST_SHOWN = 8000       # letters of a change; it is laid out again whenever it is painted


def pieces(before: str, after: str, around: int = 30) -> list[tuple[str, str, str]]:
    """The two texts word by word as (kind, old, new), long equal runs cut short.

    kind is "same" or "changed".
    """
    a, b = (re.findall(r"\S+\s*", t) for t in (before.strip(), after.strip()))
    a, b = ([*w[:-1], w[-1].rstrip() + " "] if w else [] for w in (a, b))
    out = []
    for tag, i, j, k, m in opcodes(a, b):
        old, new = "".join(a[i:j]), "".join(b[k:m])
        if tag != "equal":
            if out and out[-1][0] == "changed":
                out[-1] = "changed", out[-1][1] + old, out[-1][2] + new
            else:
                out.append(("changed", old, new))
            continue
        first, last = i == 0, j == len(a)
        if first and last:
            text = shorten(old, 2 * around)
        elif first:
            text = shorten(old, around, "left")
        elif last:
            text = shorten(old, around)
        elif len(old) > 2 * around:
            text = shorten(old, around) + " " + shorten(old, around, "left")
        else:
            text = old
        out.append(("same", text, text))
    return [(kind, shorten(old, 1500), shorten(new, 1500)) for kind, old, new in out]


def plain_box(icon, title, text, parent) -> QMessageBox:
    """A question or notice whose text can hold names from outside."""
    box = QMessageBox(icon, title, "", parent=parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text)
    return box


def may_change(parent, doc) -> bool:
    """Ask once before a signed file is changed, whichever screen the change starts on."""
    if not doc.signatures() or doc.signed_ok:
        return True
    doc.signed_ok = QMessageBox.warning(
        parent, "Signed document", "Editing will make the digital signature show as changed. "
        "The signed version stays inside the saved file.\n\nEdit anyway?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes
    return doc.signed_ok


def marked(before: str | None, after: str | None, which: str = "both") -> str:
    """The change as rich text: what went is struck through, what came is bold."""
    if (after if which == "after" else before if which == "before" else "") is None:
        return "<i>Not in the file</i>"
    before, after = before or "", after or ""
    if not (after if which == "after" else before if which == "before" else "x").strip() \
            and (before + after).strip():
        return "<i>No text</i>"         # a line that came or went as a whole
    c, out, room = theme.c, [], MOST_SHOWN
    for kind, old, new in pieces(before, after):
        room -= len(old) + len(new)
        if room < 0:
            out.append(" …")
            break
        if kind == "same":
            out.append(escape(old))
            continue
        if which != "after" and old.strip():
            out.append(f'<span style="color:{c["error"]}"><s>{escape(old.strip())}</s></span> ')
        if which != "before" and new.strip():
            out.append(f'<b style="color:{c["ok"]}">{escape(new.strip())}</b> ')
    return "".join(out).strip() or "<i>spaces only</i>"


class Rich(QStyledItemDelegate):
    """Draws items that carry rich text, wrapped to the width of their column or on one line."""

    def __init__(self, parent=None, wrap=True):
        super().__init__(parent)
        self.wrap = wrap
        self.heights: dict = {}     # a list asks for all of them whenever a row is added

    def _doc(self, opt, index, width) -> QTextDocument:
        d = QTextDocument()
        d.setDefaultFont(opt.font)
        d.setDocumentMargin(0)
        d.setDefaultStyleSheet(f"body {{ color: {theme.c['text']}; }} "
                               f".muted {{ color: {theme.c['muted']}; }}")
        d.setHtml(f"<body>{index.data(HTML)}</body>")
        if self.wrap:
            d.setTextWidth(max(40, width - 20))
        return d

    def paint(self, p: QPainter, opt, index):
        if not index.data(HTML):
            super().paint(p, opt, index)
            return
        o = QStyleOptionViewItem(opt)
        self.initStyleOption(o, index)
        o.text = ""
        o.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, o, p, o.widget)
        d = self._doc(opt, index, opt.rect.width())
        p.save()
        p.setClipRect(opt.rect)
        p.translate(opt.rect.left() + 10, opt.rect.top() + 7)
        d.drawContents(p, QRectF(0, 0, opt.rect.width() - 20, opt.rect.height()))
        p.restore()

    def sizeHint(self, opt, index):
        if not index.data(HTML):
            return super().sizeHint(opt, index)
        view = opt.widget
        width = view.columnWidth(index.column()) if hasattr(view, "columnWidth") \
            else view.viewport().width()
        key = index.data(HTML), width if self.wrap else 0, opt.font.key()
        if key not in self.heights:
            if len(self.heights) > 5000:
                self.heights.clear()
            self.heights[key] = int(self._doc(opt, index, width).size().height()) + 15
        return QSize(120, self.heights[key])


class Entry(QListWidgetItem):
    """A row of a long list that works out what it says when it is first looked at."""

    def __init__(self, say):
        super().__init__()
        self.say = say      # gives (what a screen reader says, rich text, tooltip)

    def data(self, role):
        which = ENTRY.get(role)
        return super().data(role) if which is None else self.say()[which]


ENTRY = {Qt.ItemDataRole.DisplayRole: 0, HTML: 1, Qt.ItemDataRole.ToolTipRole: 2}


def reason(exc: OSError) -> str:
    """Why a file could not be read or written, and what to do about it."""
    if exc.errno == errno.ENOENT:
        return "That file or folder does not exist."
    if exc.errno in (errno.EACCES, errno.EPERM):
        return ("Windows does not allow it. The file may be open in another program, or marked "
                "read-only.")
    if exc.errno == errno.ENOSPC:
        return "The disk is full."
    return f"{exc.strerror or exc}."
