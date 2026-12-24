"""Selecting lines, boxes, pictures and pieces of text on the page, and moving them by hand.

The canvas asks this first whether a click or a key is meant for a thing. Nothing here changes
the document: what the hand does is shown at once and handed on as a wish.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QPixmap

from .. import render
from ..arrange import around, key_of
from ..objects import scene
from . import theme

NEAR = 4.0              # pixels around a line that still count as on it
ON_LINE = 2.0           # this near, a line comes before the text beside it
SNAP = 5.0              # pixels from where an edge finds others to line up with
START = 4.0             # pixels before a click becomes a drag
GRIP = 4.5              # half the size of a handle
REACH = 8.0             # pixels around a handle that count as on it
RIM = 7.0               # pixels around the edited line by which it can be dragged
MOST_EDGES = 4000       # that others can be lined up with
MOST_FRAMES = 400       # around single things; more of them are shown as one
WAIT = 600              # milliseconds after the last arrow key until a move is made


@dataclass
class Thing:
    """Something selected on the page."""
    kind: str           # line, box, shape, picture or text
    box: tuple          # in the coordinates of the page
    name: str
    key: tuple = ()     # what the document knows it by
    text: tuple = ()    # (place, text) of a piece of text
    flat: bool = False
    order: int = 0
    thick: float = 0.0  # of a drawn line, which reaches half of it out of both ends of its box

    def same(self, other) -> bool:
        return (self.key, self.text) == (other.key, other.text)


class Picker(QObject):
    picked = Signal()               # what is selected has changed
    moved = Signal(float, float, bool)      # by so many points, and whether as a copy
    resized = Signal(tuple)         # the new box
    menuWanted = Signal(object)     # screen position
    wanted = Signal(str)            # delete, replace, paste or edit, from a key or a double click
    nudged = Signal()               # arrow keys have begun to move what is selected

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self.on = True              # whether anything on the pages may be changed
        self.step, self.lines_up = 1.0, True    # points for an arrow key, and whether edges find others
        self.typed = lambda: None   # gives the text of the line that is being edited
        self.wait = QTimer(self, singleShot=True, interval=WAIT, timeout=self.settle)
        self.read_ahead = QTimer(self, singleShot=True, interval=200, timeout=self._read)
        self.forget()

    def forget(self):
        self.page, self.things, self.hover = 0, [], None
        self._boxes: dict = {}
        self._flats: dict = {}          # (page, box) -> the same in points from the top left
        self.stop()

    def stop(self):
        """Show everything where it is."""
        self.wait.stop()
        self.start = self.grip = None           # where a drag began, and the handle it holds
        self.spot = self.last = None            # the same on its page, and where the pointer was last
        self.leaving = None                     # what a click with Shift takes out of the selection
        self.dragging = self.begun = False
        self.by = QPointF()                     # how far, in pixels
        self.shape = None                       # the rectangle that a handle has made
        self.guides: list = []
        self.sprite = None                      # (scale, page without the things, things, place)
        self.edges = None
        self.band = None                        # (page, corner, other corner) of a frame that is drawn
        self.caught: list = []                  # what is in it

    @property
    def text(self) -> bool:
        return any(t.kind == "text" for t in self.things)

    # -- places

    def _seen(self, page: int):
        """[(thing, rectangle in points from the top left)] of all that is drawn on a page."""
        c = self.canvas
        now = scene(c.doc, page)
        if page not in self._boxes or self._boxes[page][0] is not now:
            pg = c.page(page)
            seen = [(Thing(i.kind, i.box, i.name, key_of(i), flat=i.flat, order=i.order,
                           thick=max(q.width for q in i.pieces) if i.kind == "line" else 0.0),
                     self._flat(pg, i.box), i) for i in now.items]
            self._boxes[page] = now, seen, {id(i): t for t, _, i in seen}
        return self._boxes[page][1]

    def _read(self):
        """Take the page in view apart before somebody points at it."""
        c = self.canvas
        if self.on and c.view and not c.showing_old and c._visible():
            self._seen(c.current)

    @staticmethod
    def _flat(pg, box) -> QRectF:
        x0, y0, x1, y1 = (v / 8 for v in render.to_device(pg, box, 8))
        return QRectF(x0, y0, x1 - x0, y1 - y0)

    def rect(self, box, page=None) -> QRectF:
        """A box of the page in the viewport."""
        c, page = self.canvas, self.page if page is None else page
        r = self._flats.get((page, box))
        if r is None:
            if len(self._flats) > 50_000:
                self._flats.clear()
            r = self._flats[page, box] = self._flat(c.page(page), box)
        o, s = c.origin(page), c.scale
        return QRectF(o.x() + r.x() * s, o.y() + r.y() * s, r.width() * s, r.height() * s)

    def area(self) -> QRectF:
        """All that is selected, where it is shown now."""
        if self.shape is not None:
            return self.shape
        return self.rect(around([t.box for t in self.things])).translated(self.by) if self.things else QRectF()

    def _points(self, d: QPointF) -> tuple[float, float]:
        """A distance on the screen in the coordinates of the page, which can be turned."""
        pg, s = self.canvas.page(self.page), self.canvas.scale
        o, a, b = (render.point(pg, x, y) for x, y in ((0, 0), (1000, 0), (0, 1000)))
        ax, ay, bx, by = (v / 1000 for v in (a[0] - o[0], a[1] - o[1], b[0] - o[0], b[1] - o[1]))
        det = ax * by - ay * bx or 1.0
        x, y = d.x() / s, d.y() / s
        return (x * by - y * bx) / det, (y * ax - x * ay) / det

    def size(self) -> tuple[float, float]:
        """Width and height of the selection in points, as it is seen."""
        r = self.area()
        return r.width() / self.canvas.scale, r.height() / self.canvas.scale

    # -- finding

    def hit(self, pos: QPointF, only: str = "", near: float = NEAR):
        """(page, thing) at a viewport position: a line first, then the smallest of the others."""
        c = self.canvas
        if not (self.on and c.view) or c.showing_old:
            return None
        for page in c._visible():
            o, s = c.origin(page), c.scale
            x, y = (pos.x() - o.x()) / s, (pos.y() - o.y()) / s
            wide, high = c.sizes[page]
            if not (0 <= x <= wide and 0 <= y <= high):
                continue
            best, room = None, near / s
            for t, r, item in self._seen(page):
                if only and t.kind != only or not r.adjusted(-room, -room, room, room).contains(x, y):
                    continue
                size = r.width() * r.height()
                if t.kind == "line":
                    cost = -1.0, max(abs(y - r.center().y()) if t.flat else abs(x - r.center().x()), 0)
                elif t.kind in ("box", "shape") and (_hollow(item) or size > 0.5 * wide * high):
                    if r.adjusted(room, room, -room, -room).contains(x, y):
                        continue        # its inside belongs to what stands there
                    cost = 0.0, size
                else:
                    cost = 1.0, size
                if best is None or cost < best[0]:
                    best = cost, t
            return (page, best[1]) if best else None
        return None

    def before_text(self, pos: QPointF):
        """The line under the pointer if it is hit so well that it comes before text near it."""
        found = self.hit(pos, "line", ON_LINE)
        if not found:
            return None
        page, t = found
        text = self.canvas.hit(pos)
        if text:
            line = self.canvas.doc.page_text(page).lines[text[1]]
            # Seen along the words, which can run in any direction.
            cos, sin = math.cos(line.angle), math.sin(line.angle)
            ends = [(x * cos + y * sin, y * cos - x * sin) for x in t.box[::2] for y in t.box[1::2]]
            (x0, x1), (y0, y1) = ((min(v), max(v)) for v in zip(*ends))
            size, mid = line.main.height, (y0 + y1) / 2
            # An underline belongs to its words, and so does what strikes them out.
            if x1 - x0 >= y1 - y0 and line.base - 0.35 * size < mid < line.base + size \
                    and x0 < line.x1 and line.x0 < x1 and x1 - x0 < 1.3 * (line.x1 - line.x0) + 2:
                return None
        return found

    def grip_at(self, pos: QPointF):
        """The handle under the pointer: (-1, 0 or 1 across, -1, 0 or 1 down)."""
        if len(self.things) != 1 or self.text:
            return None
        r, line = self.area(), self.things[0].kind == "line"
        inside = r.contains(pos)
        across = line and r.width() >= r.height()

        def reach(size, at, low, high, along):
            """Inside of a small thing there has to be room to take hold of the thing itself."""
            within = low < at < high if line else inside
            return min(REACH, size / 4) if within and along else REACH
        wide = reach(r.width(), pos.x(), r.left(), r.right(), across or not line)
        high = reach(r.height(), pos.y(), r.top(), r.bottom(), not across)
        found = [(abs(pos.x() - q.x()) + abs(pos.y() - q.y()), g) for g, q in self._grips().items()
                 if abs(pos.x() - q.x()) <= wide and abs(pos.y() - q.y()) <= high]
        return min(found)[1] if found else None

    def _small(self, pos: QPointF) -> bool:
        """Whether the pointer is in the selected thing, and that is too small to aim at its edge."""
        r = self.area() if len(self.things) == 1 and not self.text else QRectF()
        return r.contains(pos) and max(r.width(), r.height()) < 4 * REACH

    def _grips(self) -> dict:
        r, t = self.area(), self.things[0]
        if t.kind == "line":
            wide = r.width() >= r.height()
            return {(-1, 0): QPointF(r.left(), r.center().y()),
                    (1, 0): QPointF(r.right(), r.center().y())} if wide else {
                (0, -1): QPointF(r.center().x(), r.top()),
                (0, 1): QPointF(r.center().x(), r.bottom())}
        out = {(a, b): QPointF(r.center().x() + a * r.width() / 2, r.center().y() + b * r.height() / 2)
               for a in (-1, 0, 1) for b in (-1, 0, 1) if a or b}
        return {g: q for g, q in out.items()
                if (g[0] or r.width() > 36) and (g[1] or r.height() > 36)}

    def on_rim(self, pos: QPointF) -> bool:
        """Whether the pointer is on the frame around the line that is being edited."""
        c = self.canvas
        if not (self.on and c.active and c.view):
            return False
        r = c.area()
        return r.adjusted(-RIM, -RIM, RIM, RIM).contains(pos) \
            and not r.adjusted(-1, -1, 1, 1).contains(pos) and not c.hit(pos)

    def cursor(self, pos: QPointF):
        """The pointer to show, or None if nothing here is under it."""
        shape = Qt.CursorShape
        if g := self.grip_at(pos):
            return {(0, 1): shape.SizeVerCursor, (1, 0): shape.SizeHorCursor}.get(
                (abs(g[0]), abs(g[1])),
                shape.SizeFDiagCursor if g[0] * g[1] > 0 else shape.SizeBDiagCursor)
        return shape.SizeAllCursor if self.on_rim(pos) or self.hover or self._small(pos) else None

    # -- selecting

    def pick(self, page: int, things: list):
        """Select these things."""
        self.stop()
        self.page, self.things, self.hover = page, list(things), None
        self.picked.emit()
        self.canvas.viewport().update()

    def clear(self):
        if self.things or self.dragging:
            self.pick(self.page, [])

    def put_down(self):
        """Select nothing any more, but keep a move that arrow keys have shown."""
        self.settle()
        self.clear()

    def line_of_text(self, page: int, index: int) -> Thing:
        doc = self.canvas.doc
        line = doc.page_text(page).lines[index]
        return Thing("text", line.bbox, "Text", text=(doc._place(page, index), line.text))

    def find(self, page: int, key: tuple) -> Thing | None:
        """The thing that has this key now."""
        self._seen(page)
        now, _, things = self._boxes[page]
        found = now.at(key[0], key[1:])
        return things[id(found[-1])] if found else None

    def renew(self):
        """Keep selected what is still there after the document has changed."""
        doc, kept = self.canvas.doc, []
        for t in self.things if self.page < doc.page_count else ():
            if t.key:
                kept.append(self.find(self.page, t.key))
            else:
                index = next((line.index for line in doc.page_text(self.page).saying(t.text[1])
                              if doc._place(self.page, line.index) == t.text[0]), None)
                kept.append(None if index is None else self.line_of_text(self.page, index))
        if self.things:
            self.pick(self.page, [t for t in kept if t])

    def _within(self, page: int, area: QRectF) -> list:
        """All that stands in a part of the page, given in points from the top left."""
        c = self.canvas
        area = area.adjusted(-1, -1, 1, 1)
        out = [t for t, r, _ in self._seen(page) if area.contains(r)]
        lines, scan = c.doc.page_text(page).lines, c.doc.pictured(page)
        for line, (x0, y0, x1, y1) in zip(lines, c._line_boxes(page)):
            if line.text.strip() and line.index not in scan and area.contains(QRectF(x0, y0, x1 - x0, y1 - y0)):
                out.append(self.line_of_text(page, line.index))
        return out

    def contents(self) -> list:
        """What stands in the one box that is selected."""
        if len(self.things) != 1 or self.things[0].kind in ("text", "line"):
            return []
        t = self.things[0]
        return [o for o in self._within(self.page, self._flat(self.canvas.page(self.page), t.box))
                if not o.same(t)]

    def with_contents(self):
        """Select what stands in a box together with it, so that it all moves as one."""
        self.settle()
        if more := self.contents():
            self.pick(self.page, [*self.things, *more])

    def select_all(self):
        """Select everything on the page in view, but not the paper it stands on."""
        c = self.canvas
        page, (wide, high) = c.current, c.sizes[c.current]
        large = {t.key for t, r, _ in self._seen(page) if r.width() * r.height() > 0.6 * wide * high}
        self.pick(page, [t for t in self._within(page, QRectF(-1e5, -1e5, 2e5, 2e5)) if t.key not in large])

    def band_from(self, pos: QPointF):
        """An empty place was pressed. A frame can be drawn from it around what is to be selected."""
        c = self.canvas
        if self.on and c.view and not c.showing_old and c._visible():
            page = min(c._visible(), key=lambda k: abs(pos.y() - self._middle(k)))
            at = (pos - c.origin(page)) / c.scale
            self.band, self.caught, self.start = (page, at, at), [], pos

    def _middle(self, page: int) -> float:
        c = self.canvas
        return c.origin(page).y() + c.sizes[page][1] * c.scale / 2

    def _pull(self, pos: QPointF):
        """Draw the frame to where the pointer is."""
        c, (page, at, _) = self.canvas, self.band
        self.band = page, at, (pos - c.origin(page)) / c.scale
        if not self.begun and max(abs(pos.x() - self.start.x()), abs(pos.y() - self.start.y())) < START:
            return
        self.begun = True
        self.hover = c.hover = None
        self.caught = self._within(page, QRectF(at, self.band[2]).normalized())
        c.viewport().update()

    def next(self, step: int):
        """Select the next thing on the page, in the order of reading."""
        c = self.canvas
        page = self.page if self.things else c.current
        rows = sorted(((round(r.top() / 4), r.left(), k, t) for k, (t, r, _) in
                       enumerate(self._seen(page))), key=lambda v: v[:3])
        if not rows:
            return False
        at = next((k for k, v in enumerate(rows) if self.things and v[3].same(self.things[0])), None)
        if at is None:
            top = -c.origin(page).y() / c.scale
            at = next((k for k, v in enumerate(rows) if v[0] * 4 >= top), 0) - (step > 0)
        self.pick(page, [rows[(at + step) % len(rows)][3]])
        self.show_it()
        return True

    def show_it(self):
        """Scroll so that the selection can be seen."""
        c, r = self.canvas, self.area()
        view, bar = QRectF(c.viewport().rect()).adjusted(12, 12, -12, -70), c.verticalScrollBar()
        if r.top() < view.top() or r.bottom() > view.bottom() and r.height() < view.height():
            bar.setValue(int(bar.value() + r.center().y() - view.center().y()))
        bar = c.horizontalScrollBar()
        if r.left() < view.left() or r.right() > view.right() and r.width() < view.width():
            bar.setValue(int(bar.value() + r.center().x() - view.center().x()))

    # -- the hand

    def _hold(self, pos: QPointF):
        """A drag can begin here."""
        self.start = pos
        self.spot = (pos - self.canvas.origin(self.page)) / self.canvas.scale

    def press(self, pos: QPointF, keys) -> bool:
        """A click. Returns whether it was meant for a thing."""
        c, more = self.canvas, bool(keys & Qt.KeyboardModifier.ShiftModifier)
        self.settle()
        self.grip = self.leaving = None
        if g := self.grip_at(pos):
            self._hold(pos)
            self.grip = g
            return True
        if self.on_rim(pos):
            page, index = c.active
            old, typed = c.doc.page_text(page).lines[index], self.typed()
            c.emptyPressed.emit()               # keeps what was typed
            if c.active or typed is not None and not typed.strip():
                return True                     # nothing is left of a line without any text
            at = min(c.doc.page_text(page).lines, key=lambda x: abs(x.base - old.base)
                     + abs(x.x0 - old.x0) + abs(x.angle - old.angle))
            self.pick(page, [self.line_of_text(page, at.index)])
            self._hold(pos)
            return True
        found = self.before_text(pos)
        text = None if found else c._target(pos)[0]
        if text:
            if self.things and text[0] == self.page and (
                    more or any(t.same(self.line_of_text(*text)) for t in self.things)):
                found = text[0], self.line_of_text(*text)
            else:
                self.clear()
                return False
        found = found or self.hit(pos) or ((self.page, self.things[0]) if self._small(pos) else None)
        if not found:
            if not more:                # or a frame adds to what is selected
                self.clear()
            return False
        if c.active:
            c.emptyPressed.emit()
            if c.active:
                return True
            found = self.hit(pos)               # keeping the text can have changed the page
            if not found:
                return True
        page, t = found
        mine = next((o for o in self.things if o.same(t)), None) if page == self.page else None
        if more and mine:
            self.leaving = mine                 # unless it is dragged
        elif more and self.things and page == self.page:
            self.pick(page, [*self.things, t])
        elif mine is None:
            self.pick(page, [t])
            wide, high = c.sizes[page]
            r = self._flat(c.page(page), t.box)
            if r.width() * r.height() > 0.6 * wide * high:
                return True                     # nobody moves a whole page by accident
        if self.things:
            self._hold(pos)
        return True

    def drag(self, pos: QPointF, keys) -> bool:
        """The mouse moved with the button down. Returns whether a thing goes with it."""
        if self.start is None:
            return False
        if self.band:
            self.last = pos, keys
            self._pull(pos)
            return True
        # The page can have moved under the pointer since then.
        self.start = self.canvas.origin(self.page) + self.spot * self.canvas.scale
        self.last, d = (pos, keys), pos - self.start
        if not self.begun:
            if max(abs(d.x()), abs(d.y())) < START:
                return True
            self.begun = self.dragging = True
            self.hover = self.canvas.hover = None
            self._lift()
            self.picked.emit()
        straight = bool(keys & Qt.KeyboardModifier.ShiftModifier)
        free = not self.lines_up or bool(keys & Qt.KeyboardModifier.AltModifier)
        if self.grip:
            self._reshape(d, straight, free)
        else:
            if straight:
                d = QPointF(d.x(), 0) if abs(d.x()) >= abs(d.y()) else QPointF(0, d.y())
            self.by = QPointF()
            if not free:
                r = self.area()
                d += self._snap(r.translated(d), d, straight)
                # What goes down stays in its column if it nearly is there, and the same across.
                near = [abs(d.x()) <= SNAP < abs(d.y()) / 2, abs(d.y()) <= SNAP < abs(d.x()) / 2]
                if any(near):
                    d = QPointF(0 if near[0] else d.x(), 0 if near[1] else d.y())
                    self.guides = [g for g in self.guides if not near[g[0]]]
            self.by = d
        self.canvas.viewport().update()
        return True

    def follow(self):
        """Keep what is dragged under the pointer when the page moves."""
        if (self.dragging or self.band and self.begun) and self.start is not None:
            self.drag(*self.last)

    def release(self, keys) -> bool:
        if self.start is None:
            return False
        self.follow()
        if self.band:
            page, caught, begun = self.band[0], self.caught, self.begun
            self.band, self.caught, self.start, self.begun = None, [], None, False
            if begun:
                more = keys & Qt.KeyboardModifier.ShiftModifier and page == self.page
                kept = [t for t in self.things if not any(t.same(o) for o in caught)] if more else []
                self.pick(page, kept + caught)
            return begun
        by, shape, begun, leaving = self.by, self.shape, self.begun, self.leaving
        self.start = None
        self.dragging = False
        if not begun:
            if leaving:
                self.pick(self.page, [o for o in self.things if o is not leaving])
            return True
        copy = bool(keys & Qt.KeyboardModifier.ControlModifier)
        if shape is not None:
            corner = self.canvas.origin(self.page)
            pg, s = self.canvas.page(self.page), self.canvas.scale
            a = render.from_device(pg, (shape.left() - corner.x()) / s, (shape.top() - corner.y()) / s)
            b = render.from_device(pg, (shape.right() - corner.x()) / s,
                                   (shape.bottom() - corner.y()) / s)
            self.resized.emit((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
        elif abs(by.x()) + abs(by.y()) > 0.01:
            self.moved.emit(*self._points(by), copy)
        else:
            self.stop()
            self.picked.emit()                  # it is where it was, and its bar comes back
        self.stop()
        self.canvas.viewport().update()
        return True

    def nudge(self, x: float, y: float):
        """Move by points on the screen. Several of these in a row are one change."""
        if not self.sprite:
            self._lift()
        if not self.wait.isActive():
            self.nudged.emit()
        self.by += QPointF(x, y) * self.canvas.scale
        self.wait.start()
        self.canvas.viewport().update()

    def settle(self):
        """Make the move that arrow keys have shown."""
        if self.wait.isActive() or not self.start and not self.dragging and not self.by.isNull():
            by = self.by
            self.stop()
            if not by.isNull() and self.things:
                self.moved.emit(*self._points(by), False)

    def key(self, e) -> bool:
        """A key. Returns whether it was meant for what is selected."""
        k, keys = e.key(), Qt.Key
        if (self.dragging or self.band) and k == keys.Key_Escape:
            self.stop()
            self.picked.emit()
            self.canvas.viewport().update()
            return True
        if e.matches(QKeySequence.StandardKey.SelectAll) and self.on and not self.canvas.active:
            self.settle()
            self.select_all()
            return True
        if not self.things:
            return False
        step = self.step * (10 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1)
        way = {keys.Key_Left: (-1, 0), keys.Key_Right: (1, 0), keys.Key_Up: (0, -1),
               keys.Key_Down: (0, 1)}.get(k)
        view = QRectF(self.canvas.viewport().rect())
        if not self.area().adjusted(-1, -1, 1, 1).intersects(view) and (
                way or e.matches(QKeySequence.StandardKey.Paste) or k in (
                    keys.Key_Delete, keys.Key_Backspace, keys.Key_Return, keys.Key_Enter,
                    keys.Key_F2)):
            self.show_it()              # nothing is changed that cannot be seen
            return True
        if way:
            self.nudge(way[0] * step, way[1] * step)
        elif k == keys.Key_Escape:
            self.put_down()
        elif k in (keys.Key_Delete, keys.Key_Backspace):
            self.settle()
            self.wanted.emit("delete")
        elif k in (keys.Key_Return, keys.Key_Enter, keys.Key_F2):
            self.settle()
            self.wanted.emit("edit" if self.text else "replace")
        elif e.matches(QKeySequence.StandardKey.Paste):
            self.settle()
            self.wanted.emit("paste")
        elif k in (keys.Key_Tab, keys.Key_Backtab):
            self.settle()
            self.next(1 if k == keys.Key_Tab else -1)
        else:
            return False
        return True

    # -- lining up

    def _others(self):
        """The edges and middles of everything else on the page: (across, down) as rows of
        (where, from, to)."""
        if self.edges is None:
            c, mine = self.canvas, self.things
            keys = {m.key for m in mine}
            rects = [r for t, r, _ in self._seen(self.page) if t.key not in keys]
            lines = c.doc.page_text(self.page).lines
            own: dict = {}
            for place, text in {m.text for m in mine if m.text and len(m.text[0]) > 3}:
                own.setdefault(text, []).append(place[3])
            rects += [QRectF(x0, y0, x1 - x0, y1 - y0)
                      for line, (x0, y0, x1, y1) in zip(lines, c._line_boxes(self.page))
                      if line.text.strip() and not any(abs(line.x0 - x) < 0.3 for x in own.get(line.text, ()))]
            wide, high = c.sizes[self.page]
            r = np.array([(q.left(), q.top(), q.right(), q.bottom()) for q in rects[:MOST_EDGES]]
                         + [(0, 0, wide, high)], float)
            self.edges = [np.concatenate([np.stack(
                (v, r[:, 1 - k], r[:, 3 - k]), 1) for v in (r[:, k], (r[:, k] + r[:, k + 2]) / 2,
                                                            r[:, k + 2])]) for k in (0, 1)]
        return self.edges

    def _snap(self, r: QRectF, d: QPointF, straight=False, across=(0, 0.5, 1), down=(0, 0.5, 1)):
        """How much further a rectangle has to go to line up with something, noting the guides."""
        c = self.canvas
        o, s, out = c.origin(self.page), c.scale, [0.0, 0.0]
        self.guides = []
        box = ((r.left() - o.x()) / s, (r.top() - o.y()) / s, (r.right() - o.x()) / s,
               (r.bottom() - o.y()) / s)
        ways = [(k, parts) for k, parts in ((0, across), (1, down))
                if parts and not (straight and abs((d.x(), d.y())[k]) < 0.01)]
        for k, parts in ways:
            spots = self._others()[k]
            mine = [box[k] + f * (box[k + 2] - box[k]) for f in parts]
            gap = spots[:, 0][None, :] - np.array(mine)[:, None]
            at = np.unravel_index(np.abs(gap).argmin(), gap.shape)
            if abs(gap[at]) * s > SNAP:
                continue
            out[k] = float(gap[at])
        x, y = out
        box = box[0] + x, box[1] + y, box[2] + x, box[3] + y
        for k, parts in ways:
            spots = self._others()[k]
            for f in parts:
                v = box[k] + f * (box[k + 2] - box[k])
                same = spots[np.abs(spots[:, 0] - v) < 0.06]
                if len(same):
                    a = min(box[1 - k], float(same[:, 1].min()))
                    b = max(box[3 - k], float(same[:, 2].max()))
                    self.guides.append((k, v, a, b))
        return QPointF(x * s, y * s)

    def _reshape(self, d: QPointF, straight: bool, free: bool):
        """Move the edges that a handle holds."""
        t, (gx, gy) = self.things[0], self.grip
        self.shape = None
        r = self.area()
        x0, y0, x1, y1 = r.left(), r.top(), r.right(), r.bottom()
        least = 4.0
        new = [min(x0 + d.x(), x1 - least) if gx < 0 else x0, min(y0 + d.y(), y1 - least) if gy < 0
               else y0, max(x1 + d.x(), x0 + least) if gx > 0 else x1,
               max(y1 + d.y(), y0 + least) if gy > 0 else y1]
        keep = gx and gy and (t.kind == "picture") != straight      # a picture is not distorted
        if not free and not keep:
            more = self._snap(QRectF(new[0], new[1], new[2] - new[0], new[3] - new[1]), d,
                              across=((0,) if gx < 0 else (1,)) if gx else (),
                              down=((0,) if gy < 0 else (1,)) if gy else ())
            new[0 if gx < 0 else 2] += more.x() if gx else 0
            new[1 if gy < 0 else 3] += more.y() if gy else 0
        else:
            self.guides = []
        if keep:
            f = max((new[2] - new[0]) / max(r.width(), 1), (new[3] - new[1]) / max(r.height(), 1))
            w, h = r.width() * f, r.height() * f
            new = [x1 - w if gx < 0 else x0, y1 - h if gy < 0 else y0,
                   x1 if gx < 0 else x0 + w, y1 if gy < 0 else y0 + h]
        self.shape = QRectF(QPointF(new[0], new[1]), QPointF(new[2], new[3]))

    # -- showing

    def _lift(self):
        """Cut the things out of the page, so that they can be seen moving over what is left."""
        c = self.canvas
        self.sprite = None
        place = self.area().adjusted(-3, -3, 3, 3)
        with_it = c._pixmap(self.page)
        try:
            data = c.doc.without(self.page, *self.args())
            pdf = render.open_pdf(data)
            try:
                fine = render.fitting(c.page(self.page), c.scale * c.devicePixelRatioF(), c._share())
                bare = render.image(pdf[self.page], fine)
            finally:
                pdf.close()
        except Exception:
            return              # it still moves, as an outline
        image = with_it.toImage().convertToFormat(QImage.Format.Format_RGB888)
        h, w = bare.shape[:2]
        if (image.width(), image.height()) != (w, h):
            return
        full = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine())[
            :, :3 * w].reshape(h, w, 3)
        ratio, o = fine / c.scale, c.origin(self.page)
        x0, y0 = (max(0, int((v - b) * ratio)) for v, b in ((place.left(), o.x()), (place.top(), o.y())))
        x1, y1 = (min(m, int((v - b) * ratio) + 1) for v, b, m in (
            (place.right(), o.x(), w), (place.bottom(), o.y(), h)))
        if x1 <= x0 or y1 <= y0:
            return
        part = full[y0:y1, x0:x1]
        shown = np.dstack((part, 255 * (part != bare[y0:y1, x0:x1]).any(2).astype(np.uint8)))
        shown = np.ascontiguousarray(shown)
        cut = QPixmap.fromImage(QImage(shown.data, x1 - x0, y1 - y0, 4 * (x1 - x0),
                                       QImage.Format.Format_RGBA8888).copy())
        base = QPixmap.fromImage(QImage(bare.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy())
        cut.setDevicePixelRatio(ratio)
        base.setDevicePixelRatio(ratio)
        self.sprite = c.scale, base, cut, QRectF(x0 / ratio, y0 / ratio, (x1 - x0) / ratio,
                                                 (y1 - y0) / ratio), self.area()

    def args(self) -> tuple[list, list]:
        """(keys of the things, places of the text) as the document takes them."""
        return [t.key for t in self.things if t.key], [t.text for t in self.things if t.text]

    def paint_page(self, p: QPainter, page: int, o: QPointF) -> bool:
        """Draw the page with the things on their way. Returns whether that was needed."""
        if not self.sprite or page != self.page or self.sprite[0] != self.canvas.scale:
            return False
        _, base, cut, at, was = self.sprite
        p.drawPixmap(o, base)
        if self.shape is not None and was.width() > 0 and was.height() > 0:
            fx, fy = self.shape.width() / was.width(), self.shape.height() / was.height()
            left, top = at.x() + o.x() - was.x(), at.y() + o.y() - was.y()
            place = QRectF(self.shape.x() + left * fx, self.shape.y() + top * fy,
                           at.width() * fx, at.height() * fy)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(place, cut, QRectF(cut.rect()))
        else:
            p.drawPixmap(o + at.topLeft() + self.by, cut)
        return True

    def paint(self, p: QPainter, pages: set):
        """Draw outlines, handles and guides over the pages."""
        accent = QColor(theme.LIGHT["accent"])
        soft = QColor(accent)
        soft.setAlpha(22)
        if self.hover and self.hover[0] in pages and not self.dragging:
            page, t = self.hover
            if not any(t.same(o) for o in self.things) or page != self.page:
                p.setPen(QPen(accent, 1))
                p.setBrush(Qt.BrushStyle.NoBrush if t.kind == "box" else soft)
                p.drawRect(self.rect(t.box, page).adjusted(-2.5, -2.5, 2.5, 2.5))
        if self.band and self.begun and self.band[0] in pages:
            page, a, b = self.band
            p.setPen(QPen(accent, 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            boxes = [t.box for t in self.caught]
            for box in boxes if len(boxes) <= MOST_FRAMES else [around(boxes)]:
                p.drawRect(self.rect(box, page).adjusted(-1.5, -1.5, 1.5, 1.5))
            p.setBrush(soft)
            o, s = self.canvas.origin(page), self.canvas.scale
            p.drawRect(QRectF(o + a * s, o + b * s).normalized())
        if not self.things or self.page not in pages:
            return
        halo = QPen(QColor(255, 255, 255, 190), 3.5)
        p.setBrush(Qt.BrushStyle.NoBrush)
        boxes = [self.area()] if self.shape is not None or len(self.things) > MOST_FRAMES else [
            self.rect(t.box).translated(self.by) for t in self.things]
        for r in boxes:
            r = r.adjusted(-2, -2, 2, 2)
            for pen in (halo, QPen(accent, 1.5)):      # seen on dark pictures too
                p.setPen(pen)
                p.drawRect(r)
        if len(self.things) == 1 and not self.text and not (self.dragging and not self.grip):
            p.setPen(QPen(accent, 1.5))
            p.setBrush(QColor(theme.PAPER))
            for q in self._grips().values():
                if self.things[0].kind == "line":
                    p.drawEllipse(q, GRIP + 0.5, GRIP + 0.5)
                else:
                    p.drawRect(QRectF(q.x() - GRIP + 0.5, q.y() - GRIP + 0.5, 2 * GRIP - 1,
                                      2 * GRIP - 1))
        if self.dragging:
            c, pen = self.canvas, QPen(QColor(theme.GUIDE), 1)
            o, s = c.origin(self.page), c.scale
            p.setPen(pen)
            for k, v, a, b in self.guides:
                if k == 0:
                    p.drawLine(QPointF(o.x() + v * s, o.y() + a * s), QPointF(o.x() + v * s, o.y() + b * s))
                else:
                    p.drawLine(QPointF(o.x() + a * s, o.y() + v * s), QPointF(o.x() + b * s, o.y() + v * s))


def _hollow(item) -> bool:
    """Whether a box is only drawn as a frame, so that a click inside is not meant for it."""
    first = item.pieces[0]
    return item.kind == "box" and first.style[:1] in ((b"S",), (b"s",))
