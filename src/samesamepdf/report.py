"""A record of what changed in a file, as one HTML page that needs nothing else."""
from __future__ import annotations

import hashlib
from datetime import datetime
from html import escape

STYLE = """body{font:15px/1.5 "Segoe UI",sans-serif;color:#17211f;max-width:60rem;margin:2rem auto;
padding:0 1rem}h1{font-size:1.5rem}h2{font-size:1.1rem;margin-top:2rem}table{border-collapse:collapse;
width:100%}th,td{text-align:left;vertical-align:top;padding:.45rem .6rem;border-bottom:1px solid
#d3dad9;overflow-wrap:anywhere}th{color:#53615e;font-weight:600}td:first-child{white-space:nowrap}
code{font:13px Consolas,monospace;overflow-wrap:anywhere}"""


def _table(head, rows) -> str:
    out = "<table><tr>" + "".join(f"<th>{escape(h)}</th>" for h in head) + "</tr>"
    for r in rows:
        out += "<tr>" + "".join(f"<td>{escape(str(v)) or '<i>nothing</i>'}</td>" for v in r) + "</tr>"
    return out + "</table>"


def page(before: tuple[str, bytes], after: tuple[str, bytes], summary: str, facts: list,
         text: list | None, metadata: list | None, problems: list, objects: list,
         layout: list = ()) -> str:
    """facts: (what, result); text: (page, before, after); metadata: (field, before, after);
    layout: (page, change, what it was about).

    text and metadata: None if they were not compared, which is not the same as no difference.
    """
    files = [(what, name, f"{len(data):,} bytes", hashlib.sha256(data).hexdigest())
             for what, (name, data) in (("Before", before), ("After", after))]
    parts = [f"<h1>What changed in {escape(after[0])}</h1><p>{escape(summary)}</p>",
             _table(("", "File", "Size", "SHA-256"), files), "<h2>Checks</h2>",
             _table(("Check", "Result"), facts)]
    if problems:
        parts += ["<h2>Problems</h2>", _table(("Problem",), [(p,) for p in problems])]
    for what, head, rows, same in (("Text", "Page", text, "All text reads the same."),
                                   ("Metadata", "Field", metadata, "All metadata is the same.")):
        parts += [f"<h2>{what}</h2>", _table((head, "Before", "After"), rows) if rows else
                  f"<p>{same if rows is not None else 'Not compared.'}</p>"]
    if layout:
        parts += ["<h2>Layout</h2>", _table(("Page", "Change", "About"), layout)]
    if objects:
        parts += ["<h2>Objects inside the file that changed</h2>",
                  f"<p>{', '.join(map(str, objects))}</p>"]
    when = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %z")
    parts.append(f"<p>Made by SameSamePDF on {when}.</p>")
    return (f'<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>What changed in '
            f"{escape(after[0])}</title><style>{STYLE}</style><body>{''.join(parts)}</body></html>")
