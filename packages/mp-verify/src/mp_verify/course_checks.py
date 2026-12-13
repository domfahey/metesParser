"""Course-level geometric checks: interior angles, parallelism, reversals, distances, area."""

from __future__ import annotations

import re
import statistics

from mp_models import CheckResult, DeedCall, Point

from .tangents import (
    course_length_ft,
    entry_azimuth,
    exit_azimuth,
    has_determined_direction,
    is_curved_course,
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


_HYPHENATED_WORD_WRAP = re.compile(r"(?<=[^\W\d_])-[^\S\r\n]*[\r\n]+[^\S\r\n]*(?=[^\W\d_])")


def continuing_line_indices(calls: list[DeedCall]) -> list[int]:
    """Find continuing-line statements that have a preceding course to compare."""
    indices = []
    for i, call in enumerate(calls):
        if i == 0 or not call.along:
            continue
        text = " ".join(_HYPHENATED_WORD_WRAP.sub("", call.along.lower()).split())
        if "continuing" in text or "same line" in text:
            indices.append(i)
    return indices


def check_parallelism(calls: list[DeedCall]) -> list[str]:
    """Check for parallel lines that should have matching bearings.

    Args:
        calls: List of DeedCall objects.

    Returns:
        List of warning messages for parallelism issues.
    """
    warnings: list[str] = []

    for i in continuing_line_indices(calls):
        call = calls[i]
        prev_az = exit_azimuth(calls[i - 1])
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
    measured = [(c, length) for c in calls if (length := course_length_ft(c)) is not None]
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
