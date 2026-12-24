"""Which paragraph a piece of text belongs to, as a tagged file states it."""
from __future__ import annotations

import re
from functools import cached_property

import pikepdf

from .rawpdf import DamagedPdf, next_token, parse_value, patch_dict, splice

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
        self.drawn = tuple      # gives the paths on the page
        self.flats: dict = {}   # angle -> those that are flat lines for text of it (flow)
        self.filled = tuple     # gives the boxes that are filled
        self.grounds: dict = {}     # angle -> how they lie for text of it (flow)
        self._blocks: dict = {}
        self._rows: dict = {}
        self._over: dict = {}
        self._steps = 100_000       # to look for entries; a damaged tree can lead in circles

    def same_block(self, a, b) -> bool:
        """Whether two tagged-content marks are in one paragraph, heading, list item or cell."""
        one = self._block(a)
        return one is not None and one == self._block(b)

    def apart(self, a, b) -> bool | None:
        """Whether two marks are in different blocks, or None if the file does not say."""
        one, other = self._block(a), self._block(b)
        return None if one is None or other is None else one != other

    def row(self, mark):
        """The table row that a mark is in, () if it is in no table, None if the file is silent."""
        if self._block(mark) is None:
            return None
        if mark not in self._rows:
            found: tuple = ()
            element = self._owners[mark[1]]
            for _ in range(20):
                if element is None or "/S" not in element:
                    break
                if self._kind(element) == "/TR" and element.is_indirect:
                    found = element.objgen
                    break
                element = element.get("/P")
            self._rows[mark] = found
        return self._rows[mark]

    def same_row(self, a, b) -> bool | None:
        """Whether two marks are in one row of a table, or None if the file does not say."""
        one, other = self.row(a), self.row(b)
        return None if one is None or other is None or not one and not other else one == other

    def over(self, mark) -> tuple:
        """The rows of a table that the cell of a mark reaches over, if the file says more than one."""
        return self.spanning(mark)[1]

    def spanning(self, mark) -> tuple[int, tuple]:
        """(the number of such a cell, the rows that it reaches over)."""
        if self._block(mark) is None:
            return 0, ()
        if mark not in self._over:
            self._over[mark] = 0, ()
            try:
                self._over[mark] = self._reach(self._owners[mark[1]])
            except (pikepdf.PdfError, AttributeError, KeyError, TypeError, ValueError):
                pass
        return self._over[mark]

    def _reach(self, element) -> tuple[int, tuple]:
        for _ in range(12):
            if element is None or "/S" not in element or self._kind(element) in ("/TD", "/TH"):
                break
            element = element.get("/P")
        if element is None or "/S" not in element or not element.is_indirect or (
                n := row_span(element)) < 2:
            return 0, ()
        row = element.P
        kids = row.P.get("/K")
        self._steps -= len(kids)
        if self._steps < 0 or not row.is_indirect:
            return 0, ()
        rows = [k.objgen for k in kids if isinstance(k, pikepdf.Dictionary) and k.is_indirect
                and "/S" in k and self._kind(k) == "/TR"]
        at = rows.index(row.objgen)
        return element.objgen[0], tuple(rows[at:at + n])

    def _kind(self, element) -> str:
        """What an element is, with names of the file's own put into the usual ones."""
        roles, kind = self._pdf.Root.StructTreeRoot.get("/RoleMap", {}), str(element.S)
        for _ in range(5):
            if kind in _INLINE or kind in _RUNNING or kind not in roles:
                break
            kind = str(roles[kind])
        return kind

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
        for _ in range(12):
            if element is None or "/S" not in element:
                return None
            kind = self._kind(element)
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


def row_span(cell) -> int:
    """How many rows a table cell reaches over."""
    says = cell.get("/A")
    for a in says if isinstance(says, pikepdf.Array) else (says,):
        if isinstance(a, pikepdf.Dictionary) and "/RowSpan" in a:
            return int(a.RowSpan)
    return 1


def stretch(doc, work, cell: int, by: int):
    """Say in the tag of a cell over several rows that they are more, or fewer."""
    says = doc.pdf.get_object(cell, doc.gen(cell)).get("/A")
    listed = isinstance(says, pikepdf.Array)
    out = []
    for a in says if listed else (says,):
        text = b"%d" % a if isinstance(a, int) else a.unparse(resolved=isinstance(a, pikepdf.Dictionary))
        if isinstance(a, pikepdf.Dictionary) and "/RowSpan" in a:
            text = re.sub(rb"/RowSpan\s+\d+", b"/RowSpan %d" % (int(a.RowSpan) + by), text)
        out.append(text)
    work.objects[cell] = patch_dict(work.objects.get(cell) or doc.body(cell), {
        b"/A": b"[%s]" % b" ".join(out) if listed else out[0]})


def _streams(page) -> list[int]:
    contents = page.obj.get("/Contents")
    parts = [] if contents is None else (
        [contents] if isinstance(contents, pikepdf.Stream) else contents)
    return [s.objgen[0] for s in parts]


# ---------------------------------------------------------- copying and deleting tagged text

# What a copy can take along around its text. A table, a list or a chapter stays one.
_COPIED = _INLINE | _RUNNING | frozenset(("/TR", "/LI", "/Lbl", "/Div", "/NonStruct"))
_CELLS = frozenset(("/TD", "/TH", "/Lbl", "/LBody"))    # they are there even without any text
# True of the first text only, or of one element of a file only.
_LEFT_OUT = frozenset((b"/K", b"/P", b"/ID", b"/ActualText", b"/Alt", b"/E"))
_SAYS = (b"/ActualText", b"/Alt", b"/E", b"/T")     # what an element says about its text
MOST_STEPS = 300_000        # elements and marks that are looked at for one change
MOST_READ = 64 << 20        # bytes of them
_FAULTS = (pikepdf.PdfError, DamagedPdf, AttributeError, KeyError, TypeError, ValueError, IndexError,
           RecursionError)


def around(doc, work, lines) -> Part | None:
    """The part of the structure that lines of text make up. None if the file states none."""
    try:
        part = Part(doc, work, lines)
        return part if part.tops else None
    except _FAULTS:
        return None         # a broken structure says nothing


class Part:
    """The rows, paragraphs and cells of a page's structure that hold some of its text."""

    def __init__(self, doc, work, lines):
        self.doc, self.work, self.tops = doc, work, []
        self.steps, self.room = MOST_STEPS, MOST_READ
        self.read: dict[int, tuple] = {}
        self.inside: dict[int, list] = {}
        self.known: dict[int, bool] = {}
        self.page = doc.pdf.pages[work.page]
        self.streams, self.new = _streams(self.page), {}
        root, key = doc.pdf.Root.get("/StructTreeRoot"), self.page.obj.get("/StructParents")
        if root is None or key is None or any(len(doc.drawn_by.get(s, ())) > 1
                                              for s in self.streams):
            return
        self.list = self._entry((root.objgen[0], b"/ParentTree"), int(key))
        body, node = self._now(self.list)
        self.owners = [n.value if n.kind == "ref" else 0 for n in node.value]
        used = [int(n) for s in self.streams
                for n in re.findall(rb"/MCID\s*(\d{1,9})", work.bytes(s))]
        self.count = self.first = max(len(self.owners), max(used, default=-1) + 1)
        self.lines = lines
        self.marks = {op.mcid[1] for line in lines for op in line.ops
                      if op.mcid and op.mcid[0] in self.streams and self._owner(op.mcid[1])}
        # A cell without any text does not keep its row from being complete.
        self.seen = {op.mcid[1] for line in work.pt.lines if line.text.strip() for op in line.ops
                     if op.mcid and op.mcid[0] in self.streams}
        self.roles = root.get("/RoleMap", {})
        tops = list(dict.fromkeys(self._top(self._owner(m)) for m in sorted(self.marks)))
        self.tops = [t for t in tops if not self._within(t, set(tops) - {t})] \
            if len(tops) > 1 else tops

    # -- reading

    def _spend(self, steps: int):
        self.steps -= steps
        if self.steps < 0 or self.room < 0:
            raise ValueError("too much structure, or one that leads in circles")

    def _now(self, at) -> tuple[bytes, object]:
        """(an object as it is now, the value in it at the end of a path)."""
        num, *path = at
        body, known = self.work.objects.get(num), self.read.get(num)
        if known is None or body is not None and body is not known[0]:
            body = body or self.doc.body(num)
            self.room -= len(body)
            known = self.read[num] = body, parse_value(body, 0)
        self._spend(1)
        body, node = known
        for step in path:
            node = node.get(step) if isinstance(step, bytes) else node.value[step]
        return body, node

    def _follow(self, at):
        node = self._now(at)[1]
        while node is not None and node.kind == "ref":
            at = (node.value,)
            node = self._now(at)[1]     # this ends circles too, as every step is counted
        return at, node

    def _entry(self, tree: tuple, key: int, depth: int = 0):
        """Where the list of the elements of a page is: (object, path in it)."""
        tree = self._follow(tree)[0]
        at, nums = self._follow((*tree, b"/Nums"))
        if nums is not None:
            self._spend(len(nums.value))
            for i in range(0, len(nums.value) - 1, 2):
                if nums.value[i].value == key:
                    return self._follow((*at, i + 1))[0]
            return None
        at, kids = self._follow((*tree, b"/Kids"))
        for i in range(len(kids.value)):
            limits = self._follow((*at, i))[1].get(b"/Limits")
            if limits is not None and limits.kind == "array" and len(limits.value) == 2 and not (
                    limits.value[0].value <= key <= limits.value[1].value):
                continue
            if depth < 20 and (found := self._entry((*at, i), key, depth + 1)):
                return found
        return None

    def _held(self, num: int):
        """What an element holds: a list, or the only thing in it."""
        at, node = (num, b"/K"), self._now((num, b"/K"))[1]
        if node is not None and node.kind == "ref":
            other, value = self._follow(at)
            if value is not None and value.kind == "array":
                return other, value
        return at, node

    def _owner(self, mark: int) -> int:
        return self.owners[mark] if mark < len(self.owners) else 0

    def _role(self, num: int) -> str:
        kind = str(self.doc.pdf.get_object(num, self.doc.gen(num)).S)
        for _ in range(5):
            if kind in _COPIED or kind not in self.roles:
                break
            kind = str(self.roles[kind])
        return kind

    def _kids(self, num: int) -> list:
        """[(element number or 0, mark or None)] of what an element holds, in order.

        A mark of -1 stands for anything else, such as text on another page.
        """
        if num in self.inside:
            return self.inside[num]
        kids, out = self._held(num)[1], []
        kids = () if kids is None else kids.value if kids.kind == "array" else (kids,)
        self._spend(len(kids))
        for kid in kids:
            if kid.kind == "num":
                out.append((0, int(kid.value) if self._here(num) else -1))
                continue
            at = kid.value if kid.kind == "ref" else 0
            body, value = self._now((at,)) if at else (b"", kid)
            if value.kind != "dict":
                continue            # it was deleted
            if value.get(b"/MCID") is not None:
                own = value.get(b"/Pg")
                here = own.value == self.page.obj.objgen[0] if own else self._here(num)
                out.append((0, int(value.get(b"/MCID").value) if here else -1))
            elif value.get(b"/Obj") is None:
                above = value.get(b"/P")
                # Only what says that it belongs here does. Everything else is not ours to delete.
                mine = at and value.get(b"/S") is not None and above is not None \
                    and above.kind == "ref" and above.value == num \
                    and body[value.end:].lstrip()[:6] != b"stream"
                out.append((at, None) if mine else (0, -1))
        self.inside[num] = out
        return out

    def _here(self, num: int) -> bool:
        """Whether plain numbers in an element are marks of this page."""
        page = self._now((num, b"/Pg"))[1]
        return page is None or page.value == self.page.obj.objgen[0]

    def _whole(self, num: int, depth: int = 0) -> bool:
        """Whether all the text of an element is among the lines."""
        if num not in self.known:
            self.known[num] = depth < 40 and all(
                self._whole(kid, depth + 1) if kid else mark in self.marks or 0 <= mark
                and mark not in self.seen for kid, mark in self._kids(num))
        return self.known[num]

    def _parent(self, num: int) -> int:
        return self._now((num, b"/P"))[1].value

    def _within(self, num: int, others: set) -> bool:
        """Whether an element stands in one of some others."""
        for _ in range(40):
            above = self._now((num, b"/P"))[1]
            if above is None or above.kind != "ref":
                return False
            num = above.value
            if num in others:
                return True
        return False

    def _top(self, num: int) -> int:
        for _ in range(12):
            above = self._parent(num)
            if not self._whole(num) or self._role(above) not in _COPIED or not self._whole(above):
                break
            num = above
        return num

    # -- a copy

    def open(self, mark) -> bytes:
        """The instruction that opens the tag of a copy of text, or nothing."""
        if not mark or mark[1] not in self.marks or mark[0] not in self.streams:
            return b""
        number, self.count = self.count, self.count + 1
        self.new.setdefault(mark[1], []).append(number)
        return b"%s<</MCID %d>>BDC" % (self._kinds.get(mark, b"/Span"), number)

    @cached_property
    def _kinds(self) -> dict:
        """The names of the page's tags by their marks."""
        out = {}
        for sid, start, end in self.work.scene.tags:
            data = self.work.bytes(sid)
            if sid in self.streams and (m := re.search(rb"/MCID\s*(\d{1,9})", data[start:end])):
                kind, a, b = next_token(data, start)
                if kind == "name":
                    out[sid, int(m[1])] = data[a:b]
        return out

    def copied(self):
        """Give the copies elements of their own, behind those of the originals."""
        if not self.new:
            return
        self.free = max(self.doc.next_number(), max(self.work.objects, default=0) + 1)
        self.owns: dict[int, int] = {}
        by: dict[int, list] = {}
        for top in self.tops:
            by.setdefault(self._parent(top), []).append(top)
        for above, tops in by.items():
            refs = [self._clone(top, above) for top in tops]
            at, kids = self._held(above)
            body = self._now(at)[0]
            new = b"".join(b" %d 0 R" % r for r in refs)
            if kids.kind == "array":
                last = max(k.end for k in kids.value if k.kind == "ref" and k.value in tops)
                self.work.objects[at[0]] = splice(body, [(last, last, new)])
            else:
                self.work.objects[at[0]] = splice(body, [
                    (kids.start, kids.end, b"[" + body[kids.start:kids.end] + new + b"]")])
        body, node = self._now(self.list)
        text = b" null" * (self.first - len(self.owners)) + b"".join(
            b" %d 0 R" % self.owns[n] for n in range(self.first, self.count))
        self.work.objects[self.list[0]] = splice(body, [(node.end - 1, node.end - 1, text)])
        self.inside.clear()
        self.known.clear()

    def _clone(self, num: int, above: int) -> int:
        """Copy an element with those in it, for the text that was copied. Returns its number."""
        mine, self.free = self.free, self.free + 1
        body, node = self._now((num,))
        kids = []
        for kid, mark in self._kids(num):
            # The cell that reaches over the new row as well is there already.
            if kid and (self._holds(kid) or self._role(kid) in _CELLS and row_span(
                    self.doc.pdf.get_object(kid, self.doc.gen(kid))) < 2):
                kids.append(b"%d 0 R" % self._clone(kid, mine))
            for number in self.new.get(mark, ()) if not kid else ():
                self.owns[number] = mine
                kids.append(b"%d" % number if self._now((num, b"/Pg"))[1] is not None else
                            b"<</Type/MCR/Pg %d %d R/MCID %d>>" % (*self.page.obj.objgen, number))
        keep = b"".join(k.value + b" " + body[v.start:v.end] for k, v in node.value
                        if k.value not in _LEFT_OUT)
        gen = 0 if above >= self.doc.next_number() else self.doc.gen(above)
        self.work.objects[mine] = b"<<%s/P %d %d R/K[%s]>>" % (keep, above, gen, b" ".join(kids))
        return mine

    def _holds(self, num: int, depth: int = 0) -> bool:
        self._spend(1)
        return depth < 40 and any(self._holds(kid, depth + 1) if kid else mark in self.new
                                  for kid, mark in self._kids(num))

    # -- a deletion

    def deleted(self) -> bool:
        """Take the elements of deleted text out, as far as nothing else is in them.

        Returns whether the file still says that text somewhere, to read it aloud.
        """
        by: dict[int, list] = {}
        for top in self.tops:
            if self._whole(top):
                by.setdefault(self._parent(top), []).append(top)
        around = {n: None for top in self.tops for n in (top, *self._above(top))}
        said = {n: self._whole(n) for n in around if self._says(n)}
        marks: set = set()
        for above, tops in by.items():
            at, kids = self._held(above)
            listed = kids.value if kids is not None and kids.kind == "array" else []
            gone = [k for k in listed if k.kind == "ref" and k.value in set(tops)]
            if len(gone) == len(listed):
                gone = gone[:-1]        # an element that holds nothing is not allowed
            if gone:
                self.work.objects[at[0]] = splice(self._now(at)[0], [
                    (k.start, k.end, b"") for k in gone])
            for top in tops:
                if any(k.value == top for k in gone):
                    marks |= self._forget(top)
                else:
                    self._hush(top)
        if marks:
            body, node = self._now(self.list)
            self.work.objects[self.list[0]] = splice(body, [
                (n.start, n.end, b"null") for i, n in enumerate(node.value) if i in marks])
        for num, whole in said.items():
            if whole and self.work.objects.get(num) != b"null":
                self._hush(num, False)
        words = [ln.text.strip() for ln in self.lines if len(ln.text.strip()) > 3]
        return any(w in text for n, whole in said.items() if not whole
                   for text in self._says(n) for w in words)

    def _above(self, num: int) -> list[int]:
        """The elements that an element stands in."""
        out: list[int] = []
        for _ in range(40):
            above = self._now((num, b"/P"))[1]
            if above is None or above.kind != "ref" or above.value in out:
                break
            num = above.value
            if self._now((num, b"/S"))[1] is None:
                break               # the root of the structure
            out.append(num)
        return out

    def _says(self, num: int) -> list[str]:
        """What an element says about its text."""
        node = self._now((num,))[1]
        if node.kind != "dict" or all(node.get(k) is None for k in _SAYS):
            return []
        element = self.doc.pdf.get_object((num, self.doc.gen(num)))
        return [str(element.get(k.decode())) for k in _SAYS if k.decode() in element]

    def _hush(self, num: int, deep: bool = True):
        """Take out what an element says about text that is gone, and what those in it say."""
        body, node = self._now((num,))
        if node.kind != "dict":
            return
        if keys := [k for k in _SAYS if node.get(k) is not None]:
            self.work.objects[num] = splice(body, [(node.start, node.end, patch_dict(
                body[node.start:node.end], dict.fromkeys(keys)))])
        for kid, _ in self._kids(num) if deep else ():
            if kid:
                self._hush(kid)

    def _forget(self, num: int) -> set:
        marks = set()
        for kid, mark in self._kids(num):
            marks |= self._forget(kid) if kid else {mark}
        self.work.objects[num] = b"null"
        return marks
