"""Build the Windows release files, the same way on any computer and on GitHub Actions.

    python tools/build_windows.py                 zip, installer and SHA256SUMS.txt in dist/
    python tools/build_windows.py --no-installer  only the zip (Inno Setup is not needed)

Needs:  pip install . pyinstaller   and, for the installer, Inno Setup 6. A release is built from the
exact packages in tools/release-requirements.txt.
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get("SAMESAMEPDF_BUILD_DIR", ROOT))
BUILD, DIST = OUT / "build", OUT / "dist"
APP = BUILD / "app" / "SameSamePDF"
PORTABLE = "; SameSamePDF keeps its settings here while this file exists.\r\n"


def version() -> str:
    text = (ROOT / "src/samesamepdf/__init__.py").read_text("utf-8")
    return re.search(r'__version__ = "([^"]+)"', text).group(1)


def version_info(ver: str) -> str:
    """What Windows shows under Properties, Details."""
    n = tuple([int(x) for x in re.findall(r"\d+", ver)][:3] + [0])
    about = {"CompanyName": "Akhil Dara", "FileDescription": "SameSamePDF", "FileVersion": ver,
             "LegalCopyright": "Copyright (c) 2026 Akhil Dara. GNU AGPL v3.0.",
             "ProductName": "SameSamePDF", "ProductVersion": ver}
    rows = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in about.items())
    return (f"VSVersionInfo(ffi=FixedFileInfo(filevers={n}, prodvers={n}), kids=["
            f"StringFileInfo([StringTable('040904B0', [{rows}])]), "
            "VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n")


def run(*cmd, **kw):
    print(">", *cmd, flush=True)
    return subprocess.run([str(c) for c in cmd], check=True, cwd=ROOT, **kw)


def inno_setup() -> str:
    places = [Path(os.environ[k], *more, "Inno Setup 6", "ISCC.exe") for k, more in (
        ("ProgramFiles(x86)", ()), ("ProgramFiles", ()), ("LOCALAPPDATA", ("Programs",)))
        if k in os.environ]
    found = shutil.which("iscc") or next((str(p) for p in places if p.is_file()), None)
    if not found:
        raise SystemExit("Inno Setup 6 was not found. Install it, or use --no-installer.")
    return found


def try_app() -> None:
    """The command line answers, and the app opens its window."""
    said = run(APP / "samesamepdf-cli.exe", "--version", capture_output=True, text=True).stdout
    if version() not in said:
        raise SystemExit(f"samesamepdf-cli.exe said {said!r}")
    run(sys.executable, "tools/window_title.py", APP / "SameSamePDF.exe", "SameSamePDF")


def pack(name: str) -> Path:
    path = DIST / f"{name}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(p for p in APP.rglob("*") if p.is_file()):
            z.write(f, Path(name, f.relative_to(APP)))
        z.writestr(f"{name}/portable.ini", PORTABLE)
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-installer", action="store_true", help="make only the zip")
    args = ap.parse_args()
    ver, start = version(), time.time()
    BUILD.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(parents=True, exist_ok=True)
    info = BUILD / "version_info.txt"
    info.write_text(version_info(ver), "utf-8")
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", BUILD / "app",
        "--workpath", BUILD / "work", "samesamepdf.spec",
        env={**os.environ, "SAMESAMEPDF_VERSION_FILE": str(info)})
    shutil.copy(ROOT / "LICENSE", APP / "LICENSE.txt")
    shutil.copy(ROOT / "installer/README.txt", APP / "README.txt")
    run(sys.executable, "tools/third_party_licenses.py", APP / "THIRD-PARTY-LICENSES.txt")
    try_app()

    made = [pack(f"SameSamePDF-{ver}-windows-x64")]
    if not args.no_installer:
        run(inno_setup(), "/Qp", f"/DAppVersion={ver}", f"/DSourceDir={APP}", f"/O{DIST}",
            "installer/samesamepdf.iss")
        made.append(DIST / f"SameSamePDF-{ver}-setup.exe")
    sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in made)
    (DIST / "SHA256SUMS.txt").write_text(sums, "utf-8", newline="\n")
    for p in made:
        print(f"{p.name}: {p.stat().st_size / 1e6:.0f} MB")
    print(f"done in {time.time() - start:.0f} s")


if __name__ == "__main__":
    main()
