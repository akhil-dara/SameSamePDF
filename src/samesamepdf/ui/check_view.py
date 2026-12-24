"""Shows what differs between the opened file and the file that will be saved."""
from __future__ import annotations

import re
import unicodedata
from html import escape
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QMenu,
    QProgressBar,
    QSizePolicy,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import dates, details, render, report, verify
from .. import metadata as M
from ..diffing import MOST, Matcher
from ..document import ReadOnly, write_file
from ..rawpdf import DamagedPdf
from . import theme
from .canvas import to_pixmap
from .metadata_view import field_name, group_item, tree
from .widgets import (
    HTML,
    Message,
    Rich,
    button,
    label,
    marked,
    opens,
    reason,
    row,
    shorten,
    some,
    tip,
)

ROLE = Qt.ItemDataRole.UserRole


class Compare(QWidget):
    """The same page before and after: the whole of it, or a closer look at one line."""

    def __init__(self):
        super().__init__()
        self.old = self.new = self.focus_box = None
        self.page, self.boxes, self.cache = 0, {}, {}
        self.lines, self.around = [], None      # the changed lines of this page
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(QSize(260, 240))
        self.setAccessibleName("Page before and after")

    def show_files(self, old: bytes, new: bytes, boxes):
        for v in (self.old, self.new):
            if v:
                v.close()
        self.old, self.new, self.boxes = render.open_pdf(old), render.open_pdf(new), boxes
        self.set_page(0)

    def set_page(self, i, box=None):
        self.page, self.focus_box, self.cache = i, box, {}
        self.lines = _merged(self.boxes.get(i, []))
        self.around = box and _together(box, self.lines)
        self.update()

    def resizeEvent(self, _):
        self.cache = {}

    def _picture(self, k, page, s):
        if k not in self.cache:
            self.cache[k] = to_pixmap(page, s, self.devicePixelRatioF())
        return self.cache[k]

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.c["canvas"]))
        if not self.old:
            return
        pages = [f[self.page] if self.page < len(f) else None for f in (self.old, self.new)]
        for k, (page, name) in enumerate(zip(pages, ("Before", "After"))):
            if self.focus_box and page:
                self._closer(p, k, page, name)
            else:
                self._whole(p, k, page, name)

    def _title(self, p, area, name):
        p.setPen(QColor(theme.c["text"]))
        p.drawText(area, Qt.AlignmentFlag.AlignCenter, name)

    def _outline(self, p, k, page, s, x, y):
        p.setPen(QPen(QColor(theme.LIGHT["accent"]), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if ("frames", k) not in self.cache:
            self.cache["frames", k] = _frames([[v / 8 * s for v in render.to_device(page, box, 8)]
                                               for box in self.lines])
        p.drawPath(self.cache["frames", k].translated(x, y))

    def _whole(self, p, k, page, name):
        half = self.width() / 2
        if page is None:
            self._title(p, QRectF(half * k, 0, half, self.height()), f"{name}: no such page")
            return
        w, h = page.get_size()
        s = min((half - 28) / w, (self.height() - 56) / h) if w > 0 and h > 0 else 0
        if s <= 0:
            return
        x, y = half * k + (half - w * s) / 2, 36 + (self.height() - 48 - h * s) / 2
        self._title(p, QRectF(half * k, y - 28, half, 22), name)
        p.drawPixmap(round(x), round(y), self._picture(k, page, s))
        self._outline(p, k, page, s, round(x), round(y))

    def _closer(self, p, k, page, name):
        """The surroundings of one line, before above after, large enough to read."""
        a, b, c, d = (v / 8 for v in render.to_device(page, self.focus_box, 8))
        a, _, c, _ = (v / 8 for v in render.to_device(page, self.around, 8))
        wide, half = self.width() - 32, self.height() / 2
        s = max(0.4, min(3.0, wide / max(c - a + 24, 160)))
        area = QRectF(16, half * k + 34, wide, half - 46)
        self._title(p, QRectF(0, half * k + 8, self.width(), 22), name)
        pw, ph = (v * s for v in page.get_size())
        x = area.left() - min(max(0, (a + c) / 2 * s - area.width() / 2), max(0, pw - area.width()))
        y = area.top() - min(max(0, (b + d) / 2 * s - area.height() / 2),
                             max(0, ph - area.height()))
        p.save()
        p.setClipRect(area)
        p.fillRect(area, QColor(theme.PAPER))
        p.drawPixmap(round(x), round(y), self._picture(k, page, s))
        self._outline(p, k, page, s, round(x), round(y))
        # The page goes on above and below, so its lines fade out instead of being cut through.
        for edge, inner, more in ((area.top(), area.top() + 14, y < area.top() - 1),
                                  (area.bottom(), area.bottom() - 14,
                                   y + ph > area.bottom() + 1)):
            if more:
                fade = QLinearGradient(0, edge, 0, inner)
                fade.setColorAt(0, QColor(theme.PAPER))
                fade.setColorAt(1, QColor(255, 255, 255, 0))
                p.fillRect(QRectF(area.left(), min(edge, inner), area.width(), 14), fade)
        p.restore()


class _Difference(QTreeWidgetItem):
    """One row. There can be thousands, so each works out its text when it is looked at."""

    def __init__(self, group, view, where, before, after, target, note, what=""):
        self.view, self.texts, self.note, self.html = view, (where, before, after), note, {}
        self.what = what            # was done to something that is no text
        super().__init__(group)
        self.setData(0, ROLE, target)
        self.setTextAlignment(0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

    def data(self, column, role):
        if role == HTML:
            return self._html(column) if column else None
        if role == Qt.ItemDataRole.DisplayRole:
            return (self.texts[column] or "").strip()
        if role == Qt.ItemDataRole.ToolTipRole:
            t = self.texts[column]
            return "Not in the file" if t is None else tip(t or self.what if column else t)
        return super().data(column, role)

    def _html(self, column) -> str:
        """Both texts apart in a wide window, or together in the first of the two columns."""
        side = ("before", "after")[column - 1] if self.view.wide else ""
        if self.what:
            about = f'<br><span class="muted">{escape(shorten(self.texts[2], 200))}</span>' \
                if self.texts[2] else ""
            return "" if side == "before" else escape(self.what) + about
        key = side, theme.c["ok"]
        if key not in self.html:
            note = f'<br><span class="muted">{self.note}</span>' if self.note else ""
            self.html[key] = marked(*self.texts[1:], *filter(None, [side])) + \
                (note if side != "before" else "")
        return self.html[key]


class CheckView(QWidget):
    def __init__(self):
        super().__init__(objectName="page")
        self.doc = self.steps = self.result = None
        self.other = None           # (name, bytes) of another PDF to compare with
        self.mode, self.touch, self.seen, self.after = "same", False, None, b""
        v = QVBoxLayout(self)
        v.setContentsMargins(28, 22, 28, 18)
        v.setSpacing(12)
        self.title = label("What changed", "title")
        self.with_btn = button("Compare with", icon="pages")
        menu = QMenu(self.with_btn)
        self.first = menu.addAction("The file as it was opened", lambda: self.compare_with(None))
        menu.addAction("Another PDF…", self.choose_other)
        opens(self.with_btn, menu)
        self.report_btn = button("Save report…", icon="template", slot=self.save_report,
                                 tip="A page listing every difference, to keep or send")
        v.addLayout(row(self.title, None, self.with_btn, self.report_btn))
        self.summary = Message()
        v.addWidget(self.summary)
        self.bar = QProgressBar(textVisible=False)
        self.bar.setFixedHeight(6)
        v.addWidget(self.bar)
        self.wide = None            # whether before and after have a column each
        self.facts = QGridLayout()
        self.facts.setHorizontalSpacing(20)
        self.facts.setVerticalSpacing(5)
        self.facts.setColumnStretch(1, 1)
        self.values, self.names = [], []
        for i, (name, about) in enumerate((
                ("Look of the pages", "Every page is drawn from both files and compared dot by dot"),
                ("Text in reading order", "What search, copying, screen readers and other "
                                          "programs read"),
                ("Parts of the file", "A PDF is made of numbered parts: pages, fonts, pictures"),
                ("Structure", "The order of those parts and the names of their fields"),
                ("Earlier versions inside", "A PDF can keep what it looked like before a change"))
                ):
            head, val = label(name, "muted"), label("", None, True)
            for w in (head, val):
                w.setToolTip(about)
            self.facts.addWidget(head, i, 0, Qt.AlignmentFlag.AlignTop)
            self.facts.addWidget(val, i, 1)
            self.names.append(name)
            self.values.append(val)
        self.inside = [self.facts.itemAtPosition(i, k).widget() for i in (2, 3) for k in (0, 1)]
        self.earlier = [self.facts.itemAtPosition(4, k).widget() for k in (0, 1)]

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(12)
        lv.addLayout(self.facts)
        self.changes = tree(["Where", "Before", "After"], (1, 2), rows=True)
        self.changes.setUniformRowHeights(False)
        self.changes.setItemDelegate(Rich(self.changes))
        self.changes.setAccessibleName("Differences")
        self.changes.currentItemChanged.connect(self._goto)
        self.changes.header().sectionResized.connect(
            lambda *_: self.changes.scheduleDelayedItemsLayout())
        lv.addWidget(self.changes, 1)
        self.compare = Compare()
        self.page_label = label("")
        right = QVBoxLayout()
        right.addWidget(self.compare, 1)
        self.prev = button("Previous", slot=lambda: self._step(-1))
        self.next = button("Next", slot=lambda: self._step(1))
        self.whole = button("Whole page", "seg", slot=lambda: self._show_page(self.compare.page))
        right.addLayout(row(self.whole, None, self.prev, self.page_label, self.next, spacing=10))
        body = QHBoxLayout()
        body.setSpacing(20)
        body.addWidget(left, 1)
        body.addLayout(right, 1)
        self.body = QWidget()
        self.body.setLayout(body)
        body.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.body, 1)
        v.addStretch(0)
        self.timer = QTimer(self, interval=0, timeout=self._advance)

    def resizeEvent(self, e):
        """Two narrow columns are hard to read, so a small window shows both texts in one."""
        super().resizeEvent(e)
        if self.wide != (self.width() > 1080):
            self.wide = self.width() > 1080
            self.changes.setColumnHidden(2, not self.wide)
            self.changes.headerItem().setText(1, "Before" if self.wide else "Change")
            self.changes.scheduleDelayedItemsLayout()
            self.changes.viewport().update()

    def set_document(self, doc):
        self.timer.stop()
        self.doc, self.seen, self.steps, self.other = doc, None, None, None

    # -- comparing

    def choose_other(self):
        path, _ = QFileDialog.getOpenFileName(self, "Compare with", str(self.doc.path.parent),
                                              "PDF files (*.pdf)")
        if path:
            try:
                self.compare_with((Path(path).name, Path(path).read_bytes()))
            except OSError as exc:
                self.summary.say(f"{Path(path).name} could not be opened. {reason(exc)}", "error")

    def compare_with(self, other):
        self.other = other
        self.run(True)

    def run(self, force=False):
        """Compare page by page between UI events, so the window stays responsive."""
        key = (*(id(x) for x in (self.doc and self.doc.state, self.doc and self.doc.saved_as,
                                 self.other)), self.mode, self.touch)
        if not self.doc or (self.seen == key and not force):
            return
        self.timer.stop()
        self.seen, self.result = key, None
        self.changes.clear()
        changed = bool(self.doc.state.changes) or bool(self.other)
        self.title.setText(f"Compared with {self.other[0]}" if self.other else "What changed")
        self.first.setEnabled(bool(self.other))
        self.body.setVisible(changed)
        self.bar.setVisible(changed)
        self.report_btn.setEnabled(False)
        for w in self.inside:       # two separate files share no numbering to compare
            w.setVisible(not self.other)
        for w in self.earlier:      # comes up if there are some
            w.hide()
        if not changed:
            self.summary.say("No changes yet. Edit some text or metadata and this page will show "
                             "exactly what is different from the file you opened.")
            return
        for w in self.values:
            w.setText("Checking…")
        self.summary.say("Comparing every page…")
        base = self.other[1] if self.other else self.doc.base
        touched = {} if self.other else self.doc.state.touched
        try:
            self.after = self.doc.result(self.mode, self.touch)
            self.compare.show_files(base, self.after, touched)
            self.steps = verify.compare_steps(
                base, self.after, touched, own=not self.other, apart=True,
                shared=frozenset() if self.other else self.doc.shared_changes())
        except Exception as exc:
            self._failed(exc)
            return
        self._show_page(min(touched, default=0))
        self.timer.start()

    def _failed(self, exc):
        self.timer.stop()
        known = isinstance(exc, (ReadOnly, DamagedPdf))
        self.summary.say(str(exc) if known else "These two files could not be compared. One of them "
                         "may be damaged or protected with a password.", "error")
        self.body.hide()
        self.bar.hide()

    def _advance(self):
        try:
            step = next(self.steps, None)
        except Exception as exc:
            self._failed(exc)
            return
        if isinstance(step, tuple):
            self.bar.setRange(0, step[1])
            self.bar.setValue(step[0])
            return
        self.timer.stop()
        self.bar.hide()
        if step is not None:
            self._show(step)

    # -- the result

    def _metadata(self) -> tuple[list, str]:
        """([(field, before, after, note)], what could not be compared).

        Read from the two files and not from the edits.
        """
        try:
            old, new = (M.read_pdf(b) for b in (self.other[1] if self.other else self.doc.base,
                                                self.after))
        except Exception:
            return [], "The metadata could not be read, so it was not compared."
        unread = ""
        if (old.problem or new.problem) and old.xmp_raw != new.xmp_raw:
            unread = "The XMP metadata is different, but it is not readable enough to say how."
        out = []
        for name, before, after, place in M.differences(old, new):
            own = name in ("Modified", "xmp:MetadataDate") and not self.doc.state.dates_set \
                and not self.other
            where = {"info": "Only in document information", "xmp": "Only in XMP"}.get(place)
            out.append((field_name(name), *(v and dates.show(v) for v in (before, after)),
                        ". ".join(filter(None, (where, "Set by saving" if own else "")))))
        return out, unread

    def _show(self, r):
        self.result, texts, (facts, unread) = r, r.text_changes, self._metadata()
        self.fields, self.problems = facts, [*r.problems, *([unread] if unread else [])]
        self.fields_known = not unread
        looks = [p.page + 1 for p in r.pages if p.outside]
        count = self.doc.page_count
        n, add = len(r.objects_changed), len(r.objects_added)
        appended = self.mode == "append" and not self.other
        older = details.earlier_versions(self.after)
        for w in self.earlier:
            w.setVisible(older > 0 and not self.other)
        data = ["Not compared, because the number of pages differs"] * 2 if not r.compared else [
            f"{count} page{'s' * (count != 1)} checked, nothing differs"
            + ("" if self.other else " outside your edits") if not looks else
            f"Different on page {some(looks)}" + ("" if self.other else ", outside your edits"),
            f"{len(texts)} line{'s' * (len(texts) != 1)} changed, everything else reads the same"
            if texts else "Reads exactly the same"]
        data += [
            f"{n} of {r.objects_total} changed, {add or 'none'} added",
            "Changes added at the end, original bytes untouched" if appended
            else "Same as the original" if r.same_order and r.same_keys
            else "Field added or removed" if r.same_order else "Order changed",
            f"{older}{', with the one you opened' if appended else ''}"]
        for w, t in zip(self.values, data):
            w.setText(t)
        groups = {}

        def add_row(group, where, before, after, target=None, note="", what=""):
            if group not in groups:
                groups[group] = group_item(self.changes, group)
            _Difference(groups[group], self, where, before, after, target, note, what)
        for page, before, after in texts:
            add_row("Text", f"Page {page + 1}", before, after, (page, before, after))
        for s in () if self.other else self.doc.steps:
            if s.kind == "style":
                add_row("Bold and italic", f"Page {s.page + 1}", s.before, s.after,
                        (s.page, s.before, s.after), s.label)
        self.moved = []             # what was done to things rather than to words
        for s in () if self.other else self.doc.steps:
            if s.kind == "object" and not _reads(s, {p for p, *_ in texts}):
                self.moved.append((s.page + 1, s.label, s.after))
                _, _, y1, x0, x1, y0 = s.place[-6:]
                add_row("Layout", f"Page {s.page + 1}", "", s.after, (s.page, (x0, y0, x1, y1)),
                        what=s.label)
        for name, before, after, note in facts:
            add_row("Metadata", name, before, after, note=note)
        self.report_btn.setEnabled(True)
        many = len(r.also) > 1
        also = f" Page{'s' * many} {some([p + 1 for p in r.also])} use{'s' * (not many)} the same " \
               "text, so it changed there too." if r.also else ""
        if self.other:
            same = not (texts or facts or looks or self.problems or r.unsure)
            fields = f"{len(facts)} metadata field{'s' * (len(facts) != 1)}"
            differ = f"{len(texts)} line{'s' * (len(texts) != 1)} of text and {fields} differ." \
                if r.compared else f"The pages were not compared. {fields[0].upper()}{fields[1:]} " \
                                   f"differ{'s' * (len(facts) == 1)}."
            self.summary.say("The two files look, read and describe themselves the same." if same else
                             shorten(" ".join((*self.problems[:3], differ, *r.unsure)), 600),
                             "ok" if same else "warn")
        elif self.problems:
            self.summary.say(shorten("The check found problems. " + " ".join(self.problems[:3]), 600),
                             "error")
        elif r.outside:
            self.summary.say(f"Something looks different outside your edits on page {some(looks)}. "
                             "Compare the pages before you save." + also, "warn")
        elif r.unsure:
            self.summary.say("Nothing but your edits was found to be different, but not everything "
                             "could be checked. " + " ".join(r.unsure) + also, "warn")
        else:
            where = " and ".join(filter(None, (texts and "lines", facts and "fields")))
            where = "changes" if self.moved or not where else where
            self.summary.say(f"Only what you edited is different: the {where} below." + also, "ok")
        first = next((g.child(0) for g in groups.values() if g.childCount()), None)
        if first and (texts or self.moved):
            self.changes.setCurrentItem(first)

    def _goto(self, it, _=None):
        target = it.data(0, ROLE) if it else None
        if target and len(target) == 2:
            self._show_page(*target)
        elif target:
            page, before, after = target
            boxes = _merged(self.compare.boxes.get(page, []))
            line = _line_of(self.doc.page_text(page).lines, before, after, boxes)
            self._show_page(page, line.bbox if line else (
                min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes)) if boxes else None)

    def _step(self, d):
        self._show_page(self.compare.page + d)

    def _show_page(self, i, box=None):
        n = self.doc.page_count
        i = max(0, min(n - 1, i))
        self.compare.set_page(i, box)
        self.whole.setEnabled(bool(box))
        self.page_label.setText(f"Page {i + 1} of {n}")
        for w in (self.prev, self.page_label, self.next):
            w.setVisible(n > 1)
        self.prev.setEnabled(i > 0)
        self.next.setEnabled(i < n - 1)

    def save_report(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save report", str(self.doc.path.with_name(self.doc.path.stem + " changes.html")),
            "Web page (*.html)")
        if path:
            self.write_report(path)

    def write_report(self, path):
        r = self.result
        html = report.page(
            (self.other[0], self.other[1]) if self.other else
            (f"{self.doc.path.name}, as opened", self.doc.base), (self.doc.path.name, self.after),
            self.summary.text(),
            [(n, w.text()) for n, w in zip(self.names, self.values) if not w.isHidden()],
            [(p + 1, a.strip(), b.strip()) for p, a, b in r.text_changes] if r.compared else None,
            [(name + (f" ({note[0].lower()}{note[1:]})" if note else ""),
              *("Not in the file" if v is None else v for v in (a, b)))
             for name, a, b, note in self.fields] if self.fields or self.fields_known else None,
            [*self.problems, *r.unsure], [] if self.other else r.objects_changed, self.moved)
        try:
            write_file(Path(path), html.encode())
        except OSError as exc:
            self.summary.say(f"The report was not saved. {reason(exc)}", "error")


def _reads(step, pages: set) -> bool:
    """Whether what was done to lines of text or rows is seen in the list of changed words."""
    how = getattr(step.again, "keywords", {})
    return step.page in pages and (how.get("what", "").endswith("_row") or how.get("what") in (
        "copy", "remove") and not how.get("args", {}).get("keys"))


def _plain(text: str) -> str:
    return re.sub(r"[\s\u00ad\ufffe]+", "", unicodedata.normalize("NFKC", text))


def _line_of(lines, before: str, after: str, boxes: list):
    """The line on the page that a row of the list is about, or None.

    The rows come from reading the file with another program. That can put two lines of the
    page into one row, so the edited line whose words are in the row is looked for.
    """
    old, new = _plain(before), _plain(after)
    if boxes:
        lines = [ln for ln in lines if any(
            ln.bbox[0] <= b[2] and b[0] <= ln.bbox[2]
            and min(ln.bbox[3], b[3]) - max(ln.bbox[1], b[1]) > 0.5 * (ln.bbox[3] - ln.bbox[1])
            for b in boxes)]
    best, spent = None, [0]
    for ln in lines:
        text = _plain(ln.text)
        if not text or not new:
            continue
        if text == new:
            return ln
        if text in new or new in text:
            shared = min(len(text), len(new))
        else:
            shared = sum(m.size for m in Matcher(text, new, spent=spent)
                         .get_matching_blocks() if m.size > 3)
            if spent[0] > MOST:     # it would take too long to look any closer
                break
        # Words that are the same before and after say less than the ones that came.
        score = shared + (len(text) if text in new and text not in old else 0)
        if shared > 0.5 * min(len(text), len(new)) and (best is None or score > best[0]):
            best = score, ln
    return best and best[1]


def _filled(polygon) -> float:
    """The area inside an outline."""
    points = [(p.x(), p.y()) for p in polygon]
    return abs(sum(a * d - b * c for (a, b), (c, d) in zip(points, points[1:] + points[:1]))) / 2


def _frames(boxes: list) -> QPainterPath:
    """Frames around boxes. Those of lines that nearly touch become one, clear of their text."""
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    for a, b, c, d in boxes:
        path.addRect(QRectF(a - 3, b - 3, c - a + 6, d - b + 6).normalized())
    # Where rows have moved, their areas lie across each other. Only the outer edge says something.
    around, areas = QPainterPath(), []
    for polygon in sorted(path.simplified().toSubpathPolygons(), reverse=True,
                          key=lambda p: p.boundingRect().width() * p.boundingRect().height()):
        whole = polygon.boundingRect()
        if not any(o.contains(whole.center()) for o in areas):
            areas.append(QPainterPath())
            if _filled(polygon) > 0.75 * whole.width() * whole.height():
                areas[-1].addRect(whole)        # small notches would only distract
            else:
                areas[-1].addPolygon(polygon)
            around.addPath(areas[-1])
    return around


def _together(box: tuple, boxes: list) -> tuple:
    """A line's box, extended to the changed lines right above and below it."""
    near, most = box, 0.5 * (box[3] - box[1])
    for order in (sorted(boxes, key=lambda b: -b[3]), sorted(boxes, key=lambda b: b[1])):
        for b in order:             # first those further and further down, then those up
            if max(b[1] - near[3], near[1] - b[3]) < most and b[0] <= near[2] and near[0] <= b[2]:
                near = (min(near[0], b[0]), min(near[1], b[1]),
                        max(near[2], b[2]), max(near[3], b[3]))
    return near


def _merged(boxes: list) -> list:
    """One box per line of text, where the line before and the line after overlap."""
    out = []
    for b in boxes:
        for i, a in enumerate(out):
            shared = min(a[3], b[3]) - max(a[1], b[1])
            if shared > 0.6 * min(a[3] - a[1], b[3] - b[1]) and a[0] <= b[2] and b[0] <= a[2]:
                out[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                break
        else:
            out.append(tuple(b))
    return out
