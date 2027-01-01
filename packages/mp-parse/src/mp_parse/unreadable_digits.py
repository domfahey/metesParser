"""Numbers with a digit marked unreadable: never read as the digits beside the mark.

"4[?]6.00 feet" is 406.00 to 496.00 feet, not 6.00 feet. A mark counts only where it
touches the number's digits; a mark that stands for a word ("along [illegible] Street
100 feet") leaves the length readable.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .lengths import AmbiguousCourseLengthError
from .units import LENGTH_UNIT
from .worded_lengths import unread_worded_length

# "[?]", "[illegible]", "[ ]", a digit supplied in brackets ("1[7]6"), "(?)", "?", and the
# characters a scan puts for a letter it cannot read.
_MARK = r"(?:\[[^\[\]\n]{0,20}\]|\(\?{1,3}\)|[?\u00bf\u25a0\u25a1\u25a2\u25af\ufffd])"
# These also have other uses (emphasis, a lot number, "about", a table, a dot leader), so
# they count only directly between two digits; a blank ("___6.00") also counts before one.
_MARK_BETWEEN = r"[_*#~|\u2026]"
_REST = rf"(?:[\d.,]|{_MARK}|{_MARK_BETWEEN}(?=\d))*"
_UNREADABLE_NUMBER = re.compile(
    rf"\d[\d.,]{{0,30}}(?:(?:[ \t]?{_MARK}){{1,12}}[ \t]?|{_MARK_BETWEEN}{{1,12}})[.,]?\d{_REST}"
    rf"|(?<![\w\])])(?:{_MARK}{{1,12}}|_{{1,60}})[.,]?\d{_REST}"
    rf"|\d[\d.,]{{0,30}}[ \t]?{_MARK}{{1,12}}(?:[.,]\d*)?"
)
_MEASURE_AFTER = re.compile(
    rf"\)?\s*(?:{LENGTH_UNIT}|inch(?:es)?\b|in\b\.?(?=\s*(?:$|[,;:)]|(?:to|thence|along)\b)))",
    re.IGNORECASE,
)
# A curve element may carry no unit ("radius 4[?]50.00,") or be an angle.
_CURVE_ELEMENT_BEFORE = re.compile(
    r"\b(?:radius|arc|chord|tangent|delta|central\s+angle)\b"
    r"(?:\s+(?:angle|length|distance|of|is|equal|to)\b)*\s*[:=(]?"
    r"(?:[\d.,\s\u00b0\u00ba\u02da'\u2032]|deg(?:rees?)?|min(?:utes?)?|and)*$",
    re.IGNORECASE,
)


def unreadable_number_spans(text: str) -> Iterator[tuple[int, int]]:
    """Yield the span of each number in ``text`` that holds an unreadable digit."""
    return (match.span() for match in _UNREADABLE_NUMBER.finditer(text))


def unreadable_measure(text: str) -> str | None:
    """Return the first length or curve element with an unreadable digit, as written.

    A bearing is not returned: the bearing parser leaves its azimuth empty.
    """
    for start, end in unreadable_number_spans(text):
        unit = _MEASURE_AFTER.match(text, end)
        if unit or _CURVE_ELEMENT_BEFORE.search(text[max(0, start - 80) : start]):
            return text[start : unit.end() if unit else end]
    return None


def require_readable_measures(text: str) -> None:
    """Raise when a length in a course's text cannot be read as written.

    It has an unreadable digit, or its words are not one number or differ from its figures. Another length in the course is never read in its place.
    """
    measure = unreadable_measure(text)
    if measure is not None:
        raise AmbiguousCourseLengthError(f"unreadable digit in {measure!r}")
    worded = unread_worded_length(text)
    if worded is not None:
        raise AmbiguousCourseLengthError(f"length in words not read: {worded!r}")
