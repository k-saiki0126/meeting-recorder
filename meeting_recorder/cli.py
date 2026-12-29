import argparse
import json
import msvcrt
import os
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from meeting_recorder.config import PROJECT_DIR, Config, load_config
from meeting_recorder.pcm import mix, read_pcm
from meeting_recorder.record import Recorder, track_path
from meeting_recorder.summarize import SummaryError, summarize
from meeting_recorder.transcript import file_stem, render_vtt

RECORDINGS_DIR = PROJECT_DIR / "recordings"
PROMPT_PATH = PROJECT_DIR / "prompts" / "minutes.md"
# The words this user's meetings use. Not in the repository: it names clients.
GLOSSARY_PATH = PROJECT_DIR / "glossary.md"
GLOSSARY_EXAMPLE_PATH = PROJECT_DIR / "glossary.example.md"
META_NAME = "meta.json"


def _summary_path(vtt_path: Path) -> Path:
    # A leading underscore keeps the archive from ingesting the summary as speaker lines.
    return vtt_path.with_name(f"_{vtt_path.stem} 要約.md")


def _link(path: Path) -> str:
    """The path as a terminal hyperlink (Ctrl+click in Windows Terminal); plain text elsewhere."""
    path = path.resolve()
    return f"\x1b]8;;{path.as_uri()}\x1b\\{path}\x1b]8;;\x1b\\"


def record(title: str) -> Path:
    started_at = datetime.now()
    directory = RECORDINGS_DIR / f"{started_at:%Y%m%d-%H%M%S}"
    directory.mkdir(parents=True)
    meta = {"started_at": started_at.isoformat(timespec="seconds"), "title": title}
    meta_path = directory / META_NAME
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    recorder = Recorder(directory)
    print(f"  マイク  : {recorder.devices['mic']}")
    print(f"  PC の音: {recorder.devices['loop']}")
    print("録音中です。Enter キーで停止します。")
    try:
        while not (msvcrt.kbhit() and msvcrt.getwch() in "\r\n"):
            time.sleep(0.2)
            if not recorder.healthy():
                print("録音デバイスが切り替わったため、つなぎ直します。")
                recorder.reopen()
    except KeyboardInterrupt:
        pass
    seconds = recorder.stop()
    print(f"録音を停止しました({seconds / 60:.1f} 分)。")
    if not title:
        meta["title"] = input("会議の名前(空欄でも可): ").strip()
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return directory


def transcribe(config: Config, directory: Path, *, before_save: Callable[[int], str] | None = None) -> Path:
    from meeting_recorder.transcribe import Transcriber

    meta = json.loads((directory / META_NAME).read_text(encoding="utf-8"))
    print(f"文字起こしを始めます(モデル: {config.model})。会議の長さの半分ほどの時間がかかります。")
    began = time.perf_counter()
    audio = mix(read_pcm(track_path(directory, "mic")), read_pcm(track_path(directory, "loop")))
    utterances = Transcriber(config.model, config.cpu_threads).run(audio)
    if before_save is not None:
        # The window can accept a title while the model is running.
        meta["title"] = before_save(len(utterances))

    config.output_dir.mkdir(parents=True, exist_ok=True)
    stem = file_stem(datetime.fromisoformat(meta["started_at"]), meta["title"])
    vtt_path = config.output_dir / f"{stem}.vtt"
    vtt_path.write_text(render_vtt(utterances), encoding="utf-8")
    minutes = (time.perf_counter() - began) / 60
    print(f"文字起こしを保存しました({len(utterances)} 発言、{minutes:.1f} 分): {vtt_path}")
    return vtt_path


def write_summary(config: Config, vtt_path: Path, *, raise_on_error: bool = False) -> Path | None:
    if not config.claude_command:
        return None
    transcript = vtt_path.read_text(encoding="utf-8")
    if transcript == render_vtt([]):
        print("発言が見つからなかったので、要約は作りません。")
        return None
    print("要約を作っています。")
    try:
        text = summarize(
            config.claude_command,
            PROMPT_PATH.read_text(encoding="utf-8"),
            transcript,
            PROJECT_DIR / "run",
            GLOSSARY_PATH.read_text(encoding="utf-8") if GLOSSARY_PATH.exists() else "",
        )
    except SummaryError as e:
        if raise_on_error:
            raise
        print(f"要約は作れませんでした: {e}")
        print(f'あとでやり直すには: uv run python -m meeting_recorder summarize "{vtt_path}"')
        return None
    path = _summary_path(vtt_path)
    path.write_text(text, encoding="utf-8")
    print(f"要約を保存しました: {_link(path)}")
    print(f"保存先のフォルダ: {_link(path.parent)}")
    return path


def open_glossary(config: Config) -> None:
    if not GLOSSARY_PATH.exists():
        GLOSSARY_PATH.write_text(GLOSSARY_EXAMPLE_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    open_summary(config, GLOSSARY_PATH)


def open_summary(config: Config, path: Path) -> None:
    try:
        if config.open_with:
            subprocess.Popen([config.open_with, str(path)])
        else:
            os.startfile(path)
    except OSError:
        # The editor is missing, or no app is set to open .md files: show the file in its folder.
        subprocess.run(["explorer", f"/select,{path}"], check=False)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    os.system("")  # turns on escape-sequence handling in the classic console, so links are not printed raw
    parser = argparse.ArgumentParser(prog="meeting_recorder")
    parser.add_argument("--config", type=Path, default=PROJECT_DIR / "config.toml")
    commands = parser.add_subparsers(dest="command", required=True)

    rec = commands.add_parser("record", help="録音し、停止後に文字起こしと要約まで行う")
    rec.add_argument("--title", default="")

    proc = commands.add_parser("process", help="録音済みのフォルダを文字起こしして要約する")
    proc.add_argument("directory", type=Path)

    summ = commands.add_parser("summarize", help="文字起こし(.vtt)を要約する")
    summ.add_argument("vtt", type=Path)

    args = parser.parse_args()
    config = load_config(args.config)
    if args.command == "summarize":
        write_summary(config, args.vtt)
        return
    directory = record(args.title) if args.command == "record" else args.directory
    try:
        vtt_path = transcribe(config, directory)
    except MemoryError:
        print("メモリが足りず、文字起こしを始められませんでした。録音は残っています。")
        print("ブラウザのタブなどを閉じてから、次のコマンドでやり直せます。")
        print(f'  uv run python -m meeting_recorder process "{directory}"')
        sys.exit(1)
    summary_path = write_summary(config, vtt_path)
    if summary_path and args.command == "record":
        input("Enter キーで要約を開きます(開かないときは、このウィンドウを閉じてください)。")
        open_summary(config, summary_path)
