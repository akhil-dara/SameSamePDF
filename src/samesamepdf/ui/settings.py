"""The Settings window. What is chosen there counts at once."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .preferences import STEPS, Preferences
from .widgets import button, label, row

UNITS = {"mm": "millimetres", "in": "inches", "pt": "points"}
# (setting, what it is called, what its values are called, more about it)
# A setting without names for its values can only be on or off.
GROUPS = (
    ("General", (
        ("appearance", "Appearance", {"system": "Same as Windows", "light": "Light", "dark": "Dark"}, ""),
        ("units", "Measure in", {"auto": "", "mm": "Millimetres", "in": "Inches", "pt": "Points"},
         "Text sizes and the thickness of lines are always in points."),
        ("zoom", "Open a PDF", {"width": "As wide as the window", "page": "With the whole page in view",
                                "100": "At 100%", "last": "At the zoom used last"}, ""),
        ("previews", "Show small pictures of the pages", None,
         "In a narrow window they make room for the page."))),
    ("Editing", (
        ("row_colour", "Alternating row colours", {
            "turns": "Keep alternating", "same": "Every row keeps its colour"},
         "When you add or delete a table row"),
        ("rest", "What comes after the table", {
            "moves": "Moves up or down with it", "stays": "Stays if there is room"},
         "When you add or delete a table row"),
        ("row_text", "A row where no lines are drawn", {
            "line": "Only the text that is sure", "whole": "What the spacing of the text suggests"},
         "When you add or delete a table row"),
        ("picture", "A new picture of another shape", {
            "whole": "Is shown whole", "fill": "Fills the space, edges cut off",
            "stretch": "Is stretched to the space"}, "When you replace a picture"),
        ("step", "An arrow key moves by", {"fine": "", "normal": "", "coarse": ""},
         "Ten times as far with Shift"),
        ("guides", "Line things up with others while dragging", None, "Hold Alt to do without it once."))),
    ("Files", (
        ("save", "Save", {"same": "In the original structure", "append": "With the changes added at the end"},
         "The Save menu can set it for one file."),
        ("set_modified_date", "Set the modified date to now when saving", None,
         "Only in files that have one."),
        ("recovery", "Keep unsaved changes in case the program stops", None,
         "They stay on this computer and are deleted once you save or close the file."),
        ("recent", "Remember the files opened last", None, "Turning this off also clears the list."))),
)


class Combo(QComboBox):
    """A list that the wheel does not change on the way past it."""

    def wheelEvent(self, e):
        e.ignore()


class Settings(QDialog):
    def __init__(self, prefs: Preferences, parent=None):
        super().__init__(parent, windowTitle="Settings")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.prefs, self.fields = prefs, {}
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 16, 24, 18)
        v.setSpacing(18)
        self.pages, self.tabs, head = QStackedWidget(), QButtonGroup(self), row(spacing=4)
        for i, (name, settings) in enumerate(GROUPS):
            b = button(name, "tab")
            b.setCheckable(True)
            b.setAutoDefault(False)
            self.tabs.addButton(b, i)
            head.addWidget(b)
            area = QScrollArea(widgetResizable=True)        # for screens with little room
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setWidget(self._page(settings))
            self.pages.addWidget(area)
        head.addStretch(1)
        self.tabs.idClicked.connect(self.turn_to)
        v.addLayout(head)
        v.addWidget(self.pages, 1)
        self.reset_btn = button("Reset all settings", tip="Everything as it was at the beginning",
                                slot=prefs.reset)
        self.reset_btn.setAutoDefault(False)        # Enter closes the window
        self.close_btn = button("Close", slot=self.close)
        v.addLayout(row(self.reset_btn, None, self.close_btn))
        prefs.changed.connect(self.show_all)
        self.show_all()
        room = (parent or self).screen().availableGeometry().size()
        wide = min(620, room.width() - 40)
        high = max(self.pages.widget(i).widget().layout().totalHeightForWidth(wide - 48)
                   for i in range(self.pages.count()))
        self.resize(wide, min(high + 142, room.height() - 70))
        self.turn_to(0)

    def turn_to(self, page: int):
        self.tabs.button(page).setChecked(True)
        self.pages.setCurrentIndex(page)
        self.tabs.button(page).setFocus()

    def _page(self, settings) -> QWidget:
        page = QWidget()
        g = QGridLayout(page)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(24)
        g.setVerticalSpacing(14)
        g.setColumnStretch(0, 1)
        for one in settings:
            self._add(g, *one)
        g.setRowStretch(g.rowCount(), 1)
        page.setMinimumHeight(1)        # it needs what its width asks for, not what its narrowest form would
        return page

    def _add(self, g: QGridLayout, name: str, words: str, values: dict | None, more: str):
        k = g.rowCount()
        if values is None:
            field = QCheckBox(words)
            field.toggled.connect(lambda on: self.prefs.turn(name, on))
            about = field
        else:
            field, about = Combo(), label(words)
            for value, text in values.items():
                field.addItem(text, value)
            field.setMinimumWidth(236)
            field.activated.connect(lambda i: self.prefs.__setitem__(name, field.itemData(i)))
            about.setBuddy(field)
            g.addWidget(field, k, 1, Qt.AlignmentFlag.AlignTop)
        field.setAccessibleName(words)
        field.setAccessibleDescription(more)
        side = QVBoxLayout()
        side.setSpacing(1)
        side.addWidget(about)
        if more:
            hint = label(more, "muted", True)
            hint.setContentsMargins(23 if values is None else 0, 0, 0, 0)
            side.addWidget(hint)
        if values is not None:
            side.setContentsMargins(0, 0 if more else 7, 0, 0)
        side.addStretch(1)
        g.addLayout(side, k, 0, 1, 2 if values is None else 1)
        self.fields[name] = field

    def show_all(self, _=""):
        """Show what is set, also if that happened somewhere else."""
        unit, auto = self.prefs.unit, self.fields["units"]
        automatic = Preferences().unit
        auto.setItemText(0, f"As Windows does ({UNITS[automatic]})")
        steps = self.fields["step"]
        for k in range(steps.count()):
            steps.setItemText(k, f"{STEPS[unit][steps.itemData(k)]:g} {unit}")
        for name, field in self.fields.items():
            if isinstance(field, QCheckBox):
                field.setChecked(self.prefs.on(name))
            else:
                field.setCurrentIndex(field.findData(self.prefs[name]))
        self.reset_btn.setEnabled(self.prefs.own)
