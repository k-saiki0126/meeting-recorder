import threading
import time
from pathlib import Path
from typing import Any

import pyaudiowpatch as pyaudio

from meeting_recorder.model import SAMPLE_RATE, TRACKS, Track
from meeting_recorder.pcm import Downsampler, Int16, silence_to_insert

_TOLERANCE = SAMPLE_RATE // 5


def track_path(directory: Path, track: Track) -> Path:
    return directory / f"{track}.pcm"


class TrackWriter:
    """Appends 16 kHz mono samples to a raw PCM file, padded so its length follows the wall clock.

    Raw PCM has no header, so a recording survives the process being killed.
    """

    def __init__(self, path: Path, started: float) -> None:
        self._file = path.open("wb")
        self._started = started
        self._written = 0
        self._peak = 0
        self._lock = threading.Lock()

    def write(self, samples: Int16, now: float) -> None:
        with self._lock:
            if self._file.closed:
                return
            gap = silence_to_insert(now - self._started, self._written, len(samples), _TOLERANCE)
            self._file.write(bytes(gap * 2))
            self._file.write(samples.tobytes())
            self._written += gap + len(samples)
            if samples.size:
                # Convert before negating so that -32768 is representable.
                self._peak = max(self._peak, int(samples.max()), -int(samples.min()))

    def take_peak(self) -> int:
        """Peak since the last poll, including zero when loopback stopped sending data."""
        with self._lock:
            peak, self._peak = self._peak, 0
            return peak

    def close(self, now: float) -> None:
        with self._lock:
            tail = silence_to_insert(now - self._started, self._written, 0, 0)
            self._file.write(bytes(tail * 2))
            self._written += tail
            self._file.close()


class Recorder:
    def __init__(self, directory: Path) -> None:
        self._started = time.perf_counter()
        self._writers = {t: TrackWriter(track_path(directory, t), self._started) for t in TRACKS}
        self._pa: Any = None
        self._streams: list[Any] = []
        self.devices: dict[Track, str] = {}
        try:
            self._open()
        except Exception:
            # The microphone may already be live when opening loopback fails.
            self.stop()
            raise

    def _device(self, track: Track) -> dict[str, Any]:
        if track == "loop":
            return dict(self._pa.get_default_wasapi_loopback())
        wasapi = self._pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        return dict(self._pa.get_device_info_by_index(wasapi["defaultInputDevice"]))

    def _open(self) -> None:
        self._pa = pyaudio.PyAudio()
        for track, writer in self._writers.items():
            device = self._device(track)
            rate = int(device["defaultSampleRate"])
            down = Downsampler(rate, int(device["maxInputChannels"]))

            def on_audio(
                data: bytes,
                _frames: int,
                _time: object,
                _status: int,
                down: Downsampler = down,
                writer: TrackWriter = writer,
            ) -> tuple[None, int]:
                writer.write(down.feed(data), time.perf_counter())
                return (None, pyaudio.paContinue)

            self.devices[track] = str(device["name"])
            self._streams.append(
                self._pa.open(
                    format=pyaudio.paInt16,
                    channels=int(device["maxInputChannels"]),
                    rate=rate,
                    input=True,
                    input_device_index=device["index"],
                    frames_per_buffer=rate // 10,
                    stream_callback=on_audio,
                )
            )

    def _close_streams(self) -> None:
        try:
            for stream in self._streams:
                stream.stop_stream()
                stream.close()
        finally:
            self._streams = []
            if self._pa is not None:
                self._pa.terminate()
                self._pa = None

    def healthy(self) -> bool:
        return all(stream.is_active() for stream in self._streams)

    def take_peaks(self) -> dict[Track, int]:
        return {track: writer.take_peak() for track, writer in self._writers.items()}

    def reopen(self) -> None:
        """Reattach to the current default devices, e.g. after earphones were plugged in."""
        self._close_streams()
        self._open()

    def stop(self) -> float:
        now = time.perf_counter()
        try:
            self._close_streams()
        finally:
            for writer in self._writers.values():
                writer.close(now)
        return now - self._started
