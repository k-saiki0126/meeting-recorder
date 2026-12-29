"""Make the shortcut to pin to the taskbar, and give its right-click menu a "用語を編集" entry.

Run once, and again whenever the way the window is started changes:
    uv run --with pywin32 python scripts\\install_shortcut.py
Then pin the "recorder" shortcut it leaves on the desktop. Windows does not let a program pin for you.
"""

import sys
from pathlib import Path

import pythoncom
from win32com.propsys import propsys, pscon
from win32com.shell import shell, shellcon

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from meeting_recorder.gui import APP_ID  # noqa: E402

PYTHONW = PROJECT / ".venv" / "Scripts" / "pythonw.exe"
ICON = PROJECT / "assets" / "app.ico"
START = "-W ignore -m meeting_recorder.gui"


def link(arguments: str, properties: dict[object, str]):  # type: ignore[no-untyped-def]
    made = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink
    )
    made.SetPath(str(PYTHONW))
    made.SetArguments(arguments)
    made.SetWorkingDirectory(str(PROJECT))
    made.SetIconLocation(str(ICON), 0)
    store = made.QueryInterface(propsys.IID_IPropertyStore)
    for key, value in properties.items():
        store.SetValue(key, propsys.PROPVARIANTType(value))
    store.Commit()
    return made


def main() -> None:
    pythoncom.CoInitialize()
    # The id ties the pinned icon, the running window and the menu together.
    desktop = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_DESKTOPDIRECTORY, None, 0))
    shortcut = desktop / "recorder.lnk"
    pinned = link(START, {pscon.PKEY_AppUserModel_ID: APP_ID})
    pinned.QueryInterface(pythoncom.IID_IPersistFile).Save(str(shortcut), 0)

    menu = pythoncom.CoCreateInstance(
        shell.CLSID_DestinationList, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_ICustomDestinationList
    )
    menu.SetAppID(APP_ID)
    menu.BeginList()
    tasks = pythoncom.CoCreateInstance(
        shell.CLSID_EnumerableObjectCollection,
        None,
        pythoncom.CLSCTX_INPROC_SERVER,
        shell.IID_IObjectCollection,
    )
    tasks.AddObject(link(f"{START} --glossary", {pscon.PKEY_Title: "用語を編集"}))
    menu.AddUserTasks(tasks)
    menu.CommitList()
    print(f"made: {shortcut}")


if __name__ == "__main__":
    main()
