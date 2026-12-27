"""Stated curve angles are read whole or block the course; none is dropped or borrowed."""

import math
import time

import pytest
from mp_parse.calls import (
    ARC_COMPUTED_NOTE,
    extract_calls,
    extract_curve_info,
    extract_single_call,
)

CURVE = "thence along a curve to the right, {elements}, to a point"


def _assert_blocked(elements: str, field: str) -> None:
    """The course raises alone and is skipped, never kept, inside a description."""
    course = CURVE.format(elements=elements)
    with pytest.raises(ValueError, match=rf"Malformed curve element \({field}\)"):
        extract_single_call(course, 1)
    skipped = []
    calls, _ = extract_calls(
        f"BEGINNING at a pin; thence N 0° E 100 feet; {course}; "
        "thence S 0° W 100 feet to the point of beginning.",
        strict=False,
        skipped_courses=skipped,
    )
    assert [call.course for call in calls] == [1, 3]
    assert [skip.course for skip in skipped] == [2]


# --- Central-angle minutes and seconds -----------------------------------------------


@pytest.mark.parametrize(
    "angle",
    [
        "a central angle of 45°70'",
        "a central angle of 45°30'70\"",
        "delta of 90°70 '",
        "central angle of 45 ° 30 ' 70 \"",
        "central angle of 45°70′",
        "central angle of 45 degrees, 70 minutes",
        "central angle of 45 degrees and 70 minutes",
        "central angle of 45 degrees 30 minutes, and 70 seconds",
        # Marked seconds after a comma or "and".
        "delta: 90°00' and 70″",
        "delta: 90°00', 70″",
        "delta of 90°00',70\"",
        "delta of 90°00' & 70\"",
        "delta of 90°-70'",
        "delta of 90°00'-70\"",
        "delta of 90°00' (70\")",
        "delta of 90°00' and also 70\"",
        # Minutes or a length, seconds or inches: never guessed.
        'delta of 90°, 6" iron pin',
        "delta of 90°, 70'",
        "delta of 90° and 70'",
        # A component with no mark, or a worded one, is neither dropped nor guessed.
        "central angle of 45°30",
        "central angle of 45° 30' 15",
        "central angle of 45° 30½'",
        "central angle of 45 degrees thirty minutes",
    ],
)
def test_malformed_central_angle_component_blocks_the_course(angle):
    _assert_blocked(f"having a radius of 100 feet, {angle}", "delta_deg")


@pytest.mark.parametrize(
    "angle",
    [
        "45°30'15\"",
        "45 ° 30 ' 15 \"",
        "45º30′15″",
        "45°30’15”",
        "45°-30'-15\"",
        "45°30' and 15″",
        "45°30', 15″",
        "45°30',15\"",
        "45 degrees 30 minutes 15 seconds",
        "45 degrees, 30 minutes and 15 seconds",
        "45 deg. 30 min. 15 sec.",
    ],
)
def test_every_spelling_of_a_complete_central_angle_is_read_whole(angle):
    info = extract_curve_info(
        CURVE.format(elements=f"having a radius of 100 feet, a central angle of {angle}")
    )
    assert "malformed_element_error" not in info
    assert info["delta_deg"] == pytest.approx(45 + 30 / 60 + 15 / 3600)


@pytest.mark.parametrize(
    "length", [" 100 feet", " 100 1/2 feet", " 2 chains", ", 100.50'", ", 100' 6\""]
)
def test_length_after_an_angle_is_not_an_angle_component(length):
    info = extract_curve_info(
        f"thence along a curve to the right having a radius of 100 feet, delta of 45°30'{length} "
        "to a point"
    )
    assert "malformed_element_error" not in info
    assert info["delta_deg"] == pytest.approx(45.5)


@pytest.mark.parametrize("angle", ["45°30'", "45°  30 '", "45 degrees 30'", "45°-30'", "45˚ 30′"])
def test_central_angle_minutes_are_never_the_course_length(angle):
    course = f"thence along a curve to the right, radius of 100 feet, central angle of {angle}"
    stated = extract_single_call(f"{course}, a distance of 50 feet to a point", 1)
    assert stated is not None
    assert stated.delta_deg == pytest.approx(45.5)
    assert stated.distance_ft == pytest.approx(50.0)
    computed = extract_single_call(f"{course} to a point", 1)
    assert computed is not None
    assert computed.distance_ft == pytest.approx(100 * math.radians(45.5))
    assert ARC_COMPUTED_NOTE in (computed.notes or "")


@pytest.mark.parametrize(
    "tail",
    [
        "-" * 3000,
        "a-" * 1500,
        "a" * 3000,
        " " * 3000 + "x",
        "1" * 3000,
        "delta " * 2000,
        ", " * 2000,
    ],
)
def test_text_after_a_central_angle_is_scanned_in_bounded_time(tail):
    started = time.perf_counter()
    extract_curve_info(f"curve to the right, radius of 100 feet, central angle of 45° {tail}")
    assert time.perf_counter() - started < 1.0


# --- Degree of curvature -------------------------------------------------------------


@pytest.mark.parametrize("radius", ["", "having a radius of 100 feet, "])
@pytest.mark.parametrize(
    "curvature",
    [
        "degree of curvature of 2°70'",
        "degree of curvature of 2°30'70\"",
        "degree of curve 2°70 '",
        "degree of curvature = 2°70'",
        # Marked seconds after a comma or "and".
        "degree of curvature: 2°00', 70″",
        "degree of curvature of 2°00' and 70″",
        "degree of curvature of 2°, degree of curvature of 3°",
    ],
)
def test_malformed_degree_of_curvature_blocks_the_course(radius, curvature):
    _assert_blocked(f"{radius}{curvature}, delta of 20°", "degree_of_curvature")


@pytest.mark.parametrize("curvature", ["of 2°30'", ": 2°30'", "= 2 degrees 30 minutes"])
def test_degree_of_curvature_gives_the_radius_only_when_none_is_stated(curvature):
    elements = f"degree of curvature {curvature}, delta of 20 degrees"
    derived = extract_curve_info(CURVE.format(elements=elements))
    assert derived["radius_ft"] == pytest.approx(5729.578 / 2.5, rel=1e-4)
    stated = extract_curve_info(CURVE.format(elements=f"radius of 100 feet, {elements}"))
    assert stated["radius_ft"] == pytest.approx(100.0)
    assert derived["delta_deg"] == stated["delta_deg"] == pytest.approx(20.0)
