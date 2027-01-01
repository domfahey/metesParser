"""Place the one curve whose bearing the deed does not state by the gap it must close.

With every other course positioned, the curve's chord is the line from where they
end back to where they start. That gap always gives a direction, so its length alone
is weak evidence: an error square to the chord hides in the calculated bearing. The
curve is therefore placed only when both of its ends also meet the neighbouring
courses squarely or smoothly (ADR 0014).

The calculated bearing lives on a copy of the call used inside verification. It is
reported as calculated and never stored on, or exported with, the deed's course.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from mp_bearing import cardinal_conflicts_bearing
from mp_models import CheckResult, DeedCall, split_notes

from .tangents import curve_sweep, entry_azimuth, exit_azimuth, is_curved_course, is_spiral
from .topology import CLOSURE_TOLERANCE_FT
from .traverse import CourseAnalysis, analyze_courses

CLOSING_CURVE_CHECK = "curve_placed_by_closure"
# How far a curve's end may be from square or smooth with the course it meets.
END_TOLERANCE_DEG = 0.01

_NO_BEARING = "incomplete bearing"
_COMPASS_WORD_ONLY = "incomplete bearing - cardinal only"


@dataclass(frozen=True)
class ClosingCurve:
    """A curve whose chord matches the gap the other courses leave."""

    index: int
    placed: DeedCall
    chord_azimuth: float
    gap_ft: float
    chord_ft: float
    ends_fit: bool

    def check(self) -> CheckResult:
        """Record that verification used a calculated bearing."""
        return CheckResult(
            name=CLOSING_CURVE_CHECK,
            status="passed",
            reason="gap_and_both_ends_agree",
            detail=(
                f"{self._finding()}; both ends of the curve meet the adjoining courses "
                "squarely or smoothly. The bearing was used only for verification"
            ),
            inputs={
                "course": self.placed.course,
                "calculated_chord_azimuth_deg": self.chord_azimuth,
                "gap_ft": self.gap_ft,
                "chord_ft": self.chord_ft,
                "end_tolerance_deg": END_TOLERANCE_DEG,
            },
        )

    def suggestion(self) -> str:
        """Describe the calculated bearing for a reviewer when it was not accepted."""
        return (
            f"{self._finding()}; not used, because the ends of the curve do not both meet "
            "the adjoining courses squarely or smoothly - check it against the source"
        )

    def drawing_note(self) -> str:
        """Say, for plots and dashboards, that the drawn curve's bearing is calculated."""
        return (
            f"drawn with a calculated chord bearing {quadrant_text(self.chord_azimuth)} "
            "(not stated in the deed), from the gap left by the other courses"
        )

    def _finding(self) -> str:
        return (
            f"Course {self.placed.course}: calculated chord bearing "
            f"{quadrant_text(self.chord_azimuth)} (not stated in the deed) from the "
            f"{self.gap_ft:.3f} ft gap left by the other courses, against a chord of "
            f"{self.chord_ft:.3f} ft from the curve's radius and sweep"
        )


def find_closing_curve(records: list[CourseAnalysis]) -> ClosingCurve | None:
    """Return the sole unplaced curve when the gap left by the other courses is its chord.

    ``records`` analyze the boundary courses in order, with none known to be missing. The
    gap is held to ``CLOSURE_TOLERANCE_FT`` whatever tolerance the caller chose.
    """
    unplaced = [record.index for record in records if not record.positioned]
    if len(unplaced) != 1 or len(records) < 3:
        return None
    index = unplaced[0]
    calls = [record.call for record in records]
    curve = calls[index]
    sweep = curve_sweep(curve)
    if sweep is None or sweep >= 180.0 or not _only_lacks_a_bearing(curve):
        return None
    assert curve.radius_ft is not None
    others = calls[index + 1 :] + calls[:index]
    end = analyze_courses(others)[0][-1]
    gap = math.hypot(end.x, end.y)
    chord = 2.0 * curve.radius_ft * math.sin(math.radians(sweep) / 2.0)
    if not abs(gap - chord) < CLOSURE_TOLERANCE_FT:
        return None
    azimuth = math.degrees(math.atan2(-end.x, -end.y)) % 360.0
    if cardinal_conflicts_bearing(curve.direction_text, azimuth):
        return None
    placed = curve.model_copy(
        update={"chord_bearing": quadrant_text(azimuth, 9), "is_indefinite": False}
    )
    return ClosingCurve(
        index=index,
        placed=placed,
        chord_azimuth=azimuth,
        gap_ft=gap,
        chord_ft=chord,
        ends_fit=_meets(others[-1], placed) and _meets(placed, others[0]),
    )


def place_closing_curve(calls: list[DeedCall]) -> ClosingCurve | None:
    """Return the curve verification would place by closure among these boundary courses.

    For display: plots and dashboards draw exactly the curve verification accepts. Courses
    too long to compute place nothing, so a plot still reports them as unresolved.
    """
    try:
        closing = find_closing_curve(analyze_courses(calls)[1])
    except (ValueError, OverflowError):
        return None
    return closing if closing is not None and closing.ends_fit else None


def _only_lacks_a_bearing(curve: DeedCall) -> bool:
    """Return True when the sole thing wrong with a circular curve is its missing bearing.

    The parser's note is required: it says the deed was read and gave no bearing. Any
    other note, or any direction stated in another form, leaves the curve for review.
    """
    notes = split_notes(curve.notes)
    return (
        is_curved_course(curve)
        and not is_spiral(curve)
        and not curve.non_tangent
        and not curve.is_meander
        and curve.bearing_azimuth_deg_from_north is None
        and curve.bearing_quadrant is None
        and curve.chord_bearing is None
        and curve.radial_bearing is None
        and len(notes) == 1
        and (
            notes[0] == _COMPASS_WORD_ONLY or (notes[0] == _NO_BEARING and not curve.is_indefinite)
        )
    )


def _meets(first: DeedCall, second: DeedCall) -> bool:
    """Return True when two courses meet smoothly, or squarely where one is straight."""
    out, into = exit_azimuth(first), entry_azimuth(second)
    if out is None or into is None:
        return False
    turn = abs(math.remainder(into - out, 360.0))
    square = not (is_curved_course(first) and is_curved_course(second))
    return turn <= END_TOLERANCE_DEG or (square and abs(turn - 90.0) <= END_TOLERANCE_DEG)


def quadrant_text(azimuth: float, decimals: int = 0) -> str:
    """Write an azimuth as a quadrant bearing with ``decimals`` places of seconds."""
    north = azimuth <= 90.0 or azimuth > 270.0
    angle = abs(math.remainder(azimuth, 180.0))
    scale = 10**decimals
    total = round(angle * 3600 * scale)
    degrees, rest = divmod(total, 3600 * scale)
    minutes, seconds = divmod(rest, 60 * scale)
    width = 3 + decimals if decimals else 2
    text = f"{seconds / scale:0{width}.{decimals}f}"
    return f"{'N' if north else 'S'} {degrees:02d}°{minutes:02d}'{text}\" {'E' if azimuth <= 180.0 else 'W'}"
