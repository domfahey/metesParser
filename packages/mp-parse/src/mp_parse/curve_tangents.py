"""Find a curve's stated tangent that no bearing pattern could read."""

from __future__ import annotations

import re
from typing import NamedTuple

from mp_bearing import due_cardinal_to_azimuth, parse_quadrant_bearing, quadrant_to_azimuth
from mp_models import (
    NEIGHBOUR_BEARING_NOT_COURSE_NOTE_PREFIX,
    NEIGHBOUR_BEARING_NOT_TANGENT_NOTE_PREFIX,
    UNREAD_TANGENT_BEARING_NOTE_PREFIX,
)

from .curve_extract import CURVE_KEYWORD_PATTERN, CURVE_WORD
from .dms_forms import (
    _BEARING_SHAPE,
    _DASHED_LABEL_BEFORE,
    _EW,
    _IDENTIFIER_BEFORE,
    _N,
    _course_bearing_spans,
    _ends_with,
    extract_direction,
)
from .pair_roles import _COURSE_DIRECTION_WORD, _ROLE_WINDOW, _compass_word
from .record_calls import _CONCAVITY_CLAUSE, _CourseBearing, _is_tie_or_adjoiner

# Any stated angle: a number with a degree mark or word, with the cardinals and
# minutes around it when stated, or an azimuth. Minute marks are deliberately open
# (OCR writes many), because an angle found here is reported, never converted.
_DEGREE_SIGN = r"(?:[\u00b0\u00ba\u02da]|(?i:degrees?|deg)(?![A-Za-z])\.?)"
_STATED_ANGLE = re.compile(
    rf"(?:(?<![A-Za-z0-9]){_N}\.?\s*\(?\s*|(?i:\bazimuth\s+(?:(?:of|is)\s+)?))?"
    rf"(?<![\d.])\d+(?:\.\d+)?\s*{_DEGREE_SIGN}"
    rf"(?:[^\w,;()]|\d|_|(?i:minutes?|min|seconds?|sec|and)(?![A-Za-z]))*"
    rf"(?:\)?\s*{_EW}(?![A-Za-z]))?"
    rf"|(?i:\bazimuth)\s+(?:(?i:of|is)\s+)?\d+(?:\.\d+)?"
)
# The curve's own angles: its delta, or its degree of curvature.
_CURVE_ANGLE_BEFORE = re.compile(
    r"(?:\b(?:delta|central\s+angle|included\s+angle)(?:\s+angle)?(?:\s*\((?:delta|D)\))?"
    r"|\bdegree\s+of\s+(?:curve|curvature)(?:\s*\(D\))?|(?<![\w.])D(?=\s*=))"
    r"\s*(?:of|is|being|[:=])?\s*\(?\s*$",
    re.IGNORECASE,
)
_TURNED_ANGLE_BEFORE = re.compile(r"\bangle\s*(?:of|is|being|[:=])?\s*$", re.IGNORECASE)
_TANGENT_LABEL_BEFORE = re.compile(
    r"\btangent(?:\s+(?:of\s+which|to\s+which|line|bearing|bears?|direction|azimuth|course))*"
    r"\s*(?:of|is|being|[:=])?\s*$",
    re.IGNORECASE,
)
_QUADRANT_SHAPED = re.compile(rf"{_N}(?![A-Za-z]).*{_EW}", re.DOTALL)
# "a 5\u00b0 curve" names the curve by its degree of curvature.
_CURVE_NAME_AFTER = re.compile(
    rf"\s*(?:(?:non-?\s?tangent|tangent|circular|simple|compound|reverse)\s+)*{CURVE_WORD}\b",
    re.IGNORECASE,
)


class _UnreadTangent(NamedTuple):
    """A curve's stated angle that was not read as its tangent."""

    text: str
    # Stated before the curve wording or labelled as the tangent, so a bearing read
    # elsewhere in the call is not this curve's tangent.
    states_tangent: bool


def _find_unread_tangent(text: str) -> _UnreadTangent | None:
    """Return the first angle in a curve's course text that should be its tangent but was not read.

    ``text`` is normalized course text whose chord and radial clauses are already removed. Every angle before the curve wording, or labelled as the tangent, counts
    in whatever notation it is written. Elsewhere only a quadrant-shaped bearing counts.
    Labels, the delta, the degree of curve, and a tie or adjoining line after the curve
    wording never do.
    An angle turned from another line counts only when no bearing is read before the curve.
    """
    read = [
        (start, end)
        for start, end in _course_bearing_spans(text)
        if _states_azimuth(text[start:end])
    ]
    curve_word = CURVE_KEYWORD_PATTERN.search(text)
    head_end = curve_word.start() if curve_word else len(text)
    read_in_head = any(start < head_end for start, _ in read)
    angles = sorted(
        (match.start(), -match.end())
        for pattern in (_STATED_ANGLE, _BEARING_SHAPE)
        for match in pattern.finditer(text)
    )
    elsewhere: str | None = None
    for start, negative_end in angles:
        end = -negative_end
        token = text[start:end].strip().rstrip("-. ")
        if any(start < read_end and read_start < end for read_start, read_end in read):
            continue
        before = text[max(0, start - _ROLE_WINDOW) : start]
        if _CURVE_ANGLE_BEFORE.search(before):
            continue
        if token[0].isdigit() and _CURVE_NAME_AFTER.match(text, end):
            continue
        if not re.search(_DEGREE_SIGN, token) and (
            _ends_with(_IDENTIFIER_BEFORE, text, start)
            or _ends_with(_DASHED_LABEL_BEFORE, text, start)
        ):
            continue
        if start < head_end:
            if not (read_in_head and _TURNED_ANGLE_BEFORE.search(before)):
                return _UnreadTangent(token, True)
        elif _TANGENT_LABEL_BEFORE.search(before):
            return _UnreadTangent(token, True)
        elif (
            elsewhere is None
            and _QUADRANT_SHAPED.fullmatch(token)
            and not _is_tie_or_adjoiner(text, start)
        ):
            elsewhere = token
    return _UnreadTangent(elsewhere, False) if elsewhere else None


def _states_azimuth(direction: str) -> bool:
    """Return True when ``direction`` is a complete quadrant or due bearing."""
    return bool(direction) and (
        parse_quadrant_bearing(direction) is not None
        or due_cardinal_to_azimuth(direction) is not None
    )


def _resolve_curve_tangent(
    direction: str, text: str, tie_directions: tuple[str, ...] = ()
) -> tuple[str, str | None]:
    """Return a curve's course direction and a blocking tangent note, if any.

    The direction is dropped when the deed states a tangent that was not read: the
    bearing found instead belongs to something else, such as an adjoining line. It is
    also dropped when it would come from a tie or adjoining line's bearing (ADR 0010),
    and the note names that bearing as the neighbour's, never as the curve's tangent.
    Either note blocks verification until an azimuth is supplied. ``text`` is the
    course text without its tie and adjoiner pairs; ``tie_directions`` are the
    directions those pairs state.
    """
    unread = _find_unread_tangent(text)
    if unread is not None:
        if not _states_azimuth(direction):
            return direction, f"{UNREAD_TANGENT_BEARING_NOTE_PREFIX}{unread.text!r}"
        if unread.states_tangent:
            return "", f"{UNREAD_TANGENT_BEARING_NOTE_PREFIX}{unread.text!r}"
    if _states_azimuth(direction) and (
        _matches_any(direction, tie_directions) or _read_from_tie_or_adjoiner(direction, text)
    ):
        return "", f"{NEIGHBOUR_BEARING_NOT_TANGENT_NOTE_PREFIX}{direction!r}"
    return direction, None


def _resolve_course_direction(course: _CourseBearing, *, is_curve: bool) -> tuple[str, str | None]:
    """Return the direction a course may keep and a blocking note, if any.

    A curve's tangent is resolved by ``_resolve_curve_tangent``. A straight course
    whose direction was read from a tie, adjoining or reference line's bearing
    (``_CourseBearing.borrowed``) loses it (ADR 0013): the bearing is the other
    line's. The course keeps a compass word of its own ("Northeasterly 100 feet to a
    pin, said pin being N 45 E ..."), which stays cardinal only. A bearing left once
    those pairs are removed is not taken instead: it may be another tie the parser
    does not recognise. The note quotes the bearing as the neighbour's.
    """
    if is_curve:
        return _resolve_curve_tangent(course.direction, course.distance_text, course.tie_directions)
    if not course.borrowed:
        return course.direction, None
    rest = _CONCAVITY_CLAUSE.sub(" ", course.distance_text)
    # A line or road name ("the south line of Smith") is not the course's direction.
    word = (
        None if _is_bearing_form(extract_direction(rest)) else _COURSE_DIRECTION_WORD.search(rest)
    )
    note = f"{NEIGHBOUR_BEARING_NOT_COURSE_NOTE_PREFIX}{course.direction!r}"
    return (_compass_word(word) if word else ""), note


def _is_bearing_form(direction: str) -> bool:
    """Return True for a quadrant, packed or due bearing, as opposed to a compass word."""
    return bool(_course_bearing_spans(direction))


def _azimuth_of(direction: str) -> float | None:
    """Return the azimuth a complete quadrant or due bearing states, else None."""
    quadrant = parse_quadrant_bearing(direction) if direction else None
    if quadrant is not None:
        return quadrant_to_azimuth(*quadrant)
    return due_cardinal_to_azimuth(direction) if direction else None


def _matches_any(direction: str, others: tuple[str, ...]) -> bool:
    """Return True when ``direction`` states the same azimuth as one of ``others``.

    Bearings are compared by value within one arcsecond, so "N 45°40'00\" E" and
    "N 45°40' E" are the same bearing.
    """
    azimuth = _azimuth_of(direction)
    if azimuth is None:
        return False
    for other in others:
        other_azimuth = _azimuth_of(other)
        if other_azimuth is not None:
            difference = abs(azimuth - other_azimuth) % 360
            if min(difference, 360 - difference) <= 1 / 3600:
                return True
    return False


def _read_from_tie_or_adjoiner(direction: str, text: str) -> bool:
    """Return True when ``direction`` is not read once tie and adjoiner pairs are removed."""
    return extract_direction(_CONCAVITY_CLAUSE.sub(" ", text)) != direction
