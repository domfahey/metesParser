"""DMS/bearing normalization, quadrant/packed-DMS parsing, and azimuth enrichment."""

from __future__ import annotations

import re
from collections.abc import Callable

from mp_bearing import (
    COMPASS_POINTS,
    QUADRANT_PATTERN,
    bearing_to_azimuth,
    dms,
    due_cardinal_to_azimuth,
)
from mp_models import AMBIGUOUS_DECIMAL_DEGREES_NOTE as AMBIGUOUS_DECIMAL_DEGREES_NOTE
from mp_models import DeedCall, split_notes

from .metadata import read_course_length
from .normalizer import is_course_length, standardize_cardinal_directions
from .units import LENGTH_NUMBER, LENGTH_UNIT, normalize_unit_token

# Keep existing parser aliases for the shared bearing grammar.
PACKED_DMS_PATTERN = dms.PACKED_DMS_PATTERN
_MARK_END = dms.MARK_END
_DEG_MARK = dms.DEGREE_MARK
_MIN_MARK = dms.MINUTE_MARK
_SEC_MARK = dms.SECOND_MARK
_COMMA_WORD_DMS = dms.COMMA_WORD_DMS
_COMPACT_DMS_BEARING = dms.COMPACT_DMS_BEARING
_HYPHEN_MARKED_DMS_BEARING = dms.HYPHEN_MARKED_DMS_BEARING
_MARKED_DMS_BEARING = dms.MARKED_DMS_BEARING

_CARDINAL_ONLY_PATTERN = re.compile(
    r"(north|south|east|west|northeast|northwest|southeast|southwest|NE|NW|SE|SW)(?:erly|wardly)?",
    re.IGNORECASE,
)


def _is_ambiguous_decimal_bearing(text: str) -> bool:
    """Return True for a whole degree-sign bearing that may be decimal degrees, not DD.MMSS."""
    match = PACKED_DMS_PATTERN.fullmatch(text)
    return match is not None and dms.is_ambiguous_packed_dms(match.group(2))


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
        minute_value, second_value = dms.compact_dms_parts(m)
        minutes = f"{minute_value}'" if minute_value else ""
        seconds = f'{second_value}"' if second_value else ""
        return f"{m.group(1).upper()} {m.group(2)}\u00b0{minutes}{seconds} {m.group(6).upper()}"

    return _COMPACT_DMS_BEARING.sub(_repl, text)


def _expand_marked_dms(text: str) -> str:
    """Rewrite bearings with any mix of degree/minute/second markers into symbols."""

    def _repl(m: re.Match[str]) -> str:
        minutes = f"{m.group(3)}'" if m.group(3) else ""
        seconds = f'{m.group(4)}"' if m.group(4) else ""
        return (
            f"{m.group(1)[0].upper()} {m.group(2)}\u00b0{minutes}{seconds} {m.group(5)[0].upper()}"
        )

    return _MARKED_DMS_BEARING.sub(_repl, text)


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


_N = r"(?:N|S|(?i:north|south))"
_EW = r"(?:E|W|(?i:east|west))"
# A quadrant-shaped token in any notation: cardinal, a number with degree, minute or
# second marks or words only, cardinal.
_BEARING_SHAPE = re.compile(
    rf"(?<![A-Za-z0-9]){_N}\.?\s*\d(?:[\d\s.\-\u00b0\u00ba\u02da'\u2018\u2019\u2032\"\u201c\u201d\u2033]"
    rf"|(?i:degrees?|deg|minutes?|min|seconds?|sec|and|[dms])){{0,40}}?{_EW}(?![A-Za-z])"
)


def _format_quadrant(cardinal1: str, degrees: float, cardinal2: str) -> str:
    """Quadrant bearing as stated: seconds kept, never rounded into the next degree/minute."""
    total = round(degrees * 3600, 2)
    deg, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    if seconds == 0:
        return f"{cardinal1} {int(deg)}\u00b0{int(minutes):02d}' {cardinal2}"
    seconds_text = f"{seconds:05.2f}".rstrip("0").rstrip(".")
    return f"{cardinal1} {int(deg)}\u00b0{int(minutes):02d}'{seconds_text}\" {cardinal2}"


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


_DUE_CARDINAL = re.compile(r"\bdue\s+(?:north|south|east|west|[NSEW])\b", re.IGNORECASE)
# A single letter before a slash is an abbreviation ("w/ the line", "n/f Smith") unless
# another compass letter or "ly" follows ("N/E", "E/ly").
_CARDINAL_WORD = (
    r"(?:(?:north|south)(?:east|west)?|east|west)(?:erly|ward(?:ly)?|ern)?\b"
    r"|[NSEW]\b(?!/(?!(?:[NSEW]|ly)\b))"
)
# A street, side or owner after a compass word names a boundary ("by West Street",
# "by Eastman's lot", "Due North Drive"), not a direction.
_NAME = (
    r"[\s.]*(?:street|st|road|rd|avenue|ave|boulevard|blvd|drive|dr|lane|ln|highway|hwy"
    r"|way|court|ct|place|pl|trail|parkway|pkwy|circle|terrace|turnpike|pike|farms?|row"
    r"|alley|square|plaza|path|bank|branch|fork|end|creek|river|run|brook|side|line|main"
    r"|[A-Za-z]+'s)\b"
)
# "due North East", "due north-east", "due N.E.", "due north by east": a compound
# direction, not the due direction it starts with. After "by" or "and", a capitalised
# name ("by East Market Street", "and E. J. Brown") is a boundary, not a direction.
_COMPOUND_AFTER_DUE = re.compile(
    rf"[\s.:+|\u00d7\-\u2010-\u2015\u2212/&(]*(?:(?:or|then)\s+)?(?:{_CARDINAL_WORD})(?!{_NAME})"
    # After a comma a compass word may begin a description ("due North, East of the
    # road, 100 feet"); it is part of the direction when a number, the clause end or
    # the next words of the course follow it ("due North, East 100 feet").
    rf"|[\s.]*,[\s.,]*(?:(?:or|then)\s+)?(?:{_CARDINAL_WORD})"
    r"(?=[\s.,]*(?:\d|$|;|(?:to|thence|feet)\b))"
    rf"|[\s.,]*(?:and|by)\s+(?:{_CARDINAL_WORD})(?!{_NAME})(?![\s.]+(?-i:[A-Z]))",
    re.IGNORECASE,
)
_NAME_AFTER_DUE = re.compile(_NAME, re.IGNORECASE)
_LENGTH = re.compile(rf"{LENGTH_NUMBER}\s*(?:\([^()]{{0,40}}\)\s*)?{LENGTH_UNIT}", re.IGNORECASE)
_DEGREES = re.compile(r"\d\s*(?:[\u00b0\u00ba\u02da]|degrees?\b|deg\b)", re.IGNORECASE)
# "due North of a stone", "due North thereof": the phrase locates a point.
# ("due North of 100 feet" is an awkward own bearing.)
_LOCATES_AFTER = re.compile(r"[\s.]*,?\s*(?:of\b(?!\s*\d)|thereof\b|therefrom\b)", re.IGNORECASE)
# Words that make the due direction another line's or an offset from it ("at right
# angles to due East", "10 degrees east of due North", "parallel with the line which
# runs due North", "concave due North").
# "on a bearing of due North" and "a tangent bearing of due North" state the
# direction; a line the course follows ("with said line due North") is not one whose
# direction is quoted unless a verb says so ("with the line which runs due North").
_ARTICLE = r"(?:\s++(?:a|an|the|said))?"
_LINE = r"\s++(?:line|fence|meridian|course)"
_GOVERNED_BEFORE = re.compile(
    r"(?:\b(?<!bearing\s)(?<!direction\s)(?<!course\s)(?<!tangent\s)of"
    rf"|\b(?:from|to|with|not|concave|convex)){_ARTICLE}\s*+,?\s*+$"
    rf"|\b(?:to|from){_ARTICLE}{_LINE}\s*+,?\s*+$"
    rf"|\b(?:of|from|to|(?:parallel|angles?|degrees?)\s+with){_ARTICLE}"
    r"\s++(?:bearing|course|direction)(?:\s++of)?\s*+,?\s*+$"
    rf"|\b(?:of|from|to|with){_ARTICLE}{_LINE}(?:\s++(?:which|that))?"
    r"\s++(?:runs?|running|bears?|bearing|lies|lying)\s*+,?\s*+$",
    re.IGNORECASE,
)
# "turning to a course of due North": the course's own new direction, unless the turn
# is measured from it ("turning at right angles to a course of due North").
_TURNS_TO = re.compile(
    r"\b(?:turn|chang|alter|bend|deflect|swing|veer|shift)\w*+"
    r"(?:(?!\b(?:angles?|parallel|perpendicular|normal)\b)[^;,]){0,40}?"
    rf"\s(?:un)?to{_ARTICLE}\s++(?:bearing|course|direction)(?:\s++of)?\s*+,?\s*+$",
    re.IGNORECASE,
)
# A curve's central angle is not degrees stated for its tangent.
_CURVE_ANGLE = re.compile(
    r"\b(?:central\s+angle|delta(?:\s+angle)?|deflection\s+angle)\b[^;,]*", re.IGNORECASE
)
# On a curve, these also state its angle ("through an angle of 30 degrees", "with an
# included angle of 30 degrees", "through 30 degrees").
_CURVE_CONTEXT = re.compile(r"\b(?:curve|curving|arc)\b", re.IGNORECASE)
_WORDED_CURVE_ANGLE = re.compile(
    r"\b(?:through|subtending|(?:with|having)\s+an?(?:\s+\w+)?\s+angle"
    r"|(?:included|interior|intersection|sweep)\s+angle)\b[^;,]*",
    re.IGNORECASE,
)
_COMPASS_WORD = re.compile(r"\b(?:[NSEW]|North|South|East|West)\b", re.IGNORECASE)


def _drop_curve_angle(angle: re.Match[str]) -> str:
    """Blank a curve's angle, unless a compass word shows it is really a bearing."""
    return angle.group(0) if _COMPASS_WORD.search(angle.group(0), 5) else " "


# The course's end point, directly before the due direction ("100 feet to a point due
# North and 20 feet from a stone", "to a stake 20 feet due North of the corner").
_TERMINUS_BEFORE = re.compile(
    r"(?<!\bnext\s)\b(?:un)?to\s+(?!the\s+(?:right|left|rear)\b)"
    r"(?:(?:a|an|the|said|another|two|three)\s+)?(?:[\w.\-]+\s+){0,2}?(?:point|stake|pin|pipe"
    r"|stone|corner|monument|post|tree|oak|marker|nail|spike|bound|hub|iron|rod|mark)s?\b"
    rf"(?:\s++(?:lying|being|situated?|located|which\s+is|that\s+is|distant)|\s++{_LENGTH.pattern})*+"
    r"\s*+,?\s*+$",
    re.IGNORECASE,
)


def _due_direction(text: str, match: re.Match[str]) -> str:
    """Return the due direction if it is the course's own, else the phrase verbatim.

    A due direction is not the course's own when it locates a point ("of", "thereof"),
    follows the course's "to a point ..." clause, is governed by an angle or offset
    word, starts a compound direction or a street name, or is followed by degrees or
    by a number that is not a length. A phrase that is not converted leaves the
    azimuth empty.
    """
    # Only the wording just before the due direction can disqualify it.
    window = max(0, match.start() - 200)
    before = text[window : match.start()]
    after = text[match.end() : match.end() + 300]
    to_length = _LENGTH.search(after)
    ahead = after[: to_length.start()] if to_length else after
    disqualified_before = _TERMINUS_BEFORE.search(before)
    if not disqualified_before and not _TURNS_TO.search(before):
        disqualified_before = _GOVERNED_BEFORE.search(before)
    angles = _CURVE_ANGLE.sub(_drop_curve_angle, ahead.split(";")[0])
    if _CURVE_CONTEXT.search(text):
        angles = _WORDED_CURVE_ANGLE.sub(_drop_curve_angle, angles)
    digit = re.match(r"[\s.,]*(?=\d)", after)
    number_after = digit is not None and not is_course_length(after, digit.end())
    if not (
        disqualified_before
        or _LOCATES_AFTER.match(after)
        or _COMPOUND_AFTER_DUE.match(after)
        or _NAME_AFTER_DUE.match(after)
        or _DEGREES.search(angles)
        or number_after
    ):
        return match.group(0).lower()
    # Keep the wording that disqualifies it, so the phrase is never a bare "due North".
    start = window + disqualified_before.start() if disqualified_before else match.start()
    clause = re.match(r"[^;]{0,40}", after)
    phrase = text[start : match.end() + (len(clause.group(0)) if clause else 0)].strip()
    return phrase if due_cardinal_to_azimuth(phrase) is None else text.strip()


def extract_direction(text: str, *, strict: bool = True) -> str:
    """Extract direction/bearing from call text.

    Args:
        text: Call text
        strict: Kept for existing callers; it has no effect. A degree-sign decimal
            that may be decimal degrees is returned verbatim, never converted or raised.

    Returns:
        Direction string (e.g., "S 56 deg 40' W" or "southwesterly")
    """
    packed_match = PACKED_DMS_PATTERN.search(text)
    quadrant_match = QUADRANT_PATTERN.search(text)
    if quadrant_match and (not packed_match or quadrant_match.start() <= packed_match.start()):
        return quadrant_match.group(0)

    if packed_match:
        cardinal1 = packed_match.group(1).upper()
        cardinal2 = packed_match.group(3).upper()
        if dms.is_ambiguous_packed_dms(packed_match.group(2)):
            return packed_match.group(0)  # ambiguous decimal degrees: never converted
        degree = int(float(packed_match.group(2)))
        return f"{cardinal1} {degree}\u00b000'00\" {cardinal2}"

    # "due {cardinal}" check -- must come before simple cardinal so "due North"
    # is captured as the full phrase, not truncated to "north".
    due_cardinal_match = _DUE_CARDINAL.search(text)
    if due_cardinal_match:
        return _due_direction(text, due_cardinal_match)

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
