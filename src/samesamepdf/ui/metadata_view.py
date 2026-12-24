"""Metadata studio: edit both stores, import from another PDF, templates, removal."""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QLocale, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHeaderView,
    QLineEdit,
    QMenu,
    QMessageBox,
    QStackedWidget,
    QStyledItemDelegate,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import dates
from .. import metadata as M
from ..document import ReadOnly, write_file
from ..rawpdf import DamagedPdf
from . import theme
from .preferences import Preferences
from .widgets import (
    Message,
    button,
    keep_room,
    label,
    may_change,
    only_here,
    opens,
    reason,
    restyle,
    row,
    shorten,
    tip,
    tool,
)

ERRORS = (M.MetadataError, ReadOnly, DamagedPdf, OSError)
ROLE = Qt.ItemDataRole.UserRole
LONG = ROLE + 5
NOTE = ROLE + 6         # what to say after a value that is not part of it
OFFERS = ROLE + 7       # the values to choose from
EXAMPLE = ROLE + 8      # what an empty cell asks for while it is typed in
PDFS = "PDF files (*.pdf)"
FOUND = "Read from the file, view only"      # the section on what follows from its contents
ABSENT = "Not in the file"
OFFERED = {"PDF version": M.VERSIONS, "Tagged": ("Yes", "No")}
HINTS = {
    "PDF version": "The version that the file states. Changing it does not convert the file.",
    "Text language": "Screen readers use this to pronounce the text. Write a code, such as en-IN.",
    "Tagged": "Whether the file states that it is tagged for screen readers. Changing this neither "
              "adds nor removes tags."}
MOST_ROWS = 2000        # fields listed; a real document has a few dozen
LONGEST = 20_000        # characters of a value that can be typed over in its cell
NAMES = {   # XMP names in plain words; the name itself is in the tooltip
    "dc:subject": "Keywords (list)", "dc:rights": "Copyright", "dc:language": "Language",
    "dc:publisher": "Publisher", "dc:contributor": "Contributors", "dc:date": "Date",
    "dc:format": "File format", "dc:type": "Kind of document", "dc:identifier": "Identifier",
    "dc:source": "Source", "xmp:MetadataDate": "Metadata changed", "xmp:Rating": "Rating",
    "xmp:Label": "Label", "xmp:Nickname": "Short name", "xmpMM:DocumentID": "Document ID",
    "xmpMM:InstanceID": "Version ID", "xmpMM:OriginalDocumentID": "Original document ID",
    "xmpMM:History": "Editing history", "xmpMM:DerivedFrom": "Made from",
    "xmpMM:RenditionClass": "Rendition", "xmpMM:VersionID": "Version number",
    "xmpRights:Marked": "Copyrighted", "xmpRights:WebStatement": "Copyright web page",
    "xmpRights:UsageTerms": "Terms of use", "pdfaid:part": "PDF/A part",
    "pdfaid:conformance": "PDF/A level", "pdfuaid:part": "PDF/UA part",
    "xmpTPg:NPages": "Number of pages", "pdf:PDFVersion": "PDF version in XMP",
    "photoshop:ColorMode": "Colour mode"}


def field_name(name: str) -> str:
    if name.startswith("pdfx:"):    # Adobe's copy of a custom field, with its name spelled in code
        return re.sub("\u2182([0-9A-Fa-f]{4})", lambda m: chr(int(m[1], 16)), name[5:])
    return NAMES.get(name, name)


def _language(code: str) -> str:
    """The name of a language code in plain words, if it is a known one."""
    known = QLocale(code.replace("-", "_"))
    return "" if known.language() == QLocale.Language.C else \
        QLocale.languageToString(known.language())


def _is_date(r) -> bool:
    return r.info_key in M.DATES or r.xmp_name == "xmp:MetadataDate"


def _saving_sets(r) -> bool:
    return r.info_key == "ModDate" or r.xmp_name == "xmp:MetadataDate"


def _day_first() -> bool:
    """Whether this computer writes the day before the month."""
    order = QLocale.system().dateFormat(QLocale.FormatType.ShortFormat)
    return "d" in order.partition("M")[0]


def _cell(text: str) -> str:
    """Text for a table. A spreadsheet would run one that starts like this as a formula."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _why(exc) -> str:
    return reason(exc) if isinstance(exc, OSError) else str(exc)


class Delegate(QStyledItemDelegate):
    """Says why a cell shows no value, without making that part of the value."""

    def __init__(self, parent, columns):
        super().__init__(parent)
        self.columns = columns

    def initStyleOption(self, opt, index):
        super().initStyleOption(opt, index)
        if index.parent().isValid() and index.column() in self.columns and not opt.text:
            opt.text = index.data(ROLE + 1) or ABSENT
            opt.palette.setColor(QPalette.ColorRole.Text, QColor(theme.c["muted"]))
        elif note := index.data(NOTE):
            opt.text += f"  ({note})"
        opt.text = opt.text.replace("\n", " ")

    def createEditor(self, parent, opt, index):
        if index.column() == 0 and not index.data(ROLE + 2):
            return None                 # only custom fields have a name that can be changed
        if index.data(LONG):
            return None                 # what the cell shows is not the whole value
        if offered := index.data(OFFERS):
            return self._list(parent, offered, index.data())
        ed = super().createEditor(parent, opt, index)
        if isinstance(ed, QLineEdit) and index.column():
            ed.setPlaceholderText(index.data(EXAMPLE) or "Leave empty to store a blank value")
        return ed

    def _list(self, parent, offered, now):
        """A choice for values that only make sense as one of a few."""
        ed = QComboBox(parent)
        ed.addItems([*offered, *([now] if now not in offered else [])])
        ed.setItemDelegate(QStyledItemDelegate(ed))     # the plain one takes no style
        ed.setMaxVisibleItems(len(offered) + 1)
        ed.activated.connect(lambda: (self.commitData.emit(ed), self.closeEditor.emit(ed)))
        QTimer.singleShot(0, ed, ed.showPopup)
        return ed

    def setEditorData(self, ed, index):
        if isinstance(ed, QComboBox):
            ed.setCurrentText(index.data())
        else:
            super().setEditorData(ed, index)

    def setModelData(self, ed, model, index):
        if isinstance(ed, QComboBox):
            model.setData(index, ed.currentText())
        else:
            super().setModelData(ed, model, index)

    def updateEditorGeometry(self, ed, opt, index):
        ed.setGeometry(opt.rect)        # the whole cell, so the text has room


class Tree(QTreeWidget):
    """A table in sections. The arrow keys go from row to row and pass over the headings."""

    def moveCursor(self, action, modifiers):
        at = super().moveCursor(action, modifiers)
        way = QAbstractItemView.CursorAction
        up = action in (way.MoveUp, way.MovePageUp, way.MovePrevious)
        while at.isValid() and not at.flags() & Qt.ItemFlag.ItemIsSelectable:
            at = self.indexAbove(at) if up else self.indexBelow(at)
        return at if at.isValid() else self.currentIndex()

    def drawRow(self, painter, opt, index):
        super().drawRow(painter, opt, index)
        if self.property("rows") and self.hasFocus() and index == self.currentIndex().siblingAtColumn(0):
            painter.save()
            painter.setPen(QPen(QColor(theme.c["accent"]), 2))
            painter.drawRect(opt.rect.adjusted(1, 1, -1, -2))
            painter.restore()


def tree(headers, stretch, rows=False) -> QTreeWidget:
    """rows: a row is one thing, which the keyboard goes to as a whole, and not cell by cell."""
    t = Tree()
    t.setProperty("rows", rows)
    t.setHeaderLabels(headers)
    t.setRootIsDecorated(False)
    t.setIndentation(0)
    t.setUniformRowHeights(True)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    h = t.header()
    h.setStretchLastSection(False)
    h.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    for i in range(len(headers)):
        h.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch if i in stretch
                               else QHeaderView.ResizeMode.ResizeToContents)
    h.setMinimumSectionSize(48)
    return t


def group_item(t: QTreeWidget, name: str) -> QTreeWidgetItem:
    g = QTreeWidgetItem(t, [name])
    g.setFirstColumnSpanned(True)
    g.setFlags(Qt.ItemFlag.ItemIsEnabled)
    f = t.font()
    f.setBold(True)
    g.setFont(0, f)
    g.setBackground(0, QColor(theme.c["window"]))
    g.setToolTip(0, M.GROUP_NOTES.get(name, ""))
    g.setExpanded(True)
    return g


class MetadataView(QStackedWidget):
    changed = Signal()
    status = Signal(str, str)

    def __init__(self, settings=None, prefs=None):
        super().__init__(objectName="page")
        self.settings, self.prefs = settings, prefs or Preferences()
        self.doc, self.filling, self.touch = None, False, False
        self.want_xmp = False           # show that column although the file has none
        self.addWidget(self._fields_page())
        self.addWidget(self._import_page())

    # -- the fields

    def _fields_page(self):
        w = QWidget(objectName="page")
        v = QVBoxLayout(w)
        v.setContentsMargins(28, 22, 28, 22)
        v.setSpacing(12)
        self.import_btn = button("Import from another PDF…", "primary", "import",
                                 slot=self.choose_source)
        self.add_btn = button("Add field…", icon="plus", slot=self.add_field)
        self.scrub_btn = tool("more", "More", "More")
        self.scrub_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.scrub_btn)
        self.template_menu = menu.addMenu("Templates")
        self.template_menu.aboutToShow.connect(self._fill_templates)
        menu.addAction("Export the metadata…", self.export)
        self.scrub_action = menu.addAction("Save a copy without any metadata…", self.scrub)
        self.xmp_action = menu.addAction("Show the XMP column")
        self.xmp_action.setCheckable(True)
        self.xmp_action.setToolTip("To add XMP to a file that has none")
        self.xmp_action.toggled.connect(self._show_xmp)
        self.scrub_btn.setMenu(menu)
        v.addLayout(row(label("Metadata", "title"), None, self.import_btn, self.add_btn, self.scrub_btn))
        self.about = label("", "muted", True)
        v.addWidget(self.about)
        self.table = tree(["Field", "Document information", "XMP", ""], (1, 2))
        self.table.setAccessibleName("Metadata fields")
        for column, about in ((1, "The older of the two places in which a PDF keeps these facts"),
                              (2, "The newer of the two places in which a PDF keeps these facts")):
            self.table.headerItem().setToolTip(column, about)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.table.setItemDelegate(Delegate(self.table, (1, 2)))
        self.table.itemChanged.connect(self._edited)
        self.table.currentItemChanged.connect(lambda *_: self._chosen_row())
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(
            lambda p: self.row_menu(self.table.itemAt(p), self.table.viewport().mapToGlobal(p)))
        v.addWidget(self.table, 1)
        self.table.installEventFilter(self)
        self.message = Message()        # below the table, so its rows never move under the mouse
        v.addWidget(self.message)
        only_here("Del", self.table, self.remove_field)
        self.both = QCheckBox("Change both places together")
        self.both.setChecked(True)
        self.both.setToolTip("Changes a field in each place that has it already. Turn off to edit "
                             "each place on its own.")
        self.match_btn = button("Make both match", icon="link")
        self.match_menu = QMenu(self.match_btn)
        self.match_menu.aboutToShow.connect(self._fill_match)
        opens(self.match_btn, self.match_menu)
        self.remove_btn = button("Remove field", icon="trash", tip="Delete", slot=self.remove_field)
        for b in (self.both, self.match_btn, self.remove_btn):      # only shown when it can do something
            keep_room(b)
        v.addLayout(row(self.both, None, self.match_btn, self.remove_btn))
        return w

    def _show_xmp(self, on):
        self.want_xmp = on
        self.reload()

    def set_document(self, doc):
        self.doc, self.want_xmp = doc, False
        self.both.setChecked(True)
        self.setCurrentIndex(0)
        self.reload()

    def reload(self):
        if not self.doc:
            return
        keep = self.table.currentItem().data(0, ROLE) if self.table.currentItem() else None
        column = self.table.currentColumn()
        # Clearing the table takes the cell that is being typed in away, and with it the focus.
        focus = QApplication.focusWidget()
        typing = focus is not None and (focus is self.table or self.table.isAncestorOf(focus))
        self.filling = True
        self.table.clear()
        meta = self.doc.metadata
        two = bool(meta.xmp or meta.problem)
        self.xmp_action.setVisible(not two and not self.doc.locked)
        self.xmp_action.blockSignals(True)
        self.xmp_action.setChecked(self.want_xmp)
        self.xmp_action.blockSignals(False)
        two = two or self.want_xmp
        self.table.setColumnHidden(2, not two)      # an empty column would tell nothing
        self.table.setHeaderLabels(["Field", "Document information" if two else "Value", "XMP", ""])
        self.both.setVisible(two)
        column = min(column, self._last())
        every = M.rows(meta, standard=False)        # what the file does not have is not listed
        self.rows = {r.key: r for r in every[:MOST_ROWS]}
        groups, conflicts, note = {}, 0, self._date_note()
        self.about.setText(self._explain(meta))
        for r in self.rows.values():
            if r.group not in ("Description", "Dates and software", M.FILE) and FOUND not in groups:
                groups[FOUND] = self._found_rows(keep, column)
            if r.group not in groups:
                groups[r.group] = group_item(self.table, r.group)
            it = QTreeWidgetItem(groups[r.group], [
                field_name(r.label), self._shown(r, r.info), self._shown(r, r.xmp), ""])
            it.setData(0, ROLE, r.key)
            it.setData(0, ROLE + 2, self._renames(r))
            it.setToolTip(0, tip("Stored as " + " and ".join(filter(None, (r.info_key, r.xmp_name)))
                                 if r.group != M.FILE else HINTS[r.label]))
            for col, v in ((1, r.info), (2, r.xmp)):
                it.setToolTip(col, tip(v or ""))
                it.setData(col, LONG, len(v or "") > LONGEST)
                usable = self._place(r, col)
                if v == "":
                    it.setData(col, ROLE + 1, "Empty")
                elif r.group == M.FILE and col == 2:
                    it.setData(col, ROLE + 1, " ")      # this has nothing to do with XMP
                elif not usable:
                    it.setData(col, ROLE + 1, "–")
                elif v is None and col == 2 and meta.problem:
                    it.setData(col, ROLE + 1, "Not readable")
                elif v and _saving_sets(r):
                    it.setData(col, NOTE, note)
            if not self.doc.locked:
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsEditable)
            if r.group == M.FILE:
                it.setData(1, OFFERS, OFFERED.get(r.label))
                if r.label == "Text language":
                    it.setData(1, EXAMPLE, "A code, such as en-IN")
                    it.setData(1, NOTE, _language(r.info or ""))
            if r.conflict:
                conflicts += 1
                it.setIcon(3, theme.icon("warn", "warn"))
                it.setText(3, "Differ")
                it.setToolTip(3, "The two places disagree")
            if r.key == keep:
                self.table.setCurrentItem(it, column)
        if FOUND not in groups:
            self._found_rows(keep, column)
        self.table.expandAll()
        if typing:
            self.table.setFocus()
        self.filling = False
        if meta.problem:
            self.message.say(meta.problem + " Document information can still be edited.", "warn")
        elif self.doc.locked:
            self.message.say(self.doc.locked, "warn")
        elif len(every) > MOST_ROWS:
            self.message.say(f"This file has {len(every):,} fields. The first {MOST_ROWS:,} are "
                             "listed here. Export writes all of them.", "warn")
        elif M.keywords_disagree(self.doc):
            self.message.say("The list of keywords says something else than Keywords. Some programs "
                             "read only the list.", "warn")
        else:
            self.message.say()
        self.match_btn.setVisible(bool(conflicts) and not self.doc.locked)
        for b in (self.import_btn, self.add_btn, self.scrub_action):
            b.setEnabled(not self.doc.locked)
        self._enable()
        if self.currentIndex() == 1:        # an undo, for example, while choosing what to import
            ticked = set(self._chosen())
            self._plan(*self.planned, lambda i: i.row.key in ticked)

    def _last(self) -> int:
        """The last column with values in it."""
        return 1 if self.table.isColumnHidden(2) else 2

    @staticmethod
    def _place(r, col) -> str | None:
        """Where a value in this column is stored, or nothing if it cannot be."""
        if r.group == M.FILE:
            return r.label if col == 1 else None
        return {1: r.info_key, 2: r.xmp_name}.get(col)

    def _found_rows(self, keep, column):
        """What follows from the contents of the file. Nothing says these, so nothing can be typed."""
        g = group_item(self.table, FOUND)
        g.setToolTip(0, "These are counted or measured, not stored, so they cannot be typed over")
        for name, value in self.doc.details(self.prefs.unit):
            it = QTreeWidgetItem(g, [name, shorten(value, LONGEST), "", ""])
            it.setData(0, ROLE, f"{FOUND}: {name}")
            it.setData(2, ROLE + 1, " ")
            it.setToolTip(1, tip(value))
            for col in (0, 1):
                it.setForeground(col, QColor(theme.c["muted"]))
            if it.data(0, ROLE) == keep:
                self.table.setCurrentItem(it, column)
        return g

    def _date_note(self) -> str:
        """What saving will do to the modified date, as long as it is not what the table shows."""
        d = self.doc
        if d.locked or not d.modified or d.state.dates_set:
            return ""
        if self.touch:
            return "set to now when you save"
        return f"stays {dates.show(M.modified(d.saved_meta))}, as saved" if d.stamped else ""

    def _explain(self, meta) -> str:
        out = []
        if not self.doc.locked:
            sets = self.touch and not self.doc.state.dates_set and any(
                _saving_sets(r) and (r.info or r.xmp) for r in M.rows(meta))
            out.append("Double-click a value to change it. " + (
                "Saving also sets the modified date to now." if sets else
                "Nothing else in the file changes."))
            if self.want_xmp and not meta.xmp:
                out.append("This file has no XMP. A value typed in that column adds it.")
            elif not meta.info and not meta.xmp and not meta.problem:
                out.append("This PDF has no title, dates or other metadata of its own.")
        return " ".join(out)

    @staticmethod
    def _renames(r) -> bool:
        return bool(r.info_key) and r.info_key not in M.PAIRS

    def _fill_match(self):
        """Offer the selected field first; the others change only when asked for."""
        m, r = self.match_menu, self._row()
        m.clear()
        if r and r.conflict:
            name = field_name(r.label)
            m.addAction(f"{name}: use the XMP value", lambda: self._do(M.sync, "xmp", r.key))
            m.addAction(f"{name}: use the document information value",
                        lambda: self._do(M.sync, "info", r.key))
            m.addSeparator()
        n = sum(x.conflict for x in self.rows.values())
        if n > 1 or not (r and r.conflict):
            every = f"All {n} fields that differ" if n > 1 else field_name(
                next(x.label for x in self.rows.values() if x.conflict))
            m.addAction(f"{every}: use the XMP value{'s' * (n > 1)}",
                        lambda: self._do(M.sync, "xmp"))
            m.addAction(f"{every}: use the document information value{'s' * (n > 1)}",
                        lambda: self._do(M.sync, "info"))

    def row_menu(self, it, at=None) -> QMenu:
        """What can be done with a field, where the mouse already is."""
        m = QMenu(self.table)
        r = self.rows.get(it.data(0, ROLE)) if it else None
        if not r:
            if it and it.parent():
                m.addAction("Copy value", lambda: QApplication.clipboard().setText(it.text(1)))
                if at:
                    m.exec(at)
            return m
        self.table.setCurrentItem(it)
        free = not self.doc.locked
        value = r.info if r.info is not None else r.xmp
        m.addAction("Copy value", lambda: QApplication.clipboard().setText(value or "")) \
            .setEnabled(bool(value))
        m.addSeparator()
        m.addAction("Change value", lambda: self._edit_value(it, r)).setEnabled(free)
        if self._renames(r):
            m.addAction("Rename field", lambda: self.table.editItem(it, 0)).setEnabled(free)
        m.addAction("Remove field", self.remove_field).setEnabled(self.remove_btn.isEnabled())
        if at:
            m.exec(at)
        return m

    def _edit_value(self, it, r):
        col = self.table.currentColumn()
        if col not in (1, 2) or not self._place(r, col):
            col = 1 if self._place(r, 1) and (r.info is not None or r.xmp is None) else 2
        if it.data(col, LONG):
            self.message.say(f"This value is {len((r.info if col == 1 else r.xmp) or ''):,} characters "
                             "long, too long to edit here. It can be imported, exported or removed.",
                             "warn")
            return
        self.table.editItem(it, col)

    @staticmethod
    def _shown(r, value) -> str:
        return dates.show(value or "") if _is_date(r) else shorten(value or "", LONGEST)

    def eventFilter(self, w, e):
        """Enter or F2 changes the selected value. Left and Right go to the other place."""
        if e.type() == QEvent.Type.KeyPress and self.table.currentItem() \
                and self.table.state() != self.table.State.EditingState:
            key, it, col = e.key(), self.table.currentItem(), self.table.currentColumn()
            if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                col += 1 if key == Qt.Key.Key_Right else -1
                self.table.setCurrentItem(it, min(max(col, 0), self._last()))
                return True
            if not self._row():
                return super().eventFilter(w, e)
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                    or key == Qt.Key.Key_F2 and (col or not self._renames(self._row())):
                self._edit_value(it, self._row())
                return True
        return super().eventFilter(w, e)

    def _row(self):
        it = self.table.currentItem()
        return self.rows.get(it.data(0, ROLE)) if it else None

    def _chosen_row(self):
        self._enable()
        r, it = self._row(), self.table.currentItem()
        if it and it.parent() and not r and not self.filling:
            self.status.emit("This is counted or measured from what is in the file, so it cannot be "
                             "typed over.", "hint")
        if r and r.group == M.FILE and not self.filling and not self.doc.locked:
            self.status.emit(HINTS[r.label], "hint")
        if r and _saving_sets(r) and self.touch \
                and (r.info or r.xmp) and not self.filling \
                and not (self.doc.locked or self.doc.state.dates_set):
            self.status.emit("Saving sets this date to now. A date that you type here stays, and "
                             "the Save menu can turn this off.", "hint")

    def _enable(self):
        r = self._row()
        self.remove_btn.setEnabled(bool(r) and not self.doc.locked
                                   and (r.info is not None or r.xmp is not None)
                                   and r.key != "File: PDF version")        # every file has one
        self.remove_btn.setVisible(self.remove_btn.isEnabled())

    def _do(self, fn, *args) -> bool:
        if not may_change(self, self.doc):
            self.reload()
            return False
        try:
            done = fn(self.doc, *args)
        except ERRORS as exc:
            self.reload()
            self.message.say(_why(exc), "error")
            return False
        self.reload()
        if done:
            self.changed.emit()
        return bool(done)

    def _edited(self, it, col):
        if self.filling:
            return
        r = self.rows.get(it.data(0, ROLE))
        if r and col == 0:
            if it.text(0).strip() == r.info_key or not self._do(M.rename_field, r.info_key,
                                                                it.text(0)):
                if it.text(0).strip() == r.info_key:
                    self.reload()
            return
        old = {1: r.info, 2: r.xmp}.get(col) if r else None
        text = it.text(col)
        usable = r and self._place(r, col)
        if not usable or text == self._shown(r, old) or (col == 2 and not r.editable_xmp):
            self.reload()
            if usable and col == 2 and not r.editable_xmp:
                self.message.say(f"{field_name(r.label)} is a structured value. It can be imported or removed, "
                                 "but not typed over.", "warn")
            return
        if text and (_is_date(r) or r.group == M.FILE):
            try:
                text = M.sensible(r.label, text) if r.group == M.FILE else dates.read(
                    text, M.date_before(self.doc.metadata, r, old), _day_first())
            except (dates.BadDate, M.MetadataError) as exc:
                typed, key = it.text(col), r.key
                self.reload()
                self.message.say(str(exc), "error")
                QTimer.singleShot(0, lambda: self._again(key, col, typed))
                return
        place = {1: "info", 2: "xmp"}[col]
        both = self.both.isChecked() and r.info_key and r.xmp_name
        self._do(M.set_field, r, text, "both" if both else place, "", place)

    def _again(self, key, col, typed):
        """Go on from what was typed, so a slip does not cost the whole entry."""
        for g in range(self.table.topLevelItemCount()):
            for k in range(self.table.topLevelItem(g).childCount()):
                it = self.table.topLevelItem(g).child(k)
                if it.data(0, ROLE) == key and self.isVisible():
                    self.table.setCurrentItem(it, col)
                    self.table.editItem(it, col)
                    ed = self.table.viewport().findChild(QLineEdit)
                    if ed:
                        ed.setText(typed)
                        ed.setProperty("bad", True)
                        restyle(ed)
                    return

    def remove_field(self):
        r = self._row()
        if r and self.remove_btn.isEnabled():
            name = field_name(r.label)
            if self._do(M.remove_field, r):
                self.message.say(f"Removed {name}. Undo (Ctrl+Z) puts it back.", "ok")

    def add_field(self):
        d = QDialog(self)
        d.setWindowTitle("Add field")
        v = QVBoxLayout(d)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(12)
        hint = label("Choose a usual field that this file does not have, or type a name of your own. "
                     "Plain names go into document information. Names with a prefix, such as "
                     "dc:rights, go into XMP.", "muted", True)
        hint.setMinimumWidth(380)
        v.addWidget(hint)
        form = QFormLayout()
        names, value = QComboBox(), QLineEdit()
        names.setEditable(True)
        names.addItems(M.missing(self.doc))
        names.setItemDelegate(QStyledItemDelegate(names))
        names.setMaxVisibleItems(12)
        names.setCurrentIndex(-1)
        name = names.lineEdit()
        name.setPlaceholderText("Title, Author, Department…")
        form.addRow("Name", names)
        form.addRow("Value", value)
        v.addLayout(form)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        ok = box.addButton("Add field", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setProperty("kind", "primary")
        ok.setEnabled(False)
        said = Message()
        v.addWidget(said)

        def look(_=None):
            r = M.named(self.doc, name.text())
            there = r is not None and (r.info is not None or r.xmp is not None)
            ok.setEnabled(bool(name.text().strip()) and not there)
            said.say(f"This file already has the field {field_name(r.label)}. Change its value in "
                     "the list." if there else "", "warn")

        def add():
            n, text = name.text().strip(), value.text()
            r = M.named(self.doc, n)
            try:
                if r and text and _is_date(r):
                    text = dates.read(text, M.date_before(self.doc.metadata, r), _day_first())
                if may_change(d, self.doc):
                    M.add_field(self.doc, n, text)
                    d.accept()
            except (dates.BadDate, *ERRORS) as exc:
                said.say(_why(exc), "error")
        name.textChanged.connect(look)
        box.accepted.connect(add)
        box.rejected.connect(d.reject)
        v.addWidget(box)
        if d.exec():
            r = M.named(self.doc, name.text())
            self.reload()
            for it in self.table.findItems("*", Qt.MatchFlag.MatchWildcard
                                           | Qt.MatchFlag.MatchRecursive):
                if r and it.data(0, ROLE) == r.key:
                    self.table.setCurrentItem(it)
            self.table.setFocus()
            self.changed.emit()

    # -- importing

    def _import_page(self):
        w = QWidget(objectName="page")
        v = QVBoxLayout(w)
        v.setContentsMargins(28, 22, 28, 22)
        v.setSpacing(12)
        self.back = button("Back", icon="back", slot=lambda: self.setCurrentIndex(0))
        self.import_title = label("Import metadata", "title")
        v.addLayout(row(self.import_title, None, self.back))
        self.import_text = label("", "muted", True)
        v.addWidget(self.import_text)
        self.only_diff = QCheckBox("Show only fields that differ")
        self.only_diff.setChecked(True)
        self.only_diff.toggled.connect(self._filter)
        v.addLayout(row(
            label("Select"),
            button("Usual fields", "seg", tip="Title, author and other descriptions, dates and "
                   "software. Not the document's identity or claims to meet a standard.",
                   slot=lambda: self._pick(self._usual)),
            button("Match exactly", "seg", tip="Copy all fields as they are, and remove those the "
                   "other file does not have", slot=lambda: self._pick(lambda i: i.differs)),
            button("None", "seg", slot=lambda: self._pick(lambda i: False)),
            None, self.only_diff))
        self.plan_table = tree(["Field", "This file now", "After import"], (1, 2), rows=True)
        self.plan_table.setItemDelegate(Delegate(self.plan_table, (1, 2)))
        self.plan_table.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.plan_table.setColumnWidth(0, 230)
        self.plan_table.setAccessibleName("Fields to import")
        self.plan_table.itemChanged.connect(self._ticked)
        v.addWidget(self.plan_table, 1)
        self.plan_note = Message()
        v.addWidget(self.plan_note)
        self.go = button("Import", "primary", slot=self.run_import)
        self.tally = label("", "muted")
        v.addLayout(row(self.tally, None, button("Cancel", slot=lambda: self.setCurrentIndex(0)), self.go))
        return w

    def _folder(self) -> str:
        """Where a file is most likely to be looked for: beside the one that is open."""
        return str(self.doc.path.parent) if self.doc.path else ""

    def choose_source(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import metadata from",
                                              self._folder(), PDFS)
        if path:
            self.load_source(path)

    def load_source(self, path):
        try:
            self.source = M.read_pdf(Path(path).read_bytes())
        except ERRORS as exc:
            self.message.say(_why(exc), "error")
            return
        self._plan(f"Import from {Path(path).name}",
                   "Ticked values are copied exactly as the other file stores them. Fields that say "
                   "which document this is, or claim a standard, start without a tick.",
                   f"{Path(path).name} has the same metadata as this file.", self._usual)

    def _usual(self, i) -> bool:
        """Ticked at the start. An old keyword list would contradict the keywords that come in."""
        return i.default or i.row.xmp_name == "dc:subject" and i.removes and any(
            j.default and j.row.info_key == "Keywords" for j in self.plan.values())

    def _plan(self, title, text, nothing, rule):
        """Show what taking over the source's fields would do, before anything is changed."""
        plan = {i.row.key: i for i in M.import_plan(M.read(self.doc), self.source)[:MOST_ROWS]}
        if not any(i.differs for i in plan.values()):
            self.setCurrentIndex(0)
            self.message.say(nothing, "ok")
            return
        self.plan, self.planned = plan, (title, text, nothing)
        self.import_title.setText(title)
        self.import_text.setText(text)
        self.filling = True
        self.plan_table.clear()
        groups = {}
        for key, i in self.plan.items():
            if i.row.group not in groups:
                groups[i.row.group] = group_item(self.plan_table, i.row.group)
            it = QTreeWidgetItem(groups[i.row.group], [
                field_name(i.row.label), self._join(i, i.old_info, i.old_xmp), ""])
            it.setData(0, ROLE, key)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(0, Qt.CheckState.Unchecked)
            it.setToolTip(1, tip(it.text(1)))
        self.plan_table.expandAll()
        self.filling = False
        self._pick(rule)
        self._filter()
        self.setCurrentIndex(1)
        self.plan_table.setCurrentItem(next((it for _, it in self._items() if not it.isHidden()),
                                            None))
        self.plan_table.setFocus()

    @staticmethod
    def _join(i, info, xmp):
        if _is_date(i.row):
            info, xmp = (v and dates.show(v) for v in (info, xmp))
        if info is None or xmp is None or info == xmp:
            return info if info is not None else xmp or ""
        return f"{info}   XMP: {xmp}"

    def _items(self):
        for g in range(self.plan_table.topLevelItemCount()):
            top = self.plan_table.topLevelItem(g)
            for i in range(top.childCount()):
                yield top, top.child(i)

    def _pick(self, rule):
        self.filling = True
        for _, it in self._items():
            on = rule(self.plan[it.data(0, ROLE)])
            it.setCheckState(0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.filling = False
        self._ticked()

    def _filter(self):
        shown = {}
        for top, it in self._items():
            hide = self.only_diff.isChecked() and not self.plan[it.data(0, ROLE)].differs
            it.setHidden(hide)
            shown[id(top)] = top, shown.get(id(top), (top, False))[1] or not hide
        for top, any_shown in shown.values():
            top.setHidden(not any_shown)

    def _chosen(self):
        return [it.data(0, ROLE) for _, it in self._items()
                if it.checkState(0) == Qt.CheckState.Checked]

    def _ticked(self, *_):
        if self.filling:
            return
        self.filling = True
        for _, it in self._items():     # what each field will hold, given the ticks as they are
            i = self.plan[it.data(0, ROLE)]
            on = it.checkState(0) == Qt.CheckState.Checked
            now, new = self._join(i, i.old_info, i.old_xmp), self._join(i, i.row.info, i.row.xmp)
            if new and i.old_xmp is not None and i.row.xmp is None:
                new += "   XMP: removed"
            elif new and i.old_info is not None and i.row.info is None:
                new += "   Document information: removed"
            it.setText(2, new if on or not i.differs else f"Not copied: {new}" if new else "Kept")
            it.setData(2, ROLE + 1, "Removed" if on and now else "Not in the file")
            it.setToolTip(2, tip(it.text(2)))
            it.setForeground(2, QColor(theme.c["ok" if on and i.differs else "muted"]))
        self.filling = False
        keys = self._chosen()
        n = sum(self.plan[k].differs for k in keys)
        self.go.setEnabled(bool(n))
        self.go.setText(f"Import {n} field{'s' * (n != 1)}" if n else "Import")
        picked = [self.plan[k] for k in keys if self.plan[k].differs]
        gone = sum(i.removes for i in picked)
        fresh = sum(i.old_info is None and i.old_xmp is None for i in picked)
        self.tally.setText(", ".join(f"{c} {what}" for c, what in (
            (fresh, "added"), (len(picked) - fresh - gone, "replaced"), (gone, "removed")) if c))
        notes = {M.GROUP_NOTES[g] for g in (self.plan[k].row.group for k in keys
                                            if self.plan[k].differs) if g in M.GROUP_NOTES}
        self.plan_note.say("\n".join(sorted(notes)), "warn")

    def run_import(self):
        keys = self._chosen()
        self.setCurrentIndex(0)
        if self._do(M.import_fields, self.source, keys):
            n = sum(self.plan[k].differs for k in keys)
            self.message.say(f"Imported {n} field{'s' * (n != 1)}. Save the PDF to keep them.",
                             "ok")

    # -- templates and removal

    def _templates(self) -> list:
        v = self.settings.value("templates", []) if self.settings else []
        return [p for p in ([v] if isinstance(v, str) else v or []) if Path(p).exists()]

    def _remember(self, path):
        if self.settings:
            known = [str(path), *(p for p in self._templates() if p != str(path))]
            self.settings.setValue("templates", known[:8])

    def _fill_templates(self):
        m = self.template_menu
        m.clear()
        for p in self._templates():
            m.addAction(Path(p).stem, lambda p=p: self.load_template(p)).setToolTip(p)
        if not m.isEmpty():
            m.addSeparator()
        m.addAction("Open a template…", self.apply_template)
        for a in m.actions():
            a.setEnabled(not self.doc.locked)
        m.addAction("Save these fields as a template…", self.save_template)

    def apply_template(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open template", self._folder(),
                                              "Templates (*.json)")
        if path:
            self.load_template(path)

    def load_template(self, path):
        def filled(doc):
            M.apply_template(doc, t)
            return M.read(doc)
        try:
            t = M.load_template(path)
            self.source = self.doc.trial(filled)
        except ERRORS as exc:
            self.message.say(_why(exc), "error")
            return
        self._remember(path)
        self._plan(f"Apply {Path(path).stem}", "Ticked values are taken from the template. Dates, "
                   "and fields that say which document this is or claim a standard, start without "
                   "a tick.",
                   f"This file already has everything in {Path(path).stem}.",
                   lambda i: i.differs and i.row.group not in M.GROUP_NOTES
                   and not _is_date(i.row))

    def save_template(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save template",
                                              str(Path(self._folder(), "metadata.json")),
                                              "Templates (*.json)")
        if path:
            self._remember(path)
            text = json.dumps(M.export_template(M.read(self.doc)), indent=2, ensure_ascii=False)
            try:
                write_file(Path(path), text.encode())
            except OSError as exc:
                self.message.say(f"The template was not saved. {reason(exc)}", "error")
                return
            self.message.say(f"Saved {Path(path).name}. It is now in the Templates menu. What "
                             "identifies this document, such as its ID and number of pages, is not "
                             "in it.", "ok")

    def export(self):
        base = self.doc.path.stem if self.doc.path else "metadata"
        path, _ = QFileDialog.getSaveFileName(self, "Export metadata",
                                              str(Path(self._folder(), f"{base} metadata.csv")),
                                              "Table (*.csv);;XMP (*.xmp)")
        if path:
            self.export_to(path)

    def export_to(self, path):
        meta = self.doc.metadata
        if Path(path).suffix.lower() == ".xmp":
            data = meta.xmp_raw
            if not data:
                self.message.say("This file has no XMP to export. Choose the table instead.", "warn")
                return
        else:
            out = io.StringIO(newline="")
            w = csv.writer(out)
            w.writerow(["Field", "Document information", "XMP", "Stored as"])
            for r in M.rows(meta, standard=False):
                w.writerow([_cell(v) for v in (
                    field_name(r.label), r.info or "", r.xmp or "",
                    ", ".join(filter(None, (r.info is not None and r.info_key,
                                            r.xmp is not None and r.xmp_name)))
                    or r.group)])
            for name, value in self.doc.details(self.prefs.unit):
                w.writerow([name, _cell(value), "", FOUND])
            data = out.getvalue().encode("utf-8-sig")       # so Excel reads every script
        try:
            write_file(Path(path), data)
        except OSError as exc:
            self.message.say(f"The metadata was not exported. {reason(exc)}", "error")
            return
        self.message.say(f"Saved {Path(path).name}.", "ok")

    def scrub(self):
        extra = ("\n\nThis file is signed. The cleaned copy will no longer be signed."
                 if self.doc.signatures() else "")
        ask = QMessageBox(QMessageBox.Icon.NoIcon, "Remove all metadata",
                          "Save a cleaned copy?\n\nIt will have no document information, XMP, camera "
                          "data, attachments, scripts, earlier revisions or file ID. The pages, "
                          "bookmarks and comments stay, but the file is rebuilt, so its internal "
                          "structure changes. The file you have open is not touched." + extra,
                          parent=self)
        ok = ask.addButton("Save cleaned copy…", QMessageBox.ButtonRole.AcceptRole)
        ask.addButton(QMessageBox.StandardButton.Cancel)
        ask.exec()
        if ask.clickedButton() is not ok:
            return
        name = self.doc.path.with_stem(self.doc.path.stem + " (clean)") if self.doc.path else ""
        path, _ = QFileDialog.getSaveFileName(self, "Save cleaned copy", str(name), PDFS)
        if path:
            self.scrub_to(path)

    def scrub_to(self, path):
        try:
            data, rep = M.scrub(self.doc.data)
            write_file(Path(path), data)
        except ERRORS as exc:
            self.message.say(_why(exc), "error")
            return
        text = f"Saved {Path(path).name}. "
        text += "Removed: " + ", ".join(rep.removed) + "." if rep.removed else "It had no metadata."
        if rep.kept:
            text += " Still in it: " + ", ".join(rep.kept) + "."
        self.message.say(shorten(" ".join([text, *rep.remaining]), 900),
                         "warn" if rep.remaining else "ok")
