"""Traverse positioning shared by closure verification and its checks.

One source of truth for which courses a traverse actually positions: closure,
area, exception loops and check fallbacks all derive positioning from here.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from mp_bearing import (
    bearing_to_azimuth,
    calculate_chord_bearing,
    calculate_deltas,
    cardinal_conflicts_bearing,
    compute_curve_endpoint,
)
from mp_models import INDEFINITE_COURSE_NOTE, DeedCall, Point, split_notes

from .tangents import (
    chord_is_feasible,
    curve_sweep,
    has_determined_direction,
    is_curved_course,
    is_spiral,
    parse_chord,
    radial_tangent_in,
    stated_sweep,
    stated_tangent,
)

# Only a complete quadrant field is redundant numeric evidence. Recognize the
# alternate DMS spellings used by the text parser, then let mp-bearing check ranges.
_STRUCTURED_QUADRANT = re.compile(
    r"(?P<ns>North|South|[NS])\.?\s*+(?P<deg>\d++)"
    r"(?:\s*+(?:[°º]|d(?:eg(?:rees?)?)?\.?)\s*+,?\s*+"
    r"(?:(?P<minute>\d++)\s*+(?:['′’]|m(?:in(?:utes?)?)?\.?)\s*+,?\s*+)?"
    r'(?:(?P<second>\d++(?:\.\d++)?)\s*+(?:["″”]|s(?:ec(?:onds?)?)?\.?))?'
    r"|-(?P<dash_min>\d++)(?:-(?P<dash_sec>\d++(?:\.\d++)?))?)?"
    r"\s*+(?P<ew>East|West|[EW])",
    re.IGNORECASE,
)


def _advance(call: DeedCall, current: Point, chord_azimuth: float | None) -> Point | None:
    """Return the endpoint of ``call`` from ``current``, or None when it is unpositioned.

    ``chord_azimuth`` is the call's chord bearing, parsed once by the caller.
    """
    if is_curved_course(call) and call.chord_bearing is not None and chord_azimuth is None:
        # A stated but unreadable chord makes the course's geometry suspect: it is
        # never positioned by a tangent or radial bearing instead (plot agrees).
        return None

    if is_spiral(call):
        # Decided by curve type alone, even without radius or direction: a spiral's
        # shape is unknown, so only a stated chord bearing and length fix its endpoint
        # exactly. Otherwise it is unpositioned - never a circular arc, never run as
        # a straight line along its bearing and distance, and never tested against
        # the circular chord <= 2R bound.
        if call.chord_length_ft is None or call.chord_bearing is None:
            return None
        assert chord_azimuth is not None
        dx, dy = calculate_deltas(chord_azimuth, call.chord_length_ft)
        return Point(x=current.x + dx, y=current.y + dy)

    if call.is_chord_only_curve():
        # Radius + chord without delta/arc: the arc is ambiguous (minor or
        # major), but the stated chord fixes the endpoint displacement exactly.
        assert call.chord_length_ft is not None and call.radius_ft is not None
        if not chord_is_feasible(call):
            # No circle of this radius has such a chord; leave it unpositioned.
            return None
        assert chord_azimuth is not None
        dx, dy = calculate_deltas(chord_azimuth, call.chord_length_ft)
        return Point(x=current.x + dx, y=current.y + dy)

    tangent = stated_tangent(call)
    if tangent is None:
        # A curve without a stated tangent (none given, or a non-tangent curve whose
        # course bearing is not its tangent) is positioned by its chord bearing and
        # the deterministic chord 2R*sin(delta/2), else by a non-tangent curve's
        # stated radial bearing: exactly what plotting accepts.
        delta = curve_sweep(call)
        if delta is None or call.radius_ft is None:
            return None
        if chord_azimuth is not None:
            chord_length = 2 * call.radius_ft * math.sin(math.radians(delta) / 2)
            dx, dy = calculate_deltas(chord_azimuth, chord_length)
            return Point(x=current.x + dx, y=current.y + dy)
        if call.chord_bearing is not None:
            return None
        radial_in = radial_tangent_in(call)
        if radial_in is None or call.curve_dir is None:
            return None
        radial_end: Point = compute_curve_endpoint(
            current, radial_in, call.radius_ft, delta, call.curve_dir
        )
        return radial_end

    if call.is_curve() and call.radius_ft is not None and call.curve_dir is not None:
        stated = stated_sweep(call)
        if stated is not None and abs(stated) > 1e-9:
            # The same sweep rule as topology, tangents and area: invalid is unpositioned.
            delta_deg = curve_sweep(call)
            if delta_deg is None:
                return None
            if call.chord_bearing is not None:
                assert chord_azimuth is not None
                # A chord bearing already describes the endpoint vector.
                # Only tangent bearings need rotation by half the delta.
                chord_length = 2 * call.radius_ft * math.sin(math.radians(delta_deg) / 2)
                dx, dy = calculate_deltas(chord_azimuth, chord_length)
                return Point(x=current.x + dx, y=current.y + dy)
            endpoint: Point = compute_curve_endpoint(
                current,
                tangent,
                call.radius_ft,
                delta_deg,
                call.curve_dir,
            )
            return endpoint

    if call.distance_ft is None:
        # No determined length: the endpoint is unknown, never invented.
        return None
    dx, dy = calculate_deltas(tangent, call.distance_ft)
    return Point(x=current.x + dx, y=current.y + dy)


def _direction_conflict(call: DeedCall, chord_azimuth: float | None) -> bool:
    """Conflicting direction evidence derived from persisted fields only.

    A chord-only curve whose chord exceeds the diameter, or a cardinal-only direction
    word outside its sector around the chord azimuth. The direction of displacement
    can come from a stated chord or from a non-tangent curve's radial and sweep.
    """
    if call.is_chord_only_curve() and not is_spiral(call) and not chord_is_feasible(call):
        return True
    if call.bearing_azimuth_deg_from_north is not None:
        return False
    if call.chord_bearing is None and chord_azimuth is None:
        radial = radial_tangent_in(call)
        sweep = curve_sweep(call)
        if radial is not None and sweep is not None and sweep < 360 and call.curve_dir:
            chord_azimuth = calculate_chord_bearing(radial, sweep, call.curve_dir)
    return cardinal_conflicts_bearing(call.direction_text, chord_azimuth)


def structured_bearing_issue(call: DeedCall) -> str | None:
    """Report out-of-range or contradictory structured quadrant bearings.

    Compare only a complete structured quadrant with the stored numeric azimuth,
    allowing one arcsecond for rounding and comparing modulo a full turn.
    """
    quadrant = call.bearing_quadrant
    azimuth = call.bearing_azimuth_deg_from_north
    if quadrant is None:
        return None
    token = quadrant.strip().strip(" \t\r\n()[]{}.,;")
    match = _STRUCTURED_QUADRANT.fullmatch(token)
    if not match:
        return None
    minute = match["minute"] or match["dash_min"] or "0"
    second = match["second"] or match["dash_sec"] or "0"
    parsed = bearing_to_azimuth(f"{match['ns']} {match['deg']}°{minute}′{second}″ {match['ew']}")
    if parsed is None:
        return f"Course {call.course}: unparseable stated quadrant {quadrant!r}"
    if azimuth is None or abs(math.remainder(parsed - azimuth, 360)) <= 1 / 3600:
        return None
    return (
        f"Course {call.course}: stated quadrant {quadrant!r} disagrees with "
        f"numeric azimuth {azimuth:.6f}°"
    )


def _indefinite(call: DeedCall, direction_conflict: bool) -> bool:
    """The single indefinite rule for the stored flag, its CSV note, and conflicts."""
    return (
        call.is_indefinite
        or direction_conflict
        or INDEFINITE_COURSE_NOTE in split_notes(call.notes)
    )


def effective_indefinite(call: DeedCall) -> bool:
    """Indefinite as stated (parser flag) or by verification's own conflict rule.

    is_indefinite is not a CSV column, so every verification, plot, diagnostic,
    comparison and confidence decision uses this one rule. The stored flag is never
    changed.
    """
    return _indefinite(call, _direction_conflict(call, parse_chord(call)))


@dataclass(frozen=True)
class CourseAnalysis:
    """How verification treats one boundary call, decided in a single pass.

    Attributes:
        index: Position of the call in the boundary (course numbers may repeat).
        call: The stated call, never modified.
        bad_chord: A curve whose stated chord bearing cannot be parsed; never guessed.
        chord_only: A curve stated by radius and chord without delta or arc.
        feasible_chord: False when a chord-only chord exceeds the diameter.
        arc_undetermined: Positioned by a stated chord only (chord-only curve or
            spiral): the arc shape, area and perimeter are not determined.
        positioned: The traverse actually produced a vertex for this call.
        determined_direction: The direction is stated or fixed by curve elements.
        direction_conflict: A cardinal-only direction outside its sector around the
            chord azimuth, or a chord-only chord longer than the diameter.
    """

    index: int
    call: DeedCall
    bad_chord: bool
    chord_only: bool
    feasible_chord: bool
    arc_undetermined: bool
    positioned: bool
    determined_direction: bool
    direction_conflict: bool = False

    @property
    def indefinite(self) -> bool:
        """Indefinite as stated (parser flag) or by verification's own conflict check.

        is_indefinite is not a CSV column, so verification derives the conflict from
        the persisted fields and never relies on the flag alone.
        """
        return _indefinite(self.call, self.direction_conflict)

    @property
    def chord_positioned(self) -> bool:
        """A stated chord alone positions the course with no known tangent.

        A course whose direction evidence conflicts (cardinal word against the chord
        bearing, or a chord longer than the diameter) does not state a direction.
        """
        return (
            self.positioned
            and self.arc_undetermined
            and not self.determined_direction
            and not self.indefinite
        )


def _analyze(index: int, call: DeedCall, current: Point) -> tuple[Point | None, CourseAnalysis]:
    """Decide one call's chord, positioning and direction, and its endpoint from ``current``.

    An unparseable chord bearing is never guessed and never replaced by a tangent or
    radial bearing: that curve is unpositioned (blocked), exactly as plotting treats
    it. Whether a call is positioned depends on the call alone, never on where it
    starts. The stated call is never modified.
    """
    chord_azimuth = parse_chord(call)
    bad_chord = is_curved_course(call) and call.chord_bearing is not None and chord_azimuth is None
    # A spiral is never a chord-only circular curve (minor/major arc ambiguity).
    chord_only = call.is_chord_only_curve() and not is_spiral(call)
    endpoint = _advance(call, current, chord_azimuth)
    return endpoint, CourseAnalysis(
        index=index,
        call=call,
        bad_chord=bad_chord,
        chord_only=chord_only,
        feasible_chord=not (chord_only and not chord_is_feasible(call)),
        arc_undetermined=chord_only or (endpoint is not None and is_spiral(call)),
        positioned=endpoint is not None,
        determined_direction=has_determined_direction(call),
        direction_conflict=_direction_conflict(call, chord_azimuth),
    )


def analyze_course(call: DeedCall, index: int = 0) -> CourseAnalysis:
    """Analyze one call without a traverse: its positioning does not depend on its start."""
    return _analyze(index, call, Point(x=0, y=0))[1]


def analyze_courses(
    calls: list[DeedCall], start_point: Point | None = None
) -> tuple[list[Point], list[CourseAnalysis]]:
    """Traverse boundary calls as verification does and record each call's analysis."""
    current = start_point if start_point is not None else Point(x=0, y=0)
    points = [current]
    records: list[CourseAnalysis] = []
    for index, call in enumerate(calls):
        endpoint, record = _analyze(index, call, current)
        if endpoint is not None:
            current = endpoint
            points.append(current)
        records.append(record)
    return points, records


def traverse_positions(
    calls: list[DeedCall],
    start_point: Point | None = None,
) -> tuple[list[Point], list[bool]]:
    """Compute the traverse path and which calls it actually advanced through.

    Returns (vertices, positioned) where positioned[i] is True only when calls[i]
    produced a vertex. Callers derive unpositioned courses from this outcome.
    """
    points, records = analyze_courses(calls, start_point)
    return points, [record.positioned for record in records]


def chord_positioned_flags(calls: list[DeedCall]) -> list[bool]:
    """Per call: is it positioned by a stated chord alone? (``is_chord_positioned``)."""
    return [is_chord_positioned(call) for call in calls]


def is_chord_positioned(call: DeedCall) -> bool:
    """Return True when a stated chord alone positions a course with no known tangent.

    A chord-only circular curve or spiral whose chord bearing and length the traverse
    uses: its direction is stated (by the chord) although its tangent direction and
    arc are not determined. Decided by the traverse's own per-call rule, never
    predicted. An indefinite call (including a cardinal word that conflicts with the
    chord) does not state a direction.
    """
    return analyze_course(call).chord_positioned
