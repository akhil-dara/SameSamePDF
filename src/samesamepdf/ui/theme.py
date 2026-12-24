"""Colours, icons and the style sheet, for light and dark Windows themes."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

LIGHT = dict(
    window="#F4F6F6", panel="#FBFCFC", field="#FFFFFF", canvas="#DDE2E2", line="#D3DAD9",
    strong="#7D8B89", text="#17211F", muted="#53615E", accent="#0B6655", accent_hover="#08574A",
    on_accent="#FFFFFF", tint="#DCECE8", hover="#E7ECEB", error="#A8261B", error_tint="#FBE9E7",
    warn="#7A5200", warn_tint="#FAF0DA", ok="#0B6655", disabled="#97A3A1")
# On the page itself, which is white in both themes.
PAPER = "#FFFFFF"
GUIDE = "#C2185B"           # lines that show what a thing on the page lines up with
FOUND = "#8A5A00"           # around the place that the search is at
MARK = "#E0A800"            # over every place that the search found
DARK = dict(
    window="#1B2120", panel="#222928", field="#171C1B", canvas="#111514", line="#36403E",
    strong="#7F8D8A", text="#E8EEEC", muted="#A5B2AF", accent="#5CC4AE", accent_hover="#74D3BF",
    on_accent="#08201B", tint="#21423B", hover="#2C3533", error="#FF9C90", error_tint="#43231F",
    warn="#EBC371", warn_tint="#3D321B", ok="#5CC4AE", disabled="#66726F")

c = dict(LIGHT)

ICONS = {
    "open": "M3 6.5V17a1.5 1.5 0 0 0 1.5 1.5h13A1.5 1.5 0 0 0 19 17V8.5A1.5 1.5 0 0 0 17.5 7H11L9 4.5H4.5A1.5 1.5 0 0 0 3 6z",
    "undo": "M8 5 4 9l4 4M4 9h9a5 5 0 0 1 0 10h-3",
    "redo": "M14 5l4 4-4 4M18 9H9a5 5 0 0 0 0 10h3",
    "stays_left": "M4 6h14M4 11h9M4 16h12",
    "stays_center": "M4 6h14M6.5 11h9M5 16h12",
    "stays_right": "M4 6h14M9 11h9M6 16h12",
    "stays_width": "M4 6h14M4 11h14M4 16h14",
    "plus": "M11 5v12M5 11h12",
    "minus": "M5 11h12",
    "fit": "M4 8V4h4M14 4h4v4M18 14v4h-4M8 18H4v-4",
    "check": "M4.5 11.5l4 4 9-9.5",
    "warn": "M11 4 2.8 18h16.4zM11 9.5v4M11 15.8v.2",
    "error": "M11 3a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM8.3 8.3l5.4 5.4M13.7 8.3l-5.4 5.4",
    "settings": "M9.5 5.1L9.7 2.7 12.3 2.7 12.5 5.1 14.1 5.7 15.9 4.2 17.8 6.1 16.3 7.9 16.9 9.5 19.3 9.7 "
                "19.3 12.3 16.9 12.5 16.3 14.1 17.8 15.9 15.9 17.8 14.1 16.3 12.5 16.9 12.3 19.3 9.7 19.3 "
                "9.5 16.9 7.9 16.3 6.1 17.8 4.2 15.9 5.7 14.1 5.1 12.5 2.7 12.3 2.7 9.7 5.1 9.5 5.7 7.9 "
                "4.2 6.1 6.1 4.2 7.9 5.7zM11 8.4a2.6 2.6 0 1 0 0 5.2 2.6 2.6 0 0 0 0-5.2z",
    "info": "M11 3a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM11 10v5M11 7v.2",
    "help": "M11 3a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM8.700 8.900a2.300 2.300 0 1 1 3.600 1.900c-.8.6-1.300 1-1.300 1.900M11 15.300v.2",
    "import": "M11 3v10M7 9.5l4 4 4-4M4 15v3h14v-3",
    "trash": "M4 6h14M9 6V4h4v2M6 6l.8 12h8.4L16 6M9.5 9.5v5M12.5 9.5v5",
    "pages": "M3 4h16v14H3zM8 4v14",
    "find": "M9.5 4a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11zM13.6 13.6 18 18",
    "template": "M5 3h8l4 4v12H5zM13 3v4h4M8 11h6M8 14.5h6",
    "link": "M9 13l4-4M8 9.5 5.8 11.7a3.2 3.2 0 0 0 4.5 4.5L12.5 14M14 12.5l2.2-2.2a3.2 3.2 0 0 0-4.5-4.5L9.500 8",
    "wrap": "M3 6h15M3 12h12a3.250 3.250 0 010 6.500h-4.500M13 16l-2.500 2.500L13 21M3 18.500h4",
    "down": "M6 9l5 5 5-5",
    "up": "M6 13l5-5 5 5",
    "close": "M6 6l10 10M16 6 6 16",
    "eye": "M2.5 11S5.500 5.500 11 5.500 19.500 11 19.500 11 16.500 16.500 11 16.500 2.500 11 2.500 11zM11 8.700a2.300 2.300 0 1 0 0 4.600 2.300 2.300 0 0 0 0-4.600z",
    "more": "M4.4 11a.6.6 0 1 0 1.2 0 .6.6 0 1 0-1.2 0M10.4 11a.6.6 0 1 0 1.2 0 .6.6 0 1 0-1.2 0"
            "M16.4 11a.6.6 0 1 0 1.2 0 .6.6 0 1 0-1.2 0",
    "back": "M10 5l-6 6 6 6M4 11h14",
    "copy": "M8 8h10v10H8zM14 8V4H4v10h4",
    "row": "M3.5 4h15v5h-15zM11 13v6M8 16h6",
    "picture": "M3.500 4.500h15v13h-15zM3.500 14.500l4-4 3.500 3.500 2.500-2.500 5 4.500M13.500 8.200a.9.9 0 1 0 1.800 0 .9.9 0 1 0-1.800 0",
}


def pixmap(name: str, color: str, size: int = 20) -> QPixmap:
    ratio = 2 if not QGuiApplication.instance() else max(2, round(
        QGuiApplication.instance().devicePixelRatio()))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 22 22"><path d="{ICONS[name]}" '
           f'fill="none" stroke="{color}" stroke-width="1.5" stroke-linecap="round" '
           'stroke-linejoin="round"/></svg>')
    pm = QPixmap(size * ratio, size * ratio)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size * ratio, size * ratio))
    p.end()
    pm.setDevicePixelRatio(ratio)
    return pm


def icon(name: str, color: str = "text") -> QIcon:
    ic = QIcon(pixmap(name, c[color]))
    ic.addPixmap(pixmap(name, c["disabled"]), QIcon.Mode.Disabled)
    return ic


SCHEMES = {"system": Qt.ColorScheme.Unknown, "light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}


def apply(app, want: str = "system"):
    """Dress the program. want: system, light or dark."""
    hints = app.styleHints()
    hints.setColorScheme(SCHEMES[want])         # the title bar and the dialogs of Windows, too
    dark = want == "dark" or want == "system" and hints.colorScheme() == Qt.ColorScheme.Dark
    c.update(DARK if dark else LIGHT)
    app.setStyle("Fusion")
    pal = QPalette()
    for role, key in ((QPalette.ColorRole.Window, "window"), (QPalette.ColorRole.Base, "field"),
                      (QPalette.ColorRole.AlternateBase, "panel"),
                      (QPalette.ColorRole.Text, "text"), (QPalette.ColorRole.WindowText, "text"),
                      (QPalette.ColorRole.Button, "panel"), (QPalette.ColorRole.ButtonText, "text"),
                      (QPalette.ColorRole.Highlight, "accent"),
                      (QPalette.ColorRole.HighlightedText, "on_accent"),
                      (QPalette.ColorRole.PlaceholderText, "muted"),
                      (QPalette.ColorRole.ToolTipBase, "panel"),
                      (QPalette.ColorRole.ToolTipText, "text")):
        pal.setColor(role, QColor(c[key]))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText,
                 QPalette.ColorRole.WindowText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(c["disabled"]))
    app.setPalette(pal)
    which, assets = "dark" if dark else "light", Path(__file__).parent / "assets"
    app.setStyleSheet(SHEET.format(**c, tick=(assets / f"tick_{which}.svg").as_posix(),
                                   down=(assets / f"down_{which}.svg").as_posix()))


SHEET = """
* {{ font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 13px; }}
QToolTip {{ background: {panel}; color: {text}; border: 1px solid {strong}; padding: 5px 8px; }}
#topbar {{ background: {panel}; border-bottom: 1px solid {line}; }}
#side {{ background: {panel}; border-left: 1px solid {line}; }}
#page {{ background: {window}; }}
#foot {{ background: {panel}; border-top: 1px solid {line}; }}
QLabel[role="title"] {{ font-size: 20px; font-weight: 600; }}
QLabel[role="heading"] {{ font-size: 14px; font-weight: 600; }}
QLabel[role="name"] {{ font-weight: 600; }}
QLabel[role="muted"] {{ color: {muted}; }}
QLabel[role="error"] {{ color: {error}; background: {error_tint}; border-radius: 6px; }}
QLabel[role="warn"] {{ color: {warn}; background: {warn_tint}; border-radius: 6px; }}
QLabel[role="ok"] {{ color: {ok}; background: {tint}; border-radius: 6px; }}

#linebar {{ background: {panel}; border: 1px solid {strong}; border-radius: 8px; }}
#linebar QPushButton, #linebar QToolButton {{ padding: 4px 9px; }}
#linebar QToolButton[kind="bare"] {{ padding: 4px; }}

QPushButton, QToolButton {{ border: 1px solid {line}; border-radius: 6px; background: {field};
    padding: 6px 12px; min-height: 18px; color: {text}; }}
QPushButton:hover, QToolButton:hover {{ background: {hover}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {line}; }}
QPushButton:focus, QToolButton:focus {{ border: 2px solid {accent}; padding: 5px 11px; }}
QPushButton:disabled, QToolButton:disabled {{ color: {disabled}; background: {panel}; }}
QPushButton[kind="primary"], QToolButton[kind="primary"] {{ background: {accent}; color: {on_accent};
    border: 1px solid {accent}; font-weight: 600; }}
QPushButton[kind="primary"]:hover, QToolButton[kind="primary"]:hover {{ background: {accent_hover}; }}
QPushButton[kind="primary"]:focus, QToolButton[kind="primary"]:focus {{ background: {accent_hover};
    border: 3px double {on_accent}; padding: 4px 10px; }}
QPushButton[kind="primary"]:disabled, QToolButton[kind="primary"]:disabled {{ background: {hover};
    color: {disabled}; border-color: {line}; }}
QToolButton[kind="bare"] {{ border: 1px solid transparent; background: transparent; padding: 5px; }}
QToolButton[kind="bare"]:hover {{ background: {hover}; }}
QToolButton[kind="bare"]:checked {{ background: {tint}; }}
QToolButton[kind="bare"]:focus {{ border: 2px solid {accent}; padding: 4px; }}
QToolButton::menu-indicator, QPushButton::menu-indicator {{ image: none; width: 0; }}
QPushButton[kind="tab"] {{ border: 0; border-radius: 6px; background: transparent; padding: 6px 14px;
    color: {muted}; font-weight: 600; }}
QPushButton[kind="tab"]:hover {{ background: {hover}; color: {text}; }}
QPushButton[kind="tab"]:checked {{ background: {tint}; color: {accent}; }}
QPushButton[kind="tab"]:focus {{ border: 2px solid {accent}; padding: 4px 12px; }}
QPushButton[kind="recent"] {{ border: 1px solid transparent; background: transparent; text-align: left;
    padding: 8px 10px; }}
QPushButton[kind="recent"]:hover {{ background: {hover}; }}
QPushButton[kind="recent"]:focus {{ border: 2px solid {accent}; padding: 7px 9px; }}
QPushButton[kind="link"] {{ border: 1px solid transparent; background: transparent; color: {muted};
    padding: 0 6px; min-height: 16px; }}
QPushButton[kind="link"]:hover {{ color: {text}; background: {hover}; }}
QPushButton[kind="link"]:focus {{ border: 1px solid {accent}; }}
QPushButton[kind="tab"]:disabled {{ color: {disabled}; background: transparent; }}
QPushButton[kind="seg"], QPushButton[kind="seg"]:focus {{ padding: 5px 8px; }}
QPushButton[kind="seg"]:checked {{ background: {tint}; border-color: {accent}; color: {accent};
    font-weight: 600; }}
QPushButton[opens="menu"], #linebar QPushButton[opens="menu"], #linebar QToolButton[opens="menu"] {{
    padding-right: 26px; }}
QPushButton[opens="menu"]:focus {{ padding-right: 25px; }}
QPushButton[opens="menu"]::menu-indicator, QToolButton[opens="menu"]::menu-indicator {{
    image: url({down}); width: 11px; height: 11px; subcontrol-origin: border;
    subcontrol-position: center right; right: 9px; }}

QLineEdit {{ background: {field}; border: 1px solid {strong}; border-radius: 6px; padding: 6px 8px;
    selection-background-color: {accent}; selection-color: {on_accent}; }}
QLineEdit:focus {{ border: 2px solid {accent}; padding: 5px 7px; }}
QLineEdit[bad="true"] {{ border: 2px solid {error}; padding: 5px 7px; }}
QLineEdit:disabled {{ color: {disabled}; border-color: {line}; background: {panel}; }}
QLineEdit QToolButton {{ border: 0; padding: 0; margin: 0; background: transparent; }}
QComboBox {{ background: {field}; border: 1px solid {strong}; border-radius: 6px; padding: 1px;
    min-height: 28px; }}
QComboBox:focus {{ border: 2px solid {accent}; padding: 0; }}
QComboBox:!editable {{ padding-left: 8px; }}
QComboBox:!editable:focus {{ padding-left: 7px; }}
QComboBox QLineEdit, QComboBox QLineEdit:focus {{ border: 0; padding: 0 6px; min-height: 0;
    background: transparent; }}
QComboBox::drop-down {{ border: 0; width: 26px; }}
QComboBox::down-arrow {{ image: url({down}); width: 11px; height: 11px; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator, QTreeView::indicator {{ width: 15px; height: 15px; border: 1px solid {strong};
    border-radius: 4px; background: {field}; }}
QCheckBox::indicator:checked, QTreeView::indicator:checked {{ background: {accent};
    border-color: {accent}; image: url({tick}); }}
QCheckBox::indicator:focus {{ border: 2px solid {accent}; width: 13px; height: 13px; }}
QCheckBox::indicator:checked:focus {{ border-color: {text}; }}

QTreeView, QListWidget {{ background: {field}; border: 1px solid {line}; border-radius: 6px;
    outline: 0; }}
QTreeView::item {{ padding: 6px 6px; border-bottom: 1px solid {line}; }}
QTreeView::item:hover {{ background: {hover}; }}
QTreeView, QListWidget {{ selection-background-color: {tint}; selection-color: {text};
    show-decoration-selected: 1; }}
QTreeView::item:selected, QListWidget::item:selected {{ background: {tint}; color: {text}; }}
QTreeView::branch, QTreeView::branch:selected {{ background: transparent; }}
QTreeView:focus {{ border: 1px solid {accent}; }}
QTreeView QLineEdit, QTreeView QLineEdit:focus {{ border: 2px solid {accent}; border-radius: 0;
    padding: 0 6px; min-height: 0; }}
QTreeView QComboBox {{ background: {field}; border: 2px solid {accent}; border-radius: 0;
    padding: 0 7px; }}
QTreeView QComboBox::drop-down {{ border: 0; width: 26px; }}
QTreeView QComboBox::down-arrow {{ image: url({down}); width: 11px; height: 11px; }}
QComboBox QAbstractItemView {{ background: {panel}; border: 1px solid {line}; outline: 0;
    selection-background-color: {tint}; selection-color: {text}; }}
QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 0 8px; }}
QTreeView QLineEdit[bad="true"], QTreeView QLineEdit[bad="true"]:focus {{ border-color: {error}; }}
#rows, #rows:focus {{ background: transparent; border: 0; border-top: 1px solid {line};
    border-radius: 0; }}
#rows:focus {{ border-color: {accent}; }}
#rows::item {{ border-bottom: 1px solid {line}; }}
#rows::item:hover {{ background: {hover}; }}
#thumbs::item:focus {{ border: 2px solid {accent}; }}
QTreeView::item:focus {{ border: 2px solid {accent}; padding: 4px 4px 5px; }}
QTreeView[rows="true"]::item:focus {{ border: 0; border-bottom: 1px solid {line}; padding: 6px 6px; }}
QHeaderView::section {{ background: {panel}; color: {muted}; border: 0;
    border-bottom: 1px solid {line}; padding: 7px 8px; font-weight: 600; }}
#thumbs, #thumbs:focus {{ background: {window}; border: 0; border-right: 1px solid {line};
    border-radius: 0; }}
#thumbs::item {{ padding: 6px; border-radius: 6px; color: {muted}; }}
#thumbs::item:selected {{ background: {tint}; color: {accent}; }}

QMenu {{ background: {panel}; border: 1px solid {line}; padding: 5px; }}
QMenu::item {{ padding: 7px 26px 7px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {tint}; color: {text}; }}
QMenu::item:disabled {{ color: {disabled}; }}
QMenu::separator {{ height: 1px; background: {line}; margin: 5px 6px; }}
QMenu::indicator {{ width: 15px; height: 15px; border: 1px solid {strong}; border-radius: 4px;
    margin-left: 6px; }}
QMenu::indicator:checked {{ background: {accent}; border-color: {accent}; image: url({tick}); }}
QMenu::indicator:exclusive {{ border-radius: 8px; }}
QMenu::indicator:exclusive:checked {{ image: none; background: qradialgradient(cx: 0.5, cy: 0.5,
    radius: 0.5, fx: 0.5, fy: 0.5, stop: 0 {panel}, stop: 0.4 {panel}, stop: 0.5 {accent},
    stop: 1 {accent}); }}
QProgressBar {{ border: 0; background: {hover}; border-radius: 3px; height: 6px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}

QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; }}
QScrollBar::handle {{ background: {strong}; border-radius: 4px; margin: 2px; }}
QScrollBar::handle:vertical {{ min-height: 36px; }}
QScrollBar::handle:horizontal {{ min-width: 36px; }}
QScrollBar::handle:hover {{ background: {muted}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: none; border: 0; width: 0; height: 0; }}
"""
