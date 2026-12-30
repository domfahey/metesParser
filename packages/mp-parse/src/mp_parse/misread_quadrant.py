"""Remove a due direction that is left over from a misread quadrant bearing (ADR 0011).

"N 45o E 100 feet" is normalized to "due North 45o E 100 feet", which reads as due North.
The leftovers of the quadrant then stand directly after the due direction. This check runs
after a course has been read and judges only those words: a number there must be a length,
and a second direction there is no due direction. What the course says further on (streets,
section lines, neighbours, witness trees) is not read, and neither is whose bearing a
direction is.

The check can only remove a bearing; it never supplies one, nor a length or an endpoint.
"""

from __future__ import annotations

import re

from mp_bearing import due_cardinal_to_azimuth
from mp_models import (
    UNACCOUNTED_BEARING_NOTE_PREFIX,
    VERBATIM_NOTE_PREFIXES,
    DeedCall,
    split_notes,
)

from .dms_forms import _DUE_COURSE_BEARING
from .units import VULGAR_FRACTIONS

_I = re.IGNORECASE
_WINDOW = 120  # characters read on either side of a due direction
_QUOTED = 60

_NUMBER = r"(?:\d+,\d{1,2}(?!\d)|\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)"
_SLASHED = r"\d+\s*[/⁄]\s*\d+"
_SMALL_NUMBER = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
    r"|(?:thir|four|fif|six|seven|eigh|nine)teen"
    r"|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|half)"
)
_FRACTION = (
    rf"(?:\s*[-&]?\s*(?:and\s+)?(?:{_SLASHED}|[{VULGAR_FRACTIONS}])"
    r"|\s+and\s+(?:(?:a|an|one|two|three)[\s-]+)?(?:half|quarters?|fourths?|thirds?)\b)?"
)
_LEADING_NUMBER = re.compile(
    rf"(?:[\s,:;]|\.(?!\d))*(?:(?P<fraction>{_SLASHED})|(?P<value>{_NUMBER}){_FRACTION})", _I
)
_ZERO_ANGLE = re.compile(  # "due North 0°00'00\" 100 feet" states due North twice
    r"[\s,]*0+\s*(?:[°º˚]|degrees?\b)(?:\s*0+\s*(?:['’′]|minutes?\b))?"
    r"(?:\s*0+\s*(?:[\"”″]|seconds?\b))?",
    _I,
)
_APPROXIMATELY = r"(?:\s*,?\s*\(?\s*(?:more\s+or\s+less|plus\s+or\s+minus|\+\s?/\s?-|±)\s*\)?)?"
_UNIT = re.compile(
    rf"\s*(?:\([^()]{{0,60}}\)\s*)?{_APPROXIMATELY}\s*-?\s*"
    r"(?:(?:lineal|linear|english|american|french|survey|engineer|u\.?\s?s\.?|measured|full)\s+){0,3}"
    r"(?:feet|foot|ft|chains?|chs?|links?|lks?|rods?|rds?|poles?|perch(?:es)?|yards?|yds?"
    r"|met(?:er|re)s?|m|miles?|varas?|arpents?|toises?|furlongs?|inch(?:es)?|in)(?![A-Za-z])\.?",
    _I,
)
_FOOT_MARK = re.compile(r"\s*['’′´ʹ](?!['’′´ʹ])")
_INCHES = re.compile(
    rf"\s*-?\s*(?:{_SLASHED}|{_NUMBER}{_FRACTION})\s*(?:[\"”″ʺ]|''|’’|in(?:ch(?:es)?)?\b\.?)", _I
)
# After a number with no unit, the course may only end or go on to its endpoint.
_NO_UNIT_NEEDED = re.compile(
    rf"\s*(?:\([^()]{{0,60}}\)\s*)?{_APPROXIMATELY}\s*,?\s*"
    r"(?:$|[;.](?:\s|$)|(?:to|along|thence|with|parallel|passing|through|by)\b)",
    _I,
)
# Another number or a bare direction next shows that the first number was degrees.
_ANGLE_GOES_ON = re.compile(
    rf"[\s,;.&-]*(?:the\s+)?(?:\d|one\b|a\s+(?:quarter|half)|{_SMALL_NUMBER}\b)", _I
)

_PLACE = (
    rf"(?:['’]?ly\s+)?(?:{_SLASHED}\s*(?:corner|cor|of|line|section|sec)|of|from|line|lines|side|street|st|avenue|ave|road|rd|drive|dr|lane|ln|blvd"
    r"|boulevard|highway|parkway|route|right|r/w|row|boundary|corner|half|quarter|edge|bank"
    r"|margin|property|section|lot|end|part|portion|wall|fence|easement|bounds?)\b"
)
_ACROSS = {
    azimuth: rf"(?:(?:{letters})(?![A-Za-z/'’-])|(?:{words})(?:erly|wardly|wards?)?(?![A-Za-z'’-]))"
    for azimuths, letters, words in (
        ((0.0, 180.0), "E|W", "east|west"),
        ((90.0, 270.0), "N|S", "north|south"),
    )
    for azimuth in azimuths
}
_COMPOUND = r"(?:[NS]\.?\s?[EW]|(?:north|south)(?:east|west)(?:erly|wardly|wards?)?)(?![A-Za-z'’])"
# "N 45 E", "N 45' more or less E", "N 45' along E 100", "N 45 feet 30 E".
_ANGLE = (
    rf"(?:(?:and\s+)?(?:\d{{1,2}}(?:\.\d+)?(?:\s*[/⁄]\s*\d+)?|(?:one[\s-]+)?{_SMALL_NUMBER}\b)"
    r"\s*(?:['’′\"”″°º˚]|(?:degrees?|deg|minutes?|min|seconds?|sec)\b\.?)?[\s,-]*)"
)
_CLOSED = {
    azimuth: re.compile(
        rf"[\s,;&:–—-]*(?:and\s+)?{_APPROXIMATELY}\s*,?\s*"
        rf"(?:(?P<angle>{_ANGLE}{{1,3}}+)(?:to\s+the\s+)?|(?P<via>(?:along|to|by)\s+))?"
        rf"{across}\.?+(?!\s*{_PLACE})\s*+(?P<next>\S{{0,12}})",
        _I,
    )
    for azimuth, across in _ACROSS.items()
}
# A direction right after the due direction: "due North East", "due North by East".
_SECOND = {
    azimuth: re.compile(
        rf"[\s,(/-]*(?:by[\s-]+)?(?:{across}|{_COMPOUND})\.?+(?!\s*{_PLACE})[\s,)]*(?P<next>[A-Za-z]*)",
        _I,
    )
    for azimuth, across in _ACROSS.items()
}
_BY_ANGLE = {
    azimuth: re.compile(
        rf"[\s,]*by\s+(?:{_NUMBER}(?!\d|st|nd|rd|th)|{_SMALL_NUMBER}\b)[^;,]{{0,40}}?"
        rf"(?<![A-Za-z]){across}(?!\.?\s*{_PLACE})",
        _I,
    )
    for azimuth, across in _ACROSS.items()
}
_WORDED_ANGLE = re.compile(rf"[\s,]*(?:{_SMALL_NUMBER}[\s-]+){{1,4}}(?:degrees?|points?)\b", _I)
_ANGLE_BEFORE = re.compile(
    r"(?:degrees?|deg\b\.?|[°º˚]|points?)[^;,]{0,30}?(?<![A-Za-z])(?:east|west|north|south|[NSEW])\.?"
    r"\s+(?:of|from)\s+(?:a\s+)?$",
    _I,
)
# After a second direction these words go on with the course; another word makes it a name.
_GOES_ON = frozenset(
    "a about along and approximately at binding bounded by continuing crossing distance following "
    "for in measuring on parallel passing proceeding running the thence through to with".split()
)


def _block_misread_quadrant(call: DeedCall, reading: str) -> DeedCall:
    """Return ``call``, without its due direction when a misread quadrant left it.

    ``reading`` is what the course was read from. Only the azimuth and the notes can
    change. A failure inside the check blocks the course; it never drops it.
    """
    azimuth = call.bearing_azimuth_deg_from_north
    if azimuth is None or call.bearing_quadrant:
        return call
    try:
        phrase = _leftover(reading, azimuth, call.distance_ft)
        if phrase is None:
            return call
        note = _note(phrase)
        # Verbatim notes stay last: a later fixed note is split from them as before.
        notes = split_notes(call.notes)
        verbatim = (i for i, n in enumerate(notes) if n.startswith(VERBATIM_NOTE_PREFIXES))
        at = next(verbatim, len(notes))
        return _without_bearing(call, "; ".join((*notes[:at], note, *notes[at:])))
    except Exception:  # an error here must not turn into a skipped course
        note = _note(reading[:_QUOTED])
        return _without_bearing(call, f"{note}; {call.notes}" if call.notes else note)


def _without_bearing(call: DeedCall, notes: str) -> DeedCall:
    return call.model_copy(update={"bearing_azimuth_deg_from_north": None, "notes": notes})


def _note(phrase: str) -> str:
    """The note that quotes ``phrase``; a semicolon in it would start another note."""
    quoted = " ".join(phrase.replace(";", ",").split())
    return f"{UNACCOUNTED_BEARING_NOTE_PREFIX}{quoted!r}"


def _leftover(text: str, azimuth: float, length: float | None) -> str | None:
    """The wording at a due direction that a misread quadrant left, if there is any.

    ``text`` is normalized, so "N 45o E" is quoted as "due North 45o E".
    """
    text = " ".join(text.split())
    first = True
    for due in _DUE_COURSE_BEARING.finditer(text):
        if due_cardinal_to_azimuth(due.group().replace("ſ", "s")) != azimuth:
            continue
        before = text[max(0, due.start() - _WINDOW) : due.start()]
        angle = _ANGLE_BEFORE.search(before) if first else None
        if angle:  # "10 degrees east of due North"
            return text[max(0, due.start() - _QUOTED) : due.end()]
        after = text[due.end() : due.end() + _WINDOW]
        if _is_leftover(after, azimuth) or (first and _is_another_number(after, length)):
            return text[due.start() : due.start() + _QUOTED]
        first = False
    return None


def _is_leftover(after: str, azimuth: float) -> bool:
    """True when the words directly after a due direction belong to a misread quadrant."""
    zero = _ZERO_ANGLE.match(after)
    after = after[zero.end() :] if zero else after
    second = _SECOND[azimuth].match(after)
    if second:
        following = second.group("next").lower()
        return not following or following in _GOES_ON
    if _BY_ANGLE[azimuth].match(after) or _WORDED_ANGLE.match(after):
        return True
    number = _LEADING_NUMBER.match(after)
    return number is not None and not _is_length(_value(number), after[number.end() :], azimuth)


def _value(number: re.Match[str]) -> float:
    return float((number.group("value") or "0").replace(",", ""))


def _is_another_number(after: str, length: float | None) -> bool:
    """True for a number that could be degrees, has no written unit and is not the length.

    "N 45' F. 100 feet": the course is 100 feet long, so the 45 is not its length.
    """
    number = _LEADING_NUMBER.match(after)
    if number is None or number.group("value") is None or length is None:
        return False
    value = _value(number)
    if not 0 < value <= 90 or _UNIT.match(after[number.end() :]):
        return False
    return abs(value - length) >= 1


def _is_length(value: float, rest: str, azimuth: float) -> bool:
    """True when a number followed by ``rest`` is the course's length, not its degrees."""
    unit = _UNIT.match(rest)
    if unit:
        return not _closes(rest[unit.end() :], azimuth, could_be_degrees=False)
    foot_mark = _FOOT_MARK.match(rest)
    if foot_mark:
        rest = rest[foot_mark.end() :]
        inches = _INCHES.match(rest)
        rest = rest[inches.end() :] if inches else rest
        if value <= 90 and re.match(r"[\s&-]*\d", rest):
            return False  # "N 45' 30\" 100 feet": minutes, seconds and then the length
        return not _closes(rest, azimuth, could_be_degrees=value <= 90)
    end = _NO_UNIT_NEEDED.match(rest)
    if end is None:
        return False
    return not (
        _ANGLE_GOES_ON.match(rest[end.end() :])
        or _closes(rest, azimuth, could_be_degrees=True)
        or _closes(rest[end.end() :], azimuth, could_be_degrees=True)
    )


def _closes(rest: str, azimuth: float, *, could_be_degrees: bool) -> bool:
    """True when ``rest`` starts with the direction that closes a quadrant."""
    closed = _CLOSED[azimuth].match(rest)
    if closed is None:
        return False
    if closed.group("angle") or could_be_degrees and not closed.group("via"):
        return True
    # A real length: only a direction with its own length or nothing after it counts.
    following = closed.group("next")
    own_length = re.match(r"\d+(?!\d|st|nd|rd|th)", following, _I)
    return not re.match(r"\s*[,;]", rest) and (not following or own_length is not None)
