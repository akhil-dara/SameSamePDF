"""Reads pages, and replaces text on them, in helper processes.

Taking a page apart is slow enough to notice in a long document, and Python does it on one
processor core at a time. Helpers share that work while the window stays free to draw. They only
answer: the document is changed in one place, and without them the results are the same, later.
"""
from __future__ import annotations

import ctypes
import multiprocessing
import os
import pickle
import re
import sys
import time
import unicodedata
from concurrent.futures import Future, ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass
from multiprocessing.shared_memory import SharedMemory
from threading import Event, Thread

from . import document, render
from .document import Document, Snapshot, differ
from .rawpdf import Changes

LONG = 40           # pages from which on helpers are worth starting
MOST = 6
OWN = 130 << 20     # bytes of memory that a helper needs besides the document
PART = 4            # pages that are asked for together


def plain(page) -> str | None:
    """The text of a page as PDFium reads it, without spaces, or None if it cannot be relied on.

    That takes a tenth of the time of taking the page apart, so it tells which pages to read
    first. It never decides that a page has no match: PDFium leaves out letters that overlap
    and reads what a file says instead of what it shows.
    """
    text = unicodedata.normalize("NFKC", render.text(page)).casefold()
    if any(ch == "\ufffd" or "\ue000" <= ch <= "\uf8ff" for ch in text):
        return None
    return re.sub(r"[\s\x00-\x1f\u00ad\ufffe]+", "", text)


def may_have(text: str | None, query: str) -> bool:
    """Whether a page with this plain text is worth reading before others."""
    return text is None or all(
        w in text for w in unicodedata.normalize("NFKC", query).casefold().split())


@dataclass(frozen=True)
class Replaced:
    """What replacing text on one page came to, for the document as the helper was given it."""
    page: int
    count: int
    failed: list
    objects: dict           # the objects that changed
    touched: dict
    steps: tuple
    streams: frozenset      # the content the page was read from
    done: dict              # what was done in which content, see Document.replace_on
    said: tuple             # what there is to say about letters that were added to fonts


# ------------------------------------------------------------------- in a helper

_doc: Document | None = None
_at = _view = None          # where its changes came from, and PDFium's view of it
_plain: dict = {}


def _load(name: str, size: int) -> bytes:
    shared = SharedMemory(name)
    try:
        return bytes(shared.buf[:size])
    finally:
        shared.close()


def _leave_with(parent):
    """A helper must not stay behind when the program was ended from outside."""
    parent.join()
    os._exit(0)


def _begin(name: str, size: int):
    global _doc
    Thread(target=_leave_with, args=(multiprocessing.parent_process(),), daemon=True).start()
    if sys.platform == "win32":     # below normal, so that the window always comes first
        ctypes.WinDLL("kernel32").SetPriorityClass(ctypes.c_void_p(-1), 0x4000)
    document.MOST_PAGES = PART      # a helper does not come back to a page
    _doc = Document(_load(name, size))


def _nothing():
    pass


def _go_to(state: tuple | None) -> Document:
    """The document with the changes that are stored there. None: without any."""
    global _at, _view
    if state != _at or _view is None:
        _doc.state = Snapshot(pickle.loads(_load(*state)) if state else Changes())
        _doc._refresh()
        _plain.clear()
        _at, _view = state, render.open_pdf(_doc.data)
    return _doc


def _search(state, pages: list[int], query: str, match_case: bool, closely: bool) -> list[tuple]:
    """(page, its words) for each page. None: it is not likely to have a match, so ask again
    with closely when all other pages are done.
    """
    doc, out = _go_to(state), []
    for p in pages:
        if not closely and p not in _plain:
            _plain[p] = plain(_view[p])
        if closely or may_have(_plain[p], query):
            doc.find_on(p, query, match_case)       # which also finds out how lines go on
            out.append((p, doc.words(p)))
        else:
            out.append((p, None))
    return out


def _replace(state, pages: list[int], query: str, new: str, match_case: bool,
             done: dict) -> list[Replaced]:
    doc, out = _go_to(state), []
    start, view = doc.state, doc._view()
    for p in pages:
        streams, here, said = doc.words(p).streams, dict(done), {}
        try:
            count, failed = doc.replace_on(p, query, new, match_case, here, said)
            now = doc.state
            objects = {n: now.changes.objects[n] for n in differ(start.changes, now.changes)}
            out.append(Replaced(p, count, failed, objects, now.touched, now.steps, streams,
                                {sid: v for sid, v in here.items() if sid not in done},
                                tuple(said)))
        finally:
            doc.undo_stack.clear()
            doc.redo_stack.clear()
            doc._restore(view)      # the open file is still there, so this takes no time
            doc.tidy()
    return out


# ------------------------------------------------------------------- in the program

class _Memory(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                ("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                ("rest", ctypes.c_ulonglong * 5)]


def _free_memory() -> int:
    if sys.platform != "win32":
        return 4 << 30
    m = _Memory(length=ctypes.sizeof(_Memory))
    return m.free if ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(m)) else 0


def how_many(size: int) -> int:
    """Helpers that the processor and half of the free memory have room for."""
    return max(0, min((os.cpu_count() or 1) - 2, MOST, _free_memory() // 2 // (OWN + 3 * size)))


def _share(data: bytes) -> SharedMemory:
    shared = SharedMemory(create=True, size=max(1, len(data)))
    shared.buf[:len(data)] = data
    return shared


def _on_shared(work, *places):
    return work(*(_load(*p) for p in places))


def _watch():
    Thread(target=_leave_with, args=(multiprocessing.parent_process(),), daemon=True).start()


def apart(work, *data: bytes, limit: float = 120):
    """Run work(*data) in a process of its own: yields until it is done and returns the result.

    If there can be no other process, the work is done here. Raises TimeoutError after limit
    seconds.
    """
    pools, results, given_up = [], [], Event()

    def run():
        shared = []
        try:
            shared += [_share(d) for d in data]
            if given_up.is_set():
                return
            pools.append(ProcessPoolExecutor(1, multiprocessing.get_context("spawn"), _watch))
            results.append(pools[0].submit(
                _on_shared, work, *((s.name, len(d)) for s, d in zip(shared, data))).result())
        except Exception:       # whatever it is, it will show again when the work is done here
            pass
        finally:
            for pool in pools:
                pool.shutdown(wait=False, cancel_futures=given_up.is_set())
            for s in shared:
                s.close()
    thread, until = Thread(target=run, daemon=True), time.monotonic() + limit
    thread.start()
    try:
        while thread.is_alive():
            thread.join(0.01)
            if time.monotonic() > until:
                raise TimeoutError
            yield
    finally:
        if thread.is_alive():       # nobody waits for the result any more
            given_up.set()
            for pool in pools:
                for p in list((pool._processes or {}).values()):
                    p.kill()
    return results[0] if results else work(*data)


class Helpers:
    """The helper processes of one document. None of the methods makes the caller wait."""

    def __init__(self, doc: Document):
        self.ready = False          # until then, and if anything goes wrong, do without them
        self.pool = self.base = self.state = self.changes = None
        self.closed = False
        Thread(target=self._start, args=(doc.base,), daemon=True).start()

    def _start(self, base: bytes):
        n = how_many(len(base))
        if not n:
            return
        try:
            self.base = _share(base)
            pool = self.pool = ProcessPoolExecutor(
                n, multiprocessing.get_context("spawn"), _begin, (self.base.name, len(base)))
            for f in [pool.submit(_nothing) for _ in range(n)]:
                f.result()
        except (OSError, RuntimeError):
            return
        self.ready = not self.closed

    def _state(self, doc: Document) -> tuple | None:
        """Where helpers find the changes of a document."""
        changes = doc.state.changes
        if changes is not self.changes:
            if self.state:
                self.state[0].close()       # only questions nobody waits for still need it
            self.state = None
            if changes:
                data = pickle.dumps(changes, pickle.HIGHEST_PROTOCOL)
                self.state = _share(data), len(data)
            self.changes = changes
        return self.state and (self.state[0].name, self.state[1])

    def _ask(self, work, doc: Document, pages: list[int], *args) -> dict[Future, list[int]]:
        try:
            state = self._state(doc)
            return {self.pool.submit(work, state, part, *args): part
                    for part in (pages[i:i + PART] for i in range(0, len(pages), PART))}
        except (OSError, RuntimeError):
            self.ready = False
            return {}

    def search(self, doc, pages, query, match_case, closely=False) -> dict[Future, list[int]]:
        """Questions with their pages. The answers are lists of (page, Words or None)."""
        return self._ask(_search, doc, pages, query, match_case, closely)

    def replace(self, doc, pages, query, new, match_case, done) -> Replacing:
        """Work out a replacement on every page, each as if it were the only one."""
        # What was changed before is taken into account where the list of changes is.
        mine = {s.page for s in doc.steps}
        return Replacing(self, self._ask(
            _replace, doc, [p for p in pages if p not in mine], query, new, match_case, done))

    def answer(self, future: Future):
        """What a question that is done came to, or None if the caller has to do it."""
        try:
            return future.result()
        except BrokenProcessPool:
            self.ready = False
        except Exception:       # whatever it is, it will show again where it can be dealt with
            pass
        return None

    def close(self):
        self.ready, self.closed = False, True
        Thread(target=self._stop).start()

    def _stop(self):
        if self.pool:
            running = list((self.pool._processes or {}).values())
            self.pool.shutdown(wait=False, cancel_futures=True)
            for p in running:       # one of them may be at a page that takes minutes
                p.kill()
        for shared in (self.base, self.state and self.state[0]):
            if shared:
                shared.close()


class Replacing:
    """The answers to a replacement, page by page."""

    def __init__(self, helpers: Helpers, asked: dict):
        self.helpers, self.asked = helpers, asked
        self.where = {p: f for f, part in asked.items() for p in part}
        self.found: dict = {}

    def get(self, page: int, tick) -> Replaced | None:
        """The result for a page, or None if there is none. tick is called while waiting."""
        future = self.where.pop(page, None)
        if future:
            while not future.done():
                tick()
                wait([future], 0.03)
            self.found |= {r.page: r for r in self.helpers.answer(future) or ()}
            for p in self.asked[future]:
                self.where.pop(p, None)
        return self.found.pop(page, None)

    def stop(self):
        for f in self.asked:
            f.cancel()
