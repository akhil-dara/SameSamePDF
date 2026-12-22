# Windows build of SameSamePDF (PyInstaller, one folder). Build with:  python tools/build_windows.py
#
# One analysis, two programs that share one _internal folder:
#   SameSamePDF.exe      the app
#   samesamepdf-cli.exe  the command line
import os

from PyInstaller.utils.hooks import collect_data_files

ICON = "src/samesamepdf/ui/assets/samesamepdf.ico"
VERSION = os.environ.get("SAMESAMEPDF_VERSION_FILE")

typefaces = ("src/samesamepdf/typefaces", "samesamepdf/typefaces")

common = dict(
    pathex=["src"],
    excludes=["tkinter", "unittest", "pytest", "PIL.ImageTk", "matplotlib", "reportlab",
              "uharfbuzz", "typst", "fpdf", "pypdf", "pdfminer", "PIL._avif", "ssl",
              "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf"],
)
gui = Analysis(
    ["src/samesamepdf/__main__.py"],
    datas=[("src/samesamepdf/ui/assets", "samesamepdf/ui/assets"), typefaces,
           *collect_data_files("pypdfium2_raw")],
    hiddenimports=["samesamepdf.ui.app"], **common)
cli = Analysis(["tools/cli_entry.py"], datas=[typefaces], **common)

# Software OpenGL (20 MB): Qt loads it only for OpenGL windows, and this app has none.
gui.binaries = [b for b in gui.binaries if "opengl32sw" not in b[0].lower()]

look = dict(exclude_binaries=True, upx=False, icon=ICON, version=VERSION)
app = EXE(PYZ(gui.pure), gui.scripts, name="SameSamePDF", console=False, **look)
line = EXE(PYZ(cli.pure), cli.scripts, name="samesamepdf-cli", console=True, **look)
coll = COLLECT(app, line, gui.binaries, gui.datas, cli.binaries, cli.datas,
               name="SameSamePDF", upx=False)
