"""Stated curve angles: every one is read whole or reported as an error."""

from __future__ import annotations

import re
from bisect import bisect_left
from typing import NamedTuple

from mp_bearing import QUADRANT_PATTERN

from .dms_forms import _BEARING_SHAPE, PACKED_DMS_PATTERN
from .numbers import COMMA_NUMBER, parse_comma_number
from .units import LENGTH_UNIT, NUMERIC_DASHES, VULGAR_FRACTIONS

# --- One angle: degrees, then optional minutes and seconds in marks or words ---------
_DEGREE = r"(?:[\u00b0\u00ba\u02da]|degrees?\b|degs?\b\.?)"
_MINUTE_MARK = r"(?:'(?!')|\u2019(?!\u2019)|\u2032(?!\u2032))"
_MINUTE_WORD = r"(?:minutes?\b|mins?\b\.?)"
_SECOND_MARK = r"(?:\"|\u201d|\u2033|''|\u2019\u2019|\u2032\u2032)"
_SECOND_WORD = r"(?:seconds?\b|secs?\b\.?)"
_SECOND = rf"(?:{_SECOND_MARK}|{_SECOND_WORD})"
_COMPONENT = r"(\d+(?:,\d+)*(?:\.\d+)?)(?![\d.,]*\d)"
_DASH = rf"[{NUMERIC_DASHES}\u2212]"
_JOINER = rf"\s*+(?:(?:,|{_DASH})\s*+)?(?:(?:and\b|&)\s*+)?"

_ANGLE_DEGREES = re.compile(rf"({COMMA_NUMBER})\s*+{_DEGREE}", re.IGNORECASE)
# A foot mark after a comma or "and" may be a length ("45\u00b0, 100' to a pin"), so
# marked minutes follow the degrees directly or after a dash.
_ANGLE_MINUTES = re.compile(
    rf"\s*+(?:{_DASH}\s*+)?{_COMPONENT}\s*+{_MINUTE_MARK}|{_JOINER}{_COMPONENT}\s*+{_MINUTE_WORD}",
    re.IGNORECASE,
)
# Behind a comma or "and" a double mark may be inches: '90\u00b000', 6" iron pipe'. It is
# seconds only when the clause ends or moves on after it, inches only when it sizes a
# monument, and anything else is unread.
_CLAUSE_WORD = (
    r"(?:to|and|or|an?|the|said|with|having|for|along|on|in|at|by|from|of|as|per|through|being"
    r"|whose|which|thence|concave|curving|turning|bearing|radius|arc|chord|tangent|delta|central"
    r"|distance|length|left|right|north\w*|south\w*|east\w*|west\w*|[nsew])\b"
)
_MONUMENT_WORD = (
    r"(?:iron|steel|concrete|brass|copper|alumini?um|metal|wood(?:en)?|pvc|plastic|galvanized"
    r"|capped|square|round|dia(?:meter)?|pipes?|pins?|rods?|rebars?|bars?|stakes?|nails?|spikes?"
    r"|bolts?|posts?|caps?|monuments?|stones?|trees?|oak|maple|pine|elm|ash|hickory|cedar|walnut"
    r"|poplar|birch|beech|gum|cypress|locust|cherry|sycamore|spruce|fir|hemlock|chestnut|willow)\b"
)
_INCHES = (
    rf"(?:\d{{1,2}}[\s-]{{1,3}})?(?:[1-5]?\d(?:\.\d+)?|\d{{1,2}}[/\u2044]\d{{1,2}})"
    rf"\s*[{VULGAR_FRACTIONS}]?\s*{_SECOND_MARK}[\s-]{{0,3}}"
    rf"(?:(?!{_CLAUSE_WORD})[^\s,;]{{1,20}}\s{{1,3}}){{0,3}}{_MONUMENT_WORD}"
)
_ANGLE_SECONDS = re.compile(
    rf"(?:\s*+(?:{_DASH}\s*+)?{_COMPONENT}\s*+{_SECOND_MARK}"
    rf"|{_JOINER}{_COMPONENT}\s*+{_SECOND_WORD}"
    rf"|{_JOINER}{_COMPONENT}\s*+{_SECOND_MARK}(?=\s*+(?:$|[^\w\s]|{_CLAUSE_WORD})))",
    re.IGNORECASE,
)
# With no minutes, seconds must follow directly: '90\u00b0, 6" pipe' may be inches.
_ADJACENT_SECONDS = re.compile(rf"\s*+{_COMPONENT}\s*+{_SECOND}", re.IGNORECASE)

# What follows a read angle is never another part of it: a component behind any other
# punctuation, a number that is no length, worded minutes or seconds, or a second angle.
_SEPARATOR = r"[^\w;]{0,8}(?:(?:and|also|or|plus|with)\b[^\w;]{0,8}){0,2}"
_ANY_NUMBER = rf"\d[\d.,/\u2044\s{VULGAR_FRACTIONS}]{{0,12}}"
_SECOND_ANGLE = rf"{_SEPARATOR}{_ANY_NUMBER}{_DEGREE}"
_REST_NUMBER = rf"\d[\d.,]*+(?:(?:\s*-\s*|\s+)\d+[/\u2044]\d+|\s*[{VULGAR_FRACTIONS}])?+\s*"
_WORDED_PART = (
    rf"{_JOINER}[^\s,;-]{{1,20}}(?:[\s-]{{1,3}}[^\s,;-]{{1,20}})?"
    r"\s{0,3}(?:minutes?|mins?|seconds|secs?(?!\.?\s*\d))\b"
)
# Scanned or abbreviated seconds are recognised here even where they are not read.
_SECOND_LIKE = (
    r"(?:[\"\u201c\u201d\u201f\u2033\u02ba\u02dd\u2036]|['\u2018\u2019\u201b\u2032\u00b4`]{2}"
    r"|sec(?!tion)\w*|s\b)"
)
_UNREAD_SECONDS = rf"{_SEPARATOR}(?!{_INCHES}){_ANY_NUMBER}{_SECOND_LIKE}"
# Before any minutes are read, a foot mark is a minute mark: only a unit word makes a
# length, and one or two whole digits after punctuation may be either, so they block.
_UNREAD_AFTER_DEGREES = re.compile(
    rf"\d|\s+(?!{_REST_NUMBER}(?!['\u2032]){LENGTH_UNIT})\d|{_WORDED_PART}"
    rf"|{_SEPARATOR}{_ANY_NUMBER}{_SECOND_LIKE}|{_SEPARATOR}\d{{1,2}}\s*(?:{_MINUTE_MARK}|{_MINUTE_WORD})|{_SECOND_ANGLE}",
    re.IGNORECASE,
)
_UNREAD_AFTER_MINUTES = re.compile(
    rf"\d|\s+(?!{_REST_NUMBER}{LENGTH_UNIT})\d|{_WORDED_PART}|{_UNREAD_SECONDS}|{_SECOND_ANGLE}",
    re.IGNORECASE,
)
_UNREAD_AFTER_SECONDS = re.compile(_SECOND_ANGLE, re.IGNORECASE)


class _Angle(NamedTuple):
    """One angle as written: its components, where it ends, and why it is unusable."""

    parts: tuple[str, str | None, str | None]
    end: int
    error: str | None

    @property
    def degrees(self) -> float:
        return sum(
            parse_comma_number(part) / divisor
            for part, divisor in zip(self.parts, (1.0, 60.0, 3600.0), strict=True)
            if part
        )


def _read_angle(text: str, start: int) -> _Angle | None:
    """Read the angle that starts exactly at ``start``, or None when none does."""
    degrees = _ANGLE_DEGREES.match(text, start)
    if degrees is None:
        return None
    end = degrees.end()
    unread = _UNREAD_AFTER_DEGREES
    minutes = seconds = None
    match = _ANGLE_MINUTES.match(text, end)
    if match:
        minutes, end, unread = match.group(1) or match.group(2), match.end(), _UNREAD_AFTER_MINUTES
    match = (_ANGLE_SECONDS if minutes else _ADJACENT_SECONDS).match(text, end)
    if match:
        seconds, end = match.group(match.lastindex or 1), match.end()
        unread = _UNREAD_AFTER_SECONDS
    error = next(
        (
            f"{part!r} is not below 60"
            for part in (minutes, seconds)
            if part and parse_comma_number(part) >= 60
        ),
        None,
    )
    rest = unread.match(text, end)
    if error is None and rest:
        error = f"cannot read all of {text[start : rest.end()].strip()!r}"
    return _Angle((degrees.group(1), minutes, seconds), end, error)


# --- Labels ------------------------------------------------------------------------
# The label may repeat its name in parentheses ("central angle (delta) of") and join its
# value in words ("which measures", "is equal to"), with ":" or "=", or with nothing.
# Words of a label may be joined by any hyphen, dash or (nonbreaking) space.
_GAP = rf"[{NUMERIC_DASHES}\s\u00ad]"
_DELTA_NAME = (
    rf"(?<!\w)(?:deltas?(?!\w)(?:{_GAP}+angles?\b)?"
    rf"|[\u0394\u2206](?![A-Za-z])(?:{_GAP}*angles?\b)?|(?:central|included){_GAP}+angles?\b"
    rf"|angle{_GAP}+at{_GAP}+(?:(?:the|its){_GAP}+)?cent(?:er|re)\b)"
)
_LINK = (
    r"(?:[\s,]*+(?:of\s+(?:the|said)\s+curve|thereof|which|that|of|is|was|being"
    r"|equal(?:s|l?ing)?|to|measur(?:es|ed|ing))\b){0,5}\s*+(?:[:=]\s*+)?(?:\(\s*+)?"
)
_DELTA_LABEL = re.compile(
    rf"{_DELTA_NAME}(?:\s*\(\s*(?:{_DELTA_NAME}|[DI])\s*\))?{_LINK}", re.IGNORECASE
)
_CURVATURE_LABEL = re.compile(
    rf"(?<!\w)degree{_GAP}+of{_GAP}+(?:curve|curvature)\b(?:\s*\(\s*D\s*\))?{_LINK}",
    re.IGNORECASE,
)

# "Delta Township", "DELTA ROAD", "Delta Ridge Road", "City of Delta": a place, not the
# central angle. Capitals alone do not make a place ("Delta Per Bearing Schedule 45\u00b0").
_PLACE_KIND = (
    r"(?:township|twp|county|city|village|borough|road|rd|street|st|avenue|ave|lane|ln|drive|dr"
    r"|boulevard|blvd|court|ct|highway|hwy|subdivision|addition|parcel|tract|estates|heights"
    r"|farms?|park)\b"
)
_PLACE_NAME = re.compile(
    rf"(?:(?<=city\sof\s)|(?<=county\sof\s)|(?<=township\sof\s)|(?<=village\sof\s))delta\b"
    rf"|delta\s+(?:(?!(?:per|as|see|from|by|in|on|of|is|and|shown|stated|given|plat|bearing"
    rf"|schedule|table|curve|chart)\b)(?-i:[A-Z])[a-z]+\s+){{0,2}}{_PLACE_KIND}",
    re.IGNORECASE,
)
_ANY_DEGREE = re.compile(
    r"[\u00b0\u00ba\u02da]|(?<![A-Za-z])(?:degrees?\b(?!\s+of\s+curv)|degs?\b)", re.IGNORECASE
)
# Values that belong to an azimuth or to "D=", never to the central angle.
_AZIMUTH_VALUE = re.compile(
    rf"(?<![\w.])azimuth\s+(?:of\s+|is\s+)?{COMMA_NUMBER}\s*{_DEGREE}", re.IGNORECASE
)
_D_VALUE = re.compile(rf"(?<![\w.])D\s*=\s*{COMMA_NUMBER}\s*{_DEGREE}", re.IGNORECASE)

# Two statements of one angle may differ by the rounding of their last written second.
_SAME_ANGLE_DEG = 1.0 / 3600.0


def _agreed(field: str, value: float | None, angle: _Angle) -> tuple[float | None, str | None]:
    """Return the value ``angle`` shares with an earlier ``value``, or an error."""
    if angle.error is not None:
        return None, f"Malformed curve element ({field}): {angle.error}"
    if value is None:
        return angle.degrees, None
    if abs(value - angle.degrees) > _SAME_ANGLE_DEG:
        return None, (
            f"Malformed curve element ({field}): conflicting values "
            f"{value:g}\u00b0 and {angle.degrees:g}\u00b0"
        )
    return value, None


def _unread_angle(
    text: str, label: re.Match[str], end: int, others: tuple[re.Pattern[str], ...]
) -> str | None:
    """Return the wording of an angle stated after ``label`` but not joined to it.

    Bearings and ``others`` between ``label`` and ``end`` are not the labelled angle;
    any other degree value may be, so it is reported, never read.
    """
    if text[label.end() : label.end() + 1].isdigit():
        return text[label.start() : label.end() + 12].strip()
    clause_end = text.find(";", label.end(), end)
    end = end if clause_end < 0 else clause_end
    spans = [
        match.span()
        for pattern in (QUADRANT_PATTERN, PACKED_DMS_PATTERN, _BEARING_SHAPE, *others)
        for match in pattern.finditer(text, label.end(), end)
    ]
    for degree in _ANY_DEGREE.finditer(text, label.end(), end):
        if not any(start <= degree.start() < stop for start, stop in spans):
            return text[label.start() : degree.end()].strip()
    return None


def _read_labelled_angle(
    text: str, field: str, labels: list[re.Match[str]], others: tuple[re.Pattern[str], ...]
) -> tuple[float | None, str | None]:
    """Return the angle every one of ``labels`` states, or why there is no such angle."""
    label_starts = sorted(
        match.start()
        for pattern in (_DELTA_LABEL, _CURVATURE_LABEL)
        for match in pattern.finditer(text)
    )
    value: float | None = None
    for label in labels:
        angle = _read_angle(text, label.end())
        if angle is None:
            following = bisect_left(label_starts, label.end())
            end = label_starts[following] if following < len(label_starts) else len(text)
            unread = _unread_angle(text, label, end, others)
            if unread is not None:
                return None, f"Malformed curve element ({field}): cannot read {unread!r}"
            continue
        value, error = _agreed(field, value, angle)
        if error is not None:
            return None, error
    return value, None


def read_central_angle(text: str) -> tuple[float | None, str | None]:
    """Return the central angle in degrees and an error, at most one of them set.

    Every labelled central angle is read. One that is malformed, unreadable or in
    conflict with another is an error; both are None when no central angle is stated.
    """
    labels = [
        label
        for label in _DELTA_LABEL.finditer(text)
        if _ANGLE_DEGREES.match(text, label.end()) or not _PLACE_NAME.match(text, label.start())
    ]
    return _read_labelled_angle(text, "delta_deg", labels, (_AZIMUTH_VALUE, _D_VALUE))


def read_degree_of_curvature(text: str) -> tuple[float | None, str | None]:
    """Return the degree of curvature in degrees and an error, as ``read_central_angle``."""
    labels = list(_CURVATURE_LABEL.finditer(text))
    return _read_labelled_angle(text, "degree_of_curvature", labels, (_AZIMUTH_VALUE,))


def tighten_labelled_angles(text: str) -> str:
    """Rewrite labelled curve angles as D\u00b0M'S" so no component reads as a length."""
    pieces: list[str] = []
    position = 0
    labels = [m.end() for p in (_DELTA_LABEL, _CURVATURE_LABEL) for m in p.finditer(text)]
    for start in sorted(labels):
        angle = _read_angle(text, start)
        if angle is None:
            continue
        marks = zip(angle.parts, "\u00b0'\"", strict=True)
        pieces += [text[position:start], *(f"{part}{mark}" for part, mark in marks if part)]
        position = angle.end
    return "".join(pieces) + text[position:]
