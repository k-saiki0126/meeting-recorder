import re
from collections.abc import Iterable
from datetime import datetime

from meeting_recorder.model import SPEAKER, Utterance

_FORBIDDEN = re.compile(r'[\\/:*?"<>|\r\n\t]')


def _timestamp(seconds: float) -> str:
    millis = round(seconds * 1000)
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def render_vtt(utterances: Iterable[Utterance]) -> str:
    cues = [f"{_timestamp(u.start)} --> {_timestamp(u.end)}\n{SPEAKER}: {u.text}" for u in utterances]
    return "\n\n".join(["WEBVTT", *cues]) + "\n"


def file_stem(started_at: datetime, title: str) -> str:
    """`2026-12-29 14-00 定例`: the start time is read back from the file name by the archive."""
    clean = _FORBIDDEN.sub(" ", title).strip(" .") or "会議"
    return f"{started_at:%Y-%m-%d %H-%M} {clean}"
