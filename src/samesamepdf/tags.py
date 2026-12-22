"""Which paragraph a piece of text belongs to, as a tagged file states it."""
from __future__ import annotations

import pikepdf

# Elements that stand inside a paragraph. Those around it are blocks.
_INLINE = frozenset(("/Span /Em /Strong /Sub /Link /Quote /Code /Reference /Note /BibEntry /Annot "
                     "/Ruby /RB /RT /RP /Warichu /WT /WP").split())
# Blocks whose text runs on from line to line. A section or a page says nothing about that.
_RUNNING = frozenset(("/P /H /H1 /H2 /H3 /H4 /H5 /H6 /Title /LBody /TD /TH /Caption /BlockQuote "
                      "/TOCI /FENote").split())


class Tags:
    """The structure of one page. It is read the first time somebody asks."""

    def __init__(self, pdf: pikepdf.Pdf, page: pikepdf.Page):
        self._pdf, self._page, self._owners = pdf, page, None
        self._blocks: dict = {}
        self._steps = 100_000       # to look for entries; a damaged tree can lead in circles

    def same_block(self, a, b) -> bool:
        """Whether two tagged-content marks are in one paragraph, heading, list item or cell."""
        one = self._block(a)
        return one is not None and one == self._block(b)

    def _block(self, mark):
        if mark not in self._blocks:
            try:
                self._blocks[mark] = self._find(mark)
            except (pikepdf.PdfError, AttributeError, KeyError, TypeError, ValueError):
                self._blocks[mark] = None       # a broken structure says nothing
        return self._blocks[mark]

    def _find(self, mark):
        root = self._pdf.Root.get("/StructTreeRoot")
        stream, number = mark
        if root is None or stream not in _streams(self._page):
            return None         # text inside a form has a numbering of its own
        if self._owners is None:
            key = self._page.obj.get("/StructParents")
            self._owners = [] if key is None else self._entry(root.ParentTree, int(key)) or []
        element = self._owners[number] if number < len(self._owners) else None
        roles = root.get("/RoleMap", {})
        for _ in range(12):
            if element is None or "/S" not in element:
                return None
            kind = str(element.S)
            for _ in range(5):          # names of its own that stand for the usual ones
                if kind in _INLINE or kind in _RUNNING or kind not in roles:
                    break
                kind = str(roles[kind])
            if kind not in _INLINE:
                return element.objgen if kind in _RUNNING and element.is_indirect else None
            element = element.get("/P")
        return None


    def _entry(self, node, key: int, depth: int = 0):
        """The value of a key in a number tree."""
        flat = node.get("/Nums")
        if flat is not None:
            self._steps -= len(flat)
            return next((flat[i + 1] for i in range(0, len(flat) - 1, 2)
                         if int(flat[i]) == key), None)
        for kid in node.get("/Kids", []) if depth < 20 else ():
            self._steps -= 1
            if self._steps < 0:
                return None
            lo, hi = kid.get("/Limits", (key, key))
            if int(lo) <= key <= int(hi):
                found = self._entry(kid, key, depth + 1)
                if found is not None:
                    return found
        return None


def _streams(page) -> list[int]:
    contents = page.obj.get("/Contents")
    parts = [] if contents is None else (
        [contents] if isinstance(contents, pikepdf.Stream) else contents)
    return [s.objgen[0] for s in parts]
