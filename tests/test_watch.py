from uuid import uuid4

import pytest

from meeting_recorder.watch import Meetings, ZoomEnd, claim, is_claimed, meet_name, release

A, B, NONE = {"a"}, {"b"}, set[str]()


def test_a_meeting_starts_the_recorder_once() -> None:
    meetings = Meetings(10)
    assert not meetings.started(NONE, NONE, 0)
    assert meetings.started(A, A, 2)
    assert not meetings.started(A, A, 4)


def test_hiding_the_meeting_window_does_not_start_a_second_recording() -> None:
    meetings = Meetings(10)
    assert meetings.started(A, A, 0)
    assert not meetings.started(NONE, A, 60)
    assert not meetings.started(A, A, 120)


def test_a_brief_gap_is_the_same_meeting_but_a_later_meeting_is_new() -> None:
    meetings = Meetings(10)
    assert meetings.started(A, A, 0)
    assert not meetings.started(NONE, NONE, 2)
    assert not meetings.started(A, A, 4)
    assert not meetings.started(NONE, NONE, 6)
    assert not meetings.started(NONE, NONE, 20)
    assert meetings.started(A, A, 22)


def test_the_helper_alone_is_not_a_meeting() -> None:
    assert not Meetings(10).started(NONE, A, 0)


def test_another_meeting_starts_right_after_the_first() -> None:
    meetings = Meetings(600)
    assert meetings.started(A, NONE, 0)
    assert meetings.started(B, NONE, 2)
    assert not meetings.started(A, NONE, 4)


@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("Meet - hag-tvoh-naf - Google Chrome", "hag-tvoh-naf"),
        ("Meet - hag-tvoh-naf", "hag-tvoh-naf"),
        ("Meet \u2013 週次定例 - Google Chrome", "週次定例"),
        ("Meet - Google Chrome", None),
        ("Google Meet - Google Chrome", None),
        ("meet.google.com/hag-tvoh-naf?authuser=0 - Google Chrome", None),
        ("Meeting notes - Google Chrome", None),
    ],
)
def test_only_an_open_meet_meeting_has_a_name(title: str, name: str | None) -> None:
    assert meet_name(title) == name


def test_only_one_holder_of_a_name_until_it_is_released() -> None:
    name = f"MeetingRecorder.Test.{uuid4()}"
    handle = claim(name)
    assert handle is not None
    assert is_claimed(name)
    assert claim(name) is None
    release(handle)
    assert not is_claimed(name)


def test_the_end_of_zoom_is_noticed_after_a_pause_not_when_it_is_minimized() -> None:
    zoom = ZoomEnd()
    zoom.update(True, True, 0)
    zoom.update(False, True, 60)
    assert not zoom.over
    zoom.update(False, False, 65)
    assert not zoom.over
    zoom.update(False, False, 70)
    assert zoom.over


def test_coming_back_to_zoom_calls_off_the_end() -> None:
    zoom = ZoomEnd()
    zoom.update(True, True, 0)
    zoom.update(False, False, 10)
    assert zoom.over
    zoom.update(True, True, 12)
    assert not zoom.over


def test_a_recording_without_zoom_never_ends_this_way() -> None:
    zoom = ZoomEnd()
    zoom.update(False, False, 0)
    zoom.update(False, True, 2)
    zoom.update(False, False, 100)
    assert not zoom.over


def test_going_on_recording_silences_it_until_another_zoom_meeting_ends() -> None:
    zoom = ZoomEnd()
    zoom.update(True, True, 0)
    zoom.update(False, False, 10)
    zoom.dismiss()
    zoom.update(False, False, 100)
    assert not zoom.over
    zoom.update(True, True, 110)
    zoom.update(False, False, 120)
    assert zoom.over
