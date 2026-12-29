import json
import sys
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from meeting_recorder import cli, session
from meeting_recorder.config import PROJECT_DIR, Config
from meeting_recorder.gui import duration
from meeting_recorder.model import TRACKS, Utterance
from meeting_recorder.record import TrackWriter, track_path
from meeting_recorder.session import (
    Cancelled,
    Failure,
    Finished,
    Levels,
    Quiet,
    Session,
    Stage,
    silence_warning,
)
from meeting_recorder.summarize import SummaryError


def test_elapsed_time_does_not_wrap_at_one_hour() -> None:
    assert duration(3665.9) == "01:01:05"


def test_peak_sees_a_short_burst_and_drops_to_zero_without_callbacks(tmp_path: Path) -> None:
    path = tmp_path / "mic.pcm"
    writer = TrackWriter(path, 0)
    samples = np.array([-32768, 1, 2, 3], dtype=np.int16)
    writer.write(samples, 0)
    writer.write(np.zeros(1, dtype=np.int16), 0)
    assert writer.take_peak() == 32768
    assert writer.take_peak() == 0
    writer.close(0)
    assert path.read_bytes() == samples.tobytes() + b"\0\0"


def test_silence_has_a_startup_grace_period_and_clears_when_sound_returns() -> None:
    for track in TRACKS:
        assert not silence_warning(track, elapsed=44.9, quiet_seconds=44.9)
        assert not silence_warning(track, elapsed=90, quiet_seconds=29.9)
        assert silence_warning(track, elapsed=90, quiet_seconds=30)
        assert not silence_warning(track, elapsed=91, quiet_seconds=0)
    assert "マイク" in silence_warning("mic", 45, 45)
    assert "出力先" in silence_warning("loop", 45, 45)


def _quiet_after(peaks: list[tuple[int, int]]) -> float:
    """Seconds of quiet reported after feeding (mic, pc) peaks at ten polls a second."""
    quiet = Quiet()
    seconds = 0.0
    for poll, (mic, loop) in enumerate(peaks):
        seconds = quiet.update(mic, loop, poll / 10)
    return seconds


def test_steady_room_noise_with_a_silent_pc_counts_as_quiet() -> None:
    noise = [(250 + i % 40, 0) for i in range(600)]

    assert _quiet_after(noise) == pytest.approx(59.9)


def test_a_voice_in_the_room_ends_the_quiet() -> None:
    noise = [(250 + i % 40, 0) for i in range(600)]

    assert _quiet_after([*noise, (2500, 0), *noise[:50]]) == pytest.approx(5.0)


def test_someone_on_the_call_speaking_ends_the_quiet() -> None:
    noise = [(250 + i % 40, 0) for i in range(600)]

    assert _quiet_after([*noise, (260, 900), *noise[:50]]) == pytest.approx(5.0)


def test_a_dead_silent_mic_counts_as_quiet() -> None:
    assert _quiet_after([(0, 0)] * 300) == pytest.approx(29.9)


class FakeRecorder:
    def __init__(self, directory: Path) -> None:
        self.devices = {"mic": "マイク", "loop": "スピーカー"}
        self.directory = directory

    def healthy(self) -> bool:
        return self.devices["loop"] == "イヤホン"

    def reopen(self) -> None:
        self.devices["loop"] = "イヤホン"

    def take_peaks(self) -> dict[str, int]:
        return {"mic": 800, "loop": 0}

    def stop(self) -> None:
        for track in TRACKS:
            track_path(self.directory, track).write_bytes(bytes(3200))


@pytest.fixture
def recording(monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    out = PROJECT_DIR / "run" / "test-out"
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out) as temp:
        config = Config(Path(temp), "テスト", 1, "unused", "")
        monkeypatch.setattr(cli, "RECORDINGS_DIR", Path(temp) / "recordings")
        monkeypatch.setattr(session, "Recorder", FakeRecorder)
        monkeypatch.setattr(cli, "summarize", Mock(return_value="# 議事録\n"))
        yield Session(config, PROJECT_DIR / "run" / "test-config.toml")


@pytest.fixture
def speech(monkeypatch: pytest.MonkeyPatch) -> Mock:
    model = Mock()
    model.run.return_value = [Utterance(0, 0.1, "はい"), Utterance(0.1, 0.2, "以上です")]
    stub = SimpleNamespace(Transcriber=Mock(return_value=model))
    monkeypatch.setitem(sys.modules, "meeting_recorder.transcribe", stub)
    return model.run


def test_recording_reconnects_and_uses_the_title_entered_after_stop(recording: Session, speech: Mock) -> None:
    worker = Thread(target=recording.run)
    worker.start()
    try:
        assert recording.updates.get(timeout=3) == Stage("再接続中")
        levels = recording.updates.get(timeout=3)
        assert isinstance(levels, Levels)
        assert levels.devices["loop"] == "イヤホン"
        assert levels.peaks == {"mic": 800, "loop": 0}
        recording.stop_requested.set()
        while isinstance(update := recording.updates.get(timeout=3), Levels):
            pass
        assert update == Stage("文字起こし中")
        assert recording.updates.get(timeout=3) == Stage("保存準備中")
        recording.title = "  朝の定例  "
    finally:
        recording.stop_requested.set()
        recording.title_ready.set()
        worker.join(timeout=3)

    assert recording.updates.get(timeout=3) == Stage("要約中")
    result = recording.updates.get(timeout=3)
    assert isinstance(result, Finished)
    assert result.count == 2
    assert result.vtt.name.endswith(" 朝の定例.vtt")
    assert "会議: 以上です" in result.vtt.read_text(encoding="utf-8")
    assert result.summary and result.summary.name == f"_{result.vtt.stem} 要約.md"
    assert result.summary.read_text(encoding="utf-8") == "# 議事録\n"
    meta = next(cli.RECORDINGS_DIR.glob("*/meta.json"))
    assert json.loads(meta.read_text(encoding="utf-8"))["title"] == "朝の定例"


def test_cancelling_throws_the_recording_away_and_writes_nothing(recording: Session, speech: Mock) -> None:
    recording.discard.set()
    recording.stop_requested.set()
    recording.run()

    assert recording.updates.get_nowait() == Cancelled()
    assert list(cli.RECORDINGS_DIR.iterdir()) == []
    assert list(recording.config.output_dir.glob("*.vtt")) == []
    speech.assert_not_called()


def run_to_end(recording: Session) -> Finished | Failure:
    recording.stop_requested.set()
    recording.title_ready.set()
    recording.run()
    while isinstance(update := recording.updates.get_nowait(), Stage):
        pass
    assert isinstance(update, Finished | Failure)
    return update


def test_without_speech_the_empty_transcript_is_kept_and_summary_skipped(recording: Session, speech: Mock):
    speech.return_value = []
    result = run_to_end(recording)
    assert isinstance(result, Finished)
    assert result.count == 0 and result.summary is None
    assert result.vtt.name.endswith(" 会議.vtt")
    assert result.vtt.read_text(encoding="utf-8") == "WEBVTT\n"
    cli.summarize.assert_not_called()


def test_memory_error_leaves_both_files_and_a_process_command(recording: Session, speech: Mock) -> None:
    speech.side_effect = MemoryError
    result = run_to_end(recording)
    assert isinstance(result, Failure)
    assert "メモリ" in result.message and "録音は残っています" in result.message
    assert result.folder and all(track_path(result.folder, track).exists() for track in TRACKS)
    assert result.retry.endswith(f'--config "{recording.config_path}" process "{result.folder}"')


def test_summary_failure_offers_retry_from_saved_vtt(recording: Session, speech: Mock) -> None:
    cli.summarize.side_effect = SummaryError("利用上限です")
    result = run_to_end(recording)
    assert isinstance(result, Failure)
    assert "利用上限" in result.message and "録音と文字起こし" in result.message
    vtt = next(recording.config.output_dir.glob("*.vtt"))
    assert result.retry.endswith(f'--config "{recording.config_path}" summarize "{vtt}"')
    assert not list(recording.config.output_dir.glob("*.md"))


def test_failed_reconnection_reports_the_partial_recording(
    recording: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeRecorder, "reopen", Mock(side_effect=OSError))
    recording.run()
    assert recording.updates.get_nowait() == Stage("再接続中")
    result = recording.updates.get_nowait()
    assert isinstance(result, Failure)
    assert "中断" in result.message
    assert result.folder and all(track_path(result.folder, track).exists() for track in TRACKS)
    assert result.retry.endswith(f'process "{result.folder}"')


def test_cli_still_prints_the_retry_command_on_summary_error(
    recording: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    vtt = recording.config.output_dir / "文字起こし テスト.vtt"
    vtt.write_text("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n会議: こんにちは\n", encoding="utf-8")
    cli.summarize.side_effect = SummaryError("失敗")
    assert cli.write_summary(recording.config, vtt) is None
    assert f'uv run python -m meeting_recorder summarize "{vtt}"' in capsys.readouterr().out
