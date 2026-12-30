"""Wording that gives a bearing its role beside a straight course (ADR 0013)."""

from __future__ import annotations

import re

from mp_bearing import (
    cardinal_conflicts_bearing,
    normalize_cardinal_word,
    parse_quadrant_bearing,
    quadrant_to_azimuth,
)

from .curve_extract import _LENGTH_TOKEN, CURVE_KEYWORD_PATTERN
from .dms_forms import extract_direction
from .metadata import TIE_AFTER_PATTERN, read_course_length

_ROLE_WINDOW = 120
# The course's own direction word beside a labelled pair ("thence Northeasterly 100
# feet per deed N 44 E"): a compass word ending -erly/-ward(ly), a "due" direction,
# or a compass word opening the course. A line or road name ("the Westerly line of",
# "North Street") is not a direction.
_LINE_KIND = r"(?:boundary|property|division|dividing|partition|lot|right[\s-]of[\s-]way)"
# A compass word that gives the course its direction; the side of a named line
# ("the southerly property line of Smith") does not.
_COURSE_DIRECTION_WORD = re.compile(
    r"(?:(?<![A-Za-z])(?:(?:north|south)(?:[\s-]*(?:east|west))?|east|west)"
    r"(?:erly|wardly|wards?)|\bdue\s+(?:north|south|east|west)"
    r"|(?:^|\bthence\b)\s*,?\s*(?:(?:north|south)(?:[\s-]*(?:east|west))?|east|west|N[EW]|S[EW]))"
    rf"(?![A-Za-z])(?!\s+(?:{_LINE_KIND}\s+)?(?:lines?|sides?|corners?|boundary|edge|most|half"
    r"|part|portion|end|face|of|street|avenue|road|lane|drive)\b)",
    re.IGNORECASE,
)
_COMPASS_SIDE = r"(?:(?:north|south)(?:[\s-]*(?:east|west))?|east|west)(?:erly|ern|wardly)?"
_LINE_HEAD = rf"(?:the|said)\s+(?:{_COMPASS_SIDE}\s+)?(?:{_LINE_KIND}\s+)?lines?"
_LINE_OWNER = r"\s+of\s+(?:(?!\b(?:to|lines?)\b)[^,;()]){1,80}?"
_LINE_VERB = r"\s+(?:bears?|bearing|runs?)\s+(?:of\s+)?$"
_NAMED_ADJOINER_BEFORE = re.compile(
    rf"\b{_LINE_HEAD}{_LINE_OWNER}(?:\s*,?\s+which|\s*,)?{_LINE_VERB}", re.IGNORECASE
)
# The course runs along that line, so the line's bearing is the course's own
# (``_runs_along_line``). Before the preposition only course wording may stand
# (``_COURSE_LEAD``): "to a point in the line of ...", "parallel with the line of ..."
# and "to its intersection with the line of ..." do not run the line.
_ALONG = r"(?:along|with|following|by|on|upon|in)"
_ALONG_ADJOINER_BEFORE = re.compile(
    rf"\b{_ALONG}(?:\s+and\s+{_ALONG})?\s+{_LINE_HEAD}(?:{_LINE_OWNER})?"
    rf"(?:\s*,?\s+which(?:\s+line)?|\s*,)?{_LINE_VERB}",
    re.IGNORECASE,
)
_COURSE_LEAD = re.compile(
    r"(?:[\s,]|\b(?:thence|running|continuing|extending|still|also|and|to\s+and|for|an?"
    rf"|distance|of|in|direction|more|or|less|{_COMPASS_SIDE}|(?:north|south|east|west)wards?)\b)*",
    re.IGNORECASE,
)
# A line the course is laid off from ("parallel with N 45 E", "at right angles to
# N 45 E"): the bearing is that line's, and the length after it is the course's.
_REFERENCE_BEFORE = re.compile(
    r"(?<![A-Za-z])(?:parallel\s+(?:with|to)|perpendicular\s+to"
    r"|right\s+angles?\s+(?:to|with|from))"
    r"(?:\s+(?:a|the|said)\s+(?:\w+\s+){0,3}?(?:line|course)\s*,?\s+(?:bearing|which\s+bears))?\s+$",
    re.IGNORECASE,
)


def _runs_along_line(text: str, start: int, end: int, *, complete: bool) -> bool:
    """Return True when the bearing at ``start`` is that of the line the course runs along."""
    along = _ALONG_ADJOINER_BEFORE.search(text[:start])
    if not along or (complete and TIE_AFTER_PATTERN.match(text[end : end + _ROLE_WINDOW])):
        return False
    return _COURSE_LEAD.fullmatch(_LENGTH_TOKEN.sub(" ", text[: along.start()])) is not None


def _compass_word(word: re.Match[str]) -> str:
    """Return the whole compass word as one lower-case word ("North-Easterly" -> "northeasterly")."""
    stated = re.sub(r"^\W*(?:thence\b\W*)?(?:due\s+)?", "", word.group(0), flags=re.IGNORECASE)
    return re.sub(r"[\s-]+", "", stated).lower()


def _direction_word_conflicts(text: str, start: int, bearing_end: int) -> bool:
    """Return True when a compass word beside the bearing does not agree with it."""
    blanked = text[:start] + " " * (bearing_end - start) + text[bearing_end:]
    word = _COURSE_DIRECTION_WORD.search(blanked)
    if not word:
        return False
    quadrant = parse_quadrant_bearing(extract_direction(text[start:bearing_end]))
    stated = re.sub(r"wards?$", "", _compass_word(word))
    # A compass word that cannot be compared is not agreement.
    return (
        quadrant is None
        or normalize_cardinal_word(stated) is None
        or cardinal_conflicts_bearing(stated, quadrant_to_azimuth(*quadrant))
    )


def _is_line_being_run(
    text: str, start: int, bearing_end: int, end: int, *, complete: bool
) -> bool:
    """Return True when a call's only bearing pair states the course itself.

    "along the line of Smith bearing S 10 W 100 feet", "100 feet along the line of
    Smith which line bears S 10 W": the only bearing stated is that of the line being
    run, so it is the course's, and so is a length after it when the course states no
    other. Never on a curve, whose tangent a neighbour never gives (ADR 0010), and
    never against the course's own compass word. ``text[start:end]`` is the pair,
    ``text[start:bearing_end]`` its bearing.
    """
    if (
        not _runs_along_line(text, start, end, complete=complete)
        or CURVE_KEYWORD_PATTERN.search(text)
        or _direction_word_conflicts(text, start, bearing_end)
    ):
        return False
    if not complete:
        return True
    rest = read_course_length(text[:start] + " " + text[end:])
    return rest.value == 0.0 and not rest.ambiguous
