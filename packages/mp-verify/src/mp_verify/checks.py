"""Individual verification checks and CheckResult assembly for metes and bounds traverses."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal

from mp_bearing import (
    arc_length_tolerance_ft as arc_length_tolerance_ft,
)
from mp_bearing import (
    bearing_difference_uncertainty_rad as bearing_difference_uncertainty_rad,
)
from mp_bearing import (
    chord_length_tolerance_ft as chord_length_tolerance_ft,
)
from mp_bearing import (
    deflection_chord_tolerance_ft as deflection_chord_tolerance_ft,
)
from mp_bearing import (
    tangent_chord_deflection as tangent_chord_deflection,
)
from mp_bearing import (
    tangent_chord_tolerance_deg as tangent_chord_tolerance_deg,
)
from mp_models import (
    DESCRIPTION_ROLES_CHECK,
    NON_BOUNDARY_CHECK,
    CheckResult,
    DeedCall,
    Point,
    Tract,
    TractType,
    is_boundary_tract,
    non_boundary_detail,
    non_boundary_marks,
    non_boundary_marks_detail,
    roles_need_review,
    roles_review_detail,
    tract_kind,
)

from .course_checks import (
    check_area_reasonableness as check_area_reasonableness,
)
from .course_checks import (
    check_bearing_reversals as check_bearing_reversals,
)
from .course_checks import (
    check_distance_reasonableness as check_distance_reasonableness,
)
from .course_checks import (
    check_interior_angles as check_interior_angles,
)
from .course_checks import (
    check_parallelism as check_parallelism,
)
from .course_checks import (
    evaluate_interior_angles as evaluate_interior_angles,
)
from .curve_checks import (
    block_curve_consistency as block_curve_consistency,
)
from .curve_checks import (
    check_curve_consistency as _check_curve_consistency_impl,
)
from .curve_checks import (
    chord_only_delta_detail as chord_only_delta_detail,
)
from .curve_checks import (
    radial_chord_issue as radial_chord_issue,
)
from .curve_checks import (
    radial_tangent_issue as radial_tangent_issue,
)
from .curve_checks import (
    tangent_chord_issue as tangent_chord_issue,
)
from .double_entry_checks import (
    _has_curve_fields as _has_curve_fields,
)
from .double_entry_checks import (
    compare_double_entry as compare_double_entry,
)
from .intersection_checks import (
    check_straight_boundary_intersections as check_straight_boundary_intersections,
)
from .tangents import (
    chord_is_feasible as chord_is_feasible,
)
from .tangents import (
    curve_sweep as curve_sweep,
)
from .tangents import (
    entry_azimuth,
    exit_azimuth,
    has_determined_direction,
    is_curved_course,
    is_spiral,
    parse_chord,
    radial_tangent_in,
    stated_tangent,
)
from .tangents import (
    radial_implied_tangent as radial_implied_tangent,
)
from .tangents import (
    stated_sweep_with_error as stated_sweep_with_error,
)
from .topology import (
    CLOSURE_TOLERANCE_FT as CLOSURE_TOLERANCE_FT,
)
from .topology import (
    _is_closing_junction_contact as _is_closing_junction_contact,
)
from .topology import (
    check_curved_boundary_intersections as check_curved_boundary_intersections,
)


def check_boundary_intersections(
    calls: list[DeedCall],
    coordinates: list[Point],
    *,
    closure_tolerance_ft: float = CLOSURE_TOLERANCE_FT,
) -> list[str]:
    """Check straight and circular boundaries without substituting chords for arcs."""
    return check_straight_boundary_intersections(
        calls, coordinates, closure_tolerance_ft=closure_tolerance_ft
    ) + check_curved_boundary_intersections(
        calls, coordinates, closure_tolerance_ft=closure_tolerance_ft
    )


def check_curve_consistency(
    calls: list[DeedCall],
    tangent_issues: Mapping[int, str | None] | None = None,
) -> tuple[bool, list[str]]:
    """Check curve math consistency: L ~ R*delta, chord ~ 2R*sin(delta/2).

    When delta_deg is not provided but both radius_ft and arc_length_ft
    are present, the implied delta is derived from arc/radius and used
    for consistency checks (including chord validation). A stated tangent
    azimuth with a chord bearing is cross-checked by ``tangent_chord_issue``.
    Elements agree within the rounding of the stated values propagated through
    the curve formulas (``mp_bearing`` tolerance helpers, shared with the plot
    builder so verification and plotting accept the same curves).
    """
    return _check_curve_consistency_impl(
        calls,
        tangent_issues=tangent_issues,
        tangent_chord_fn=tangent_chord_issue,
    )


def evaluate_tract_role(label: str, tract_type: TractType | str) -> CheckResult | None:
    """Block an easement/exception tract: it can close, but is never the parcel boundary."""
    if is_boundary_tract(tract_type):
        return None
    kind = tract_kind(tract_type)
    return CheckResult(
        name=NON_BOUNDARY_CHECK,
        status="blocked",
        reason=kind,
        detail=non_boundary_detail(label, tract_type),
        inputs={"tract_type": kind},
    )


def evaluate_non_boundary_marks(calls: Sequence[DeedCall]) -> CheckResult | None:
    """Block calls bearing an easement/exception tract's note, with or without the tract."""
    kinds = non_boundary_marks(calls)
    if not kinds:
        return None
    return CheckResult(
        name=NON_BOUNDARY_CHECK,
        status="blocked",
        reason="/".join(kinds),
        detail=non_boundary_marks_detail(kinds),
        inputs={"tract_type": "/".join(kinds)},
    )


def evaluate_description_roles(
    tracts: Sequence[Tract], calls: Sequence[DeedCall] = ()
) -> CheckResult | None:
    """Block every tract of a deed whose description roles were inferred, not headed."""
    reasons = roles_need_review(tracts, calls)
    if not reasons:
        return None
    return CheckResult(
        name=DESCRIPTION_ROLES_CHECK,
        status="blocked",
        reason="roles_need_review",
        detail=roles_review_detail(reasons),
        inputs={"tracts": len(tracts), "tracts_needing_review": len(reasons)},
    )


def _check_outcome(
    name: str,
    issues: list[str],
    *,
    applicable: bool = True,
    blocked: bool = False,
    detail: str,
    inputs: dict[str, float | str | bool] | None = None,
) -> CheckResult:
    status: Literal["passed", "failed", "not_applicable", "blocked"] = (
        "failed"
        if issues
        else "blocked"
        if blocked
        else "passed"
        if applicable
        else "not_applicable"
    )
    return CheckResult(
        name=name,
        status=status,
        reason=(
            "issues_detected"
            if issues
            else "missing_required_inputs"
            if blocked
            else "check_passed"
            if applicable
            else "no_applicable_inputs"
        ),
        detail="; ".join(issues) if issues else detail,
        inputs=inputs or {},
    )


def _build_traverse_closure_check(
    *,
    closure_missing: bool,
    closure_unpositioned: bool,
    closure_passed: bool,
    misclosure: float,
    tolerance: float,
    misclosure_available: bool,
) -> CheckResult:
    return CheckResult(
        name="traverse_closure",
        status="blocked"
        if closure_missing or closure_unpositioned
        else "passed"
        if closure_passed
        else "failed",
        reason="missing_bearings"
        if closure_missing
        else "unpositioned_courses"
        if closure_unpositioned
        else "within_tolerance"
        if closure_passed
        else "misclosure_exceeds_tolerance",
        detail=(
            "Traverse closure requires a bearing for every boundary course"
            if closure_missing
            else "Misclosure not determined: a course could not be positioned"
            if closure_unpositioned
            else f"misclosure: {misclosure:.4f} ft; tolerance: {tolerance} ft"
        ),
        inputs=(
            {
                "misclosure_total_ft": misclosure,
                "misclosure_available": True,
                "tolerance_ft": tolerance,
            }
            if misclosure_available
            else {"misclosure_available": False, "tolerance_ft": tolerance}
        ),
    )


def _build_curve_consistency_check(
    circular_curves: list[DeedCall],
    *,
    curve_consistency_passed: bool,
    curve_issues: list[str] | None,
) -> CheckResult:
    curve_incomplete = any(
        call.curve_dir is None
        or call.radius_ft is None
        or call.radius_ft <= 0
        or not ((call.delta_deg or 0) > 0 or (call.arc_length_ft or 0) > 0)
        for call in circular_curves
    )
    redundant_curves = [
        call
        for call in circular_curves
        if (call.delta_deg is not None and call.arc_length_ft is not None)
        or call.chord_length_ft is not None
    ]
    return _check_outcome(
        "curve_consistency",
        [] if curve_consistency_passed else (curve_issues or ["Curve math inconsistency detected"]),
        applicable=bool(circular_curves) and len(redundant_curves) == len(circular_curves),
        blocked=curve_incomplete,
        detail=(
            "Curve geometry requires direction, positive radius, and positive delta or arc length"
            if curve_incomplete
            else "No curved courses"
            if not circular_curves
            else "Some curves lack a redundant measure for an independent consistency check"
            if len(redundant_curves) != len(circular_curves)
            else "All supplied redundant curve elements are consistent"
        ),
    )


def _build_parallelism_check(calls: list[DeedCall], parallel_warnings: list[str]) -> CheckResult:
    continuing = [
        i
        for i, call in enumerate(calls)
        # Course 0 has no predecessor, so it cannot form a continuing-line pair.
        if i > 0
        and call.along
        and ("continuing" in call.along.lower() or "same line" in call.along.lower())
    ]
    parallel_blocked = any(
        entry_azimuth(calls[i]) is None or exit_azimuth(calls[i - 1]) is None for i in continuing
    )
    return _check_outcome(
        "parallelism",
        parallel_warnings,
        applicable=bool(continuing),
        blocked=parallel_blocked,
        detail=(
            "Continuing-line check requires both adjacent bearings"
            if parallel_blocked
            else "Continuing lines checked"
            if continuing
            else "No continuing-line constraints"
        ),
    )


def _build_boundary_intersections_check(
    intersection_warnings: list[str],
    *,
    missing: bool,
    closure_unpositioned: bool,
    insufficient_topology: bool,
) -> CheckResult:
    unavailable = any("unavailable" in issue for issue in intersection_warnings)
    failures = [issue for issue in intersection_warnings if "unavailable" not in issue]
    return _check_outcome(
        "boundary_intersections",
        ["Straight-segment and circular-arc checks: " + "; ".join(failures)] if failures else [],
        blocked=missing or closure_unpositioned or unavailable or insufficient_topology,
        detail=(
            "Boundary topology requires complete bearings"
            if missing
            else "Boundary topology requires every course to be positioned"
            if closure_unpositioned
            else "At least three straight courses are required for boundary topology"
            if insufficient_topology
            else "; ".join(intersection_warnings)
            if unavailable
            else "Straight-segment and circular-arc checks found no intersections"
        ),
    )


def _build_area_reasonableness_check(
    *,
    stated_area_sq_ft: float,
    area_sq_ft: float,
    area_available: bool,
    missing: bool,
) -> CheckResult:
    area_issues: list[str] = []
    if stated_area_sq_ft > 0 and area_available and not missing:
        if abs(area_sq_ft - stated_area_sq_ft) / stated_area_sq_ft > 0.05:
            area_issues.append(
                f"Computed area differs from stated area by more than 5% ({area_sq_ft:.2f} vs {stated_area_sq_ft:.2f} sq ft)"
            )
    blocked = stated_area_sq_ft > 0 and (missing or not area_available)
    return _check_outcome(
        "area_reasonableness",
        area_issues,
        applicable=stated_area_sq_ft > 0,
        blocked=blocked,
        detail="Area comparison requires complete boundary and exception geometry"
        if blocked
        else "Computed area within 5% of stated area"
        if stated_area_sq_ft > 0
        else "No stated area to compare",
        inputs={"area_available": area_available},
    )


def _build_bearing_reversals_check(
    calls: list[DeedCall], reversal_warnings: list[str]
) -> CheckResult:
    straight_pairs = [
        (first, second)
        for first, second in zip(calls, calls[1:], strict=False)
        if not is_curved_course(first) and not is_curved_course(second)
    ]
    reversals_blocked = any(
        not first.is_complete_bearing() or not second.is_complete_bearing()
        for first, second in straight_pairs
    )
    return _check_outcome(
        "bearing_reversals",
        reversal_warnings,
        applicable=bool(straight_pairs),
        blocked=reversals_blocked,
        detail="Reversal check requires complete adjacent bearings"
        if reversals_blocked
        else "Adjacent straight courses checked"
        if straight_pairs
        else "No adjacent straight-course pairs",
    )


def build_verification_checks(
    calls: list[DeedCall],
    *,
    closure_passed: bool,
    misclosure: float,
    tolerance: float,
    curve_consistency_passed: bool,
    parallel_warnings: list[str],
    intersection_warnings: list[str],
    reversal_warnings: list[str],
    distance_warnings: list[str],
    stated_area_sq_ft: float,
    area_sq_ft: float,
    area_available: bool,
    double_entry_performed: bool,
    discrepancies: list[str],
    curve_issues: list[str] | None = None,
    misclosure_available: bool = True,
    positioned: list[bool],
) -> list[CheckResult]:
    """Build auditable engine outcomes without turning unavailable checks into passes.

    ``positioned[i]`` is the traverse outcome for ``calls[i]`` (required: the caller's
    own traverse, never re-derived here). Closure follows it: a course positioned by
    its chord is not missing, and a course with a stated bearing that still cannot be
    positioned is unpositioned, not missing. An undetermined misclosure is never
    recorded as a measured input.
    """
    incomplete = any(not has_determined_direction(call) for call in calls)
    missing = incomplete or not calls
    unpositioned = [call for call, ok in zip(calls, positioned, strict=True) if not ok]
    # A non-tangent curve's course bearing is not its orientation (stated_tangent).
    closure_missing = not calls or any(
        stated_tangent(call) is None
        and radial_tangent_in(call) is None
        and parse_chord(call) is None
        for call in unpositioned
    )
    closure_unpositioned = bool(unpositioned) or not misclosure_available
    curves = [call for call in calls if is_curved_course(call)]
    # Spirals are reported by closure as spiral_geometry_unverified, never by circular rules.
    circular_curves = [call for call in curves if not is_spiral(call)]
    insufficient_topology = not curves and len(calls) < 3
    return [
        _build_traverse_closure_check(
            closure_missing=closure_missing,
            closure_unpositioned=closure_unpositioned,
            closure_passed=closure_passed,
            misclosure=misclosure,
            tolerance=tolerance,
            misclosure_available=misclosure_available,
        ),
        evaluate_interior_angles(calls, positioned),
        _build_curve_consistency_check(
            circular_curves,
            curve_consistency_passed=curve_consistency_passed,
            curve_issues=curve_issues,
        ),
        _build_parallelism_check(calls, parallel_warnings),
        _build_boundary_intersections_check(
            intersection_warnings,
            missing=missing,
            closure_unpositioned=closure_unpositioned,
            insufficient_topology=insufficient_topology,
        ),
        _build_area_reasonableness_check(
            stated_area_sq_ft=stated_area_sq_ft,
            area_sq_ft=area_sq_ft,
            area_available=area_available,
            missing=missing,
        ),
        _check_outcome(
            "double_entry",
            discrepancies,
            applicable=double_entry_performed,
            detail="Independent entries match"
            if double_entry_performed
            else "No independent second entry supplied",
        ),
        _build_bearing_reversals_check(calls, reversal_warnings),
        _check_outcome(
            "distance_reasonableness",
            distance_warnings,
            blocked=not calls,
            detail="Boundary distances checked",
        ),
    ]
