"""Write the licence of every component that the Windows build contains into one text file.

    python tools/third_party_licenses.py <output-file>

The texts come from the installed packages, so they match what was bundled.
"""
import importlib.metadata as md
import re
import sys
from pathlib import Path

from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ["pikepdf", "pypdfium2", "fonttools", "lxml", "numpy", "pillow", "packaging",
            "PySide6_Essentials", "shiboken6", "pyinstaller"]


def section(title: str, text: str) -> str:
    return f"{'=' * 78}\n{title}\n{'=' * 78}\n\n{text.strip()}\n\n\n"


def package(name: str) -> str:
    d = md.distribution(name)
    files = [f for f in d.files or [] if ".dist-info" in str(f)
             and ("/licenses/" in f.as_posix() or re.search(r"licen[cs]e|copying|notice", f.name, re.I))]
    texts = [f"--- {f.name} ---\n\n" + Path(f.locate()).read_text("utf-8", "replace")
             for f in files if Path(f.locate()).is_file()]
    if not texts:
        raise SystemExit(f"{name} has no licence text")
    if name == "pyinstaller":
        texts.insert(0, "Only PyInstaller's start-up code is in the build. Its licence has an "
                        "exception that permits this for programs under any licence.")
    return section(f"{d.metadata['Name']} {d.version}", "\n\n".join(texts))


def font(folder: Path) -> str:
    texts = sorted(folder.glob("*.txt"))
    if not texts:
        raise SystemExit(f"{folder.name} has no licence text")
    notices = {TTFont(p)["name"].getDebugName(0).strip() for p in folder.glob("*.ttf")}
    return section(f"Font {folder.name.replace('-', ' ').title()}", "\n\n".join(
        [*sorted(notices), *(t.read_text("utf-8", "replace") for t in texts)]))


def main(out: str) -> None:
    parts = ["SameSamePDF is licensed under the GNU AGPL v3.0 (LICENSE.txt). It contains the "
             "components below, each under its own licence.\nQt and PySide6 are used under the GNU Lesser General Public "
             "License, version 3. They are separate\nfiles in the _internal folder, so you can "
             "replace them with your own build.\n\n\n"]
    py = Path(sys.base_prefix, "LICENSE.txt")
    if py.is_file():
        parts.append(section(f"Python {sys.version.split()[0]}", py.read_text("utf-8", "replace")))
    parts += [package(n) for n in PACKAGES]
    parts += [font(d) for d in sorted(ROOT.glob("src/samesamepdf/typefaces/*")) if d.is_dir()]
    parts.append(section("Qt 6 and PySide6: GNU Lesser General Public License, version 3",
                         (ROOT / "licenses/LGPL-3.0-only.txt").read_text("utf-8")))
    Path(out).write_text("".join(parts), "utf-8")
    print(f"wrote {out}: {len(parts) - 1} components")


if __name__ == "__main__":
    main(sys.argv[1])
