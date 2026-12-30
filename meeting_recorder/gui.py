"""Small Windows recorder. Only the main thread touches Tk."""

import argparse
import ctypes
import math
import os
import sys
import time
import tkinter as tk
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from queue import Empty
from threading import Thread
from tkinter import messagebox

from meeting_recorder import cli, watch
from meeting_recorder.config import PROJECT_DIR, load_config
from meeting_recorder.session import Cancelled, Failure, Finished, Levels, Session, Stage

# Ties the window to its pinned taskbar icon and that icon's right-click menu (scripts/install_shortcut.py).
APP_ID = "MeetingRecorder.Recorder"
BG = "#0a1226"
PANEL = "#16223d"
LINE = "#263352"
WHITE = "#f4f6fb"
MUTED = "#a9b5d0"
ALERT = "#ffca83"
FONT = "Yu Gothic UI"
WIDTH = "258p"
OPACITY = 0.78  # 1 is solid; lower lets the meeting behind show through
DISCARD_WITHIN = 10
# Forgotten recordings: after this much quiet, or this long in total, ask and then stop by itself.
QUIET_FOR = 180
MAX_LENGTH = 4 * 3600
EXTEND_BY = 1800
COUNTDOWN = 60
CONFIRM_CANCEL_AFTER = 60


def duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    hours, mins = divmod(minutes, 60)
    return f"{hours:02d}:{mins:02d}:{secs:02d}"


def label(parent: tk.Misc, text: str, color: str = WHITE, size: int = 10, bold: bool = False) -> tk.Label:
    return tk.Label(
        parent,
        text=text,
        bg=BG,
        fg=color,
        font=(FONT, size, "bold" if bold else "normal"),
        anchor="w",
        justify="left",
        wraplength=WIDTH,
        padx=0,
        pady=0,
    )


def button(parent: tk.Misc, text: str, command: Callable[[], None], primary: bool = False) -> tk.Button:
    return tk.Button(
        parent,
        text=text,
        command=command,
        font=(FONT, 10, "bold"),
        cursor="hand2",
        bg=WHITE if primary else PANEL,
        fg=BG if primary else WHITE,
        relief="flat",
        activebackground=MUTED if primary else LINE,
        activeforeground=BG if primary else WHITE,
        bd=0,
        padx=12,
        pady=7,
        highlightthickness=0,
    )


def sharpen() -> None:
    """Draw at the display's real resolution. Without this Windows stretches the window and blurs it."""
    ctypes.windll.shcore.SetProcessDpiAwareness(1)


def paint_title_bar(root: tk.Tk) -> None:
    """Give the Windows 11 title bar the window's own colours instead of the system's light bar."""
    root.update_idletasks()
    frame = ctypes.windll.user32.GetParent(root.winfo_id())
    for attribute, colour in ((35, BG), (36, WHITE)):  # DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR
        red, green, blue = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
        value = ctypes.c_int(red | green << 8 | blue << 16)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(frame, attribute, ctypes.byref(value), 4)


class Window:
    def __init__(self, root: tk.Tk, session: Session, claim: int, announce: bool = False) -> None:
        self.root = root
        self.session = session
        self.claim: int | None = claim
        self.recording = True
        self.finished = False
        self.saving = False
        self.started: float | None = None
        self.elapsed = 0.0
        self.last_edit = time.perf_counter()
        root.title("recorder")
        root.iconbitmap(str(PROJECT_DIR / "assets" / "app.ico"))  # type: ignore[no-untyped-call]
        root.configure(bg=BG)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        paint_title_bar(root)
        root.attributes("-alpha", OPACITY)

        frame = tk.Frame(root, bg=BG, padx="14p", pady="12p")
        frame.pack(fill="both")
        header = tk.Frame(frame, bg=BG)
        header.pack(fill="x")
        self.status = label(header, "録音を準備中", WHITE, 13, True)
        self.status.pack(side="left")
        self.clock = label(header, "00:00:00")
        self.clock.configure(font=("Consolas", 21, "bold"))
        self.clock.pack(side="right")
        tk.Frame(frame, bg=LINE, width=WIDTH, height=1).pack(fill="x", pady=(9, 0))

        self.inputs = tk.Frame(frame, bg=BG)
        self.inputs.pack(fill="x")
        # The only sign that an input is dead. The line is always there, so an alert appearing
        # never moves the Stop button under the pointer.
        self.warning = label(self.inputs, "", ALERT, 9)
        self.warning.pack(fill="x", pady=(6, 0))
        # Shown only while asking whether the recording was left running.
        self.prompt = tk.Frame(self.inputs, bg=BG)
        self.prompt_text = label(self.prompt, "", ALERT, 10, True)
        self.prompt_text.pack(fill="x", pady=(0, 6))
        button(self.prompt, "録音を続ける", self.refuse_to_stop).pack(fill="x")
        self.deadline: float | None = None
        self.reason = ""
        self.zoom = watch.ZoomEnd()
        self.next_look = 0.0
        self.quiet = 0.0
        self.quiet_limit = float(QUIET_FOR)
        self.length_limit = float(MAX_LENGTH)
        self.note = label(frame, "", MUTED)
        self.title_frame = tk.Frame(frame, bg=BG)
        self.title_frame.pack(fill="x", pady=(6, 0))
        self.caption = label(self.title_frame, "会議名", MUTED, 9)
        self.caption.pack(fill="x", pady=(0, 4))
        field = tk.Frame(self.title_frame, bg=PANEL, padx=8, pady=5)
        field.pack(fill="x")
        self.title = tk.StringVar()
        self.title.trace_add("write", self.edit)
        self.entry = tk.Entry(
            field,
            textvariable=self.title,
            bg=PANEL,
            fg=WHITE,
            insertbackground=WHITE,
            font=(FONT, 11),
            relief="flat",
            bd=0,
            highlightthickness=0,
        )
        self.entry.pack(fill="x")
        self.actions = tk.Frame(frame, bg=BG)
        self.actions.pack(fill="x", pady=(14, 0))
        button(self.actions, "取り消す", self.cancel).pack(side="left", padx=(0, 8))
        self.pin = button(self.actions, "最前面に固定", self.toggle_pin)
        self.pin.pack(side="left")
        button(self.actions, "■  録音を停止", self.stop, True).pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )
        self.announcing = announce
        if announce:
            self.announce()
        Thread(target=session.run, name="recorder").start()
        root.after(80, self.poll)

    def announce(self) -> None:
        """Stay in front while cancelling is still free. Windows opens a window nobody clicked for behind."""
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.root.lift()
        self.root.after(DISCARD_WITHIN * 1000, self.step_back)

    def step_back(self) -> None:
        if self.announcing:
            self.announcing = False
            self.root.attributes("-topmost", False)

    def toggle_pin(self) -> None:
        pinned = not self.announcing and self.root.tk.getboolean(self.root.attributes("-topmost"))
        self.announcing = False
        self.root.attributes("-topmost", not pinned)
        self.pin.configure(text="最前面に固定" if pinned else "固定を解除")

    def edit(self, *_: str) -> None:
        self.session.title = self.title.get()
        self.last_edit = time.perf_counter()

    def close(self) -> None:
        if self.finished:
            self.root.destroy()
        elif self.recording and self.elapsed < DISCARD_WITHIN:
            self.cancel()
        elif self.recording:
            if (
                messagebox.askyesno(
                    "録音の停止",
                    "録音を停止して文字起こしに進みますか？\n「いいえ」で録音を続けます。",
                    parent=self.root,
                    default="no",
                )
                and self.recording
            ):
                self.stop()
        else:
            # Let transcription finish even if the user dismisses the window.
            self.root.iconify()

    def recording_ended(self) -> None:
        """Let the next recording start, even while this window is still transcribing."""
        self.recording = False
        if self.claim is not None:
            watch.release(self.claim)
            self.claim = None

    def cancel(self) -> None:
        """Throw the recording away and close: for when the app was started by mistake."""
        # A slip right after starting costs nothing, so no question then. Later, a meeting is at stake.
        if self.elapsed >= CONFIRM_CANCEL_AFTER and not messagebox.askyesno(
            "録音の取り消し",
            f"ここまでの録音({duration(self.elapsed)})を捨てて閉じますか？\n元に戻せません。",
            parent=self.root,
            default="no",
            icon="warning",
        ):
            return
        if not self.recording:
            return
        self.recording_ended()
        self.deadline = None
        self.session.discard.set()
        self.session.stop_requested.set()
        self.status.configure(text="取り消し中", fg=WHITE)
        for child in self.actions.winfo_children():
            child.destroy()

    def stop(self) -> None:
        if self.elapsed < DISCARD_WITHIN:
            # Stopped this soon, it was started by mistake: nothing worth transcribing.
            self.cancel()
            return
        self.recording_ended()
        self.deadline = None
        self.session.stop_requested.set()
        self.root.attributes("-topmost", False)
        self.root.attributes("-alpha", OPACITY)
        self.inputs.pack_forget()
        for child in self.actions.winfo_children():
            child.destroy()
        self.actions.pack_forget()
        self.status.configure(text="録音を保存中", fg=WHITE)
        self.last_edit = time.perf_counter()
        self.caption.configure(text="会議名（文字起こしが終わるまで編集できます）")
        self.entry.focus_set()

    def show_levels(self, levels: Levels) -> None:
        self.status.configure(text="●  録音中", fg=WHITE)
        self.elapsed = levels.elapsed
        self.clock.configure(text=duration(levels.elapsed))
        warning = "\n".join(w for w in levels.warnings.values() if w)
        if warning != self.warning.cget("text"):
            self.warning.configure(text=warning)
        self.quiet = levels.quiet
        if levels.quiet < QUIET_FOR:
            self.quiet_limit = QUIET_FOR
        now = time.monotonic()
        if now >= self.next_look:
            self.next_look = now + watch.POLL
            shown, alive, _ = watch.look()
            self.zoom.update(bool(shown), bool(alive), now)
        if self.zoom.over:
            # Sound does not call this one off: the room is rarely silent once a meeting ends.
            reason = "Zoom の会議が終わりました。"
        elif levels.quiet >= self.quiet_limit:
            reason = f"{QUIET_FOR // 60} 分ほど音がしていません。"
        elif levels.elapsed >= self.length_limit:
            reason = f"録音が {duration(self.length_limit)} を超えました。"
        else:
            reason = ""
        if reason and self.deadline is None:
            self.ask_to_stop(reason)
        elif not reason and self.deadline is not None:
            # Someone spoke during the countdown, or Zoom came back: the meeting is still going.
            self.keep_recording()

    def ask_to_stop(self, reason: str) -> None:
        """The recording looks forgotten: come to the front and count down to stopping it."""
        self.step_back()
        self.reason = reason
        self.deadline = time.perf_counter() + COUNTDOWN
        self.was_pinned = self.root.tk.getboolean(self.root.attributes("-topmost"))
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 1.0)
        self.root.lift()
        self.prompt.pack(fill="x", pady=(2, 0))

    def refuse_to_stop(self) -> None:
        self.zoom.dismiss()
        self.keep_recording()

    def keep_recording(self) -> None:
        self.deadline = None
        # Ask again only after another full stretch of quiet, or another half hour past the limit.
        self.quiet_limit = self.quiet + QUIET_FOR
        if self.elapsed >= self.length_limit:
            self.length_limit = self.elapsed + EXTEND_BY
        self.prompt.pack_forget()
        self.root.attributes("-topmost", self.was_pinned)
        self.root.attributes("-alpha", OPACITY)

    def show_stage(self, stage: str) -> None:
        if stage == "再接続中":
            if self.recording:
                self.status.configure(text="機器を再接続中", fg=ALERT)
            return
        if stage == "保存準備中":
            self.saving = True
            return
        self.started = time.perf_counter()
        self.status.configure(text=stage)

    def poll(self) -> None:
        while True:
            try:
                update = self.session.updates.get_nowait()
            except Empty:
                break
            if isinstance(update, Levels):
                if self.recording:
                    self.show_levels(update)
            elif isinstance(update, Stage):
                self.show_stage(update.name)
            elif isinstance(update, Cancelled):
                self.root.destroy()
                return
            else:
                self.finish(update)
                return
        now = time.perf_counter()
        if self.deadline is not None:
            left = math.ceil(self.deadline - now)
            if left > 0:
                self.prompt_text.configure(text=f"{self.reason}\n{left} 秒後に停止して、要約に進みます。")
            else:
                self.stop()
        if self.started is not None:
            self.clock.configure(text=duration(now - self.started))
        if self.saving:
            # Even very short recordings leave time to enter a title after Stop.
            left = 6 - int(now - self.last_edit)
            if left > 0:
                self.caption.configure(text=f"会議名（あと {left} 秒で自動保存・入力で延長）")
            else:
                self.saving = False
                self.title_frame.pack_forget()
                self.session.title_ready.set()
        self.root.after(80, self.poll)

    def finish(self, result: Finished | Failure) -> None:
        self.recording_ended()
        self.finished = True
        self.root.attributes("-topmost", False)
        self.inputs.pack_forget()
        self.title_frame.pack_forget()
        for child in self.actions.winfo_children():
            child.destroy()
        self.actions.pack_forget()
        self.clock.pack_forget()
        self.note.pack(fill="x", pady=(12, 0))
        if isinstance(result, Failure):
            self.status.configure(text="処理を中断しました", fg=ALERT)
            self.note.configure(text=result.message)
            folder = result.folder
            if result.retry:
                self.retry_box(result.retry)
        else:
            self.status.configure(text="完了", fg=WHITE)
            self.clock.configure(text=f"{result.count} 発言", font=(FONT, 12, "bold"))
            self.clock.pack(side="right")
            folder = result.vtt.parent
            if result.summary:
                # The path itself is the link, as it was in the console version.
                self.note.configure(
                    text=str(result.summary), fg=WHITE, cursor="hand2", font=(FONT, 10, "underline")
                )
                self.note.bind("<Button-1>", lambda _: self.open_summary(result))
                button(self.actions, "要約を開く", lambda: self.open_summary(result), True).pack(
                    side="left", expand=True, fill="x", padx=(0, 8)
                )
            else:
                detail = "発言が見つかりませんでした。" if not result.count else "設定で要約が無効です。"
                self.note.configure(text=f"{detail}\n文字起こしを保存しました。\n{result.vtt.name}")
        if folder:
            button(self.actions, "フォルダを開く", lambda: self.open_folder(folder)).pack(
                side="left", expand=True, fill="x"
            )
        if isinstance(result, Finished):
            # Reading the summary is when a misheard word gets noticed.
            button(self.actions, "用語", self.open_glossary).pack(side="left", padx=(8, 0))
        self.actions.pack(fill="x", pady=(14, 0))

    def retry_box(self, command: str) -> None:
        parent = self.actions.master
        label(parent, "このプロジェクトでやり直すコマンド", MUTED, 9).pack(fill="x", pady=(12, 4))
        box = tk.Text(
            parent,
            height=6,
            width=1,
            wrap="char",
            bg=PANEL,
            fg=WHITE,
            font=("Consolas", 9),
            relief="flat",
            padx=6,
            pady=5,
        )
        box.insert("1.0", command)
        box.configure(state="disabled")
        box.pack(fill="x")

        def copy() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(command)
            copy_button.configure(text="コピーしました")

        copy_button = button(self.actions, "コマンドをコピー", copy, True)
        copy_button.pack(side="left", expand=True, fill="x", padx=(0, 8))

    def open_summary(self, result: Finished) -> None:
        if result.summary:
            try:
                cli.open_summary(self.session.config, result.summary)
            except OSError:
                self.note.configure(text=f"要約を開けませんでした。\n{result.summary}")

    def open_glossary(self) -> None:
        try:
            cli.open_glossary(self.session.config)
        except OSError:
            self.note.configure(text=f"用語のファイルを開けませんでした。\n{cli.GLOSSARY_PATH}")

    def open_folder(self, folder: Path) -> None:
        try:
            os.startfile(folder)
        except OSError:
            self.note.configure(text=f"フォルダを開けませんでした。\n{folder}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=PROJECT_DIR / "config.toml")
    parser.add_argument("--glossary", action="store_true", help="用語のファイルを開くだけで、録音しない")
    parser.add_argument("--announce", action="store_true", help="自動で起動したとき、しばらく最前面に出す")
    args = parser.parse_args()
    if args.glossary:
        cli.open_glossary(load_config(args.config))
        return
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    sharpen()
    claim = watch.claim(watch.RECORDING)
    if claim is None:
        ctypes.windll.user32.MessageBoxW(None, "すでに録音中です。", "recorder", 0x40)
        return
    try:
        root = tk.Tk()
    except tk.TclError:
        ctypes.windll.user32.MessageBoxW(
            None,
            "画面を開けません。Python の Tcl/Tk を確認してください。録音は開始されていません。",
            "recorder",
            0x10,
        )
        return
    try:
        config = load_config(args.config)
    except (OSError, ValueError, KeyError, TypeError):
        root.withdraw()
        messagebox.showerror("recorder", f"設定を読み込めないため、録音を開始できません。\n{args.config}")
        root.destroy()
        return
    Window(root, Session(config, args.config.resolve()), claim, args.announce)
    root.mainloop()


if __name__ == "__main__":
    if sys.stdout is None or sys.stderr is None:
        # pythonw has no standard streams. Libraries may still write progress to them.
        with open(os.devnull, "w", encoding="utf-8") as sink, redirect_stdout(sink), redirect_stderr(sink):
            main()
    else:
        main()
