"""Command line for batch work and scripts."""
from __future__ import annotations

import argparse
import glob
import io
import json
import sys
from pathlib import Path

import pikepdf

from . import __version__, details
from . import metadata as M
from .content import EditError
from .document import Document, ReadOnly, write_file
from .rawpdf import DamagedPdf
from .verify import compare


def _plain(text) -> str:
    """Text from a file, without the characters that would move the cursor or change colors."""
    return "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in str(text))


def _target(args, path: Path) -> Path:
    if args.out_dir:
        Path(args.out_dir).mkdir(parents=True, exist_ok=True)
        return Path(args.out_dir) / path.name
    return Path(args.output) if args.output else path


def _finish(args, doc, path):
    if args.dry_run:
        old, new = M.read_pdf(doc.base), M.read(doc)
        def said(info, xmp, neither):
            value = next((v for v in (info or None, xmp or None, info, xmp) if v is not None), None)
            return neither if value is None else value or "(empty)"
        for i in M.import_plan(old, new):
            if i.differs:
                print(_plain(f"  {i.row.label}: {said(i.old_info, i.old_xmp, '(not set)')} -> "
                             f"{said(i.row.info, i.row.xmp, '(removed)')}"))
    elif doc.modified or _target(args, path) != path:
        print("  saved", doc.save(_target(args, path), args.mode, args.update_date))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="samesamepdf-cli", description="Read and change the metadata and text of PDF files.")
    ap.add_argument("--version", action="version", version=f"SameSamePDF {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    out = argparse.ArgumentParser(add_help=False)
    g = out.add_mutually_exclusive_group()
    g.add_argument("-o", "--output", help="output file (default: change the file itself)")
    g.add_argument("--out-dir", help="write results to this folder")
    out.add_argument("--dry-run", action="store_true", help="show changes, write nothing")
    out.add_argument("--mode", choices=("same", "append"), default="same",
                     help="same: keep the file's structure; append: add a revision")
    out.add_argument("--update-date", action="store_true",
                     help="set the modified date to now, if the file has one")
    out.add_argument("--keep-date", action="store_true", help=argparse.SUPPRESS)    # always so now

    p = sub.add_parser("show", help="print metadata, pages, size and version")
    p.add_argument("file")
    p = sub.add_parser("export", help="save metadata as a template")
    p.add_argument("file")
    p.add_argument("template")
    p = sub.add_parser("import", parents=[out], help="copy metadata from another PDF")
    p.add_argument("files", nargs="+")
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--fields", nargs="+", help="only these fields, for example Title Author")
    p.add_argument("--all", action="store_true",
                   help="every field, and remove those the source does not have")
    p = sub.add_parser("apply", parents=[out], help="apply a template")
    p.add_argument("template")
    p.add_argument("files", nargs="+")
    p = sub.add_parser("scrub", help="save a copy without metadata")
    p.add_argument("file")
    p.add_argument("-o", "--output", required=True)
    p = sub.add_parser("replace", parents=[out], help="replace text")
    p.add_argument("find")
    p.add_argument("replace")
    p.add_argument("files", nargs="+")
    p.add_argument("--match-case", action="store_true")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):     # older consoles cannot show every character
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if getattr(args, "files", None):
        args.files = [f for name in args.files for f in _expand(name)]
    if getattr(args, "output", None) and len(getattr(args, "files", [])) > 1:
        ap.error("--output takes one file; use --out-dir for several")
    if getattr(args, "out_dir", None):
        names = [Path(f).name.lower() for f in args.files]
        twice = sorted({n for n in names if names.count(n) > 1})
        if twice:
            ap.error(f"several files are called {twice[0]}, so one would replace the other in "
                     f"{args.out_dir}")

    failed = 0
    for name in getattr(args, "files", None) or [args.file]:
        path = Path(name)
        print(path)
        try:
            failed |= _run(args, path)
        except (M.MetadataError, ReadOnly, DamagedPdf, EditError, OSError) as exc:
            print(f"  error: {_plain(exc)}", file=sys.stderr)
            failed = 1
        except Exception as exc:        # one odd file must not end the work on the others
            print(f"  error: this file could not be processed ({type(exc).__name__}: "
                  f"{_plain(exc)[:200]})", file=sys.stderr)
            failed = 1
    return failed


def _expand(name: str) -> list[str]:
    """Windows shells pass *.pdf through as it is."""
    if any(c in name for c in "*?") and not Path(name).exists():
        return sorted(glob.glob(name)) or [name]
    return [name]


def _run(args, path: Path) -> int:
    if args.cmd == "scrub":
        data, rep = M.scrub(path.read_bytes())
        write_file(Path(args.output), data)
        print("  removed:", ", ".join(rep.removed) or "nothing")
        for r in rep.remaining:
            print("  still there:", _plain(r))
        for r in rep.kept:
            print("  kept:", _plain(r))
        return int(bool(rep.remaining))
    if args.cmd == "show":
        data = path.read_bytes()
        for r in M.rows(M.read_pdf(data), standard=False):
            print(_plain(f"  {r.label}: {r.info if r.info is not None else r.xmp}"
                         + (f"  [XMP differs: {r.xmp}]" if r.conflict else "")))
        with pikepdf.open(io.BytesIO(data)) as pdf:
            for name, value in details.listed(details.of_pdf(pdf), data):
                print(_plain(f"  {name}: {value}"))
        return 0
    doc = Document.open(path)
    if args.cmd == "export":
        text = json.dumps(M.export_template(M.read(doc)), indent=2, ensure_ascii=False)
        write_file(Path(args.template), text.encode())
        return 0
    status = 0
    if args.cmd == "import":
        source = M.read_pdf(Path(args.source).read_bytes())
        plan = M.import_plan(M.read(doc), source)
        want = {f.lower() for f in args.fields or ()}
        keys = [i.row.key for i in plan if (
            {i.row.key.lower(), i.row.label.lower()} & want if want
            else i.differs if args.all else i.default)]
        M.import_fields(doc, source, keys)
    elif args.cmd == "apply":
        M.apply_template(doc, M.load_template(args.template))
    elif args.cmd == "replace":
        said: dict = {}
        n, bad = doc.replace_all(args.find, args.replace, args.match_case, said=said)
        print(f"  replaced {n}")
        for note in said:
            print(_plain(f"  {note}"))
        for page, text, why in bad:
            print(_plain(f"  page {page + 1}{f', “{text[:50]}”' if text else ''}: {why}"))
        if n:
            rep = compare(doc.base, doc.output(args.mode), doc.state.touched,
                          shared=doc.shared_changes())
            print("  check:", "only the edited lines changed" if rep.clean else _plain(" ".join((
                f"{rep.outside} pixels changed elsewhere.", *rep.problems, *rep.unsure))))
            if rep.also:
                print("  also changed, because the text is shared: page",
                      ", ".join(str(p + 1) for p in rep.also))
            status = int(not rep.clean)
        status |= int(bool(bad))
    _finish(args, doc, path)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
