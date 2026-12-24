"""Scrolling page view where text is edited in place, on the real PDF text."""
from __future__ import annotations

import math
import sys
from collections import OrderedDict
from functools import partial

from PySide6.QtCore import QElapsedTimer, QLineF, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QLineEdit

from .. import render
from . import theme
from .picker import Picker

GAP, MARGIN, PT = 18, 28, 96 / 72
PICTURES = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp")
MOST_KEPT = 2 * render.MOST_PIXELS      # in the pictures of all pages; half a gigabyte


def _pixmap_of(arr, ratio: float) -> QPixmap:
    h, w, _ = arr.shape
    pm = QPixmap.fromImage(QImage(arr.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy())
    pm.setDevicePixelRatio(ratio)
    return pm


def to_pixmap(page, scale: float, ratio: float = 1.0, most=render.MOST_PIXELS) -> QPixmap:
    """The page as a picture. A page of absurd size is drawn coarser, and shown just as large."""
    fine = render.fitting(page, scale * ratio, most)
    return _pixmap_of(render.image(page, fine), fine / scale)


def seen_end(text: str) -> int:
    """Where the text ends for somebody looking at it: before the spaces at its end."""
    return len(text.rstrip()) or len(text)


class LineField(QLineEdit):
    """Takes the typing for the line being edited, lying invisibly on top of it.

    The page shows the text, caret and selection; this supplies everything Windows expects of
    a text box: input methods, clipboard, word movement, its own undo, and screen readers.
    """
    move = Signal(int)          # to the line above or below
    hop = Signal(int)           # to the next or previous piece of text, as in a table
    cancel = Signal()
    moveWords = Signal()
    alignMenu = Signal()
    unseen = 0

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFrame(False)
        self.setAccessibleName("Text of the selected line")
        self.caret_box = QRect()
        self.hide()

    def paintEvent(self, _):
        pass

    # Qt counts positions in UTF-16 units, where an emoji is two; lines count characters.

    def _count(self, k: int) -> int:
        text = self.text()
        if not text or max(text) < "\U00010000":
            return k
        return len(text.encode("utf-16-le", "surrogatepass")[:2 * k].decode("utf-16-le", "ignore"))

    def _units(self, k: int) -> int:
        return len(self.text()[:k].encode("utf-16-le", "surrogatepass")) // 2

    def setText(self, text: str):
        self.unseen = len(text) - seen_end(text)        # spaces at the end that were there before
        super().setText(text)

    def caret(self) -> int:
        return self._count(self.cursorPosition())

    def span(self) -> tuple[int, int]:
        """The selected characters, or the caret twice."""
        if not self.hasSelectedText():
            return (self.caret(),) * 2
        return self._count(self.selectionStart()), self._count(self.selectionEnd())

    def pick(self, start: int, end: int):
        """Select characters, leaving the caret at the end; the same position twice only moves it."""
        a, b = self._units(start), self._units(end)
        if a == b:
            self.setCursorPosition(a)
        else:
            self.setSelection(a, b - a)

    def focusNextPrevChild(self, _):
        return False            # Tab moves between lines, see keyPressEvent

    def inputMethodQuery(self, query):
        if query == Qt.InputMethodQuery.ImCursorRectangle:      # where candidates should appear
            return self.caret_box
        return super().inputMethodQuery(query)

    def event(self, e):
        # With nothing typed to undo, leave Ctrl+Z to the document.
        if e.type() == e.Type.ShortcutOverride and (
                (e.matches(QKeySequence.StandardKey.Undo) and not self.isUndoAvailable())
                or (e.matches(QKeySequence.StandardKey.Redo) and not self.isRedoAvailable())):
            e.ignore()
            return False
        return super().event(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.cancel.emit()
        elif e.key() == Qt.Key.Key_Down and e.modifiers() & Qt.KeyboardModifier.AltModifier:
            self.alignMenu.emit()
        elif e.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.move.emit(1 if e.key() == Qt.Key.Key_Down else -1)
        elif e.keyCombination() == QKeySequence("Ctrl+Shift+Z")[0] and self.isRedoAvailable():
            self.redo()
        elif e.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.hop.emit(1 if e.key() == Qt.Key.Key_Tab else -1)
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.moveWords.emit()
        elif e.matches(QKeySequence.StandardKey.MoveToEndOfLine) \
                or e.matches(QKeySequence.StandardKey.SelectEndOfLine):
            # Many programs leave a space nobody sees at the end of a line. Stop before it, so
            # that "s" makes "sites" of "site". Whoever went behind it with the arrows stays there.
            at, to = self.cursorPosition(), self._units(len(self.text()))
            if at <= to - self.unseen:
                to -= self.unseen
            if e.matches(QKeySequence.StandardKey.SelectEndOfLine):
                a, b = self.selectionStart(), self.selectionEnd()
                start = at if a < 0 else a if at == b else b
                self.setSelection(start, to - start)
            else:
                self.setCursorPosition(to)
        else:
            super().keyPressEvent(e)
            if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                e.accept()      # the page would take it as a request to start editing


class Canvas(QAbstractScrollArea):
    linePressed = Signal(int, int, int, str)    # page, line, text position, how
    lineDragged = Signal(int)               # text position while selecting
    menuRequested = Signal(object)          # screen position, once the line is selected
    startRequested = Signal()               # keyboard: begin editing on this page
    typedNowhere = Signal()                 # letters typed while no line takes them
    placed = Signal()                       # the edited line moved on screen
    emptyPressed = Signal()
    boxPressed = Signal(str)                # a form box, a stamp or a scan, which cannot be edited
    pictureDropped = Signal(object, str)    # (page, picture) or None, and the file
    pageChanged = Signal(int)
    zoomChanged = Signal(float)

    def __init__(self):
        super().__init__()
        self.setFrameShape(self.Shape.NoFrame)
        self.viewport().setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Document pages")
        self.doc = self.view = None
        self.sizes, self.tops = [], []
        self.zoom, self.fit = 1.0, "width"      # or "page", or empty for a zoom that stays
        self.cache: OrderedDict = OrderedDict()
        self.boxes: dict = {}
        self.others: dict = {}              # page -> [(kind, area)] of form boxes and stamps
        self.hover = self.active = None     # (page, line)
        self.fault = ""                     # what went wrong the last time the page was drawn
        self.preview = None                 # (file bytes, line, area that changed)
        self.strip = None                   # the preview as drawn: (scale, top, picture)
        self.shown = QRectF()               # where the edited line was last drawn
        self.draft = None                   # (text, letters that cannot be drawn)
        self.pages: OrderedDict = OrderedDict()     # loaded pages; loading one is slow
        self.pressed = QElapsedTimer()      # since the last double click
        self.field = LineField(self.viewport())
        self.caret, self.anchor, self.bad = 0, 0, False
        self.current = 0
        self.dragging = False
        self.hits: dict = {}                # page -> matches of a search
        self.hit_now = None                 # the match being looked at
        self.flash = None                   # (page, line) pointed out for a moment
        self.flash_box = None               # (page, area) of something else, likewise
        self.flash_timer = QTimer(self, singleShot=True, interval=1600, timeout=self._unflash)
        self.old_view, self.old_pages, self.showing_old = None, OrderedDict(), False
        self.by_key = False
        self.blink = QTimer(self, interval=530, timeout=self._blink)
        self.caret_on = True
        self.picker = Picker(self)
        self.setAcceptDrops(True)
        self.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.horizontalScrollBar().valueChanged.connect(lambda _: self._place())

    # -- document

    def set_document(self, doc):
        self.set_active(None)
        self.picker.forget()
        self.doc, self.hover, self.hits, self.hit_now, self.flash = doc, None, {}, None, None
        self.sizes = []
        if self.old_view:
            self.old_view.close()
        self.old_view, self.old_pages = None, OrderedDict()
        self.showing_old, self.current = False, 0
        self.reload()
        self.verticalScrollBar().setValue(0)

    def reload(self, shown=None):
        """Show the document's current contents. shown: the current page, if drawn already."""
        self.cache.clear()
        self.boxes.clear()
        self.others.clear()
        self.pages.clear()
        self.preview = self.draft = self.hover = self.picker.hover = None
        self.picker.stop()
        self.picker.read_ahead.start()
        old, self.view = self.view, render.open_pdf(self.doc.data) if self.doc else None
        if old:
            old.close()
        if self.view and not self.sizes:        # no edit changes the size of a page
            # A damaged page can have no size at all; it still takes a place.
            self.sizes = [tuple(max(1.0, v) for v in self.view.get_page_size(i))
                          for i in range(len(self.view))]
        self._layout()
        if shown:
            self.cache[shown[0], round(self.scale, 4)] = shown[1]

    def show_original(self, on: bool):
        """Show the pages as they were when the file was opened, for as long as a key is held."""
        if not self.doc or on == self.showing_old:
            return
        if on and not self.old_view:
            self.old_view = render.open_pdf(self.doc.base)
        self.showing_old = on
        self.old_pages.clear()
        self.viewport().update()

    def _old_pixmap(self, page: int) -> QPixmap:
        return self._kept(self.old_pages, page, self.old_view)

    def point_out(self, page: int, index: int, start: int = 0, end: int | None = None,
                  flash=True):
        """Scroll a line into view and, unless it is a match, mark it for a moment."""
        self._reveal(page, index, start, end, room=40)
        self.flash = (page, index) if flash else None
        if flash:
            self.flash_timer.start()
        self.viewport().update()

    def point_at(self, page: int, place: tuple):
        """Scroll to where something on a page was changed and mark it for a moment."""
        _, _, y1, x0, x1, y0 = place
        self.flash_box = page, (x0, y0, x1, y1)
        r = self.picker.rect((x0, y0, x1, y1), page)
        view = QRectF(self.viewport().rect()).adjusted(0, 24, 0, -24)
        if r.top() < view.top() or r.bottom() > view.bottom():
            bar = self.verticalScrollBar()
            bar.setValue(int(bar.value() + min(r.top() - 80, r.center().y() - view.center().y())))
        self.flash_timer.start()
        self.viewport().update()

    def _unflash(self):
        self.flash = self.flash_box = None
        self.viewport().update()

    def drawn(self):
        """(page, picture) of the edited page, if it is on screen as it will be saved."""
        if not self.preview or self.draft:
            return None
        out = QPixmap(self._pixmap(self.active[0]))
        p = QPainter(out)
        p.drawPixmap(QPointF(0, self._strip()[0]), self._strip()[1])
        p.end()
        return self.active[0], out

    def _layout(self):
        self.old_pages.clear()
        if self.fit and self.sizes:
            w, h = (max(s) for s in zip(*self.sizes))
            room = (self.viewport().width() - 2 * MARGIN) / (w * PT)
            if self.fit == "page":
                room = min(room, (self.viewport().height() - GAP) / (h * PT))
            self.zoom = max(0.2, min(2.0, room))
        self.tops, y = [], MARGIN
        for _, h in self.sizes:
            self.tops.append(y)
            y += h * self.scale + GAP
        vw, vh = self.viewport().width(), self.viewport().height()
        wide = max((w for w, _ in self.sizes), default=0) * self.scale + 2 * MARGIN
        self.verticalScrollBar().setRange(0, max(0, int(y - GAP + MARGIN - vh)))
        self.verticalScrollBar().setPageStep(vh)
        self.verticalScrollBar().setSingleStep(48)
        self.horizontalScrollBar().setRange(0, max(0, int(wide - vw)))
        self.horizontalScrollBar().setPageStep(vw)
        self.zoomChanged.emit(self.zoom)
        self._place()
        self.viewport().update()

    def page(self, i: int):
        if i not in self.pages:
            self.pages[i] = self.view[i]
            while len(self.pages) > 12:
                self.pages.popitem(last=False)
        self.pages.move_to_end(i)
        return self.pages[i]

    @property
    def scale(self) -> float:
        return self.zoom * PT

    def begin_with(self, zoom: str):
        """The zoom of the next document: width, page or a number."""
        self.fit = zoom if zoom in ("width", "page") else ""
        if not self.fit:
            self.zoom = max(0.2, min(6.0, float(zoom)))

    def set_zoom(self, zoom: float | str | None, at: QPointF | None = None):
        """Zoom to a factor, None to fit the page width or "page" to fit all of the page.

        What is at the given place stays there.
        """
        self.fit = "width" if zoom is None else "page" if zoom == "page" else ""
        view = QRectF(self.viewport().rect())
        if not at:
            at = view.center()
            if self.active and self.view and view.contains(self._caret_line().p1()):
                at = self._caret_line().p1()
        kept = self._anchor(at.y()) if self.tops else None
        across = (at.x() - self.origin(kept[0]).x()) / self.scale if kept else 0
        if not self.fit:
            self.zoom = max(0.2, min(6.0, zoom))
        self._layout()
        if kept:
            self.verticalScrollBar().setValue(
                round(self.tops[kept[0]] + kept[1] * self.scale - at.y()))
            bar = self.horizontalScrollBar()
            bar.setValue(round(bar.value() + self.origin(kept[0]).x() + across * self.scale
                               - at.x()))
            if self.fit == "page":
                self.go_to(kept[0])

    def go_to(self, page: int):
        if 0 <= page < len(self.tops):
            self.verticalScrollBar().setValue(int(self.tops[page] - 10))

    def origin(self, page: int) -> QPointF:
        w = self.sizes[page][0] * self.scale
        wide = max(s[0] for s in self.sizes) * self.scale + 2 * MARGIN
        area = max(self.viewport().width(), wide)
        return QPointF(round((area - w) / 2 - self.horizontalScrollBar().value()),
                       round(self.tops[page] - self.verticalScrollBar().value()))

    # -- text geometry

    def line(self):
        """The line being edited, as the page shows it now."""
        if not self.active:
            return None
        if self.preview:
            return self.preview[1]
        return self.doc.page_text(self.active[0]).lines[self.active[1]]

    def edges(self) -> list[float]:
        """Caret positions of the line being edited, along its baseline."""
        ln = self.line()
        if not self.draft or self.preview:
            return ln.edges()
        fm, text = QFontMetricsF(self._draft_font(ln)), self.draft[0]
        return [ln.x0 + fm.horizontalAdvance(text[:k]) / self.scale for k in range(len(text) + 1)]

    def _draft_font(self, ln) -> QFont:
        op = ln.main
        f = QFont(op.font.typeface)
        f.setPixelSize(max(6, round(op.height * self.scale)))
        f.setBold(op.font.style[1])
        f.setItalic(op.font.style[2])
        return f

    def spot(self, page: int, line, x: float, up: float = 0) -> QPointF:
        """Viewport position of a point on a line."""
        a, b = render.point(self.page(page), *line.point(x, up))
        o = self.origin(page)
        return QPointF(o.x() + a * self.scale, o.y() + b * self.scale)

    def area(self) -> QRectF:
        """Where the line being edited is in the viewport."""
        ln, e = self.line(), self.edges()
        return self.quad(self.active[0], ln, min(e[0], ln.x0), max(e[-1], ln.x1), 3).boundingRect()

    def quad(self, page: int, line, x0: float, x1: float, pad: float = 0) -> QPolygonF:
        """Part of a line as a shape in viewport pixels; follows rotated text."""
        up = max(o.height * o.font.ascent for o in line.ops) + pad
        down = min(o.height * o.font.descent for o in line.ops) - pad
        return QPolygonF([self.spot(page, line, x, y) for x, y in (
            (x0 - pad, down), (x1 + pad, down), (x1 + pad, up), (x0 - pad, up))])

    def _line_boxes(self, page: int):
        if page not in self.boxes:
            pg = self.page(page)
            self.boxes[page] = [tuple(v / 8 for v in render.to_device(pg, ln.bbox, 8))
                                for ln in self.doc.page_text(page).lines]
        return self.boxes[page]

    # -- moving by the look of the page, not by the order the file draws things in

    def below(self, page: int, index: int, step: int) -> int | None:
        """The line under (step 1) or over (-1) a line, staying in its column."""
        lines, boxes = self.doc.page_text(page).lines, self._line_boxes(page)
        skip = self.doc.pictured(page)
        x0, y0, x1, y1 = boxes[index]
        best = None
        for i, (a, b, c, d) in enumerate(boxes):
            away = ((b + d) - (y0 + y1)) / 2 * step
            if i == index or i in skip or not lines[i].text.strip() or away <= min(y1 - y0, d - b) / 2:
                continue
            cost = away + 4 * max(a - x1, x0 - c, 0)
            if best is None or cost < best[0]:
                best = cost, i
        return best[1] if best else None

    def in_rows(self, page: int) -> list[int]:
        """The lines of a page row by row, each from left to right, like the cells of a table."""
        lines, boxes = self.doc.page_text(page).lines, self._line_boxes(page)
        rows, skip = [], self.doc.pictured(page)
        for i in sorted((i for i in range(len(lines)) if lines[i].text.strip() and i not in skip),
                        key=lambda i: boxes[i][1] + boxes[i][3]):
            _, y0, _, y1 = boxes[i]
            if rows and (y0 + y1) / 2 < rows[-1][0] + (y1 - y0) / 2:
                rows[-1][1].append(i)
            else:
                rows.append(((y0 + y1) / 2, [i]))
        return [i for _, r in rows for i in sorted(r, key=lambda i: boxes[i][0])]

    def hit(self, pos: QPointF, pictured=False):
        """(page, line) under a viewport position. pictured: look for lines of a scan instead."""
        if not self.view:
            return None
        for page in self._visible():
            o = self.origin(page)
            x, y = (pos.x() - o.x()) / self.scale, (pos.y() - o.y()) / self.scale
            if not (0 <= x <= self.sizes[page][0] and 0 <= y <= self.sizes[page][1]):
                continue
            best, scan = None, self.doc.pictured(page)
            for i, (x0, y0, x1, y1) in enumerate(self._line_boxes(page)):
                if (i in scan) is pictured and x0 - 3 <= x <= x1 + 3 and y0 - 1 <= y <= y1 + 1:
                    size = (x1 - x0) * (y1 - y0)
                    if best is None or size < best[0]:
                        best = size, i
            if best:
                return page, best[1]
        return None

    def _other(self, pos: QPointF) -> str:
        """What cannot be edited at a viewport position: a form box, a stamp, a scan or nothing."""
        for page in self._visible():
            if page not in self.others:
                self.others[page] = self.doc.on_top(page)
            o = self.origin(page)
            x, y = (pos.x() - o.x()) * 8 / self.scale, (pos.y() - o.y()) * 8 / self.scale
            for kind, area in self.others[page]:
                x0, y0, x1, y1 = render.to_device(self.page(page), area, 8)
                if x0 <= x <= x1 and y0 <= y <= y1:
                    return kind
        return "scan" if self.hit(pos, pictured=True) else ""

    def _along(self, page: int, line, pos: QPointF) -> float:
        """How far along the line a viewport position is."""
        a, b = self.spot(page, line, line.x0), self.spot(page, line, line.x0 + 100)
        d = b - a
        return line.x0 + 100 * QPointF.dotProduct(pos - a, d) / QPointF.dotProduct(d, d)

    def position(self, page: int, line, pos: QPointF, letter=False) -> int:
        """Text position nearest to a viewport position, or the letter that is there."""
        x = self._along(page, line, pos)
        e = self.edges() if line is self.line() else line.edges()
        if letter:
            return max((k for k in range(len(e) - 1) if e[k] <= x), default=0)
        return min(range(seen_end(line.text) + 1), key=lambda k: abs(e[k] - x))

    def _visible(self):
        top = self.verticalScrollBar().value()
        bottom = top + self.viewport().height()
        return [i for i, t in enumerate(self.tops)
                if t < bottom and t + self.sizes[i][1] * self.scale > top]

    # -- editing state, driven by the text field

    def set_active(self, target, caret=0, anchor=None):
        self.active, self.preview, self.strip, self.draft, self.bad = target, None, None, None, False
        self.set_caret(caret, caret if anchor is None else anchor)
        if target:
            self.blink.start()
            self._reveal(*target, room=6)       # a line that was clicked stays under the mouse
            self._place()
            self.field.show()
            self.field.setFocus()
        else:
            self.blink.stop()
            if self.field.hasFocus():
                self.setFocus()
            self.field.hide()
        self.viewport().update()

    def set_caret(self, caret: int, anchor: int):
        self.caret, self.anchor, self.caret_on = caret, anchor, True
        if self.active and self.view:
            bar, x = self.horizontalScrollBar(), self._caret_line().x1()
            if x < 4:           # nothing moves for what can be seen already
                bar.setValue(int(bar.value() + x - 80))
            elif x > self.viewport().width() - 24:
                bar.setValue(int(bar.value() + x - self.viewport().width() + 80))
            if not self.blink.isActive():
                self.blink.start()
            self._refresh()

    def _caret_line(self) -> QLineF:
        ln, e = self.line(), self.edges()
        x = e[min(self.caret, len(e) - 1)]
        q = self.quad(self.active[0], ln, x, x)
        return QLineF(q[0], q[3])

    def set_preview(self, data: bytes | None, line=None, boxes=()):
        """Show the line as edited, exactly as the saved file will draw it."""
        self.preview, self.draft, self.bad = (data, line, boxes) if data else None, None, False
        self._changed()

    def set_draft(self, text: str, letters=(), preview=None):
        """Show text that cannot be saved as it is, marking the letters at fault.

        preview: (file bytes, line, area) with others in place of those letters, if there is one.
        """
        self.preview, self.draft, self.bad = preview, (text, letters), True
        ln, page = self.line(), self.active[0]
        at = self.spot(page, ln, ln.x0 - 1.5, ln.chars[0].op.height * 0.3 if ln.chars[0].op else 0)
        o, r = self.origin(page), self.devicePixelRatioF()
        im = self._pixmap(page).toImage()
        x, y = int((at.x() - o.x()) * r), int((at.y() - o.y()) * r)
        self.paper = im.pixelColor(x, y) if im.rect().contains(x, y) else QColor(theme.PAPER)
        self._changed()

    def _changed(self):
        self.strip = None
        self._place()
        self._refresh()

    def _refresh(self):
        """Repaint the edited line only: where it was, and where it is now."""
        if not (self.active and self.view):
            return
        now = self.area().adjusted(-6, -6, 6, 6)
        if self.preview:
            top, pic = self._strip()
            size = pic.deviceIndependentSize()
            now |= QRectF(self.origin(self.active[0]) + QPointF(0, top), size)
        self.viewport().update((now | self.shown).toAlignedRect())
        self.shown = now

    def _place(self):
        """Keep the text box on the line, so Windows knows where typing happens."""
        if self.picker.things and self.view:
            self.placed.emit()
        if self.active and self.view:
            box = self.area().toRect()
            self.field.setGeometry(box)
            c = self._caret_line()
            self.field.caret_box = QRectF(c.p1(), c.p2()).normalized().toRect().translated(
                -box.topLeft())
            self.placed.emit()

    def seen(self) -> bool:
        """Whether the line being edited is in view."""
        return self.area().intersects(QRectF(self.viewport().rect()))

    def _reveal(self, page: int, index: int, start: int = 0, end: int | None = None, room=40):
        """Scroll so that a line, and the letters asked for, can be seen."""
        x0, y0, x1, y1 = (v * self.scale for v in self._line_boxes(page)[index])
        bar, wide = self.horizontalScrollBar(), self.viewport().width()
        left = self.origin(page).x() + x0
        if end is not None or left < 12 or left > wide - 60:
            line = self.doc.page_text(page).lines[index]
            e = line.edges()
            a, b = (self.spot(page, line, e[min(k, len(e) - 1)]).x() for k in (start, end or start))
            if min(a, b) < 4 or max(a, b) > wide - 4:
                bar.setValue(int(bar.value() + min(a, b) - min(80, wide / 4)))
        bar, top = self.verticalScrollBar(), self.tops[page]
        if top + y0 < bar.value() + room:
            bar.setValue(int(top + y0 - 80))
        elif top + y1 > bar.value() + self.viewport().height() - room:
            bar.setValue(int(top + y1 - self.viewport().height() + 80))

    def _blink(self):
        self.caret_on = not self.caret_on
        self.viewport().update()

    # -- painting

    def _pixmap(self, page: int) -> QPixmap:
        return self._kept(self.cache, page, self.view)

    def _kept(self, kept: OrderedDict, page: int, view) -> QPixmap:
        """The picture of a page, drawn unless it is among those used last."""
        key = page, round(self.scale, 4)
        if key not in kept:
            shown = self.page(page) if view is self.view else view[page]
            kept[key] = to_pixmap(shown, self.scale, self.devicePixelRatioF(), self._share())
            while len(kept) > 1 and (len(kept) > 10 or MOST_KEPT < sum(
                    p.width() * p.height() for p in kept.values())):
                kept.popitem(last=False)
        kept.move_to_end(key)
        return kept[key]

    def _share(self) -> int:
        """How many pixels the picture of one page may have, so that all in view can be kept."""
        return min(render.MOST_PIXELS, MOST_KEPT // max(1, len(list(self._visible()))))

    def _strip(self) -> tuple[float, QPixmap]:
        """(top, picture) of the rows around the edited line, drawn from the edited file."""
        (data, line, boxes), (page, _) = self.preview, self.active
        s = render.fitting(
            self.page(page), self.scale * self.devicePixelRatioF(), self._share())
        r = s / self.scale
        if self.strip and self.strip[0] == s:
            return self.strip[1:]
        old = self.doc.page_text(page).lines[self.active[1]]
        pad = max(3, 0.35 * max(o.height for o in old.ops)) * s
        rows = [render.to_device(self.page(page), b, s) for b in (*boxes, old.bbox, line.bbox)]
        pdf = render.open_pdf(data)
        try:
            top, arr = render.strip(pdf[page], s, min(b[1] for b in rows) - pad,
                                    max(b[3] for b in rows) + pad)
        finally:
            pdf.close()
        self.strip = s, top / r, _pixmap_of(arr, r)
        return self.strip[1:]

    def _paint_draft(self, p, page, ln):
        text, letters = self.draft
        e = self.edges()
        if not self.preview:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.paper)
            p.drawPolygon(self.quad(page, ln, ln.x0, max(ln.x1, e[-1]), 1))
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.paper)
            for k, ch in enumerate(text[:len(e) - 1]):
                if ch in letters:
                    p.drawPolygon(self.quad(page, ln, e[k], e[k + 1], 0.3))
        a, b = self.spot(page, ln, ln.x0), self.spot(page, ln, ln.x0 + 100)
        p.save()
        p.translate(a)
        p.rotate(math.degrees(math.atan2(b.y() - a.y(), b.x() - a.x())))
        p.setFont(self._draft_font(ln))
        plain = QColor(theme.LIGHT["text"] if self.paper.lightness() > 110 else theme.PAPER)
        for k, ch in enumerate(text[:len(e) - 1]):
            x, w = (e[k] - ln.x0) * self.scale, (e[k + 1] - e[k]) * self.scale
            wrong = ch in letters
            if self.preview and not wrong:
                continue                # the page shows it already, in its own font
            p.setPen(QPen(QColor(theme.LIGHT["error"]) if wrong else plain, 1.6))
            wide = QFontMetricsF(p.font()).horizontalAdvance(ch)
            if self.preview and wide > w > 0:       # as large as its place allows
                p.save()
                p.translate(x, 0)
                p.scale(w / wide, w / wide)
                p.drawText(QPointF(0, 0), ch)
                p.restore()
            else:
                p.drawText(QPointF(x, 0), ch)
            if wrong:
                p.drawLine(QPointF(x, 3), QPointF(x + max(w, 4), 3))
        p.restore()

    def paintEvent(self, event):
        p = QPainter(self.viewport())
        try:
            self._paint(p, event)
            self.fault = ""
        except Exception as exc:
            # Qt would paint again at once, fail again, and never get to anything else.
            if self.fault != repr(exc):
                self.fault = repr(exc)
                QTimer.singleShot(0, partial(sys.excepthook, *sys.exc_info()))
        finally:
            p.end()

    def _paint(self, p, event):
        p.fillRect(event.rect(), QColor(theme.c["canvas"]))
        if not self.view:
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor(theme.LIGHT["accent"])      # pages are white in both themes
        for page in self._visible():
            o = self.origin(page)
            w, h = (v * self.scale for v in self.sizes[page])
            if not event.rect().intersects(QRectF(o.x(), o.y(), w + 1, h + 2).toAlignedRect()):
                continue
            p.fillRect(QRectF(o.x(), o.y() + 2, w + 1, h), QColor(0, 0, 0, 34))
            if self.showing_old:
                p.drawPixmap(o, self._old_pixmap(page))
                continue
            if not self.picker.paint_page(p, page, o):
                p.drawPixmap(o, self._pixmap(page))
            if self.preview and page == self.active[0]:
                top, pic = self._strip()
                p.drawPixmap(o + QPointF(0, top), pic)
            if self.hover and self.hover[0] == page and self.hover != self.active:
                ln = self.doc.page_text(page).lines[self.hover[1]]
                fill = QColor(accent)
                fill.setAlpha(26)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawPolygon(self.quad(page, ln, ln.x0, ln.x1, 1.5))
        if self.showing_old:
            self._paint_chip(p, "Original")
            return
        seen = set(self._visible())
        found = ((m, piece) for i in seen for m in self.hits.get(i, ()) for piece in m.pieces)
        mark = QColor(theme.MARK)
        for m, (index, a, b) in found:
            page = m.page
            if (page, index) != self.active:
                ln = self.doc.page_text(page).lines[index]
                e, now = ln.edges(), m == self.hit_now
                mark.setAlpha(110 if now else 70)
                p.setPen(QPen(QColor(theme.FOUND), 1.5) if now else Qt.PenStyle.NoPen)
                p.setBrush(mark)
                p.drawPolygon(self.quad(page, ln, e[min(a, len(e) - 1)], e[min(b, len(e) - 1)],
                                        1 if now else 0))
        if self.flash and self.flash[0] in seen and self.flash != self.active:
            ln = self.doc.page_text(self.flash[0]).lines[self.flash[1]]
            p.setPen(QPen(accent, 1.5))
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 36))
            p.drawPolygon(self.quad(self.flash[0], ln, ln.x0, ln.x1, 3))
        if self.flash_box and self.flash_box[0] in seen:
            p.setPen(QPen(accent, 1.5))
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 36))
            p.drawRect(self.picker.rect(self.flash_box[1], self.flash_box[0]).adjusted(-3, -3, 3, 3))
        self.picker.paint(p, seen)
        ln = self.line()
        if not ln and self.by_key and self.hasFocus() and not self.picker.things:
            p.setPen(QPen(QColor(theme.c["accent"]), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(self.viewport().rect().adjusted(1, 1, -1, -1))
        if ln:
            page, e = self.active[0], self.edges()
            if self.draft:
                self._paint_draft(p, page, ln)
            pen = QPen(QColor(theme.LIGHT["error"]) if self.bad else accent, 1.5)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(self.quad(page, ln, min(e[0], ln.x0), max(e[-1], ln.x1 if self.draft
                                                                    else e[-1]), 2.5))
            a, b = sorted((min(self.anchor, len(e) - 1), min(self.caret, len(e) - 1)))
            if a != b:
                fill = QColor(accent)
                fill.setAlpha(70)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawPolygon(self.quad(page, ln, e[a], e[b]))
            elif self.caret_on and self.field.hasFocus():
                p.setPen(QPen(QColor(theme.LIGHT["text"]), 1.6))
                p.drawLine(self._caret_line())

    def _paint_chip(self, p, text):
        """A label at the top of the view that says what is being shown."""
        w = self.fontMetrics().horizontalAdvance(text) + 28
        box = QRectF((self.viewport().width() - w) / 2, 12, w, 28)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.c["text"]))
        p.drawRoundedRect(box, 6, 6)
        p.setPen(QColor(theme.c["window"]))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    # -- events

    def focusInEvent(self, e):
        super().focusInEvent(e)
        # A ring helps whoever got here with the keyboard; after a click it would only distract.
        self.by_key = e.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        self.viewport().update()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.viewport().update()

    def sizeHint(self):
        return QSize(700, 800)

    def _anchor(self, at: float):
        """The page at a height of the view and how far down it that is, in points."""
        y = self.verticalScrollBar().value() + at
        i = max((i for i, t in enumerate(self.tops) if t <= y), default=0)
        return i, (y - self.tops[i]) / self.scale

    def resizeEvent(self, _):
        """The page grows and shrinks with the window; the same lines stay in view."""
        bar = self.verticalScrollBar()
        kept = self._anchor(0) if self.tops and bar.value() else None
        self._layout()
        if kept:
            bar.setValue(round(self.tops[kept[0]] + kept[1] * self.scale))

    def _scrolled(self):
        if not self.tops:
            return
        mid = self.verticalScrollBar().value() + self.viewport().height() / 3
        page = max((i for i, t in enumerate(self.tops) if t <= mid), default=0)
        if page != self.current:
            self.current = page
            self.pageChanged.emit(page)
            self.picker.read_ahead.start()
        self._place()
        self.picker.follow()
        self.viewport().update()

    def mouseMoveEvent(self, e):
        if self.dragging and self.line():
            self.lineDragged.emit(self.position(self.active[0], self.line(), e.position()))
            return
        if self.picker.drag(e.position(), e.modifiers()):
            return
        self._point_at(e.position())

    def _point_at(self, pos: QPointF):
        """Mark what a click would go to: a line that is hit exactly, text, or another thing."""
        thing = None if self.picker.on_rim(pos) else self.picker.before_text(pos)
        hover = None if thing else self.hit(pos)
        thing = thing or (None if hover or self._scanned(pos) else self.picker.hit(pos))
        old = self.picker.hover
        if hover != self.hover or (old and old[1]) is not (thing and thing[1]):
            self.hover, self.picker.hover = hover, thing
            self.viewport().update()
        cursor = self.picker.cursor(pos)
        self.viewport().setCursor(cursor if cursor is not None else Qt.CursorShape.IBeamCursor
                                  if hover else Qt.CursorShape.ArrowCursor)

    def leaveEvent(self, _):
        self.hover = self.picker.hover = None
        self.viewport().update()

    def _scanned(self, pos: QPointF) -> bool:
        """Whether a click is for words of a scan, to say why they stay, not for its picture.

        A right-click and F7 still select the picture.
        """
        return not self.picker.things and bool(self.hit(pos, pictured=True)) \
            and not self.picker.before_text(pos)

    def _target(self, pos: QPointF):
        """((page, line number), line) at a viewport position."""
        if self.active:
            ln, e = self.line(), self.edges()
            if self.quad(self.active[0], ln, min(e[0], ln.x0), max(e[-1], ln.x1), 3).containsPoint(
                    pos, Qt.FillRule.OddEvenFill):
                return self.active, ln
        target = self.hit(pos)
        return target, self.doc.page_text(target[0]).lines[target[1]] if target else None

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self.view and not self._scanned(e.position()) \
                and self.picker.press(e.position(), e.modifiers()):
            return
        target, line = self._target(e.position())
        if not target:
            self.emptyPressed.emit()
            if kind := self._other(e.position()):
                self.boxPressed.emit(kind)
            elif not self.active:
                self.picker.band_from(e.position())
            return
        third = self.pressed.isValid() and self.pressed.elapsed() < QApplication.doubleClickInterval()
        self.pressed.invalidate()
        how = "line" if third and target == self.active else (
            "extend" if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else "")
        self.dragging = not how
        self.linePressed.emit(*target, self.position(target[0], line, e.position()), how)

    def mouseDoubleClickEvent(self, e):
        target, line = self._target(e.position())
        if e.button() == Qt.MouseButton.LeftButton and self.picker.things:
            self.picker.start = None
            self.picker.wanted.emit("edit" if self.picker.text else "replace")
        elif e.button() == Qt.MouseButton.LeftButton and target:
            self.pressed.start()
            self.dragging = False
            self.linePressed.emit(*target, self.position(target[0], line, e.position(), True),
                                  "word")

    def contextMenuEvent(self, e):
        pos = QPointF(self.viewport().mapFromGlobal(e.globalPos()))
        picker = self.picker
        by_key = e.reason() == e.Reason.Keyboard
        picker.settle()
        over = None if by_key else picker.before_text(pos)
        target = None if over else self._target(pos)[0]
        over = over or (None if by_key or target else picker.hit(pos))
        if picker.things:
            # What is under the pointer counts, not what else is selected around it.
            under = over or target and (target[0], picker.line_of_text(*target))
            mine = under[0] == picker.page and any(under[1].same(t) for t in picker.things) \
                if under else picker.area().adjusted(-4, -4, 4, 4).contains(pos)
            if by_key or mine:
                picker.menuWanted.emit(e.globalPos())
                return
        if not by_key and not target and picker.press(pos, Qt.KeyboardModifier.NoModifier) \
                and picker.things:
            picker.start = None
            picker.menuWanted.emit(e.globalPos())
            return
        target, line = self._target(pos)
        if target:
            picker.clear()
        if target and target != self.active:
            self.linePressed.emit(*target, self.position(target[0], line, pos), "")
        if target and self.active == target:
            self.menuRequested.emit(e.globalPos())

    def _scroll_by_key(self, e) -> bool:
        key, bar = e.key(), self.verticalScrollBar()
        back = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        step = self.viewport().height() - 48        # a little of what was read stays in view
        if key == Qt.Key.Key_PageDown or key == Qt.Key.Key_Space and not back:
            bar.setValue(bar.value() + step)
        elif key == Qt.Key.Key_PageUp or key == Qt.Key.Key_Space:
            bar.setValue(bar.value() - step)
        elif key == Qt.Key.Key_Home:
            bar.setValue(0)
        elif key == Qt.Key.Key_End:
            bar.setValue(bar.maximum())
        else:
            return False
        return True

    def focusNextPrevChild(self, _):
        return not self.picker.things and super().focusNextPrevChild(_)

    def keyPressEvent(self, e):
        if self.view and self.picker.key(e):
            pass
        elif self.view and e.key() == Qt.Key.Key_F7:
            self.emptyPressed.emit()
            if not self.active and not self.picker.next(
                    -1 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1):
                self.boxPressed.emit("nothing")
        elif self.view and e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F2):
            if self.active:
                self.field.setFocus()
            else:
                self.startRequested.emit()
        elif self.active and e.key() == Qt.Key.Key_Escape:
            self.field.cancel.emit()
        elif self._scroll_by_key(e):
            pass
        else:
            if self.view and e.text().strip() and e.text().isprintable() \
                    and not e.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.typedNowhere.emit()
            super().keyPressEvent(e)

    def mouseReleaseEvent(self, e):
        self.dragging = False
        if self.view and self.picker.release(e.modifiers()):
            self._point_at(e.position())

    # -- a picture file from the desktop goes in the place of the one it is dropped on

    @staticmethod
    def _picture_file(e) -> str:
        files = [u.toLocalFile() for u in e.mimeData().urls()] if e.mimeData().hasUrls() else []
        return files[0] if len(files) == 1 and files[0].lower().endswith(PICTURES) else ""

    def dragEnterEvent(self, e):
        if self.view and self.picker.on and self._picture_file(e):
            e.acceptProposedAction()
        else:
            e.ignore()          # the window opens other files

    def dragMoveEvent(self, e):
        self.hover, self.picker.hover = None, self.picker.hit(e.position(), "picture")
        self.viewport().update()
        e.setAccepted(bool(self.picker.hover))

    def dragLeaveEvent(self, _):
        self.picker.hover = None
        self.viewport().update()

    def dropEvent(self, e):
        if found := self.picker.hit(e.position(), "picture"):
            e.acceptProposedAction()
            self.picker.hover = None
            self.pictureDropped.emit(found, self._picture_file(e))

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(self.zoom * (1.12 if e.angleDelta().y() > 0 else 1 / 1.12), e.position())
        else:
            super().wheelEvent(e)

    def event(self, e):
        if e.type() == e.Type.DevicePixelRatioChange:
            self.cache.clear()
        return super().event(e)
