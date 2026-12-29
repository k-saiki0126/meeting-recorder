import json
from pathlib import Path

import pytest

from meeting_recorder.summarize import SummaryError, build_input, parse_result, summarize


def test_summary_text_is_taken_from_a_successful_run() -> None:
    stdout = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "# 定例\n"})

    assert parse_result(stdout) == "# 定例\n"


def test_a_run_that_reports_an_error_is_not_saved_as_a_summary() -> None:
    stdout = json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Limit reached"})

    with pytest.raises(SummaryError):
        parse_result(stdout)


def test_output_that_is_not_json_is_an_error() -> None:
    with pytest.raises(SummaryError):
        parse_result("Not logged in")


def test_an_empty_result_is_an_error() -> None:
    with pytest.raises(SummaryError):
        parse_result(json.dumps({"is_error": False, "result": "  "}))


def test_the_transcript_is_fenced_off_from_the_instructions() -> None:
    text = build_input("議事録を書いてください", "WEBVTT\n")

    assert text == "議事録を書いてください\n\n<transcript>\nWEBVTT\n</transcript>\n"


def test_the_glossary_is_handed_over_ahead_of_the_transcript() -> None:
    text = build_input("議事録を書く", "WEBVTT\n", "DX: デジタル化\n")

    assert (
        text
        == "議事録を書く\n\n<glossary>\nDX: デジタル化\n</glossary>\n\n<transcript>\nWEBVTT\n</transcript>\n"
    )


def test_a_missing_claude_command_is_reported_not_raised_as_a_crash(tmp_path: Path) -> None:
    with pytest.raises(SummaryError, match="見つかりません"):
        summarize("no-such-claude-command", "prompt", "WEBVTT\n", tmp_path)
