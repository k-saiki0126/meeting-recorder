"""Start the Zoom watcher with Windows, by putting a shortcut in the Startup folder.

    uv run --with pywin32 python scripts\\install_watch.py
To undo it, delete "recorder-watch" from the folder that opens with Win+R, shell:startup.
"""

from pathlib import Path

import pythoncom
from install_shortcut import link
from win32com.shell import shell, shellcon


def main() -> None:
    pythoncom.CoInitialize()
    startup = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_STARTUP, None, 0))
    shortcut = startup / "recorder-watch.lnk"
    made = link("-W ignore -m meeting_recorder.watch", {})
    made.QueryInterface(pythoncom.IID_IPersistFile).Save(str(shortcut), 0)
    print(f"made: {shortcut}")


if __name__ == "__main__":
    main()
