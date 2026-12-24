"""Rules that every screen has to keep, in a large and in a small window, and the colours of both themes."""
import re
from pathlib import Path

import pytest
from conftest import pictured, standard, table, with_xmp
from PySide6.QtCore import QEvent, QPoint, QRect, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QToolButton,
    QWidget,
)
from test_ui import app, field, win  # noqa: F401 - fixtures
from test_ui_objects import page  # noqa: F401 - fixture

from samesamepdf.ui import theme
from samesamepdf.ui.app import Window
from samesamepdf.ui.arranging import Bar
from samesamepdf.ui.canvas import LineField
from samesamepdf.ui.help import Help
from samesamepdf.ui.settings import Settings
from samesamepdf.ui.widgets import Elided

SOURCES = Path(theme.__file__).parent
SIZES = {"large": (1360, 860), "small": (760, 520)}
LEAST = 24              # pixels that a target needs on each side
CONTROLS = QAbstractButton, QLineEdit, QComboBox


def screens(page):  # noqa: F811
    """Every screen in its different states: (name, widget)."""
    win = page.win  # noqa: F811
    page.open(table())
    yield "nothing selected", win
    page.click(page.at(page.text("Paper").bbox))
    yield "typing", win
    page.e.field.setText("Paper that is far too long for this place on the page")
    page.e._typed()
    page.e._preview()
    yield "too long", win
    page.e.cancel()
    page.click(page.at(page.items("line")[1].box, 0.9))
    yield "a line", win
    page.e.add_row()
    yield "a new row", win
    page.e.finish()
    page.e.changes.setCurrentRow(0)
    yield "a change", win
    page.e.find_field.setText("Pa")
    page.e._find_now()
    yield "searching", win
    page.e.find_field.clear()
    win.show_tab(2)
    win.meta.table.setCurrentItem(field(win, "PDF version"))
    yield "metadata", win
    other = Path(win.doc.path).with_name("other.pdf")
    other.write_bytes(with_xmp(standard()))
    win.meta.load_source(str(other))
    assert win.meta.currentIndex() == 1
    yield "import", win
    win.meta.setCurrentIndex(0)
    win.show_tab(3)
    while win.check.timer.isActive():
        win.check._advance()
    yield "check", win
    while win.doc.undo_stack:       # or it asks what to do with the changes
        win.undo()
    win.show_tab(1)
    page.open(pictured(pages=3))
    page.click(page.at(page.items("picture")[0].box))
    yield "a picture", win
    for kind, open_it in ((Settings, win.show_settings), (Help, win.show_help)):
        open_it()
        box = win.findChild(kind)
        for i in range(box.pages.count()):
            box.turn_to(i)
            yield f"{kind.__name__} {i + 1}", box
        box.close()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def in_view(top) -> list:
    """What can be seen and used, without the parts Qt adds by itself."""
    return [w for w in top.findChildren(QWidget) if w.isVisible() and w.window() is top
            and not w.visibleRegion().isEmpty() and not w.objectName().startswith("qt_")
            and not isinstance(w.parent(), (QComboBox, QLineEdit))]


def called(w) -> str:
    return f"{type(w).__name__} {w.accessibleName() or getattr(w, 'text', str)()!r}"


def nameless(top):
    for w in in_view(top):
        if isinstance(w, CONTROLS):
            text = w.text() if isinstance(w, (QPushButton, QCheckBox)) else ""
            if not (text or w.accessibleName()):
                yield called(w), "has no name for a screen reader"
            if isinstance(w, QAbstractButton) and not text and not w.toolTip():
                yield called(w), "shows a picture only and does not say what it means"


def too_small(top):
    for w in in_view(top):
        if isinstance(w, CONTROLS) and not isinstance(w, (QCheckBox, LineField)) \
                and w.property("kind") != "link" and min(w.width(), w.height()) < LEAST:
            yield called(w), f"is {w.width()} x {w.height()} pixels"


def out_of_reach(top):
    """Without a mouse: with Tab, or in the two bars over the page with the key that the tip names."""
    for w in in_view(top):
        if isinstance(w, QAbstractButton) and w.group() and w.group().exclusive():
            continue            # Tab leads to the chosen one, and the arrow keys from there to the others
        if isinstance(w, CONTROLS) and w.isEnabled() and not w.focusPolicy() & Qt.FocusPolicy.TabFocus:
            bar = next((p for p in parents(w) if isinstance(p, Bar)), None)
            if not bar:
                yield called(w), "cannot be reached with Tab"
            elif not re.search(r"\((Ctrl|Alt|Shift|Del|Enter|Esc)[^)]*\)", w.toolTip()) and not menu_has(top, w):
                yield called(w), f"names no key: {w.toolTip()!r}"


def parents(w):
    while w := w.parentWidget():
        yield w


def menu_has(top, w) -> bool:
    """The menu of the page opens with the Menu key and has these, too."""
    return w.text() in ("Row", "Line", "With contents", "Add row below", "Add line below")


def cut_off(top):
    for w in in_view(top):
        if isinstance(w, QPushButton) or isinstance(w, QToolButton) and w.text():
            if w.width() < w.minimumSizeHint().width():
                yield called(w), f"has {w.width()} of {w.minimumSizeHint().width()} pixels"
        elif isinstance(w, QLabel) and not isinstance(w, Elided) and w.text() and w.pixmap().isNull():
            need = w.heightForWidth(w.width()) if w.wordWrap() else w.sizeHint().height()
            if w.height() < need - 1 or not w.wordWrap() and w.width() < w.sizeHint().width() - 1:
                yield called(w), f"is cut off at {w.width()} x {w.height()}, needs {w.sizeHint()} / {need}"


def on_top_of_each_other(top):
    found = [w for w in in_view(top) if isinstance(w, CONTROLS) or isinstance(w, QLabel) and w.text()]
    places = [(w, QRect(w.mapTo(top, QPoint()), w.size())) for w in found]
    for i, (a, box) in enumerate(places):
        for b, other in places[i + 1:]:
            both = box.intersected(other)
            if min(both.width(), both.height()) > 1 and a.parent() is b.parent():
                yield f"{called(a)} and {called(b)}", "overlap"
        bars = [p for p in parents(a) if isinstance(p, (Bar, QScrollArea))]
        if not bars and not top.rect().contains(box):
            yield called(a), "sticks out of the window"


def broken(shown) -> str:
    bad = {}
    for name, top in shown:
        QTest.qWait(20)
        for rule in (nameless, too_small, out_of_reach, cut_off, on_top_of_each_other):
            for what, why in rule(top):
                bad.setdefault((what, why), name)
    return "\n".join(f"{name}: {what} {why}" for (what, why), name in bad.items())


@pytest.mark.parametrize("size", SIZES)
def test_every_screen_keeps_the_rules(page, size):  # noqa: F811
    page.win.resize(*SIZES[size])
    assert not broken(screens(page))


@pytest.mark.parametrize("size", SIZES)
def test_the_first_screen_keeps_the_rules(app, tmp_path, size):  # noqa: F811
    store = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    for name in ("one.pdf", "a file with a rather long name that somebody gave it once.pdf"):
        (tmp_path / name).write_bytes(table())
    store.setValue("recent", [str(p) for p in tmp_path.glob("*.pdf")])
    first = Window(store)
    first.resize(*SIZES[size])
    first.show()
    QTest.qWait(80)
    assert not broken([("start", first)])
    first.close()


def light(color: str) -> float:
    parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("colors", [theme.LIGHT, theme.DARK], ids=["light", "dark"])
def test_colours_can_be_told_apart(colors):
    words = [(t, b) for t in ("text", "muted") for b in ("window", "panel", "field", "tint", "hover")]
    words += [("on_accent", "accent"), ("on_accent", "accent_hover"), ("error", "error_tint"), ("error", "panel"),
              ("warn", "warn_tint"), ("warn", "panel"), ("ok", "tint"), ("ok", "panel"), ("accent", "tint")]
    edges = [(e, b) for e in ("strong", "accent") for b in ("window", "panel", "field")]
    bad = [(a, b, round(contrast(colors[a], colors[b]), 2)) for pairs, least in ((words, 4.5), (edges, 3))
           for a, b in pairs if contrast(colors[a], colors[b]) < least]
    assert not bad


def test_what_is_drawn_on_the_page_shows_on_paper():
    for color in (theme.GUIDE, theme.FOUND, theme.LIGHT["accent"], theme.LIGHT["error"]):
        assert contrast(color, theme.PAPER) >= 4.5


def test_colours_come_from_one_place():
    bad = [f"{f.name}:{n}" for f in SOURCES.glob("*.py") if f.name != "theme.py"
           for n, line in enumerate(f.read_text("utf-8").splitlines(), 1)
           if re.search(r"[\"'#]#?[0-9A-Fa-f]{6}[\"';]", line) and re.search(r"#[0-9A-Fa-f]{6}", line)]
    assert not bad


def test_no_letters_are_too_small():
    sizes = [int(n) for n in re.findall(r"font-size: (\d+)px", (SOURCES / "theme.py").read_text("utf-8"))]
    assert sizes and min(sizes) >= 12
