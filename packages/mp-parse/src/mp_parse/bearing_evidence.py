"""Remove a course bearing whose place in the deed's wording is not accounted for.

This check runs after a course has been read (ADR 0011). It never reads a bearing, a
length or an endpoint itself. It keeps the bearing that was read only when the wording
around it matches one of a short list of ways a deed states a course's own bearing;
any other wording removes the bearing and adds a blocking note. Wording missing from
the list therefore costs a manual review, never a wrong bearing.
"""

from __future__ import annotations

import re

from mp_bearing import cardinal_conflicts_bearing
from mp_models import (
    AMBIGUOUS_DECIMAL_DEGREES_NOTE,
    NEIGHBOUR_BEARING_NOT_TANGENT_NOTE_PREFIX,
    UNACCOUNTED_BEARING_NOTE_PREFIX,
    UNREAD_CHORD_BEARING_NOTE_PREFIX,
    UNREAD_TANGENT_BEARING_NOTE_PREFIX,
    ConversionFactors,
    DeedCall,
    split_notes,
)

from .curve_extract import (
    _LENGTH_TOKEN,
    CURVE_KEYWORD_PATTERN,
    _boundary_course_text,
    _describes_curve,
)
from .curve_tangents import _azimuth_of
from .dms_forms import (
    _DASHED_LABEL_BEFORE,
    _IDENTIFIER_BEFORE,
    _course_bearing_spans,
    _ends_with,
    _normalize_bearing_segments,
    extract_direction,
)
from .metadata import read_course_length
from .record_calls import (
    _CONCAVITY_CLAUSE,
    _bearing_pairs,
    _is_tie_or_adjoiner,
    _prepare_course_text,
)
from .source_text import _source_excerpt
from .units import LENGTH_NUMBER, LENGTH_UNIT, VULGAR_FRACTIONS

_SAME = 1 / 3600  # one arcsecond, in degrees
_COMPASS = r"(?:(?:north|south)(?:[\s-]*(?:east|west))?|east|west|[NS]\.?\s?[EW]|[NSEW])"
_COMPASS_WORD = rf"{_COMPASS}(?:erly|wardly|wards?)?(?![A-Za-z])"
# "N" or "S", a number, then "E" or "W" with nothing but numbers, marks and angle words
# between: a bearing in some notation, readable or not.
_BEARING_LIKE = re.compile(
    r"(?<![A-Za-z0-9])(?:N|S|north|south)\.?\s*\d(?:[^A-Za-z,;()]|(?<![A-Za-z])"
    r"(?:degrees?|deg|minutes?|mins?|seconds?|secs?|and|half|quarter|fourth|[odms])(?![A-Za-z])"
    r"|(?<=\d)[odms](?![A-Za-z])){0,40}(?<![A-Za-z])(?:E|W|east|west)(?:erly)?(?![A-Za-z])",
    re.IGNORECASE,
)

# --- Wording before the bearing -----------------------------------------------------
_OWN_LABEL = (
    r"(?:(?:on|in|with|at|by|having|following|turning\s+to)\s+)?(?:(?:an?|the)\s+)?"
    r"(?:(?:assumed|true|magnetic|grid|new|straight|direct)\s+)?"
    r"(?:(?:tangent\s+)?bearing|course|direction|azimuth|heading|(?:radial\s+)?line)(?:\s+(?:of|bearing|running))?"
)
_RUNNING = (
    r"(?:along|still|radially|back|turning|running|runs?|proceed(?:s|ing)?"
    r"|go(?:es|ing)?|continu(?:es?|ing)|extend(?:s|ing)?|bearing|bears?|thence)"
)
_NOTHING_BEFORE = re.compile(
    rf"\s*(?:{_COMPASS_WORD}[\s,]*)?(?:(?:{_RUNNING}|{_OWN_LABEL}|and|on|in|an?"
    rf"|{_COMPASS_WORD}(?:\s+direction)?)[\s,]*)*",
    re.IGNORECASE,
)
_ONLY_A_LENGTH = re.compile(
    r"\s*(?:(?:for|running)\s+)?(?:(?:a|the)\s+)?(?:distance\s+(?:of\s+)?)?"
    rf"{LENGTH_NUMBER}\s*{LENGTH_UNIT}\.?[\s,]*(?:(?:{_RUNNING}|{_OWN_LABEL})[\s,]*)*",
    re.IGNORECASE,
)
# The course runs along, past or from what the wording names.
_RUNS_ALONG = re.compile(
    rf"\s*(?:(?:in\s+an?\s+)?{_COMPASS_WORD}(?:\s+direction)?[\s,]+)?(?:{LENGTH_NUMBER}\s*{LENGTH_UNIT}\s+)?"
    rf"(?:(?:{_RUNNING}|again|and|(?:in\s+an?\s+)?{_COMPASS_WORD}(?:\s+direction)?)\s+)*?"
    r"(?:along|with|by|on|in|up|down|across|adjoining|following|from|leaving|departing|crossing|bounded\s+by|bounding|binding|passing|over|through"
    r"|(?:beginning|commencing)\s+(?:at|on)|(?:[a-z]+\s+(?:of|from)\s+and\s+)?parallel\s+with)"
    r"\s+(?=\w)",
    re.IGNORECASE,
)
_ENDS_AT_COMMA = re.compile(
    rf"[,:;]\s*(?:(?:and|then|thence|{_RUNNING}|{_OWN_LABEL})[\s,]*)*$", re.IGNORECASE
)
# Wording that makes the bearing directly after it another line's, or not the course's.
_REFERS_ELSEWHERE = re.compile(
    r"(?<![A-Za-z])(?:to|angles?|perpendicular|normal|degrees?|(?<!now or )formerly|recorded|not|of|nearly"
    r"|than|erroneously|(?:right|left|degrees?|°|\d)\s+from|approximately|about|which\s+(?:is|was|lies)|being)\s*$",
    re.IGNORECASE,
)
# Wording whose "to" or "angles" neither ends the course nor turns it.
_LEAD_NOISE = (
    (re.compile(r"\([^()]*\)|\s+"), " "),
    (re.compile(r"\bparallel\s+to\b", re.IGNORECASE), "parallel with"),
    (
        re.compile(
            r"\b(?:common|adjacent|belonging|leading|(?:conveyed|granted|deeded|devised|assigned|allotted"
            r"|sold|deed)(?:\s+by\s+(?!to\b)[\w.]+(?:\s+(?!to\b)[\w.]+){0,5})?)\s+to\b",
            re.IGNORECASE,
        ),
        "of",
    ),
    (re.compile(r"\b(?:measured\s+)?at\s+right\s+angles\s+from\b", re.IGNORECASE), "from"),
    (re.compile(r"\bfrom\s+and\s+parallel\b", re.IGNORECASE), "distant from and parallel"),
)
# Course numbers, bullets and list wording before a course.
_LIST_MARK = re.compile(
    r"\s*(?:[-*;:,)\u2013\u2022]+\s*|(?:course\s+)?(?:no\.?|number)\s*\d{1,3}\b[\s.:]*|(?:course\s+|L)\d{1,3}\b[\s.:]*|\(?(?:\d{1,3}|[A-Za-z])[.)]\s*|(?:first|second|third|then)\b[\s,:]*"
    r"|the\s+following\s+courses?\b(?:\s+and\s+distances?\b)?[\s,:]*)*",
    re.IGNORECASE,
)
_COURSE_OPENS = re.compile(r"\b(?:thence|th)\b\.?", re.IGNORECASE)
# "crossing a road running N 45 E": the bearing is the road's. After "along" it is both.
_ANOTHER_LINES = re.compile(
    r"^(?!.*\b(?:along|with|by|on|following)\b)(?=.*\b(?:leaving|departing|crossing|passing|over|through|from)\b)"
    r".*\w\s+(?:which\s+)?(?:bearing|bears|runs)\s*$"
    r"|^.*\b(?:leaving|departing|crossing|passing|over|through)\b[^,;]*\w\s+"
    r"(?:(?:which\s+)?running|having\s+an?\s+bearing(?:\s+of)?)\s*$"
    r"|,\s*an?\s+(?!(?:line|course|bearing|tangent|direction)\b)\w+\s+(?:running|bearing|bears)\s*$",
    re.IGNORECASE | re.DOTALL,
)
# A compass word giving the way the course runs, not the side a named line is on.
_HEADINGS = re.compile(
    rf"(?:^\s*(?:in\s+an?\s+)?|\bin\s+an?\s+|\b(?:running|proceeding|going|continuing|thence)\s+)"
    rf"({_COMPASS_WORD})|(?<![A-Za-z])({_COMPASS_WORD})[\s,]*$",
    re.IGNORECASE,
)
_OF_ITS_BEARING = re.compile(r"\b(?:bearing|course|direction|azimuth|heading)\s+of\s*$", re.I)
_MEASURED_FROM = re.compile(r"(?<![A-Za-z])(?:to|angles?|perpendicular|normal)(?![A-Za-z])", re.I)

# --- Wording after the bearing ------------------------------------------------------
_TIED_LENGTH = re.compile(
    rf"[\s,]*(?:(?:a|the)\s+)?(?:distance\s+of\s+)?{LENGTH_NUMBER}\s*{LENGTH_UNIT}\.?\s*,?\s*"
    r"(?:distant\s+)?(?:from|of|off)\b(?!\s+and\s+parallel)",
    re.IGNORECASE,
)
_LENGTH = rf"{LENGTH_NUMBER}\s*(?:{LENGTH_UNIT}|'(?!')|\u2032(?!\u2032))\.?"
_INCHES = rf"(?:\s*(?:and\s+)?{LENGTH_NUMBER}\s*(?:\"|''|\u2033|inch(?:es)?\b|in\b\.?))?"
# Nothing that could still be part of a bearing: a number, an angle word, or E or W
# unless it places the end of the course ("100 feet W of the barn").
_BEARING_OVER = (
    r"(?!\s*[,.]?\s*(?:and\s+)?(?:\d|(?:degrees?|deg|minutes?|mins?|seconds?|secs?)\b"
    r"|(?:E|W|east|west)(?:erly)?\b(?!\s+of\b|/)))"
)
_ABOUT = r"(?:(?:of|approximately|about|more\s+or\s+less)\s*,?\s*)?"
_STATED_LENGTH = re.compile(
    rf"\s*,?\s*(?:running\s+)?{_ABOUT}{_LENGTH}(?:\s*,?\s*(?:and\s+)?{_LENGTH})*{_INCHES}{_BEARING_OVER}",
    re.IGNORECASE,
)
_NUMBER_FIRST = re.compile(
    rf"\s*,?\s*(?:running\s+)?{_ABOUT}(?:\d|\.\d|[{VULGAR_FRACTIONS}])", re.IGNORECASE
)
# A number after "with", "by" or "at" may be the rest of a bearing unless it is a length
# or names something ("along 5th Street").
_NO_ANGLE = rf"(?:(?!\d)|(?=\d+(?:st|nd|rd|th)\b)|(?={LENGTH_NUMBER}\s*{LENGTH_UNIT}))"
_COMPASS_LEG = rf"{_COMPASS_WORD}\s+(?:along|with|by|to|\d)"
# "along the road and NE with a wall": a second leg before the course's length.
_SECOND_LEG = re.compile(rf"(?:[,;]|\band\b)\s*(?:and\s+|then\s+)?{_COMPASS_LEG}", re.IGNORECASE)
_OF_A_PLACE = re.compile(r"\s*of\s+(?:an?|the|said)\b", re.IGNORECASE)
_BRACKETED = re.compile(r"\([^()]*\)")
_THEN_ALONG = re.compile(
    r"\s*,?\s*(?:(?:and|line|course|direction|running|still)\s*,?\s*)*"
    r"(?:along|with|by|on|through|over|across|crossing|passing|following|parallel|at|to|for|a"
    rf"|in|from|again|continuing)\s+{_NO_ANGLE}(?!(?:{_COMPASS}|half|one|quarter)\b)",
    re.IGNORECASE,
)
_ALONG_NAMED = re.compile(
    rf"\s*,?\s*(?:(?:and|running)\s+)?(?:along|with|on|to|through|across|crossing)\s+{_NO_ANGLE}",
    re.IGNORECASE,
)
_OWN_LINE = re.compile(r"\s*,?\s*(?:line|course|direction)\s*,?(?=\s*(?:a\b|for\b|\d))", re.I)
_AFTER_LEADING_LENGTH = re.compile(
    rf"\s*(?:$|[;,.]|(?:to|along|with|and)\b){_BEARING_OVER}", re.IGNORECASE
)

# --- A curve's own starting tangent, named after its other elements ------------------
_OWN_TANGENT = re.compile(
    r"(?:(?:^|[,;(])\s*(?:and\s+)?|\b(?:has|having|with|and|on|from|whose)\s+)(?:(?:an?|the|its)\s+)?"
    r"(?:(?:initial|beginning|starting|back|entering|incoming)\s+)?"
    r"tangent(?:\s+(?:line|bearing|course|direction|azimuth))?(?:\s+(?:of\s+which|thereof|which|that))?"
    r"\s*(?:bears?|bearing|is|being|of|[:=])?\s*$",
    re.IGNORECASE,
)

_LABEL_WINDOW = 120
# The bearing is stated for another place, or with a length, which a tangent has not.
_NOT_AT_START = re.compile(
    r"\s*(?:at\b|(?:,\s*)?at\s+(?:the\s+|its\s+|said\s+)?(?:end|terminus|point\s+of\s+tangency)\b"
    r"|(?:,\s*)?(?:leaving\b|\(?ahead\b)|(?:,\s*)?(?:(?:for|an?|the|of|being|approximately|distance|length)\s+)*"
    rf"(?<!,\s){LENGTH_NUMBER}\s*{LENGTH_UNIT}\s*(?:from|of)\b"
    rf"|\s(?:(?:for|an?|the|of|being|approximately|distance|length)\s+)*{LENGTH_NUMBER}\s*{LENGTH_UNIT})",
    re.IGNORECASE,
)
_ENDPOINT = re.compile(
    r"(?<!tangent\s)\b(?:to\s+(?!(?:the\s+)?(?:left|right)\b)|until|ending|terminating|meeting"
    r"|passing)\b",
    re.IGNORECASE,
)
_NEXT_COURSE = re.compile(r"\b(?:next|following)\s+(?:course|call|line)\b[^,;]*$", re.IGNORECASE)
_CURVE_ELEMENT = re.compile(r"\b(?:radius|arc|chord|delta|central\s+angle)\b", re.IGNORECASE)
# "along the line of Smith which bears N 45 E along a curve": the line's bearing.
_ITS_LINE = re.compile(r"[^\s,;:]\s+(?:which\s+)?(?:bears?|bearing|runs)\s*$", re.IGNORECASE)


def _block_unaccounted_bearing(
    call: DeedCall, reading: str, curve_info: dict[str, float | str | None]
) -> DeedCall:
    """Return ``call``, without its bearing when the wording does not account for it.

    ``reading`` and ``curve_info`` are what the course was read from. Only the azimuth,
    the quadrant bearing and the notes can change, and a bearing is only ever removed.
    """
    azimuth = call.bearing_azimuth_deg_from_north
    is_curve = _describes_curve(curve_info)
    if azimuth is None and (not is_curve or _already_blocked(call)):
        return call
    if is_curve:
        # Chord and radial clauses stay in: a bearing next to one is not always its own.
        text = _normalize_bearing_segments([_boundary_course_text(reading)])[0]
    else:
        text = _prepare_course_text(reading, curve_info).normalized
    text = _CONCAVITY_CLAUSE.sub(" ", text)
    spans = [(start, end, _azimuth_at(text, start, end)) for start, end in _evidence_spans(text)]
    if is_curve:
        placed = [_azimuth_of(b) for b in (call.chord_bearing, call.radial_bearing) if b]
        if any(n.startswith(UNREAD_CHORD_BEARING_NOTE_PREFIX) for n in split_notes(call.notes)):
            spans = [span for span in spans if span[2] is not None]  # blocks already
        spans = [
            span
            for span in spans
            if _same(span[2], azimuth) or not any(_same(span[2], value) for value in placed)
        ]
        reason = _curve_problem(text, spans, azimuth)
    else:
        stated = _states_course(text, spans, azimuth, call.distance_ft)
        reason = None if stated else call.direction_text
    if reason is None:
        return call
    wording = " ".join(_source_excerpt(reading).split())
    quoted = wording if len(wording) <= 80 else f"{wording[:77]}..."
    note = f"{UNACCOUNTED_BEARING_NOTE_PREFIX}{reason!r} in {quoted!r}"
    return call.model_copy(
        update={
            "bearing_azimuth_deg_from_north": None,
            "bearing_quadrant": None,
            "notes": f"{call.notes}; {note}" if call.notes else note,
        }
    )


def _already_blocked(call: DeedCall) -> bool:
    return any(
        note == AMBIGUOUS_DECIMAL_DEGREES_NOTE
        or note.startswith(
            (UNREAD_TANGENT_BEARING_NOTE_PREFIX, NEIGHBOUR_BEARING_NOT_TANGENT_NOTE_PREFIX)
        )
        for note in split_notes(call.notes)
    )


def _evidence_spans(text: str) -> list[tuple[int, int]]:
    """Every bearing in ``text``, readable or not, in order and without overlaps."""
    readable = _course_bearing_spans(text)
    spans = list(readable)
    for match in _BEARING_LIKE.finditer(text):
        if any(start < match.end() and match.start() < end for start, end in readable):
            continue
        labels = (_IDENTIFIER_BEFORE, _DASHED_LABEL_BEFORE)
        if any(_ends_with(label, text, match.start()) for label in labels):
            continue  # "Lot N 12-3 E" names a lot
        spans.append(match.span())
    return sorted(spans)


def _lead(before: str) -> str:
    """The wording between the opening of the course and its bearing."""
    opened = [match.end() for match in _COURSE_OPENS.finditer(before)]
    before = before[opened[-1] :] if opened else before
    for pattern, plain in _LEAD_NOISE:
        before = pattern.sub(plain, before)
    mark = _LIST_MARK.match(before)
    return before[mark.end() :] if mark else before


def _azimuth_at(text: str, start: int, end: int) -> float | None:
    return _azimuth_of(extract_direction(text[start:end]))


def _same(first: float | None, second: float | None) -> bool:
    if first is None or second is None:
        return False
    difference = abs(first - second) % 360
    return min(difference, 360 - difference) <= _SAME


def _states_course(
    text: str,
    spans: list[tuple[int, int, float | None]],
    azimuth: float | None,
    distance_ft: float | None,
) -> bool:
    """Return True when ``azimuth`` is stated as the straight course's own bearing."""
    if not spans or not _same(spans[0][2], azimuth):
        return False
    start, end, _ = spans[0]
    is_due = text[start : start + 3].lower() == "due"
    before, after = _lead(text[:start]), text[end:]
    if _ONLY_A_LENGTH.fullmatch(before):
        return bool(_AFTER_LEADING_LENGTH.match(after))
    length = _LENGTH_TOKEN.search(after)
    limit = end + length.start() if length else len(text)
    # Another bearing or leg before the length leaves open which of them the length runs on.
    if any(begin < limit and not _same(value, azimuth) for begin, _, value in spans[1:]):
        return False
    if _SECOND_LEG.search(text[end:limit]) or _OF_A_PLACE.match(after):
        return False
    if is_due and not _due_then_length(after, distance_ft):
        return False
    # "Southerly along ... bearing N 10 E" runs the other way.
    headings = (found.group(1) or found.group(2) for found in _HEADINGS.finditer(before))
    if any(cardinal_conflicts_bearing(word, azimuth) for word in headings):
        return False
    if _NOTHING_BEFORE.fullmatch(before):
        return True
    if _ANOTHER_LINES.search(before):
        return False
    refers = _REFERS_ELSEWHERE.search(before) and not _OF_ITS_BEARING.search(before)
    if refers or _TIED_LENGTH.match(after):
        return False
    if _LENGTH_TOKEN.search(before) and re.search(r"\bto\b", before, re.IGNORECASE):
        return False  # the course's length and end came first
    if _ENDS_AT_COMMA.search(before):
        return True
    return bool(_RUNS_ALONG.match(before)) and not _MEASURED_FROM.search(before)


def _due_then_length(after: str, distance_ft: float | None) -> bool:
    """Return True when a due direction is complete and the course goes on after it.

    A number directly after the direction must be the length the course was given:
    in "N 45; 30' E 100 feet" it is not, so the number belongs to a bearing.
    """
    after = _BRACKETED.sub(
        " ", _OWN_LINE.sub(" ", after, count=1) if _OWN_LINE.match(after) else after
    )
    if not _NUMBER_FIRST.match(after):
        return bool(_THEN_ALONG.match(after) or _ALONG_NAMED.match(after))
    stated = _STATED_LENGTH.match(after)
    if stated is None or distance_ft is None:
        return False
    length = read_course_length(stated.group())
    feet = ConversionFactors.convert_to_feet(length.value, length.unit)
    return abs(feet - distance_ft) <= 0.01


def _curve_problem(
    text: str, spans: list[tuple[int, int, float | None]], azimuth: float | None
) -> str | None:
    """Return the bearing in a curve's text that is not accounted for, if any."""
    neighbours = [(pair.start, pair.end) for pair in _bearing_pairs(text) if not pair.boundary]
    curve = CURVE_KEYWORD_PATTERN.search(text)
    stated = False
    for start, end, value in spans:
        if any(low <= start < high for low, high in neighbours) or (
            value is None and _is_tie_or_adjoiner(text, start)
        ):
            continue
        if not _same(value, azimuth):
            return text[start:end]
        before = text[:start]
        opens = curve is None or start < curve.start() or not _LENGTH_TOKEN.search(before)
        stated = (
            stated
            or (opens and _opens_curve(_lead(before), text[end:]))
            or _own_tangent(before, text[end:])
        )
    return None if stated or azimuth is None else "direction"


def _own_tangent(before: str, after: str) -> bool:
    """Return True for a tangent labelled as this curve's own, at its start."""
    if _OWN_TANGENT.search(before[-_LABEL_WINDOW:]) is None or _NOT_AT_START.match(after):
        return False
    if _NEXT_COURSE.search(before):
        return False
    # Once the curve's end has been named, "the tangent" may be the end's, unless the
    # curve's own elements are still being listed.
    return _ENDPOINT.search(before) is None or _CURVE_ELEMENT.search(after) is not None


def _opens_curve(before: str, after: str) -> bool:
    if re.match(r"\s*(?:of|from)\b", after, re.IGNORECASE):
        return False
    if _NOTHING_BEFORE.fullmatch(before) or _ONLY_A_LENGTH.fullmatch(before):
        return True
    if any(rule.search(before) for rule in (_REFERS_ELSEWHERE, _ITS_LINE, _ANOTHER_LINES)):
        return False
    return bool(_ENDS_AT_COMMA.search(before) or _RUNS_ALONG.match(before))
