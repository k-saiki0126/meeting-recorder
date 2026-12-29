import time
from pathlib import Path

import numpy as np
import pytest

from meeting_recorder.model import SAMPLE_RATE
from meeting_recorder.pcm import Downsampler, Float32, mix, read_pcm, silence_to_insert
from meeting_recorder.record import TrackWriter


def _tone(rate: int, seconds: float, channels: int) -> bytes:
    t = np.arange(int(rate * seconds)) / rate
    mono = (np.sin(2 * np.pi * 440 * t) * 10000).astype(np.int16)
    return np.repeat(mono[:, None], channels, axis=1).tobytes()


@pytest.mark.parametrize("rate", [16000, 44100, 48000])
def test_downsampled_length_matches_the_duration_however_it_is_chunked(rate: int) -> None:
    data = _tone(rate, 2.0, channels=2)
    down = Downsampler(rate, channels=2)
    chunk = 4 * 1001

    out = np.concatenate([down.feed(data[i : i + chunk]) for i in range(0, len(data), chunk)])

    assert abs(len(out) - 2 * SAMPLE_RATE) <= 1


def test_downsampling_keeps_the_pitch() -> None:
    down = Downsampler(48000, channels=2)

    out = down.feed(_tone(48000, 1.0, channels=2)).astype(np.float64)

    spectrum = np.abs(np.fft.rfft(out))
    assert abs(int(spectrum.argmax()) * SAMPLE_RATE / len(out) - 440) < 2


def _voice(seconds: float, level: float, start: float = 0.0, total: float = 2.0) -> Float32:
    t = np.arange(int(SAMPLE_RATE * total)) / SAMPLE_RATE
    wave = np.sin(2 * np.pi * 220 * t) * level
    wave[(t < start) | (t >= start + seconds)] = 0
    return wave.astype(np.float32)


def test_speaker_sound_leaking_into_the_mic_is_not_mixed_in_twice() -> None:
    remote = _voice(1.0, 0.3, start=0.5)
    leak = np.roll(remote, 400) * 0.02

    assert np.array_equal(mix(leak, remote), remote)


def test_your_own_voice_is_kept_while_the_pc_is_silent() -> None:
    mine = _voice(1.0, 0.05, start=0.5)

    assert np.array_equal(mix(mine, np.zeros_like(mine)), mine)


def test_your_own_voice_is_kept_when_you_talk_over_the_other_side() -> None:
    remote = _voice(2.0, 0.3)
    mine = _voice(0.5, 0.2, start=1.0)

    mixed = mix(mine, remote)

    assert np.allclose(mixed, np.clip(remote + mine, -1, 1))


def test_with_a_headset_a_quiet_voice_over_the_other_side_is_kept() -> None:
    remote = _voice(2.0, 0.3)
    mine = _voice(0.5, 0.005, start=1.0)

    assert np.allclose(mix(mine, remote), remote + mine)


def test_tracks_of_different_lengths_mix_to_the_longer_one() -> None:
    mixed = mix(_voice(1.0, 0.1, total=1.0), np.zeros(SAMPLE_RATE * 3, dtype=np.float32))

    assert len(mixed) == SAMPLE_RATE * 3


def test_no_silence_is_inserted_while_audio_keeps_pace() -> None:
    assert silence_to_insert(1.0, written=14400, incoming=1600, tolerance=3200) == 0


def test_a_silent_stretch_is_filled_so_the_track_follows_the_clock() -> None:
    assert silence_to_insert(10.0, written=16000, incoming=1600, tolerance=3200) == 160000 - 17600


def test_a_track_that_never_received_audio_is_as_long_as_the_recording(tmp_path: Path) -> None:
    started = time.perf_counter()
    writer = TrackWriter(tmp_path / "loop.pcm", started)

    writer.close(started + 3.0)

    assert len(read_pcm(tmp_path / "loop.pcm")) == 3 * SAMPLE_RATE


def test_audio_arriving_after_silence_lands_at_its_real_time(tmp_path: Path) -> None:
    started = time.perf_counter()
    writer = TrackWriter(tmp_path / "loop.pcm", started)
    burst = np.full(1600, 1000, dtype=np.int16)

    writer.write(burst, started + 5.0)
    writer.close(started + 6.0)

    pcm = read_pcm(tmp_path / "loop.pcm")
    assert len(pcm) == 6 * SAMPLE_RATE
    assert np.flatnonzero(pcm)[0] == 5 * SAMPLE_RATE - 1600
