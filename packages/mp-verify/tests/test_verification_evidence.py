"""Consistent verification of persisted course evidence and tract metadata."""

import math

import pytest
from mp_models import (
    DeedCall,
    SkippedCourse,
    Tract,
    TractType,
    mark_non_boundary,
    mark_roles_review,
)
from mp_models.plot_request import PlotCall, PlotRequest
from mp_verify import verify_closure, verify_tract
from mp_verify.checks import check_curve_consistency
from mp_verify.plot import prepare_plot


def _line(course, quadrant, azimuth):
    return DeedCall(
        course=course,
        direction_text=quadrant,
        bearing_quadrant=quadrant,
        bearing_azimuth_deg_from_north=azimuth,
        distance_ft=100,
    )


def _square():
    return [
        _line(1, "N 0° E", 0),
        _line(2, "N 90° E", 90),
        _line(3, "S 0° E", 180),
        _line(4, "N 90° W", 270),
    ]


def _quarter_circle(**changes):
    values = {
        "course": 1,
        "direction_text": "N 0° E",
        "bearing_quadrant": "N 0° E",
        "bearing_azimuth_deg_from_north": 0,
        "distance_ft": 157.08,
        "curve_dir": "right",
        "radius_ft": 100,
        "delta_deg": 90,
    }
    values.update(changes)
    return [
        DeedCall.model_validate(values),
        _line(2, "S 0° E", 180),
        _line(3, "N 90° W", 270),
    ]


def _check(result, name):
    return next(check for check in result.checks if check.name == name)


@pytest.mark.parametrize("direction, eligible", [("Northwesterly", False), ("Northeasterly", True)])
def test_radial_curve_cardinal_agreement_from_persisted_fields(direction, eligible):
    calls = _quarter_circle(
        direction_text=direction,
        bearing_quadrant=None,
        bearing_azimuth_deg_from_north=None,
        non_tangent=True,
        radial_bearing="N 90° E",
    )
    assert not calls[0].is_indefinite
    assert verify_closure(calls).is_fully_verified() is eligible
    assert calls[0].bearing_azimuth_deg_from_north is None


def test_indefinite_note_blocks_eligibility_without_boolean_flag():
    calls = _square()
    calls[0] = calls[0].model_copy(update={"notes": "indefinite course - requires review"})
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "note",
    [
        "record call: prior survey; radius conflict: radius of 100 ft stated; radial bearing "
        "clause gives 200 ft",
        "record call: prior survey; chord bearing not read: 'N 91° E'",
        "record call: prior survey; radial bearing not read: 'N 91° E'",
    ],
)
def test_curve_evidence_in_notes_prevents_verification(note):
    result = verify_closure(_quarter_circle(notes=note))
    assert not result.is_fully_verified()
    assert _check(result, "curve_consistency").status in {"failed", "blocked"}
    evidence = note.removeprefix("record call: prior survey; ")
    assert any(evidence in warning for warning in result.warnings)


@pytest.mark.parametrize("radial", ["N 91° E", "garbled"])
@pytest.mark.parametrize("has_chord", [False, True])
def test_unparseable_stated_radial_blocks_a_positioned_curve(radial, has_chord):
    calls = _quarter_circle(
        radial_bearing=radial,
        chord_bearing="N 45° E" if has_chord else None,
        non_tangent=has_chord,
    )
    result = verify_closure(calls)
    assert result.misclosure_ft == pytest.approx(0.0, abs=1e-10)
    assert not result.is_fully_verified()
    assert _check(result, "curve_consistency").status == "failed"
    assert any("unparseable radial bearing" in warning for warning in result.warnings)


@pytest.mark.parametrize("radial", [None, "N 90° E"])
def test_missing_or_matching_radial_does_not_block_a_tangent_curve(radial):
    assert verify_closure(_quarter_circle(radial_bearing=radial)).is_fully_verified()


@pytest.mark.parametrize("delta, arc_length", [(90, None), (90, 157.08), (None, 157.08)])
def test_conflicting_generic_distance_on_arc_blocks_verification(delta, arc_length):
    result = verify_closure(
        _quarter_circle(distance_ft=10, delta_deg=delta, arc_length_ft=arc_length)
    )
    assert not result.is_fully_verified()
    assert _check(result, "curve_consistency").status == "failed"
    assert result.perimeter_ft == pytest.approx(200 + (50 * math.pi if delta else arc_length))


@pytest.mark.parametrize("arc_length_ft", [None, 157.08])
def test_rounded_curve_distance_and_perimeter_agree_with_plot(arc_length_ft):
    calls = _quarter_circle(arc_length_ft=arc_length_ft)
    result = verify_closure(calls)
    assert result.is_fully_verified()
    plot = prepare_plot(
        PlotRequest(
            title="Quarter circle",
            calls=tuple(PlotCall(id=f"c{c.course}", call=c) for c in calls),
        )
    ).geometry
    assert result.perimeter_ft == pytest.approx(sum(p.length_ft for p in plot.primitives))
    assert plot.perimeter_ft == pytest.approx(200 + 50 * math.pi)


def test_calculated_distance_accepts_a_compatibly_rounded_stated_arc():
    radius = 1000
    delta = 90 + 1 / 60
    calculated_arc = radius * math.radians(delta)
    calls = _quarter_circle(
        radius_ft=radius,
        delta_deg=delta,
        distance_ft=calculated_arc,
        arc_length_ft=round(calculated_arc + 0.05, 2),
    )
    assert check_curve_consistency(calls) == (True, [])


@pytest.mark.parametrize("arc_length", [None, 157.08])
@pytest.mark.parametrize(
    "chord_evidence",
    [{"chord_bearing": "N 45° E"}, {"chord_length_ft": 141.42}],
)
def test_legacy_curve_distance_matching_recorded_chord_stays_eligible(chord_evidence, arc_length):
    result = verify_closure(
        _quarter_circle(distance_ft=141.42, arc_length_ft=arc_length, **chord_evidence)
    )
    assert result.is_fully_verified()
    assert result.perimeter_ft == pytest.approx(200 + 50 * math.pi)


@pytest.mark.parametrize(
    "quadrant",
    [
        "S 0° E",
        "S 0° E.",
        "(S 0° E)",
        "[S 0° E]",
        "S 0 ° E",
        "S 0 E",
        "S 0 deg E",
        "South 0 degrees, 0 minutes 00 seconds East",
        "S0d00m00sE",
        "S 00-00-00 E",
        "S 00.0000° E",
        "South 00.0000° East",
        "S00.0000°E",
        "S. 00.0000° E",
        "S 00.0000 ° E",
        "\u00a0S 00.0000° E\u2009",
        "S 00.00° E",
        "S 0-00' E",
        "S 0°00'00'' E",
        "South 0 degrees, 00 minutes and 00 seconds East",
        "S 0 - 00 - 00 E",
        "S 0˚ E",
        "S 0d 00 E",
        "S 0°00‘00“ E",
    ],
)
def test_opposite_structured_quadrant_blocks_verification(quadrant):
    calls = _square()
    calls[0] = _line(1, quadrant, 0)
    result = verify_closure(calls)
    assert not result.is_fully_verified()
    assert any("quadrant" in warning and "azimuth" in warning for warning in result.warnings)


@pytest.mark.parametrize(
    "quadrant",
    [
        "N 91° E",
        "[N 0°60' E]",
        "S 00-60-00 W",
        "N 91 deg E",
        "N 0.6000° E",
        "N 0.0060° E",
        "N 90.0001° E",
        "N 0.5° E",
        "N 0.125° E",
        "North 0.125° East",
        "N0.5°E",
        "S 0-00' 60'' E",
        "N 0.30° E",
        "North 0.45° East",
    ],
)
def test_invalid_structured_quadrant_blocks_verification(quadrant):
    calls = _square()
    calls[0] = _line(1, quadrant, 0)
    result = verify_closure(calls)
    assert not result.is_fully_verified()
    assert any("unparseable stated quadrant" in warning for warning in result.warnings)


@pytest.mark.parametrize(
    "azimuth, quadrant",
    [
        (0.0, "N 0° W"),
        (359.999999, "N 0° E"),
        (0.000001, "N 0° W"),
        (0.0, "[N 0° E]"),
        (0.0, "record line bears S 0° E"),
        (0.0, "S 0° E as shown on the recorded plat"),
        (0.0, "Southwesterly"),
        (0.0, None),
    ],
)
def test_structured_bearing_accepts_rounding_wrap_and_preserves_descriptive_text(azimuth, quadrant):
    calls = _square()
    calls[0] = calls[0].model_copy(
        update={
            "direction_text": "Southerly line of Smith Road",
            "bearing_quadrant": quadrant,
            "bearing_azimuth_deg_from_north": azimuth,
        }
    )
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "quadrant",
    [
        "N 12-30-18 E",
        "N12d30m18sE",
        "North 12 degrees 30 minutes 18 seconds East",
        "N. 12°30′18″ E.",
        "N 12.3018° E",
        "North 12.3018° East",
        "N12.3018°E",
        "N 12-30'-18\" E",
        "N 12°30'18'' E",
        "North 12 degrees, 30 minutes and 18 seconds East",
        "N 12 - 30 - 18 E",
    ],
)
def test_structured_dms_compares_all_components(quadrant):
    from mp_verify.traverse import structured_bearing_issue

    assert structured_bearing_issue(_line(1, quadrant, 12.505)) is None
    issue = structured_bearing_issue(_line(1, quadrant, 12.5))
    assert issue and "disagrees" in issue


@pytest.mark.parametrize("direction", ["E", "W"])
@pytest.mark.parametrize(("seconds", "eligible"), [(0.9999, True), (1.0, True), (1.0001, False)])
def test_structured_bearing_tolerance_is_inclusive_either_side_of_north(
    direction, seconds, eligible
):
    calls = _square()
    calls[0] = _line(1, f"N 0°00'{seconds}\" {direction}", 0)
    assert verify_closure(calls).is_fully_verified() is eligible


@pytest.mark.parametrize("direction", ["E", "W"])
def test_structured_bearing_tolerance_is_inclusive_across_north(direction):
    calls = _square()
    azimuth = (0.5 / 3600 if direction == "W" else -0.5 / 3600) % 360
    calls[0] = _line(1, f"N 0°00'0.5\" {direction}", azimuth)
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "along",
    ["the same line of Smith", "the same\nline of Smith", "continu-\ning along Smith"],
)
@pytest.mark.parametrize(("azimuth", "status"), [(90, "failed"), (0, "passed"), (None, "blocked")])
def test_continuing_line_check_uses_verbatim_wrapped_evidence(along, azimuth, status):
    calls = _square()
    calls[1] = DeedCall(
        course=2,
        direction_text=f"N {azimuth}° E" if azimuth is not None else "Easterly",
        bearing_azimuth_deg_from_north=azimuth,
        along=along,
        distance_ft=100,
    )
    result = verify_closure(calls)
    assert _check(result, "parallelism").status == status
    if status != "passed":
        assert not result.is_fully_verified()
    assert calls[1].along == along


def test_unrelated_line_wrap_does_not_create_a_continuing_line_constraint():
    calls = _square()
    calls[1] = calls[1].model_copy(update={"along": "the next\nline of Smith"})
    result = verify_closure(calls)
    assert _check(result, "parallelism").status == "not_applicable"
    assert result.is_fully_verified()


def _tract(**metadata):
    return Tract(label="Tract 1", tract_type=TractType.MAIN, calls=_square(), **metadata)


def _skip(course):
    return SkippedCourse(
        course=course,
        source_course=course,
        source_excerpt="THENCE N 10° E",
        error_type="ValueError",
        error="Missing distance",
        tract_label="Tract 1",
    )


def test_verify_tract_merges_tract_skips_with_explicit_skips():
    tract = _tract(skipped_courses=[_skip(2)])
    direct = verify_tract(tract.calls, tract=tract)
    assert not direct.is_fully_verified()
    assert direct == verify_closure(tract.calls, tracts=[tract])[0]
    result = verify_tract(tract.calls, tract=tract, skipped_courses=[_skip(2), _skip(3)])
    assert _check(result, "traverse_closure").inputs == {"skipped_course_count": 2}


def test_verify_tract_uses_stated_area_and_rejects_conflicting_override():
    tract = _tract(stated_area_sq_ft=20_000)
    result = verify_tract(tract.calls, tract=tract)
    assert _check(result, "area_reasonableness").status == "failed"
    assert result == verify_closure(tract.calls, tracts=[tract])[0]
    assert verify_tract(tract.calls, tract=tract, stated_area_sq_ft=20_000) == result
    with pytest.raises(ValueError, match="stated_area_sq_ft conflicts"):
        verify_tract(tract.calls, tract=tract, stated_area_sq_ft=10_000)


@pytest.mark.parametrize("marked_first", [False, True])
@pytest.mark.parametrize("mark", ["roles", "easement", "indefinite"])
def test_double_entry_compares_effective_eligibility_in_both_orders(marked_first, mark):
    clean = _square()
    if mark == "roles":
        marked = mark_roles_review(clean)
    elif mark == "easement":
        marked = mark_non_boundary(clean, TractType.EASEMENT)
    else:
        marked = [clean[0].model_copy(update={"is_indefinite": True}), *clean[1:]]
    first, second = (marked, clean) if marked_first else (clean, marked)
    assert not verify_closure(marked).is_fully_verified()
    result = verify_closure(first, double_entry_calls=second)
    assert _check(result, "double_entry").status == "failed"
    assert not result.is_fully_verified()


def test_double_entry_ignores_advisory_text():
    clean = _square()
    other = [clean[0].model_copy(update={"notes": "record call: prior survey"}), *clean[1:]]
    result = verify_closure(clean, double_entry_calls=other)
    assert _check(result, "double_entry").status == "passed"
    assert result.is_fully_verified()


@pytest.mark.parametrize("element", ["chord", "radial"])
def test_double_entry_checks_conflicting_curve_evidence_stored_in_notes(element):
    other = _quarter_circle(notes=f"{element} bearing not read: 'N 91° E'")
    result = verify_closure(_quarter_circle(), double_entry_calls=other)
    check = _check(result, "double_entry")
    assert check.status == "failed"
    assert "Verification evidence mismatch" in check.detail
    assert not result.is_fully_verified()


def test_double_entry_checks_bearing_agreement_across_its_numeric_tolerance():
    first = _square()
    first[0] = _line(1, "N 0° E", 0.00025)
    second = [_line(1, "N 0° E", 0.00030), *first[1:]]
    assert verify_closure(first).is_fully_verified()
    assert not verify_closure(second).is_fully_verified()
    result = verify_closure(first, double_entry_calls=second)
    assert _check(result, "double_entry").status == "failed"
    assert not result.is_fully_verified()


def test_double_entry_requires_secondary_geometry_to_verify_within_tolerance():
    clean = _square()
    distances = [100.009, 100.009, 99.991, 99.991]
    other = [
        call.model_copy(update={"distance_ft": distance})
        for call, distance in zip(clean, distances, strict=True)
    ]
    assert not verify_closure(other).is_fully_verified()
    result = verify_closure(clean, double_entry_calls=other)
    assert _check(result, "double_entry").status == "failed"
    assert not result.is_fully_verified()
