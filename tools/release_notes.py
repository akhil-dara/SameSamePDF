"""Write this version's section of CHANGELOG.md to a file, for the text of its release.

    python tools/release_notes.py <output-file>
"""
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(out: str) -> None:
    code = (ROOT / "src/samesamepdf/__init__.py").read_text("utf-8")
    ver = re.search(r'__version__ = "([^"]+)"', code).group(1)
    ref = os.environ.get("GITHUB_REF", "")
    if ref.startswith("refs/tags/") and ref != f"refs/tags/v{ver}":
        raise SystemExit(f"{ref} does not match version {ver} in src/samesamepdf/__init__.py")
    log = (ROOT / "CHANGELOG.md").read_text("utf-8")
    found = re.search(rf"^## {re.escape(ver)}\b[^\n]*\n(.*?)(?=^## |\Z)", log, re.M | re.S)
    if not found:
        raise SystemExit(f"CHANGELOG.md has no section for {ver}")
    Path(out).write_text(found.group(1).strip() + "\n", "utf-8")
    print(f"release notes for {ver}")


if __name__ == "__main__":
    main(sys.argv[1])
