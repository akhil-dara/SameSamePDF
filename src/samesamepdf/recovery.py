"""Unsaved changes, kept on this computer until they are saved or discarded.

A crash or a power cut would lose them otherwise. Only what differs from the PDF is kept: the
objects that changed and the list of changes. It is JSON, so reading it back runs no code.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from functools import partial
from numbers import Integral, Real
from pathlib import Path

FORMAT = 1
MOST_BYTES = 256 << 20      # of changed objects; keeping more would take too long


class Gone(Exception):
    """The PDF that the changes belong to is not there any more, or not as it was."""


@dataclass(frozen=True)
class Note:
    """What is kept for one PDF: the file with the changes, and what its first line says."""
    file: Path
    path: Path
    when: float
    digest: str
    repaired: bool
    seen: tuple | None
    stamped: str = ""

    @property
    def original(self) -> Path:
        """A copy of the PDF as it was opened, for when the file itself is not that any more."""
        return self.file.with_suffix(".pdf")


# -- values

def _functions() -> dict:
    """What a step may do again. Nothing else in a note is ever called."""
    from . import document as d
    from . import metadata as m
    return {f.__name__: f for f in (d._type_again, d._flow_again, d._style_again, d._match_again,
                                    d._arrange_again, m.change)}


def _pack(v):
    from .document import Match
    from .metadata import Property, element_text
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, (Integral, Real)):
        return int(v) if isinstance(v, Integral) else float(v)
    if isinstance(v, (bytes, bytearray)):
        return {"bytes": base64.b64encode(v).decode()}
    if isinstance(v, tuple):
        return {"tuple": [_pack(x) for x in v]}
    if isinstance(v, list):
        return [_pack(x) for x in v]
    if isinstance(v, dict):
        return {"dict": [[_pack(k), _pack(x)] for k, x in v.items()]}
    if isinstance(v, Match):
        return {"match": _pack(asdict(v))}
    if isinstance(v, Property):
        return {"property": [v.name, v.text, v.kind, element_text(v.element), v.address]}
    if isinstance(v, partial) and not v.args and _functions().get(v.func.__name__) is v.func:
        return {"again": [v.func.__name__, _pack(v.keywords)]}
    raise TypeError(f"{type(v).__name__} cannot be kept")


def _unpack(v):
    from .document import Match
    from .metadata import Property, element_of
    if isinstance(v, list):
        return [_unpack(x) for x in v]
    if not isinstance(v, dict):
        return v
    (kind, x), = v.items()
    if kind == "bytes":
        return base64.b64decode(x, validate=True)
    if kind == "tuple":
        return tuple(_unpack(y) for y in x)
    if kind == "dict":
        return {_unpack(k): _unpack(y) for k, y in x}
    if kind == "match":
        return Match(**_unpack(x))
    if kind == "property":
        name, text, how, element, address = x
        return Property(name, text, how, element_of(element), address)
    if kind == "again":
        return partial(_functions()[x[0]], **_unpack(x[1]))
    raise ValueError(f"unknown value {kind}")


def _not_again(doc):
    from .edit import EditError
    raise EditError("The program was closed since, and one of the changes can only be undone "
                    "together with the others. Undo removes all of them.")


def _pack_arranged(state) -> list:
    """For pages where something was moved: how the file differed then, and what each line was."""
    now, out = state.changes.objects, []
    for page, (lines, then) in state.arranged.items():
        out.append([page, [_pack(ln.place) for ln in lines],
                    _pack({n: b for n, b in then.objects.items() if now.get(n) != b}),
                    [n for n in now if n not in then.objects]])
    return out


def _unpack_arranged(kept: list, data: bytes, state) -> dict:
    from .document import Document, Snapshot
    from .rawpdf import Changes
    out = {}
    for page, places, other, missing in kept:
        objects = {n: b for n, b in state.changes.objects.items() if n not in missing}
        then = Changes({**objects, **_unpack(other)})
        doc = Document(data)
        doc.signed_ok = True
        doc.adopt(Snapshot(then))
        lines = doc.page_text(page).lines
        if len(lines) != len(places):
            raise ValueError("the lines of a page are not those that were kept")
        for line, place in zip(lines, places):
            line.place = _unpack(place)
        out[page] = lines, then
    return out


def _pack_step(step) -> list:
    try:
        again = _pack(step.again)
    except TypeError:
        again = None
    return [step.kind, step.label, again, step.page, _pack(step.place), step.before, step.after,
            step.align]


def _unpack_step(v: list):
    from .document import Step
    kind, label, again, page, place, before, after, align = v
    return Step(kind, label, _unpack(again) or _not_again, page, _unpack(place), before, after,
                align)


# -- notes

def write(file: Path, doc, state, digest: str = "") -> str:
    """Keep the changes of a state of a document. Returns the digest of its original.

    The state is given because this can run beside the window, where the document moves on.
    """
    from .document import write_file
    changes = state.changes
    if sum(map(len, changes.objects.values())) > MOST_BYTES:
        return digest
    digest = digest or hashlib.sha256(doc.base).hexdigest()
    copy = file.with_suffix(".pdf")
    if (doc.repaired or doc.saved_as) and not copy.exists():
        write_file(copy, doc.base)
    head = {"format": FORMAT, "path": str(doc.path.absolute()), "when": time.time(),
            "digest": digest, "repaired": doc.repaired, "seen": doc.seen,
            "stamped": doc.stamped and doc.stamped.isoformat()}
    body = {"objects": _pack(changes.objects), "trailer": _pack(changes.trailer),
            "version": changes.version,
            "touched": _pack(state.touched), "label": state.label,
            "arranged": _pack_arranged(state), "frames": _pack(state.frames),
            "dates_set": state.dates_set, "steps": [_pack_step(s) for s in state.steps]}
    write_file(file, (json.dumps(head) + "\n" + json.dumps(body) + "\n").encode())
    return digest


def read(file: Path) -> Note | None:
    """The first line of a note, or None if the file is not one."""
    try:
        with open(file, "rb") as f:
            head = json.loads(f.readline(1 << 20))
        if head["format"] != FORMAT:
            return None
        return Note(file, Path(head["path"]), float(head["when"]), str(head["digest"]),
                    bool(head["repaired"]), tuple(head["seen"]) if head["seen"] else None,
                    head["stamped"] or "")
    except (OSError, ValueError, KeyError, TypeError):
        return None


def restore(note: Note):
    """The document with its unsaved changes. Raises Gone if they do not fit the file now."""
    from .document import Document, Snapshot
    from .rawpdf import Changes
    data = None
    for place in (note.original, note.path):
        try:
            data = place.read_bytes()
        except OSError:
            continue
        if hashlib.sha256(data).hexdigest() == note.digest:
            break
        data = None
    if data is None:
        raise Gone(f"{note.path.name} is not there any more, or it was changed after that, so the "
                   "unsaved changes no longer fit it.")
    with open(note.file, "rb") as f:
        f.readline()
        body = json.loads(f.readline())
    state = Snapshot(Changes(_unpack(body["objects"]), _unpack(body["trailer"]),
                             body.get("version", "")),
                     _unpack(body["touched"]), body["label"], body["dates_set"],
                     tuple(_unpack_step(s) for s in body["steps"]))
    state = replace(state, arranged=_unpack_arranged(body.get("arranged", []), data, state),
                    frames=_unpack(body.get("frames", {"dict": []})))
    doc = Document(data, str(note.path))
    doc.repaired, doc.seen, doc.signed_ok = note.repaired, note.seen, True
    doc.stamped = datetime.fromisoformat(note.stamped) if note.stamped else None
    doc.adopt(state)
    try:
        same = note.path.read_bytes() == data
    except OSError:
        same = False
    if not same:            # it was saved in between, so what was opened first is not on the disk
        doc.saved_state = Snapshot(Changes(version="another"))      # equal to no real state
    return doc


def remove(file: Path):
    """Delete a note and what belongs to it."""
    for f in (file, file.with_suffix(".pdf")):
        f.unlink(missing_ok=True)
