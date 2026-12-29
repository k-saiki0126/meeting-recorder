from pathlib import Path

import numpy as np
import numpy.typing as npt

from meeting_recorder.model import SAMPLE_RATE

Int16 = npt.NDArray[np.int16]
Float32 = npt.NDArray[np.float32]


class Downsampler:
    """Turns interleaved int16 chunks at a device rate into 16 kHz mono, keeping phase across chunks."""

    def __init__(self, source_rate: int, channels: int) -> None:
        self._step = source_rate / SAMPLE_RATE
        self._channels = channels
        self._carry: npt.NDArray[np.float64] = np.zeros(0)
        self._phase = 0.0

    def feed(self, data: bytes) -> Int16:
        frames = np.frombuffer(data, dtype=np.int16).reshape(-1, self._channels).mean(axis=1)
        buf = np.concatenate([self._carry, frames])
        last = len(buf) - 1
        if last < self._phase:
            self._carry = buf
            return np.zeros(0, dtype=np.int16)
        count = int((last - self._phase) // self._step) + 1
        positions = self._phase + np.arange(count) * self._step
        out = np.interp(positions, np.arange(len(buf)), buf)
        next_position = positions[-1] + self._step
        consumed = min(int(next_position), len(buf))
        self._carry = buf[consumed:]
        self._phase = next_position - consumed
        return np.round(out).astype(np.int16)


def silence_to_insert(elapsed_seconds: float, written: int, incoming: int, tolerance: int) -> int:
    """Samples of silence to write before `incoming` so the file keeps pace with the wall clock.

    WASAPI loopback delivers nothing while the PC is silent, so without this the two tracks drift apart.
    """
    missing = int(elapsed_seconds * SAMPLE_RATE) - written - incoming
    return missing if missing > tolerance else 0


_FRAME = SAMPLE_RATE // 50
_HOLD_FRAMES = 10
# Measured on the laptop this was built on, with its own speakers and built-in mic: the mic picked
# up the speakers at a median 0.010 of the loopback level (90th percentile 0.036). With a headset
# the mic hears nothing of the PC audio, so that ratio sits near the noise floor.
_PLAYING_LEVEL = 0.01
_LEAK_RATIO = 0.003
BLEED_RATIO = 0.1


def _frame_rms(samples: Float32) -> npt.NDArray[np.float64]:
    frames = samples.astype(np.float64).reshape(-1, _FRAME)
    return np.asarray(np.sqrt((frames**2).mean(axis=1)))


def mix(mic: Float32, loop: Float32) -> Float32:
    """One track for transcription: the PC audio plus the mic, minus the mic's echo of the PC audio.

    Speaker sound leaking into the mic is transcribed a second time as garbage, so mic frames far
    quieter than the PC audio are dropped. That also drops a quiet voice talking over the other
    side, so it only happens in a recording where the mic is hearing the speakers at all.
    """
    length = -(-max(len(mic), len(loop)) // _FRAME) * _FRAME
    mic = np.pad(mic, (0, length - len(mic)))
    loop = np.pad(loop, (0, length - len(loop)))
    mic_rms, loop_rms = _frame_rms(mic), _frame_rms(loop)
    playing = loop_rms > _PLAYING_LEVEL
    leaks = bool(playing.any()) and float(np.median(mic_rms[playing] / loop_rms[playing])) >= _LEAK_RATIO
    is_voice = np.ones(len(mic_rms), dtype=bool)
    if leaks:
        held = np.pad(loop_rms, _HOLD_FRAMES)
        loop_level = np.lib.stride_tricks.sliding_window_view(held, 2 * _HOLD_FRAMES + 1).max(axis=1)
        is_voice = mic_rms >= BLEED_RATIO * loop_level
    mixed: Float32 = np.clip(loop + mic * np.repeat(is_voice, _FRAME), -1.0, 1.0).astype(np.float32)
    return mixed


def read_pcm(path: Path) -> Float32:
    return np.fromfile(path, dtype=np.int16).astype(np.float32) / 32768
