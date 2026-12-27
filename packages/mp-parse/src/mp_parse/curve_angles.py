"""Labelled curve angles: the central angle (delta) and the degree of curvature."""

from __future__ import annotations

import re

from .numbers import COMMA_NUMBER, parse_comma_number
from .units import LENGTH_UNIT, VULGAR_FRACTIONS

# Between a curve-element label and its value: "of", "is", "equal to", ":" or "=".
ELEMENT_LINK = r"(?:\s+(?:of|is|equal\s+to))?(?:\s*[:=]\s*|\s+)"

# An angle's label may repeat its name in parentheses ("central angle (delta) of") and
# join its value in more words ("which measures", "is equal to", "being").
_ANGLE_NAME = r"(?<!\w)(?:delta(?:\s+angle)?|[\u0394\u2206]|central[\s-]+angle)"
_ANGLE_ALIAS = rf"(?:\s*\(\s*{_ANGLE_NAME}\s*\))?"
_ANGLE_LINK_WORD = (
    r"(?:\s+(?:which|that|of|is|was|being|equal(?:s|l?ing)?|to|measur(?:es|ed|ing))\b)"
)
ANGLE_LINK = rf"{_ANGLE_ALIAS}{_ANGLE_LINK_WORD}{{0,4}}(?:\s*[:=]\s*|\s+)"

_ANGLE_START = rf"({COMMA_NUMBER})\s*(?:[\u00b0\u00ba\u02da]|degrees?\b|deg\b\.?)"
# A label directly followed by an angle; the match ends where the angle starts.
DELTA_LABEL = re.compile(rf"{_ANGLE_NAME}{ANGLE_LINK}(?={_ANGLE_START})", re.IGNORECASE)
DEGREE_OF_CURVATURE_LABEL = re.compile(
    rf"\bdegree\s+of\s+(?:curve|curvature){ANGLE_LINK}(?={_ANGLE_START})", re.IGNORECASE
)
# A central angle that is stated but not in a readable form: a number joined to its
# label, or a degree value in words or symbols later in the clause. A bare "delta" (a
# place name) counts only when joined to its value. A bearing or a degree of curvature
# is never the central angle.
_OTHER_ANGLE = r"(?<!\w)(?:(?:North|South)\b|[NS]\.?\s*\d|bear(?:s|ing)\b|degree\s+of\s+curv|D\s*=)"
_UNREAD_CENTRAL_ANGLE = re.compile(
    rf"{_ANGLE_NAME}{_ANGLE_ALIAS}(?:{_ANGLE_LINK_WORD}{{1,4}}\s*[:=]?|\s*[:=])\s*\d[\d.,]*"
    rf"|(?:(?<!\w)(?:central[\s-]+angle|delta\s+angle)\b"
    rf"|{_ANGLE_NAME}{_ANGLE_ALIAS}(?:{_ANGLE_LINK_WORD}|\s*[:=]))"
    rf"(?:(?!{_OTHER_ANGLE})[^;]){{0,80}}?"
    r"(?:[\u00b0\u00ba\u02da]|(?<![A-Za-z])degrees?\b(?!\s+of\s+curv)|(?<![A-Za-z])deg\b)",
    re.IGNORECASE,
)


def unread_central_angle(text: str) -> str | None:
    """Return the wording of a stated central angle ``DELTA_LABEL`` does not read."""
    match = _UNREAD_CENTRAL_ANGLE.search(text)
    return match.group(0) if match else None


# One curve angle: degrees, then optional minutes and seconds in marks or words, with
# or without space before a mark. Only word components may follow a comma or "and"
# ("45\u00b0, 100' to a pin" is a length).
_ANGLE_DEGREES = re.compile(_ANGLE_START, re.IGNORECASE)
_WORD_JOINER = r"\s*(?:,\s*)?(?:and\s+)?"
_ANGLE_MINUTES = re.compile(
    rf"\s*({COMMA_NUMBER})\s*(?:'(?!')|\u2019(?!\u2019)|\u2032(?!\u2032))"
    rf"|{_WORD_JOINER}({COMMA_NUMBER})\s*(?:minutes?\b|min\b\.?)",
    re.IGNORECASE,
)
_ANGLE_SECONDS = re.compile(
    rf"\s*({COMMA_NUMBER})\s*(?:\"|\u201d|\u2033|''|\u2019\u2019|\u2032\u2032)"
    rf"|{_WORD_JOINER}({COMMA_NUMBER})\s*(?:seconds?\b|sec\b\.?)",
    re.IGNORECASE,
)
# What follows a completely read angle is never another component: a number run into
# it, a number that is no length, or words ending in "minutes" or "seconds". Before any
# minutes are read, a foot mark is a minute mark, so only a unit word makes a length.
_REST_NUMBER = rf"\d[\d.,]*+(?:(?:\s*-\s*|\s+)\d+[/\u2044]\d+|\s*[{VULGAR_FRACTIONS}])?+\s*"
_REST_WORDS = (
    rf"|{_WORD_JOINER}[^\s,;-]{{1,20}}(?:[\s-]{{1,3}}[^\s,;-]{{1,20}})?"
    r"\s{0,3}(?:minutes?|min|seconds)\b"
)
_UNREAD_AFTER_DEGREES = re.compile(
    rf"\d|\s+(?!{_REST_NUMBER}(?!['\u2032]){LENGTH_UNIT})\d{_REST_WORDS}", re.IGNORECASE
)
_UNREAD_AFTER_MINUTES = re.compile(
    rf"\d|\s+(?!{_REST_NUMBER}{LENGTH_UNIT})\d{_REST_WORDS}", re.IGNORECASE
)


def curve_angle_deg(field: str, text: str, start: int) -> tuple[float | None, str | None]:
    """Read the curve angle stated at ``start`` in decimal degrees.

    Returns ``(value, None)``, ``(None, error)`` when a minute or second component is
    out of range or cannot be read, or ``(None, None)`` when no angle starts there.
    """
    degrees = _ANGLE_DEGREES.match(text, start)
    if degrees is None:
        return None, None
    value = parse_comma_number(degrees.group(1))
    end = degrees.end()
    unread = _UNREAD_AFTER_DEGREES
    for pattern, divisor in ((_ANGLE_MINUTES, 60.0), (_ANGLE_SECONDS, 3600.0)):
        match = pattern.match(text, end)
        if match is None:
            continue
        part = match.group(1) or match.group(2)
        component = parse_comma_number(part)
        if not 0 <= component < 60:
            return None, f"Malformed curve element ({field}): {part!r} is not below 60"
        value += component / divisor
        end = match.end()
        unread = _UNREAD_AFTER_MINUTES
    if unread.match(text, end):
        stated = text[start : end + 16].strip()
        return None, f"Malformed curve element ({field}): cannot read all of {stated!r}"
    return value, None


def tighten_labelled_angles(text: str) -> str:
    """Rewrite labelled curve angles as D\u00b0M'S" so no component reads as a length."""
    parts: list[str] = []
    position = 0
    labels = [m.end() for p in (DELTA_LABEL, DEGREE_OF_CURVATURE_LABEL) for m in p.finditer(text)]
    for label in sorted(labels):
        degrees = _ANGLE_DEGREES.match(text, label)
        if degrees is None:
            continue
        angle, end = f"{degrees.group(1)}\u00b0", degrees.end()
        for pattern, mark in ((_ANGLE_MINUTES, "'"), (_ANGLE_SECONDS, '"')):
            component = pattern.match(text, end)
            if component:
                angle += f"{component.group(1) or component.group(2)}{mark}"
                end = component.end()
        parts += [text[position:label], angle]
        position = end
    return "".join(parts) + text[position:]
