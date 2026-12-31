"""Straight-course length extraction, compound units, and length role classification."""

from __future__ import annotations

import math
import re
from re import Match
from typing import NamedTuple

from mp_bearing import QUADRANT_PATTERN
from mp_bearing.dms import PACKED_DMS_PATTERN
from mp_models import ConversionFactors

from .normalizer import _has_unresolved_decimal_wrap, _join_decimal_wraps
from .units import (
    LENGTH_NUMBER,
    LENGTH_UNIT,
    NUMERIC_DASHES,
    UNIT_TOKEN,
    VULGAR_FRACTIONS,
    is_foot_mark,
    normalize_unit_token,
    parse_number,
)

# Without "and", only these (larger, smaller) unit pairs form a compound
# distance ("2 chains 20 links"). Equivalent units (pole/rod/perch) and
# unrelated adjacent measurements ("150 feet, 3 rods north of ...") never sum.
_IMPLICIT_COMPOUND_PAIRS = {
    ("chain", "link"),
    ("pole", "link"),
    ("rod", "link"),
    ("perch", "link"),
}


_EQUIVALENT_UNITS = {"pole", "rod", "perch"}
_FOOT_SPELLINGS = {"feet", "foot", "ft"}


def _same_unit_family(first: str, second: str) -> bool:
    return (
        first == second
        or (first in _EQUIVALENT_UNITS and second in _EQUIVALENT_UNITS)
        or (first in _FOOT_SPELLINGS and second in _FOOT_SPELLINGS)
    )


def _singular_unit(unit: str) -> str:
    unit = " ".join(unit.lower().split())
    return unit.removesuffix("es") if unit.endswith("ches") else unit.removesuffix("s")


# --- Straight-course length roles ----------------------------------------------------
# Every length on a course is classified by its context. Only a COURSE length (or a
# stated TOTAL, which wins) measures the course. A TIE locates a point ("distant 10
# feet from", "said pin being 2 feet from", "3 rods north of the oak"), a WIDTH
# describes a road ("50 feet wide"), a parenthetical length restates or describes
# ("(100.5 feet per deed)"), and a STATION marks a point passed on the line ("passing
# a pin at 30 feet") and a DIMENSION sizes a feature ("a fence 4 feet high"); none of
# these is the course length. A DEPTH ("150 feet deep", "100 feet long") is the course
# length only when no other course length is stated. A PARTIAL length ("70 feet
# more", "a further distance of") is only part of the course. Several course lengths,
# or a partial length without a stated total, are ambiguous: none is chosen.
COURSE_LENGTH_AMBIGUOUS_NOTE = "course length ambiguous: {values}"
TIE_BEFORE_PATTERN = re.compile(
    r"(?<![A-Za-z])(?:distant|being(?:\s+also)?|which\s+(?:is|lies)|that\s+is|lying"
    r"|located|situated)\s*,?\s*$",
    re.IGNORECASE,
)
# Lengths (possibly compound) and an optional "more or less" before a suffix label.
LENGTH_RUN = rf"(?:\s*,?\s*(?:and\s+)?{LENGTH_NUMBER}\s*{UNIT_TOKEN}\b\.?)*\s*,?\s*"
# "... 2 feet from|of <object>": a tie, unless it is the first length stated.
TIE_AFTER_PATTERN = re.compile(
    LENGTH_RUN + r"(?:more\s+or\s+less\s*,?\s*)?(?:from|of)\s+\S", re.IGNORECASE
)
_DIRECTION_WORD = (
    r"(?:(?:north|south)(?:[\s-]*(?:east|west))?|east|west|[NS][EW])(?:erly|wardly|wards?)?"
)
# "... 68 feet Southeastwardly from <object>", "3 rods north of the oak".
_DIRECTED_TIE_AFTER = re.compile(
    r"\s*,?\s*(?:more\s+or\s+less\s*,?\s*)?(?:in\s+an?\s+)?"
    + _DIRECTION_WORD
    + r"(?:\s+direction)?\s*,?\s+(?:from|of)\b",
    re.IGNORECASE,
)
# "... 50 feet distant from|off <object>", "50 feet (measured) at right angles from",
# "10 feet from and parallel to|with <object>": a separation from an object, even
# when it is the first length stated.
_OFFSET_AFTER = re.compile(
    r"\s*,?\s*(?:more\s+or\s+less\s*,?\s*)?(?:"
    r"(?:distant|distance)\s+(?:from|of)\b"
    r"|off\b(?!\s+(?:to|at)\b)"
    r"|(?:\(?\s*measured\s*\)?\s*)?at\s+(?:a\s+)?right\s+angles?\s+(?:from|to)\b"
    r"|(?:distant\s+)?from\s+and\s+parallel\s+(?:to|with)\b)",
    re.IGNORECASE,
)
# "parallel to|with and 10 feet (distant) from <object>": the length is the offset.
_PARALLEL_AND_BEFORE = re.compile(r"\bparallel\s+(?:to|with)\s+and\s*$", re.IGNORECASE)
_OFFSET_FROM_AFTER = re.compile(r"\s*,?\s*(?:distant\s+)?(?:from|of)\b", re.IGNORECASE)
_LENGTH_JUST_BEFORE = re.compile(rf"{LENGTH_NUMBER}\s*{UNIT_TOKEN}\b\.?\s*,?\s*$", re.IGNORECASE)
# "said point (also) being ...": every later length locates that point. A line the
# course runs along ("East Line of said Section being also the Centerline of Ridge
# Road") is described, not a point located.
_LINE_NOUN_BEFORE = "".join(
    rf"(?<!\b{noun}\s)"
    for noun in ("line", "lines", "section", "road", "street", "avenue", "highway", "centerline")
)
_TIE_CLAUSE = re.compile(
    r"\b(?:said|which)\s+(?:[A-Za-z-]+\s+){0,3}?" + _LINE_NOUN_BEFORE + r"(?:also\s+)?"
    r"(?:being|lying|located|situated|distant)\b",
    re.IGNORECASE,
)
# "80 feet in width or breadth" is the lot-dimension idiom (paired with "in length
# or depth"): the stated breadth along the line is the course length, not a width.
_WIDTH_AFTER = re.compile(r"\s*(?:wide|in\s+width(?!\s+or\s+breadth))\b", re.IGNORECASE)
# "a 50 foot road", "a 16.5 foot right of way": a length used as an adjective
# before a way or strip noun is that way's width, not a course length.
_WAY_NOUN = (
    r"(?:road|street|avenue|alley|lane|right[\s-]+of[\s-]+way|easement|strip|drive|driveway"
    r"|way|path|highway|roadway|walkway|boulevard|trail)s?"
)
_ADJECTIVE_WIDTH_AFTER = re.compile(
    r"[\s.-]*(?:wide[\s,-]+)?(?:(?!(?:to|along|thence|from|of|and|then|in|on|at|by|with|the|a|an)\b)"
    r"[A-Za-z]+\s+){0,2}?" + _WAY_NOUN + r"\b",
    re.IGNORECASE,
)
_ARTICLE_JUST_BEFORE = re.compile(r"\b(?:an?|the)\s+$", re.IGNORECASE)
# "pipe found 0.5 feet below grade", "a stake set 2 feet back", "a stone 4 feet
# high": a monument's depth, height or position, never a course length. Only with
# monument context: a monument noun (at most three words before) or "found"/"set"
# just before the length (``_MONUMENT_BEFORE``), or a grade/surface/ground
# reference after "below" or "above" (``_GRADE_DEPTH_AFTER``). Otherwise "100 feet back to the place of
# beginning" and "150 feet deep" (a lot depth) are course lengths.
_MONUMENT_DEPTH_AFTER = re.compile(
    r"\s*,?\s*(?:(?:below|above|beneath)\b|(?:deep|high|back)\b|in\s+(?:depth|height)\b)",
    re.IGNORECASE,
)
_GRADE_DEPTH_AFTER = re.compile(
    r"\s*,?\s*(?:below|above|beneath)\s+(?:the\s+)?(?:(?:existing|finished|natural)\s+)?"
    r"(?:grade|surface|ground)\b",
    re.IGNORECASE,
)
_MONUMENT_BEFORE = re.compile(
    r"\b(?:pipe|pin|rod|rebar|bar|spike|nail|stake|hub|monument|post|marker|cap|tack"
    r"|stone|bolt)s?\b(?:\s*,?\s*(?!(?:to|along|thence|from|of)\b)[A-Za-z]+){0,3}\s*,?\s*$"
    r"|\b(?:found|set)\s*,?\s*$",
    re.IGNORECASE,
)
# A feature's dimension: a length directly followed by a dimension word ("a fence 4
# feet high", "a stone 2 feet long", "a 6 foot high fence", "a 20 foot radius")
# describes that feature, not the course. Only "long" and "deep" can describe the
# course itself ("150 feet deep" as a lot depth): such a length is the course length
# only when no other course length is stated (``_select_course_length``), and never
# as an adjective after an article ("a 150 foot deep lot"). Every other dimension
# word never states the course length. "In length" and "in depth" ("142 feet in
# length or depth") are the deed's own course-length idiom and stay course lengths,
# so two of them, or one beside another course length, remain ambiguous.
_DIMENSION_AFTER = re.compile(
    r"[\s,-]*(?:(?P<course>long|deep)"
    r"|high|tall|thick|square|radius|diameter|in\s+(?:height|thickness|diameter))\b",
    re.IGNORECASE,
)
# A curve element's own label ("the radius is 100 feet"); never the course length.
_ELEMENT_BEFORE = re.compile(
    r"\b(?:radius|(?:long\s+)?chord|tangent|arc)(?:\s+(?:length|distance))?"
    r"(?:\s+(?:of|is|equal\s+to))?\s*[:=]?\s*$",
    re.IGNORECASE,
)
_STATION_BEFORE = re.compile(r"(?<![A-Za-z])at\s+(?:a\s+distance\s+of\s+)?$", re.IGNORECASE)
# "N 45 E at a distance of 100 feet to a pin": as the first length, and not
# measured "from"/"of" an object, "at a distance of" states the course length.
_AT_DISTANCE_OF_BEFORE = re.compile(r"(?<![A-Za-z])at\s+a\s+distance\s+of\s+$", re.IGNORECASE)
_MEASURED_FROM_AFTER = re.compile(r"\s*,?\s*(?:from|of|beyond|past|short\s+of)\b", re.IGNORECASE)
_TOTAL_BEFORE = re.compile(
    r"(?<![A-Za-z])(?:in\s+all|in\s+total|altogether"
    r"|total(?:\s+(?:distance|length))?(?:\s+of)?)\s*[:,]?\s*$",
    re.IGNORECASE,
)
_TOTAL_AFTER = re.compile(
    r"\s*,?\s*(?:in\s+all|in\s+total|altogether)\b(?!\s*[:,]?\s*\d)", re.IGNORECASE
)
_PARTIAL_BEFORE = re.compile(
    r"(?<![A-Za-z])(?:further|additional)\s+(?:distance\s+(?:of\s+)?)?$", re.IGNORECASE
)
_PARTIAL_AFTER = re.compile(
    r"\s*(?:more(?!\s+or\s+less)|further|farther|additional)\b", re.IGNORECASE
)
_ROLE_CONTEXT = 120
# An abbreviation's period ("100 ft. 6 in.") may precede the joiner.
_COMPOUND_GAP = re.compile(r"\.?(?:\s+and\s+|\s*,\s*|\s+)")
# Inches are only a compound component ("100 feet 6 inches"); the doubled marks
# '' and the double prime stay a bearing's seconds and are never inches. ONE inch
# token, ONE measurement-end rule and ONE monument-size exclusion serve every
# inch form (compound unit, foot-inch pair, unread-inch check).
#
# Token: the words, the abbreviation "in"/"in." (its period may already be
# stripped by call splitting) or the inch marks (" and the double prime).
_INCH_WORD = r"(?:inch(?:es)?\b|in\b\.?)"
_INCH_MARK = r"(?:\"|\u2033)"
_INCH_TOKEN = rf"(?:{_INCH_WORD}|{_INCH_MARK})"
# Measurement end: the end of the text, punctuation, "to", "thence", "along" or
# "more or less". A preposition ("100 feet in a northerly direction", "in the
# line of") is never inches; the abbreviation "in" elsewhere is left unread and
# caught by ``_UNREAD_INCH_AFTER``.
_MEASUREMENT_END_ALT = r"$|[.,;:)]|(?:to|thence|along|more\s+or\s+less)\b"
_MEASUREMENT_END = rf"(?=\s*(?:{_MEASUREMENT_END_ALT}))"
# Monument size: an inch value directly before a monument noun ("1\" iron pipe",
# "3/4\" rebar") sizes the monument; it is not a length component.
_MONUMENT_NOUN = (
    r"(?:(?:iron|steel|capped|concrete|wooden|wood|aluminum|brass)\s+)*"
    r"(?:pipe|pin|rod|rebar|bar|spike|nail|stake|hub|monument|post|marker|cap|tack)s?\b"
)
_NOT_MONUMENT_SIZE = rf"(?!\.?\s*{_MONUMENT_NOUN})"
_MONUMENT_SIZE_AFTER_FOOT = rf",?\s*{LENGTH_NUMBER}\s*{_INCH_TOKEN}(?=\.?\s*{_MONUMENT_NOUN})"
_INCH_UNIT = rf"(?:inch(?:es)?\b|in\b\.?{_MEASUREMENT_END}){_NOT_MONUMENT_SIZE}"
_INCH = re.compile(r"(?:inch(?:es)?|in\.?|\"|\u2033)", re.IGNORECASE)
# An inch mark ending the measurement directly after a word-unit feet length
# ("100 feet 6\" to a point") is that length's inches (``_length_runs``). After a
# bearing's minutes a mark stays seconds: only a word-unit feet length qualifies.
_INCH_MARK_UNIT = rf"{_INCH_MARK}{_MEASUREMENT_END}{_NOT_MONUMENT_SIZE}"
_INCH_MARK_GAP = re.compile(r"\s*,?\s*")
# A number with an inch-like token directly after the chosen course length that
# was not summed into it: the length is not dropped silently, the course fails
# closed (a monument size is not a length).
_UNREAD_INCH_AFTER = re.compile(
    rf"\.?(?:\s*,\s*|\s+)(?:and\s+)?{LENGTH_NUMBER}\s*(?:{_INCH_TOKEN}|'')"
    rf"{_NOT_MONUMENT_SIZE}",
    re.IGNORECASE,
)
# Without "and", a later component must be a clearly smaller unit to extend a run.
_DESCENDING_RATIO = 1.5
_UNSUPPORTED_AND_PAIR = re.compile(
    rf"{LENGTH_NUMBER}\s*(?:{UNIT_TOKEN}|[A-Za-z]+(?:\s+[A-Za-z]+)?)\.?"
    rf"(?:\s*,\s*|\s+)and\s+{LENGTH_NUMBER}\s*(?P<tail>(?:{UNIT_TOKEN}|[A-Za-z]+(?:\s+[A-Za-z]+){{0,2}}))",
    re.IGNORECASE,
)
# A foot-mark length, optionally followed by an inch mark ("100' 6\"") that is
# one measurement with it only where the measurement ends; elsewhere the inch
# mark may be a bearing's seconds and the course fails closed (``_FOOT_INCH``).
_FOOT_MARK_LENGTH = re.compile(
    rf"({LENGTH_NUMBER})\s*(?:'(?!')|′(?!′))"
    rf"(?:\s*,?\s*({LENGTH_NUMBER})\s*{_INCH_TOKEN}"
    rf"(?=\s*(?:(?:feet|foot|ft)\b|{_MEASUREMENT_END_ALT})))?"
    rf"(?=\s*(?:(?:feet|foot|ft)\b|{_MEASUREMENT_END_ALT}|{_MONUMENT_SIZE_AFTER_FOOT}))",
    re.IGNORECASE,
)
_FOOT_INCH = re.compile(
    rf"{LENGTH_NUMBER}\s*(?:'(?!')|′(?!′))\s*,?\s*{LENGTH_NUMBER}\s*"
    rf"{_INCH_MARK}{_NOT_MONUMENT_SIZE}"
)
# Degrees written without a sign ("N 45 30' 15\""): the marks are minutes and seconds.
# Also after any degree marker: degree(s), deg., d, a degree sign or a hyphen.
_UNSIGNED_DEGREES_BEFORE = re.compile(
    r"\b(?:north|south|N|S)\.?\s*\d{1,3}(?:\s*(?:degrees?|deg\b\.?|d\b|[°º˚])\s*|\s+|-)$",
    re.IGNORECASE,
)
# Any other angle's minutes ("an interior angle of 89° 43', 150 feet").
_MARKED_DEGREES_BEFORE = re.compile(r"\d\s*(?:degrees?|deg\b\.?|[°º˚])\s*$", re.IGNORECASE)

# The course's own bearing, however written, and a foot-mark length directly after it.
_ANGLE_WORD = r"(?:degrees?|deg|d|minutes?|min|m|seconds?|sec|s)\b"
_COURSE_BEARING = re.compile(
    rf"(?<![A-Za-z])(?:(?:north|south|[NS])\.?\s{{0,4}}\d[^;A-Za-z]{{0,24}}"
    rf"(?:{_ANGLE_WORD}[^;A-Za-z]{{0,24}}){{0,3}}(?:east|west|[EW])\b"
    rf"|(?P<due>due)\s{{1,4}}(?:north|south|east|west|[NSEW])\b)",
    re.IGNORECASE,
)
_FOOT_MARK_TEXT = rf"({LENGTH_NUMBER})\s*(?:'(?!')|′(?!′))"
_FOOT_MARK_NUMBER = re.compile(_FOOT_MARK_TEXT, re.IGNORECASE)
_LEAD = (
    r"\.?\s*(?:,\s*)?(?:(?:a\s+)?distance\s+of\s+|for\s+)?"
    r"(?:(?:about|approximately)\s+)?"
)
_LENGTH_LEAD = re.compile(_LEAD, re.IGNORECASE)
_MARK_AFTER_BEARING = re.compile(_LEAD + _FOOT_MARK_TEXT, re.IGNORECASE)
_MAX_QUADRANT_DEGREES = 90
# "25', 7.6 meters": a length and its rounded equivalent in another unit are one length.
_ROUNDED_EQUIVALENT = 5e-3


class _LengthRun(NamedTuple):
    """One stated length (a compound counts once) with the role its context gives it."""

    start: int
    end: int
    components: tuple[tuple[str, str], ...]  # (value, unit) as written
    # course, total, partial, depth, dimension, tie, width, element, size, station, record
    role: str
    unsupported: bool = False  # holds a component that cannot be summed


class CourseLengthReading(NamedTuple):
    """The course length read from text, or every course length when ambiguous."""

    value: float
    unit: str
    ambiguous: tuple[str, ...] = ()


# A course wholly in inches ("N 45 E 12 inches", "100 in.", "12\"") is a length
# only as the first thing after the bearing and where the measurement ends: an
# object size ("an 8 inch oak"), a monument size ("1\" iron pipe") and the
# preposition "in" never match, and the mark " is read only here, never as seconds
# (the bearing has already ended).
_STANDALONE_INCH = re.compile(
    rf"\s*,?\s*(?:(?:a\s+)?distance\s+of\s+|for\s+)?({LENGTH_NUMBER})\s*"
    rf"(?:inch(?:es)?\b|in\b\.?|{_INCH_MARK}){_MEASUREMENT_END}{_NOT_MONUMENT_SIZE}",
    re.IGNORECASE,
)


def read_standalone_inch_length(after_bearing: str) -> float | None:
    """Return feet for a course stated wholly in inches at the start of ``after_bearing``.

    ``after_bearing`` is the text directly after the course bearing; None when it
    does not begin with such a length (or the length is zero).
    """
    inches = _STANDALONE_INCH.match(after_bearing)
    value = parse_number(inches.group(1)) / 12.0 if inches else 0.0
    return value if value > 0.0 else None


def _is_inch(token: str) -> bool:
    return bool(_INCH.fullmatch(token.strip()))


def _unit_key(token: str) -> str:
    return "inch" if _is_inch(token) else _singular_unit(token)


def _component_feet(value: str, token: str) -> float:
    if _is_inch(token):
        return parse_number(value) / 12.0
    return ConversionFactors.convert_to_feet(parse_number(value), normalize_unit_token(token))


def _compound_size(text: str, tokens: list[Match[str]], index: int) -> int:
    """Return how many tokens from ``index`` form one compound length.

    Components join with "and" (different units only: "100 feet and 50 feet",
    or pole/rod/perch equivalents, is two measurements, never a sum). Without
    "and", a run of descending units separated only by spaces is one measurement
    ("100 feet 6 inches", "2 rods 3 feet", "1 mile 20 feet"), as is a sub-unit
    pair (``_IMPLICIT_COMPOUND_PAIRS``, also after a comma). In "1 chain and 25
    links and 10 links" further links extend a run that already holds a larger
    unit. Ascending or equivalent adjacent units never join.
    """
    keep = 1
    for prev, cur in zip(tokens[index:], tokens[index + 1 :], strict=False):
        gap = text[prev.end() : cur.start()]
        if not (
            _COMPOUND_GAP.fullmatch(gap)
            and all(
                re.fullmatch(UNIT_TOKEN, unit, re.IGNORECASE) or _is_inch(unit)
                for unit in (prev.group(2), cur.group(2))
            )
        ):
            break
        pair = (_unit_key(prev.group(2)), _unit_key(cur.group(2)))
        joined_by_and = re.search(r"\band\b", gap, re.IGNORECASE)
        descending = (
            not joined_by_and
            and ("," not in gap or _is_inch(cur.group(2)))
            and _component_feet("1", prev.group(2))
            > _DESCENDING_RATIO * _component_feet("1", cur.group(2))
        )
        if not (
            pair in _IMPLICIT_COMPOUND_PAIRS
            or descending
            or (joined_by_and and not _same_unit_family(*pair))
            or (joined_by_and and keep >= 2 and pair == ("link", "link"))
        ):
            break
        keep += 1
    return keep


# Fail-closed compound-distance allowlist: only explicit non-distance physical
# features / monument counts after "and <n>" may follow a length without making
# it an unsupported compound distance. Unknown trailing words always fail closed.
_NON_DISTANCE_FEATURE_MODIFIER = (
    r"(?:concrete|iron|steel|wood|wooden|stone|granite|brass|aluminum|capped|drill|chiseled)"
)
_NON_DISTANCE_FEATURE_COLOR = r"(?:white|red|black|yellow|live|dead)"
_NON_DISTANCE_FEATURE_NOUN = (
    r"(?:monuments?|pins?|pipes?|stakes?|rebars?|posts?|markers?|corners?|hubs?|"
    r"nails?|spikes?|bolts?|disks?|discs?|caps?|trees?|oaks?|pines?|hickory|hickories|"
    r"maples?|ash(?:es)?|elms?|walnuts?|birch(?:es)?|cedars?|sycamores?|beech(?:es)?|"
    r"poplars?|witness(?:es)?|bounds?|boulders?|rocks?|stones?|holes?|x|cross(?:es)?|"
    r"bars?|tacks?)"
)
_NON_DISTANCE_FEATURE_FOLLOW = (
    r"(?:$|\s+(?:to|at|on|in|into|along|with|for|of|by|from|near|thence|and|or|"
    r"being|set|found|marking|marked|which|where|as|the|a|an|more|less)\b)"
)
_NON_DISTANCE_FEATURE_AFTER_AND = re.compile(
    rf"^(?:(?:{_NON_DISTANCE_FEATURE_MODIFIER}\s+){{1,2}}(?:{_NON_DISTANCE_FEATURE_NOUN}|rods?)"
    rf"|{_NON_DISTANCE_FEATURE_COLOR}\s+(?:{_NON_DISTANCE_FEATURE_NOUN}\s+)?{_NON_DISTANCE_FEATURE_NOUN}"
    rf"|(?:{_NON_DISTANCE_FEATURE_NOUN}\s+)?{_NON_DISTANCE_FEATURE_NOUN})"
    rf"{_NON_DISTANCE_FEATURE_FOLLOW}",
    re.IGNORECASE,
)


def _unsupported_and_pair(text: str, start: int) -> bool:
    """Return True for "<n> <unit> and <n> <word>" at ``start`` that cannot be summed.

    Fails closed by default for any trailing "<n> <word>" that is not a same-family
    unit pair and does not positively match an explicit non-distance physical feature
    or monument count.
    """
    pair = _UNSUPPORTED_AND_PAIR.match(text, start)
    if not pair:
        return False
    units = re.findall(rf"{LENGTH_NUMBER}\s*({UNIT_TOKEN})\b", pair.group(0), re.IGNORECASE)
    if len(units) == 2:
        return not _same_unit_family(*(_singular_unit(u) for u in units))
    tail = pair.group("tail")
    return not bool(_NON_DISTANCE_FEATURE_AFTER_AND.match(tail))


def _length_role(text: str, start: int, end: int, *, first: bool, tie_from: int) -> str:
    """Return the role of the length spanning ``start``-``end`` from its context."""
    before = text[max(0, start - _ROLE_CONTEXT) : start]
    after = text[end : end + _ROLE_CONTEXT]
    if text.rfind("(", 0, start) > text.rfind(")", 0, start):
        return "record"
    if _TOTAL_BEFORE.search(before) or _TOTAL_AFTER.match(after):
        return "total"
    if start >= tie_from or TIE_BEFORE_PATTERN.search(before) or _DIRECTED_TIE_AFTER.match(after):
        return "tie"
    if not first and TIE_AFTER_PATTERN.match(after):
        return "tie"
    if _PARALLEL_AND_BEFORE.search(before) and _OFFSET_FROM_AFTER.match(after):
        return "tie"
    if _OFFSET_AFTER.match(after) and not _LENGTH_JUST_BEFORE.search(before):
        # An offset directly after another unjoined length is not told apart: both stay.
        return "tie"
    if _WIDTH_AFTER.match(after):
        return "width"
    if _ARTICLE_JUST_BEFORE.search(before) and _ADJECTIVE_WIDTH_AFTER.match(after):
        return "width"
    if _GRADE_DEPTH_AFTER.match(after) or (
        _MONUMENT_DEPTH_AFTER.match(after) and _MONUMENT_BEFORE.search(before)
    ):
        return "tie"
    dimension = _DIMENSION_AFTER.match(after)
    if dimension:
        course_capable = dimension.group("course") and not _ARTICLE_JUST_BEFORE.search(before)
        return "depth" if course_capable else "dimension"
    if _ELEMENT_BEFORE.search(before):
        return "element"
    if _STATION_BEFORE.search(before) and not (
        first and _AT_DISTANCE_OF_BEFORE.search(before) and not _MEASURED_FROM_AFTER.match(after)
    ):
        return "station"
    if _PARTIAL_BEFORE.search(before) or _PARTIAL_AFTER.match(after):
        return "partial"
    return "course"


def _tie_clause_start(text: str) -> int:
    clause = _TIE_CLAUSE.search(text)
    return clause.end() if clause else len(text) + 1


def _inch_mark_after_word_feet(text: str, tokens: list[Match[str]], mark: Match[str]) -> bool:
    """Return True when an inch-mark length directly follows a word-unit feet length.

    Fewer than 12 inches only; the mark is otherwise left unread (and the course
    fails closed on it).
    """
    if not tokens or parse_number(mark.group(1)) >= 12:
        return False
    previous = tokens[-1]
    return (
        previous.end() <= mark.start()
        and re.fullmatch(r"(?:feet|foot|ft)", previous.group(2), re.IGNORECASE) is not None
        and _INCH_MARK_GAP.fullmatch(text, previous.end(), mark.start()) is not None
    )


_SCI_NOTATION_PREFIX = re.compile(r"(?<![A-Za-z0-9])(?:\d+(?:\.\d+)?|\.\d+)[eE][+\-\u2212]?$")
_SCI_UNIT_LENGTH = re.compile(
    rf"(?<![A-Za-z0-9])(?:\d+(?:\.\d+)?|\.\d+)[eE][+\-\u2212]?\d+\s*"
    rf"(?:{UNIT_TOKEN}\b|metres?\b|m\b(?!\s*\d)|{_INCH_UNIT})",
    re.IGNORECASE,
)
_SCI_FOOT_MARK_LENGTH = re.compile(
    rf"(?<![A-Za-z0-9])(?:\d+(?:\.\d+)?|\.\d+)[eE][+\-\u2212]?\d+\s*(?:'(?!')|′(?!′))"
    rf"(?=\s*(?:(?:feet|foot|ft)\b|{_MEASUREMENT_END_ALT}|{_MONUMENT_SIZE_AFTER_FOOT}))",
    re.IGNORECASE,
)
_SPACED_MINUS_LENGTH_BEFORE = re.compile(
    r"(?:[,;:=~(]|\b(?:"
    r"north(?:east|west)?(?:erly|wardly)?|south(?:east|west)?(?:erly|wardly)?|"
    r"east(?:erly|wardly)?|west(?:erly|wardly)?|"
    r"N|S|E|W|NE|NW|SE|SW|"
    r"thence|distance|length|of|is|and|or|for|about|approx|approximately|nearly|roughly|"
    r"radius|arc|chord|tangent|delta|angle|bearing|bears|distant|dist|"
    r"running|runs|continuing|extending|measuring"
    r")\.?)$",
    re.IGNORECASE,
)
_FRACTION_START = re.compile(rf"[{VULGAR_FRACTIONS}]|\d+[/⁄]")
_PARTIAL_LENGTH_PREFIX = re.compile(rf"\d\s*[{re.escape(NUMERIC_DASHES)}/⁄]\s*$")
_ATTACHED_LENGTH_LEAD = re.compile(r"\b(?:distance|length)\s+of$", re.IGNORECASE)
_ATTACHED_BEARING = re.compile(
    rf"(?:{QUADRANT_PATTERN.pattern}|\b{PACKED_DMS_PATTERN.pattern})$",
    QUADRANT_PATTERN.flags | PACKED_DMS_PATTERN.flags,
)


def _is_malformed_length_prefix(text: str, start: int) -> bool:
    """Reject fragments of malformed ranges, fractions, negatives, and exponents."""
    if start <= 0:
        return False
    # Fixed-width number guards cannot see a preceding decimal across a long gap.
    if text[start - 1].isspace() and _FRACTION_START.match(text, start):
        previous = start - 1
        while previous >= 0 and text[previous].isspace():
            previous -= 1
        if previous >= 0 and text[previous].isdecimal():
            return True
    prefix_start = max(0, start - 32)
    if text[start - 1].isalpha() and not (
        _ATTACHED_LENGTH_LEAD.search(text, prefix_start, start)
        or _ELEMENT_BEFORE.search(text, prefix_start, start)
        or _ATTACHED_BEARING.search(text, max(0, start - 64), start)
    ):
        return True
    if _PARTIAL_LENGTH_PREFIX.search(text, prefix_start, start):
        return True
    if text[start - 1] in NUMERIC_DASHES and (
        start == 1 or not (text[start - 2].isalnum() or text[start - 2] == ".")
    ):
        return True
    if text[start - 1] in " \t":
        idx = start - 1
        while idx >= 0 and text[idx] in " \t":
            idx -= 1
        if idx >= 0 and text[idx] in NUMERIC_DASHES:
            if text[idx] != "-" and (
                idx == 0 or not (text[idx - 1].isalnum() or text[idx - 1] == ".")
            ):
                return True
            before_minus = idx
            while before_minus > 0 and text[before_minus - 1] in " \t\r\n":
                before_minus -= 1
            if before_minus == 0:
                return True
            if _SPACED_MINUS_LENGTH_BEFORE.search(text[max(0, before_minus - 32) : before_minus]):
                return True
    return bool(_SCI_NOTATION_PREFIX.search(text[max(0, start - 32) : start]))


def _has_malformed_foot_mark(text: str) -> bool:
    """Return True when ``text`` contains a malformed foot-mark length outside bearings."""
    for sci in _SCI_FOOT_MARK_LENGTH.finditer(text):
        if not _UNSIGNED_DEGREES_BEFORE.search(text, max(0, sci.start() - 48), sci.start()):
            return True
    for mark in _FOOT_MARK_LENGTH.finditer(text):
        if not _is_malformed_length_prefix(text, mark.start()):
            continue
        if not _UNSIGNED_DEGREES_BEFORE.search(text, max(0, mark.start() - 48), mark.start()):
            return True
    return False


def _is_angle_minutes(text: str, start: int) -> bool:
    """Return True when the number at ``start`` follows a degree marker: minutes, not feet."""
    window = max(0, start - 48)
    return bool(
        _UNSIGNED_DEGREES_BEFORE.search(text, window, start)
        or _MARKED_DEGREES_BEFORE.search(text, window, start)
    )


def _foot_mark_runs(text: str) -> list[_LengthRun]:
    """Return each foot-mark length in ``text`` with its role; an angle's minutes are not one."""
    tie_from = _tie_clause_start(text)
    runs: list[_LengthRun] = []
    for mark in _FOOT_MARK_LENGTH.finditer(text):
        if _is_angle_minutes(text, mark.start()):
            continue
        components: tuple[tuple[str, str], ...] = ((mark.group(1), "feet"),)
        if mark.group(2) is not None:
            if parse_number(mark.group(2)) >= 12:
                continue
            components += ((mark.group(2), "inches"),)
        role = _length_role(text, mark.start(), mark.end(), first=not runs, tie_from=tie_from)
        runs.append(_LengthRun(mark.start(), mark.end(), components, role))
    return runs


def _direct_mark(text: str, bearing: Match[str] | None) -> _LengthRun | None:
    """Return the foot-mark length directly after the bearing, when it is the course's.

    A mark that locates a point is not ("N 45 E 20' from the wall, 150 feet"). The
    mark counts even when its ending keeps it from being read ("150' and 10 feet
    from the road"), so that no other length takes its place.
    """
    direct = _MARK_AFTER_BEARING.match(text, bearing.end()) if bearing else None
    if direct is None:
        return None
    start, end = direct.start(1), direct.end()
    role = _length_role(text, start, end, first=False, tie_from=_tie_clause_start(text))
    run = _LengthRun(start, end, ((direct.group(1), "feet"),), role)
    return run if role in ("course", "partial") else None


def _undecided_marks(text: str, bearing: Match[str] | None, length: _LengthRun) -> list[_LengthRun]:
    """Return the foot marks that may be the course length instead of ``length``, in words.

    Only a ``length`` that measures the course for want of another ("10 feet from the
    road", "a wall 10 feet long") is in doubt, and not directly after the bearing. The
    mark may as well be a street's width or an elevation, so neither is chosen.
    """
    if bearing and _LENGTH_LEAD.fullmatch(text, bearing.end(), length.start):
        return []
    tie_from = _tie_clause_start(text)
    if length.role != "depth" and _length_role(
        text, length.start, length.end, first=False, tie_from=tie_from
    ) in ("course", "partial"):
        return []
    marks = []
    for mark in _FOOT_MARK_NUMBER.finditer(text, 0, length.start):
        if _is_angle_minutes(text, mark.start()):
            continue
        role = _length_role(text, mark.start(), mark.end(), first=True, tie_from=tie_from)
        alone = text[: mark.start()].endswith("(") and text.startswith(")", mark.end())
        if role in ("course", "partial") or (role == "record" and alone):
            components = ((mark.group(1), "feet"),)
            marks.append(_LengthRun(mark.start(), mark.end(), components, length.role))
    return marks


def _length_runs(text: str, mark: _LengthRun | None) -> list[_LengthRun] | None:
    """Group the unit-word lengths in ``text`` into stated lengths, each with its role.

    A length in words is not the first one stated when the course's own length in
    foot marks (``mark``) comes before it: "150' to a pin 10 feet from the road".
    Returns ``None`` when any unit-word length carries a malformed unary-minus or
    scientific-notation prefix so callers fail closed instead of picking another length.
    """
    if _SCI_UNIT_LENGTH.search(text):
        return None
    tokens: list[Match[str]] = []
    for m in re.finditer(
        rf"({LENGTH_NUMBER})\s*({LENGTH_UNIT}|{_INCH_UNIT}|{_INCH_MARK_UNIT})",
        text,
        re.IGNORECASE,
    ):
        if is_foot_mark(m.group(2)):
            continue
        if re.fullmatch(_INCH_MARK, m.group(2)) and not _inch_mark_after_word_feet(text, tokens, m):
            continue
        if _is_malformed_length_prefix(text, m.start()):
            return None
        tokens.append(m)
    tie_from = _tie_clause_start(text)
    runs: list[_LengthRun] = []
    index = 0
    while index < len(tokens):
        size = _compound_size(text, tokens, index)
        group = tokens[index : index + size]
        start, end = group[0].start(), group[-1].end()
        if size >= 2:
            tail_match = re.match(
                rf"\.?(?:\s*,\s*|\s+)and\s+{LENGTH_NUMBER}\s*([A-Za-z]+(?:\s+[A-Za-z]+){{0,2}})",
                text[end:],
                re.IGNORECASE,
            )
            unsupported = bool(
                tail_match and not _NON_DISTANCE_FEATURE_AFTER_AND.match(tail_match.group(1))
            )
        else:
            unsupported = _unsupported_and_pair(text, start)
        # Inches alone size an object ("a 1.5 inch iron pipe"); never a course length.
        # Inches directly before a larger unit ("6 inches 10 feet") are an ascending
        # compound that is never summed: it stays a course length, so the course
        # is ambiguous rather than silently dropping the inches.
        following = tokens[index + size] if index + size < len(tokens) else None
        ascending = following is not None and bool(
            _COMPOUND_GAP.fullmatch(text, end, following.start())
        )
        first = not runs and not (mark and mark.end <= start)
        role = (
            "size"
            if _is_inch(group[0].group(2)) and not ascending
            else _length_role(text, start, end, first=first, tie_from=tie_from)
        )
        components = tuple((m.group(1), m.group(2)) for m in group)
        runs.append(_LengthRun(start, end, components, role, unsupported))
        index += size
    return runs


def _run_value(run: _LengthRun) -> tuple[float, str]:
    if len(run.components) == 1 and not _is_inch(run.components[0][1]):
        value, unit = run.components[0]
        return parse_number(value), normalize_unit_token(unit)
    return sum(_component_feet(value, unit) for value, unit in run.components), "feet"


def _run_feet(run: _LengthRun) -> float:
    return sum(_component_feet(value, unit) for value, unit in run.components)


def _select_course_length(text: str, runs: list[_LengthRun]) -> CourseLengthReading | None:
    """Return the one course length among ``runs``, an ambiguous reading, or None."""
    totals = [run for run in runs if run.role == "total"]
    candidates = (
        totals
        or [run for run in runs if run.role in ("course", "partial")]
        or [run for run in runs if run.role == "depth"]
    )
    if not candidates:
        return None
    ambiguous = (
        len({_run_value(run) for run in totals}) > 1
        if totals
        else len(candidates) > 1 or candidates[0].role == "partial"
    )
    if ambiguous:
        return CourseLengthReading(0.0, "feet", tuple(text[r.start : r.end] for r in candidates))
    if candidates[0].unsupported:
        return CourseLengthReading(0.0, "feet")
    return CourseLengthReading(*_run_value(candidates[0]))


def _same_length(mark: _LengthRun, words: _LengthRun) -> bool:
    """True for one length stated both ways; another unit is a rounded equivalent."""
    in_feet = all(_unit_key(unit) in _FOOT_SPELLINGS for _, unit in words.components)
    tolerance = 1e-9 if in_feet else _ROUNDED_EQUIVALENT
    return math.isclose(_run_feet(mark), _run_feet(words), rel_tol=tolerance)


def _stated_lengths(text: str) -> tuple[list[_LengthRun], bool] | None:
    """Return the lengths the course length is chosen from, and whether only marks serve.

    Lengths in words come first. Foot marks serve when no length in words is the
    course length. Otherwise a different length in marks is added, which leaves the
    choice ambiguous, only when it is directly after the bearing or when the length
    in words is itself in doubt (``_undecided_marks``). None when a length in words
    is malformed.
    """
    bearing = _COURSE_BEARING.search(text)
    # After a due direction, 90 or less may be a misread quadrant's degrees ("N 45' E
    # 100 feet"): ``misread_quadrant`` judges that by the length in words.
    after_due = _MARK_AFTER_BEARING.match(text, bearing.end()) if bearing else None
    degrees = bool(
        bearing
        and bearing.group("due")
        and after_due
        and parse_number(after_due.group(1)) <= _MAX_QUADRANT_DEGREES
    )
    direct = None if degrees else _direct_mark(text, bearing)
    runs = _length_runs(text, direct)
    if runs is None:
        return None
    stated = [run for run in runs if run.role in ("course", "partial", "depth")]
    if any(run.role == "total" for run in runs):
        return runs, False
    if not stated:
        return _foot_mark_runs(text), True
    if degrees:
        return runs, False
    marks = [direct] if direct else _undecided_marks(text, bearing, stated[0])
    earlier = [
        mark
        for mark in marks
        if mark.end <= stated[0].start and not any(_same_length(mark, run) for run in stated)
    ]
    return earlier + runs, False


def read_course_length(text: str) -> CourseLengthReading:
    """Read the one course length stated in ``text`` from the role of each length.

    Tie, width, parenthetical and station lengths are not the course length; a
    stated total is. The one remaining course length (a compound counts once) is
    the reading. Several remaining course lengths, or a partial length without a
    stated total, are ambiguous: the reading is 0.0 and ``ambiguous`` lists each
    as written, so none is chosen. A compound with a component that cannot be
    summed reads 0.0. Foot marks (') are read when no unit-word length is the
    course length; a different length in marks makes the reading ambiguous when it
    may be the course's (``_stated_lengths``). A line break within a decimal is joined only
    where its wording establishes a single measurement.
    """
    if "\n" in text or "\r" in text:
        text = _join_decimal_wraps(text)
        if _has_unresolved_decimal_wrap(text):
            return CourseLengthReading(0.0, "feet")
    lengths = None if _has_malformed_foot_mark(text) else _stated_lengths(text)
    if lengths is None:
        return CourseLengthReading(0.0, "feet")
    runs, only_marks = lengths
    reading = _select_course_length(text, runs) or CourseLengthReading(0.0, "feet")
    if not only_marks:
        return _fail_closed_on_unread_inches(text, runs, reading)
    read_spans = [(run.start, run.end) for run in runs]
    unread = [
        pair.group(0)
        for pair in _FOOT_INCH.finditer(text)
        if (pair.start(), pair.end()) not in read_spans
        and not _is_angle_minutes(text, pair.start())
    ]
    if unread:
        return CourseLengthReading(0.0, "feet", tuple(unread))
    return _fail_closed_on_unread_inches(text, runs, reading)


def _fail_closed_on_unread_inches(
    text: str, runs: list[_LengthRun], reading: CourseLengthReading
) -> CourseLengthReading:
    """Fail closed when an inch-like length directly after the course length was not read."""
    if reading.ambiguous or reading.value == 0.0:
        return reading
    for run in runs:
        if run.role not in ("course", "total", "depth"):
            continue
        unread = _UNREAD_INCH_AFTER.match(text, run.end)
        if unread:
            stated = text[run.start : run.end]
            return CourseLengthReading(0.0, "feet", (stated, unread.group(0).strip(" .")))
    return reading


def extract_distance(text: str) -> tuple[float, str]:
    """Extract the course distance value and unit from text.

    Args:
        text: Text containing distance (e.g., "125.26 feet" or "258 poles")

    Returns:
        Tuple of (distance_value, unit). (0.0, "feet") when no course length is
        stated, or when several are and none is chosen (``read_course_length``).
    """
    reading = read_course_length(text)
    return (reading.value, reading.unit)
