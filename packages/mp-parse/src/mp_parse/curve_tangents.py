"""Decide whether a curve's course bearing is its own stated tangent (ADRs 0009, 0010, 0012)."""

from __future__ import annotations

import re
from typing import NamedTuple

from mp_bearing import due_cardinal_to_azimuth, parse_quadrant_bearing, quadrant_to_azimuth
from mp_models import NEIGHBOUR_BEARING_NOT_TANGENT_NOTE_PREFIX, UNREAD_TANGENT_BEARING_NOTE_PREFIX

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
from .record_calls import (
    _CONCAVITY_CLAUSE,
    _ROLE_WINDOW,
    _CourseBearing,
    _is_tie_or_adjoiner,
    _names_another_tangent,
)
from .units import LENGTH_UNIT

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
# A bearing whose marks no pattern reads ("S 10*30' W", "S 1O\u00b030' W"): a north or
# south cardinal directly followed by a number that is not a length or a fraction,
# up to its east or west cardinal when one follows.
_GARBLED_BEARING = re.compile(
    rf"(?<![A-Za-z0-9]){_N}\.?\s*+\(?\s*+\d++(?:\.\d++)?"
    rf"(?!\.\d|\s*+\d*+\s*+[/\u2044\u00bc-\u00be\u2150-\u215e]|\s*+(?i:{LENGTH_UNIT}))"
    rf"(?:(?:[^A-Za-z,;]|[A-Za-z](?![A-Za-z])){{0,30}}?(?<![A-Za-z]){_EW}(?![A-Za-z]))?"
)
# Two numbers joined by a mark before an east or west cardinal ("5 10*30' W"): the
# first cardinal was itself misread.
_GARBLED_PAIR = re.compile(
    rf"(?<![\w.])\d++\s*+[^\w\s,;().\-]\s*+\d++[^A-Za-z,;()]{{0,12}}?{_EW}(?![A-Za-z])"
)
# A degree mark on a token no other pattern takes ("S IO\u00b030' W"), with its cardinals.
_DEGREE_MARK_TOKEN = re.compile(
    rf"(?:(?<![A-Za-z0-9]){_N}\.?\s{{0,3}})?[^\s,;()]{{0,20}}[\u00b0\u00ba\u02da][^\s,;()]{{0,20}}"
    rf"(?:\s{{0,3}}(?<![A-Za-z]){_EW}(?![A-Za-z]))?"
)
# A cardinal or a degree mark: beside a number it makes an angle, not a tangent length.
_CARDINAL_OR_DEGREE = re.compile(rf"(?<![A-Za-z])(?:{_N}|{_EW})(?![A-Za-z])|{_DEGREE_SIGN}")
_LABELLED_CLAUSE_WINDOW = 60
_ANGLE_PATTERNS = (
    _STATED_ANGLE,
    _BEARING_SHAPE,
    _GARBLED_BEARING,
    _GARBLED_PAIR,
    _DEGREE_MARK_TOKEN,
)
_LEADING_CARDINAL = re.compile(rf"{_N}(?![A-Za-z])")
_TRAILING_CARDINAL = re.compile(rf"{_EW}$")
_TURNED_ANGLE_BEFORE = re.compile(r"\bangle\s*(?:of|is|being|[:=])?\s*$", re.IGNORECASE)
_TANGENT_LABEL_BEFORE = re.compile(
    r"\btangent(?:\s+(?:of\s+which|to\s+which|line|bearing|bears?|direction|azimuth|course))*"
    r"\s*(?:of|is|being|[:=])?\s*$",
    re.IGNORECASE,
)
# A label that can only introduce the curve's own tangent bearing.
_TANGENT_LABEL = re.compile(
    r"\btangent\s++(?:line\s++)?(?:(?:bearing|direction|azimuth|course)(?:\s++(?:of|to)\s++which)?"
    r"|(?:of|to)\s++which(?=\s++(?:is|bears?|being)\b)|(?=bears?\b|is\b|being\b))"
    r"\s*+(?:(?:of|is|being|bears?)\b|[:=])?\s*+",
    re.IGNORECASE,
)
# The word "tangent" in the clause before a bearing, with its negation when it has one:
# "non", "not", "no" or "un" joined to it by any marks or spaces ("non\u2011tangent",
# "nontangent", "non/tangent"), or by "a" or "being" ("not a tangent", "not being tangent").
_TANGENT_WORD = re.compile(
    r"(?:\b(?P<negation>non|not|no|un)(?:[^A-Za-z0-9]*+|\s++(?:a|be|being)\s++)|\b)tangent\b",
    re.IGNORECASE,
)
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

    ``text`` is normalized course text whose chord and radial clauses are already
    removed. Every angle before the curve wording, or labelled as the tangent, counts
    in whatever notation it is written. Elsewhere an angle counts when it has the
    cardinals or marks of a bearing (``_is_part_of_a_bearing``).
    Labels, the delta, the degree of curve, and a tie or adjoining line after the curve
    wording never do.
    An angle turned from another line counts only when no bearing is read before the curve.
    """
    read = _read_bearing_spans(text)
    head_end = _head_end(text)
    read_in_head = any(start < head_end for start, _ in read)
    angles = sorted(
        (match.start(), -match.end())
        for pattern in _ANGLE_PATTERNS
        for match in pattern.finditer(text)
    )
    elsewhere: str | None = None
    examined_end = 0
    for start, negative_end in angles:
        end = -negative_end
        token = text[start:end].strip().rstrip("-. ")
        if any(start < read_end and read_start < end for read_start, read_end in read):
            continue
        if start < examined_end:
            continue  # part of a longer angle already examined, with that angle's role
        examined_end = end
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
            and _is_part_of_a_bearing(token)
            and not _is_tie_or_adjoiner(text, start)
        ):
            elsewhere = token
    return _UnreadTangent(elsewhere, False) if elsewhere else _unread_labelled_tangent(text, read)


def _is_part_of_a_bearing(token: str) -> bool:
    """Return True when an unread angle has the cardinals or marks of a bearing.

    Both cardinals, one cardinal beside a degree mark or word ("S 10\u00b030'",
    "10\u00b030' W"), or two marked numbers before an east or west cardinal.
    """
    lead = _LEADING_CARDINAL.match(token)
    trail = _TRAILING_CARDINAL.search(token)
    if lead and trail:
        return True
    if lead or trail:
        return bool(re.search(_DEGREE_SIGN, token) or _GARBLED_PAIR.fullmatch(token))
    return False


def _head_end(text: str) -> int:
    """Return where the curve wording starts: a bearing before it is the curve's tangent."""
    curve_word = CURVE_KEYWORD_PATTERN.search(text)
    return curve_word.start() if curve_word else len(text)


def _read_bearing_spans(text: str) -> list[tuple[int, int]]:
    """Return the spans of the course-form bearings in ``text`` that state an azimuth.

    An all-zero degree-sign decimal ("N 45.0000\u00b0 E") states one (ADR 0009).
    """
    return [
        (start, end)
        for start, end in _course_bearing_spans(text)
        if _states_azimuth(extract_direction(text[start:end]))
    ]


def _unread_labelled_tangent(text: str, read: list[tuple[int, int]]) -> _UnreadTangent | None:
    """Return a number stated under a tangent label that no bearing was read from."""
    for label in _TANGENT_LABEL.finditer(text, _head_end(text)):
        window = text[label.end() : label.end() + _LABELLED_CLAUSE_WINDOW]
        clause = re.split(r"[,;]", window, maxsplit=1)[0]
        end = label.end() + len(clause)
        if (
            re.search(r"\d", clause)
            and _CARDINAL_OR_DEGREE.search(clause)
            and not any(label.end() <= start < end for start, _ in read)
        ):
            return _UnreadTangent(clause.strip(), True)
    return None


def _stray_bearing(direction: str, text: str) -> str | None:
    """Return the bearing ``direction`` was read from when nothing marks it as the tangent.

    A curve's tangent is stated before the curve wording or, after it, in a clause that
    says "tangent" (and not "non-tangent" or "not tangent"). Chord, radial, tie and
    adjoiner bearings are already removed from ``text``, so any other bearing after the
    curve wording describes something the parser has not identified ("convex to
    N 45\u00b0 E", "radius point N 10\u00b0 E"). When the direction is no longer read
    once those are set aside, it was one of them, never the tangent.
    """
    text = _CONCAVITY_CLAUSE.sub(lambda match: " " * len(match.group(0)), text)
    head_end = _head_end(text)
    strays = [
        (start, end)
        for start, end in _course_bearing_spans(text)
        if start >= head_end and not _clause_says_tangent(text, start)
    ]
    if not strays:
        return None
    own = text
    for start, end in strays:
        own = own[:start] + " " * (end - start) + own[end:]
    return None if extract_direction(own) == direction else text[slice(*strays[0])]


def _clause_says_tangent(text: str, start: int) -> bool:
    """Return True when the clause before ``start`` says "tangent" without negating it.

    A tangent at the curve's end, or of another curve or object, does not count.
    """
    if _names_another_tangent(text, start):
        return False
    clause = re.split(r"[,;]", text[max(0, start - _ROLE_WINDOW) : start])[-1]
    return any(word.group("negation") is None for word in _TANGENT_WORD.finditer(clause))


def _conflicting_chord_bearing(chord_bearings: tuple[str, ...]) -> str | None:
    """Return a second chord bearing that does not restate the first, if any.

    "chord distance 49.48 feet, N 10\u00b0 E" reads as a chord bearing. When the chord
    bearing is already stated, a different one is a bearing of something else.
    """
    for other in chord_bearings[1:]:
        if not _matches_any(extract_direction(other), (extract_direction(chord_bearings[0]),)):
            return other
    return None


def _states_azimuth(direction: str) -> bool:
    """Return True when ``direction`` is a complete quadrant or due bearing."""
    return bool(direction) and (
        parse_quadrant_bearing(direction) is not None
        or due_cardinal_to_azimuth(direction) is not None
    )


def _resolve_curve_tangent(direction: str, course: _CourseBearing) -> tuple[str, str | None]:
    """Return a curve's course direction and a blocking tangent note, if any.

    The direction is kept only when it is the curve's own tangent and nothing else in
    the call states a bearing the parser could not place. It is dropped, with a note
    that blocks verification until an azimuth is supplied, when:

    - the call states an angle that was not read (ADR 0009), whether or not another
      bearing was read as the tangent;
    - a second, different chord bearing is stated (ADR 0012);
    - it would come from a tie or adjoining line's bearing (ADR 0010); that note names
      the bearing as the neighbour's, never as the curve's tangent;
    - it was read after the curve wording from a clause that does not say "tangent"
      (ADR 0012).

    ``course.distance_text`` is the course text without its tie and adjoiner pairs;
    ``course.tie_directions`` are the directions those pairs state.
    """
    text = course.distance_text
    kept = "" if _states_azimuth(direction) else direction
    unread = _find_unread_tangent(text)
    if unread is not None:
        return kept, f"{UNREAD_TANGENT_BEARING_NOTE_PREFIX}{unread.text!r}"
    chord = _conflicting_chord_bearing(course.chord_bearings)
    if chord is not None:
        return kept, f"{UNREAD_TANGENT_BEARING_NOTE_PREFIX}{chord!r}"
    if _states_azimuth(direction) and (
        _matches_any(direction, course.tie_directions)
        or _read_from_tie_or_adjoiner(direction, text)
    ):
        return "", f"{NEIGHBOUR_BEARING_NOT_TANGENT_NOTE_PREFIX}{direction!r}"
    stray = _stray_bearing(direction, text) if _states_azimuth(direction) else None
    if stray is not None:
        return "", f"{UNREAD_TANGENT_BEARING_NOTE_PREFIX}{stray!r}"
    return direction, None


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
