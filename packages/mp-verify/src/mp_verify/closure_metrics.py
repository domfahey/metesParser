"""Traverse geometry metrics: area, perimeter, exception loops, and misclosure."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise

from mp_models import DeedCall, Point

from .checks import check_boundary_intersections, check_curve_consistency
from .tangents import (
    course_length_ft,
    determined_arc_sweep,
    has_determined_direction,
    is_circular_curve,
)
from .topology import CLOSURE_TOLERANCE_FT
from .traverse import CourseAnalysis, traverse_positions


@dataclass(frozen=True)
class _TraverseMetrics:
    misclosure_x: float
    misclosure_y: float
    misclosure: float
    misclosure_available: bool
    area_available: bool
    area_sq_ft: float
    area_acres: float
    perimeter_available: bool
    perimeter: float
    closure_passed: bool
    warnings: list[str]


def circular_segment_area(radius: float, theta: float) -> float:
    """Unsigned segment area for a positive sweep in radians."""
    if theta < 0.01:
        # Expand theta - sin(theta) before subtraction loses the cubic term.
        square = theta * theta
        length = radius * theta
        return length * (length * theta) / 12 * (1 - square / 20 + square * square / 840)
    return radius**2 * (theta - math.sin(theta)) / 2.0


def calculate_area(points: list[Point], *, calls: list[DeedCall] | None = None) -> float:
    """Calculate polygon area, including circular segments when calls are supplied.

    Args:
        points: List of Point objects forming a polygon.
        calls: Optional traverse calls for signed circular-segment corrections.

    Returns:
        Area in square feet.

    Raises:
        ValueError: If fewer than 3 points provided without a curved boundary.
    """
    if len(points) < 2:
        raise ValueError(f"Cannot calculate area with {len(points)} points (need at least 3)")

    # Translate before multiplying to avoid cancellation at large grid coordinates.
    origin = points[0]
    area = (
        math.fsum(
            (a.x - origin.x) * (b.y - origin.y) - (b.x - origin.x) * (a.y - origin.y)
            for a, b in pairwise(points)
        )
        / 2.0
    )
    curved_area = 0.0
    for call in calls or []:
        # Only an arc whose start is fixed (stated tangent, chord and sweep, or a
        # non-tangent curve's radial bearing) contributes a segment.
        delta = determined_arc_sweep(call)
        if delta is None:
            continue
        assert call.radius_ft is not None
        theta = math.radians(delta)
        segment = circular_segment_area(call.radius_ft, theta)
        # Shoelace uses positive counterclockwise area; left arcs add area.
        curved_area += segment if call.curve_dir == "left" else -segment
    if len(points) < 3 and curved_area == 0.0:
        raise ValueError(f"Cannot calculate area with {len(points)} points (need at least 3)")
    return abs(area + curved_area)


def calculate_perimeter(calls: list[DeedCall]) -> float:
    """Calculate total perimeter from calls.

    Args:
        calls: List of DeedCall objects.

    Returns:
        Perimeter in feet.
    """
    perimeter = 0.0
    for call in calls:
        length = course_length_ft(call)
        if length is None:
            raise ValueError(f"Course {call.course}: distance not determined")
        perimeter += length
    return perimeter


def _calculate_exception_area(
    calls: list[DeedCall],
    *,
    closure_tolerance_ft: float = CLOSURE_TOLERANCE_FT,
) -> float:
    """Sum independently closed exception loops without mixing their winding.

    The flat call API has no tract identifiers. A return to the local origin
    ends one loop; an incomplete final loop cannot supply a net parcel area.
    """
    areas: list[float] = []
    pending: list[DeedCall] = []
    points = [Point(x=0, y=0)]
    for call in calls:
        if call.is_tie_in:
            continue
        # Exception loops are positioned exactly like main traverses: a tangent-less
        # curve fixed by chord bearing and sweep is determined, not incomplete.
        if not has_determined_direction(call):
            raise ValueError(
                f"Exception course {call.course} has an incomplete bearing; net area unavailable"
            )
        if call.is_chord_only_curve() or not is_circular_curve(call):
            raise ValueError(
                f"Exception course {call.course}: curve delta/arc not stated; net area unavailable"
            )
        vertices, positioned = traverse_positions([call], start_point=points[-1])
        if not all(positioned):
            raise ValueError(
                f"Exception course {call.course} cannot be positioned; net area unavailable"
            )
        points.extend(vertices[1:])
        pending.append(call)
        misclosure = math.hypot(points[-1].x, points[-1].y)
        if misclosure < closure_tolerance_ft and (
            len(pending) >= 3 or any(c.is_curve() for c in pending)
        ):
            intersections = check_boundary_intersections(
                pending, points, closure_tolerance_ft=closure_tolerance_ft
            )
            if intersections:
                raise ValueError(
                    f"Exception tract topology failed; net area unavailable: {intersections[0]}"
                )
            curves_passed, _ = check_curve_consistency(pending)
            if not curves_passed:
                raise ValueError(
                    f"Exception tract ending at course {call.course} has inconsistent curves; net area unavailable"
                )
            areas.append(calculate_area(points, calls=pending))
            pending = []
            points = [Point(x=0, y=0)]
    if pending:
        misclosure = math.hypot(points[-1].x, points[-1].y)
        raise ValueError(
            f"Exception tract ending at course {pending[-1].course} does not close "
            f"({misclosure:.4f} ft misclosure); net area unavailable"
        )
    return math.fsum(areas)


def _compute_misclosure(
    points: list[Point], *, has_unpositioned: bool, has_skipped: bool
) -> tuple[float, float, float, bool]:
    """Compute traverse misclosure components and availability."""
    misclosure_available = not has_unpositioned and not has_skipped
    if not misclosure_available:
        # A broken chain gives no absolute positions: report no misclosure, not a wrong one.
        return 0.0, 0.0, 0.0, False
    misclosure_x = points[-1].x - points[0].x
    misclosure_y = points[-1].y - points[0].y
    misclosure = math.sqrt(misclosure_x**2 + misclosure_y**2)
    return misclosure_x, misclosure_y, misclosure, True


def _compute_net_area(
    points: list[Point],
    main_calls: list[DeedCall],
    exception_calls: list[DeedCall],
    *,
    area_available: bool,
    tolerance: float,
) -> tuple[bool, float, float, list[str]]:
    """Compute main minus exception area in sq ft and acres, plus any area warnings."""
    if not area_available:
        return False, 0.0, 0.0, []

    warnings: list[str] = []
    try:
        main_area_sq_ft = calculate_area(points, calls=main_calls)

        exception_area_sq_ft = 0.0
        exception_area_available = True
        if exception_calls:
            warnings.append(
                f"Found {len(exception_calls)} exception calls - "
                "calculating exception area to subtract"
            )
            try:
                exception_area_sq_ft = _calculate_exception_area(
                    exception_calls, closure_tolerance_ft=tolerance
                )
            except ValueError as e:
                warnings.append(f"Cannot calculate exception area: {e}")
                exception_area_available = False
                area_available = False

        if exception_area_available:
            if exception_area_sq_ft > main_area_sq_ft:
                warnings.append(
                    f"Exception area ({exception_area_sq_ft:.1f} sq ft) exceeds main parcel area "
                    f"({main_area_sq_ft:.1f} sq ft); net area clamped to 0.0 sq ft"
                )
                area_available = False
                area_sq_ft = 0.0
            else:
                area_sq_ft = main_area_sq_ft - exception_area_sq_ft
        else:
            area_sq_ft = 0.0
        area_acres = area_sq_ft / 43560.0
        return area_available, area_sq_ft, area_acres, warnings
    except ValueError as e:
        warnings.append(f"Cannot calculate area: {e}")
        return False, 0.0, 0.0, warnings


def _compute_traverse_metrics(
    points: list[Point],
    records: list[CourseAnalysis],
    main_calls: list[DeedCall],
    exception_calls: list[DeedCall],
    *,
    has_chord_only: bool,
    has_arc_undetermined: bool,
    has_unpositioned: bool,
    has_computable_traverse: bool,
    has_skipped: bool,
    tolerance: float,
) -> _TraverseMetrics:
    """Compute misclosure, net area, perimeter, closure pass status, and metric warnings."""
    misclosure_x, misclosure_y, misclosure, misclosure_available = _compute_misclosure(
        points, has_unpositioned=has_unpositioned, has_skipped=has_skipped
    )
    area_available = (
        bool(records)
        and all(record.determined_direction for record in records)
        and not has_chord_only
        and not has_arc_undetermined
        and not has_unpositioned
        and not has_skipped
    )
    area_available, area_sq_ft, area_acres, warnings = _compute_net_area(
        points,
        main_calls,
        exception_calls,
        area_available=area_available,
        tolerance=tolerance,
    )
    perimeter_available = (
        not has_chord_only and not has_arc_undetermined and not has_unpositioned and not has_skipped
    )
    perimeter = calculate_perimeter(main_calls) if perimeter_available else 0.0
    closure_passed = has_computable_traverse and misclosure < tolerance and misclosure_available
    if closure_passed and tolerance > CLOSURE_TOLERANCE_FT and misclosure >= CLOSURE_TOLERANCE_FT:
        warnings.append(
            f"Closure passes with relaxed tolerance "
            f"({misclosure:.4f} ft misclosure vs {tolerance:.4f} ft threshold)"
        )
    return _TraverseMetrics(
        misclosure_x=misclosure_x,
        misclosure_y=misclosure_y,
        misclosure=misclosure,
        misclosure_available=misclosure_available,
        area_available=area_available,
        area_sq_ft=area_sq_ft,
        area_acres=area_acres,
        perimeter_available=perimeter_available,
        perimeter=perimeter,
        closure_passed=closure_passed,
        warnings=warnings,
    )
