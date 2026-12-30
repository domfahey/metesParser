"""Record-call scanning, bearing/distance pair roles, and multi-course splitting."""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import lru_cache
from typing import NamedTuple

from mp_bearing import parse_quadrant_bearing
from mp_models import PARENTHETICAL_NOTE_PREFIX, RECORD_CALL_NOTE_PREFIX, split_notes

from .curve_extract import (
    _CHORD_PREFIX_PATTERN,
    _CLAUSE_END,
    _LENGTH_TOKEN,
    _RADIAL_PREFIX_PATTERN,
    CURVE_KEYWORD_PATTERN,
    _boundary_course_text,
    _describes_curve,
    _reference_bearing,
    _runs_along_radial,
    _without_reference_bearings,
    extract_curve_info,
)
from .dms_forms import (
    _DUE_COURSE_BEARING,
    PACKED_DMS_PATTERN,
    _course_bearing_spans,
    _normalize_bearing_forms,
    _normalize_bearing_segments,
    extract_direction,
)
from .metadata import (
    LENGTH_RUN,
    PASSING_PIECE,
    TIE_AFTER_PATTERN,
    TIE_BEFORE_PATTERN,
    VERBATIM_BEARING,
    bracket_groups,
    read_course_length,
    split_outside_brackets,
)
from .source_text import _split, _sub
from .text_boundaries import _trim_clause_tail
from .units import UNIT_TOKEN, VULGAR_FRACTIONS


class _CourseBearing(NamedTuple):
    """The course direction of one call: ``direction`` parses, ``text`` is the deed's."""

    direction: str
    text: str
    complete_courses: int = 0
    # The normalized course text without tie/adjoiner pairs, read for a straight
    # course's length (``read_course_length``).
    distance_text: str = ""
    # The directions those tie/adjoiner pairs state, never a curve's tangent (ADR 0010).
    tie_directions: tuple[str, ...] = ()
    # Every bearing a chord clause introduces, as written in the normalized text.
    chord_bearings: tuple[str, ...] = ()


class _PreparedCourse(NamedTuple):
    """Boundary course text normalized for bearing reading, with its verbatim candidates."""

    normalized: str
    candidates: list[str]
    normalized_candidates: list[str]
    chord_bearings: tuple[str, ...] = ()


def _prepare_course_text(
    call_text: str,
    curve_info: dict[str, float | str | None],
    *,
    normalize_segments: Callable[[list[str]], list[str]] | None = None,
) -> _PreparedCourse:
    """Prepare the text every course bearing reading uses.

    Corner witnesses are cut off, and the course text and its verbatim bearing
    candidates are normalized together in one pass. Chord and
    radial/radius-point/center clauses (with their bearings) are then removed, so
    only a bearing describing the course itself remains. On a straight course, a
    radial clause naming the line being run ("along a radial line bearing ...")
    states the course bearing and is kept; one describing the radius point of a
    curve reached at the end of the line is removed. ``curve_info`` is
    ``extract_curve_info(call_text)``.
    """
    keep_line_radial = not _describes_curve(curve_info)
    course_text = _boundary_course_text(call_text)
    candidates = _verbatim_candidates(course_text, keep_line_radial=keep_line_radial)
    norm_fn = normalize_segments if normalize_segments is not None else _normalize_bearing_segments
    normalized, *normalized_candidates = norm_fn([course_text, *candidates])
    chord_bearings = _chord_clause_bearings(normalized)
    normalized = _without_reference_bearings(normalized, _CHORD_PREFIX_PATTERN)
    normalized = _without_reference_bearings(
        normalized, _RADIAL_PREFIX_PATTERN, keep_line_radial=keep_line_radial
    )
    return _PreparedCourse(normalized, candidates, normalized_candidates, chord_bearings)


def _chord_clause_bearings(normalized: str) -> tuple[str, ...]:
    """Return what each chord clause in ``normalized`` states as its bearing.

    A clause whose bearing is not recognised is dropped whole from course reading
    (``_without_reference_bearings``), so its wording is returned when it holds a
    number: a second chord bearing, read or not, must not vanish (ADR 0012).
    """
    found = []
    for chord in _CHORD_PREFIX_PATTERN.finditer(normalized):
        bearing, clause_end = _reference_bearing(normalized, chord.end())
        clause = normalized[chord.end() : clause_end].strip()
        if bearing is not None:
            found.append(bearing.group(0))
        elif re.search(r"\d", clause):
            found.append(clause)
    return tuple(found)


_CONCAVITY_DIRECTION = r"(?:north|south)(?:[\s-]*(?:east|west))?|east|west|NE|NW|SE|SW|[NSEW]"
_CONCAVITY_CLAUSE = re.compile(
    rf"\b(?:concave[d]?(?:\s+(?:to|toward|towards|facing)\s+(?:the\s+)?)?"
    rf"|whose\s+concave\s+side\s+(?:faces|is\s+(?:to|toward|towards))\s+(?:the\s+)?)"
    rf"\s*(?:{_CONCAVITY_DIRECTION})(?:erly|wardly)?\b",
    re.IGNORECASE,
)


def _course_bearing(
    call_text: str,
    curve_info: dict[str, float | str | None],
    *,
    normalize_segments: Callable[[list[str]], list[str]] | None = None,
) -> _CourseBearing:
    """Return the course (tangent) direction stated in the boundary course text.

    ``call_text`` is the fragment's reading text (``_scan_record_calls``), so record
    calls are already blanked. The text is prepared by ``_prepare_course_text``.
    When the fragment states a complete boundary course, tie and adjoiner pairs
    (``_bearing_pairs``) are removed before extraction, so they never replace the
    course. ``curve_info`` is ``extract_curve_info(call_text)``, computed once by
    the caller.
    """
    prepared = _prepare_course_text(call_text, curve_info, normalize_segments=normalize_segments)
    pairs = _bearing_pairs(prepared.normalized, curve=_describes_curve(curve_info))
    courses = [pair for pair in pairs if pair.complete and pair.boundary]
    text = prepared.normalized
    others = [pair for pair in pairs if not pair.boundary]
    if courses:
        text = _without_pairs(text, others)
    # Concavity wording names the side of the curve's centre, never the travel direction.
    direction = extract_direction(_CONCAVITY_CLAUSE.sub(" ", text))
    return _CourseBearing(
        direction,
        _verbatim_course_direction(direction, prepared.candidates, prepared.normalized_candidates),
        len(courses),
        # Read with bearings normalized (a bearing's "30m" minutes is never a
        # length), without tie/adjoiner pairs, whose lengths are never course lengths.
        _without_pairs(prepared.normalized, others),
        tuple(extract_direction(prepared.normalized[pair.start : pair.end]) for pair in others),
        prepared.chord_bearings,
    )


def _verbatim_bearing_matches(
    course_text: str, *, keep_line_radial: bool = False
) -> list[re.Match[str]]:
    """Return the deed's bearings in ``course_text``, skipping chord/radial openers.

    With ``keep_line_radial``, the bearing of a radial line being run is kept.
    """
    excluded: set[int] = set()
    for prefix in (_CHORD_PREFIX_PATTERN, _RADIAL_PREFIX_PATTERN):
        for match in prefix.finditer(course_text):
            if (
                keep_line_radial
                and prefix is _RADIAL_PREFIX_PATTERN
                and _runs_along_radial(course_text, match.start())
            ):
                continue
            rest = course_text[match.end() :]
            clause_end = re.search(r"[,;]", rest)
            clause = rest[: clause_end.start()] if clause_end else rest
            reference = VERBATIM_BEARING.search(clause)
            if reference:
                excluded.add(match.end() + reference.start())
    return [m for m in VERBATIM_BEARING.finditer(course_text) if m.start() not in excluded]


def _verbatim_candidates(course_text: str, *, keep_line_radial: bool = False) -> list[str]:
    """Return the deed's bearings in ``course_text``, skipping chord/radial openers."""
    return [
        m.group(0)
        for m in _verbatim_bearing_matches(course_text, keep_line_radial=keep_line_radial)
    ]


def _verbatim_course_direction(
    direction: str, candidates: list[str], normalized_candidates: list[str]
) -> str:
    """Return the deed's own wording for the parsed course ``direction``.

    ``direction`` comes from normalized text and is used only for parsing. The
    first candidate whose normalized form equals it is returned verbatim; other
    directions (due/compass words, unparsed bearings) are returned unchanged.
    """
    if not parse_quadrant_bearing(direction):
        return direction
    for candidate, normalized in zip(candidates, normalized_candidates, strict=True):
        if extract_direction(normalized) == direction:
            return candidate
    return direction


class MultipleCoursesError(ValueError):
    """One call fragment states more than one complete boundary course."""


MULTIPLE_COURSES_ERROR = "fragment contains multiple courses"


_LEADING_ENUMERATOR = re.compile(r"^\s*(?:\((?:\d{1,3}|[A-Za-z])\)|\d{1,3}[.)])\s")
# Two courses written back to back ("N 45 E 100 feet S 45 W 100 feet", one per line
# before normalization): a course length followed, with only whitespace between,
# by the next course's bearing.
_JUXTAPOSED_COURSE_BOUNDARY = re.compile(
    rf"(?<=[\d{VULGAR_FRACTIONS}])(\s*{UNIT_TOKEN}\b\.?)\s+(?=(?:N|S|North|South)\.?\s*\d|due\s+(?:north|south|east|west)\b)",
    re.IGNORECASE,
)


_LATER_BEGINNING = re.compile(r"\b(?:BEGINNING|COMMENCING)\s+(?:at|on|in)\b", re.IGNORECASE)


def _boundary_course_reading(
    call_text: str,
    *,
    curve_info_fn: Callable[[str], dict[str, float | str | None]] | None = None,
    normalize_segments: Callable[[list[str]], list[str]] | None = None,
) -> tuple[int, bool]:
    """Return (complete boundary courses, has any course bearing) in one call fragment.

    The text is read exactly as for the course bearing (record calls blanked by
    ``_scan_record_calls``, then ``_prepare_course_text``), so a record call or a
    curve's chord or radial bearing and length never count as a second course.
    """
    reading = _scan_record_calls(call_text).reading
    get_curve = curve_info_fn if curve_info_fn is not None else extract_curve_info
    return _complete_courses(
        _prepare_course_text(
            reading, get_curve(reading), normalize_segments=normalize_segments
        ).normalized
    )


# --- Bearing + distance pair roles ----------------------------------------------------
# Only a BOUNDARY pair is a course. A TIE locates a point ("said pin being N 30 E
# 2 feet from a stone", "a point distant S 10 W 50 feet from a monument"); an
# ADJOINER pair describes a neighbouring line ("which line bears S 45 E 300 feet").
# Their wording stays in the call text; they are only excluded from course reading.
# Record calls never reach this reading: they are blanked first (``_scan_record_calls``).
_ROLE_WINDOW = 120
# Shared with the course-length roles (``read_course_length``). "... 2 feet
# from|of <object>" is applied only to a pair after the first: a fragment's first
# pair is its course unless a prefix marks it.
_TIE_BEFORE = TIE_BEFORE_PATTERN
_LENGTH_RUN = LENGTH_RUN
_TIE_AFTER = TIE_AFTER_PATTERN
_ADJOINER_BEFORE = re.compile(
    r"(?:(?<![A-Za-z])(?:which|said|whose)\s+line\s+|\bthe\s+line\s+of\s+[^,;()]{1,80}?\s+)"
    r"(?:bears?|bearing|runs?)\s+(?:of\s+)?$",
    re.IGNORECASE,
)


class _BearingPair(NamedTuple):
    """A course-form bearing, the length stated after it (if any) and its role."""

    start: int
    end: int  # end of its length, or of the bearing without one
    complete: bool
    boundary: bool


def _in_parentheses(text: str, position: int) -> bool:
    """Return True when ``position`` is inside a parenthetical or bracketed group."""
    opened = max(text.rfind("(", 0, position), text.rfind("[", 0, position))
    return opened > max(text.rfind(")", 0, position), text.rfind("]", 0, position))


# "the tangent of which is N 45 E", "the tangent bearing being N 45 E": "which is" and
# "being" here state the tangent of the curve a call describes, not a tie
# (``_states_own_tangent``). A bare "tangent being" stays a tie ("to the point of
# tangent being N 45 E 20 feet from a stone").
_OWN_TANGENT_BEFORE = re.compile(
    r"\btangent(?:\s+(?:line|bearing|direction|course))*\s+(?:of|to)\s+which\s+is\s*$"
    r"|\btangent\s+(?:bearing|direction|course)\s+(?:is|being)\s*$",
    re.IGNORECASE,
)


def _is_tie_or_adjoiner(text: str, start: int) -> bool:
    """Return True when the wording before ``start`` makes its pair a tie or adjoiner line."""
    before = text[max(0, start - _ROLE_WINDOW) : start]
    return bool(_ADJOINER_BEFORE.search(before) or _TIE_BEFORE.search(before))


# A tangent that is not the direction at the start of the curve a call describes: the
# tangent at the curve's end ("the forward tangent of which is", "the tangent at the
# P.T."), or one owned by something else ("the tangent of the adjoining curve",
# "Smith's tangent", "said stone having a tangent bearing of"). After "tangent of" only
# "which" and "said/the/this curve/arc" name the call's own curve.
_OTHER_TANGENT = re.compile(
    r"\b(?:forward|ahead|leaving|exit(?:ing)?|outgoing|departing|end(?:ing)?|terminal|final"
    r"|second|next|last|preceding|previous|following|adjoining|adjacent|other)\s+tangent\b"
    r"|\btangent\s+(?:ahead|forward|out)\b"
    r"|\btangent\b[^,;]*?\b(?:at|to)\s+(?:(?:the|its|said)\s+)?"
    r"(?:end|terminus|termination|p\.?\s?t\b|point\s+of\s+tangen(?:cy|t))"
    r"|\btangent(?:\s+(?:line|bearing|direction|course))*\s+of\s+"
    r"(?!which\b|(?:the|said|this)\s+(?:curve|arc)\b)[A-Za-z]"
    r"|['\u2019]s\s+tangent\b"
    r"|\b(?:said|the|a|an|that)\s+(?!curve\b|arc\b|right\b|left\b)[A-Za-z]+\s+having\s+an?\s+tangent\b",
    re.IGNORECASE,
)


def _names_another_tangent(text: str, start: int) -> bool:
    """Return True when the clause before ``start`` labels a tangent that is not the
    start tangent of the curve the call describes (``_OTHER_TANGENT``)."""
    clause = re.split(r"[,;]", text[max(0, start - _ROLE_WINDOW) : start])[-1]
    return bool(_OTHER_TANGENT.search(clause))


_DESTINATION = re.compile(r"\bto\s+(?:a|an|the|said|its)\s+(?!(?:right|left)\b)", re.IGNORECASE)
_DIRECT_LENGTH_GAP = re.compile(
    r"[\s,]*(?:(?:and|for|a\s+distance\s+of|distant)\s+)*", re.IGNORECASE
)


def _states_own_tangent(
    text: str, start: int, bearing_end: int, length: re.Match[str] | None
) -> bool:
    """Return True when the bearing at ``start`` is labelled as a curve's own tangent.

    A tangent bearing has no length. A length stated directly after the bearing, or
    one followed by tie wording ("20 feet from a stone"), makes the pair a tie. Once
    the call has named a destination ("to a point of reverse curve, the tangent of
    which is ...", "to a point on a curve ..., the tangent of which is ..."), "which"
    may be the point or the next curve, so the pair keeps its tie role.
    """
    if not _OWN_TANGENT_BEFORE.search(text[max(0, start - _ROLE_WINDOW) : start]):
        return False
    if _names_another_tangent(text, start):
        return False
    if _DESTINATION.search(_CONCAVITY_CLAUSE.sub(" ", text[:start])):
        return False
    if length is None:
        return True
    gap = text[bearing_end : length.start()]
    return not (
        _DIRECT_LENGTH_GAP.fullmatch(gap)
        or _TIE_AFTER.match(text[length.end() : length.end() + _ROLE_WINDOW])
    )


def _bearing_pairs(text: str, *, curve: bool = False) -> list[_BearingPair]:
    """Return every course-form bearing in normalized course text with its role.

    A pair is complete when a length follows the bearing before the next bearing.
    ``text`` has had its record calls (``_scan_record_calls``) and its chord and
    radial clauses removed. With ``curve``, the call describes a curve, whose own
    labelled tangent is not a tie (``_states_own_tangent``). A later BEGINNING/COMMENCING clause opens another
    description, whose bearings are ties to its point of beginning, so reading
    stops there.
    """
    preamble = _LATER_BEGINNING.search(text, 1)
    if preamble:
        text = text[: preamble.start()]
    bearings = _course_bearing_spans(text)
    ends = [start for start, _ in bearings[1:]] + [len(text)] if bearings else []
    pairs = []
    for index, ((start, bearing_end), segment_end) in enumerate(zip(bearings, ends, strict=True)):
        length = _LENGTH_TOKEN.search(text, bearing_end, segment_end)
        end = length.end() if length else bearing_end
        complete = length is not None
        own_tangent = curve and _states_own_tangent(text, start, bearing_end, length)
        boundary = (own_tangent or not _is_tie_or_adjoiner(text, start)) and (
            index == 0 or not (complete and _TIE_AFTER.match(text[end : end + _ROLE_WINDOW]))
        )
        pairs.append(_BearingPair(start, end, complete, boundary))
    return pairs


# --- Record calls ---------------------------------------------------------------------
# A RECORD call restates the course as an earlier deed, plan or record gave it: a
# bracketed group holding a course bearing or a labelled length ("(deed N 44 E)",
# "[N 44 E 99 feet deed]", "(recorded as 600.00 feet)"), or a pair or length
# labelled "(R)", "per deed" or "of record" beside the course's own value. Record
# calls are identified once per fragment (``_scan_record_calls``), before any
# bearing, tangent, chord, radial, length or curve element is read, and are blanked
# from the text every reading uses: a record value never becomes a course value, and
# a course that does not state a value itself fails closed (or stays cardinal only)
# under the usual rules. Their wording is kept verbatim in notes.
_RECORD_BEFORE = re.compile(
    r"(?<![A-Za-z])(?:per\s+(?:deed|record)|of\s+record|(?:(?:in|from|by|as\s+in)\s+(?:the\s+|said\s+)?"
    r"(?:prior|previous|former|earlier|original|old)\s+)?(?:deed|record)|[(\[]R[)\]])\s*[:=]?\s*$",
    re.IGNORECASE,
)
_RECORD_AFTER = re.compile(
    _LENGTH_RUN
    + r"(?:(?:per|by)\s+(?:deed|record)\b|of\s+record\b|(?P<mark>[(\[](?:R|record|deed)[)\]]))",
    re.IGNORECASE,
)
# A record mark straight after a bearing, before its length ("N 45 E (R) 100 feet").
_RECORD_MARK_AFTER = re.compile(r"\s*,?\s*[(\[](?:R|record|deed)[)\]]", re.IGNORECASE)
_MEASURED_AFTER = re.compile(r"\s*,?\s*[(\[](?:M|(?i:meas\.?|measured))[)\]]")
# Inside a bracketed group: a record word, or a trailing "R" ("(100 feet R)").
_GROUP_RECORD_WORD = re.compile(
    r"(?<![A-Za-z])(?:deeds?|rec|record(?:ed|s)?|formerly|(?:per|by)\s+(?:plan|plat|map|survey))"
    r"(?![A-Za-z])",
    re.IGNORECASE,
)
_GROUP_RECORD_LABEL = re.compile(r"(?<![A-Za-z])R\.?\s*$")
# One vocabulary for source labels: a plan, plat, map or survey word, or a lone "P"/"D",
# labelling a value at the end of the group ("(100 feet plan)", "(100 feet, plat)",
# "(100 feet P)") or opening it with a colon ("(plat: 100 feet)"). "see plan 12 feet"
# refers to a plan and is not a label.
_GROUP_SOURCE_LABEL = re.compile(
    r"(?<![A-Za-z])(?:plan|plat|map|survey|P|D)\.?\s*$|^\s*(?:plan|plat|map|survey)\s*[:=]",
    re.IGNORECASE,
)
_GROUP_SEE = re.compile(r"(?<![A-Za-z])see(?![A-Za-z])", re.IGNORECASE)
_GROUP_MEASURED_LABEL = re.compile(
    r"^\s*(?:M|(?i:meas\.?|measured))(?![A-Za-z])|(?<![A-Za-z])(?:M|(?i:meas\.?|measured))\s*$"
)
# A road width ("(formerly X Avenue - 100.00 feet wide)") is never a record call.
_GROUP_WIDTH = re.compile(r"(?<![A-Za-z])(?:wide|in\s+width)(?![A-Za-z])", re.IGNORECASE)
# The course's own direction word beside a labelled pair ("thence Northeasterly 100
# feet per deed N 44 E"): a compass word ending -erly/-ward(ly), a "due" direction,
# or a compass word opening the course. A line or road name ("the Westerly line of",
# "North Street") is not a direction.
_COURSE_DIRECTION_WORD = re.compile(
    r"(?:(?<![A-Za-z])(?:(?:north|south)(?:[\s-]*(?:east|west))?|east|west)"
    r"(?:erly|wardly|wards?)|\bdue\s+(?:north|south|east|west)"
    r"|(?:^|\bthence\b)\s*,?\s*(?:(?:north|south)(?:[\s-]*(?:east|west))?|east|west|N[EW]|S[EW]))"
    r"(?![A-Za-z])(?!\s+(?:lines?|sides?|corners?|boundary|edge|most|half|part|portion|end"
    r"|face|of|street|avenue|road|lane|drive)\b)",
    re.IGNORECASE,
)


class _RecordStatement(NamedTuple):
    """A bearing (with its length) or a lone length, labelled by the deed's wording."""

    start: int  # start of its wording: label, chord/radial opener or value
    end: int  # end of its wording: label, length or bearing
    length: tuple[int, int] | None
    kind: str  # "course", "chord" or "radial" for a bearing; "length" for a lone length
    label: str  # "record", "measured", "plain" or "other" (a tie or adjoiner line)


class _RecordScan(NamedTuple):
    """Course text with its record calls blanked, and their verbatim wording."""

    reading: str
    records: tuple[str, ...]
    # Each other bracketed group holding a length, verbatim, and whether it only
    # describes a feature (states no course-capable length: "(50 feet wide)").
    parentheticals: tuple[tuple[str, bool], ...] = ()
    # Spans of ``call_text`` that are not along/to wording: the course's own readings
    # (record calls, measured groups) and the alternative-length parentheticals, which
    # are kept in notes; ``along`` and ``to`` are built without them.
    drop_spans: tuple[tuple[int, int], ...] = ()


def _lengths_outside_bearings(text: str) -> list[re.Match[str]]:
    """Return the lengths in ``text`` that are not part of a bearing."""
    spans = [(m.start(), m.end()) for m in VERBATIM_BEARING.finditer(text)]
    return [
        token
        for token in _LENGTH_TOKEN.finditer(text)
        if not any(start <= token.start() < end for start, end in spans)
    ]


def _measured_labels(inner: str, lengths: list[re.Match[str]]) -> list[tuple[int, int]]:
    """Return the measured labels ("M", "meas.") in a group, never a metre unit."""
    return [
        label.span()
        for label in _GROUP_MEASURED_LABEL.finditer(inner)
        if not any(token.start() <= label.start() < token.end() for token in lengths)
    ]


def _states_course_bearing(text: str) -> bool:
    """Return True when ``text`` holds a course bearing in the deed's own wording.

    Quadrant (any form), packed and due bearings count; a chord or radial clause
    bearing does not. The text is not normalized: normalization runs once per call.
    """
    return bool(
        _verbatim_bearing_matches(text, keep_line_radial=True)
        or PACKED_DMS_PATTERN.search(text)
        or _DUE_COURSE_BEARING.search(text)
    )


def _group_role(inner: str) -> str | None:
    """Return "record", "measured" or None for a bracketed group's inner text.

    A group holding a course bearing (quadrant, packed or due) restates the course
    (record) unless it is labelled measured; a group holding only lengths is a record
    call when a record word or a trailing "R" labels it, never a width. A chord or
    radial bearing is not a course bearing.
    """
    has_bearing = _states_course_bearing(inner)
    lengths = _lengths_outside_bearings(inner)
    if not (has_bearing or lengths):
        return None
    record = bool(
        _GROUP_RECORD_WORD.search(inner)
        or _GROUP_RECORD_LABEL.search(inner)
        or (_GROUP_SOURCE_LABEL.search(inner) and not _GROUP_SEE.search(inner))
    )
    if not record and _measured_labels(inner, lengths):
        return "measured"
    if has_bearing or (lengths and record and not _GROUP_WIDTH.search(inner)):
        return "record"
    return None


def _blank(text: str, start: int, end: int) -> str:
    """Replace ``text[start:end]`` with spaces, keeping every position."""
    return text[:start] + " " * (end - start) + text[end:]


def _reference_openers(text: str) -> dict[int, tuple[str, int]]:
    """Return bearing start -> (kind, opener start) for chord and radial clause bearings.

    A radial line being run ("along a radial line bearing ...") is the course itself.
    """
    openers: dict[int, tuple[str, int]] = {}
    for kind, prefix in (("chord", _CHORD_PREFIX_PATTERN), ("radial", _RADIAL_PREFIX_PATTERN)):
        for match in prefix.finditer(text):
            if kind == "radial" and _runs_along_radial(text, match.start()):
                continue
            clause_end = _CLAUSE_END.search(text, match.end())
            stop = clause_end.start() if clause_end else len(text)
            reference = VERBATIM_BEARING.search(text, match.end(), stop)
            if reference:
                openers.setdefault(reference.start(), (kind, match.start()))
    return openers


def _record_label_after(
    text: str, end: int, next_bearing: int | None, *, mark_only: bool = False
) -> int | None:
    """Return the end of a record label describing the value that ends at ``end``.

    A word label running straight into the next bearing ("... 100 feet, per record
    N ...") introduces that bearing and does not describe the value before it.
    """
    suffix = _RECORD_AFTER.match(text[end : end + _ROLE_WINDOW])
    if not suffix or (mark_only and not suffix.group("mark")):
        return None
    if suffix.group("mark") or next_bearing is None:
        return end + suffix.end()
    return end + suffix.end() if text[end + suffix.end() : next_bearing].strip() else None


def _record_statements(text: str, limit: int) -> list[_RecordStatement]:
    """Return the bearings and labelled lone lengths of ``text`` before ``limit``.

    ``text`` has its record groups blanked. A bearing's length is the first length
    before the next bearing; its label is a record label before it or after its
    length ("(R)", "per deed", "of record"; "being ... of record" is a record call,
    not a tie), a tie or adjoiner prefix ("other"), a measured label after it
    ("(M)"), or none ("plain").
    """
    bearings = list(VERBATIM_BEARING.finditer(text, 0, limit))
    openers = _reference_openers(text[:limit])
    statements: list[_RecordStatement] = []
    pair_lengths: set[int] = set()
    first_course = True
    for index, bearing in enumerate(bearings):
        next_bearing = bearings[index + 1].start() if index + 1 < len(bearings) else None
        kind, start = openers.get(bearing.start(), ("course", bearing.start()))
        length = _LENGTH_TOKEN.search(text, bearing.end(), next_bearing or limit)
        end = length.end() if length else bearing.end()
        if length:
            pair_lengths.add(length.start())
        before = text[max(0, start - _ROLE_WINDOW) : start]
        label = "plain"
        record_before = _RECORD_BEFORE.search(before)
        if record_before and statements and record_before.group(0).lstrip()[:1] in ("(", "["):
            # "N 45 W (R) N 45 10 W (M)", "N 45 W 100 feet (R) N 45 10 W (M)": a mark that
            # ends the previous record statement labels it, not this bearing.
            previous = statements[-1]
            if (
                previous.label == "record"
                and text[: previous.end].rstrip().endswith((")", "]"))
                and not text[previous.end : start].strip()
            ):
                record_before = None
        record_after = _record_label_after(text, end, next_bearing, mark_only=length is None)
        measured = _MEASURED_AFTER.match(text, end)
        record_mark = _RECORD_MARK_AFTER.match(text, bearing.end())
        if record_before:
            label, start = "record", start - (len(before) - record_before.start())
        elif record_mark and record_after is None:
            label, end = "record", record_mark.end()
        elif record_after is not None:
            label, end = "record", record_after
        elif kind == "course" and _is_tie_or_adjoiner(text, start):
            label = "other"
        elif measured:
            label, end = "measured", measured.end()
        elif (
            kind == "course"
            and not first_course
            and length
            and _TIE_AFTER.match(text[end : end + _ROLE_WINDOW])
        ):
            label = "other"
        first_course = first_course and kind != "course"
        statements.append(
            _RecordStatement(start, end, length.span() if length else None, kind, label)
        )
    for token in _lengths_outside_bearings(text[:limit]):
        if token.start() in pair_lengths or _in_parentheses(text, token.start()):
            continue
        following = next((b.start() for b in bearings if b.start() >= token.end()), None)
        record_after = _record_label_after(text, token.end(), following)
        measured = _MEASURED_AFTER.match(text, token.end())
        if record_after is not None:
            statements.append(
                _RecordStatement(token.start(), record_after, token.span(), "length", "record")
            )
        elif measured:
            statements.append(
                _RecordStatement(token.start(), measured.end(), token.span(), "length", "measured")
            )
    return statements


def _states_own_direction(text: str, limit: int, records: list[_RecordStatement]) -> bool:
    """Return True when ``text`` states a course direction word outside ``records``."""
    for record in records:
        text = _blank(text, record.start, record.end)
    for start, end, _closed in bracket_groups(text):
        text = _blank(text, start, end)
    text = _CONCAVITY_CLAUSE.sub(lambda m: " " * len(m.group(0)), text[:limit])
    return bool(_COURSE_DIRECTION_WORD.search(text))


def _record_spans(
    text: str, limit: int, statements: list[_RecordStatement]
) -> list[tuple[int, int]]:
    """Return the spans of the labelled statements that are record calls.

    A record-labelled bearing is a record call beside another bearing of the same
    kind (course, chord or radial) that is unlabelled or measured; a record-labelled
    course bearing also beside the course's own direction word. A fragment's only
    labelled bearing is its course ("N 45 E 100 feet (R)"), except that beside a
    measured length its length alone is the record call ("100 feet (R) (100.05 feet
    M)"). A record-labelled lone length is a record call beside an unlabelled or
    measured course length.
    """
    spans: list[tuple[int, int]] = []
    measured_length = any(s.kind == "length" and s.label == "measured" for s in statements)
    for kind in ("course", "chord", "radial"):
        records = [s for s in statements if s.kind == kind and s.label == "record"]
        if not records:
            continue
        rivals = [s for s in statements if s.kind == kind and s.label in ("plain", "measured")]
        if rivals or (kind == "course" and _states_own_direction(text, limit, records)):
            # "N 45 E (R) 100.5 feet (M) N 46 E 100 feet": beside a rival with its
            # own length, the length after the mark is the record's, not the course's.
            rival_length = any(s.length for s in rivals)
            spans.extend(
                (
                    s.start,
                    s.length[1] if rival_length and s.length and s.length[0] >= s.end else s.end,
                )
                for s in records
            )
        elif kind == "course" and measured_length:
            spans.extend((s.length[0], s.end) for s in records if s.length)
    course_length = measured_length or any(
        s.kind == "course" and s.label in ("plain", "measured") and s.length for s in statements
    )
    if course_length:
        spans.extend(
            (s.start, s.end) for s in statements if s.kind == "length" and s.label == "record"
        )
    return spans


def _scan_record_calls(call_text: str) -> _RecordScan:
    return _scan_normalized_record_calls(str(call_text))


@lru_cache(maxsize=4096)
def _scan_normalized_record_calls(call_text: str) -> _RecordScan:
    """Identify the record calls of one course fragment before anything is read from it.

    Bracketed groups are found nested-aware: a record group (``_group_role``) is
    blanked whole; a measured group keeps its values and loses only its brackets
    and label. Labelled bearings and lone lengths outside groups are then read
    (``_record_statements``) and the record calls among them blanked
    (``_record_spans``). ``reading`` keeps every position of ``call_text``, so
    along/to and every other verbatim field still come from ``call_text``; bearing,
    tangent, chord, radial, length and curve elements are read only from
    ``reading``. ``records`` is each record call's wording, verbatim, in order.
    """
    course_text = _boundary_course_text(call_text)
    text = course_text
    spans: list[tuple[int, int]] = []
    measured_groups: list[tuple[int, int]] = []
    parentheticals: list[tuple[str, bool]] = []
    alternatives: list[tuple[int, int]] = []
    for start, end, closed in bracket_groups(course_text):
        inner_start = start + 1
        inner = course_text[inner_start : end - 1 if closed else end]
        role = _group_role(inner)
        if role is None and _lengths_outside_bearings(inner):
            stated = read_course_length(inner)
            describes = stated.value == 0.0 and not stated.ambiguous
            parentheticals.append((call_text[start:end].strip(), describes))
            if not describes:
                # An alternative length is noted verbatim, so it is not along/to wording.
                alternatives.append((start, end))
        if role == "record":
            spans.append((start, end))
            text = _blank(text, start, end)
        elif role == "measured":
            text = _blank(text, start, inner_start)
            if closed:
                text = _blank(text, end - 1, end)
            for label_start, label_end in _measured_labels(inner, _lengths_outside_bearings(inner)):
                text = _blank(text, inner_start + label_start, inner_start + label_end)
            measured_groups.append((start, end))
    preamble = _LATER_BEGINNING.search(text, 1)
    limit = preamble.start() if preamble else len(text)
    statements = [
        statement._replace(label="measured")
        if statement.label == "plain"
        and any(start <= statement.start < end for start, end in measured_groups)
        else statement
        for statement in _record_statements(text, limit)
    ]
    statements += [
        _RecordStatement(token.start(), token.end(), token.span(), "length", "measured")
        for start, end in measured_groups
        for token in _lengths_outside_bearings(text[:end])
        if token.start() >= start and not any(s.length == token.span() for s in statements)
    ]
    labelled = _record_spans(text, limit, statements)
    for start, end in labelled:
        text = _blank(text, start, end)
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans + labelled):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    records = tuple(call_text[start:end].strip() for start, end in merged)
    return _RecordScan(
        text + call_text[len(course_text) :],
        records,
        tuple(parentheticals),
        tuple(sorted(merged + measured_groups + alternatives)),
    )


def _parenthetical_notes(
    parentheticals: tuple[tuple[str, bool], ...],
    along: str | None,
    to: str | None,
    passing: tuple[str, ...] = (),
) -> list[str]:
    """Return the notes keeping each bracketed non-record length verbatim.

    A bracketed length that is not a record or measured call is never read as the
    course length (``_length_role``), so it must not vanish: an alternative length
    ("(calculated 101 feet)", "(see plan 12 feet)") is always noted; a description
    that states no course-capable length ("(50 feet wide)", "(crossing a 10 foot
    easement)") is noted only when the along/to wording does not keep it verbatim.
    """
    kept = " ".join(field for field in (along, to) if field)
    return [
        PARENTHETICAL_NOTE_PREFIX + wording
        for wording, describes in parentheticals
        # A bracketed passing call is noted once, as the passing call.
        if wording[1:-1].strip(" ,;.") not in passing and not (describes and wording in kept)
    ]


def _noted_record_calls(notes: str | None) -> list[str]:
    """Return the record-call wording kept in ``notes``, in order, wherever noted."""
    return [
        part[len(RECORD_CALL_NOTE_PREFIX) :]
        for part in split_notes(notes)
        if part.startswith(RECORD_CALL_NOTE_PREFIX)
    ]


def _without_pairs(text: str, pairs: list[_BearingPair]) -> str:
    """Blank out ``pairs`` (bearing through length) in ``text``."""
    for pair in reversed(pairs):
        text = text[: pair.start] + " " + text[pair.end :]
    return text


def _complete_courses(text: str) -> tuple[int, bool]:
    """Return (complete boundary courses, has any course bearing) in normalized text.

    A complete course is a complete boundary pair (``_bearing_pairs``): a
    course-form bearing and its length that are not a tie or adjoiner call.
    """
    pairs = _bearing_pairs(text)
    return sum(1 for pair in pairs if pair.complete and pair.boundary), bool(pairs)


_THENCE_SEPARATOR = re.compile(r"(?<=\S)\s+(?=THENCE\b)|,\s*(?=thence\b)", re.IGNORECASE)


def _course_segments(call_text: str) -> list[str]:
    """Cut a fragment at ';' and at a later THENCE into its candidate course segments."""
    pieces: list[str] = []
    for chunk in split_outside_brackets(call_text):
        pieces.extend(_split(_THENCE_SEPARATOR, chunk))
    return [piece.strip() for piece in pieces if piece.strip()]


def _is_curve_segment(
    segment: str,
    *,
    curve_info_fn: Callable[[str], dict[str, float | str | None]] | None = None,
) -> bool:
    """Return True when a segment states a curve's own direction, radius, or delta+arc."""
    get_curve = curve_info_fn if curve_info_fn is not None else extract_curve_info
    info = get_curve(segment)
    return (
        info.get("direction") in ("left", "right")
        or info.get("radius_ft") is not None
        or (info.get("delta_deg") is not None and info.get("arc_length_ft") is not None)
    )


def _segment_course_count(
    segment: str,
    *,
    curve_info_fn: Callable[[str], dict[str, float | str | None]] | None = None,
    normalize_segments: Callable[[list[str]], list[str]] | None = None,
) -> int:
    """Complete courses in one segment: a curve counts as one even without a bearing."""
    complete = _boundary_course_reading(
        segment, curve_info_fn=curve_info_fn, normalize_segments=normalize_segments
    )[0]
    return max(complete, 1) if _is_curve_segment(segment, curve_info_fn=curve_info_fn) else complete


def _has_second_course(
    call_text: str,
    *,
    curve_info_fn: Callable[[str], dict[str, float | str | None]] | None = None,
    normalize_segments: Callable[[list[str]], list[str]] | None = None,
) -> bool:
    """Return True when a curve fragment also holds a separate complete course.

    A curve states no bearing of its own course, so the bearing of a following
    straight course (a complete bearing and length in a segment without curve
    wording) or a further THENCE curve must not be read as its tangent.
    """
    segments = _course_segments(call_text)
    if len(segments) < 2:
        return False
    curves = [
        segment for segment in segments if _is_curve_segment(segment, curve_info_fn=curve_info_fn)
    ]
    if not curves:
        return False
    if any(
        not CURVE_KEYWORD_PATTERN.search(segment)
        and _boundary_course_reading(
            segment, curve_info_fn=curve_info_fn, normalize_segments=normalize_segments
        )[0]
        >= 1
        for segment in segments
    ):
        return True
    return sum(1 for segment in curves[1:] if re.match(r"thence\b", segment, re.I)) >= 1


def _split_juxtaposed_courses(segment: str) -> list[str]:
    """Split ``segment`` where one course's length runs straight into the next bearing.

    Only bare courses split: every piece must state exactly one length, so a
    length belonging to a tie ("distant 10 feet S 27 E running ... 158 feet") is
    never taken for the end of a course.
    """
    pieces = []
    start = 0
    for boundary in _JUXTAPOSED_COURSE_BOUNDARY.finditer(segment):
        pieces.append(segment[start : boundary.end(1)])
        start = boundary.end()
    pieces.append(segment[start:])
    if len(pieces) > 1 and any(_length_count(piece) != 1 for piece in pieces):
        return [segment]
    return pieces


def _length_count(text: str) -> int:
    """Lengths stated in ``text`` outside its bearings."""
    normalized = _normalize_bearing_forms(text)
    bearings = _course_bearing_spans(normalized)
    return sum(
        1
        for token in _LENGTH_TOKEN.finditer(normalized)
        if not any(start <= token.start() < end for start, end in bearings)
    )


def _split_multi_course_fragment(
    call_text: str,
    *,
    curve_info_fn: Callable[[str], dict[str, float | str | None]] | None = None,
    normalize_segments: Callable[[list[str]], list[str]] | None = None,
) -> list[str]:
    """Split a fragment holding several complete courses when that is safe.

    Called only for a fragment ``_extract_call`` rejected with
    ``MultipleCoursesError``. Pieces are cut at ';' and where one course's length runs straight into the
    next bearing (``_JUXTAPOSED_COURSE_BOUNDARY``). Safe means every piece is
    itself exactly one complete course, apart from
    pieces with no bearing and no length (descriptive wording) and passing calls
    with no bearing, both kept with the course before it. A piece opening with an enumerator the course-list
    detector did not accept (out of sequence), or one with a bearing but no
    complete course, is never split off; the fragment is then returned whole and
    stays rejected.
    """
    segments = [
        piece
        for segment in _course_segments(call_text)
        for piece in _split_juxtaposed_courses(segment)
    ]
    pieces: list[str] = []
    pending = ""  # descriptive wording before the first course
    for segment in segments:
        if not segment.strip():
            continue
        complete, has_bearing = _boundary_course_reading(
            segment, curve_info_fn=curve_info_fn, normalize_segments=normalize_segments
        )
        complete = _segment_course_count(
            segment, curve_info_fn=curve_info_fn, normalize_segments=normalize_segments
        )
        # Descriptive wording, or a passing call ("; passing a pipe at 30 feet"),
        # stays with the course before it.
        passing = PASSING_PIECE.match(segment) is not None
        if complete == 0 and not has_bearing and (passing or not _LENGTH_TOKEN.search(segment)):
            if passing and not pieces:
                return [call_text]
            if pieces:
                pieces[-1] += ";" + segment
            else:
                pending += segment + ";"
            continue
        if complete != 1 or _LEADING_ENUMERATOR.match(segment):
            return [call_text]
        pieces.append(pending + segment if not pieces else segment.strip())
        pending = ""
    return [piece.strip() for piece in pieces] if len(pieces) >= 2 else [call_text]


def _adjoiner_wording(along: str, course_direction: str, records: tuple[str, ...] = ()) -> str:
    """Return ``along`` without the course's own bearing.

    ``along`` is the deed's wording after "along"; on a straight course it can
    run on into the course itself ("Main Street (50 feet wide) N 45 E 100 feet").
    The course's own length has already left it whole (``extract_course_clause``
    with ``trim_course_length``: the span the course-length reading selects); the
    course's own verbatim bearing is removed here. Everything else, parentheticals
    and record calls (``records``) included, stays as written.
    """
    # Record wording is never taken for the course's own bearing.
    located = along
    for record in records:
        position = located.find(record)
        if position >= 0:
            located = _blank(located, position, position + len(record))
    if course_direction:
        position = located.find(course_direction)
        while position >= 0 and _in_parentheses(along, position):
            position = located.find(course_direction, position + 1)
        if position >= 0:
            along = _blank(along, position, position + len(course_direction))
    return _trim_clause_tail(_sub(r"\s{2,}", " ", along).lstrip(" ,;."))
