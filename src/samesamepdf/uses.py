"""Who refers to an object of the file.

A picture that was deleted or replaced must not stay in the file, where somebody can find it.
One that something else still needs must not go. Both follow from counting references.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter

import pikepdf

from .content import clean_name
from .rawpdf import REFERENCE, DamagedPdf, take

MOST_FOLLOWED = 20_000      # objects that some others lead to
MOST_READ = 256 << 20       # bytes of page contents that are looked through for one change
MOST_IN_ONE = 64 << 20      # of them in one stream
MOST_LOOKED = 128 << 20     # bytes of page contents that are looked through to find who draws what
_END = rb"(?![^\x00\t\n\x0c\r ()<>\[\]{}/%])"
_DRAWS = re.compile(rb"(/[^\x00\t\n\x0c\r ()<>\[\]{}/%]*)[\x00\t\n\x0c\r ]+Do" + _END)
_WHOLE = (b"/Page", b"/Pages", b"/Catalog", b"/StructTreeRoot", b"/StructElem")


def refers_to(obj) -> Counter:
    """How often an object mentions others, by their numbers. Its data does not count."""
    said = obj.body if obj.stream is None else obj.body[:obj.stream[0]]
    return Counter(int(m[1]) for m in REFERENCE.finditer(said))


def mentions(doc, wanted) -> Counter:
    """How often the file, as it is now, refers to some objects."""
    wanted, ch = set(wanted), doc.state.changes
    out = doc.raw.mentions(wanted)
    for num in ch.objects:
        out.update({k: n for k, n in refers_to(doc.obj(num)).items() if k in wanted})
        if num in doc.raw.entries:
            out.subtract({k: n for k, n in refers_to(doc.raw.object(num)).items() if k in wanted})
    out.update(int(m[1]) for v in ch.trailer.values() if v for m in REFERENCE.finditer(v)
               if int(m[1]) in wanted)
    return out


def led_to(doc, roots) -> dict[int, Counter]:
    """What some objects refer to, what those refer to, and so on."""
    out, todo = {}, list(roots)
    while todo and len(out) < MOST_FOLLOWED:
        num = todo.pop()
        if num in out:
            continue
        out[num] = Counter()
        try:
            obj = doc.obj(num)
        except DamagedPdf:
            continue
        kind = obj.node.get(b"/Type") if obj.node.kind == "dict" else None
        if kind is None or obj.body[kind.start:kind.end] not in _WHOLE:
            out[num] = refers_to(obj)
            todo += out[num]
    return out


def unneeded(gone, counts: Counter, leads: dict) -> set[int]:
    """Some objects that go, and everything that only they refer to."""
    left, out, todo = Counter(counts), set(gone), list(gone)
    while todo:
        for num, n in leads.get(todo.pop(), {}).items():
            left[num] -= n
            if left[num] <= 0 and num not in out:
                out.add(num)
                todo.append(num)
    return out


class Drawing:
    """The content that each page draws, with the reusable blocks in it.

    This is found without reading the text of the pages, so that it does not take long.
    """

    def __init__(self, pdf):
        self.pdf, self.left = pdf, MOST_LOOKED
        self.pages: dict = {}       # (page, whether its content was looked at) -> numbers
        self.alike: dict = {}       # the same for all pages with one list of names and one content
        self.lists: dict = {}       # list of names -> the blocks in it
        self.calls: dict = {}       # block -> the names that it draws

    def may(self, page: int) -> frozenset:
        """All that is within reach of a page, whether it is drawn there or not."""
        return self._page(page, False)

    def on(self, page: int) -> frozenset:
        """What a page draws."""
        return self._page(page, True)

    def _page(self, page: int, look: bool) -> frozenset:
        if (page, look) not in self.pages:
            whole = self.pdf.pages[page]
            content = whole.obj.get("/Contents")
            parts = [s for s in (content if isinstance(content, pikepdf.Array) else [content])
                     if isinstance(s, pikepdf.Stream)]
            try:
                res = whole.resources
            except (AttributeError, KeyError):
                res = pikepdf.Dictionary()
            listed, place = self._listed(res, (page,))
            same = place, look and tuple(p.objgen for p in parts)
            if same not in self.alike:
                self.alike[same] = self._follow(self._called(parts) if look and listed else None,
                                                listed, place, look)
            self.pages[page, look] = self.alike[same].union(p.objgen[0] for p in parts)
        return self.pages[page, look]

    def _follow(self, called, listed: dict, place, look: bool) -> frozenset:
        """The blocks with these names, and those that they draw in turn. None: all in the list."""
        been, whole, todo = set(), set(), [(called, listed, place)]
        while todo:
            called, listed, place = todo.pop()
            if called is None:
                if place in whole:
                    continue
                whole.add(place)
            for name in listed if called is None else called & listed.keys():
                block, inner, at = listed[name], listed, place
                num = block.objgen[0]
                if "/Resources" in block:       # else its names are those of who draws it
                    inner, at = self._listed(block.Resources, num)
                if (num, at) not in been:
                    been.add((num, at))
                    if inner:
                        todo.append((self._called([block], num) if look else None, inner, at))
        return frozenset(num for num, _ in been)

    def _listed(self, res, place) -> tuple:
        """(blocks by their names, what tells this list from others)"""
        found = res.get("/XObject") if isinstance(res, pikepdf.Dictionary) else None
        if not isinstance(found, pikepdf.Dictionary):
            return {}, place
        if found.is_indirect or res.is_indirect:
            place = (found if found.is_indirect else res).objgen
        if place not in self.lists:
            each = ((name, found[name]) for name in found.keys())
            self.lists[place] = {name: x for name, x in each if isinstance(x, pikepdf.Stream)
                                 and x.get("/Subtype") == "/Form"}
        return self.lists[place], place

    def _called(self, parts, num=None) -> set | None:
        """The names of what some content draws, or None if that cannot be told."""
        if num is not None and num in self.calls:
            return self.calls[num]
        data, out = [], None
        try:
            for p in parts:
                data.append(take(p, min(self.left, MOST_IN_ONE)))
                self.left -= len(data[-1])
            out = {clean_name(m[1]) for m in _DRAWS.finditer(b"\n".join(data))}
        except (DamagedPdf, pikepdf.PdfError):
            pass
        if num is not None:
            self.calls[num] = out
        return out


class Places:
    """The pages, and some reusable blocks, that can draw certain things, and how often they do."""

    def __init__(self, doc, nums, blocks=()):
        self.doc, self.left = doc, MOST_READ
        self.listed = Counter()             # in how many lists of names each of them stands
        self.pages = {n: set() for n in nums}       # that draw it
        self.draws = {n: {} for n in nums}          # content stream -> how often it does
        self.parents: dict[int, set] = {}   # shared list -> what is known to use it
        self.lists = {n: set() for n in nums}       # the shared lists that each of them stands in
        self.unclear: set[int] = set()
        self._read: dict = {}
        known: dict = {}
        users = [(k, page.obj) for k, page in enumerate(doc.pdf.pages)]
        users += [(-num, doc.pdf.get_object((num, doc.gen(num)))) for num in blocks]
        for user, obj in users:
            res = obj.get("/Resources")
            found = res.get("/XObject") if res is not None else None
            if found is None:
                continue
            key = found.objgen if found.is_indirect else res.objgen if res.is_indirect else user
            if key not in known:
                known[key] = self._names(found, self.pages)
                self.listed.update({n: len(names) for n, names in known[key].items()})
            if known[key]:
                self._shared(user, res, found, known[key])
                self._drawn(user, obj, known[key])

    def _names(self, found, nums) -> dict[int, list]:
        """{thing: its names in a list}"""
        out: dict = {}
        for name in found.keys():
            num = found[name].objgen[0]
            if num in nums:
                out.setdefault(num, []).append(name)
        for name in found.keys() if out else ():
            x = found[name]
            if isinstance(x, pikepdf.Stream) and x.get("/Subtype") == "/Form" and "/Resources" not in x:
                # Such a block draws from the list of who draws it.
                if x.objgen not in self._read:
                    self._read[x.objgen] = self._look([x])
                called = self._read[x.objgen]
                self.unclear |= {n for n, names in out.items()
                                 if called is None or any(name in names for _, name in called)}
        return out

    def _shared(self, user: int, res, found, names):
        holder = -user if user < 0 else self.doc.holder(user)
        for obj, parent in ((res, holder), (found, res.objgen[0] if res.is_indirect else holder)):
            if obj.is_indirect:
                self.parents.setdefault(obj.objgen[0], set()).add(parent)
                for num in names:
                    self.lists[num].add(obj.objgen[0])

    def _drawn(self, user: int, obj, names):
        content = obj if user < 0 else obj.get("/Contents")
        parts = [] if content is None else list(content) if isinstance(content, pikepdf.Array) \
            else [content]
        ids = tuple(p.objgen for p in parts)
        if ids not in self._read:
            self._read[ids] = self._look(parts)
        if self._read[ids] is None:
            self.unclear |= names.keys()
            return
        for num, called in names.items():
            for (part, name), n in self._read[ids].items():
                if name in called:
                    into = self.draws[num].setdefault(part, {})
                    into[name] = n
                    if user >= 0:
                        self.pages[num].add(user)

    def _look(self, parts) -> Counter | None:
        """How often each name is drawn in each stream, or None if that cannot be told."""
        data, starts = [], []
        size = 0
        for p in parts:
            try:
                data.append(self.doc.content(p, min(self.left, MOST_IN_ONE)))
            except (DamagedPdf, pikepdf.PdfError, AttributeError, TypeError):
                return None
            starts.append(size)
            size += len(data[-1]) + 1
            self.left -= len(data[-1])
        return Counter((parts[bisect_right(starts, m.start()) - 1].objgen, clean_name(m[1]))
                       for m in _DRAWS.finditer(b"\n".join(data)))

    def complete(self, num: int, counts: Counter) -> bool:
        """Whether everything that can draw it was looked at. counts: from mentions()"""
        return num not in self.unclear and 0 < counts[num] <= self.listed[num] and all(
            counts[n] <= len(self.parents[n]) for n in self.lists[num])

    def times(self, num: int) -> int:
        """How many instructions draw it."""
        return sum(sum(names.values()) for names in self.draws[num].values())
