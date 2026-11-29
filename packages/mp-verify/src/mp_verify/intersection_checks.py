"""Straight-boundary and curved-boundary self-intersection checks."""

from __future__ import annotations

import math

from mp_models import DeedCall, Point

from .tangents import is_curved_course
from .topology import (
    CLOSURE_TOLERANCE_FT,
    _is_closing_junction_contact,
    check_curved_boundary_intersections,
)

_STRAIGHT_INTERSECTION_TOLERANCE_FT = 1e-7


def _side(a: Point, b: Point, p: Point, tolerance_ft: float) -> int:
    cross = (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)
    tolerance = tolerance_ft * math.hypot(b.x - a.x, b.y - a.y)
    return 1 if cross > tolerance else -1 if cross < -tolerance else 0


def _on_segment(a: Point, b: Point, p: Point, tolerance_ft: float) -> bool:
    return (
        _side(a, b, p, tolerance_ft) == 0
        and min(a.x, b.x) - tolerance_ft <= p.x <= max(a.x, b.x) + tolerance_ft
        and min(a.y, b.y) - tolerance_ft <= p.y <= max(a.y, b.y) + tolerance_ft
    )


def _segments_intersect(a: Point, b: Point, c: Point, d: Point, tolerance_ft: float) -> bool:
    proper_crossing = (
        _side(a, b, c, tolerance_ft) * _side(a, b, d, tolerance_ft) < 0
        and _side(c, d, a, tolerance_ft) * _side(c, d, b, tolerance_ft) < 0
    )
    return proper_crossing or any(
        (
            _on_segment(a, b, c, tolerance_ft),
            _on_segment(a, b, d, tolerance_ft),
            _on_segment(c, d, a, tolerance_ft),
            _on_segment(c, d, b, tolerance_ft),
        )
    )


def _are_collinear(
    a: Point, b: Point, c: Point, d: Point, tolerance_ft: float
) -> tuple[bool, float, float]:
    ab_len = math.hypot(b.x - a.x, b.y - a.y)
    cd_len = math.hypot(d.x - c.x, d.y - c.y)
    collinear = (
        ab_len > 0.0 and _side(a, b, c, tolerance_ft) == 0 and _side(a, b, d, tolerance_ft) == 0
    ) or (cd_len > 0.0 and _side(c, d, a, tolerance_ft) == 0 and _side(c, d, b, tolerance_ft) == 0)
    return collinear, ab_len, cd_len


def _collinear_overlap_endpoints(
    a: Point,
    b: Point,
    c: Point,
    d: Point,
    ab_len: float,
    cd_len: float,
    tolerance_ft: float,
) -> tuple[Point, Point] | None:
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
        return None
    if lo > hi:
        lo = hi = 0.5 * (lo + hi)
    return Point(x=a.x + lo * ux, y=a.y + lo * uy), Point(x=a.x + hi * ux, y=a.y + hi * uy)


def _has_open_two_course_backtrack(
    a: Point,
    b: Point,
    c: Point,
    d: Point,
    *,
    junction: Point,
    tolerance_ft: float,
) -> bool:
    """Detect collinear backtracking on an open two-course straight traverse."""
    is_collinear, ab_len, cd_len = _are_collinear(a, b, c, d, tolerance_ft)
    if not is_collinear or ab_len <= tolerance_ft or cd_len <= tolerance_ft:
        return False
    overlap = _collinear_overlap_endpoints(a, b, c, d, ab_len, cd_len, tolerance_ft)
    if overlap is None:
        return False
    p_lo, p_hi = overlap
    return any(
        math.hypot(pt.x - junction.x, pt.y - junction.y) > tolerance_ft for pt in (p_lo, p_hi)
    )


def _has_invalid_closing_intersection(
    a: Point,
    b: Point,
    c: Point,
    d: Point,
    *,
    num_calls: int,
    pob: tuple[float, float],
    end: tuple[float, float],
    closing_tol: float,
    tolerance_ft: float,
) -> bool:
    """Validate contact between the first and last straight segments at closure."""
    if num_calls <= 2:
        return True

    def in_closing_neighborhood(p: Point) -> bool:
        return _is_closing_junction_contact((p.x, p.y), pob, end, closing_tol)

    is_collinear, ab_len, cd_len = _are_collinear(a, b, c, d, tolerance_ft)
    if is_collinear:
        overlap = _collinear_overlap_endpoints(a, b, c, d, ab_len, cd_len, tolerance_ft)
        if overlap is None:
            return False
        p_lo, p_hi = overlap
        return not (in_closing_neighborhood(p_lo) and in_closing_neighborhood(p_hi))

    proper_crossing = (
        _side(a, b, c, tolerance_ft) * _side(a, b, d, tolerance_ft) < 0
        and _side(c, d, a, tolerance_ft) * _side(c, d, b, tolerance_ft) < 0
    )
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
            (_on_segment(a, b, c, tolerance_ft), c),
            (_on_segment(a, b, d, tolerance_ft), d),
            (_on_segment(c, d, a, tolerance_ft), a),
            (_on_segment(c, d, b, tolerance_ft), b),
        )
        if cond
    ]
    return any(not in_closing_neighborhood(pt) for pt in touch_points)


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

    tolerance_ft = _STRAIGHT_INTERSECTION_TOLERANCE_FT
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
            is_open_two_course = not closed and len(calls) == 2 and i == 0 and j == 1
            if j == i + 1 and not is_closing and not is_open_two_course:
                continue
            c, d = coordinates[j], coordinates[j + 1]
            if is_closing:
                intersects = _has_invalid_closing_intersection(
                    a,
                    b,
                    c,
                    d,
                    num_calls=len(calls),
                    pob=pob,
                    end=end,
                    closing_tol=closing_tol,
                    tolerance_ft=tolerance_ft,
                )
            elif is_open_two_course:
                intersects = _has_open_two_course_backtrack(
                    a,
                    b,
                    c,
                    d,
                    junction=coordinates[1],
                    tolerance_ft=tolerance_ft,
                )
            else:
                intersects = _segments_intersect(a, b, c, d, tolerance_ft)
            if intersects:
                warnings.append(
                    f"Courses {first.course}-{second.course}: straight boundary self-intersection "
                    "(crossing, overlap, or nonadjacent touch)"
                )
    return warnings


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
