from dataclasses import dataclass
from typing import Literal

SAMPLE_RATE = 16000

Track = Literal["mic", "loop"]
TRACKS: tuple[Track, ...] = ("mic", "loop")

# Every line gets this label: the archive splits a cue at its first colon, so an unlabelled
# line such as "開始は10:30です" would be read as a speaker named "開始は10".
SPEAKER = "会議"


@dataclass(frozen=True)
class Utterance:
    start: float
    end: float
    text: str
