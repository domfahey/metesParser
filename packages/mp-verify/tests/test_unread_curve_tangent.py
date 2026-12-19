"""A stated tangent the parser cannot read blocks a curve its chord could still place."""

import math

import pytest
from mp_export import calls_to_csv, csv_to_calls, export_verified_csv
from mp_models import DeedCall
from mp_parse import extract_calls
from mp_verify import verify_closure

CURVE = (
    "along a curve to the right with a radius of 100 feet, an arc length of 50 feet, "
    "chord bearing N 60°00'00\" E, chord distance 49.48 feet"
)


def _quadrant(dx: float, dy: float) -> str:
    angle = math.degrees(math.atan2(abs(dx), abs(dy)))
    minutes, seconds = divmod(round(angle * 3600, 4), 60)
    degrees, minutes = divmod(minutes, 60)
    return (
        f"{'N' if dy >= 0 else 'S'} {int(degrees)}°{int(minutes):02d}'{seconds:07.4f}\" "
        f"{'E' if dx >= 0 else 'W'}"
    )


def _closed_deed(first_course: str) -> str:
    """The curve's chord and three straight courses close, whatever the tangent says."""
    x, y = 49.48 * math.sin(math.radians(60)), 49.48 * math.cos(math.radians(60))
    corners = [(x, y), (x, y - 150), (0.0, y - 150), (0.0, 0.0)]
    lines = "".join(
        f"; THENCE {_quadrant(b[0] - a[0], b[1] - a[1])} {math.dist(a, b):.4f} feet"
        for a, b in zip(corners, corners[1:], strict=False)
    )
    return f"BEGINNING at a pin; THENCE {first_course}{lines} to the point of beginning."


def _calls(first_course: str) -> list[DeedCall]:
    calls, _tracts = extract_calls(_closed_deed(first_course))
    return calls


@pytest.mark.parametrize(
    "tangent",
    [
        # Packed DMS or decimal degrees (ADR 0008, ADR 0009).
        "S 10.3000° W",
        "S 10.30° W",
        "S 10.5° W",
        # Out of range, or a form no bearing pattern reads.
        "S 95°30'00\" W",
        "S 95-30-00 W",
        "S 10°75'00\" W",
        "South 95 degrees 30 minutes West",
        "S10.3000° W",
        "S 10.5 deg W",
        'S 10°30´00" W',
        "S (10.5°) W",
    ],
)
@pytest.mark.parametrize("placement", ["before", "after"])
def test_unreadable_stated_tangent_blocks_verified_export(tmp_path, tangent, placement):
    course = (
        f"{tangent} {CURVE}" if placement == "before" else f"{CURVE}, tangent bearing {tangent}"
    )
    calls = _calls(course)
    assert calls[0].bearing_azimuth_deg_from_north is None
    result = verify_closure(calls)
    assert not result.is_fully_verified()
    assert any(warning.startswith("Course 1: ") for warning in result.warnings)
    with pytest.raises(ValueError):
        export_verified_csv(calls, result, str(tmp_path / "parcel.csv"))


@pytest.mark.parametrize(
    "wording",
    [
        "S 10°30'",
        "azimuth 190°30'",
        "on an azimuth of 190.5",
        "at an interior angle of 95°30'",
        "southwesterly at an angle of 95 degrees",
    ],
)
def test_any_unread_angle_before_the_curve_blocks(wording):
    calls = _calls(f"{wording} {CURVE}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert "tangent bearing not read: " in (calls[0].notes or "")
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize("tangent", ["S 95° W", "S 10.3000° W", "azimuth 190°30'"])
@pytest.mark.parametrize(
    ("curve", "tail"),
    [
        (CURVE, ", to a point on the line of lands bearing N 45°40' E"),
        (CURVE.replace("a curve", "a non-tangent curve"), ", to a point due North of a stone"),
    ],
)
def test_a_later_bearing_never_replaces_an_unread_tangent(tangent, curve, tail):
    calls = _calls(f"{tangent} {curve}{tail}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


def test_an_unread_tangent_beside_a_read_neighbour_bearing_blocks():
    calls = _calls(f"along lands bearing N 45°40' E, S 95°30'00\" W {CURVE}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


def test_a_read_tangent_is_kept_beside_a_stated_turning_angle():
    call = _calls(f"N 45°40' E, at an angle of 95°30' from Main Street, {CURVE}")[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45 + 40 / 60)
    assert "not read" not in (call.notes or "")


@pytest.mark.parametrize("tangent", ["S 10.3000° W", "S 95°30'00\" W"])
def test_unreadable_tangent_still_blocks_after_a_csv_round_trip(tmp_path, tangent):
    path = tmp_path / "calls.csv"
    calls_to_csv(_calls(f"{tangent} {CURVE}"), str(path))
    assert not verify_closure(csv_to_calls(str(path))).is_fully_verified()


def test_unreadable_tangent_is_kept_verbatim_in_the_notes():
    call = _calls(f"S 95°30'00\" W {CURVE}")[0]
    assert "tangent bearing not read: 'S 95°30\\'00\" W'" in (call.notes or "")


def test_curve_that_states_no_tangent_still_verifies_by_its_chord():
    calls = _calls(CURVE)
    assert "not read" not in (calls[0].notes or "")
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "wording",
    [
        "along Lot N 12-3 E and",
        "along Route N 9-1 E and",
        "along Parcel A N 12-3 E and",
        "along Section 12 N 1-2 E and",
        "along Parcel A N 10 E and",
        "with a delta of 28°38'52\"",
        "through a central angle of 28°38'52\"",
        "with delta (28°38'52\")",
        "with a central angle (delta) of 28°38'52\"",
        "with a degree of curvature (D) of 57°17'45\"",
        "by a delta angle = 28°38'52\"",
        "along a 57°17'45\" curve and",
        "with a degree of curve of 57°17'45\"",
    ],
)
def test_labels_widths_and_curve_elements_are_not_unread_tangents(wording):
    calls = _calls(f"{wording} {CURVE}")
    assert "not read" not in (calls[0].notes or "")
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "tail",
    [
        ", to a point on the line of lands bearing N 95° E",
        ", to lands whose line bears S 95°30' W",
        ", to Parcel A N 12-3 E",
        ", through a central angle of 28°38'52\"",
    ],
)
def test_wording_after_the_curve_about_something_else_does_not_block(tail):
    assert verify_closure(_calls(CURVE + tail)).is_fully_verified()


def test_a_width_is_not_an_unread_tangent():
    call = _calls(f"along the South 10 feet of the West lot and {CURVE}")[0]
    assert "not read" not in (call.notes or "")


def test_an_unread_chord_before_the_curve_is_reported_once():
    chord = "chord bearing N 60°00'00\" E"
    notes = _calls(f"chord bearing S 95°30'00\" W {CURVE.replace(chord + ', ', '')}")[0].notes or ""
    assert "chord bearing not read: " in notes
    assert "tangent bearing not read: " not in notes


@pytest.mark.parametrize("tangent", ["S 10.3000° W", "S 95°30'00\" W"])
def test_supplied_azimuth_resolves_an_unread_tangent(tangent):
    calls = _calls(f"{tangent} {CURVE}")
    # Right curve, 50 ft arc on a 100 ft radius: tangent = chord - half the sweep.
    azimuth = 60 - math.degrees(50 / 100) / 2
    calls[0] = calls[0].model_copy(update={"bearing_azimuth_deg_from_north": azimuth})
    warnings = verify_closure(calls).warnings
    assert not any("not read" in w or "ambiguous" in w for w in warnings)


@pytest.mark.parametrize("quadrant", ["S 10.3000° W", "S 95°30'00\" W"])
def test_structured_unread_tangent_blocks_a_chord_placed_curve(quadrant):
    calls = _calls(CURVE)
    calls[0] = calls[0].model_copy(update={"bearing_quadrant": quadrant})
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize("neighbour", ["N 45°40' E", "N 10°00' E", "S 20°00'00\" W"])
@pytest.mark.parametrize(
    "tail",
    [
        ", to a point on the line of lands bearing {}",
        ", to a point in the line of Smith, which line runs {}",
        ", to a point being {} of a monument",
        ", to a point {} of a monument",
    ],
)
def test_a_neighbour_bearing_never_becomes_the_curve_tangent(neighbour, tail):
    """A curve stating no tangent is placed by its chord, not by a nearby line's bearing."""
    calls = _calls(CURVE + tail.format(neighbour))
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert "not read" not in (calls[0].notes or "")
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize("curve", [CURVE, CURVE.replace("a curve", "a non-tangent curve")])
def test_a_point_due_north_of_an_object_is_not_the_curve_tangent(curve):
    calls = _calls(curve + ", to a point due North of a stone")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "tail",
    [", the tangent of which bears N 45°40' E", ", tangent bearing N 45°40' E"],
)
def test_a_tangent_stated_after_the_curve_is_still_read(tail):
    call = _calls(CURVE + tail)[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45 + 40 / 60)


def test_a_straight_course_to_a_point_due_north_of_an_object_keeps_its_bearing():
    calls, _ = extract_calls("THENCE N 10° E 100 feet to a point due North of a stone")
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(10.0)


def test_a_straight_course_stating_only_a_point_due_north_of_an_object_fails_closed():
    skipped: list = []
    calls, _ = extract_calls(
        "THENCE 100 feet to a point due North of a stone", strict=False, skipped_courses=skipped
    )
    assert calls or skipped
    assert all(call.bearing_azimuth_deg_from_north is None for call in calls)


def test_a_curve_tangent_to_an_adjoining_line_keeps_that_bearing():
    call = _calls(CURVE + ", tangent to the line of lands bearing N 45°40' E")[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45 + 40 / 60)


@pytest.mark.parametrize(
    ("text", "azimuth"),
    [
        ("THENCE N 45° E of and along the line of Smith 100 feet to a stone", 45.0),
        ("THENCE N 45° E, of record, 100 feet to a stone", 45.0),
        ("THENCE due North of 100 feet to a stone", 0.0),
    ],
)
def test_a_straight_course_bearing_followed_by_of_is_still_read(text, azimuth):
    calls, _ = extract_calls(text)
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(azimuth)


@pytest.mark.parametrize(
    "tail",
    [
        ", tangent to the preceding course, to a point on the line of lands bearing N 10°00' E",
        ", tangent to the last course, to a point N 10°00' E 5 feet from a stone",
        ", to a point N 10°00' E 5 feet from a stone",
    ],
)
def test_an_earlier_tangent_to_wording_does_not_admit_a_neighbour_bearing(tail):
    calls = _calls(CURVE + tail)
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize("negation", ["non-tangent", "not tangent", "non tangent", "nontangent"])
def test_a_curve_not_tangent_to_an_adjoining_line_does_not_take_its_bearing(negation):
    curve = CURVE.replace(
        "along a curve to the right with",
        f"along a non-tangent curve to the right, {negation} to the line of lands bearing "
        "N 10°00' E, with",
    )
    calls = _calls(curve)
    assert calls[0].bearing_azimuth_deg_from_north is None


_LABELLED = (
    "along a curve to the right, tangent bearing {}, {}, "
    "chord bearing N 60°00'00\" E, chord distance 49.48 feet"
)
_LENGTHS_THEN_OF_OR_FROM = [
    "an arc length of 50 feet of the curve having a radius of 100 feet",
    "with a radius of 100 feet from the radius point, an arc length of 50 feet",
    "with an arc length of 50 feet from said point and a radius of 100 feet",
    "with a radius of 100 feet, of which the arc length is 50 feet",
]


@pytest.mark.parametrize("elements", _LENGTHS_THEN_OF_OR_FROM)
def test_a_labelled_tangent_followed_by_lengths_is_still_read(elements):
    call = _calls(_LABELLED.format("N 45°40' E", elements))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45 + 40 / 60)


@pytest.mark.parametrize("elements", _LENGTHS_THEN_OF_OR_FROM)
def test_a_labelled_tangent_that_disagrees_with_the_chord_still_blocks(elements):
    calls = _calls(_LABELLED.format("N 10°00' E", elements))
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(10.0)
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "tail",
    [
        " tangent to the preceding course to a point in the line of Smith which line runs N 10°00' E",
        ", not being tangent to the line of lands bearing N 10°00' E",
        ", never tangent to the line of lands bearing N 10°00' E",
    ],
)
def test_tangent_to_wording_about_another_line_does_not_admit_its_bearing(tail):
    calls = _calls(CURVE + tail)
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "wording", ["tangent to said line", "tangent thereto", "and tangent to the same"]
)
def test_an_adjoining_line_the_curve_is_stated_tangent_to_keeps_its_bearing(wording):
    calls = _calls(CURVE + f", to a point on the line of lands bearing N 10°00' E, {wording}")
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(10.0)
    assert not verify_closure(calls).is_fully_verified()


def test_an_adjoining_line_not_tangent_to_the_curve_is_still_dropped():
    calls = _calls(
        CURVE + ", to a point on the line of lands bearing N 10°00' E, not tangent thereto"
    )
    assert calls[0].bearing_azimuth_deg_from_north is None
