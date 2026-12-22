"""Starts the app, loading its slow parts side by side.

Most of the start is waiting: for the disk, for a virus scanner that looks at each library, and
for the graphics driver. Those waits can overlap.
"""
import multiprocessing
import sys
import threading

_kept = []


def _graphics():
    """Wake the graphics driver.

    Qt asks Windows for a Direct3D 9 device before its first window, and some drivers take
    seconds to answer the first time. The device is kept so that the driver stays awake.
    """
    try:
        import ctypes
        create = ctypes.WinDLL("d3d9").Direct3DCreate9
        create.restype = ctypes.c_void_p
        _kept.append(create(32))
    except (OSError, AttributeError, ImportError):
        pass        # Qt will ask again and cope by itself


def _engine():
    """The libraries that read and draw PDFs. A failure shows up where they are really needed."""
    for name in ("numpy", "pypdfium2", "pikepdf", "lxml.etree", "samesamepdf.document"):
        try:
            __import__(name)
        except Exception:
            return


def main() -> int:
    multiprocessing.freeze_support()        # the packaged app starts its helpers this way too
    if sys.platform == "win32":
        threading.Thread(target=_graphics, daemon=True).start()
    threading.Thread(target=_engine, daemon=True).start()
    from samesamepdf.ui.app import main as show
    return show()
