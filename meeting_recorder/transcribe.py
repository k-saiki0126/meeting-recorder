import numpy as np
from faster_whisper import WhisperModel

from meeting_recorder.model import Utterance
from meeting_recorder.pcm import Float32

_SILENCE_PEAK = 0.003


class Transcriber:
    def __init__(self, model: str, cpu_threads: int) -> None:
        self._model = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=cpu_threads)

    def run(self, pcm: Float32) -> list[Utterance]:
        if len(pcm) == 0 or float(np.abs(pcm).max()) < _SILENCE_PEAK:
            return []
        segments, _ = self._model.transcribe(
            pcm,
            language="ja",
            vad_filter=True,
            condition_on_previous_text=False,
        )
        return [
            Utterance(start=float(s.start), end=float(s.end), text=s.text.strip())
            for s in segments
            if s.text.strip()
        ]
