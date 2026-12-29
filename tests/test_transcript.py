from datetime import datetime

from meeting_recorder.model import Utterance
from meeting_recorder.transcript import file_stem, render_vtt


def test_vtt_has_cue_times_and_one_labelled_line_per_utterance() -> None:
    vtt = render_vtt([Utterance(3661.5, 3663.25, "次の議題です")])

    assert vtt == "WEBVTT\n\n01:01:01.500 --> 01:01:03.250\n会議: 次の議題です\n"


def test_a_colon_in_the_speech_stays_inside_the_text_after_the_label() -> None:
    vtt = render_vtt([Utterance(0.0, 2.0, "開始は10:30です")])

    assert vtt.splitlines()[-1] == "会議: 開始は10:30です"


def test_vtt_of_a_silent_meeting_is_still_a_valid_file() -> None:
    assert render_vtt([]) == "WEBVTT\n"


def test_file_stem_carries_the_start_time_the_archive_reads_back() -> None:
    assert file_stem(datetime(2026, 12, 29, 14, 5), "定例") == "2026-12-29 14-05 定例"


def test_file_stem_drops_characters_windows_rejects() -> None:
    assert file_stem(datetime(2026, 1, 2, 9, 0), "A社: 見積/相談?") == "2026-01-02 09-00 A社  見積 相談"


def test_file_stem_without_a_title_gets_a_default() -> None:
    assert file_stem(datetime(2026, 1, 2, 9, 0), "") == "2026-01-02 09-00 会議"
