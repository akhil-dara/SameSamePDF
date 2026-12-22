"""Start a program and check that it opens a window with the given title.

    python tools/window_title.py <program> <title>
"""
import ctypes
import subprocess
import sys
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32")


def titles(pid: int) -> list[str]:
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            text = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, text, 256)
            found.append(text.value)
        return True

    user32.EnumWindows(look, 0)
    return found


def main(program: str, title: str) -> int:
    start = time.time()
    p = subprocess.Popen([program])
    try:
        seen = []
        while time.time() - start < 90 and p.poll() is None and title not in seen:
            time.sleep(.25)
            seen = titles(p.pid)
        print(f"window titles after {time.time() - start:.1f} s: {seen}")
        return int(title not in seen)
    finally:
        p.kill()


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
