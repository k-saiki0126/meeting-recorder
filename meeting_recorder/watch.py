"""Starts the recorder when a Zoom or Google Meet meeting opens. Installed by scripts/install_watch.py."""

import ctypes
import re
import subprocess
import sys
import time
from ctypes import wintypes

from meeting_recorder.config import PROJECT_DIR

RECORDING = "MeetingRecorder.Recording"
WATCHING = "MeetingRecorder.Watching"
# Window classes seen in Zoom on 2026-12-30. The meeting window is hidden, not closed, at times,
# so a meeting counts as over only when the helper that lives as long as the meeting is gone too.
MEETING_WINDOW = "ConfMultiTabContentWndClass"
MEETING_HELPER = "ZOOM.CPTHOST.FRAMEOWNER"
POLL = 2.0
CHROME_WINDOW = "Chrome_WidgetWin_1"
CHROME = " - Google Chrome"
# A shorter gap is the same meeting, so a cancelled recording does not come back. Meet needs far longer:
# its name is out of sight whenever another tab is in front without the small floating window.
ZOOM_OVER_AFTER = 10.0
MEET_OVER_AFTER = 600.0
ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE = 0x00100000

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenMutexW.restype = wintypes.HANDLE
_kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_user32 = ctypes.WinDLL("user32")
_WindowCallback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = [_WindowCallback, wintypes.LPARAM]
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.IsWindowVisible.argtypes = [wintypes.HWND]


def claim(name: str) -> int | None:
    """Take a name for this process, or None if another process has it. Windows frees it on exit."""
    handle = _kernel32.CreateMutexW(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return None
    return int(handle)


def release(handle: int) -> None:
    _kernel32.CloseHandle(handle)


def is_claimed(name: str) -> bool:
    handle = _kernel32.OpenMutexW(SYNCHRONIZE, False, name)
    if handle:
        _kernel32.CloseHandle(handle)
    return bool(handle)


def meet_name(title: str) -> str | None:
    """The meeting in a Chrome window's title: "Meet - abc-defg-hij - Google Chrome".

    The home page ("Google Meet") and a page still loading ("Meet") are not meetings.
    """
    found = re.match(r"Meet [-\u2013] (.+)", title.removesuffix(CHROME))
    return found[1] if found else None


def look() -> tuple[set[str], set[str], set[str]]:
    """Zoom's meeting if its window is on screen, the same if it is still running, and Meet's meetings."""
    zoom_shown: set[str] = set()
    zoom_alive: set[str] = set()
    meet: set[str] = set()

    def visit(window: int, _: int) -> bool:
        text = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(window, text, 256)
        kind = text.value
        if kind == MEETING_HELPER:
            zoom_alive.add("zoom")
        elif kind == MEETING_WINDOW and _user32.IsWindowVisible(window):
            zoom_shown.add("zoom")
        elif kind == CHROME_WINDOW and _user32.IsWindowVisible(window):
            _user32.GetWindowTextW(window, text, 256)
            name = meet_name(text.value)
            if name:
                meet.add(name)
        return True

    _user32.EnumWindows(_WindowCallback(visit), 0)
    return zoom_shown, zoom_alive, meet


class Meetings:
    """Turns repeated looks at the screen into one signal per meeting."""

    def __init__(self, over_after: float) -> None:
        self.over_after = over_after
        self.last_seen: dict[str, float] = {}

    def started(self, shown: set[str], alive: set[str], now: float) -> bool:
        present = shown | (alive & self.last_seen.keys())
        self.last_seen = {
            name: seen
            for name, seen in self.last_seen.items()
            if name in present or now - seen < self.over_after
        }
        new = shown - self.last_seen.keys()
        self.last_seen.update(dict.fromkeys(present, now))
        return bool(new)


class ZoomEnd:
    """Notices, during a recording, that the Zoom meeting it was in has ended."""

    def __init__(self) -> None:
        self.seen = False
        self.over = False
        self.last_seen = 0.0

    def update(self, shown: bool, alive: bool, now: float) -> None:
        if shown or (self.seen and alive):
            self.seen, self.over, self.last_seen = True, False, now
        elif self.seen and now - self.last_seen >= ZOOM_OVER_AFTER:
            self.over = True

    def dismiss(self) -> None:
        """The user wants to go on recording: say nothing more until another Zoom meeting ends."""
        if self.over:
            self.seen = self.over = False


def main() -> None:
    if claim(WATCHING) is None:
        return
    zoom, meet = Meetings(ZOOM_OVER_AFTER), Meetings(MEET_OVER_AFTER)
    while True:
        zoom_shown, zoom_alive, meet_shown = look()
        now = time.monotonic()
        zoom_started = zoom.started(zoom_shown, zoom_alive, now)
        meet_started = meet.started(meet_shown, set(), now)
        if (zoom_started or meet_started) and not is_claimed(RECORDING):
            subprocess.Popen(
                [sys.executable, "-W", "ignore", "-m", "meeting_recorder.gui", "--announce"], cwd=PROJECT_DIR
            )
        time.sleep(POLL)


if __name__ == "__main__":
    main()
