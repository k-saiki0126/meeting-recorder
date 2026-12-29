import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

_INHERITED_SESSION_VARS = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")
_TIMEOUT_SECONDS = 900


class SummaryError(Exception):
    pass


def build_input(prompt: str, transcript: str, glossary: str = "") -> str:
    terms = f"<glossary>\n{glossary.strip()}\n</glossary>\n\n" if glossary.strip() else ""
    return f"{prompt.strip()}\n\n{terms}<transcript>\n{transcript.strip()}\n</transcript>\n"


def parse_result(stdout: str) -> str:
    """Extract the summary from `claude -p --output-format json`.

    A failed run can still exit 0 with the failure text as its result, so `is_error` decides.
    """
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as e:
        raise SummaryError(f"claude の出力を読めませんでした: {stdout[:200]}") from e
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, str) or not result.strip() or payload.get("is_error"):
        raise SummaryError(f"claude が要約に失敗しました: {str(result)[:200]}")
    return result.strip() + "\n"


def summarize(claude_command: str, prompt: str, transcript: str, workdir: Path, glossary: str = "") -> str:
    executable = shutil.which(claude_command)
    if executable is None:
        raise SummaryError(f"{claude_command} が見つかりません(Claude Code が未導入か、PATH にありません)")
    workdir.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in _INHERITED_SESSION_VARS}
    try:
        done = subprocess.run(
            [executable, "-p", "--output-format", "json"],
            input=build_input(prompt, transcript, glossary),
            capture_output=True,
            encoding="utf-8",
            cwd=workdir,
            env=env,
            # A batch-file launcher would otherwise open a console under pythonw.
            creationflags=subprocess.CREATE_NO_WINDOW
            if Path(sys.executable).name.lower() == "pythonw.exe"
            else 0,
            timeout=_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as e:
        raise SummaryError(f"claude が {_TIMEOUT_SECONDS} 秒以内に終わりませんでした") from e
    if not done.stdout.strip():
        raise SummaryError(f"claude が何も返しませんでした: {done.stderr.strip()[:200]}")
    return parse_result(done.stdout)
