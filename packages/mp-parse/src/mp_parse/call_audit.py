"""Per-call audit trail generation, note assembly, and compact logging helpers."""

from __future__ import annotations

import hashlib
import re

from mp_bearing import (
    bearing_to_azimuth,
    cardinal_conflicts_bearing,
    due_cardinal_to_azimuth,
    parse_quadrant_bearing,
)
from mp_models import (
    PASSING_CALL_NOTE_PREFIX,
    RECORD_CALL_NOTE_PREFIX,
    UNREAD_CHORD_BEARING_NOTE_PREFIX,
    UNREAD_TANGENT_BEARING_NOTE_PREFIX,
    Decision,
    DeedCall,
    Transformation,
)
from pydantic import ValidationError

from .curve_extract import (
    ARC_COMPUTED_NOTE,
    ARC_COMPUTED_RULE,
    LENGTH_NOT_DETERMINED_NOTE,
    LENGTH_NOT_DETERMINED_RULE,
    TANGENT_NOT_STATED_NOTE,
    _course_distance_text,
    _CurvePositioning,
)
from .dms_forms import (
    _CARDINAL_ONLY_PATTERN,
    AMBIGUOUS_DECIMAL_DEGREES_NOTE,
    _is_ambiguous_decimal_bearing,
    _unread_bearing,
)
from .metadata import CourseClause, extract_distance
from .monuments import MONUMENT_PATTERNS
from .normalizer import expand_abbreviations
from .record_calls import (
    _noted_record_calls,
    _parenthetical_notes,
    _RecordScan,
    _scan_record_calls,
)


def _call_preview(call_text: str, max_len: int = 120) -> str:
    """Return a compact single-line preview suitable for warning logs."""
    compact = " ".join(call_text.split())
    if len(compact) <= max_len:
        return compact
    return f"{compact[: max_len - 3]}..."


def _call_hash(call_text: str) -> str:
    """Stable short hash for correlating call text without logging full content."""
    return hashlib.sha256(call_text.encode("utf-8")).hexdigest()[:12]


def _clean_validation_error(exc: ValidationError) -> ValueError:
    """Return a ValueError carrying only the validator messages of a pydantic error."""
    messages = [str(err.get("msg", "")).removeprefix("Value error, ") for err in exc.errors()]
    clean = ValueError("; ".join(m for m in messages if m) or "invalid course")
    clean.__cause__ = exc
    return clean


def _tangent_not_stated(call: DeedCall) -> bool:
    """Return True for a curve fixed by chord and delta whose tangent is not stated."""
    return (
        call.bearing_azimuth_deg_from_north is None
        and call.notes is not None
        and TANGENT_NOT_STATED_NOTE in call.notes
    )


def _distance_audit_source(call_text: str, call: DeedCall) -> tuple[str, str | None]:
    """Return the audited input and rule for the stored course distance."""
    if call.distance_ft is None:
        return (
            f"radius {call.radius_ft} feet, delta {call.delta_deg} deg (spiral)",
            LENGTH_NOT_DETERMINED_RULE,
        )
    if (
        call.notes
        and ARC_COMPUTED_NOTE in call.notes
        and call.radius_ft
        and call.delta_deg is not None
    ):
        return (
            f"radius {call.radius_ft} feet, delta {call.delta_deg} deg",
            ARC_COMPUTED_RULE,
        )
    if call.is_chord_only_curve():
        return (
            f"{call.chord_length_ft} feet",
            "chord-only curve: distance is the stated chord length",
        )
    if call.arc_length_ft is not None and call.arc_length_ft == call.distance_ft:
        return f"{call.arc_length_ft} feet", None
    reading = _scan_record_calls(call_text).reading
    course_text = _course_distance_text(reading, is_curve=call.is_curve())
    distance, unit = extract_distance(course_text)
    if distance == 0:
        return call_text.strip(), None
    return f"{distance} {unit}", None


def _audit_single_call(
    call_text: str,
    call: DeedCall,
    raw_direction: str,
) -> tuple[list[Transformation], list[Decision], list[str]]:
    """Build audit data for a successfully parsed call.

    This is a pure function that inspects the parsed call and original text
    to construct transformation, decision, and flag lists for the audit trail.

    Args:
        call_text: Original text of the call
        call: The successfully parsed DeedCall
        raw_direction: The normalized course direction the call was parsed from

    Returns:
        Tuple of (transformations, decisions, flags)
    """
    transformations: list[Transformation] = []
    decisions: list[Decision] = []
    flags: list[str] = []

    # --- Bearing transformation ---
    if raw_direction:
        transformations.append(
            Transformation(
                step="extract_bearing",
                input=raw_direction,
                output=call.bearing_quadrant or "none",
            )
        )

    # --- Azimuth transformation ---
    if call.bearing_quadrant and call.bearing_azimuth_deg_from_north is not None:
        parsed = parse_quadrant_bearing(raw_direction)
        rule_str = None
        if parsed:
            cardinal1, degrees, cardinal2 = parsed
            rule_str = f"quadrant_to_azimuth: {cardinal1} {degrees} {cardinal2}"
        transformations.append(
            Transformation(
                step="compute_azimuth",
                input=call.bearing_quadrant,
                output=str(call.bearing_azimuth_deg_from_north),
                rule=rule_str,
            )
        )

    tangent_not_stated = _tangent_not_stated(call)

    # --- Distance transformation ---
    # Record the source the stored distance actually came from, never the first
    # distance in the text (which for a curve is the radius).
    distance_input, distance_rule = _distance_audit_source(call_text, call)
    transformations.append(
        Transformation(
            step="extract_distance",
            input=distance_input,
            output="not determined" if call.distance_ft is None else str(call.distance_ft),
            rule=distance_rule,
        )
    )

    # --- Monument classification transformation ---
    if call.to and call.monument_type:
        # Find which pattern matched
        matched_rule = None
        monument_text = expand_abbreviations(call.to)
        to_lower = monument_text.lower()
        for pattern, _mtype in MONUMENT_PATTERNS:
            if re.search(pattern, to_lower):
                matched_rule = pattern
                break
        if matched_rule is None and call.monument_type == "other":
            if re.search(r"\bmonument\b", to_lower):
                matched_rule = r"\bmonument\b"
        transformations.append(
            Transformation(
                step="classify_monument",
                input=monument_text,
                output=call.monument_type,
                rule=matched_rule,
            )
        )

    # --- Bearing decision ---
    if call.bearing_azimuth_deg_from_north is not None:
        decisions.append(
            Decision(
                field="bearing_azimuth_deg_from_north",
                value=str(call.bearing_azimuth_deg_from_north),
                reason="exact quadrant bearing parsed",
                confidence=0.95,
            )
        )
    elif tangent_not_stated:
        decisions.append(
            Decision(
                field="bearing_azimuth_deg_from_north",
                value="none",
                reason=(
                    f"tangent bearing not stated; chord bearing {call.chord_bearing} and "
                    "delta/arc kept as stated for verification, no tangent derived"
                ),
                confidence=1.0,
            )
        )

    # --- Record call decision ---
    # Read from the call's notes, so the audit names exactly the record calls kept there.
    for record_text in _noted_record_calls(call.notes):
        decisions.append(
            Decision(
                field="record_call",
                value=record_text,
                reason="record call present; excluded from the measured course, kept in notes",
                confidence=1.0,
            )
        )

    # --- Monument type decision ---
    if call.monument_type:
        confidence = 0.60 if call.monument_type == "other" else 0.90
        decisions.append(
            Decision(
                field="monument_type",
                value=call.monument_type,
                reason="keyword pattern match",
                confidence=confidence,
            )
        )

    # --- Monument status decision ---
    if call.monument_status:
        decisions.append(
            Decision(
                field="monument_status",
                value=call.monument_status,
                reason="explicit found/set keyword",
                confidence=0.95,
            )
        )

    # --- Flags ---
    is_due = due_cardinal_to_azimuth(raw_direction) is not None if raw_direction else False
    cardinal_only = False
    if raw_direction and not call.bearing_quadrant and not is_due:
        if _CARDINAL_ONLY_PATTERN.fullmatch(raw_direction.strip()):
            cardinal_only = True

    if tangent_not_stated and cardinal_only:
        flags.append("cardinal_only_direction")
    elif not is_due and (cardinal_only or (raw_direction and not call.bearing_quadrant)):
        flags.append("incomplete_bearing")
    if (
        cardinal_only
        and not tangent_not_stated
        and call.bearing_azimuth_deg_from_north is None
        and cardinal_conflicts_bearing(
            raw_direction,
            bearing_to_azimuth(call.chord_bearing) if call.chord_bearing else None,
        )
    ):
        flags.append("cardinal_chord_conflict")

    if call.is_indefinite:
        flags.append("indefinite")

    if call.is_meander:
        flags.append("meander")

    if call.distance_ft is None:
        flags.append("distance_not_determined")

    return transformations, decisions, flags


def _assemble_call_notes(
    *,
    call_text: str,
    clause: CourseClause,
    is_curve: bool,
    is_meander: bool,
    raw_direction: str,
    bearing_text: str,
    parsed_bearing: tuple[str, float, str] | None,
    is_due_cardinal: bool,
    curve_info: dict[str, float | str | None],
    pos: _CurvePositioning,
    arc_computed: bool,
    length_not_determined: bool,
    record_scan: _RecordScan,
    along: str,
    to: str,
) -> str:
    """Assemble deterministic advisory and verbatim notes for a parsed call."""
    cardinal_only = False
    if raw_direction and not parsed_bearing and not is_due_cardinal:
        if _CARDINAL_ONLY_PATTERN.fullmatch(raw_direction.strip()):
            cardinal_only = True

    has_stated_tangent = parsed_bearing is not None or is_due_cardinal
    tangent_notes: list[str] = []
    if pos.chord_positioned:
        tangent_notes.append(TANGENT_NOT_STATED_NOTE)
        if cardinal_only and raw_direction:
            tangent_notes.append(
                f"stated direction is cardinal only ({raw_direction.strip().lower()})"
            )
    elif pos.is_spiral and not has_stated_tangent:
        tangent_notes.append("spiral tangent not stated - not derived")
    elif pos.chord_only and not pos.positioned_by_chord:
        tangent_notes.append("tangent bearing not stated - chord bearing only")
    if pos.positioned_by_chord and pos.tangent_and_chord:
        tangent_notes.append("curve positioned by stated tangent and chord; arc not stated")
    elif pos.positioned_by_chord and pos.is_spiral:
        tangent_notes.append("spiral positioned by its stated chord only")
    elif pos.positioned_by_chord:
        tangent_notes.append("curve delta/arc not stated - positioned by chord only")
    if pos.is_spiral and pos.positioned_by_chord and not isinstance(pos.stated_radius, float):
        tangent_notes.append("radius not stated")
    if pos.direction_conflicts_chord and raw_direction:
        tangent_notes.append(
            f"stated direction ({raw_direction.strip().lower()}) conflicts with "
            f"chord bearing {pos.chord_text}"
        )
    if pos.chord_exceeds_diameter:
        tangent_notes.append("chord length exceeds twice the radius")
    tangent_note = "; ".join(tangent_notes)

    note_parts: list[str] = []
    if is_meander or "approximate" in call_text[: clause.clause_end].lower():
        note_parts.append("meander / approximate")
        if tangent_note:
            note_parts.append(tangent_note)
    elif tangent_note:
        note_parts.append(tangent_note)
    if cardinal_only and not pos.chord_positioned:
        note_parts.append("incomplete bearing - cardinal only")
    elif not parsed_bearing and not is_due_cardinal:
        # The ambiguity note explains a rejected bearing even beside a meander or tangent note.
        if _is_ambiguous_decimal_bearing((raw_direction or "").strip()):
            note_parts.append(AMBIGUOUS_DECIMAL_DEGREES_NOTE)
        elif not note_parts:
            note_parts.append("incomplete bearing")
    if is_curve and not has_stated_tangent and AMBIGUOUS_DECIMAL_DEGREES_NOTE not in note_parts:
        # A chord can still place the curve, so verification must see that its tangent
        # was stated but not checked.
        unread_tangent = _unread_bearing(bearing_text)
        if unread_tangent:
            note_parts.append(f"{UNREAD_TANGENT_BEARING_NOTE_PREFIX}{unread_tangent!r}")
    unread_chord = curve_info.get("chord_bearing_unread") if is_curve else None
    if isinstance(unread_chord, str):
        note_parts.append(f"{UNREAD_CHORD_BEARING_NOTE_PREFIX}{unread_chord!r}")
    unread_radial = curve_info.get("radial_bearing_unread") if is_curve else None
    if isinstance(unread_radial, str):
        note_parts.append(f"radial bearing not read: {unread_radial!r}")
    if arc_computed:
        note_parts.append(ARC_COMPUTED_NOTE)
    for key in ("radius_conflict_note", "length_ambiguity_note"):
        element_note = curve_info.get(key)
        if isinstance(element_note, str):
            note_parts.append(element_note)
    if length_not_determined:
        note_parts.append(LENGTH_NOT_DETERMINED_NOTE)
    note_parts.extend(_parenthetical_notes(record_scan.parentheticals, along, to, clause.passing))
    note_parts.extend(RECORD_CALL_NOTE_PREFIX + text for text in record_scan.records)
    note_parts.extend(PASSING_CALL_NOTE_PREFIX + text for text in clause.passing)
    return "; ".join(note_parts)
