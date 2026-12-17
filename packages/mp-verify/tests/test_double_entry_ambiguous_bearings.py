"""Double entry still compares bearings that neither entry could resolve to an azimuth."""

import pytest
from mp_models import DeedCall
from mp_parse import extract_calls
from mp_verify.closure import compare_double_entry

CURVE = (
    " along a curve to the right with a radius of 100 feet, an arc length of 50 feet, "
    "chord bearing N 60°00'00\" E, chord distance 49.48 feet"
)


def _calls(course: str) -> list[DeedCall]:
    return extract_calls(f"THENCE {course}")[0]


@pytest.mark.parametrize("tail", [CURVE, " 100 feet"])
@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("S 10.3000° W", "S 40.2000° W"),
        ("S 10.30° W", "S 40.20° W"),
        ("S 10.3° W", "S 40.2° W"),
    ],
)
def test_different_ambiguous_bearings_are_a_discrepancy(first, second, tail):
    found = compare_double_entry(_calls(first + tail), _calls(second + tail))
    assert len(found) == 1
    assert first in found[0] and second in found[0]


def test_spacing_and_case_are_not_a_discrepancy():
    assert (
        compare_double_entry(_calls("S 10.3000° W 100 feet"), _calls("s  10.3000°W 100 feet")) == []
    )


def test_different_unread_curve_tangents_are_a_discrepancy():
    first, second = _calls("S 95°30'00\" W" + CURVE), _calls("S 96°30'00\" W" + CURVE)
    assert compare_double_entry(first, second)
    assert compare_double_entry(first, first) == []


def test_an_unread_curve_tangent_differs_from_none_stated():
    assert compare_double_entry(_calls("S 10.3000° W" + CURVE), _calls(CURVE))
