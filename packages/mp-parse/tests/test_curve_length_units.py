"""Curve element lengths keep their stated value in every supported unit spelling.

Chord lead lengths, chord lengths after the chord bearing and radial lengths share
one length-with-unit grammar (feet, ft, ft., foot marks, meters/metres/m and the
other units the distance converter supports). A unitless number directly after an
explicit curve-element label is that element in the deed's distance unit; an
unlabelled unitless number is never read as a length.
"""

import math
import time

import pytest
from mp_models import ConversionFactors
from mp_parse.calls import (
    ARC_COMPUTED_NOTE,
    extract_calls,
    extract_curve_info,
    extract_single_call,
)
from mp_verify.closure import verify_closure

M = ConversionFactors.METER_TO_FEET

# A closed half-disc: east 200 ft, then a 180 degree curve back along a 200 ft chord.
HALF_DISC = (
    "thence N 90°00'00\" E 200.00 feet; thence along a curve to the right having a "
    "radius of 100.00 feet, a central angle of 180°00'00\", a chord of {chord} bearing "
    "S 90°00'00\" W to the point of beginning."
)

LEAD_CHORDS = [
    ("200.00 feet", 200.0),
    ("200.00 foot", 200.0),
    ("200.00 ft", 200.0),
    ("200.00 ft.", 200.0),
    ("200.00 FT", 200.0),
    ("200.00'", 200.0),
    ("200.00′", 200.0),
    ("200.00 feet,", 200.0),
    ("60.96 meters", 60.96 * M),
    ("60.96 metres", 60.96 * M),
    ("60.96 m", 60.96 * M),
    ("12.1212 rods", 12.1212 * 16.5),
    ("3.0303 chains", 3.0303 * 66.0),
]


def _calls(text: str, distance_unit: str = "feet"):
    calls, _ = extract_calls(text, distance_unit, strict=False)
    return calls


@pytest.mark.parametrize(("chord", "feet"), LEAD_CHORDS)
def test_chord_length_before_the_bearing_is_read_in_every_unit(chord, feet):
    calls = _calls(HALF_DISC.format(chord=chord))
    curve = calls[-1]
    assert curve.chord_bearing == "S 90°00'00\" W"
    # The chord bearing is never taken as the tangent.
    assert curve.bearing_azimuth_deg_from_north is None
    assert curve.chord_length_ft == pytest.approx(feet, abs=1e-6)
    assert verify_closure(calls).misclosure_ft < 0.01


@pytest.mark.parametrize(("chord", "feet"), LEAD_CHORDS)
def test_single_call_chord_lead_length_is_converted_to_feet(chord, feet):
    call = extract_single_call(
        "thence along a curve to the right having a radius of 100.00 feet, a central "
        f"angle of 180°00'00\", a chord of {chord} bearing S 90°00'00\" W to a point",
        1,
    )
    assert call is not None
    assert call.chord_bearing == "S 90°00'00\" W"
    assert call.chord_length_ft == pytest.approx(feet, abs=1e-6)


def test_comma_grouped_chord_lead_length():
    call = extract_single_call(
        "thence along a curve to the right having a radius of 1,000.00 feet, a central "
        "angle of 73°44'23\", a chord of 1,200.00' bearing N 50°00'00\" E to a point",
        1,
    )
    assert call is not None
    assert call.chord_bearing == "N 50°00'00\" E"
    assert call.chord_length_ft == pytest.approx(1200.0)


TRAILING_CHORDS = [
    ("87.16 feet", 87.16),
    ("87.16 ft", 87.16),
    ("87.16 ft.", 87.16),
    ("87.16'", 87.16),
    ("87.16′", 87.16),
    (", 87.16 feet", 87.16),
    (", 87.16'", 87.16),
    ("26.57 meters", 26.57 * M),
    (", 26.57 metres", 26.57 * M),
    (", 26.57 m", 26.57 * M),
    ("5.2824 rods", 5.2824 * 16.5),
]


@pytest.mark.parametrize(("length", "feet"), TRAILING_CHORDS)
def test_chord_length_after_the_chord_bearing_is_read_in_every_unit(length, feet):
    sep = "" if length.startswith(",") else " "
    call = extract_single_call(
        "thence along a curve to the right having a radius of 50.00 feet, an arc length "
        f"of 87.27 feet and a chord bearing N 50°00'00\" E{sep}{length} to a point",
        1,
    )
    assert call is not None
    assert call.chord_bearing == "N 50°00'00\" E"
    assert call.chord_length_ft == pytest.approx(feet, abs=1e-6)
    # The chord is never the course length; the stated arc is.
    assert call.arc_length_ft == pytest.approx(87.27)
    assert call.distance_ft == pytest.approx(87.27)
    assert "ambiguous" not in (call.notes or "")


@pytest.mark.parametrize("unit", ["meters", "metres", "m"])
def test_metric_curve_keeps_every_element_in_its_unit(unit):
    text = (
        f"thence along a curve to the right having a radius of 15.24 {unit}, an arc "
        f"length of 26.60 {unit} and a chord bearing N 50°00'00\" E, 26.57 {unit} "
        "to a point"
    )
    for call in (extract_single_call(text, 1), _calls(text)[0]):
        assert call is not None
        assert call.radius_ft == pytest.approx(15.24 * M)
        assert call.arc_length_ft == pytest.approx(26.60 * M)
        assert call.chord_length_ft == pytest.approx(26.57 * M)
        assert call.distance_ft == pytest.approx(26.60 * M)
        assert "ambiguous" not in (call.notes or "")


def test_radial_radius_after_bearing_in_meters():
    call = extract_single_call(
        "thence along a non-tangent curve to the left, the radius point of which bears "
        "N 10°00'00\" E 15.24 metres, an arc length of 26.60 metres to a point",
        1,
    )
    assert call is not None
    assert call.radius_ft == pytest.approx(15.24 * M)
    assert call.arc_length_ft == pytest.approx(26.60 * M)


CURVE = (
    "thence along a curve to the right having a radius of 50.00 feet, a central "
    "angle of 100°00'00\", {element} to a point"
)


@pytest.mark.parametrize(
    "element",
    ["an arc length of 87.27", "an arc distance of 87.27", "a length of arc of 87.27"],
)
def test_unitless_labelled_arc_is_kept_not_computed(element):
    text = CURVE.format(element=element)
    for call in (extract_single_call(text, 1), _calls(text)[0]):
        assert call is not None
        assert call.arc_length_ft == pytest.approx(87.27)
        assert call.distance_ft == pytest.approx(87.27)
        assert ARC_COMPUTED_NOTE not in (call.notes or "")


@pytest.mark.parametrize("element", ["a chord length of 87.16", "a chord distance of 87.16"])
def test_unitless_labelled_chord_is_kept(element):
    text = CURVE.format(element=element)
    for call in (extract_single_call(text, 1), _calls(text)[0]):
        assert call is not None
        assert call.chord_length_ft == pytest.approx(87.16)
        # The chord is never the course length; the arc is computed and disclosed.
        assert ARC_COMPUTED_NOTE in (call.notes or "")


def test_unitless_labelled_lengths_use_the_deed_distance_unit():
    text = CURVE.format(element="an arc length of 26.60").replace("50.00 feet", "15.24")
    call = extract_single_call(text, 1, distance_unit="meters")
    assert call is not None
    assert call.radius_ft == pytest.approx(15.24 * M)
    assert call.arc_length_ft == pytest.approx(26.60 * M)
    assert call.distance_ft == pytest.approx(26.60 * M)


def test_unitless_radius_is_still_accepted():
    call = extract_single_call(
        "thence along a curve to the right having a radius of 50.00, an arc length of "
        "87.27 feet to a point",
        1,
    )
    assert call is not None
    assert call.radius_ft == pytest.approx(50.0)
    assert call.arc_length_ft == pytest.approx(87.27)


def test_unlabelled_unitless_number_is_not_a_length():
    call = extract_single_call(CURVE.format(element="87.27"), 1)
    assert call is not None
    assert call.arc_length_ft is None
    assert ARC_COMPUTED_NOTE in (call.notes or "")


INVALID_CURVE_ANGLES = [
    # The combined curve grammar ("radius of ..., a central angle of ...").
    "thence along a curve to the right having a radius of 100.00 feet, a central angle "
    "of 45°70' to a point",
    "thence along a curve to the right having a radius of 100.00 feet, a central angle "
    "of 45°30'70\" to a point",
    # The separately labelled delta grammar.
    "thence along a curve to the right, a central angle of 45°70', an arc length of "
    "50.00 feet to a point",
    # Degree of curvature: never a radius from an impossible minute value.
    "thence along a curve to the right, degree of curvature of 2°70', delta of 20 degrees "
    "to a point",
]


@pytest.mark.parametrize("text", INVALID_CURVE_ANGLES)
def test_curve_angle_minutes_or_seconds_of_sixty_or_more_fail_closed(text):
    with pytest.raises(ValueError, match="Malformed curve element"):
        extract_single_call(text, 1)

    skipped = []
    calls, _ = extract_calls(
        f"BEGINNING at a pin; thence N 0° E 100 feet; {text}; "
        "thence S 0° W 100 feet to the point of beginning.",
        strict=False,
        skipped_courses=skipped,
    )
    assert [call.course for call in calls] == [1, 3]
    assert [skip.course for skip in skipped] == [2]
    assert "Malformed curve element" in skipped[0].error


def test_valid_curve_angle_minutes_and_seconds_still_parse():
    call = extract_single_call(
        "thence along a curve to the right having a radius of 100.00 feet, a central angle "
        "of 45°59'59\" to a point",
        1,
    )
    assert call is not None
    assert call.delta_deg == pytest.approx(45 + 59 / 60 + 59 / 3600)

    call = extract_single_call(
        "thence along a curve to the right, degree of curvature of 2°30', delta of 20 degrees "
        "to a point",
        1,
    )
    assert call is not None
    assert call.radius_ft == pytest.approx(5729.578 / 2.5, rel=1e-4)


def test_unrelated_angle_after_the_radius_is_not_the_central_angle():
    info = extract_curve_info(
        "thence along a curve to the right having a radius of 100 feet, forming a 90° "
        "angle with Main Street, an arc length of 50.00 feet to a point"
    )
    assert info["direction"] == "right"
    assert info["radius_ft"] == pytest.approx(100.0)
    assert info.get("delta_deg") is None
    assert info["arc_length_ft"] == pytest.approx(50.0)


def test_explicit_central_angle_after_the_radius_is_read():
    info = extract_curve_info(
        "thence along a curve to the right having a radius of 100 feet, a central angle "
        "of 90° to a point"
    )
    assert info["radius_ft"] == pytest.approx(100.0)
    assert info["delta_deg"] == pytest.approx(90.0)


def test_repeated_incomplete_curve_clauses_are_read_in_bounded_time():
    text = "curve to the right radius of 1 feet " * 400 + "x"
    started = time.perf_counter()
    extract_curve_info(text)
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize(
    "radius",
    ["radius = 100.00 feet", "radius: 100.00 feet", "radius is 100.00 feet", "radius=100.00 feet"],
)
def test_explicitly_labelled_radius_variants_are_read(radius):
    call = extract_single_call(
        f"thence along a curve to the right, {radius}, arc length = 50.00 feet to a point", 1
    )
    assert call is not None
    assert call.radius_ft == pytest.approx(100.0)
    assert call.arc_length_ft == pytest.approx(50.0)


@pytest.mark.parametrize(
    "degree_of_curvature",
    [
        "degree of curvature of 2°70'",
        "degree of curvature of 2°30'70\"",
        "degree of curve 2°70'",
        "degree of curvature = 2°70'",
        "degree of curvature: 2°70'",
    ],
)
def test_malformed_degree_of_curvature_fails_closed_beside_a_stated_radius(degree_of_curvature):
    text = (
        "thence along a curve to the right having a radius of 100 feet, "
        f"{degree_of_curvature}, delta of 20 degrees to a point"
    )
    with pytest.raises(ValueError, match=r"Malformed curve element \(degree_of_curvature\)"):
        extract_single_call(text, 1)


def test_valid_degree_of_curvature_never_overrides_a_stated_radius():
    call = extract_single_call(
        "thence along a curve to the right having a radius of 100 feet, "
        "degree of curvature of 2°30', delta of 20 degrees to a point",
        1,
    )
    assert call is not None
    assert call.radius_ft == pytest.approx(100.0)
    assert call.delta_deg == pytest.approx(20.0)


EXPLICIT_CENTRAL_ANGLES = [
    "central angle: 90°",
    "central angle = 90°",
    "central angle is 90°",
    "central angle equal to 90°",
    "delta = 90°",
    "delta: 90°",
    "delta is 90°",
    "delta angle = 90°",
    "delta angle of 90 degrees",
]


@pytest.mark.parametrize("angle", EXPLICIT_CENTRAL_ANGLES)
def test_labelled_central_angle_contradicting_radius_and_arc_fails_consistency(angle):
    call = extract_single_call(
        "thence N 0°00'00\" E along a curve to the right having a radius of 100 feet, "
        f"{angle}, an arc length of 50 feet to a point",
        1,
    )
    assert call is not None
    assert call.delta_deg == pytest.approx(90.0)
    assert not verify_closure([call]).curve_consistency_passed


@pytest.mark.parametrize("angle", ["central angle: 45°70'", "delta = 45°30'70\""])
def test_malformed_labelled_central_angle_variants_fail_closed(angle):
    with pytest.raises(ValueError, match=r"Malformed curve element \(delta_deg\)"):
        extract_single_call(
            f"thence along a curve to the right having a radius of 100 feet, {angle} to a point", 1
        )


@pytest.mark.parametrize(
    "radius",
    [
        "radius: 100 feet",
        "radius = 100 feet",
        "radius is 100 feet",
        "radius equal to 100 feet",
        "radius of: 100 feet",
    ],
)
def test_labelled_radius_is_never_the_course_length(radius):
    call = extract_single_call(
        f"thence along a curve to the right, {radius}, a distance of 50 feet to a point", 1
    )
    assert call is not None
    assert call.radius_ft == pytest.approx(100.0)
    assert call.distance_ft == pytest.approx(50.0)


@pytest.mark.parametrize("label", ["chord length: 49 feet", "tangent length: 49 feet"])
def test_other_elements_labelled_with_a_colon_are_never_the_course_length(label):
    call = extract_single_call(
        f"thence along a curve to the right, radius of 100 feet, {label}, "
        "a distance of 50 feet to a point",
        1,
    )
    assert call is not None
    assert call.distance_ft == pytest.approx(50.0)


@pytest.mark.parametrize("link", [" is ", " of ", ": ", " = ", " equal to "])
@pytest.mark.parametrize(
    "angle", ["90°", "90 °", "90º", "90 degrees", "90 deg.", "90.5°", "90 1/2°"]
)
def test_angle_after_a_radius_label_is_never_a_radius_length(link, angle):
    info = extract_curve_info(
        f"thence along a curve to the right, radius{link}{angle}, arc length of 50 feet to a point"
    )
    assert info.get("radius_ft") is None
    assert info["arc_length_ft"] == pytest.approx(50.0)


@pytest.mark.parametrize(
    ("value", "feet"), [("100", 100.0), ("1,000.50", 1000.5), ("100 1/2", 100.5)]
)
def test_unitless_labelled_radius_is_still_read_in_the_deed_unit(value, feet):
    info = extract_curve_info(
        f"thence along a curve to the right, radius is {value}, arc length of 50 feet to a point"
    )
    assert info["radius_ft"] == pytest.approx(feet)


@pytest.mark.parametrize("link", [" is ", " of ", ": ", " = "])
@pytest.mark.parametrize(
    "angle",
    [
        "90½°",
        "90 ½°",
        "90 ½ degrees",
        "90  ½ °",
        "90-½°",
        "90 - ½°",
        "90 1/2 degrees",
        "90 and ½°",
        "90 and 1/2 degrees",
        "90 and one-half degrees",
        "90˚",
    ],
)
def test_fractional_angle_after_a_radius_label_is_never_a_partial_radius(link, angle):
    info = extract_curve_info(
        f"thence along a curve to the right, radius{link}{angle}, arc length of 50 feet to a point"
    )
    assert info.get("radius_ft") is None
    assert info["arc_length_ft"] == pytest.approx(50.0)


@pytest.mark.parametrize("value", ["100 ½", "100½", "100 ½ feet", "100 ½'"])
def test_spaced_unicode_fraction_radius_is_read_whole(value):
    info = extract_curve_info(
        f"thence along a curve to the right, radius is {value}, arc length of 50 feet to a point"
    )
    assert info["radius_ft"] == pytest.approx(100.5)


SPACED_INVALID_ANGLES = [
    "having a radius of 100 feet, delta of 90°70 '",
    "having a radius of 100 feet, central angle of 45°30'70 \"",
    "having a radius of 100 feet, central angle of 45 ° 30 ' 70 \"",
    "having a radius of 100 feet, central angle of 45°70′",
    "having a radius of 100 feet, central angle of 45 degrees, 70 minutes",
    "having a radius of 100 feet, central angle of 45 degrees and 70 minutes",
    "having a radius of 100 feet, central angle of 45 degrees 30 minutes, and 70 seconds",
    "radius is 90 feet, delta: 90°70 '",
    "degree of curvature: 2°70 ', delta of 20°",
    "degree of curvature of 2°30'70 \", delta of 20°",
    # A component with no mark is neither dropped nor guessed.
    "having a radius of 100 feet, central angle of 45°30",
    "having a radius of 100 feet, central angle of 45° 30' 15",
]


@pytest.mark.parametrize("elements", SPACED_INVALID_ANGLES)
def test_unreadable_angle_component_is_never_dropped(elements):
    course = f"thence along a curve to the right, {elements}, to a point"
    with pytest.raises(ValueError, match="Malformed curve element"):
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
    assert "Malformed curve element" in skipped[0].error


@pytest.mark.parametrize(
    "angle",
    [
        "45°30'15\"",
        "45 ° 30 ' 15 \"",
        "45º30′15″",
        "45°30’15”",
        "45 degrees 30 minutes 15 seconds",
        "45 degrees, 30 minutes, 15 seconds",
        "45 degrees, 30 minutes and 15 seconds",
        "45 deg. 30 min. 15 sec.",
    ],
)
def test_every_spelling_of_a_complete_central_angle_is_read_whole(angle):
    info = extract_curve_info(
        f"thence along a curve to the right having a radius of 100 feet, central angle of {angle}, "
        "to a point"
    )
    assert "malformed_element_error" not in info
    assert info["delta_deg"] == pytest.approx(45 + 30 / 60 + 15 / 3600)


@pytest.mark.parametrize("length", ["100 feet", "100.50 feet", "100 1/2 feet", "2 chains"])
def test_length_after_an_angle_is_not_an_angle_component(length):
    info = extract_curve_info(
        f"thence along a curve to the right having a radius of 100 feet, delta of 45°30' {length} "
        "to a point"
    )
    assert "malformed_element_error" not in info
    assert info["delta_deg"] == pytest.approx(45.5)


@pytest.mark.parametrize(
    "angle", ["45°30'", "45°  30 '", "45 degrees 30'", "45 deg. 30 '", "45º30'", "45˚ 30′"]
)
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


@pytest.mark.parametrize("tail", ["-" * 3000, "a-" * 1500, "a" * 3000, " " * 3000 + "x"])
def test_text_after_a_central_angle_is_scanned_in_bounded_time(tail):
    started = time.perf_counter()
    extract_curve_info(f"curve to the right, radius of 100 feet, central angle of 45° {tail}")
    assert time.perf_counter() - started < 1.0


# North, a curve right through 90 degrees (radius 90 ft), east, south, west: it closes
# only when the curve sweeps the 90 degrees its radius and arc imply.
CONTRADICTED_CURVE = (
    "thence N 0°00'00\" E along a curve to the right having a radius of 90 feet, {angle}, "
    "an arc length of 141.37167 feet"
)
CONTRADICTED_PARCEL = (
    "BEGINNING at a pin; thence N 0°00'00\" E 100.00 feet; " + CONTRADICTED_CURVE + "; "
    "thence N 90°00'00\" E 100.00 feet; thence S 0°00'00\" E 190.00 feet; "
    "thence N 90°00'00\" W 190.00 feet to the point of beginning."
)


@pytest.mark.parametrize(
    "angle",
    [
        "central angle measuring 45°",
        "central angle being 45°",
        "central angle which measures 45°",
        "central angle is equal to 45°",
        "central angle equals 45°",
        "central angle (delta) of 45°",
        "delta (Δ) of 45°",
        "Δ: 45°",
        "delta being 45 degrees",
        "central angle subtended by said curve being 45°",
        "central angle, as shown on said plat, of 45°",
        "central angle of 45 ½°",
        "central angle of forty-five degrees",
        "delta of forty-five degrees",
        "central angle of 45",
    ],
)
def test_stated_central_angle_is_read_or_blocks_but_never_disappears(angle):
    info = extract_curve_info(CONTRADICTED_CURVE.format(angle=angle))
    assert info.get("delta_deg") == pytest.approx(45.0) or "malformed_element_error" in info
    skipped = []
    calls, _ = extract_calls(
        CONTRADICTED_PARCEL.format(angle=angle), strict=False, skipped_courses=skipped
    )
    assert [skip.course for skip in skipped] == ([2] if "malformed_element_error" in info else [])
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize("link", ["measuring", "being", "which measures", "is equal to", "equals"])
def test_worded_central_angle_is_read(link):
    calls = _calls(CONTRADICTED_PARCEL.format(angle=f"central angle {link} 90°00'00\""))
    assert calls[1].delta_deg == pytest.approx(90.0)
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "clause",
    [
        "the central angle thereof not being stated, bearing N 45° E",
        "a central angle as shown on said plat, a chord bearing of North 45 degrees East",
        "a central angle as shown on said plat, degree of curvature of 2°",
        "through Delta Township, forming a 90° angle with Main Street",
    ],
)
def test_other_angles_are_not_an_unread_central_angle(clause):
    info = extract_curve_info(
        f"thence along a curve to the right, radius of 100 feet, arc length of 50 feet, {clause}"
    )
    assert info.get("delta_deg") is None
    assert "malformed_element_error" not in info
