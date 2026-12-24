"""Keeps unsaved changes while a document is open, and finds what a crash has left."""
from __future__ import annotations

import threading
import uuid
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, QTimer

EVERY = 3000        # ms from a change until it is kept


class Keeper(QObject):
    """One window's note of unsaved changes, see recovery.py.

    A lock beside the note says that its window is open. Windows takes over when it is not.
    """

    def __init__(self, folder: Path, parent=None):
        super().__init__(parent)
        self.folder, self.on = folder, True
        self.doc = self.file = self.lock = self.job = self.kept = None
        self.digest = ("", "")      # that of the document, and which one that is
        self.others: dict = {}      # note -> its lock, for what other sessions have left
        self.timer = QTimer(self, singleShot=True, interval=EVERY, timeout=self.write)

    # -- this window

    def follow(self, doc):
        """Called after every change. What is saved or taken back needs no note."""
        if doc is not self.doc:
            self.drop()
            self.doc = doc
        if not self.on or not doc or doc.locked or not doc.modified:
            self.drop()
        elif doc.state is not self.kept and not self.timer.isActive():
            self.timer.start()

    def write(self):
        """Keep the changes now, beside the window."""
        doc = self.doc
        if not doc or not doc.modified:
            return
        if self.job and self.job.is_alive():
            self.timer.start()
            return
        if not self.file:
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
            except OSError:
                return              # a read-only place. The work goes on without a note
            file = self.folder / f"{uuid.uuid4().hex}.json"
            lock = _lock(file)
            if not lock.tryLock(0):
                return
            self.file, self.lock = file, lock
        self.kept = doc.state
        self.job = threading.Thread(target=self._work, args=(self.file, doc, doc.state), daemon=True)
        self.job.start()

    def _work(self, file, doc, state):
        from .. import recovery
        known = self.digest[0] if self.digest[1] is doc else ""
        try:
            self.digest = recovery.write(file, doc, state, known), doc
        except OSError:
            pass                    # a full disk, for example. The next change tries again

    def drop(self):
        """Remove the note: its changes are saved, taken back or not wanted."""
        self.timer.stop()
        if self.job:
            self.job.join()
        if self.file:
            _remove(self.file)
            self.lock.unlock()
        self.file = self.lock = self.job = self.kept = None

    def adopt(self, note, doc):
        """Go on with a note that another session has left."""
        self.drop()
        self.doc, self.file, self.lock = doc, note.file, self.others.pop(note)
        self.kept = doc.state

    # -- other sessions

    def left(self) -> list:
        """What closed sessions have left, newest first. No other window can take these now."""
        from .. import recovery
        try:
            files = [f for f in self.folder.glob("*.json") if f != self.file]
        except OSError:
            files = []
        mine = {n.file for n in self.others}
        for file in files:
            if file in mine:
                continue
            lock = _lock(file)
            if not lock.tryLock(0):
                continue            # its window is open
            note = recovery.read(file)
            if note:
                self.others[note] = lock
            else:
                lock.unlock()
        self.others = {n: k for n, k in self.others.items() if n.file.exists()}
        return sorted(self.others, key=lambda n: -n.when)

    def discard(self, note):
        lock = self.others.pop(note, None)
        _remove(note.file)
        if lock:
            lock.unlock()

    def release(self):
        """Leave the notes of other sessions for the next time."""
        for lock in self.others.values():
            lock.unlock()
        self.others = {}


def _lock(file: Path) -> QLockFile:
    lock = QLockFile(str(file.with_suffix(".lock")))
    lock.setStaleLockTime(0)        # only the end of its program makes a lock invalid, not its age
    return lock


def _remove(file: Path):
    from .. import recovery
    try:
        recovery.remove(file)
    except OSError:
        pass
