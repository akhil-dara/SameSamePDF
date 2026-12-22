"""Writes tools/release-requirements.txt: the exact packages, with checksums, that a release is built
from. Run it with the Python version and on the system that release.yml uses.

    python tools/lock_release.py [constraints.txt]
"""
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "tools" / "release-requirements.txt"


def main() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    wanted = project["project"]["dependencies"] + project["build-system"]["requires"]
    command = [sys.executable, "-m", "pip", "install", "--dry-run", "--ignore-installed", "--quiet",
               "--only-binary", ":all:", "--report", "-", *wanted, "pyinstaller"]
    if len(sys.argv) > 1:
        command += ["-c", sys.argv[1]]
    done = subprocess.run(command, check=True, stdout=subprocess.PIPE,
                          env={**os.environ, "PYTHONUTF8": "1"})
    report = json.loads(done.stdout)
    lines = [f"# Python {report['environment']['python_version']}, "
             f"{report['environment']['sys_platform']}. Written by tools/lock_release.py."]
    for item in sorted(report["install"], key=lambda i: i["metadata"]["name"].lower()):
        meta, digest = item["metadata"], item["download_info"]["archive_info"]["hashes"]["sha256"]
        lines.append(f"{meta['name']}=={meta['version']} --hash=sha256:{digest}")
    TARGET.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(lines) - 1} packages in {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
