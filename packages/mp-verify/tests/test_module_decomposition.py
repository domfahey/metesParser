"""TDD tests verifying decomposition of mp_verify.closure and mp_verify.checks."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

from mp_models import DeedCall

SRC_DIR = Path(__file__).resolve().parents[1] / "src" / "mp_verify"


def _square_calls() -> list[DeedCall]:
    return [
        DeedCall(
            course=1,
            direction_text="N 00°00'00\" E",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=2,
            direction_text="S 90°00'00\" E",
            bearing_azimuth_deg_from_north=90.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=3,
            direction_text="S 00°00'00\" W",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=4,
            direction_text="N 90°00'00\" W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=100.0,
        ),
    ]


def _sample_curve_call() -> DeedCall:
    return DeedCall(
        course=1,
        direction_text="N 00°00'00\" E",
        bearing_azimuth_deg_from_north=0.0,
        distance_ft=100.0,
        curve_dir="right",
        radius_ft=100.0,
        delta_deg=90.0,
        arc_length_ft=157.08,
        chord_bearing="N 45°00'00\" E",
        chord_length_ft=141.42,
    )


def test_submodules_import_without_circular_imports() -> None:
    for mod_name in (
        "mp_verify.closure_audit",
        "mp_verify.closure_metrics",
        "mp_verify.closure_summary",
        "mp_verify.course_checks",
        "mp_verify.curve_checks",
        "mp_verify.double_entry_checks",
        "mp_verify.intersection_checks",
    ):
        mod = importlib.import_module(mod_name)
        assert mod is not None


def test_closure_and_checks_module_line_counts() -> None:
    for filename in ("closure.py", "checks.py"):
        line_count = len((SRC_DIR / filename).read_text(encoding="utf-8").splitlines())
        assert line_count <= 600, f"{filename} has {line_count} lines (> 600)"


def test_closure_and_checks_max_function_length() -> None:
    for filename in ("closure.py", "checks.py"):
        source = (SRC_DIR / filename).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=filename)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                assert node.end_lineno is not None
                length = node.end_lineno - node.lineno + 1
                assert length <= 120, (
                    f"{filename}:{node.lineno} {node.name} has {length} lines (> 120)"
                )


def test_public_and_private_exports_preserved() -> None:
    import mp_verify
    import mp_verify.checks as checks
    import mp_verify.closure as closure

    for name in (
        "get_closure_summary",
        "verify_closure",
        "verify_tract",
    ):
        assert hasattr(mp_verify, name)
        assert hasattr(closure, name)

    for name in (
        "CLOSURE_TOLERANCE_FT",
        "compute_traverse",
        "calculate_area",
        "calculate_perimeter",
        "_calculate_exception_area",
        "_validate_non_negative_float",
        "verify_tract",
        "_verify_tract",
        "_merge_skips",
        "skips_for_tract",
        "_block_skipped_closure",
        "verify_closure",
        "_ROLE_CHECK_NAMES",
        "_verify_single",
        "get_closure_summary",
        "analyze_courses",
        "traverse_positions",
        "tangent_chord_issue",
        "calculate_confidence_score",
        "score_call_quality",
        "build_verification_checks",
        "block_curve_consistency",
        "chord_only_delta_detail",
        "check_bearing_reversals",
        "check_boundary_intersections",
        "check_curve_consistency",
        "check_distance_reasonableness",
        "check_interior_angles",
        "check_parallelism",
        "compare_double_entry",
        "evaluate_description_roles",
        "evaluate_non_boundary_marks",
        "evaluate_tract_role",
    ):
        assert hasattr(closure, name), f"mp_verify.closure missing {name}"

    for name in (
        "CLOSURE_TOLERANCE_FT",
        "_is_closing_junction_contact",
        "check_curved_boundary_intersections",
        "check_boundary_intersections",
        "check_straight_boundary_intersections",
        "evaluate_tract_role",
        "evaluate_non_boundary_marks",
        "evaluate_description_roles",
        "evaluate_interior_angles",
        "build_verification_checks",
        "chord_only_delta_detail",
        "block_curve_consistency",
        "check_interior_angles",
        "check_parallelism",
        "tangent_chord_issue",
        "radial_chord_issue",
        "radial_tangent_issue",
        "check_curve_consistency",
        "check_bearing_reversals",
        "check_distance_reasonableness",
        "check_area_reasonableness",
        "_has_curve_fields",
        "compare_double_entry",
    ):
        assert hasattr(checks, name), f"mp_verify.checks missing {name}"


def test_extracted_submodules_produce_identical_results() -> None:
    import mp_verify.checks as checks
    import mp_verify.closure as closure
    import mp_verify.closure_metrics as closure_metrics
    import mp_verify.closure_summary as closure_summary
    import mp_verify.course_checks as course_checks
    import mp_verify.curve_checks as curve_checks
    import mp_verify.double_entry_checks as double_entry_checks
    import mp_verify.intersection_checks as intersection_checks

    calls = _square_calls()
    result = closure.verify_closure(calls)
    points = closure.compute_traverse(calls)

    assert closure_summary.get_closure_summary(result, calls) == closure.get_closure_summary(
        result, calls
    )
    assert closure_metrics.calculate_area(points, calls=calls) == closure.calculate_area(
        points, calls=calls
    )
    assert closure_metrics.calculate_perimeter(calls) == closure.calculate_perimeter(calls)
    assert course_checks.check_interior_angles(calls, points) == checks.check_interior_angles(
        calls, points
    )
    assert course_checks.evaluate_interior_angles(
        calls, [True, True, True, True]
    ) == checks.evaluate_interior_angles(calls, [True, True, True, True])
    assert course_checks.check_parallelism(calls) == checks.check_parallelism(calls)
    assert course_checks.check_bearing_reversals(calls) == checks.check_bearing_reversals(calls)
    assert course_checks.check_distance_reasonableness(
        calls
    ) == checks.check_distance_reasonableness(calls)
    assert course_checks.check_area_reasonableness(
        10000.0, 9000.0
    ) == checks.check_area_reasonableness(10000.0, 9000.0)

    curve_calls = [_sample_curve_call()]
    assert curve_checks.check_curve_consistency(curve_calls) == checks.check_curve_consistency(
        curve_calls
    )
    assert curve_checks.tangent_chord_issue(curve_calls[0]) == checks.tangent_chord_issue(
        curve_calls[0]
    )
    assert curve_checks.radial_chord_issue(curve_calls[0]) == checks.radial_chord_issue(
        curve_calls[0]
    )
    assert curve_checks.radial_tangent_issue(curve_calls[0]) == checks.radial_tangent_issue(
        curve_calls[0]
    )

    bowtie = [
        calls[0],
        DeedCall(
            course=2,
            direction_text="S 45°00'00\" E",
            bearing_azimuth_deg_from_north=135.0,
            distance_ft=141.42,
        ),
        DeedCall(
            course=3,
            direction_text="N 00°00'00\" E",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=4,
            direction_text="S 45°00'00\" W",
            bearing_azimuth_deg_from_north=225.0,
            distance_ft=141.42,
        ),
    ]
    bowtie_pts = closure.compute_traverse(bowtie)
    assert intersection_checks.check_straight_boundary_intersections(
        bowtie, bowtie_pts
    ) == checks.check_straight_boundary_intersections(bowtie, bowtie_pts)
    assert intersection_checks.check_boundary_intersections(
        bowtie, bowtie_pts
    ) == checks.check_boundary_intersections(bowtie, bowtie_pts)

    alt = [calls[0], calls[1], calls[2], curve_calls[0]]
    assert double_entry_checks.compare_double_entry(calls, alt) == checks.compare_double_entry(
        calls, alt
    )
