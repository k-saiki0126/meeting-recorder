"""Manual check: record both tracks for a few seconds while a wav plays, then print levels."""

import sys
import time
import winsound
from pathlib import Path

import numpy as np

from meeting_recorder.pcm import read_pcm
from meeting_recorder.record import Recorder, track_path

seconds = float(sys.argv[1])
directory = Path(sys.argv[2])
directory.mkdir(parents=True, exist_ok=True)
recorder = Recorder(directory)
print(recorder.devices)
if len(sys.argv) > 3:
    winsound.PlaySound(sys.argv[3], winsound.SND_FILENAME | winsound.SND_ASYNC)
time.sleep(seconds)
print("healthy:", recorder.healthy())
total = recorder.stop()
winsound.PlaySound(None, 0)
for track in ("mic", "loop"):
    pcm = read_pcm(track_path(directory, track))
    rms = float(np.sqrt(np.mean(pcm**2)))
    print(
        f"{track}: {len(pcm) / 16000:.2f}s of {total:.2f}s rms={rms:.4f} peak={float(np.abs(pcm).max()):.4f}"
    )
