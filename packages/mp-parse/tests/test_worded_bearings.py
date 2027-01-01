"""Bearings written in words are read only when the words state exactly one bearing."""

from __future__ import annotations

import pytest
from mp_parse import extract_calls, extract_single_call
from mp_verify import verify_closure

AZIMUTH = 35.2


def first(bearing: str):
    text = (
        f"BEGINNING at a point; thence {bearing} a distance of 100.00 feet to a point; "
        "thence S 10° W 50 feet to the point of beginning."
    )
    calls, _ = extract_calls(text, strict=False)
    return calls[0]


@pytest.mark.parametrize(
    ("bearing", "azimuth"),
    [
        ("NORTH THIRTY-FIVE DEGREES TWELVE MINUTES EAST", 35.2),
        ("North thirty five degrees, twelve minutes and thirty seconds East", 35 + 12.5 / 60),
        ("South two degrees six minutes thirty seconds East", 180 - 2 - 6.5 / 60),
        ("North eighty-one degrees West", 279.0),
        ("South forty-nine degrees 27 minutes West", 180 + 49.45),
        ("South 49 degrees twenty-seven minutes West", 180 + 49.45),
        ("NORTH NO DEG. 23 MIN. WEST", 360 - 23 / 60),
        ("N. thirty-five degrees E.", 35.0),
        ("North thirty-\nfive degrees twelve\nminutes East", 35.2),
    ],
)
def test_words_stating_one_bearing_are_read(bearing: str, azimuth: float) -> None:
    call = first(bearing)
    assert call.bearing_azimuth_deg_from_north == pytest.approx(azimuth)
    assert call.distance_ft == 100.0
    assert call.notes is None


@pytest.mark.parametrize(
    "figures", ["(N 35° 12' E)", "(N. 35 degrees 12 minutes E.)", "(N 35°12'00\" E)"]
)
def test_agreeing_figures_after_the_words_add_no_note(figures: str) -> None:
    call = first(f"NORTH THIRTY-FIVE DEGREES TWELVE MINUTES EAST {figures}")
    assert call.bearing_azimuth_deg_from_north == pytest.approx(AZIMUTH)
    assert call.notes is None


@pytest.mark.parametrize(
    "bearing",
    [
        "North thirty-five degrees twelve minutes East (N 36° 12' E)",
        "North thirty-five degrees twelve minutes East (N 35° 12' W)",
        "North thirty-five degrees twelve minutes East (N 35-12-00 E)",
        "North thirty-five degrees twelve minutes East (N 3[?]° 12' E)",
        "South forty-nine degrees twenty-sevens minutes thirty seconds West",
        "South 49 degrees twenty-sevens minutes West",
        "North thirty-five and one-half degrees East",
        "North ninety-five degrees East",
        "North ninety degrees ten minutes East",
        "North thirty-five degrees sixty minutes East",
        "due  North thirty-five degrees East",
        "North five thirty degrees East",
        "North [?] five degrees East",
        "North thirty-five degrees twelve minutes",
    ],
)
def test_other_wording_leaves_the_bearing_unread(bearing: str) -> None:
    assert first(bearing).bearing_azimuth_deg_from_north is None


def test_single_course_text_is_read_the_same_way() -> None:
    call = extract_single_call(
        "thence North thirty-five degrees twelve minutes East one hundred feet to a pin", 1
    )
    assert call is not None
    assert call.bearing_azimuth_deg_from_north == pytest.approx(AZIMUTH)
    assert call.distance_ft == 100.0


def test_parcel_stated_wholly_in_words_verifies() -> None:
    text = (
        "BEGINNING at a pin; thence North thirty-five degrees twelve minutes East one hundred "
        "feet to a pin; thence South fifty-four degrees forty-eight minutes East fifty feet to "
        "a pin; thence South thirty-five degrees twelve minutes West one hundred feet to a pin; "
        "thence North fifty-four degrees forty-eight minutes West fifty feet to the point of "
        "beginning."
    )
    calls, _ = extract_calls(text, strict=True)
    result = verify_closure(calls)
    assert len(calls) == 4 and result.is_fully_verified()
    assert result.area_sq_ft == pytest.approx(5000.0)
