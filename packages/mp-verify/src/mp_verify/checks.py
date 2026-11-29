"""Individual verification checks for metes and bounds traverses.

Each check is a module-level function returning warnings or pass/fail results.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from typing import Literal

from mp_bearing import (
    arc_length_tolerance_ft,
    bearing_difference_uncertainty_rad,
    chord_length_tolerance_ft,
    deflection_chord_tolerance_ft,
    tangent_chord_deflection,
    tangent_chord_tolerance_deg,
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

from .tangents import (
    chord_is_feasible,
    curve_sweep,
    entry_azimuth,
    exit_azimuth,
    has_determined_direction,
    is_curved_course,
    is_spiral,
    parse_chord,
    radial_implied_tangent,
    radial_tangent_in,
    stated_sweep_with_error,
    stated_tangent,
)
from .topology import (
    CLOSURE_TOLERANCE_FT,
    _is_closing_junction_contact,
    check_curved_boundary_intersections,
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


def evaluate_tract_role(label: str, tract_type: TractType | str) -> CheckResult | None:
    """Block an easement/exception tract: it can close, but is never the parcel boundary.

    Boundary tracts (main, addition) return ``None``: no role check applies.
    """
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
    """Block calls bearing an easement/exception tract's note, with or without the tract.

    Every call of a non-boundary tract carries its kind's note
    (``mp_models.mark_non_boundary``), so the calls are never verified as a parcel
    boundary however they are selected or re-imported. ``None`` when no call bears one.
    """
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
    """Block every tract of a deed whose description roles were inferred, not headed.

    Fail closed (``mp_models.roles_need_review``): when a deed has several
    descriptions and any role came from wording rather than an explicit tract
    heading, no tract is verified, whatever its geometry; neither are calls bearing
    the role-review mark a blocked deed's flat calls carry. ``None`` when every role
    is established.
    """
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


def evaluate_interior_angles(calls: list[DeedCall], positioned: list[bool]) -> CheckResult:
    """Report whether the straight-polygon angle test actually ran.

    ``positioned[i]`` is the traverse outcome for ``calls[i]``. Missing bearings take
    precedence over a curved boundary: ``not_applicable`` counts as acceptable for
    full verification, so a curved boundary with an undetermined course is blocked,
    never not applicable.
    """
    # A curve fixed by chord bearing and sweep has determined tangents, and a course
    # positioned by its stated chord states its direction: neither is missing (the
    # closure's incomplete-bearing rule).
    missing = [
        str(call.course)
        for call, ok in zip(calls, positioned, strict=True)
        if not has_determined_direction(call) and not ok
    ]
    if missing:
        return CheckResult(
            name="interior_angles",
            status="blocked",
            reason="missing_bearings",
            detail=f"Required bearings missing for courses {', '.join(missing)}",
        )
    if any(is_curved_course(call) for call in calls):
        return CheckResult(
            name="interior_angles",
            status="not_applicable",
            reason="curved_boundary",
            detail="Straight-polygon angle sum does not apply to curved boundaries",
        )
    if len(calls) < 3:
        return CheckResult(
            name="interior_angles",
            status="blocked",
            reason="insufficient_courses",
            detail="At least three straight courses are required for an angle sum",
        )
    actual_sum = sum(
        (
            (calls[(i + 1) % len(calls)].bearing_azimuth_deg_from_north or 0)
            - (call.bearing_azimuth_deg_from_north or 0)
            + 180
        )
        % 360
        - 180
        for i, call in enumerate(calls)
    )
    passed = abs(abs(actual_sum) - 360) < 5
    return CheckResult(
        name="interior_angles",
        status="passed" if passed else "failed",
        reason="angle_sum_within_tolerance" if passed else "angle_sum_mismatch",
        detail=f"Signed exterior angle sum: {actual_sum:.4f} degrees; expected +/-360 within 5 degrees",
        inputs={"signed_angle_sum_deg": actual_sum, "tolerance_deg": 5.0},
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

    def outcome(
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
    insufficient_topology = not curves and len(calls) < 3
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
    straight_pairs = [
        (first, second)
        for first, second in zip(calls, calls[1:], strict=False)
        if not is_curved_course(first) and not is_curved_course(second)
    ]
    reversals_blocked = any(
        not first.is_complete_bearing() or not second.is_complete_bearing()
        for first, second in straight_pairs
    )
    area_issues = []
    if stated_area_sq_ft > 0 and area_available and not missing:
        if abs(area_sq_ft - stated_area_sq_ft) / stated_area_sq_ft > 0.05:
            area_issues.append(
                f"Computed area differs from stated area by more than 5% ({area_sq_ft:.2f} vs {stated_area_sq_ft:.2f} sq ft)"
            )
    unavailable_intersections = any("unavailable" in issue for issue in intersection_warnings)
    intersection_failures = [issue for issue in intersection_warnings if "unavailable" not in issue]
    return [
        CheckResult(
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
        ),
        evaluate_interior_angles(calls, positioned),
        outcome(
            "curve_consistency",
            []
            if curve_consistency_passed
            else (curve_issues or ["Curve math inconsistency detected"]),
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
        ),
        outcome(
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
        ),
        outcome(
            "boundary_intersections",
            ["Straight-segment and circular-arc checks: " + "; ".join(intersection_failures)]
            if intersection_failures
            else [],
            blocked=missing
            or closure_unpositioned
            or unavailable_intersections
            or insufficient_topology,
            detail=(
                "Boundary topology requires complete bearings"
                if missing
                else "Boundary topology requires every course to be positioned"
                if closure_unpositioned
                else "At least three straight courses are required for boundary topology"
                if insufficient_topology
                else "; ".join(intersection_warnings)
                if unavailable_intersections
                else "Straight-segment and circular-arc checks found no intersections"
            ),
        ),
        outcome(
            "area_reasonableness",
            area_issues,
            applicable=stated_area_sq_ft > 0,
            blocked=stated_area_sq_ft > 0 and (missing or not area_available),
            detail="Area comparison requires complete boundary and exception geometry"
            if stated_area_sq_ft > 0 and (missing or not area_available)
            else "Computed area within 5% of stated area"
            if stated_area_sq_ft > 0
            else "No stated area to compare",
            inputs={"area_available": area_available},
        ),
        outcome(
            "double_entry",
            discrepancies,
            applicable=double_entry_performed,
            detail="Independent entries match"
            if double_entry_performed
            else "No independent second entry supplied",
        ),
        outcome(
            "bearing_reversals",
            reversal_warnings,
            applicable=bool(straight_pairs),
            blocked=reversals_blocked,
            detail="Reversal check requires complete adjacent bearings"
            if reversals_blocked
            else "Adjacent straight courses checked"
            if straight_pairs
            else "No adjacent straight-course pairs",
        ),
        outcome(
            "distance_reasonableness",
            distance_warnings,
            blocked=not calls,
            detail="Boundary distances checked",
        ),
    ]


def chord_only_delta_detail(courses: list[tuple[int, bool]]) -> str:
    """Describe chord-only curves whose delta/arc is not stated.

    Each entry is (course, tangent_stated). Without a tangent, radius and chord
    alone leave the minor or major arc ambiguous. With a stated tangent the arc is
    determined, but its delta/arc is not stated and verification does not derive it.
    """
    without_tangent = [str(course) for course, tangent in courses if not tangent]
    with_tangent = [str(course) for course, tangent in courses if tangent]
    parts = []
    if without_tangent:
        parts.append(
            "Curve delta/arc not stated (minor or major arc ambiguous); "
            "positioned by chord only on course(s) " + ", ".join(without_tangent)
        )
    if with_tangent:
        parts.append(
            "Curve delta/arc not stated and not derived from the stated tangent and chord; "
            "positioned by chord only on course(s) " + ", ".join(with_tangent)
        )
    return "; ".join(parts)


def block_curve_consistency(
    checks: list[CheckResult],
    blocks: list[tuple[str, str]],
) -> list[CheckResult]:
    """Downgrade curve_consistency to blocked for every applicable (reason, detail) block.

    A failed curve check stays failed: a detected inconsistency is stronger than a
    missing input. Otherwise all supplied reasons and details are combined, so no
    block silently overwrites another.
    """
    if not blocks:
        return checks
    return [
        CheckResult(
            name="curve_consistency",
            status="blocked",
            reason=",".join(reason for reason, _ in blocks),
            detail="; ".join(detail for _, detail in blocks),
        )
        if check.name == "curve_consistency" and check.status != "failed"
        else check
        for check in checks
    ]


def check_interior_angles(calls: list[DeedCall], coordinates: list[Point]) -> bool:
    """Check if interior angles sum correctly: (n-2) * 180 degrees.

    This check only applies to all-straight polygons (no curves).

    Note: This is a simplified check that verifies the sum of signed exterior
    angles equals +/-360 degrees, which is mathematically equivalent to checking
    interior angles sum to (n-2)*180 degrees.

    Args:
        calls: List of DeedCall objects.
        coordinates: List of computed traverse points (unused but part of API).

    Returns:
        True if angles sum correctly (within tolerance).
    """
    if any(not call.is_complete_bearing() or is_curved_course(call) for call in calls):
        return True

    n = len(calls)
    if n < 3:
        return True

    deflection_angles = []
    for i in range(n):
        current = calls[i]
        next_call = calls[(i + 1) % n]

        az1 = current.bearing_azimuth_deg_from_north or 0
        az2 = next_call.bearing_azimuth_deg_from_north or 0

        # Signed turns retain concave corners and either traversal orientation.
        deflection = (az2 - az1 + 180.0) % 360.0 - 180.0

        deflection_angles.append(deflection)

    actual_sum = sum(deflection_angles)

    return abs(abs(actual_sum) - 360.0) < 5.0


def check_straight_boundary_intersections(
    calls: list[DeedCall],
    coordinates: list[Point],
    *,
    closure_tolerance_ft: float = CLOSURE_TOLERANCE_FT,
) -> list[str]:
    """Detect crossings, overlaps, and nonadjacent touches between straight edges.

    Arc intersections are not evaluated: curve endpoint chords are not arc
    geometry. Incomplete traverses cannot reliably map calls to coordinates.
    The 1e-7 ft tolerance absorbs floating-point noise, not survey misclosure.
    """
    if len(coordinates) != len(calls) + 1:
        return []

    tolerance_ft = 1e-7

    def side(a: Point, b: Point, p: Point) -> int:
        cross = (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)
        tolerance = tolerance_ft * math.hypot(b.x - a.x, b.y - a.y)
        return 1 if cross > tolerance else -1 if cross < -tolerance else 0

    def on_segment(a: Point, b: Point, p: Point) -> bool:
        return (
            side(a, b, p) == 0
            and min(a.x, b.x) - tolerance_ft <= p.x <= max(a.x, b.x) + tolerance_ft
            and min(a.y, b.y) - tolerance_ft <= p.y <= max(a.y, b.y) + tolerance_ft
        )

    misclosure = math.hypot(
        coordinates[-1].x - coordinates[0].x,
        coordinates[-1].y - coordinates[0].y,
    )
    closed = misclosure < closure_tolerance_ft
    # Match topology.py: 2x misclosure covers corners down to 30 deg across the
    # full closure range and collapses to tolerance_ft on exact closure.
    closing_tol = 2.0 * misclosure + tolerance_ft if closed else 0.0
    pob = (coordinates[0].x, coordinates[0].y)
    end = (coordinates[-1].x, coordinates[-1].y)

    def in_closing_neighborhood(p: Point) -> bool:
        return _is_closing_junction_contact((p.x, p.y), pob, end, closing_tol)

    def has_invalid_closing_intersection(a: Point, b: Point, c: Point, d: Point) -> bool:
        if len(calls) <= 2:
            return True

        ab_len = math.hypot(b.x - a.x, b.y - a.y)
        cd_len = math.hypot(d.x - c.x, d.y - c.y)
        is_collinear = (ab_len > 0.0 and side(a, b, c) == 0 and side(a, b, d) == 0) or (
            cd_len > 0.0 and side(c, d, a) == 0 and side(c, d, b) == 0
        )
        if is_collinear:
            if ab_len >= cd_len:
                ux = (b.x - a.x) / ab_len
                uy = (b.y - a.y) / ab_len
            else:
                ux = (d.x - c.x) / cd_len
                uy = (d.y - c.y) / cd_len
            ta = (0.0, (b.x - a.x) * ux + (b.y - a.y) * uy)
            tc = ((c.x - a.x) * ux + (c.y - a.y) * uy, (d.x - a.x) * ux + (d.y - a.y) * uy)
            lo = max(min(ta), min(tc))
            hi = min(max(ta), max(tc))
            if lo > hi + tolerance_ft:
                return False
            if lo > hi:
                lo = hi = 0.5 * (lo + hi)
            p_lo = Point(x=a.x + lo * ux, y=a.y + lo * uy)
            p_hi = Point(x=a.x + hi * ux, y=a.y + hi * uy)
            return not (in_closing_neighborhood(p_lo) and in_closing_neighborhood(p_hi))

        proper_crossing = side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0
        if proper_crossing:
            dx1, dy1 = b.x - a.x, b.y - a.y
            dx2, dy2 = d.x - c.x, d.y - c.y
            denom = dx1 * dy2 - dy1 * dx2
            if denom == 0.0:
                return True
            t = ((c.x - a.x) * dy2 - (c.y - a.y) * dx2) / denom
            intersection = Point(x=a.x + t * dx1, y=a.y + t * dy1)
            return not in_closing_neighborhood(intersection)

        touch_points = [
            pt
            for cond, pt in (
                (on_segment(a, b, c), c),
                (on_segment(a, b, d), d),
                (on_segment(c, d, a), a),
                (on_segment(c, d, b), b),
            )
            if cond
        ]
        return any(not in_closing_neighborhood(pt) for pt in touch_points)

    warnings: list[str] = []
    for i, first in enumerate(calls):
        if is_curved_course(first):
            continue
        a, b = coordinates[i], coordinates[i + 1]
        for j in range(i + 1, len(calls)):
            second = calls[j]
            if is_curved_course(second):
                continue
            is_closing = closed and i == 0 and j == len(calls) - 1
            if j == i + 1 and not is_closing:
                continue
            c, d = coordinates[j], coordinates[j + 1]
            if is_closing:
                intersects = has_invalid_closing_intersection(a, b, c, d)
            else:
                proper_crossing = (
                    side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0
                )
                intersects = proper_crossing or any(
                    (
                        on_segment(a, b, c),
                        on_segment(a, b, d),
                        on_segment(c, d, a),
                        on_segment(c, d, b),
                    )
                )
            if intersects:
                warnings.append(
                    f"Courses {first.course}-{second.course}: straight boundary self-intersection "
                    "(crossing, overlap, or nonadjacent touch)"
                )
    return warnings


def check_parallelism(calls: list[DeedCall]) -> list[str]:
    """Check for parallel lines that should have matching bearings.

    Args:
        calls: List of DeedCall objects.

    Returns:
        List of warning messages for parallelism issues.
    """
    warnings: list[str] = []

    for i, call in enumerate(calls):
        if not call.along:
            continue

        if "continuing" in call.along.lower() or "same line" in call.along.lower():
            prev_az = exit_azimuth(calls[i - 1]) if i > 0 else None
            curr_az = entry_azimuth(call)
            if prev_az is not None and curr_az is not None:
                diff = abs(curr_az - prev_az) % 360.0
                diff = min(diff, 360.0 - diff)
                if not (diff < 1.0 or abs(diff - 180.0) < 1.0):
                    warnings.append(
                        f"Course {call.course}: 'continuing' line but bearing differs "
                        f"from previous ({diff:.1f}\u00b0 difference)"
                    )

    return warnings


def tangent_chord_issue(call: DeedCall) -> str | None:
    """Return why a curve's stated tangent, chord bearing and radius disagree, if they do.

    Applies when the call states a tangent azimuth (not non-tangent), a parseable
    chord bearing and a curve direction. The chord deflects from the tangent by
    half the delta toward the curve, so the deflection must be on the curve's side,
    the stated chord must equal 2R*sin(deflection), and a stated delta (or the one
    implied by arc / radius) must be twice the deflection.
    """
    if (
        is_spiral(call)
        or call.non_tangent
        or call.curve_dir not in ("left", "right")
        or call.bearing_azimuth_deg_from_north is None
        or call.chord_bearing is None
    ):
        return None
    chord_az = parse_chord(call)
    if chord_az is None:
        return None
    deflection = tangent_chord_deflection(
        call.bearing_azimuth_deg_from_north, chord_az, call.curve_dir
    )
    prefix = f"Course {call.course}: stated tangent, chord and radius are inconsistent"
    defl_error = bearing_difference_uncertainty_rad(call.bearing_azimuth_deg_from_north, chord_az)
    if deflection <= 0.0:
        return f"{prefix} (chord bearing is not on the {call.curve_dir} side of the tangent)"
    radius = call.radius_ft
    if radius is not None and radius > 0.0 and call.chord_length_ft is not None:
        expected_chord = 2.0 * radius * math.sin(math.radians(deflection))
        if abs(call.chord_length_ft - expected_chord) > deflection_chord_tolerance_ft(
            radius, deflection, defl_error
        ):
            return (
                f"{prefix} (chord: {call.chord_length_ft:.2f}, expected from tangent-to-chord "
                f"deflection {deflection:.6f}\u00b0 and radius: {expected_chord:.2f})"
            )
    delta, delta_error = stated_sweep_with_error(call)
    if delta is not None and abs(deflection - delta / 2.0) > tangent_chord_tolerance_deg(
        delta_error, defl_error
    ):
        return (
            f"{prefix} (delta {delta:.6f}\u00b0 is not twice the tangent-to-chord "
            f"deflection {deflection:.6f}\u00b0)"
        )
    return None


def radial_chord_issue(call: DeedCall) -> str | None:
    """Return why a non-tangent curve's radial and chord bearings disagree, if they do.

    Both fix the starting tangent (radial -/+ 90 and chord -/+ delta/2); they must
    agree within the rounding-aware angular tolerance.
    """
    radial_in = radial_tangent_in(call)
    sweep = curve_sweep(call)
    if radial_in is None or sweep is None or call.chord_bearing is None:
        return None
    chord_az = parse_chord(call)
    if chord_az is None:
        return None
    sign = 1.0 if call.curve_dir == "right" else -1.0
    chord_in = (chord_az - sign * sweep / 2.0) % 360.0
    diff = abs(radial_in - chord_in) % 360.0
    diff = min(diff, 360.0 - diff)
    _, delta_error = stated_sweep_with_error(call)
    err = bearing_difference_uncertainty_rad(radial_in, chord_in)
    if diff > tangent_chord_tolerance_deg(delta_error, err):
        return (
            f"Course {call.course}: stated radial and chord bearings are inconsistent "
            f"(tangent {radial_in:.4f}\u00b0 from radial, {chord_in:.4f}\u00b0 from chord "
            "and sweep)"
        )
    return None


def radial_tangent_issue(call: DeedCall) -> str | None:
    """Return why a tangent curve's stated tangent and radial bearings disagree, if they do."""
    if (
        is_spiral(call)
        or call.non_tangent
        or call.bearing_azimuth_deg_from_north is None
        or call.curve_dir not in ("left", "right")
    ):
        return None
    implied = radial_implied_tangent(call)
    if implied is None:
        return None
    stated = call.bearing_azimuth_deg_from_north
    diff = abs(implied - stated) % 360.0
    diff = min(diff, 360.0 - diff)
    _, delta_error = stated_sweep_with_error(call)
    err = bearing_difference_uncertainty_rad(implied, stated)
    if diff > tangent_chord_tolerance_deg(delta_error, err):
        return (
            f"Course {call.course}: stated tangent and radial bearings are inconsistent "
            f"(tangent {stated:.4f}\u00b0 stated, {implied:.4f}\u00b0 from radial)"
        )
    return None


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

    Args:
        calls: List of DeedCall objects.
        tangent_issues: Optional ``tangent_chord_issue`` results already computed
            by the caller, keyed by index into ``calls``; avoids recomputation.

    Returns:
        Tuple of (passed, warnings).
    """
    warnings: list[str] = []

    def _tangent_issue(index: int, call: DeedCall) -> str | None:
        if tangent_issues is not None and index in tangent_issues:
            return tangent_issues[index]
        return tangent_chord_issue(call)

    for index, call in enumerate(calls):
        # Circular formulas never pass or fail a spiral (verify_closure blocks it).
        if not call.is_curve() or is_spiral(call):
            continue

        if call.radius_ft is None:
            continue

        delta_deg, delta_error_rad = stated_sweep_with_error(call)

        # Delta derived from radius + arc when delta_deg is not explicit
        if call.delta_deg is None:
            if delta_deg is not None:
                # Arc cannot exceed full circle (2*pi*radius)
                if delta_deg > 360.0:
                    warnings.append(f"Course {call.course}: arc length exceeds full circle")
                    continue
            else:
                # No delta or arc: a radius and chord alone leave the arc ambiguous,
                # so only the chord's own feasibility (and any stated tangent) can be
                # checked.
                if not chord_is_feasible(call):
                    warnings.append(
                        f"Course {call.course}: chord length exceeds twice the radius "
                        f"(chord: {call.chord_length_ft:.2f}, radius: {call.radius_ft:.2f})"
                    )
                for issue in (_tangent_issue(index, call), radial_tangent_issue(call)):
                    if issue:
                        warnings.append(issue)
                continue

        assert delta_deg is not None
        delta_rad = math.radians(delta_deg)
        expected_arc = call.radius_ft * delta_rad

        if call.arc_length_ft is not None and call.delta_deg is not None:
            arc_diff = abs(call.arc_length_ft - expected_arc)
            if arc_diff > arc_length_tolerance_ft(call.radius_ft, delta_deg):
                warnings.append(
                    f"Course {call.course}: arc length inconsistency "
                    f"(given: {call.arc_length_ft:.2f}, expected: {expected_arc:.2f})"
                )

        expected_chord = 2 * call.radius_ft * math.sin(delta_rad / 2)

        if call.chord_length_ft is not None:
            chord_diff = abs(call.chord_length_ft - expected_chord)
            if chord_diff > chord_length_tolerance_ft(call.radius_ft, delta_deg, delta_error_rad):
                warnings.append(
                    f"Course {call.course}: chord length inconsistency "
                    f"(given: {call.chord_length_ft:.2f}, expected: {expected_chord:.2f})"
                )

        for issue in (
            _tangent_issue(index, call),
            radial_chord_issue(call),
            radial_tangent_issue(call),
        ):
            if issue:
                warnings.append(issue)

    return len(warnings) == 0, warnings


def check_bearing_reversals(calls: list[DeedCall]) -> list[str]:
    """Check for adjacent courses with bearings ~180 degrees apart.

    This pattern often indicates a quadrant transcription error in straight
    courses. Curve bearings may describe tangents or chords; comparing them
    directly does not establish a reversal, so pairs involving arcs are skipped.

    Args:
        calls: List of DeedCall objects.

    Returns:
        List of warning messages.
    """
    warnings: list[str] = []

    for i in range(len(calls) - 1):
        c1, c2 = calls[i], calls[i + 1]
        if is_curved_course(c1) or is_curved_course(c2):
            continue
        az1 = c1.bearing_azimuth_deg_from_north
        az2 = c2.bearing_azimuth_deg_from_north
        if az1 is None or az2 is None:
            continue

        course1, course2 = c1.course, c2.course

        diff = abs(az2 - az1) % 360.0
        diff = min(diff, 360.0 - diff)

        if abs(diff - 180.0) < 5.0:
            warnings.append(
                f"Courses {course1}-{course2}: possible bearing reversal "
                f"({diff:.1f}\u00b0 apart, near 180\u00b0)"
            )

    return warnings


def check_distance_reasonableness(calls: list[DeedCall]) -> list[str]:
    """Check for suspiciously short, long, or dominant distances.

    Flags:
    - Distances < 0.5 ft (suspiciously short)
    - Distances > 10x the median (unusually long)
    - Single course > 90% of total perimeter

    Args:
        calls: List of DeedCall objects.

    Returns:
        List of warning messages.
    """
    # A course whose distance is not determined has no length to compare.
    measured = [
        (c, length)
        for c in calls
        if (
            length := (
                c.arc_length_ft
                if c.is_curve() and c.arc_length_ft is not None and c.arc_length_ft > 0.0
                else c.distance_ft
            )
        )
        is not None
    ]
    if len(measured) < 2:
        return []

    warnings: list[str] = []
    distances = [dist for _, dist in measured]
    median_dist = statistics.median(distances)
    total_perimeter = sum(distances)

    for call, dist in measured:
        if dist < 0.5:
            warnings.append(f"Course {call.course}: suspiciously short distance ({dist:.2f} ft)")

        if median_dist > 0 and dist > 10 * median_dist:
            warnings.append(
                f"Course {call.course}: unusually long distance "
                f"({dist:.1f} ft, >10x median of {median_dist:.1f} ft)"
            )

        if total_perimeter > 0 and dist / total_perimeter > 0.90:
            warnings.append(
                f"Course {call.course}: dominates perimeter "
                f"({dist / total_perimeter * 100:.0f}% of {total_perimeter:.1f} ft, >90%)"
            )

    return warnings


def check_area_reasonableness(
    computed_area: float,
    stated_area: float,
    tolerance_pct: float = 5.0,
) -> list[str]:
    """Check if computed area is reasonably close to stated area.

    Args:
        computed_area: Computed area in square feet.
        stated_area: Stated area in square feet from the deed.
        tolerance_pct: Maximum acceptable percentage difference.

    Returns:
        List of warning messages.
    """
    if stated_area <= 0:
        return []

    diff_pct = abs(computed_area - stated_area) / stated_area * 100
    if diff_pct > tolerance_pct:
        return [
            f"Computed area differs from stated by {diff_pct:.1f}% "
            f"(computed: {computed_area:.1f} sq ft, stated: {stated_area:.1f} sq ft)"
        ]
    return []


def _has_curve_fields(call: DeedCall) -> bool:
    """True when the call states any curve measurement, even without a full curve."""
    return (
        any(
            value is not None
            for value in (
                call.curve_dir,
                call.radius_ft,
                call.delta_deg,
                call.arc_length_ft,
                call.chord_length_ft,
                call.chord_bearing,
                call.radial_bearing,
            )
        )
        or call.non_tangent
    )


def compare_double_entry(calls1: list[DeedCall], calls2: list[DeedCall]) -> list[str]:
    """Compare two entry sets for discrepancies (double-entry validation).

    Args:
        calls1: First set of calls.
        calls2: Second set of calls.

    Returns:
        List of discrepancy messages.
    """
    discrepancies: list[str] = []

    if len(calls1) != len(calls2):
        discrepancies.append(f"Different number of calls: {len(calls1)} vs {len(calls2)}")
        return discrepancies

    def compare_optional_float(
        course_num: int,
        label: str,
        value1: float | None,
        value2: float | None,
        tolerance: float = 0.01,
        decimals: int = 2,
    ) -> None:
        if value1 is None and value2 is None:
            return
        if value1 is None or value2 is None:
            discrepancies.append(f"Course {course_num}: {label} presence mismatch")
            return
        if abs(value1 - value2) > tolerance:
            discrepancies.append(
                f"Course {course_num}: {label} mismatch - {value1:.{decimals}f} vs {value2:.{decimals}f}"
            )

    for i, (c1, c2) in enumerate(zip(calls1, calls2, strict=False), start=1):
        if c1.bearing_quadrant != c2.bearing_quadrant:
            discrepancies.append(
                f"Course {i}: Bearing mismatch - '{c1.bearing_quadrant}' vs '{c2.bearing_quadrant}'"
            )

        az1 = c1.bearing_azimuth_deg_from_north
        az2 = c2.bearing_azimuth_deg_from_north
        if az1 is None or az2 is None:
            if az1 != az2:
                discrepancies.append(f"Course {i}: Azimuth presence mismatch")
        elif abs((az1 - az2 + 180.0) % 360.0 - 180.0) > 0.0001:
            discrepancies.append(f"Course {i}: Azimuth mismatch - {az1:.6f} vs {az2:.6f}")

        compare_optional_float(i, "Distance", c1.distance_ft, c2.distance_ft)

        if c1.is_exception != c2.is_exception:
            discrepancies.append(
                f"Course {i}: Exception flag mismatch - {c1.is_exception} vs {c2.is_exception}"
            )
        if c1.is_tie_in != c2.is_tie_in:
            discrepancies.append(
                f"Course {i}: Tie-in flag mismatch - {c1.is_tie_in} vs {c2.is_tie_in}"
            )
        if c1.is_meander != c2.is_meander:
            discrepancies.append(
                f"Course {i}: Meander flag mismatch - {c1.is_meander} vs {c2.is_meander}"
            )

        curve1 = c1.is_curve()
        curve2 = c2.is_curve()
        if curve1 != curve2:
            discrepancies.append(f"Course {i}: Curve geometry presence mismatch")

        if c1.curve_type != c2.curve_type:
            discrepancies.append(
                f"Course {i}: Curve type mismatch - '{c1.curve_type}' vs '{c2.curve_type}'"
            )

        # A curve-less call may still carry stray curve fields.
        if not (curve1 or curve2 or _has_curve_fields(c1) or _has_curve_fields(c2)):
            continue

        if c1.curve_dir != c2.curve_dir:
            discrepancies.append(f"Course {i}: Curve direction mismatch")

        compare_optional_float(i, "Radius", c1.radius_ft, c2.radius_ft)
        compare_optional_float(i, "Delta", c1.delta_deg, c2.delta_deg, tolerance=0.0001, decimals=4)
        compare_optional_float(i, "Arc length", c1.arc_length_ft, c2.arc_length_ft)
        compare_optional_float(i, "Chord length", c1.chord_length_ft, c2.chord_length_ft)

        if c1.chord_bearing != c2.chord_bearing:
            discrepancies.append(
                f"Course {i}: Chord bearing mismatch - '{c1.chord_bearing}' vs '{c2.chord_bearing}'"
            )
        if c1.non_tangent != c2.non_tangent:
            discrepancies.append(
                f"Course {i}: Non-tangent flag mismatch - {c1.non_tangent} vs {c2.non_tangent}"
            )
        if c1.radial_bearing != c2.radial_bearing:
            discrepancies.append(
                f"Course {i}: Radial bearing mismatch - '{c1.radial_bearing}' vs '{c2.radial_bearing}'"
            )

    return discrepancies
