"""Curve element regexes, length-role classification, and curve geometry extraction."""

from __future__ import annotations

import math
import re
from bisect import bisect_left
from collections.abc import Callable
from typing import NamedTuple

from mp_bearing import (
    QUADRANT_PATTERN,
    bearing_to_azimuth,
    calculate_curve_properties,
    cardinal_conflicts_bearing,
    degree_of_curvature_to_radius,
)
from mp_models import RADIUS_CONFLICT_NOTE_PREFIX, ConversionFactors

from .curve_angles import (
    read_central_angle,
    read_degree_of_curvature,
    tighten_labelled_angles,
)
from .dms_forms import (
    _CARDINAL_ONLY_PATTERN,
    PACKED_DMS_PATTERN,
    _ends_with,
    _expand_curve_labels,
    _normalize_bearing_forms,
)
from .metadata import (
    _SCI_FOOT_MARK_LENGTH,
    _SCI_UNIT_LENGTH,
    _is_malformed_length_prefix,
    extract_witness_trees,
)
from .normalizer import (
    AMBIGUOUS_DECIMAL_WRAP_ERROR,
    _has_unresolved_decimal_wrap,
    _join_decimal_wraps,
)
from .numbers import COMMA_NUMBER
from .units import (
    LENGTH_NUMBER,
    LENGTH_UNIT,
    VULGAR_FRACTIONS,
    normalize_unit_token,
    parse_number,
)

ARC_COMPUTED_NOTE = "arc length not stated - course distance computed from radius and delta"
# A curve fixed by its stated chord bearing and delta (or arc and radius) with no
# stated tangent: the tangent is computed only inside verification, never stored.
TANGENT_NOT_STATED_NOTE = (
    "tangent bearing not stated - curve positioned by chord and delta in verification"
)
ARC_COMPUTED_RULE = "curve: distance is the arc computed from the stated radius and delta"
LENGTH_NOT_DETERMINED_NOTE = "spiral length not stated - course distance not determined"
LENGTH_NOT_DETERMINED_RULE = (
    "spiral: no arc, chord or course length stated; a spiral's length is not radius * delta"
)

# One curve-word spelling (curve/curved/curving) shared by every curve gate in this module.
CURVE_WORD = r"curv(?:e|ed|ing)"
CURVE_KEYWORD_PATTERN = re.compile(rf"\b(?:{CURVE_WORD}|spiral|transition)\b", re.IGNORECASE)

CURVE_PATTERN = re.compile(
    rf"{CURVE_WORD}\s+to\s+the\s+(left|right).*?radius\s+of\s+({LENGTH_NUMBER})\s*({LENGTH_UNIT})?.*?"
    rf"(?:delta\s+(?:angle\s+)?of\s+)?({COMMA_NUMBER})(?:\u00b0|\s+degrees?)(?:\s*({COMMA_NUMBER})(?:'|\s+minutes?))?(?:\s*({COMMA_NUMBER})(?:\"|\s+seconds?))?",
    re.IGNORECASE | re.DOTALL,
)


def _boundary_course_text(call_text: str) -> str:
    """Remove bearing references that describe a corner instead of the course."""
    starts = [
        match.start()
        for match in re.finditer(
            r"\b(?:from\s+which|witness(?:\s+(?:tree|mark|corner))?|"
            r"reference\s+(?:tree|mark))\b",
            call_text,
            re.IGNORECASE,
        )
    ]
    lowered = call_text.lower()
    for witness in extract_witness_trees(call_text):
        position = lowered.find(witness.lower())
        if position >= 0:
            starts.append(position)
    if not starts:
        return call_text
    return call_text[: min(starts)]


# --- Curve length roles -----------------------------------------------------------
# Every length in a curve call is classified by its own label (the words directly
# before it) or, for chord and radial clauses, by the clause grammar, and is stored
# only under that role: radius, chord, tangent (never stored), arc, or the course
# length. An unlabelled length inside a radius-point/center clause measures that
# element ("radial", never stored). A number directly after a degree sign is a
# bearing's minutes, never a length.
_LENGTH_TOKEN = re.compile(
    rf"({LENGTH_NUMBER})\s*({LENGTH_UNIT})",
    re.IGNORECASE,
)
# A unitless number directly after an explicit curve-element label is that element
# in the deed's distance unit; an unlabelled unitless number is never a length.
_UNITLESS_LABELLED_LENGTH = re.compile(
    r"\b(?:(?P<arc>arc\s+(?:length|distance)|length\s+of\s+(?:(?:the|said)\s+)?arc)"
    r"|(?P<chord>chord\s+(?:length|distance))|(?P<radius>radius))"
    rf"(?:\s+(?:of|is|equal\s+to))?\s*[:=]?\s*(?P<value>{LENGTH_NUMBER})"
    rf"(?![\d\u00b0\u00ba]|[.,]\d|\s*(?:{LENGTH_UNIT}|[\u00b0\u00ba]|deg))",
    re.IGNORECASE,
)
_LABEL_WINDOW = 64
_LENGTH_LABELS = (
    (
        "arc",
        re.compile(
            r"\b(?:arc(?:\s+(?:length|distance))?|length\s+of\s+(?:(?:the|said)\s+)?(?:arc|curve)"
            r"|distance\s+along\s+(?:(?:the|said)\s+)?(?:arc|curve)|curve\s+length)"
            r"(?:\s+(?:of|is))?\s*=?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "chord",
        re.compile(
            r"\b(?:long\s+)?chord(?:\s+(?:length|distance))?(?:\s+(?:of|is))?\s*=?\s*$",
            re.IGNORECASE,
        ),
    ),
    (
        "tangent",
        re.compile(
            r"\btangent(?:\s+(?:length|distance))?(?:\s+(?:of|is))?\s*=?\s*$", re.IGNORECASE
        ),
    ),
    (
        "radius",
        re.compile(
            r"\bradius(?:\s+(?:length|distance))?(?:\s+(?:of|is|equal\s+to))?\s*=?\s*$",
            re.IGNORECASE,
        ),
    ),
    ("course", re.compile(r"\b(?:distance|length)(?:\s+(?:of|is))?\s*$", re.IGNORECASE)),
)
# A "center" is a curve element only as the center point or the center of the
# (said) curve/circle (the shared radial grammar). "center line", "centerline" and
# "center of Route 9 / the road" describe a physical line or road, not the curve.
_CENTER_ELEMENT = r"cent(?:er|re)(?!(?:[-\s]*line)\b)(?:\s+point\b|(?!\s+of\b)|\s+of\s+(?:the|said)\s+(?:curve|circle)\b)"
_RADIAL_ELEMENT_PATTERN = re.compile(
    r"\b(?:radius\s+point|radial(?:\s+(?:line|bearing))?|" + _CENTER_ELEMENT + r")\b",
    re.IGNORECASE,
)
# Components of one compound course length ("1 chain and 21 links").
_COMPOUND_JOINER = re.compile(r"(?:\s+and\s+|\s*,\s*|\s+)")
CURVE_LENGTH_AMBIGUOUS_NOTE = "curve length ambiguous: {values}"


class _CurveLength(NamedTuple):
    """One length in a curve call, with the role its label gives it."""

    role: str
    feet: float
    unit: str
    start: int
    end: int


def _clause_roles(text: str) -> dict[int, str]:
    """Return token start -> role for lengths placed by the chord and radial grammar.

    Mirrors ``extract_curve_info``: the chord length is the chord's lead length,
    the length right after the chord bearing, or (without a bearing) the first
    length in the chord clause; the radius is a length directly after a radial
    bearing (``_RADIAL_RADIUS_AFTER_BEARING``).
    """
    roles: dict[int, str] = {}
    chord = _CHORD_PREFIX_PATTERN.search(text)
    if chord:
        if chord.group("chord_lead_len"):
            roles[chord.start("chord_lead_len")] = "chord"
        else:
            bearing, clause_end = _reference_bearing(text, chord.end(), packed=False)
            if bearing:
                length = _CHORD_LENGTH_AFTER_BEARING.match(text, bearing.end())
            else:
                length = _CHORD_LENGTH_IN_CLAUSE.search(text, chord.end(), clause_end)
            if length:
                roles[length.start(1)] = "chord"
    radial = _RADIAL_PREFIX_PATTERN.search(text)
    if radial:
        bearing, _ = _reference_bearing(text, radial.end(), packed=False)
        if bearing:
            length = _RADIAL_RADIUS_AFTER_BEARING.match(text, bearing.end())
            if length:
                roles[length.start(1)] = "radius"
    return roles


_MALFORMED_CURVE_NUMBER = (
    rf"(?:[-\u2212][ \t]*(?:\d+(?:,\d{{3}})*(?:\.\d+)?|\.\d+|[{VULGAR_FRACTIONS}])"
    rf"|(?:[-\u2212][ \t]*)?(?:\d+(?:\.\d+)?|\.\d+)[eE][+\-\u2212]?\d+)"
)
_MALFORMED_LABELLED_CURVE_LENGTH = re.compile(
    r"\b(?:"
    r"(?P<arc_length_ft>arc(?:\s+(?:length|distance))?|length\s+of\s+(?:(?:the|said)\s+)?(?:arc|curve)|distance\s+along\s+(?:(?:the|said)\s+)?(?:arc|curve)|curve\s+length)"
    r"|(?P<chord_length_ft>(?:long\s+)?chord(?:\s+(?:length|distance))?)"
    r"|(?P<radius_ft>radius(?:\s+(?:length|distance))?)"
    r"|(?P<tangent_length_ft>tangent(?:\s+(?:length|distance))?)"
    r")"
    r"(?:\s+(?:of|is|equal\s+to))?(?:\s*[:=]\s*|\s+)"
    rf"(?P<value>{_MALFORMED_CURVE_NUMBER})(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_MALFORMED_CURVE_ANGLE = re.compile(
    r"\b(?:"
    r"(?P<delta_deg>delta(?:\s+angle)?|central\s+angle)"
    r"|(?P<degree_of_curvature>degree\s+of\s+(?:curve|curvature))"
    r")"
    r"(?:\s+(?:of|is|equal\s+to))?(?:\s*[:=]\s*|\s+)"
    rf"(?P<value>{_MALFORMED_CURVE_NUMBER})"
    r"(?=\s*(?:[\u00b0\u00ba]|degrees?\b|deg\b\.?)|(?![A-Za-z0-9]))",
    re.IGNORECASE,
)
_SCI_DEGREE_ANGLE = re.compile(
    r"(?<![A-Za-z0-9])(?P<value>(?:[-\u2212][ \t]*)?(?:\d+(?:\.\d+)?|\.\d+)[eE][+\-\u2212]?\d+)"
    r"\s*(?:[\u00b0\u00ba]|degrees?\b)",
    re.IGNORECASE,
)


def _curve_bearing_spans(text: str) -> list[tuple[int, int]]:
    return [
        (m.start(), m.end())
        for pattern in (QUADRANT_PATTERN, PACKED_DMS_PATTERN)
        for m in pattern.finditer(text)
    ]


def _malformed_curve_element_error(course_text: str, bearings: list[tuple[int, int]]) -> str | None:
    """Return an error message when ``course_text`` states a malformed curve dimension."""

    def _in_bearing(pos: int) -> bool:
        return any(start <= pos < end for start, end in bearings)

    for match in _MALFORMED_LABELLED_CURVE_LENGTH.finditer(course_text):
        if _in_bearing(match.start("value")):
            continue
        field = next(
            name
            for name in ("arc_length_ft", "chord_length_ft", "radius_ft", "tangent_length_ft")
            if match.group(name)
        )
        return f"Malformed curve element ({field}): {match.group('value')!r}"

    for match in _MALFORMED_CURVE_ANGLE.finditer(course_text):
        if _in_bearing(match.start("value")):
            continue
        field = "delta_deg" if match.group("delta_deg") else "degree_of_curvature"
        return f"Malformed curve element ({field}): {match.group('value')!r}"

    for match in _SCI_DEGREE_ANGLE.finditer(course_text):
        if not _in_bearing(match.start("value")):
            return f"Malformed curve element (delta_deg): {match.group('value')!r}"

    for token in _LENGTH_TOKEN.finditer(course_text):
        if not _in_bearing(token.start()) and _is_malformed_length_prefix(
            course_text, token.start()
        ):
            snippet = course_text[max(0, token.start() - 12) : token.end()].strip()
            return f"Malformed curve length: {snippet!r}"

    for sci in _SCI_UNIT_LENGTH.finditer(course_text):
        if not _in_bearing(sci.start()):
            return f"Malformed scientific-notation curve length: {sci.group(0)!r}"

    for sci in _SCI_FOOT_MARK_LENGTH.finditer(course_text):
        if not _in_bearing(sci.start()):
            return f"Malformed scientific-notation curve length: {sci.group(0)!r}"

    return None


def _curve_lengths(call_text: str, distance_unit: str = "feet") -> tuple[str, list[_CurveLength]]:
    """Classify every length in a curve call's boundary course text.

    Returns the normalized course text the spans refer to and the lengths in
    order. Precedence: chord/radial clause grammar, then the label directly
    before the length, then (unlabelled) a radius-point/center clause, else the
    course length. A unitless number directly after an explicit arc, chord or
    radius label (``_UNITLESS_LABELLED_LENGTH``) is that element in
    ``distance_unit``.
    """
    text = tighten_labelled_angles(_normalize_bearing_forms(_boundary_course_text(call_text)))
    bearings = _curve_bearing_spans(text)
    clause_roles = _clause_roles(text)
    element_starts = set()
    for subject in _RADIAL_ELEMENT_PATTERN.finditer(text):
        first = _LENGTH_TOKEN.search(text, subject.end())
        if first and not _CLAUSE_END.search(text, subject.end(), first.start()):
            element_starts.add(first.start())
    # (start, end, value, unit as written, role from an explicit label)
    tokens: list[tuple[int, int, str, str | None, str | None]] = [
        (t.start(), t.end(), t.group(1), t.group(2), None)
        for t in _LENGTH_TOKEN.finditer(text)
        if not _is_malformed_length_prefix(text, t.start())
    ]
    tokens += [
        (m.start("value"), m.end("value"), m.group("value"), None, role)
        for m in _UNITLESS_LABELLED_LENGTH.finditer(text)
        for role in ("arc", "chord", "radius")
        if m.group(role) and not _is_malformed_length_prefix(text, m.start("value"))
    ]
    tokens.sort()
    lengths: list[_CurveLength] = []
    previous_end = 0
    for token_start, token_end, value, unit_token, label_role in tokens:
        if any(start <= token_start < end for start, end in bearings):
            continue
        role = label_role or clause_roles.get(token_start)
        if role is None:
            window = max(previous_end, token_start - _LABEL_WINDOW)
            role = next(
                (name for name, label in _LENGTH_LABELS if label.search(text, window, token_start)),
                None,
            )
            if role is None:
                role = "radial" if token_start in element_starts else "course"
        unit = normalize_unit_token(unit_token, distance_unit)
        feet = ConversionFactors.convert_to_feet(parse_number(value), unit)
        lengths.append(_CurveLength(role, feet, unit, token_start, token_end))
        previous_end = token_end
    return text, lengths


def _course_length_groups(text: str, lengths: list[_CurveLength]) -> list[list[_CurveLength]]:
    """Group course lengths; adjacent components in different units form one length."""
    groups: list[list[_CurveLength]] = []
    previous: _CurveLength | None = None
    for length in lengths:
        if length.role == "course":
            if (
                groups
                and previous is groups[-1][-1]
                and previous.unit != length.unit
                and _COMPOUND_JOINER.fullmatch(text, previous.end, length.start)
            ):
                groups[-1].append(length)
            else:
                groups.append([length])
        previous = length
    return groups


def _ambiguous_course_lengths(text: str, lengths: list[_CurveLength]) -> list[str] | None:
    """Return the course lengths as written when several are stated and none is the arc."""
    if any(length.role == "arc" for length in lengths):
        return None
    groups = _course_length_groups(text, lengths)
    if len(groups) < 2:
        return None
    return [text[group[0].start : group[-1].end] for group in groups]


def _course_distance_text(call_text: str, *, is_curve: bool) -> str:
    """Return the text a course distance is read from.

    Corner witnesses are cut off (``_boundary_course_text``). For a curve, every
    length not classified as the course length (``_curve_lengths``) is removed,
    so a radius, chord, tangent or radial length is never read as the course
    length. Several course lengths without a stated arc are ambiguous and are all
    removed, so none is chosen. A straight course is extracted from
    ``_course_bearing``'s ``distance_text``; this raw text serves its audit only.
    """
    if not is_curve:
        return _boundary_course_text(call_text)
    text, lengths = _curve_lengths(call_text)
    ambiguous = _ambiguous_course_lengths(text, lengths) is not None
    for length in reversed(lengths):
        if length.role != "course" or ambiguous:
            text = text[: length.start] + " " + text[length.end :]
    return text


# Chord and radial clauses share one grammar: SUBJECT [LINK] VERB, followed by a
# bearing in any course form (``_reference_bearing``). A stated chord is never the
# tangent; a radial clause gives the bearing toward the curve's center, never the
# course tangent.
_CLAUSE_LINK = r"(?:(?:of|to)\s+which|which|that|whose)\s+"
# "lies"/"is" are too common to open a clause unless a bearing follows directly.
_CLAUSE_VERB = (
    r"(?:(?:bears?|bearing)(?:\s+(?:of|is))?\s+"
    r"|(?:lies|is)\s+(?=(?:N|S|North|South)(?![a-z])))"
)
# "C.B." (chord bearing) is the dotted abbreviation only; it opens a clause only
# when a bearing follows (``_CHORD_BEARING_LEAD``).
_CHORD_SUBJECT = r"(?:chord|C\.\s?B\.)"
_RADIAL_SUBJECT = (
    r"(?:radius\s+point|radius|radial(?:\s+(?:line|bearing))?"
    r"|cent(?:er|re)(?:\s+point)?(?:\s+of\s+(?:the|said)\s+curve)?)"
)
# The chord may state its length before the bearing ("a chord of 51.76 feet bearing
# N 45 E"), say "on a bearing of", and drop the verb when a quadrant bearing follows
# the subject (or the length phrase) directly ("chord N 45 E, 51.76 feet"). Without
# a bearing verb, a link ("of", "direction of", "brg.", "runs", ":" or "=") opens
# the clause only when a quadrant bearing follows it directly.
_BEARING_AHEAD = r"(?=(?:N|S|North|South)(?![a-z]))"
_CHORD_BEARING_LEAD = (
    rf"(?:{_CLAUSE_VERB}|on\s+(?:a\s+)?bearing\s+(?:of\s+)?"
    rf"|(?:direction|brgs?\.?)(?:\s+(?:of|is))?\s*{_BEARING_AHEAD}"
    rf"|(?:runs?|running)\s+{_BEARING_AHEAD}|of\s+{_BEARING_AHEAD}|{_BEARING_AHEAD})"
)
_CHORD_PREFIX_PATTERN = re.compile(
    rf"\b{_CHORD_SUBJECT}(?:\s+(?:length|distance))?(?:\s*[:=]\s*|\s+)"
    rf"(?:(?:of\s+)?(?P<chord_lead_len>{LENGTH_NUMBER})\s*(?P<chord_lead_unit>{LENGTH_UNIT})\.?\s*,?\s*"
    r"(?:and\s+)?(?:(?:an?|the)\s+)?)?"
    rf"(?:{_CLAUSE_LINK})?{_CHORD_BEARING_LEAD}",
    re.IGNORECASE,
)
_RADIAL_PREFIX_PATTERN = re.compile(
    rf"\b{_RADIAL_SUBJECT}\s+(?:{_CLAUSE_LINK})?{_CLAUSE_VERB}"
    r"|\bradial\s+(?:line|bearing)\s+of\s+",
    re.IGNORECASE,
)
# Deed says the curve is tangent ("tangent to the last course", "tangent curve", "being
# tangent"); "non-tangent"/"not tangent" is excluded.
_TANGENT_STATEMENT_PATTERN = re.compile(
    r"(?<!non[-\s\u2010-\u2015\u2212])(?<!non)(?<!not\s)\btangent\s+(?:to\s+(?:the\s+)?(?:last|preceding|previous|prior)\s+course"
    r"|curve)\b|\bbeing\s+tangent\b",
    re.IGNORECASE,
)


_CLAUSE_END = re.compile(r"[,;]")


def _reference_bearing(
    text: str, start: int, *, packed: bool = True
) -> tuple[re.Match[str] | None, int]:
    """Return the bearing a clause opened at ``start`` introduces, and the clause end.

    ``text`` must be normalized (``_normalize_bearing_forms``). The bearing is the
    first course-form bearing within the clause (up to the next comma or
    semicolon); decimal seconds are kept whole. ``packed`` also accepts degree-sign
    decimals ("N 45.3000\u00b0 E"), which only course stripping needs; stored chord
    and radial bearings stay in quadrant form.
    """
    clause_end = _CLAUSE_END.search(text, start)
    end = clause_end.start() if clause_end else len(text)
    bearing = PACKED_DMS_PATTERN.search(text, start, end) if packed else None
    if bearing is None:
        bearing = QUADRANT_PATTERN.search(text, start, end)
    return bearing, end


# "along (a | the | said) radial line ...": the radial line is the course itself.
_ALONG_RADIAL_PATTERN = re.compile(r"\balong\s+(?:(?:a|the|said)\s+)?$", re.IGNORECASE)


def _runs_along_radial(text: str, start: int) -> bool:
    """Return True when the radial clause at ``start`` names the line being run."""
    return _ends_with(_ALONG_RADIAL_PATTERN, text, start)


def _without_reference_bearings(
    text: str, prefix: re.Pattern[str], *, keep_line_radial: bool = False
) -> str:
    """Remove every ``prefix`` clause together with the bearing it introduces.

    The bearing is searched only within the clause (up to the next comma or
    semicolon); if none is recognised the clause itself is dropped so its
    direction words cannot be read as the course bearing. ``text`` must already
    be normalized (``_normalize_bearing_forms``). With ``keep_line_radial``, a
    clause naming the radial line being run (``_runs_along_radial``) is kept.
    """
    position = 0
    while True:
        match = prefix.search(text, position)
        if not match:
            return text
        if keep_line_radial and _runs_along_radial(text, match.start()):
            position = match.end()
            continue
        bearing, clause_end = _reference_bearing(text, match.end())
        cut = bearing.end() if bearing else clause_end
        text = text[: match.start()] + " " + text[cut:]
        position = match.start()


_CURVE_GEOMETRY_KEYS = ("direction", "radius_ft", "delta_deg", "arc_length_ft", "chord_length_ft")


def _describes_curve(curve_info: dict[str, float | str | None]) -> bool:
    """Return True when extracted curve info states any curve geometry."""
    return any(curve_info.get(key) is not None for key in _CURVE_GEOMETRY_KEYS)


_BEARING_DEGREE_PREFIX = re.compile(
    r"(?:\b(?:N|S|north|south)\.?\s*|\b(?:bears?|bearing|azimuth)\s+(?:of\s+)?)$",
    re.IGNORECASE,
)


# A chord length follows its bearing directly ("N 45\u00b0 E, 51.76 feet", "... and a
# chord length of 100 feet"); without a recognised bearing, the first distance in the
# chord clause is its length. An arc length is never read as the chord.
_CHORD_LENGTH_AFTER_BEARING = re.compile(
    r"\s*,?\s*(?:(?:and|for)\s+)?(?:(?:a|the)\s+)?"
    r"(?:chord\s+(?:length|distance)\s+of\s+|distance\s+of\s+)?"
    rf"({LENGTH_NUMBER})\s*({LENGTH_UNIT})",
    re.IGNORECASE,
)
_CHORD_LENGTH_IN_CLAUSE = re.compile(rf"({LENGTH_NUMBER})\s*({LENGTH_UNIT})", re.IGNORECASE)


# "D=30\u00b0" and "degree of curve 30\u00b0" state the degree of curvature (a radius
# measure), never the central angle.
_DEGREE_OF_CURVE_PREFIX = re.compile(
    r"(?:\bdegree\s+of\s+(?:curve|curvature)\s+(?:of\s+)?|(?<![\w.])D\s*=\s*)$",
    re.IGNORECASE,
)


def _is_bearing_degree(text: str, start: int) -> bool:
    """Return True when the degree value at ``start`` is part of a bearing."""
    return _ends_with(_BEARING_DEGREE_PREFIX, text, start)


def _is_degree_of_curve(text: str, start: int) -> bool:
    """Return True when the degree value at ``start`` is a degree of curvature."""
    return _ends_with(_DEGREE_OF_CURVE_PREFIX, text, start)


# "radius point bears N 10 E 500.00 feet": a length directly after a radial bearing,
# or labelled as the radius, is the radius (to the radius point or center). Any other
# label ("a distance of"), or a bare length after a comma, is not the radius.
_RADIAL_RADIUS_AFTER_BEARING = re.compile(
    r"(?:\s*,?\s*(?:(?:and|with)\s+)?(?:(?:a|the)\s+)?radius\s+(?:of\s+)?|\s*)"
    rf"({LENGTH_NUMBER})\s*({LENGTH_UNIT})",
    re.IGNORECASE,
)
RADIUS_CONFLICT_NOTE = (
    RADIUS_CONFLICT_NOTE_PREFIX + "radius of {stated:g} ft stated; radial bearing clause gives "
    "{radial:g} ft (stated radius kept)"
)


def _apply_radial_length(
    curve_info: dict[str, float | str | None], radial_text: str, bearing_end: int
) -> None:
    """Read the radius from the length following a radial bearing (never overrides)."""
    length = _RADIAL_RADIUS_AFTER_BEARING.match(radial_text, bearing_end)
    if not length or _is_malformed_length_prefix(radial_text, length.start(1)):
        return
    radial_radius = ConversionFactors.convert_to_feet(
        parse_number(length.group(1)), normalize_unit_token(length.group(2))
    )
    stated = curve_info.get("radius_ft")
    if not isinstance(stated, float):
        curve_info["radius_ft"] = radial_radius
    elif abs(stated - radial_radius) > max(0.01, 1e-3 * abs(stated)):
        curve_info["radius_conflict_note"] = RADIUS_CONFLICT_NOTE.format(
            stated=stated, radial=radial_radius
        )


_UNREAD_QUADRANT = re.compile(
    r"\s*((?:N|S|(?i:north|south))\b[^,;]{0,40}?\b(?:E|W|(?i:east|west))\b)"
)
_UNREAD_CLAUSE = re.compile(r"\s*([^,;]{1,60}?)\s*(?:\s+and\b|[,;]|$)", re.IGNORECASE)


def _stated_unread_bearing(clause: str) -> str | None:
    """Return the verbatim bearing wording a chord or radial clause states but is unread."""
    match = _UNREAD_QUADRANT.match(clause) or _UNREAD_CLAUSE.match(clause)
    text = match.group(1).strip() if match else ""
    return text or None


# "...551.39 feet to a point on the Westerly line, said point also being a point on a
# non-tangential curve to the left": the endpoint lies on the next course's curve.
_ENDPOINT_ON_CURVE = re.compile(
    r",?\s*said\s+point\s+(?:also\s+)?being\s+(?:a\s+point\s+)?on\s+(?:a|the)\s+[^;]*?\bcurve\b.*",
    re.IGNORECASE | re.DOTALL,
)


# "leaving a curve having a radius of 90 feet, along a curve to the right having ...": the
# first curve is the previous course's. The curve left behind must be the direct object,
# and the new one must state its own direction or radius ("along said curve" does not).
_LEFT_BEHIND_CURVE = re.compile(
    r"\b(?:(?:leaving|departing|quitting)(?:\s+from)?|from)\s+"
    r"(?:(?!(?:with|by|on|along|via|in|to|and|through|thence|which|having|radius|chord|tangent"
    rf"|cent(?:er|re)|middle)\b)[\w-]+\s+){{0,6}}?{CURVE_WORD}\b",
    re.IGNORECASE,
)
_TURN = r"(?:to|towards?)\s+the\s+(?:left|right)\b"
_NEW_CURVE = re.compile(
    r"\b(?:(?:along|on|upon|following|around|by|entering|into|onto|with)\s+(?:the\s+arc\s+of\s+)?"
    rf"(?:an?|another|(?P<the>the))\s+(?:[\w-]+\s+){{0,3}}?{CURVE_WORD}"
    rf"(?:\s+{_TURN}|\s*,?\s*(?:having|with|whose|of|radius)\b)|(?:curving|turning)\s+{_TURN})",
    re.IGNORECASE,
)


def _without_curve_left_behind(text: str) -> str:
    """Remove each curve the course leaves before it runs along a new one.

    "The curve" is a new one after "leaving a curve", but after "from the beginning of a
    curve" it is the curve already described.
    """
    curves = list(_NEW_CURVE.finditer(text))
    after_leaving = [curve.start() for curve in curves]
    after_from = [curve.start() for curve in curves if curve.group("the") is None]
    pieces: list[str] = []
    position = 0
    for left in _LEFT_BEHIND_CURVE.finditer(text):
        new_starts = after_from if left.group().lower().startswith("from") else after_leaving
        following = bisect_left(new_starts, left.end())
        if following == len(new_starts):
            continue
        if left.start() >= position:
            pieces.append(text[position : left.start()])
            position = new_starts[following]
    return "".join(pieces) + text[position:]


# "to the beginning of a curve to the left", "to a point on a curve": the next course's curve.
_BEFORE_NEXT_CURVE = re.compile(
    r"\b(?:(?:beginning|start|commencement|point|p\.?c\.?)\s+(?:of|on|in)\s+(?:(?:an?|another)\s+)?"
    r"|to\s+(?:an?|another)\s+)(?:(?:non-?tangent|tangent|circular|compound|reverse|simple)\s+)?$",
    re.IGNORECASE,
)
_CURVE_MENTION = re.compile(rf"\b{CURVE_WORD}\b", re.IGNORECASE)
_CURVE_DIRECTION = re.compile(
    rf"\b(?:(?P<curve>{CURVE_WORD})|turning)\s+(?:to|towards?)\s+the\s+(?P<side>left|right)\b",
    re.IGNORECASE,
)
_STATED_RADIUS = re.compile(
    rf"radius\s+(?:of\s+)?({LENGTH_NUMBER})\s*({LENGTH_UNIT})?", re.IGNORECASE
)


def _is_next_curve(text: str, start: int) -> bool:
    """Return True when the curve named at ``start`` is only where the course ends."""
    return bool(_BEFORE_NEXT_CURVE.search(text, max(0, start - _LABEL_WINDOW), start))


def _course_curve_direction(text: str) -> re.Match[str] | None:
    """Return the direction of the curve being run.

    The curve's own direction outranks a "turning to the right" beside it; the direction
    of the curve the course ends on is used only when no other is stated.
    """

    def _rank(match: re.Match[str]) -> int:
        if match.group("curve") is None:
            return 1
        return 2 if _is_next_curve(text, match.start()) else 0

    return min(_CURVE_DIRECTION.finditer(text), key=_rank, default=None)


def _course_curve_radius(text: str, direction: re.Match[str] | None) -> re.Match[str] | None:
    """Return the radius of the curve being run: stated after its direction, else before.

    A radius stated for the curve the course ends on is never this curve's.
    """
    radii = list(_STATED_RADIUS.finditer(text))
    if direction is None:
        return radii[0] if radii else None
    end = next(
        (
            curve.start()
            for curve in _CURVE_MENTION.finditer(text, direction.end())
            if _is_next_curve(text, curve.start())
        ),
        len(text),
    )
    after = (radius for radius in radii if direction.start() <= radius.start() < end)
    before = (radius for radius in radii if radius.start() < direction.start())
    return next(after, None) or next(before, None)


def extract_curve_info(text: str, distance_unit: str = "feet") -> dict[str, float | str | None]:
    """Extract curve information from call text.

    Every element length is converted to feet from its stated unit; a length
    stated without a unit is in ``distance_unit``.

    Args:
        text: Call text
        distance_unit: The deed's distance unit, for lengths stated without one

    Returns:
        Dict with curve properties (empty if no curve)
    """
    curve_info: dict[str, float | str | None] = {}
    text = _expand_curve_labels(_ENDPOINT_ON_CURVE.sub("", text))

    if not CURVE_KEYWORD_PATTERN.search(text):
        return curve_info
    if "\n" in text or "\r" in text:
        text = _join_decimal_wraps(text)
        if _has_unresolved_decimal_wrap(text):
            return {"malformed_element_error": AMBIGUOUS_DECIMAL_WRAP_ERROR}
    text = _without_curve_left_behind(text)

    delta_deg, delta_error = read_central_angle(text)
    # An unlabelled degree value ("forming a 90\u00b0 angle with ...") is never the
    # central angle.
    if delta_deg is not None:
        curve_info["delta_deg"] = delta_deg

    # Each element is searched alone: one pattern spanning them backtracks cubically.
    direction = _course_curve_direction(text)
    if direction:
        curve_info["direction"] = direction.group("side").lower()

    radius_match = _course_curve_radius(text, direction)
    if radius_match and not _is_malformed_length_prefix(text, radius_match.start(1)):
        radius_raw = parse_number(radius_match.group(1))
        radius_unit = normalize_unit_token(radius_match.group(2), distance_unit)
        curve_info["radius_ft"] = ConversionFactors.convert_to_feet(radius_raw, radius_unit)

    # Always validated, but it gives the radius only when none is stated.
    curvature_deg, curvature_error = read_degree_of_curvature(text)
    if curve_info.get("radius_ft") is None and curvature_deg:
        curve_info["radius_ft"] = degree_of_curvature_to_radius(curvature_deg)

    chord_match = _CHORD_PREFIX_PATTERN.search(text)
    if chord_match:
        chord_text = _normalize_bearing_forms(text[chord_match.end() :])
        chord_bearing, chord_clause_end = _reference_bearing(chord_text, 0, packed=False)
        if chord_bearing:
            curve_info["chord_bearing"] = chord_bearing.group(0)
            # The chord length is the distance stated right after the chord bearing.
            chord_length = _CHORD_LENGTH_AFTER_BEARING.match(chord_text, chord_bearing.end())
        else:
            chord_length = _CHORD_LENGTH_IN_CLAUSE.search(chord_text, 0, chord_clause_end)
            unread = _stated_unread_bearing(text[chord_match.end() :])
            if unread:
                curve_info["chord_bearing_unread"] = unread
        if chord_match.group("chord_lead_len") and not _is_malformed_length_prefix(
            text, chord_match.start("chord_lead_len")
        ):
            curve_info["chord_length_ft"] = ConversionFactors.convert_to_feet(
                parse_number(chord_match.group("chord_lead_len")),
                normalize_unit_token(chord_match.group("chord_lead_unit")),
            )
        elif chord_length and not _is_malformed_length_prefix(chord_text, chord_length.start(1)):
            curve_info["chord_length_ft"] = ConversionFactors.convert_to_feet(
                parse_number(chord_length.group(1)),
                normalize_unit_token(chord_length.group(2)),
            )

    # The arc, and a chord stated without the chord-bearing grammar ("a chord
    # distance of 87.16 feet"), are read only from lengths labelled as such.
    course_text, lengths = _curve_lengths(text, distance_unit)
    for role, key in (("arc", "arc_length_ft"), ("chord", "chord_length_ft")):
        labelled = next((length for length in lengths if length.role == role), None)
        if labelled is not None and curve_info.get(key) is None:
            curve_info[key] = labelled.feet

    malformed_error = (
        _malformed_curve_element_error(course_text, _curve_bearing_spans(course_text))
        or delta_error
        or curvature_error
    )
    if malformed_error is not None:
        curve_info["malformed_element_error"] = malformed_error

    if re.search(
        r"\b(?:point\s+of\s+compound\s+curvature|PCC|compound\s+curve)\b",
        text,
        re.IGNORECASE,
    ):
        curve_info["curve_type"] = "compound"
    elif re.search(
        r"\b(?:point\s+of\s+reverse\s+curvature|PRC|reverse\s+curve)\b",
        text,
        re.IGNORECASE,
    ):
        curve_info["curve_type"] = "reverse"
    elif re.search(
        r"\b(?:spiral\s+curve|transition\s+curve)\b",
        text,
        re.IGNORECASE,
    ):
        curve_info["curve_type"] = "spiral"

    # Non-tangent/radial data describes a curve; a straight course that names the
    # next curve's radius point must not carry it (the clause is still stripped
    # from the course text, and stays in the verbatim call text).
    if not _describes_curve(curve_info):
        return curve_info

    ambiguous = _ambiguous_course_lengths(course_text, lengths)
    if ambiguous:
        curve_info["length_ambiguity_note"] = CURVE_LENGTH_AMBIGUOUS_NOTE.format(
            values=", ".join(ambiguous)
        )

    if re.search(
        r"\b(?:non[-\s\u2010-\u2015\u2212]?tangent(?:ial)?|not\s+tangent)\b", text, re.IGNORECASE
    ):
        curve_info["non_tangent"] = True

    radial_match = _RADIAL_PREFIX_PATTERN.search(text)
    if radial_match:
        # A stated radius point is evidence of a non-tangent curve only when the deed
        # does not also call the curve tangent.
        if not _TANGENT_STATEMENT_PATTERN.search(text):
            curve_info["non_tangent"] = True
        radial_text = _normalize_bearing_forms(text[radial_match.end() :])
        radial_bearing_match, _ = _reference_bearing(radial_text, 0, packed=False)
        if radial_bearing_match:
            curve_info["radial_bearing"] = radial_bearing_match.group(0)
            _apply_radial_length(curve_info, radial_text, radial_bearing_match.end())
        else:
            unread = _stated_unread_bearing(text[radial_match.end() :])
            if unread:
                curve_info["radial_bearing_unread"] = unread

    return curve_info


class _CurvePositioning(NamedTuple):
    """Resolved circular/spiral positioning flags and course distance."""

    distance_ft: float | None
    chord_text: object
    chord_azimuth: float | None
    chord_only: bool
    chord_positioned: bool
    positioned_by_chord: bool
    tangent_and_chord: bool
    is_spiral: bool
    stated_radius: object
    stated_arc: object
    stated_chord: object
    direction_conflicts_chord: bool
    chord_exceeds_diameter: bool
    arc_computed: bool
    length_not_determined: bool


def _resolve_curve_positioning(
    curve_info: dict[str, float | str | None],
    *,
    distance_ft: float | None,
    raw_direction: str,
    parsed_bearing: tuple[str, float, str] | None,
    is_due_cardinal: bool,
    azimuth: float | None,
    bearing_to_azimuth_fn: Callable[[str], float | None] = bearing_to_azimuth,
) -> _CurvePositioning:
    """Resolve curve arc/chord positioning without fabricating unstated elements."""
    if (
        curve_info.get("arc_length_ft") is None
        and isinstance(curve_info.get("radius_ft"), float)
        and curve_info.get("curve_type") != "spiral"
        and distance_ft is not None
        and distance_ft > 0.0
    ):
        curve_info["arc_length_ft"] = distance_ft
    elif (
        curve_info.get("arc_length_ft") is None
        and curve_info.get("curve_type") == "spiral"
        and distance_ft is not None
        and distance_ft > 0.0
    ):
        curve_info["arc_length_ft"] = distance_ft

    has_stated_tangent = parsed_bearing is not None or is_due_cardinal
    chord_text = curve_info.get("chord_bearing")
    chord_only = isinstance(chord_text, str) and not has_stated_tangent
    curve_delta = curve_info.get("delta_deg")
    is_spiral = curve_info.get("curve_type") == "spiral"
    tangent_delta: float | None = (
        curve_delta if isinstance(curve_delta, float) and not is_spiral else None
    )
    stated_radius = curve_info.get("radius_ft")
    stated_arc = curve_info.get("arc_length_ft")
    stated_chord = curve_info.get("chord_length_ft")
    if (
        tangent_delta is None
        and not is_spiral
        and isinstance(stated_radius, float)
        and stated_radius > 0.0
        and isinstance(stated_arc, float)
        and stated_arc > 0.0
    ):
        tangent_delta = math.degrees(stated_arc / stated_radius)
    tangent_and_chord = (
        has_stated_tangent
        and azimuth is not None
        and not curve_info.get("non_tangent")
        and isinstance(chord_text, str)
    )
    positioned_by_chord = (
        tangent_delta is None
        and (stated_arc is None or is_spiral)
        and (isinstance(stated_radius, float) or is_spiral)
        and isinstance(chord_text, str)
        and isinstance(stated_chord, float)
        and stated_chord > 0.0
    )
    chord_exceeds_diameter = (
        positioned_by_chord
        and isinstance(stated_chord, float)
        and isinstance(stated_radius, float)
        and stated_chord > 2.0 * abs(stated_radius)
    )
    chord_positioned = False
    chord_azimuth = bearing_to_azimuth_fn(chord_text) if isinstance(chord_text, str) else None
    direction_conflicts_chord = bool(
        chord_azimuth is not None
        and raw_direction
        and not parsed_bearing
        and not is_due_cardinal
        and _CARDINAL_ONLY_PATTERN.fullmatch(raw_direction.strip())
        and cardinal_conflicts_bearing(raw_direction, chord_azimuth)
    )
    if (
        chord_only
        and isinstance(chord_text, str)
        and curve_info.get("direction") in ("left", "right")
        and tangent_delta is not None
    ):
        chord_positioned = chord_azimuth is not None and not direction_conflicts_chord

    return _CurvePositioning(
        distance_ft=distance_ft,
        chord_text=chord_text,
        chord_azimuth=chord_azimuth,
        chord_only=chord_only,
        chord_positioned=chord_positioned,
        positioned_by_chord=positioned_by_chord,
        tangent_and_chord=tangent_and_chord,
        is_spiral=is_spiral,
        stated_radius=stated_radius,
        stated_arc=stated_arc,
        stated_chord=stated_chord,
        direction_conflicts_chord=direction_conflicts_chord,
        chord_exceeds_diameter=chord_exceeds_diameter,
        arc_computed=False,
        length_not_determined=False,
    )


def _resolve_curve_distance(
    curve_info: dict[str, float | str | None],
    pos: _CurvePositioning,
) -> tuple[float | None, bool, bool]:
    """Return ``(distance_ft, arc_computed, length_not_determined)`` for a parsed call."""
    distance_ft = pos.distance_ft
    arc_length_ft = curve_info.get("arc_length_ft")
    delta_deg_val = curve_info.get("delta_deg")
    arc_computed = False
    if (
        not pos.is_spiral
        and curve_info.get("radius_ft") is None
        and isinstance(delta_deg_val, float)
        and isinstance(arc_length_ft, float)
        and arc_length_ft > 0.0
        and (delta_deg_val <= 0.0 or delta_deg_val > 360.0)
    ):
        raise ValueError(f"Curve delta angle out of range (0, 360]: {delta_deg_val}")
    if isinstance(arc_length_ft, float) and arc_length_ft > 0.0:
        distance_ft = arc_length_ft
    elif (
        curve_info.get("radius_ft") is not None
        and curve_info.get("delta_deg") is not None
        and not pos.is_spiral
        and (distance_ft is None or distance_ft <= 0.0)
    ):
        radius_ft = curve_info.get("radius_ft")
        delta_deg = curve_info.get("delta_deg")
        if isinstance(radius_ft, float) and isinstance(delta_deg, float):
            props = calculate_curve_properties(radius_ft, delta_deg=delta_deg)
        else:
            raise ValueError("Curve info missing numeric radius/delta")
        arc_length_ft = props["arc_length_ft"]
        if arc_length_ft is None:
            raise ValueError("Curve props missing arc length")
        if arc_length_ft > 0.0:
            distance_ft = arc_length_ft
            arc_computed = True
    elif pos.positioned_by_chord and isinstance(pos.stated_chord, float):
        distance_ft = pos.stated_chord

    length_not_determined = (
        distance_ft is not None
        and distance_ft <= 0.0
        and pos.is_spiral
        and pos.stated_arc is None
        and pos.stated_chord is None
    )
    if length_not_determined:
        distance_ft = None
    elif distance_ft is None or distance_ft <= 0.0:
        raise ValueError("Missing boundary course distance")

    return distance_ft, arc_computed, length_not_determined
