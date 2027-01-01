"""One curve with no stated bearing, placed by the gap the other courses leave.

The lot: a curve of radius 200 ft and sweep 20 degrees along the street, two side
lines 100 ft long square to the curve, and a straight rear line of 104.19 ft.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import pytest
from mp_export import export_verified_csv
from mp_models import ClosureResult, DeedCall, SkippedCourse, Tract, TractType
from mp_parse import extract_calls
from mp_verify import verify_closure, verify_tract
from mp_verify.closing_curve import CLOSING_CURVE_CHECK

CARDINAL_ONLY = "incomplete bearing - cardinal only"


def _line(course: int, azimuth: float, distance: float, **extra: object) -> DeedCall:
    return DeedCall(
        course=course,
        direction_text="stated",
        bearing_azimuth_deg_from_north=azimuth,
        distance_ft=distance,
        **extra,
    )


def _curve(course: int = 1, **changes: object) -> DeedCall:
    values: dict[str, object] = {
        "course": course,
        "direction_text": "eastwardly",
        "distance_ft": 69.81,
        "arc_length_ft": 69.81,
        "radius_ft": 200.0,
        "curve_dir": "right",
        "notes": CARDINAL_ONLY,
        "is_indefinite": True,
    }
    return DeedCall(**{**values, **changes})


def _lot(**changes: object) -> list[DeedCall]:
    return [
        _curve(**changes),
        _line(2, 10.0, 100.0),
        _line(3, 270.0, 104.19),
        _line(4, 170.0, 100.0),
    ]


def _check(result: ClosureResult) -> str | None:
    return next((c.status for c in result.checks if c.name == CLOSING_CURVE_CHECK), None)


def _suggestions(result: ClosureResult) -> list[str]:
    return [w for w in result.warnings if "calculated chord bearing" in w]


def test_curve_square_to_both_side_lines_verifies() -> None:
    calls = _lot()
    before = [call.model_dump() for call in calls]

    result = verify_closure(calls)

    assert result.is_fully_verified(), result.warnings
    assert _check(result) == "passed"
    assert 0 < result.misclosure_ft < 0.01
    # The sector between radii 200 and 300 ft, less the segment cut off by the straight rear line.
    sweep = math.radians(20)
    expected = (300**2 - 200**2) / 2 * sweep - 300**2 / 2 * (sweep - math.sin(sweep))
    assert result.area_sq_ft == pytest.approx(expected, abs=1)
    # The calculated bearing is never written to the deed's course.
    assert [call.model_dump() for call in calls] == before


def test_check_says_the_bearing_is_calculated_not_stated() -> None:
    result = verify_closure(_lot())
    check = next(c for c in result.checks if c.name == CLOSING_CURVE_CHECK)
    assert "Course 1" in check.detail
    assert "calculated" in check.detail and "not stated in the deed" in check.detail
    assert "N 90°00'00\" E" in check.detail
    assert check.inputs["calculated_chord_azimuth_deg"] == pytest.approx(90.0)


@pytest.mark.parametrize("shift", range(4))
def test_position_of_the_curve_in_the_description_does_not_matter(shift: int) -> None:
    calls = _lot()
    assert verify_closure(calls[shift:] + calls[:shift]).is_fully_verified()


def test_curve_smooth_with_both_neighbours_verifies() -> None:
    # A quarter circle of radius 50 joining a line north to a line east.
    calls = [
        _line(1, 0.0, 100.0),
        _curve(2, direction_text="northeastwardly", distance_ft=78.54, arc_length_ft=78.54,
               radius_ft=50.0),
        _line(3, 90.0, 100.0),
        _line(4, 180.0, 150.0),
        _line(5, 270.0, 150.0),
    ]  # fmt: skip
    assert verify_closure(calls).is_fully_verified()


def test_ends_that_do_not_fit_only_suggest_the_bearing() -> None:
    # The same gap, but the side lines lean: closure alone does not verify.
    calls = [
        _curve(),
        _line(2, 0.0, 100.0),
        _line(3, 270.0, 69.46),
        _line(4, 180.0, 100.0),
    ]
    result = verify_closure(calls)
    assert not result.is_fully_verified()
    assert _check(result) is None
    (suggestion,) = _suggestions(result)
    assert "Course 1" in suggestion and "not stated in the deed" in suggestion
    assert not result.misclosure_available


def test_gap_of_another_length_suggests_nothing() -> None:
    calls = _lot()
    calls[2] = _line(3, 270.0, 104.29)
    result = verify_closure(calls)
    assert not result.is_fully_verified()
    assert _check(result) is None and not _suggestions(result)


def test_loose_closure_tolerance_does_not_loosen_the_gap() -> None:
    calls = _lot()
    calls[2] = _line(3, 270.0, 104.29)
    assert not verify_closure(calls, closure_tolerance_ft=1.0).is_fully_verified()


def test_side_line_misread_by_a_few_seconds_more_than_the_limit_is_caught() -> None:
    calls = _lot()
    calls[1] = _line(2, 10.02, 100.0)
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "changes",
    [
        {"curve_dir": "left"},
        {"direction_text": "westwardly"},
        {"direction_text": "northwardly"},
        {"non_tangent": True},
        {"is_meander": True},
        {"curve_type": "spiral"},
        {"chord_bearing": "N 9?° E"},
        {"bearing_quadrant": "N 45° E"},
        {"radial_bearing": "S 10° E"},
        {"notes": f"{CARDINAL_ONLY}; tangent bearing not read: 45 degrees"},
        {"notes": "tie or adjoiner bearing not used as tangent: N 80° E"},
        {"notes": f"{CARDINAL_ONLY}; indefinite course - requires review"},
        {"notes": "incomplete bearing - ambiguous decimal degrees"},
        {"notes": f"{CARDINAL_ONLY}; radius conflict: 200 and 210"},
        {"notes": None},
    ],
)
def test_other_evidence_about_the_curve_blocks(changes: dict[str, object]) -> None:
    result = verify_closure(_lot(**changes))
    assert not result.is_fully_verified()
    assert _check(result) is None


def test_two_curves_without_bearings_block() -> None:
    calls = _lot()
    calls[2] = _curve(3, direction_text="westwardly", curve_dir="left",
                      distance_ft=104.72, arc_length_ft=104.72, radius_ft=300.0)  # fmt: skip
    result = verify_closure(calls)
    assert not result.is_fully_verified() and _check(result) is None


def test_straight_course_without_a_bearing_is_never_placed() -> None:
    calls = _lot()
    calls[0] = DeedCall(
        course=1, direction_text="eastwardly", distance_ft=69.46, notes=CARDINAL_ONLY
    )
    result = verify_closure(calls)
    assert not result.is_fully_verified() and _check(result) is None


def test_skipped_course_blocks_placing() -> None:
    skip = SkippedCourse(
        course=5, source_excerpt="thence [illegible]", error="x", error_type="E", source_course=5
    )
    result = verify_closure(_lot(), skipped_courses=[skip])
    assert not result.is_fully_verified()
    assert _check(result) is None and not _suggestions(result)


def test_easement_tract_stays_blocked() -> None:
    tract = Tract(label="E", tract_type=TractType.EASEMENT, calls=_lot())
    assert not verify_tract(tract.calls, tract=tract).is_fully_verified()


def test_matching_second_entry_verifies_and_a_different_one_does_not() -> None:
    assert verify_closure(_lot(), double_entry_calls=_lot()).is_fully_verified()
    other = _lot(radius_ft=210.0)
    assert not verify_closure(_lot(), double_entry_calls=other).is_fully_verified()


def test_stated_area_is_still_compared() -> None:
    assert verify_closure(_lot(), stated_area_sq_ft=8400.0).is_fully_verified()
    assert not verify_closure(_lot(), stated_area_sq_ft=12000.0).is_fully_verified()


TEXT = (
    "BEGINNING at a point in the Southerly line of Elm Street; "
    "THENCE (1) Eastwardly along the same, curving to the right with a radius of 200.00 feet, "
    "an arc distance of {arc} feet to a point; "
    "THENCE (2) North 10 degrees 00 minutes 00 seconds East, 100.00 feet to a point; "
    "THENCE (3) North 90 degrees 00 minutes 00 seconds West, 104.19 feet to a point; "
    "THENCE (4) South 10 degrees 00 minutes 00 seconds East, 100.00 feet "
    "to the point and place of BEGINNING."
)


def test_parsed_deed_exports_without_a_bearing_for_the_curve(tmp_path: Path) -> None:
    calls, _ = extract_calls(TEXT.format(arc="69.81"))
    result = verify_closure(calls)
    assert result.is_fully_verified(), result.warnings

    export_verified_csv(calls, result, str(tmp_path / "lot.csv"))

    with next(tmp_path.glob("*_verified.csv")).open(encoding="utf-8") as handle:
        row = next(r for r in csv.DictReader(line for line in handle if line[0] != "#"))
    assert row["bearing_azimuth_deg_from_north"] == ""
    assert row["chord_bearing"] == ""
    assert CARDINAL_ONLY in row["notes"]
    report = next(tmp_path.glob("*.verification.txt")).read_text(encoding="utf-8")
    assert "not stated in the deed" in report
