"""Recording and processing on one worker thread. No Tk calls from this module."""

import json
import shutil
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from queue import SimpleQueue
from threading import Event

from meeting_recorder import cli
from meeting_recorder.config import Config
from meeting_recorder.model import TRACKS, Track
from meeting_recorder.record import Recorder, track_path
from meeting_recorder.summarize import SummaryError

# About -60 dBFS. Don't treat a few bits of background noise as a working input.
MIN_PEAK = 33


def silence_warning(track: Track, elapsed: float, quiet_seconds: float) -> str:
    if elapsed < 45 or quiet_seconds < 30:
        return ""
    if track == "loop":
        return "PC が無音です。ミュートと出力先を確認してください。"
    return "マイクが無音です。ミュートや入力先を確認してください。"


class Quiet:
    """How long it has been since anyone was heard, on either input.

    The PC audio is exact zeros when nobody on the call speaks. The mic never is: it always hears
    the room, so a voice is a burst well above what the mic has mostly been picking up lately.
    """

    _BURST = 3
    _MEMORY = 3000  # polls: five minutes at ten a second

    def __init__(self) -> None:
        self._mic: deque[int] = deque(maxlen=self._MEMORY)
        self._since: float | None = None

    def update(self, mic_peak: int, loop_peak: int, now: float) -> float:
        self._mic.append(mic_peak)
        background = max(MIN_PEAK, sorted(self._mic)[len(self._mic) // 5])
        if self._since is None or loop_peak >= MIN_PEAK or mic_peak > self._BURST * background:
            self._since = now
        return now - self._since


@dataclass(frozen=True)
class Levels:
    elapsed: float
    devices: dict[Track, str]
    peaks: dict[Track, int]
    warnings: dict[Track, str]
    quiet: float = 0.0


@dataclass(frozen=True)
class Stage:
    name: str


@dataclass(frozen=True)
class Finished:
    vtt: Path
    summary: Path | None
    count: int


@dataclass(frozen=True)
class Failure:
    message: str
    folder: Path | None = None
    retry: str = ""


@dataclass(frozen=True)
class Cancelled:
    """The recording was thrown away on request, e.g. after starting the app by mistake."""


type Update = Levels | Stage | Finished | Failure | Cancelled


def retry_command(config_path: Path, command: str, source: Path) -> str:
    return f'uv run python -m meeting_recorder --config "{config_path}" {command} "{source}"'


def recovery(error: Exception, config_path: Path, directory: Path, vtt: Path | None) -> Failure:
    if isinstance(error, MemoryError):
        reason = "メモリが不足しました。ブラウザなどを閉じてからやり直してください。"
    elif isinstance(error, SummaryError):
        reason = str(error)
    elif isinstance(error, OSError):
        reason = "ファイルやアプリを開けません。保存先の空き容量や設定を確認してください。"
    else:
        reason = (
            "文字起こしモデルの設定を確認してください。"
            if vtt is None
            else "Claude の設定を確認してください。"
        )
    if vtt is not None:
        return Failure(
            f"要約を作れませんでした。{reason}\n録音と文字起こしは残っています。",
            vtt.parent,
            retry_command(config_path, "summarize", vtt),
        )
    return Failure(
        f"文字起こしに失敗しました。{reason}\n録音は残っています。",
        directory,
        retry_command(config_path, "process", directory),
    )


class Session:
    def __init__(self, config: Config, config_path: Path) -> None:
        self.config = config
        self.config_path = config_path
        self.updates: SimpleQueue[Update] = SimpleQueue()
        self.stop_requested = Event()
        self.discard = Event()
        self.title_ready = Event()
        self.title = ""
        self.count = 0
        self.connected = False

    def _record(self, directory: Path) -> None:
        started = time.perf_counter()
        recorder = Recorder(directory)
        self.connected = True
        last_sound = dict.fromkeys(TRACKS, started)
        quiet = Quiet()
        try:
            while not self.stop_requested.is_set():
                if not recorder.healthy():
                    self.updates.put(Stage("再接続中"))
                    recorder.reopen()
                    last_sound = dict.fromkeys(TRACKS, time.perf_counter())
                peaks = recorder.take_peaks()
                now = time.perf_counter()
                warnings: dict[Track, str] = {}
                for track in TRACKS:
                    if peaks[track] >= MIN_PEAK:
                        last_sound[track] = now
                    warnings[track] = silence_warning(track, now - started, now - last_sound[track])
                silent_for = quiet.update(peaks["mic"], peaks["loop"], now)
                self.updates.put(Levels(now - started, recorder.devices.copy(), peaks, warnings, silent_for))
                self.stop_requested.wait(0.1)
        finally:
            recorder.stop()

    def run(self) -> None:
        started = datetime.now()
        directory = cli.RECORDINGS_DIR / f"{started:%Y%m%d-%H%M%S}"
        meta = directory / cli.META_NAME

        def save_title() -> str:
            title = self.title.strip()
            data = {"started_at": started.isoformat(timespec="seconds"), "title": title}
            # Keep the original metadata usable by 'process' even if an update fails.
            temp = meta.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(meta)
            return title

        def before_save(count: int) -> str:
            self.count = count
            self.updates.put(Stage("保存準備中"))
            self.title_ready.wait()
            return save_title()

        try:
            directory.mkdir(parents=True)
            save_title()
        except OSError:
            self.updates.put(Failure("録音フォルダを作れません。空き容量や書き込み権限を確認してください。"))
            return
        try:
            self._record(directory)
        except Exception:
            message = "録音を開始できません。マイクと出力先を確認し、再起動してください。"
            retry = ""
            if self.connected:
                message = "録音が中断されました。機器と空き容量を確認してください。"
                if all(track_path(directory, t).is_file() for t in TRACKS):
                    message += "\n中断までの録音ファイルは残っています。"
                    retry = retry_command(self.config_path, "process", directory)
            self.updates.put(Failure(message, directory, retry))
            return
        if self.discard.is_set():
            shutil.rmtree(directory, ignore_errors=True)
            self.updates.put(Cancelled())
            return

        vtt = None
        try:
            save_title()
            self.updates.put(Stage("文字起こし中"))
            vtt = cli.transcribe(self.config, directory, before_save=before_save)
            summary = None
            if self.count and self.config.claude_command:
                self.updates.put(Stage("要約中"))
                summary = cli.write_summary(self.config, vtt, raise_on_error=True)
                if summary is None:
                    raise SummaryError("要約が空でした。")
            self.updates.put(Finished(vtt, summary, self.count))
        except Exception as error:
            self.updates.put(recovery(error, self.config_path, directory, vtt))
