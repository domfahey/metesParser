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
from mp_verify.closure import verify_closure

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
        # Abbreviated or oddly marked seconds are seconds too.
        "delta: 90°00' and 70 secs.",
        "delta: 90°00', 70 secs",
        "delta: 90 degs. 00 mins. 70 secs.",
        "delta: 90 degs., 70 mins.",
        "delta: 90°00' and 70 s.",
        "delta: 90°00' and 70“",
        "delta: 90°00' and 70´´",
        "delta: 90°00' and seventy secs.",
        # Neither a complete second nor a plain monument size: never guessed.
        "delta of 90°00', 70\" iron pipe",
        "delta of 90°00', 6\" offset",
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
        "45 degs. 30 mins. 15 secs.",
        "45°30' and 15 secs.",
        "45°30', 15\" to an iron pin",
        "45°30', 15\" and an arc length of 50 feet",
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


@pytest.mark.parametrize(
    "size",
    [
        '6" iron pipe',
        "6″ iron pipe",
        '12" oak tree',
        '5/8" rebar',
        '1 1/2" iron pipe',
        '4" x 4" concrete monument',
        '2" diameter pin',
    ],
)
@pytest.mark.parametrize("joiner", [", ", " and ", ", and "])
def test_monument_size_after_the_minutes_is_not_seconds(joiner, size):
    info = extract_curve_info(
        CURVE.format(elements=f"having a radius of 100 feet, delta of 90°00′{joiner}{size}")
    )
    assert "malformed_element_error" not in info
    assert info["delta_deg"] == 90.0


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
        "00', 6\" " + "a " * 1500,
        "00', 6\"" + "x " * 1500,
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
        "degree of curvature: 2°00' and 70 secs.",
        "degree of curvature of 2°, degree of curvature of 3°",
        # A stated curvature the label does not lead straight to is reported, not skipped.
        "degree of curvature per schedule 2°00' and 70″",
        "degree of curvature per schedule 2°00'",
        "degree of curve, as shown on said plat, of 2°",
        "degree of curvature of 2",
        "degree\u2011of\u2011curvature of 2°70'",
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


@pytest.mark.parametrize(
    "clause",
    [
        "degree of curvature as shown on said plat, a chord bearing of North 45 degrees East",
        "degree of curvature as shown on said plat; forming a 90° angle with Main Street",
        "degree of curvature not stated",
    ],
)
def test_other_angles_are_not_an_unread_degree_of_curvature(clause):
    info = extract_curve_info(CURVE.format(elements=f"radius of 100 feet, delta of 20°, {clause}"))
    assert "malformed_element_error" not in info
    assert info["radius_ft"] == pytest.approx(100.0)


# --- Which angle is the central angle ------------------------------------------------


def test_unrelated_angle_after_the_radius_is_not_the_central_angle():
    info = extract_curve_info(
        "thence along a curve to the right having a radius of 100 feet, forming a 90° "
        "angle with Main Street, an arc length of 50.00 feet to a point"
    )
    assert info["direction"] == "right"
    assert info["radius_ft"] == pytest.approx(100.0)
    assert info["arc_length_ft"] == pytest.approx(50.0)
    assert info.get("delta_deg") is None
    assert "malformed_element_error" not in info


# North, a curve right through 90 degrees (radius 90 ft), east, south, west: it closes
# only when the curve sweeps the 90 degrees its radius and arc imply.
PARCEL_CURVE = (
    "thence N 0°00'00\" E along a curve to the right having a radius of 90 feet, {angle}, "
    "an arc length of 141.37167 feet"
)
PARCEL = (
    "BEGINNING at a pin; thence N 0°00'00\" E 100.00 feet; " + PARCEL_CURVE + "; "
    "thence N 90°00'00\" E 100.00 feet; thence S 0°00'00\" E 190.00 feet; "
    "thence N 90°00'00\" W 190.00 feet to the point of beginning."
)


@pytest.mark.parametrize(
    "angle",
    [
        "delta-angle of 45°",
        "central\u2011angle of 45°",
        "delta\u2011angle of 45°",
        "included\u2010angle of 45°",
        "central\u2013angle of 45°",
        "central\u00ad angle of 45°",
        "central\u00a0angle of 45°",
        "angle\u2011at\u2011the\u2011center of 45°",
        "∆45°",
        "Δ 45°",
        "Δ: 45°",
        "central-angle 45°",
        "central angle: 45°",
        "central angle is equal to 45°",
        "central angle measuring 45°",
        "central angle, being 45°",
        "central angle (delta) of 45°",
        "central angle (45°)",
        "central angle of said curve being 45°",
        "included angle of 45°",
        "angle at the center of 45°",
        "delta is 45 degrees",
    ],
)
def test_explicit_central_angle_is_read_and_its_contradiction_fails(angle):
    info = extract_curve_info(PARCEL_CURVE.format(angle=angle))
    assert "malformed_element_error" not in info
    assert info["delta_deg"] == pytest.approx(45.0)
    calls, _ = extract_calls(PARCEL.format(angle=angle), strict=False)
    assert len(calls) == 5
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "angle",
    [
        "central angle per bearing schedule 45°",
        "delta per bearing schedule 45°",
        "DELTA PER SCHEDULE 45°",
        "Delta Per Bearing Schedule 45°",
        "Delta Per Plat Tract Table 45°",
        "Delta As Shown On County Road Plat 45°",
        "Delta Shown 45°",
        "central\u2011angle per bearing schedule 45°",
        "central angle, as shown on said plat, of 45°",
        "central angle of 45 ½°",
        "central angle of forty-five degrees",
        "central angle of 45",
        "delta 45-00-00",
        # Every stated angle counts, not only the first.
        "central angle measuring 90°, delta of 45°",
        "central angle being 90°, delta of 45°70'",
        "central angle of 90°, delta per bearing schedule 45°",
        "central angle per bearing schedule 45°, delta of 90°",
        "central angle of 90° or 45°",
        "central angles of 90° and 45°",
        "central angle of 90°00'00\" (45°)",
    ],
)
def test_unreadable_or_conflicting_central_angle_blocks_verification(angle):
    info = extract_curve_info(PARCEL_CURVE.format(angle=angle))
    assert "(delta_deg)" in str(info.get("malformed_element_error"))
    assert info.get("delta_deg") is None
    skipped = []
    calls, _ = extract_calls(PARCEL.format(angle=angle), strict=False, skipped_courses=skipped)
    assert [skip.course for skip in skipped] == [2]
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "angle",
    [
        "central angle measuring 90°00'00\"",
        "∆90°",
        "central angle of 90°, delta of 90°00'00\"",
        "central angle of 90 degrees, degree of curvature of 63°39'43\"",
    ],
)
def test_consistent_central_angle_verifies(angle):
    calls, _ = extract_calls(PARCEL.format(angle=angle), strict=False)
    assert calls[1].delta_deg == pytest.approx(90.0)
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "clause",
    [
        "the central angle thereof not being stated, bearing N 45° E",
        "a central angle as shown on said plat, a chord bearing of North 45 degrees East",
        "a central angle as shown on said plat, degree of curvature of 2°",
        "a central angle as shown on said plat, D=2°",
        "a central angle as shown on said plat; forming a 90° angle with Main Street",
        "through Delta Township, forming a 90° angle with Main Street",
        "along DELTA ROAD, forming a 90° angle with Main Street",
        "along Delta Ridge Road, forming a 90° angle with Main Street",
        "through the City of Delta, County of Delta, forming a 90° angle with Main Street",
    ],
)
def test_other_angles_are_not_an_unread_central_angle(clause):
    info = extract_curve_info(
        f"thence along a curve to the right, radius of 100 feet, arc length of 50 feet, {clause}"
    )
    assert info.get("delta_deg") is None
    assert "malformed_element_error" not in info


# --- Which curve the direction and radius belong to -----------------------------------


@pytest.mark.parametrize(
    "wording",
    [
        "turning to the right, along a curve to the left having a radius of 90 feet",
        "leaving a curve having a radius of 45 feet, along a curve to the left having a radius "
        "of 90 feet",
        "along a curve to the right having a radius of 45 feet",
        "leaving a curve having a radius of 90 feet, along a curve to the right having a radius "
        "of 45 feet",
        "leaving a curve to the right having a radius of 90 feet, along a curve to the left",
        "from a curve having a radius of 90 feet, along a curve to the right having a radius of "
        "45 feet",
        "departing from said curve having a radius of 90 feet and running along a curve to the "
        "right having a radius of 45 feet",
    ],
)
def test_wrong_curve_is_never_replaced_by_an_unrelated_element(wording):
    parcel = PARCEL.format(angle="central angle of 90°").replace(
        "along a curve to the right having a radius of 90 feet", wording
    )
    assert wording in parcel
    calls, _ = extract_calls(parcel, strict=False, skipped_courses=[])
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    ("wording", "direction", "radius"),
    [
        ("turning to the right, along a curve to the left, radius of 45 feet", "left", 45.0),
        (
            "leaving a curve having a radius of 90 feet, along a curve to the right having a "
            "radius of 45 feet",
            "right",
            45.0,
        ),
        (
            "leaving a curve to the left having a radius of 90 feet, along a curve to the right "
            "having a radius of 45 feet",
            "right",
            45.0,
        ),
        (
            "from a curve to the left having a radius of 90 feet, curving to the right with a "
            "radius of 45 feet",
            "right",
            45.0,
        ),
        # The curve left behind lends the course nothing.
        ("leaving a curve having a radius of 90 feet, along a curve to the right", "right", None),
        ("leaving a curve having a radius of 90 feet, along the curve to the right", "right", None),
        # "the curve" after "from" is the curve already described.
        (
            "from the beginning of a curve to the right having a radius of 45 feet, along the "
            "curve to the right",
            "right",
            45.0,
        ),
        # The radius may come before the direction.
        ("having a radius of 45 feet, along a curve to the right", "right", 45.0),
        ("leaving said road, along a curve to the right, radius of 45 feet", "right", 45.0),
        # The curve the course ends on is the next course's.
        (
            "along a curve to the right having a radius of 45 feet to the beginning of a curve "
            "to the left having a radius of 90 feet",
            "right",
            45.0,
        ),
        (
            "with a radius of 45 feet along a curve to the right to the beginning of a curve "
            "to the left having a radius of 90 feet",
            "right",
            45.0,
        ),
        (
            "along a curve turning to the left with a radius of 45 feet to the point of a curve "
            "to the right",
            "left",
            45.0,
        ),
        # The only stated direction or radius is still read.
        ("from the beginning of a curve to the right, radius of 45 feet", "right", 45.0),
        ("along a curve, turning towards the left, radius of 45 feet", "left", 45.0),
    ],
)
def test_direction_and_radius_come_from_the_curve_being_run(wording, direction, radius):
    info = extract_curve_info(f"thence {wording}, an arc length of 50 feet to a point")
    assert info["direction"] == direction
    assert info.get("radius_ft") == (None if radius is None else pytest.approx(radius))
    assert info["arc_length_ft"] == pytest.approx(50.0)


def test_central_angle_of_the_curve_left_behind_is_not_a_conflict():
    info = extract_curve_info(
        "thence leaving a curve having a central angle of 45°, along a curve to the right having "
        "a radius of 90 feet, a central angle of 90°"
    )
    assert "malformed_element_error" not in info
    assert info["delta_deg"] == pytest.approx(90.0)


# --- Repeated curve clauses ----------------------------------------------------------


@pytest.mark.parametrize(
    "clause",
    [
        "curve to the right radius of 1 feet ",
        "curve to the right, central angle as shown, ",
        "leaving a curve ",
        "leaving a curve radius of 1 feet along a curve to the right ",
        "to the beginning of a curve to the right ",
    ],
)
def test_repeated_incomplete_curve_clauses_are_read_in_bounded_time(clause):
    started = time.perf_counter()
    extract_curve_info(clause * 200 + "x")
    assert time.perf_counter() - started < 1.0
