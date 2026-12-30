"""Text normalization for metes and bounds legal descriptions.

Handles cleaning up OCR errors, standardizing DMS notation, merging line breaks,
and expanding survey abbreviations.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from re import Match

from mp_bearing.dms import COMMA_WORD_DMS

from .source_text import _sub
from .units import LENGTH_NUMBER, LENGTH_UNIT, NUMERIC_DASHES, UNIT_TOKEN, VULGAR_FRACTIONS

# Any bearing form in the deed's own wording (symbols, words, dashes, d/m units).
# Possessive quantifiers keep long digit runs from backtracking.
VERBATIM_BEARING = re.compile(
    r"(?<![A-Za-z])(?:North|South|N|S)\.?(?![A-Za-z])\s*+\d++(?:\.\d++)?"
    r"(?:\s*+(?:[\u00b0\u00ba'\u2032\u2019\"\u2033\u201d-]|degrees?(?![a-z])|deg(?![a-z])\.?"
    r"|d(?![a-z])|minutes?(?![a-z])|min(?![a-z])\.?|m(?![a-z])|seconds?(?![a-z])"
    r"|sec(?![a-z])\.?|s(?![a-z])|\d++(?:\.\d++)?))*+"
    r"\s*+,?\s*+(?:East|West|E|W)(?![A-Za-z])",
    re.IGNORECASE,
)


# ----- Survey abbreviation table -----

SURVEY_ABBREVIATIONS: list[tuple[str, str]] = [
    (r"\bCon\s+Mon\s+F\b", "concrete monument found"),
    (r"\bIPF\b", "iron pin found"),
    (r"\bIPS\b", "iron pin set"),
    (r"\bIRF\b", "iron rod found"),
    (r"\bIRS\b", "iron rod set"),
    (r"\bCIP\b", "capped iron pin"),
    (r"\bCMP\b", "concrete monument placed"),
    (r"\bR/W\b", "right-of-way"),
    (r"(?-i:\bROW\b)", "right-of-way"),
    (r"\bN/F\b", "now or formerly"),
    (r"\bPK\b(?!\s+nail\b)", "pk nail"),
]


def normalize_dms_symbols(text: str) -> str:
    """Standardize degree/minute/second symbols.

    Converts various representations to standard DMS notation.

    Args:
        text: Input text with potentially non-standard DMS symbols

    Returns:
        Text with standardized DMS symbols
    """
    text = _sub(r"[°º\u00B0\u00BA]", "°", text)

    text = _sub(r"[''\u2018\u2019`\u2032]", "'", text)

    text = _sub(r"[" "\u201c\u201d\u2033]", '"', text)

    return text


_LINE_START = re.compile(
    r"(?:(?:THENCE|BEGINNING|FROM|POB|POINT)\b|\(\d+\)|\([A-Za-z]\)|\d+[.)])(?:\s+|$)",
    re.IGNORECASE,
)
_LINE_WRAP = r"[^\S\r\n]*(?:\r\n|\r|\n)[^\S\r\n]*"
# Start only at the first character of a horizontal whitespace run. Otherwise
# a line without a break rescans the rest of the run at every position.
_NUMERIC_WRAP = r"(?<![^\S\r\n])[^\S\r\n]*+[\r\n]\s*+"
_WRAP_CONTEXT = 160
AMBIGUOUS_DECIMAL_WRAP_ERROR = "Ambiguous wrapped decimal in course measurement"
_DASH = rf"[{re.escape(NUMERIC_DASHES)}]"
_MEASUREMENT_NOTE = r"\([^()]{0,40}\)"
# Capture the entire suffix so a malformed split cannot become a shorter length.
_DECIMAL_WRAP = re.compile(
    rf"(?<=\d[.,]){_NUMERIC_WRAP}(?=(?P<tail>(?:(?:\+|{_DASH})\s*+\.?|\.)?\d++"
    rf"(?:(?:[.,/⁄]|\s*+{_DASH}\s*+|\s++)\d++)*+(?:\s*+[{VULGAR_FRACTIONS}])?)"
    rf"\s*+(?:{_MEASUREMENT_NOTE}\s*+)?(?:{LENGTH_UNIT}|inches?\b|in\b|[\"″]))",
    re.IGNORECASE,
)
_ID_NUMBER_TAIL = re.compile(rf"[^\W\d](?P<number>\d+)(?:{_DASH}|[/⁄])$")
_STRUCTURAL_LINE_START = re.compile(
    r"(?:THENCE|THEN|PROCEEDING|BEGINNING|COMMENCING|FROM|POB|POINT|TRACT|PARCEL|"
    r"TO|ALONG|AND|EXCEPT(?:ING)?|PASSING)\b",
    re.IGNORECASE,
)
_REFERENCE_NOUN = r"\b(?:lot|block|blk|tract|parcel|plat|page|book|liber|lib|unit|apt|suite|bldg|sec|section|part|pt)"
_DECIMAL_WHOLE = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+|\d+)[.,]$")
_DISTANCE_LEAD = re.compile(
    r"\b(?:(?:distance|radius|chord(?:\s+length)?|arc(?:\s+length)?|length|width)(?:\s+of)?|"
    r"(?:thence|then|running|proceeding)\s+(?:due\s+)?(?:north|south|east|west|[NSEW]))$",
    re.IGNORECASE,
)
_APPROXIMATE = r"(?:about|approx(?:imately)?\.?|nearly|roughly|more\s+or\s+less)"
_DECIMAL_LENGTH_LEAD = re.compile(
    rf"\b(?:a\s+total\s+of|(?:distance|radius|chord|arc|length|width)"
    rf"(?:\s+of)?\s+{_APPROXIMATE})$",
    re.IGNORECASE,
)
_BEARING_LENGTH_TAIL = re.compile(
    rf"\b(?:for|along\s+(?:said|this|the)\s+line|on\s+a\s+line)"
    rf"(?:\s+{_APPROXIMATE})?$",
    re.IGNORECASE,
)
_REFERENCE_NUMBER = re.compile(
    rf"(?:{_REFERENCE_NOUN}|\b(?:point|station|sta|route|rte|highway|hwy|map|sheet|"
    r"instrument|deed|file|numbered|number|no|pin|stake|post|monument))\b\.?"
    r"\s*(?:(?:no\.?|num(?:ber)?)\s*)?(?:#\s*)?"
    r"[a-z]*\d+(?:[.,+-]\d+)*[.,]$",
    re.IGNORECASE,
)
_ATTACHED_IDENTIFIER_PREFIX = re.compile(r"\b[^\W\d_]\w*$")
_PRECEDING_LENGTH = re.compile(rf"{LENGTH_NUMBER}\s*{LENGTH_UNIT}(?:\s+and)?$", re.IGNORECASE)


def _ends_with_bearing(text: str) -> bool:
    return any(
        bearing.end() == len(text)
        for pattern in (VERBATIM_BEARING, COMMA_WORD_DMS)
        for bearing in pattern.finditer(text)
    )


def _introduces_length(text: str) -> bool:
    return bool(_DISTANCE_LEAD.search(text)) or _ends_with_bearing(text)


def _decimal_prefix(before: str) -> str | None:
    """Wording before a valid whole number and its separator at the line break."""
    whole = _DECIMAL_WHOLE.search(before)
    return before[: whole.start()] if whole else None


def _separate_reference_number(match: Match[str]) -> bool:
    before = match.string[max(0, match.start() - _WRAP_CONTEXT) : match.start()]
    if _REFERENCE_NUMBER.search(before):
        return True
    prefix = _decimal_prefix(before)
    # The E in "N 0° E1," belongs to the bearing, unlike the A in "Road A1,".
    return bool(
        prefix and _ATTACHED_IDENTIFIER_PREFIX.search(prefix) and not _introduces_length(prefix)
    )


def _has_unresolved_decimal_wrap(text: str) -> bool:
    return any(not _separate_reference_number(match) for match in _DECIMAL_WRAP.finditer(text))


def _join_decimal_wraps(text: str) -> str:
    def join(match: Match[str]) -> str:
        before = match.string[max(0, match.start() - _WRAP_CONTEXT) : match.start()]
        prefix = _decimal_prefix(before)
        # The shared grammar distinguishes a decimal comma from thousands grouping.
        if prefix is None or not re.fullmatch(LENGTH_NUMBER, before[len(prefix) :] + match["tail"]):
            return match[0]
        lead = prefix.rstrip(" \t\r\n,:=")
        bearing_tail = _BEARING_LENGTH_TAIL.search(lead)
        bearing = lead[: bearing_tail.start()].rstrip(" \t\r\n,:") if bearing_tail else lead
        if (
            not lead
            or _DECIMAL_LENGTH_LEAD.search(lead)
            or _PRECEDING_LENGTH.search(lead)
            or _introduces_length(bearing)
        ):
            return ""
        return match[0]

    return _sub(_DECIMAL_WRAP, join, text)


def merge_line_wrapped_calls(text: str) -> str:
    """Merge lines that are part of the same call.

    THENCE lines should be single lines. This merges lines that were
    wrapped in the original document.

    Args:
        text: Input text with potential line wrapping

    Returns:
        Text with wrapped calls merged
    """

    def _word_wrap(match: Match[str]) -> str:
        if _STRUCTURAL_LINE_START.match(match.string, match.end()):
            return match[0]
        return ""

    text = _sub(rf"(?<=[^\W\d_])-{_LINE_WRAP}(?=[^\W\d_])", _word_wrap, text)

    # Join wrapped signs to their digits and wrapped fractions to their denominators.
    # Keeping the dash intact lets the length reader reject unsupported forms.
    def _numeric_wrap(match: Match[str]) -> str:
        left = match.string[max(0, match.start() - _WRAP_CONTEXT) : match.start()]
        identifier = _ID_NUMBER_TAIL.search(left)
        if identifier is not None:
            lead = left[: identifier.start("number")]
            if not _introduces_length(lead):
                return match[0]
        return ""

    text = _sub(
        rf"(?:(?<={_DASH})|(?<=\d[/⁄])){_NUMERIC_WRAP}(?=\d)",
        _numeric_wrap,
        text,
    )

    text = _join_decimal_wraps(text)

    def _line_break(match: Match[str]) -> str:
        if _LINE_START.match(match.string, match.end()):
            return "\n"
        decimal = _DECIMAL_WRAP.match(match.string, match.start())
        # Keep the evidence of unresolved decimals so readers cannot take only
        # the fractional digits as a whole length after flattening the source.
        return "\n" if decimal and not _separate_reference_number(decimal) else " "

    return _sub(_NUMERIC_WRAP, _line_break, text.strip())


def standardize_cardinal_directions(text: str) -> str:
    """Standardize cardinal direction text.

    Converts various forms to standard: N, S, E, W with proper spacing.

    Args:
        text: Input text

    Returns:
        Text with standardized cardinal directions
    """
    _word_start = r"\b(?:(?P<c1w>North|South|East|West)\s+|(?P<c1l>[NSEW])\s*)"
    _word_end = r"(?P<c2>North|South|East|West|[NSEW])(?![A-Za-z_])"
    _ns_start = r"\b(?P<c1l>[NS])\s*"
    _ew_end = r"(?P<c2>East|West|[EW])(?![A-Za-z_])"

    def _c1(m: Match[str]) -> str:
        groupdict = m.groupdict()
        return (groupdict.get("c1w") or groupdict["c1l"])[0].upper()

    def _c2(m: Match[str]) -> str:
        return m.group("c2")[0].upper()

    patterns: list[tuple[str, str | Callable[[Match[str]], str]]] = [
        (
            rf"{_word_start}(\d{{1,3}})\s+degrees?,?\s+(\d{{1,2}})\s+minutes?\s+(\d{{1,2}}(?:\.\d+)?)\s+seconds?\s+{_word_end}",
            lambda m: f"{_c1(m)} {m.group(3)}°{m.group(4)}'{m.group(5)}\" {_c2(m)}",
        ),
        (
            rf"{_word_start}(\d{{1,3}})\s+degrees?,?\s+(\d{{1,2}})\s+minutes?\s+{_word_end}",
            lambda m: f"{_c1(m)} {m.group(3)}°{m.group(4)}' {_c2(m)}",
        ),
        (
            rf"{_word_start}(\d{{1,3}})\s+degrees?,?\s+{_word_end}",
            lambda m: f"{_c1(m)} {m.group(3)}° {_c2(m)}",
        ),
        (
            rf"{_ns_start}(\d{{1,3}})\s*°\s*(\d{{1,2}})\s*'\s*(\d{{1,2}}(?:\.\d+)?)\s*\"\s*{_ew_end}",
            lambda m: f"{_c1(m)} {m.group(2)}°{m.group(3)}'{m.group(4)}\" {_c2(m)}",
        ),
        (
            rf"{_ns_start}(\d{{1,3}})\s*°\s*(\d{{1,2}})\s*'\s*{_ew_end}",
            lambda m: f"{_c1(m)} {m.group(2)}°{m.group(3)}' {_c2(m)}",
        ),
        (
            rf"{_ns_start}(\d{{1,3}})\s*°\s*{_ew_end}",
            lambda m: f"{_c1(m)} {m.group(2)}° {_c2(m)}",
        ),
    ]

    for pattern, replacement in patterns:
        text = _sub(pattern, replacement, text, flags=re.IGNORECASE)

    return text


def clean_ocr_errors(text: str) -> str:
    """Attempt to fix common OCR errors in legal descriptions.

    This is a best-effort cleanup. Manual review is always recommended.

    Args:
        text: OCR text

    Returns:
        Cleaned text
    """
    text = _sub(r"\b5outh\b", "South", text, flags=re.IGNORECASE)
    text = _sub(r"\bN[0O]rth\b", "North", text, flags=re.IGNORECASE)
    text = _sub(r"\bEa5t\b", "East", text, flags=re.IGNORECASE)
    text = _sub(r"\bWe5t\b", "West", text, flags=re.IGNORECASE)
    # "UNDER. AND SUBJECT to" (a stray period, 219 Berlin 12799) is one recital.
    text = _sub(r"\b(UNDER)\.\s+(AND\s+SUBJECT)\b", r"\1 \2", text, flags=re.IGNORECASE)

    text = _sub(
        r"\b([NS])\s+(\d{1,3})\s+0\s+(\d{1,2})\s*'(?:\s*(\d{1,2}(?:\.\d+)?)\s*\")?\s*([EW])(?![A-Za-z_])",
        lambda m: (
            f"{m.group(1)} {m.group(2)}°{m.group(3)}'{m.group(4)}\" {m.group(5)}"
            if m.group(4) is not None
            else f"{m.group(1)} {m.group(2)}°{m.group(3)}' {m.group(5)}"
        ),
        text,
    )

    text = _sub(
        r"\b(North|South)\s+(\d{1,3})\s+0\s+(\d{1,2})\s*'(?:\s*(\d{1,2}(?:\.\d+)?)\s*\")?\s*(East|West)\b",
        lambda m: (
            f"{m.group(1)} {m.group(2)} degrees {m.group(3)} minutes {m.group(4)} seconds {m.group(5)}"
            if m.group(4) is not None
            else f"{m.group(1)} {m.group(2)} degrees {m.group(3)} minutes {m.group(5)}"
        ),
        text,
        flags=re.IGNORECASE,
    )

    return text


_BEARING_AHEAD = r"(?=(?:[NS]|North|South)\s*\d{1,3}\s*(?:°|degrees?\b))"
# "and" (or "and running") directly before a quadrant bearing.
_AND_BEARING_RE = re.compile(
    r"(?<=\S)\s+(?:&|and)(?P<running>\s+running)?\s+" + _BEARING_AHEAD,
    re.IGNORECASE,
)
# "and running <bearing>" opens a course, even right after a BEGINNING clause.
_AND_RUNNING_RE = re.compile(r"\band\s+running\s+" + _BEARING_AHEAD, re.IGNORECASE)
_POB_START = re.compile(r"\b(?:beginning|commencing|beg\.?)\b", re.IGNORECASE)
_COURSE_START = re.compile(r"\b(?:thence|then|th\.?|proceeding)\b", re.IGNORECASE)
_NON_SECONDS_PREFIX = re.compile(_REFERENCE_NOUN + r"\s+$", re.IGNORECASE)
_TH_ABBREV_RE = re.compile(r"\bTH\.?\s", re.IGNORECASE)
_TH_WS_RE = re.compile(r"\s*")
_TH_PREPOSITION_BEFORE = re.compile(
    r"\b(?:of|along|on|in|into|upon|at|for|with|across|through|between|over|under|near|per|via|as)\s+$",
    re.IGNORECASE,
)
_TH_POB_BEFORE = re.compile(r"\b(?:BEG|POB|TPOB|RPOB)\b\.?\s+$", re.IGNORECASE)
_TH_AT_NUMBER_AFTER = re.compile(r"AT\b(?>\s+)\d", re.IGNORECASE)
_TH_MIXED_NAME_AFTER = re.compile(r"(?:[A-Z]\.\s+)?[A-Z](?:[a-z]|'[A-Z])[A-Za-z']*\b")
_TH_BEARING_OR_DIR_AFTER = re.compile(
    r"(?:"
    r"[NSEW]\s*\d"
    r"|(?:North|South)\s*\d+\s*(?:°|deg(?:rees?)?\b|d\b)"
    r"|Due\s+(?:North|South|East|West|[NSEW])\b"
    r"|(?:(?:North|South)(?:east|west)?|East|West)(?:erly|wardly)?\b"
    r"|(?:N|S|E|W|NE|NW|SE|SW)(?:'?ly)?\b(?=\s+(?:\d|along|alg|with|to|by|on|from|for|at|a\s+distance|dist))"
    r")",
    re.IGNORECASE,
)
_TH_ORDINAL_DIGIT_BEFORE = re.compile(r"\d\s+$")
_TH_SURVEY_REF_BEFORE = re.compile(
    r"\b(?:sec|section|lot|block|blk|tract|parcel|plat|page|book|liber|lib|unit|"
    r"part|pt|point|range|r|township|t|sub|div|ward|dist|claim|grant|survey|corner|cor|"
    r"monument|mon|pin|pipe|stake|post|stone|station|sta|hub|bar|rebar|rod|nail|spike|"
    r"tack|marker|mkr|node|oak|tree|angle|bend)\b\.?"
    r"(?:\s+(?:(?:NO\.?|NUM(?:BER)?)\s*)?(?:#\s*)?|\s*#\s*)\d+\s+$",
    re.IGNORECASE,
)
_TH_EXPLICIT_COURSE_AFTER_DIGIT = re.compile(
    r"(?:"
    r"[NSEW]\s*\d"
    r"|(?:NORTH|SOUTH)\s+\d+\s*(?:°|DEG|D\b)"
    r"|DUE\s+(?:NORTH|SOUTH|EAST|WEST|[NSEW])\b"
    r"|(?:SLY|NLY|ELY|WLY|NELY|NWLY|SELY|SWLY)\b"
    r"|(?:(?:NORTH|SOUTH)(?:EAST|WEST)?|EAST|WEST)(?:ERLY|WARDLY)\b"
    r"|(?:ALONG|ALG|CURV(?:E|ED|ING)?|REVERSE\s+CURVE|COMPOUND\s+CURVE|"
    r"RUNNING|PROCEEDING|FOLLOWING|CONTINUING)\b"
    r")",
    re.IGNORECASE,
)
_TH_STANDALONE_EAST = re.compile(
    r"E\.?(?:(?>\s*)(?:[,;:](?>\s*))?(?:\d|(?:ALONG|ALG|WITH|TO|BY|ON|FROM|UPON|FOR|AT|"
    r"A\s+DISTANCE|DIST(?:ANCE)?)\b)|(?>\s*)$)",
    re.IGNORECASE,
)
_TH_ADJECTIVAL_MEASURE_AFTER_E = re.compile(
    r"E\.?(?>\s*)(?:[,;:](?>\s*))?"
    r"\d+(?:\.\d+)?(?>[-\s]*)"
    r"(?:foot|ft\.?|inch(?:es)?|in\.?|wide|acres?|rods?|meters?|yards?)"
    r"(?:(?>[-\s]+)wide)?(?>[-\s]+)"
    r"(?:alley|street|st|road|rd|avenue|ave|lane|ln|drive|dr|"
    r"way|easement|strip|right|row|lot|parcel|tract|buffer|setback|walk|path|corridor)\b\.?",
    re.IGNORECASE,
)
_TH_OCR_SPLIT_AFTER = re.compile(
    r"(?:"
    r"E(?![A-Za-z_'])"
    r"|AT\b(?!(?>\s+)(?:A\s+RIGHT\s+ANGLE|RIGHT\s+ANGLES|AN?\s+ANGLE"
    r"|\d+(?:\.\d+)?(?>\s*)(?:°|º|DEG(?:REES?)?\b|D\b)))"
    r"|(?:IS|ERE(?:OF|IN|TO|FROM|BY|ON|WITH|AFTER|UNDER|UPON|FORE)?|EY|EN|ENCE|"
    r"AN|OSE|ESE|EM|EIR|ROUGH|ROU|US|ING|OUGH|IRTY|IRTEEN|REE|IRD|OUSAND)\b"
    r")",
    re.IGNORECASE,
)


# The number must be a course length: a unit follows it ("S 289.81 feet",
# "N 1,289.81'", "S 100 1/2 feet", "North 3 chains"). Anything else after the
# number ("N 45o E", "N 45 1/2 degrees E", "N 22½° E", "N 45:30 E") is a quadrant
# bearing the parser could not read; calling it due North or South would invent
# a bearing, so the text is left to fail closed.
# A unit word ("feet", "ft", "chains") is always a length. "m" and the foot marks can
# also be a bearing's minutes ("N 1m.1 E"), so they count only when no run of digits
# and marks ending in E or W follows.
_LENGTH_AHEAD = re.compile(
    rf"{LENGTH_NUMBER}\s*+(?:\([^()]{{0,40}}\)\s*+)?(?:(?:{UNIT_TOKEN}|metres?)\b"
    r"(?![\s.,]*+(?:E|W|East|West)\b[\s.]*+\d)"
    rf"|(?:{LENGTH_UNIT})(?![\s.,]*+(?:\d[\d.,\s'\u2032\"\u2033-]*+)?(?:E|W|East|West)\b))",
    re.IGNORECASE,
)
# A foot mark alone is also a misread degree mark ("N 45' 30 E"), and a number with
# no unit may be one missing its degree mark, so either is a length only when the
# course clearly continues after it ("S 100' to a pin", "S 289.81; thence").
_FOOT_MARK_END = re.compile(r"['\u2032]\s*$")
_BARE_NUMBER = re.compile(LENGTH_NUMBER)
# Inches after a foot mark ("S 100' 6\" to a pin") continue the length.
_COURSE_CONTINUES = re.compile(
    r"\s*+(?:$|[;)]|[.,]?+\s*+(?:$|(?:to|along|by|with|more|thence|unto|in|on|being|from"
    r"|binding|running|crossing|through|over|feet|foot|ft)\b|and\b"
    r"|(?P<inches>\d++(?:\.\d++)?+\s*+(?:\"|\u2033|inch(?:es)?\b|in\.))))",
    re.IGNORECASE,
)
# "N 45' to E", "N 45; E", "N 45 and 30 E": a compass letter after the continuation
# means the number was a bearing's degrees.
_COMPASS_NEXT = re.compile(
    r"\s*+(?:[\d.,'\u2032\"\u2033\-]++\s*+)?(?:E|W|East|West)\b(?!/)", re.IGNORECASE
)
# After "along" a compass word names a boundary ("S 100' along E. Smith's land").
_ALONG_END = re.compile(r"\balong$", re.IGNORECASE)
# "N 45 and 30 minutes E", "N 45 more or less E": nothing but the wording of a bearing's
# parts stands between the number and the compass letter.
_BEARING_REMAINDER = re.compile(
    r"(?:[\s\d.,/'\u2032\"\u2033\u00bc-\u00be\-]|\b(?:and|more|or|less|a|an|half|halves|thirds?"
    r"|quarters?|degrees?|deg|minutes?|min|seconds?|sec|one|two|three|four|five|six|seven"
    r"|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen"
    r"|twenty|thirty|forty|fifty)\b)++(?:E|W|East|West)\b",
    re.IGNORECASE,
)
# "thence S 100 & E 50 feet": a second bare course follows a number with no unit.
_SECOND_BARE_COURSE = re.compile(r"\s*+(?:&|and)\s++(?:E|W|East|West)\s++\d", re.IGNORECASE)


def is_course_length(text: str, pos: int) -> bool:
    """Whether the number at ``pos`` is the course's length, not part of a bearing.

    Only the next 120 characters are read; a cut-off window ends in a sentinel so it is
    never taken for the end of the text.
    """
    start = max(0, pos - 1)
    end = pos + 120
    text = text[start:end] + ("\x00" if end < len(text) else "")
    pos -= start
    length = _LENGTH_AHEAD.match(text, pos)
    if length is not None and not _FOOT_MARK_END.search(length.group(0)):
        return True
    bare = length is None
    length = length or _BARE_NUMBER.match(text, pos)
    if length is None:
        return False
    if bare and _SECOND_BARE_COURSE.match(text, length.end()):
        return True
    if _BEARING_REMAINDER.match(text, length.end()):
        return False
    continues = _COURSE_CONTINUES.match(text, length.end())
    if continues is not None and continues.group("inches"):
        # "S 100' 6\" to a pin" continues; "N 45' 30\" to E" is minutes and seconds.
        continues = _COURSE_CONTINUES.match(text, continues.end())
        if continues is not None and continues.group("inches"):
            return False
    if continues is None:
        return False
    names_boundary = _ALONG_END.search(continues.group(0)) is not None
    return names_boundary or not _COMPASS_NEXT.match(text, continues.end())


def expand_assessor_abbreviations(text: str) -> str:
    """Expand compressed county assessor notation.

    Handles patterns like:
      S0DEG 32M 50S W 401.55FT → S 0 degrees 32 minutes 50 seconds W 401.55 feet
      N 88D 25M 31S E 330.00 FT → N 88 degrees 25 minutes 31 seconds E 330.00 feet
      TH SLY 90 FT ALG ELY LINE → thence southerly 90 feet along easterly LINE
      89D 05M 3SEC W → 89 degrees 05 minutes 3 seconds W

    This function must run BEFORE standardize_cardinal_directions() so that the
    word-form output ("degrees", "minutes", "seconds") can be converted to DMS
    symbols by the standard pipeline.

    CRITICAL: 'S' is ambiguous (South vs seconds).  We only treat 'S' as
    seconds when it appears as a numeric suffix inside a DMS pattern
    (e.g., "50S" after a minutes marker).

    Args:
        text: Raw legal description text with possible assessor notation

    Returns:
        Text with assessor abbreviations expanded to standard survey wording
    """
    if not text:
        return text

    # --- 1. Fix common OCR typos: NODEG → N0DEG, NOODEG → N00DEG -----------
    # O (letter) used instead of 0 (digit) adjacent to direction letters; require
    # DEG or at least one digit before D so ordinary words like NODE and SOD stay intact.
    text = _sub(
        r"\b([NS])O(\d+D\b|\d*DEG\b)",
        lambda m: f"{m.group(1)}0{m.group(2)}",
        text,
        flags=re.IGNORECASE,
    )
    text = _sub(
        r"\b([NS])OO(\d+D\b|\d*DEG\b)",
        lambda m: f"{m.group(1)}00{m.group(2)}",
        text,
        flags=re.IGNORECASE,
    )

    # --- 2. Expand DMS bearing notation (DEG/D, M, S/SEC) ------------------
    # Match complete DMS bearing: [cardinal]<deg>(DEG|D) <min>M [<sec>(S|SEC)] [cardinal]
    # Full DMS with seconds (S or SEC)
    text = _sub(
        r"(\d{1,3})\s*(?:DEG|D)\s+(\d{1,2})\s*(?:M)\s+(\d{1,2}(?:\.\d+)?)\s*(?:SEC\b\.?|S\b)",
        r"\1 degrees \2 minutes \3 seconds",
        text,
        flags=re.IGNORECASE,
    )
    # DM only (no seconds)
    text = _sub(
        r"(\d{1,3})\s*(?:DEG|D)\s+(\d{1,2})\s*(?:M)\b",
        r"\1 degrees \2 minutes",
        text,
        flags=re.IGNORECASE,
    )
    # Degrees only (DEG without M following, or D in bearing context — never "LOT 2D")
    text = _sub(
        r"(\d{1,3})\s*DEG\b\.?",
        r"\1 degrees",
        text,
        flags=re.IGNORECASE,
    )
    text = _sub(
        r"(\b(?:North|South|[NS])\s*)(\d{1,3})\s*D\b(?:\.(?=\s*\d))?(?=\s*(?:(?:East|West|[EW])(?![A-Za-z_])|\d))",
        r"\1\2 degrees",
        text,
        flags=re.IGNORECASE,
    )
    # Curve/central angle with D suffix (e.g., "delta of 90D", "angle of 45D")
    text = _sub(
        r"(\b(?:delta(?:\s+angle)?|(?:central|interior|deflection|chord|curve)\s+angle|angle)"
        r"(?:\s*[:=]\s*|\s+(?:of\s+)?))(\d{1,3}(?:\.\d+)?)\s*D\b\.?",
        r"\1\2 degrees",
        text,
        flags=re.IGNORECASE,
    )
    # "deg." → "degrees" (e.g., "26 deg. 00 41")
    text = _sub(
        r"(\d{1,3})\s+deg\.\s",
        r"\1 degrees ",
        text,
        flags=re.IGNORECASE,
    )

    # --- 3. Expand number+SEC that wasn't already caught (standalone) -------
    # Guard against PLSS/lot references like "LOT 12 SEC 4" or "1/4 SEC 10".
    text = _sub(
        r"(?<![/\w])(\d{1,2}(?:\.\d+)?)\s*SEC\b\.?(?!\s*\d)",
        lambda m: (
            m.group(0)
            if _NON_SECONDS_PREFIX.search(m.string[max(0, m.start() - 32) : m.start()])
            else f"{m.group(1)} seconds"
        ),
        text,
        flags=re.IGNORECASE,
    )

    # --- 4. TH / TH. → thence (guarded against ordinals & OCR word splits) --
    # Block only ordinal suffixes ("4 TH STREET", "20 th day") and OCR word splits
    # ("TH E LINE", "TH AT CORNER", "TH EREOF") so valid course phrasing is never
    # silently dropped into preamble.
    def _expand_th(m: Match[str]) -> str:
        ws_match = _TH_WS_RE.match(m.string, m.end())
        after_pos = ws_match.end() if ws_match else m.end()
        if after_pos >= len(m.string):
            return m.group(0)
        before = m.string[max(0, m.start() - 48) : m.start()]
        if _TH_PREPOSITION_BEFORE.search(before):
            return m.group(0)
        if (
            m.group(0).startswith("Th.")
            and _TH_MIXED_NAME_AFTER.match(m.string, after_pos)
            and not _TH_BEARING_OR_DIR_AFTER.match(m.string, after_pos)
        ):
            return m.group(0)
        if _TH_ORDINAL_DIGIT_BEFORE.search(before) and not (
            _TH_SURVEY_REF_BEFORE.search(before)
            or _TH_EXPLICIT_COURSE_AFTER_DIGIT.match(m.string, after_pos)
        ):
            return m.group(0)
        if _TH_OCR_SPLIT_AFTER.match(m.string, after_pos) and not (
            (
                _TH_STANDALONE_EAST.match(m.string, after_pos)
                and not _TH_ADJECTIVAL_MEASURE_AFTER_E.match(m.string, after_pos)
            )
            or (_TH_POB_BEFORE.search(before) and _TH_AT_NUMBER_AFTER.match(m.string, after_pos))
        ):
            return m.group(0)
        return "thence "

    text = _sub(_TH_ABBREV_RE, _expand_th, text)

    # --- 5. FT suffix → feet -----------------------------------------------
    # Handles both "175FT" (no space) and "175 FT" (with space)
    text = _sub(
        r"(\d+(?:\.\d+)?)\s*FT\b",
        r"\1 feet",
        text,
        flags=re.IGNORECASE,
    )

    # --- 6. Directional abbreviations ---------------------------------------
    text = _sub(r"\bSLY\b", "southerly", text, flags=re.IGNORECASE)
    text = _sub(r"\bNLY\b", "northerly", text, flags=re.IGNORECASE)
    text = _sub(r"\bELY\b", "easterly", text, flags=re.IGNORECASE)
    text = _sub(r"\bWLY\b", "westerly", text, flags=re.IGNORECASE)

    # --- 7. POB variants → point of beginning ------------------------------
    # T.P.O.B. / R.P.O.B. are whole tokens: never expand only their inner P.O.B.
    for letter, word in (("T", "true"), ("R", "remote")):
        text = _sub(
            rf"(?<![\w.]){letter}\.P\.O\.B\.(?=\s+(?!thence\b|then\b)(?-i:[A-Z\d(]))",
            f"{word} point of beginning.",
            text,
            flags=re.IGNORECASE,
        )
        text = _sub(
            rf"(?<![\w.]){letter}\.P\.O\.B\.?(?!\w)",
            f"{word} point of beginning",
            text,
            flags=re.IGNORECASE,
        )
    # A closing "to the P.O.B." that starts a new sentence keeps its period, as "POB." does.
    text = _sub(
        r"(\bto\s+(?:the\s+)?)P\.O\.B\.(?=\s+(?!thence\b|then\b)(?-i:[A-Z\d(]))",
        r"\1point of beginning.",
        text,
        flags=re.IGNORECASE,
    )
    text = _sub(r"\bP\.O\.B\.", "point of beginning", text, flags=re.IGNORECASE)
    text = _sub(r"\bP\s+OB\b", "point of beginning", text, flags=re.IGNORECASE)
    # "N89DEG 05M 23S W 60FT POB": a POB right after a course's distance is reached by it.
    text = _sub(
        r"(\d\s*(?:FT|feet)\.?)\s+POB\b", r"\1 to the point of beginning", text, flags=re.IGNORECASE
    )
    text = _sub(r"\bPOB\b", "point of beginning", text, flags=re.IGNORECASE)

    # --- 8. Misc abbreviations ---------------------------------------------
    text = _sub(r"\bALG\b", "along", text, flags=re.IGNORECASE)
    text = _sub(r"\bCOR\b", "corner", text, flags=re.IGNORECASE)
    text = _sub(r"\bBEG\b", "beginning", text, flags=re.IGNORECASE)

    # --- 9. `&` / `and` as call separators → thence --------------------------
    # Between bearings: "113.41 feet & N 69° 53' 23\" E" or
    # "49.18 feet and N 48° 03' 44\" E".  Replace `&` or `and` with `thence`
    # when followed by a quadrant bearing pattern ([NS] <digits>°).
    # Note: Only [NS] because standard quadrant bearings always start with
    # North or South.  E/W-initial bearings need different handling.
    # The lookahead accepts symbol and word-form bearings so a first pass rewrites
    # exactly what a second pass would (idempotence).  A tie from the point of
    # beginning ("Beginning at a point distant N .. and S .. from ...") is not a
    # course: no `thence` has started a course since the last Beginning/Commencing.
    # "and running <bearing>" always opens a course ("BEGINNING at a pin and running
    # N 45° E ..."), so the courses joined to it by "and" are courses too.
    def _and_separator(m: Match[str]) -> str:
        if m["running"]:
            return " thence "
        before = m.string[: m.start()]
        starts = list(_POB_START.finditer(before))
        if (
            starts
            and not _COURSE_START.search(before, starts[-1].end())
            and not _AND_RUNNING_RE.search(before, starts[-1].end())
        ):
            return m.group(0)
        return " thence "

    text = _sub(_AND_BEARING_RE, _and_separator, text)

    # --- 10. Bare cardinal + distance → due Cardinal + distance ---------------
    # "thence S 289.81 feet" → "thence due South 289.81 feet"
    # Only match single cardinal letters (N/S/E/W) or full words
    # (North/South/East/West) followed by a number, NOT followed by degree
    # notation (°, degrees, DEG).  Must not match compound cardinals
    # (northerly, southwesterly, NE, NW, etc.).
    _CARDINAL_MAP = {
        "n": "North",
        "s": "South",
        "e": "East",
        "w": "West",
        "north": "North",
        "south": "South",
        "east": "East",
        "west": "West",
    }

    # Pattern: capture the full match so the callback can inspect context
    _BARE_CARDINAL_RE = re.compile(
        r"(\b(?:thence|proceeding)\s+)"  # group 1: anchor
        r"(N|S|E|W|North|South|East|West)"  # group 2: bare cardinal
        r"(\s+)"  # group 3: whitespace
        r"(\d+\.?\d*)",  # group 4: distance number
        re.IGNORECASE,
    )

    def _bare_cardinal_replace(m: Match[str]) -> str:
        if not is_course_length(m.string, m.start(4)):
            return m.group(0)  # not a length: leave the bearing unread

        prefix = m.group(1)  # "thence " (or "proceeding ")
        cardinal = m.group(2)
        number = m.group(4)  # "289.81" etc.
        full_name = _CARDINAL_MAP[cardinal.lower()]
        return f"{prefix}due {full_name} {number}"

    text = _sub(_BARE_CARDINAL_RE, _bare_cardinal_replace, text)

    return text


# "85.33 feet, N 73°05'24\" W, 128.0 feet; thence": in a deed that separates each bearing
# from its distance by a comma, a comma also separates two courses. Without that style
# ("N 45° E 100 feet, N 50° E 80 feet") the fragment stays merged and fails closed. An
# offset preamble ("distant S 10° E 100 feet, N 80° E 50 feet from the corner") names a point.
_COMMA_JOINED_COURSE = re.compile(
    r"(?<=\bfeet),\s+(?=(?:(?:[NS]|North|South)(?>\s*)\d{1,3}(?>\s*)°[\d'\"\s.]*(?:East|West|[EW])(?![A-Za-z_])"
    r"|(?:North|South)\s+\d{1,3}\s+degrees?,[\w\s,.]*?\b(?:East|West)),\s+\d"
    r"(?:(?!\b(?:thence|from)\b)[^;])*(?:;|\bthence\b|$))",
    re.IGNORECASE,
)
# "122.55 feet to a point. S 18°05'10\" W 123.00 feet to the point and place of beginning":
# two courses joined by a sentence break.
_SENTENCE_JOINED_COURSE = re.compile(r"(?<=\bpoint)\.\s+" + _BEARING_AHEAD, re.IGNORECASE)


def split_comma_joined_courses(text: str) -> str:
    """Insert thence between two courses joined only by a comma or a sentence break."""
    text = _sub(_COMMA_JOINED_COURSE, " thence ", text)
    return _sub(_SENTENCE_JOINED_COURSE, ". thence ", text)


# "704.61 (surveyed as 704.60) feet": the note goes after the unit so the number keeps it.
_NOTE_BEFORE_UNIT = re.compile(rf"(\d)\s*({_MEASUREMENT_NOTE})\s*(feet|foot|ft\b)", re.IGNORECASE)


def move_distance_notes(text: str) -> str:
    """Move a parenthetical note between a distance and its unit after the unit."""

    def _move(match: Match[str]) -> str:
        measured, parenthetical, unit = (match.string[slice(*match.span(i))] for i in (1, 2, 3))
        return measured + " " + unit + " " + parenthetical

    return _sub(_NOTE_BEFORE_UNIT, _move, text)


def expand_abbreviations(text: str) -> str:
    """Expand common survey abbreviations.

    Args:
        text: Text with potential abbreviations

    Returns:
        Text with abbreviations expanded
    """
    for pattern, expansion in SURVEY_ABBREVIATIONS:
        text = _sub(pattern, expansion, text, flags=re.IGNORECASE)
    return text


def normalize_legal_description(text: str) -> str:
    """Apply all normalization steps to a legal description.

    Args:
        text: Raw legal description text

    Returns:
        Normalized text
    """
    text = clean_ocr_errors(text)
    text = normalize_dms_symbols(text)
    text = expand_assessor_abbreviations(text)
    text = merge_line_wrapped_calls(text)
    text = standardize_cardinal_directions(text)
    text = split_comma_joined_courses(text)
    text = move_distance_notes(text)
    text = expand_abbreviations(text)

    return text
