"""DMS/bearing normalization, quadrant/packed-DMS parsing, and azimuth enrichment."""

from __future__ import annotations

import re
from collections.abc import Callable

from mp_bearing import (
    COMPASS_POINTS,
    QUADRANT_PATTERN,
    bearing_to_azimuth,
    due_cardinal_to_azimuth,
    parse_packed_dms,
)
from mp_models import DeedCall, split_notes

from .metadata import read_course_length
from .normalizer import standardize_cardinal_directions
from .units import normalize_unit_token

_CARDINAL_ONLY_PATTERN = re.compile(
    r"(north|south|east|west|northeast|northwest|southeast|southwest|NE|NW|SE|SW)(?:erly|wardly)?",
    re.IGNORECASE,
)

# A decimal with a degree sign is read as packed DD.MM[SS[.s]] only when it has two
# decimals (minutes) or four or more (minutes, seconds, decimal seconds): "N 46.1631\u00b0 E"
# = 46\u00b016'31" (bug #43 tests pin these forms; no sample deed uses them). A one- or
# three-decimal value ("N 45.5\u00b0 E") cannot be minutes/seconds and may be decimal
# degrees, so it is never converted: azimuth stays None with
# AMBIGUOUS_DECIMAL_DEGREES_NOTE.
PACKED_DMS_PATTERN = re.compile(
    r"(N|S)\s+(\d{1,3}\.\d+)\u00b0\s*(E|W)",
    re.IGNORECASE,
)

AMBIGUOUS_DECIMAL_DEGREES_NOTE = "incomplete bearing - ambiguous decimal degrees"
_AMBIGUOUS_DECIMAL_DEGREES = re.compile(r"(?:N|S)\s+\d{1,3}\.(?:\d|\d{3})\u00b0\s*(?:E|W)", re.I)


_COMPACT_DMS_BEARING = re.compile(
    r"\b([NS])\s*(\d{1,3})\s*(?:-|d\b|d(?=\d)|deg\.?|degrees?)\s*"
    r"(?:(\d{1,2})\s*(?:-|m\b|m(?=\d)|min\.?|minutes?)\s*)?"
    r"(?:(\d{1,2}(?:\.\d+)?)\s*(s\b|sec\.?|seconds?)?\s*)?([EW])\b",
    re.IGNORECASE,
)


# A number group right after an identifier word ("Lot N 12-3 E", "Route N 9-1 E")
# is a label, never a bearing.
_IDENTIFIER_WORDS = (
    r"(?:lots?|blocks?|blk|routes?|rte|rt|highway|hwy|no|nos|number|unit"
    r"|parcel|tract|section|sec|map|plat|book|page|pg|sheet|phase|plan|instrument|deed"
    r"|file|exit|apt|suite|building|bldg)"
)
_IDENTIFIER_BEFORE = re.compile(
    r"(?:(?<![A-Za-z])" + _IDENTIFIER_WORDS + r"\.?|#)\s*$",
    re.IGNORECASE,
)
# Bare dashes ("N 45-30 E") carry no degree marker. They are a bearing after any
# word except an identifier and its label ("Parcel A N 12-3 E", "Section 12 N 1-2 E",
# "Book 1234 Page N 12-3 E"), which is a number group, never a bearing.
_DASHED_LABEL_BEFORE = re.compile(
    r"(?:(?<![A-Za-z])" + _IDENTIFIER_WORDS + r"\.?|#)[ \t]{0,3}(?:[A-Z]|\d{1,6}[A-Za-z]?)\s*$",
    re.IGNORECASE,
)


# Longest word any ``_ends_with`` pattern needs before its trailing whitespace.
_TAIL_WORD_WINDOW = 24


def _ends_with(pattern: re.Pattern[str], text: str, end: int) -> bool:
    """Return True when ``pattern`` (ending in ``\\s*$``) matches ``text`` just before ``end``.

    Equivalent to ``pattern.search(text[:end])`` for patterns whose non-space part
    is at most ``_TAIL_WORD_WINDOW`` characters, but only a bounded tail is
    scanned, so per-match checks stay linear in the text length. ``^`` still
    means the real start of ``text`` and lookbehinds still see earlier text.
    """
    word_end = end
    while word_end > 0 and text[word_end - 1].isspace():
        word_end -= 1
    return bool(pattern.search(text, max(0, word_end - _TAIL_WORD_WINDOW), end))


def _expand_compact_dms(text: str) -> str:
    """Rewrite dashed or d/m bearings (``N 45-30-00 E``, ``N 45d30m E``) with symbols."""

    def _repl(m: re.Match[str]) -> str:
        if _ends_with(_IDENTIFIER_BEFORE, text, m.start()):
            return m.group(0)
        numbers = text[m.start(2) : m.start(6)]
        if not re.search(r"\d\s*[dms]", numbers, re.IGNORECASE) and (
            _ends_with(_DASHED_LABEL_BEFORE, text, m.start())
        ):
            return m.group(0)
        minute_value, second_value = m.group(3), m.group(4)
        if minute_value is None and second_value is not None and m.group(5) is None:
            # Two parts ("N 45-30 E", "N 45d 30 E"): the trailing number is minutes,
            # unless an explicit seconds marker says otherwise.
            minute_value, second_value = second_value, None
        minutes = f"{minute_value}'" if minute_value else ""
        seconds = f'{second_value}"' if second_value else ""
        return f"{m.group(1).upper()} {m.group(2)}\u00b0{minutes}{seconds} {m.group(6).upper()}"

    return _COMPACT_DMS_BEARING.sub(_repl, text)


# Every degree/minute/second marker may be combined with any other (``North 34 degrees
# 02' 00" West``). Each number must carry its own marker, so a unit is never guessed.
# A marker may run straight into the closing cardinal (``North 45\u00b030'East``) but
# never into another word.
_MARK_END = r"(?!(?!(?:East|West|E|W)\b)[a-z])"
_DEG_MARK = rf"(?:\u00b0|\u00ba|\u02da|degrees?|deg\.?|d){_MARK_END}"
_MIN_MARK = rf"(?:'|\u2019|\u2032|minutes?|min\.?|m){_MARK_END}"
_SEC_MARK = rf"(?:\"|\u2033|\u201d|''|\u2019\u2019|seconds?|sec\.?|s){_MARK_END}"
_MARKED_DMS_BEARING = re.compile(
    rf"\b(N|S|North|South)\.?\s*(\d{{1,3}})\s*{_DEG_MARK}\s*"
    rf"(?:(\d{{1,2}})\s*{_MIN_MARK}\s*)?"
    rf"(?:(\d{{1,2}}(?:\.\d+)?)\s*{_SEC_MARK}\s*)?(E|W|East|West)\b",
    re.IGNORECASE,
)


def _expand_marked_dms(text: str) -> str:
    """Rewrite bearings with any mix of degree/minute/second markers into symbols."""

    def _repl(m: re.Match[str]) -> str:
        minutes = f"{m.group(3)}'" if m.group(3) else ""
        seconds = f'{m.group(4)}"' if m.group(4) else ""
        return (
            f"{m.group(1)[0].upper()} {m.group(2)}\u00b0{minutes}{seconds} {m.group(5)[0].upper()}"
        )

    return _MARKED_DMS_BEARING.sub(_repl, text)


# A hyphen between degrees and minutes with marked minutes/seconds: ``N 45-30' 15" E``,
# ``N 45-30'-15" E``, ``S 10-15' W``. The minute mark makes the hyphen a degree
# separator; a number group after an identifier word ("Lot N 12-3' E") stays a label.
_HYPHEN_MARKED_DMS_BEARING = re.compile(
    r"\b([NS])\.?\s*(\d{1,3})\s*-\s*(\d{1,2})\s*(?:'|\u2019|\u2032)\s*-?\s*"
    r"(?:(\d{1,2}(?:\.\d+)?)\s*(?:\"|\u2033|\u201d|''|\u2019\u2019)\s*)?([EW])\b",
    re.IGNORECASE,
)


def _expand_hyphen_marked_dms(text: str) -> str:
    """Rewrite hyphenated degrees with marked minutes/seconds into symbols."""

    def _repl(m: re.Match[str]) -> str:
        if _ends_with(_IDENTIFIER_BEFORE, text, m.start()) or _ends_with(
            _DASHED_LABEL_BEFORE, text, m.start()
        ):
            return m.group(0)
        seconds = f'{m.group(4)}"' if m.group(4) else ""
        return f"{m.group(1).upper()} {m.group(2)}\u00b0{m.group(3)}'{seconds} {m.group(5).upper()}"

    return _HYPHEN_MARKED_DMS_BEARING.sub(_repl, text)


# Tabular curve notation: explicit upper-case labels ("R=", "L=", "\u0394=", "CB=",
# "CH="/"C=") are the spelled-out curve elements, read through the one shared
# curve-element grammar. A label is a whole token followed by "=" and, for a
# length/angle, a number (for CB, a bearing letter); "D=" (degree of curve) and
# "A=" (arc or area) are ambiguous and stay unread, as does any unlabelled value.
_CURVE_LABELS = (
    (r"R", "radius of ", r"(?=(?:[-\u2212][ \t]*)?\.?\d)"),
    (r"L", "arc length of ", r"(?=(?:[-\u2212][ \t]*)?\.?\d)"),
    (r"[\u0394\u2206]|Delta", "delta of ", r"(?=(?:[-\u2212][ \t]*)?\.?\d)"),
    (r"CB", "chord bearing of ", r"(?=[NS](?![a-z]))"),
    (r"CH|C", "chord length of ", r"(?=(?:[-\u2212][ \t]*)?\.?\d)"),
)
_CURVE_LABEL_PATTERNS = tuple(
    (re.compile(rf"(?<![\w.])(?-i:{label})\s*=\s*{ahead}"), words)
    for label, words, ahead in _CURVE_LABELS
)


def _expand_curve_labels(text: str) -> str:
    """Spell out tabular curve labels ("R=100'" -> "radius of 100'")."""
    for pattern, words in _CURVE_LABEL_PATTERNS:
        text = pattern.sub(words, text)
    return text


# "North 29 degrees, 23 minutes, 50 seconds West", "North 71 degrees 54 minutes, 20 seconds
# West": commas between a word bearing's parts.
_COMMA_WORD_DMS = re.compile(
    r"\b(North|South)\s+(\d{1,3})\s+degrees?\s*,?\s*(\d{1,2})\s+minutes?\s*,?\s*"
    r"(?:(?:and\s+)?(\d{1,2}(?:\.\d+)?)\s+seconds?\s*,?\s*)?(East|West)\b",
    re.IGNORECASE,
)


def _expand_comma_word_dms(text: str) -> str:
    """Drop the commas inside a word bearing so it reads as one bearing."""
    return _COMMA_WORD_DMS.sub(
        lambda m: f"{m.group(1)} {m.group(2)} degrees {m.group(3)} minutes "
        + (f"{m.group(4)} seconds " if m.group(4) else "")
        + m.group(5),
        text,
    )


def _normalize_bearing_forms(text: str) -> str:
    """Rewrite every bearing form the parser accepts into abbreviated DMS."""
    return standardize_cardinal_directions(
        _expand_compact_dms(
            _expand_marked_dms(
                _expand_hyphen_marked_dms(_expand_curve_labels(_expand_comma_word_dms(text)))
            )
        )
    )


# Joins texts for a single normalization pass. No bearing pattern spans NUL, and "("
# is a clause boundary, so each later text is read exactly as if it stood alone.
_SEGMENT_BREAK = "\x00("


def _normalize_bearing_segments(
    segments: list[str],
    *,
    _normalizer: Callable[[str], str] | None = None,
) -> list[str]:
    """Normalize several texts in one pass; each result equals normalizing it alone.

    Only the first segment may contain ``_SEGMENT_BREAK``.
    """
    normalize_fn = _normalizer if _normalizer is not None else _normalize_bearing_forms
    joined = normalize_fn(_SEGMENT_BREAK.join(segments))
    return joined.rsplit(_SEGMENT_BREAK, len(segments) - 1)


_DUE_COURSE_BEARING = re.compile(r"\bdue\s+(?:north|south|east|west|[NSEW])\b", re.IGNORECASE)


def _course_bearing_spans(text: str) -> list[tuple[int, int]]:
    """Non-overlapping course-form bearings (quadrant, packed DMS, due) in normalized text."""
    spans = sorted(
        (m.start(), m.end())
        for pattern in (QUADRANT_PATTERN, PACKED_DMS_PATTERN, _DUE_COURSE_BEARING)
        for m in pattern.finditer(text)
    )
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start < merged[-1][1]:
            continue
        merged.append((start, end))
    return merged


def _format_quadrant(cardinal1: str, degrees: float, cardinal2: str) -> str:
    """Quadrant bearing as stated: seconds kept, never rounded into the next degree/minute."""
    total = round(degrees * 3600, 2)
    deg, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    if seconds == 0:
        return f"{cardinal1} {int(deg)}\u00b0{int(minutes):02d}' {cardinal2}"
    seconds_text = f"{seconds:05.2f}".rstrip("0").rstrip(".")
    return f"{cardinal1} {int(deg)}\u00b0{int(minutes):02d}'{seconds_text}\" {cardinal2}"


_N = r"(?:N|S|(?i:north|south))"
_EW = r"(?:E|W|(?i:east|west))"
_OUT_OF_RANGE_BEARING = re.compile(
    rf"\b{_N}\.?\s*(?P<deg>\d{{1,3}}(?:\.\d+)?)\s*(?P<sep>\u00b0|\u00ba|-|(?i:degrees?|deg\b\.?))"
    rf"(?P<rest>[^;,]{{0,40}}?)\s*(?<![A-Za-z]){_EW}(?![A-Za-z])"
)
_BEARING_PART = re.compile(
    r"\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<mark>['\u2032\u2019]|\"|\u2033|\u201d|(?i:minutes?|min\b\.?"
    r"|seconds?|sec\b\.?))?\s*-?"
)


def _has_out_of_range_bearing(text: str) -> bool:
    """Return True when ``text`` holds a quadrant bearing with an out-of-range component.

    One recogniser for letter or spelled cardinals, degree mark, hyphen or words, and
    any component: degrees above 90, or marked minutes or seconds of 60 or more. Bearing
    shape is required (cardinal, degrees with a mark, word or hyphen, optional minutes
    and seconds, cardinal), so "North 91 feet" and identifiers are not bearings, and an
    unmarked hyphen component alone never makes an identifier a bearing.
    """
    for match in _OUT_OF_RANGE_BEARING.finditer(text):
        rest = match.group("rest")
        parts: list[re.Match[str]] = []
        position = 0
        while position < len(rest.rstrip()):
            part = _BEARING_PART.match(rest, position)
            if part is None or part.end() == position:
                parts = []
                break
            parts.append(part)
            position = part.end()
        else:
            if len(parts) > 2:
                continue
            if float(match.group("deg")) > 90.0:
                return True
            for part in parts:
                if part.group("mark") and float(part.group("num")) >= 60.0:
                    return True
    return False


def extract_direction(text: str, *, strict: bool = True) -> str:
    """Extract direction/bearing from call text.

    Args:
        text: Call text
        strict: If True (default), invalid packed DMS raises ValueError. If False,
            returns the verbatim packed DMS token without fabricating an azimuth.

    Returns:
        Direction string (e.g., "S 56 deg 40' W" or "southwesterly")
    """
    packed_match = PACKED_DMS_PATTERN.search(text)
    quadrant_match = QUADRANT_PATTERN.search(text)
    if quadrant_match and (not packed_match or quadrant_match.start() <= packed_match.start()):
        return quadrant_match.group(0)

    if packed_match:
        cardinal1 = packed_match.group(1).upper()
        packed_value = float(packed_match.group(2))
        cardinal2 = packed_match.group(3).upper()
        if len(packed_match.group(2).split(".")[1]) in (1, 3):
            return packed_match.group(0)  # ambiguous decimal degrees: never converted
        try:
            decimal_degrees = parse_packed_dms(packed_value)
        except ValueError:
            if strict:
                raise
            return packed_match.group(0)
        total_seconds = round(decimal_degrees * 3600, 4)
        degree, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        seconds_text = f"{seconds:.4f}".rstrip("0").rstrip(".")
        if seconds < 10:
            seconds_text = f"0{seconds_text}"
        return f"{cardinal1} {int(degree)}\u00b0{int(minutes):02d}'{seconds_text}\" {cardinal2}"

    # "due {cardinal}" check -- must come before simple cardinal so "due North"
    # is captured as the full phrase, not truncated to "north".
    due_cardinal_match = re.search(
        r"\bdue\s+(north|south|east|west|N|S|E|W)\b",
        text,
        re.IGNORECASE,
    )
    if due_cardinal_match:
        return due_cardinal_match.group(0).lower()

    # Compound compass point check (32-point system) -- must come before
    # simple cardinal check so "North by East" is not truncated to "North"
    compound_compass_names = sorted(
        [name for name in COMPASS_POINTS if " " in name or "-" in name],
        key=len,
        reverse=True,
    )
    compound_compass_regex = (
        r"\b(" + "|".join(re.escape(name) for name in compound_compass_names) + r")\b"
    )
    compound_compass_match = re.search(compound_compass_regex, text, re.IGNORECASE)
    if compound_compass_match:
        return compound_compass_match.group(0).lower()

    cardinal_pattern = (
        r"\b(north(?:erly|wardly)?|south(?:erly|wardly)?|east(?:erly|wardly)?|west(?:erly|wardly)?|"
        r"northeast(?:erly|wardly)?|northwest(?:erly|wardly)?|southeast(?:erly|wardly)?|southwest(?:erly|wardly)?)\b"
    )

    cardinal_match = re.search(cardinal_pattern, text, re.IGNORECASE)
    abbrev_match = re.search(r"\b(NE|NW|SE|SW)\b", text, re.IGNORECASE)
    if cardinal_match and (not abbrev_match or cardinal_match.start() <= abbrev_match.start()):
        return cardinal_match.group(0).lower()
    if abbrev_match:
        return abbrev_match.group(0).lower()

    return ""


def extract_distance_alternate(text: str) -> float:
    """Return the course length in feet stated in ``text``, read by length role.

    Accepts unit-word and foot-mark lengths ("125.26' along..."), exactly as
    ``read_course_length``: a tie, offset, width, monument depth or record length
    is never returned, nor a choice among several course lengths.

    Args:
        text: Call text

    Returns:
        Distance in feet (0.0 when the text states no single course length in feet)
    """
    reading = read_course_length(text)
    if reading.ambiguous or normalize_unit_token(reading.unit) != "feet":
        return 0.0
    return reading.value


_INCOMPLETE_BEARING_NOTES = frozenset(
    {"incomplete bearing", "incomplete bearing - cardinal only", AMBIGUOUS_DECIMAL_DEGREES_NOTE}
)


def _without_incomplete_bearing_note(notes: str) -> str | None:
    """Return ``notes`` without its incomplete-bearing note, everything else verbatim.

    Verbatim deed wording (record calls, stated exceptions, ...) is kept whole, even
    when it holds "; " (``split_notes``).
    """
    parts = [part for part in split_notes(notes) if part and part not in _INCOMPLETE_BEARING_NOTES]
    return "; ".join(parts) or None


def enrich_calls_with_azimuths(calls: list[DeedCall]) -> list[DeedCall]:
    """Add azimuths to calls that have quadrant bearings but missing azimuths.

    Also resolves 'due {cardinal}' directions that were not yet converted.
    When a due-cardinal azimuth is resolved, any "incomplete bearing" notes
    are cleared since the bearing is now complete.

    Args:
        calls: List of DeedCall objects

    Returns:
        List of enriched DeedCall objects
    """
    enriched = []
    for call in calls:
        if call.bearing_quadrant and call.bearing_azimuth_deg_from_north is None:
            azimuth = bearing_to_azimuth(call.bearing_quadrant)
            if azimuth is not None:
                enriched.append(call.model_copy(update={"bearing_azimuth_deg_from_north": azimuth}))
            else:
                enriched.append(call)
        elif call.bearing_azimuth_deg_from_north is None and call.direction_text:
            # Try due-cardinal enrichment for calls missed during initial extraction
            due_az = due_cardinal_to_azimuth(call.direction_text)
            if due_az is not None:
                updates: dict[str, object] = {
                    "bearing_azimuth_deg_from_north": due_az,
                }
                # Clear the incomplete-bearing note; every other note stays intact.
                if call.notes:
                    updates["notes"] = _without_incomplete_bearing_note(call.notes)
                enriched.append(call.model_copy(update=updates))
            else:
                enriched.append(call)
        else:
            enriched.append(call)
    return enriched
