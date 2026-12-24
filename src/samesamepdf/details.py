"""What follows from what is in a file: its pages, their size, its fonts and the like.

Nothing in the file says these, so they are only shown. What it does say about itself, such as its
version, is with the metadata.
"""
from __future__ import annotations

import re
from collections import Counter

import pikepdf

from .rawpdf import DamagedPdf, RawFile

PAPERS = {(842, 1191): "A3", (595, 842): "A4", (420, 595): "A5", (298, 420): "A6",
          (612, 792): "Letter", (612, 1008): "Legal", (792, 1224): "Tabloid"}
_SUBSET = re.compile(r"[A-Z]{6}\+")
SIZES = 3           # different page sizes that are listed
FAULTS = (pikepdf.PdfError, ValueError, TypeError, KeyError, AttributeError, IndexError,
          OverflowError, NotImplementedError, RuntimeError, RecursionError)


def _text(value) -> str:
    return str(value).encode("utf-8", "replace").decode("utf-8")


def file_size(n: int) -> str:
    """In the units that Windows Explorer uses, and to the byte."""
    if n < 1024:
        return f"{n} bytes"
    size, unit = (n / 1024, "KB") if n < 1024 ** 2 else (n / 1024 ** 2, "MB")
    return f"{size:.{0 if size >= 100 else 1}f} {unit} ({n:,} bytes)"


def paper(w: float, h: float, unit: str = "mm") -> str:
    """The size of a page in points, by name if it has one, and as it would be measured."""
    name = next((n for (a, b), n in PAPERS.items()
                 if abs(min(w, h) - a) < 3 and abs(max(w, h) - b) < 3), "")
    if name and w > h:
        name += " landscape"
    size = f"{w / 72:.4g} × {h / 72:.4g} in" if unit == "in" else f"{w:.6g} × {h:.6g} pt" \
        if unit == "pt" else f"{w * 25.4 / 72:.0f} × {h * 25.4 / 72:.0f} mm"
    return f"{name}, {size}" if name else size


def _turned(page) -> bool:
    node = page.obj
    for _ in range(50):         # it can be said for a whole group of pages
        if "/Rotate" in node:
            return int(node["/Rotate"]) % 180 == 90
        if "/Parent" not in node:
            break
        node = node["/Parent"]
    return False


def _page_sizes(pdf, unit: str) -> str:
    from .document import visible
    seen = Counter()
    for page in pdf.pages:
        try:
            x0, y0, x1, y1 = visible(page)
            scale = float(page.obj.get("/UserUnit", 1))
            w, h = (x1 - x0) * scale, (y1 - y0) * scale
            seen[paper(*((h, w) if _turned(page) else (w, h)), unit)] += 1
        except FAULTS:
            continue
    if len(seen) < 2:
        return next(iter(seen), "")
    out = [f"{size} ({n:,} page{'s' * (n != 1)})" for size, n in seen.most_common(SIZES)]
    more = len(seen) - SIZES
    return "; ".join(out) + (f"; {more} other size{'s' * (more != 1)}" if more > 0 else "")


def _fonts(pdf) -> str:
    names = set()
    for o in pdf.objects:
        if isinstance(o, pikepdf.Dictionary) and "/BaseFont" in o:
            names.add(_SUBSET.sub("", _text(o["/BaseFont"])[1:]).replace(",", " "))
    return ", ".join(sorted(names, key=str.casefold))


def _encrypted(pdf) -> str:
    return f"Yes, {pdf.encryption.bits}-bit" if pdf.is_encrypted else "No"


def _form(pdf) -> str:
    form = pdf.Root.get("/AcroForm")
    return "Yes" if form is not None and (len(form.get("/Fields", [])) or "/XFA" in form) else ""


def _scripts(pdf) -> str:
    names, first = pdf.Root.get("/Names"), pdf.Root.get("/OpenAction")
    return "Yes" if names is not None and "/JavaScript" in names or \
        isinstance(first, pikepdf.Dictionary) and first.get("/S") == "/JavaScript" else ""


def fast_web_view(data: bytes) -> str:
    """Whether a browser can show the first page early. A change of the file's length ends that."""
    head = data[:2048]
    m = re.search(rb"/L\s+(\d+)", head) if b"/Linearized" in head else None
    return "Yes" if m and int(m[1]) == len(data) else "No"


def earlier_versions(data: bytes) -> int:
    """How many older states of itself a file still holds, each with something that changed later."""
    try:
        return RawFile(data).older_states()
    except DamagedPdf:
        return 0


def of_pdf(pdf, unit: str = "mm") -> dict[str, str]:
    """What an open PDF says, as far as it can be read. What the file does not have is left out."""
    out = {}
    for name, find in (
            ("Pages", lambda p: f"{len(p.pages):,}"), ("Page size", lambda p: _page_sizes(p, unit)),
            ("Extension level", lambda p: str(p.extension_level or "")), ("Fonts", _fonts),
            ("Encrypted", _encrypted), ("Form fields", _form),
            ("Attachments", lambda p: str(len(p.attachments) or "")), ("JavaScript", _scripts)):
        try:
            value = find(pdf)
        except FAULTS:
            continue
        if value:
            out[name] = value
    return out


def listed(facts: dict[str, str], data: bytes) -> list[tuple[str, str]]:
    """In the order they are shown, together with what depends on the bytes of the file."""
    every = facts | {"File size": file_size(len(data)), "Fast web view": fast_web_view(data)}
    if n := earlier_versions(data):
        every["Earlier versions"] = f"{n:,}, still in the file"
    order = ("Pages", "Page size", "File size", "Earlier versions", "Fonts", "Extension level",
             "Fast web view",
             "Encrypted", "Form fields", "Signatures", "Attachments", "JavaScript")
    return [(k, every[k]) for k in order if k in every]
