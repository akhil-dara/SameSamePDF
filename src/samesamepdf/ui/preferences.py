"""What people can set to their liking. Each setting has a safe value that it can go back to."""
from __future__ import annotations

from PySide6.QtCore import QLocale, QObject, Signal

ON, OFF = "on", "off"

# Setting -> what it can be. The first counts until something else is chosen.
CHOICES = {
    "appearance": ("system", "light", "dark"),
    "units": ("auto", "mm", "in", "pt"),
    "zoom": ("width", "page", "100", "last"),
    "previews": (ON, OFF),
    "row_colour": ("turns", "same"),
    "rest": ("moves", "stays"),
    "row_text": ("line", "whole"),
    "picture": ("whole", "fill", "stretch"),
    "step": ("normal", "fine", "coarse"),
    "guides": (ON, OFF),
    "save": ("same", "append"),
    "set_modified_date": (OFF, ON),
    "recovery": (ON, OFF),
    "recent": (ON, OFF),
}
POINTS = {"pt": 1.0, "mm": 72 / 25.4, "in": 72.0}
STEPS = {"pt": {"fine": 0.25, "normal": 1.0, "coarse": 5.0},       # an arrow key, in each unit
         "mm": {"fine": 0.1, "normal": 0.5, "coarse": 2.0},
         "in": {"fine": 0.005, "normal": 0.02, "coarse": 0.1}}


class Preferences(QObject):
    """The settings, kept in the file that the program has for them."""
    changed = Signal(str)

    def __init__(self, store=None, parent=None):
        super().__init__(parent)
        self.store = store
        self.now: dict[str, str] = {}       # counts even where the file cannot be written

    @staticmethod
    def _key(name: str) -> str:
        return f"choices/{name}"

    def __getitem__(self, name: str) -> str:
        if name not in self.now:
            found = self.store.value(self._key(name)) if self.store else None
            self.now[name] = found if found in CHOICES[name] else CHOICES[name][0]
        return self.now[name]

    def __setitem__(self, name: str, value: str):
        if value not in CHOICES[name]:
            raise ValueError(f"{name} cannot be {value}")
        if value == self[name]:
            return
        self.now[name] = value
        if self.store:
            if value == CHOICES[name][0]:
                self.store.remove(self._key(name))
            else:
                self.store.setValue(self._key(name), value)
        self.changed.emit(name)

    def on(self, name: str) -> bool:
        return self[name] == ON

    def turn(self, name: str, on: bool):
        self[name] = ON if on else OFF

    @property
    def own(self) -> bool:
        """Whether anything is not as it was at the beginning."""
        return any(self[name] != values[0] for name, values in CHOICES.items())

    def reset(self):
        for name, values in CHOICES.items():
            self[name] = values[0]

    # -- measures

    @property
    def unit(self) -> str:
        if self["units"] != "auto":
            return self["units"]
        inches = QLocale.system().measurementSystem() == QLocale.MeasurementSystem.ImperialUSSystem
        return "in" if inches else "mm"

    def step(self) -> float:
        """How many points an arrow key moves something."""
        return STEPS[self.unit][self["step"]] * POINTS[self.unit]


def measure(points: float, unit: str) -> str:
    """A length as a number of this unit, as exact as it can be seen."""
    return f"{points / POINTS[unit]:.{ {'pt': 0, 'mm': 1, 'in': 2}[unit] }f}"
