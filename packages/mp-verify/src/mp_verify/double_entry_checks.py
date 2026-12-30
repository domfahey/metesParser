"""Double-entry call comparison checks."""

from __future__ import annotations

from mp_bearing import bearing_to_azimuth, due_cardinal_to_azimuth, parse_quadrant_bearing
from mp_models import (
    AMBIGUOUS_DECIMAL_DEGREES_NOTE,
    DESCRIPTION_ROLES_NOTE,
    INVALID_STATED_AREA_NOTE_PREFIX,
    NON_BOUNDARY_NOTES,
    UNACCOUNTED_BEARING_NOTE_PREFIX,
    UNAPPLIED_EXCEPTION_NOTE_PREFIX,
    DeedCall,
    split_notes,
)

from .curve_checks import curve_evidence_notes
from .traverse import effective_indefinite, structured_bearing_issue


def _eligibility_notes(call: DeedCall) -> set[str]:
    """Evidence in notes that affects canonical geometry eligibility."""
    return {
        note
        for note in split_notes(call.notes)
        if note in (DESCRIPTION_ROLES_NOTE, *NON_BOUNDARY_NOTES)
        or note.startswith(
            (
                INVALID_STATED_AREA_NOTE_PREFIX,
                UNAPPLIED_EXCEPTION_NOTE_PREFIX,
            )
        )
    } | set(curve_evidence_notes(call))


def _ambiguous_bearing_wording(call: DeedCall) -> str | None:
    """The stated wording, without spacing or case, of a bearing left ambiguous."""
    if AMBIGUOUS_DECIMAL_DEGREES_NOTE not in split_notes(call.notes):
        return None
    return "".join((call.direction_text or "").split()).upper()


def _removed_bearing(call: DeedCall) -> str | float | None:
    """What a bearing removed by the evidence check said (ADR 0011), by value if readable."""
    if not any(n.startswith(UNACCOUNTED_BEARING_NOTE_PREFIX) for n in split_notes(call.notes)):
        return None
    wording = " ".join((call.direction_text or "").split())
    due = due_cardinal_to_azimuth(wording)
    parsed = parse_quadrant_bearing(wording)
    if due is not None or parsed is None:
        return due if due is not None else wording.upper()
    return bearing_to_azimuth(wording)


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


def _compare_optional_float(
    discrepancies: list[str],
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


def _compare_curve_fields(
    discrepancies: list[str], course_num: int, c1: DeedCall, c2: DeedCall
) -> None:
    if c1.curve_dir != c2.curve_dir:
        discrepancies.append(f"Course {course_num}: Curve direction mismatch")

    _compare_optional_float(discrepancies, course_num, "Radius", c1.radius_ft, c2.radius_ft)
    _compare_optional_float(
        discrepancies, course_num, "Delta", c1.delta_deg, c2.delta_deg, tolerance=0.0001, decimals=4
    )
    _compare_optional_float(
        discrepancies, course_num, "Arc length", c1.arc_length_ft, c2.arc_length_ft
    )
    _compare_optional_float(
        discrepancies, course_num, "Chord length", c1.chord_length_ft, c2.chord_length_ft
    )

    if c1.chord_bearing != c2.chord_bearing:
        discrepancies.append(
            f"Course {course_num}: Chord bearing mismatch - '{c1.chord_bearing}' vs '{c2.chord_bearing}'"
        )
    if c1.non_tangent != c2.non_tangent:
        discrepancies.append(
            f"Course {course_num}: Non-tangent flag mismatch - {c1.non_tangent} vs {c2.non_tangent}"
        )
    if c1.radial_bearing != c2.radial_bearing:
        discrepancies.append(
            f"Course {course_num}: Radial bearing mismatch - '{c1.radial_bearing}' vs '{c2.radial_bearing}'"
        )


def _compare_call_pair(
    discrepancies: list[str], course_num: int, c1: DeedCall, c2: DeedCall
) -> None:
    if c1.bearing_quadrant != c2.bearing_quadrant:
        discrepancies.append(
            f"Course {course_num}: Bearing mismatch - '{c1.bearing_quadrant}' vs '{c2.bearing_quadrant}'"
        )

    az1 = c1.bearing_azimuth_deg_from_north
    az2 = c2.bearing_azimuth_deg_from_north
    if az1 is None or az2 is None:
        if az1 != az2:
            discrepancies.append(f"Course {course_num}: Azimuth presence mismatch")
        else:
            wording1, wording2 = _ambiguous_bearing_wording(c1), _ambiguous_bearing_wording(c2)
            if wording1 and wording2 and wording1 != wording2:
                discrepancies.append(
                    f"Course {course_num}: Ambiguous bearing mismatch - "
                    f"'{c1.direction_text}' vs '{c2.direction_text}'"
                )
            removed1, removed2 = _removed_bearing(c1), _removed_bearing(c2)
            if removed1 is not None and removed2 is not None and removed1 != removed2:
                discrepancies.append(
                    f"Course {course_num}: Removed bearing mismatch - "
                    f"'{c1.direction_text}' vs '{c2.direction_text}'"
                )
    elif abs((az1 - az2 + 180.0) % 360.0 - 180.0) > 0.0001:
        discrepancies.append(f"Course {course_num}: Azimuth mismatch - {az1:.6f} vs {az2:.6f}")

    _compare_optional_float(discrepancies, course_num, "Distance", c1.distance_ft, c2.distance_ft)

    if c1.is_exception != c2.is_exception:
        discrepancies.append(
            f"Course {course_num}: Exception flag mismatch - {c1.is_exception} vs {c2.is_exception}"
        )
    if c1.is_tie_in != c2.is_tie_in:
        discrepancies.append(
            f"Course {course_num}: Tie-in flag mismatch - {c1.is_tie_in} vs {c2.is_tie_in}"
        )
    if c1.is_meander != c2.is_meander:
        discrepancies.append(
            f"Course {course_num}: Meander flag mismatch - {c1.is_meander} vs {c2.is_meander}"
        )
    if effective_indefinite(c1) != effective_indefinite(c2):
        discrepancies.append(f"Course {course_num}: Indefinite direction mismatch")
    if bool(structured_bearing_issue(c1)) != bool(structured_bearing_issue(c2)):
        discrepancies.append(f"Course {course_num}: Structured bearing agreement mismatch")
    notes1 = _eligibility_notes(c1)
    notes2 = _eligibility_notes(c2)
    if notes1 != notes2:
        discrepancies.append(
            f"Course {course_num}: Verification evidence mismatch - "
            f"{sorted(notes1 - notes2)} vs {sorted(notes2 - notes1)}"
        )

    curve1 = c1.is_curve()
    curve2 = c2.is_curve()
    if curve1 != curve2:
        discrepancies.append(f"Course {course_num}: Curve geometry presence mismatch")

    if c1.curve_type != c2.curve_type:
        discrepancies.append(
            f"Course {course_num}: Curve type mismatch - '{c1.curve_type}' vs '{c2.curve_type}'"
        )

    # A curve-less call may still carry stray curve fields.
    if curve1 or curve2 or _has_curve_fields(c1) or _has_curve_fields(c2):
        _compare_curve_fields(discrepancies, course_num, c1, c2)


def compare_double_entry(calls1: list[DeedCall], calls2: list[DeedCall]) -> list[str]:
    """Compare two entry sets for discrepancies (double-entry validation).

    Args:
        calls1: First set of calls.
        calls2: Second set of calls.

    Returns:
        List of discrepancy messages.
    """
    if len(calls1) != len(calls2):
        return [f"Different number of calls: {len(calls1)} vs {len(calls2)}"]

    discrepancies: list[str] = []
    for i, (c1, c2) in enumerate(zip(calls1, calls2, strict=False), start=1):
        _compare_call_pair(discrepancies, i, c1, c2)
    return discrepancies
