"""Red-Green TDD tests for straight closing-pair boundary intersection checks."""

from __future__ import annotations

import itertools
import math
from pathlib import Path

import pytest
from mp_export import export_verified_csv
from mp_models import DeedCall, Point
from mp_verify import verify_closure
from mp_verify.checks import (
    check_boundary_intersections,
    check_straight_boundary_intersections,
)
from mp_verify.closure import compute_traverse


def _calls_from_vertices(vertices: list[tuple[float, float]]) -> list[DeedCall]:
    calls: list[DeedCall] = []
    for idx, ((x1, y1), (x2, y2)) in enumerate(itertools.pairwise(vertices), start=1):
        dx = x2 - x1
        dy = y2 - y1
        az = math.degrees(math.atan2(dx, dy)) % 360.0
        if az == 360.0:
            az = 0.0
        calls.append(
            DeedCall(
                course=idx,
                direction_text=f"az {az:.6f}",
                bearing_azimuth_deg_from_north=az,
                distance_ft=math.hypot(dx, dy),
            )
        )
    return calls


def test_distant_proper_crossing_on_closing_pair_flags_and_blocks_export(tmp_path: Path) -> None:
    # Closing leg (0.002, 50) -> (-0.002, 0) crosses Course 1 (0, 0) -> (0, 100) at (0, 25),
    # 25 ft from POB, while ending only 0.002 ft from POB (< 0.01 ft).
    calls = _calls_from_vertices([(0, 0), (0, 100), (50, 50), (0.002, 50), (-0.002, 0)])
    coords = compute_traverse(calls)
    misclosure = math.hypot(coords[-1].x - coords[0].x, coords[-1].y - coords[0].y)
    assert misclosure == pytest.approx(0.002, abs=1e-6)

    straight_warnings = check_straight_boundary_intersections(calls, coords)
    assert any(
        "Courses 1-4" in w and "straight boundary self-intersection" in w for w in straight_warnings
    )
    assert check_boundary_intersections(calls, coords) == straight_warnings

    result = verify_closure(calls)
    assert result.closure_passed is True
    assert result.is_fully_verified() is False
    assert any(
        "Courses 1-4" in w and "straight boundary self-intersection" in w for w in result.warnings
    )

    out_csv = tmp_path / "blocked.csv"
    with pytest.raises(ValueError, match="Cannot export verified CSV"):
        export_verified_csv(calls, result, str(out_csv))
    assert not out_csv.exists()


def test_collinear_overlap_retracing_on_closing_pair_flags() -> None:
    # Closing leg retraces Course 1 from (0, 50) down to (0, 0.002).
    retrace_calls = _calls_from_vertices([(0, 0), (0, 100), (50, 50), (0, 50), (0, 0.002)])
    retrace_coords = compute_traverse(retrace_calls)
    retrace_warnings = check_straight_boundary_intersections(retrace_calls, retrace_coords)
    assert any("Courses 1-4" in w for w in retrace_warnings)
    assert verify_closure(retrace_calls).is_fully_verified() is False

    # Closing leg covers Course 1 entirely and ends just past POB at (0, -0.002).
    # Both endpoints of Course 4 lie outside Course 1 except near POB, while Course 1's end (0, 50)
    # lies on Course 4 outside closing_tol.
    enclosing_calls = _calls_from_vertices([(0, 0), (0, 50), (50, 50), (0, 100), (0, -0.002)])
    enclosing_coords = compute_traverse(enclosing_calls)
    enclosing_warnings = check_straight_boundary_intersections(enclosing_calls, enclosing_coords)
    assert any("Courses 1-4" in w for w in enclosing_warnings)
    assert verify_closure(enclosing_calls).is_fully_verified() is False

    # Endpoint touch at closing junction (d within closing_tol) MUST NOT exempt c touching Course 1
    # at (0, 50) outside closing_tol.
    touch_c_calls = _calls_from_vertices([(0, 0), (0, 100), (50, 50), (0, 50), (0.002, 0)])
    touch_c_coords = compute_traverse(touch_c_calls)
    assert any(
        "Courses 1-4" in w
        for w in check_straight_boundary_intersections(touch_c_calls, touch_c_coords)
    )

    # Endpoint d on Course 1 inside closing_tol MUST NOT exempt b=(0, 50) lying on Course 4
    # outside closing_tol.
    touch_b_calls = _calls_from_vertices([(0, 0), (0, 50), (50, 50), (0, 100), (0, 0.002)])
    touch_b_coords = compute_traverse(touch_b_calls)
    assert any(
        "Courses 1-4" in w
        for w in check_straight_boundary_intersections(touch_b_calls, touch_b_coords)
    )

    # Collinear overlap extending just outside closing_tol (0.01 > 2*0.002 + 1e-7) flags.
    short_overlap_calls = _calls_from_vertices([(0, 0), (0, 100), (50, 50), (0, 0.01), (0, 0.002)])
    short_overlap_coords = compute_traverse(short_overlap_calls)
    assert any(
        "Courses 1-4" in w
        for w in check_straight_boundary_intersections(short_overlap_calls, short_overlap_coords)
    )


def test_exact_closure_under_relaxed_tolerance_flags_distant_crossing_and_overlap() -> None:
    # Exact closure (misclosure == 0) with collinear overlap on (0, n - 1) under relaxed tolerance:
    # closing_tol collapses to 1e-7 so the 50 ft overlap MUST be flagged.
    overlap_calls = _calls_from_vertices([(0, 0), (0, 100), (50, 50), (0, 50), (0, 0)])
    overlap_coords = compute_traverse(overlap_calls)
    assert math.hypot(overlap_coords[-1].x, overlap_coords[-1].y) == pytest.approx(0.0, abs=1e-12)
    overlap_warnings = check_straight_boundary_intersections(
        overlap_calls, overlap_coords, closure_tolerance_ft=50.0
    )
    assert any("Courses 1-4" in w for w in overlap_warnings)
    assert verify_closure(overlap_calls, closure_tolerance_ft=50.0).is_fully_verified() is False

    # Distant proper crossing at (0, 25) with sub-tolerance misclosure under closure_tolerance_ft=50.0:
    # closing neighborhood is bounded by 2 * misclosure + 1e-7, NOT closure_tolerance_ft.
    crossing_calls = _calls_from_vertices([(0, 0), (0, 100), (50, 50), (0.002, 50), (-0.002, 0)])
    crossing_coords = compute_traverse(crossing_calls)
    crossing_warnings = check_straight_boundary_intersections(
        crossing_calls, crossing_coords, closure_tolerance_ft=50.0
    )
    assert any("Courses 1-4" in w for w in crossing_warnings)
    assert verify_closure(crossing_calls, closure_tolerance_ft=50.0).is_fully_verified() is False

    # Exact closure with distant non-closing crossing under relaxed tolerance.
    non_closing_calls = _calls_from_vertices([(0, 0), (0, 100), (50, 50), (-10, 50), (0, 0)])
    non_closing_coords = compute_traverse(non_closing_calls)
    assert math.hypot(non_closing_coords[-1].x, non_closing_coords[-1].y) == pytest.approx(
        0.0, abs=1e-12
    )
    assert any(
        "Courses 1-3" in w
        for w in check_straight_boundary_intersections(
            non_closing_calls, non_closing_coords, closure_tolerance_ft=50.0
        )
    )


def test_two_course_back_and_forth_degenerate_traverse_flags() -> None:
    exact_two = _calls_from_vertices([(0, 0), (0, 100), (0, 0)])
    exact_warnings = check_straight_boundary_intersections(exact_two, compute_traverse(exact_two))
    assert any("Courses 1-2" in w for w in exact_warnings)

    near_two = _calls_from_vertices([(0, 0), (0, 100), (0, 0.004)])
    near_warnings = check_straight_boundary_intersections(near_two, compute_traverse(near_two))
    assert any("Courses 1-2" in w for w in near_warnings)


def test_open_two_course_collinear_backtrack_flags_and_non_backtrack_passes() -> None:
    open_backtrack = _calls_from_vertices([(0, 0), (0, 100), (0, 50)])
    backtrack_warnings = check_straight_boundary_intersections(
        open_backtrack, compute_traverse(open_backtrack)
    )
    assert any(
        "Courses 1-2" in w and "straight boundary self-intersection" in w
        for w in backtrack_warnings
    )

    open_l_shape = _calls_from_vertices([(0, 0), (0, 100), (100, 100)])
    assert check_straight_boundary_intersections(open_l_shape, compute_traverse(open_l_shape)) == []

    open_collinear_forward = _calls_from_vertices([(0, 0), (0, 100), (0, 200)])
    assert (
        check_straight_boundary_intersections(
            open_collinear_forward, compute_traverse(open_collinear_forward)
        )
        == []
    )

    zero_second_calls = _calls_from_vertices([(0, 0), (0, 100), (0, 50)])
    zero_second_coords = [
        Point(x=0.0, y=0.0),
        Point(x=0.0, y=100.0),
        Point(x=0.0, y=100.0),
    ]
    assert check_straight_boundary_intersections(zero_second_calls, zero_second_coords) == []


def test_open_multi_course_collinear_backtrack_flags_and_forward_continuation_passes() -> None:
    # 3-course open straight traverse: Course 1 N 90° E 100, Course 2 N 0° E 100, Course 3 S 0° W 50
    # Course 3 retraces Course 2 from (100, 100) back to (100, 50).
    backtrack_calls = [
        DeedCall(
            course=1,
            direction_text="N 90° E",
            bearing_azimuth_deg_from_north=90.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=2,
            direction_text="N 0° E",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=3,
            direction_text="S 0° W",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=50.0,
        ),
    ]
    backtrack_coords = compute_traverse(backtrack_calls)
    warnings = check_straight_boundary_intersections(backtrack_calls, backtrack_coords)
    assert any("Courses 2-3" in w and "straight boundary self-intersection" in w for w in warnings)
    result = verify_closure(backtrack_calls)
    intersections_check = next(c for c in result.checks if c.name == "boundary_intersections")
    assert intersections_check.status == "failed"

    # 3-course collinear forward continuation: N 90° E 100, N 0° E 50, N 0° E 50 -> passes.
    forward_calls = [
        DeedCall(
            course=1,
            direction_text="N 90° E",
            bearing_azimuth_deg_from_north=90.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=2,
            direction_text="N 0° E",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=50.0,
        ),
        DeedCall(
            course=3,
            direction_text="N 0° E",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=50.0,
        ),
    ]
    forward_coords = compute_traverse(forward_calls)
    assert check_straight_boundary_intersections(forward_calls, forward_coords) == []


def test_valid_closed_straight_parcels_with_sub_tolerance_misclosure_pass() -> None:
    # 1. Overshooting crossing within 2 * misclosure + 1e-7 (~0.0028 ft misclosure, crosses at (0, 0.002))
    crossing_ok = _calls_from_vertices(
        [(0, 0), (0, 100), (100, 100), (100, 0.004), (-0.002, 0.002)]
    )
    assert check_straight_boundary_intersections(crossing_ok, compute_traverse(crossing_ok)) == []
    assert verify_closure(crossing_ok).is_fully_verified() is True

    # 2. Closing endpoint touches Course 1 at (0, 0.004)
    touch_d_ok = _calls_from_vertices([(0, 0), (0, 100), (100, 100), (100, 0), (0, 0.004)])
    assert check_straight_boundary_intersections(touch_d_ok, compute_traverse(touch_d_ok)) == []
    assert verify_closure(touch_d_ok).is_fully_verified() is True

    # 3. POB lies on closing segment (Course 4 overshoots past (0, 0) to (-0.004, 0))
    touch_a_ok = _calls_from_vertices([(0, 0), (0, 100), (100, 100), (100, 0), (-0.004, 0)])
    assert check_straight_boundary_intersections(touch_a_ok, compute_traverse(touch_a_ok)) == []
    assert verify_closure(touch_a_ok).is_fully_verified() is True


def test_acute_31_deg_straight_closing_corner_at_0_008_ft_misclosure_passes() -> None:
    # Course 1 runs east along y=0 from (0,0) to (100,0).
    # Course 3 approaches (0, -0.008) from azimuth 239 deg (31 deg acute angle to Course 1),
    # crossing Course 1 at x = 0.008 / tan(31 deg) ~= 0.013314 ft, which is ~0.015533 ft from
    # coordinates[-1] = (0, -0.008): > 0.01 ft closure_tolerance_ft, but < 2 * 0.008 + 1e-7.
    angle_rad = math.radians(31.0)
    cx = 50.0 * math.cos(angle_rad)
    cy = -0.008 + 50.0 * math.sin(angle_rad)
    calls = _calls_from_vertices([(0.0, 0.0), (100.0, 0.0), (cx, cy), (0.0, -0.008)])
    coords = compute_traverse(calls)
    misclosure = math.hypot(coords[-1].x - coords[0].x, coords[-1].y - coords[0].y)
    assert misclosure == pytest.approx(0.008, abs=1e-6)

    assert check_straight_boundary_intersections(calls, coords) == []
    result = verify_closure(calls)
    assert result.is_fully_verified() is True


def test_valid_parcel_under_relaxed_closure_tolerance_ending_on_course_1_passes() -> None:
    calls = _calls_from_vertices([(0, 0), (0, 20), (20, 20), (20, 0), (0, 0.03)])
    coords = compute_traverse(calls)
    assert check_straight_boundary_intersections(calls, coords) != []
    assert check_straight_boundary_intersections(calls, coords, closure_tolerance_ft=0.05) == []


def test_collinear_meeting_at_pob_without_distant_overlap_and_zero_length_course_safe() -> None:
    # Course 4 approaches POB from (0, -50) along x=0 and stops at (0, 0.002):
    # overlap [0, 0.002] lies entirely within closing_tol (0.004 + 1e-7).
    tiny_overshoot = _calls_from_vertices([(0, 0), (0, 100), (50, 50), (0, -50), (0, 0.002)])
    assert (
        check_straight_boundary_intersections(tiny_overshoot, compute_traverse(tiny_overshoot))
        == []
    )

    # Collinear undershoot stopping 0.002 ft short of POB is disjoint -> passes.
    tiny_undershoot = _calls_from_vertices([(0, 0), (0, 100), (50, 50), (0, -50), (0, -0.002)])
    assert (
        check_straight_boundary_intersections(tiny_undershoot, compute_traverse(tiny_undershoot))
        == []
    )

    # Exact 180-deg approach meeting POB at (0, 0) without overlap passes.
    exact_meeting = _calls_from_vertices([(0, 0), (0, 100), (50, 50), (0, -50), (0, 0)])
    assert (
        check_straight_boundary_intersections(exact_meeting, compute_traverse(exact_meeting)) == []
    )

    # Degenerate zero-length coordinate segment does not raise ZeroDivisionError.
    calls = _calls_from_vertices([(0, 0), (0, 1), (50, 0), (50, 50), (0, 0.002)])
    degenerate_coords = [
        Point(x=0.0, y=0.0),
        Point(x=0.0, y=0.0),
        Point(x=50.0, y=0.0),
        Point(x=50.0, y=50.0),
        Point(x=0.0, y=0.002),
    ]
    assert check_straight_boundary_intersections(calls, degenerate_coords) == []
