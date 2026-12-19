"""A garbled quadrant bearing is never read as a due cardinal direction.

"thence S 10*30' W 100 feet" names a quadrant bearing whose degree mark was
misread. Rewriting it as "due South" would invent a bearing, so the rewrite is
skipped and the course fails closed with azimuth None.
"""

from __future__ import annotations

import pytest
from mp_models import DeedCall, SkippedCourse
from mp_parse.calls import extract_calls
from mp_parse.normalizer import expand_assessor_abbreviations

GARBLED = [
    "S 10*30' W",  # asterisk for the degree mark
    "S 1O°30' W",  # letter O for zero
    "S 10o30' W",  # letter o for the degree mark
    "S 10,30' W",  # comma for the degree mark
    "S 95˚30' W",  # ring above (U+02DA) for the degree mark
    "S 10 * 30' W",  # spaced garble
    "N 45~ E",  # tilde for the degree mark
]


@pytest.mark.parametrize("bearing", GARBLED)
def test_garbled_bearing_is_not_rewritten_as_due_cardinal(bearing: str) -> None:
    text = f"thence {bearing} 100 feet to a pin"
    assert "due" not in expand_assessor_abbreviations(text).lower()


@pytest.mark.parametrize("bearing", GARBLED)
@pytest.mark.parametrize("tail", [" 100 feet to a pin", " along Main Street 100 feet to a pin"])
def test_garbled_bearing_course_fails_closed(bearing: str, tail: str) -> None:
    """Strict parsing rejects the course or reads it with no azimuth; it never invents one."""
    text = "THENCE " + bearing + tail
    try:
        calls = extract_calls(text)[0]
    except ValueError as exc:
        assert "Malformed course" in str(exc)
    else:
        _assert_no_invented_bearing(calls)


@pytest.mark.parametrize("bearing", GARBLED)
@pytest.mark.parametrize("tail", [" 100 feet to a pin", " along Main Street 100 feet to a pin"])
def test_garbled_bearing_course_is_not_read_as_due_when_lenient(bearing: str, tail: str) -> None:
    skipped: list[SkippedCourse] = []
    calls = extract_calls("THENCE " + bearing + tail, strict=False, skipped_courses=skipped)[0]
    assert calls or skipped
    _assert_no_invented_bearing(calls)


def _assert_no_invented_bearing(calls: list[DeedCall]) -> None:
    for call in calls:
        assert call.bearing_azimuth_deg_from_north is None
        assert call.notes
        assert "due" not in (call.direction_text or "").lower()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("thence S 289.81 feet", "thence due South 289.81 feet"),
        ("thence S 289.81", "thence due South 289.81"),
        ("thence S 289.81, to a pin", "thence due South 289.81, to a pin"),
        ("thence S 289.81; thence", "thence due South 289.81; thence"),
        ("thence W 100ft to a pin", "thence due West 100 feet to a pin"),
        (
            "thence North 45.5 feet along the West line",
            "thence due North 45.5 feet along the West line",
        ),
        ("thence S 100. thence", "thence due South 100. thence"),
    ],
)
def test_bare_cardinal_distance_still_reads_as_due(text: str, expected: str) -> None:
    assert expand_assessor_abbreviations(text) == expected


def test_bare_cardinal_course_still_reads_due_south() -> None:
    call = extract_calls("THENCE S 100 feet to a pin")[0][0]
    assert call.bearing_azimuth_deg_from_north == 180.0
