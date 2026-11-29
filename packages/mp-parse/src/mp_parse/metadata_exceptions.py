"""Exception-clause splitting and strip-exception detection/removal."""

from __future__ import annotations

import re
from typing import TypedDict

from .text_boundaries import _periods, breaks_at_period
from .units import LENGTH_NUMBER, parse_number


def _is_lot_qualifier_except(text: str, match: re.Match[str]) -> bool:
    """Check if an EXCEPT match is a lot-qualifier rather than a structural exception.

    Lot qualifiers describe a portion of a lot being excluded from the lot
    reference itself (e.g. "except the South 43.65 feet of said Lot").
    They are NOT structural exception clauses that introduce a separately
    described parcel.

    Returns True if the EXCEPT is a lot qualifier and should be ignored
    as a split point.
    """
    # "LESS AND EXCEPT" and "EXCEPTING" are always structural
    matched_text = match.group(0)
    if re.search(r"LESS\s+AND", matched_text, re.IGNORECASE):
        return False
    if re.search(r"ING$", matched_text, re.IGNORECASE):
        return False

    # Look at the text following the EXCEPT keyword
    after = text[match.end() :]

    # Lot qualifier pattern: "except the [direction] [number] [unit] (of|in|thereof)"
    # Examples:
    #   "except the South 43.65 feet of said Lot"
    #   "except the North 50 feet of the Lot"
    #   "except the Easterly 25 feet thereof"
    #   "except the Westerly 10.5 feet in even width"
    lot_qualifier_pattern = re.compile(
        r"^\s+the\s+"
        r"(?:North|South|East|West)"
        r"(?:erly|wardly)?"
        rf"\s+{LENGTH_NUMBER}"
        r"\s+(?:feet|foot|ft|poles?|rods?|chains?|links?|varas?|meters?)"
        # "except the East 20 feet deeded for roadway."
        r"\s+(?:of\b|in\b|thereof\b|deeded\b|taken\b|conveyed\b|dedicated\b|for\b)",
        re.IGNORECASE,
    )
    return bool(lot_qualifier_pattern.match(after))


# "...must all qualify except in the case of a spouse" (a deed form): a condition, not land
# taken out of the grant.
CONDITIONAL_EXCEPT_AFTER = re.compile(
    r"\s+(?:in\s+the\s+case\s+of|as\s+(?:otherwise|provided|herein|set\s+forth|stated)"
    r"|where|when|if|unless)\b",
    re.IGNORECASE,
)


def split_exception_clauses(text: str) -> list[tuple[str, bool]]:
    """Split text into main tract and exception/inclusion tracts.

    Args:
        text: Legal description text

    Returns:
        List of tuples (tract_text, is_exception)
        where is_exception=True for EXCEPT clauses, False for main/ALSO
    """
    splits: list[tuple[int, int, bool]] = []

    for match in re.finditer(r"\b(?:LESS\s+AND\s+)?EXCEPT(?:ING)?\b", text, re.IGNORECASE):
        if _is_lot_qualifier_except(text, match) or CONDITIONAL_EXCEPT_AFTER.match(
            text, match.end()
        ):
            continue
        splits.append((match.start(), match.end(), True))

    for match in re.finditer(r"(?:^|[;\n.])\s*(ALSO|INCLUDING)\b", text, re.IGNORECASE):
        splits.append((match.start(1), match.end(1), False))

    splits.sort(key=lambda item: item[0])

    if not splits:
        return [(text, False)]

    tracts = []

    first_split_pos = splits[0][0]
    if first_split_pos > 0:
        main_tract = text[:first_split_pos].strip()
        if main_tract:
            tracts.append((main_tract, False))

    for i, (_, end, is_exception) in enumerate(splits):
        tract_end = splits[i + 1][0] if i + 1 < len(splits) else len(text)
        tract_text = text[end:tract_end].strip()
        if tract_text:
            tracts.append((tract_text, is_exception))

    return tracts if tracts else [(text, False)]


# ----- Strip exception detection and removal -----

# Canonical direction abbreviation → full name mapping.
_DIRECTION_ABBREV: dict[str, str] = {
    "N": "North",
    "S": "South",
    "E": "East",
    "W": "West",
}

# Full direction names, with an -erly/-wardly suffix ("the westerly 10 feet"), or
# their abbreviations (case-insensitive group).
_DIRECTION_GROUP = r"(?P<dir>(?:North|South|East|West)(?:erly|wardly)?|N|S|E|W)"

# Width: any shared length number (decimal, comma-grouped, fraction or mixed).
_WIDTH_GROUP = rf"(?P<width>{LENGTH_NUMBER})"

# Unit: feet or ft.
_UNIT_GROUP = r"(?:feet|ft)"

# The whole lead of a strip, kept verbatim with it: "EXCEPT", "and except",
# "LESS AND EXCEPT", "SAVE AND EXCEPT", "EXCEPTING AND RESERVING", "EXCEPTING
# THEREFROM", "excepting thereout and therefrom".
_STRIP_LEAD = (
    r"(?:(?:less|save)\s+and\s+|and\s+)?except(?:ing)?"
    r"(?:\s+and\s+reserving)?(?:\s+(?:thereout\s+and\s+)?therefrom)?"
)
# What the strip is taken from: "thereof", "of said lot", "of the above described
# premises", "of the herein described tract".
_STRIP_OBJECT = (
    r"(?:\s+(?:thereof|of\s+(?:(?:said|the|this)\s+)?"
    r"(?:(?:above|herein(?:above|before)?)[\s-]+described\s+)?"
    r"(?:lot|premises|tract|parcel|land|lands|property)))?"
)
# The strip's own trailing purpose: "deeded for roadway", "for road purposes",
# "conveyed for ...", "taken for ...", "; conveyed to the County".
_PURPOSE_TAIL = (
    r"(?:(?:\s*[,;]\s*|\s+)(?P<purpose>"
    r"(?:heretofore\s+)?(?:taken|deeded|conveyed|used|reserved|dedicated|granted)"
    r"\s+(?:for|to)\s+[^.;,]+?"
    r"|for\s+[^.;,]+?\s+purposes))?"
)
# A strip ends its clause: more wording ("of said Lot in even width ...") makes it
# part of a longer exception, which is not read as a strip.
_STRIP_END = r"(?=\s*(?:[.;,]|and\b|$))[.\s]*"


class _StripException(TypedDict):
    direction: str
    width_ft: float
    purpose: str | None
    original_text: str


# Each pattern is a compiled regex that captures: direction, width, and an
# optional trailing purpose clause.  The patterns are tried in order; each
# match produces one _StripException dict.
_STRIP_PATTERNS: list[re.Pattern[str]] = [
    # "except the East 20 feet [deeded for roadway]"
    # "except the South 30 feet thereof", "SAVE AND EXCEPT the westerly 10 feet thereof"
    # "LESS AND EXCEPT the North 10 feet of said lot conveyed for road purposes"
    # "EXCEPTING THEREFROM the Northerly 10 feet of the above described premises ..."
    re.compile(
        _STRIP_LEAD
        + r"\s+(?:the\s+)"
        + _DIRECTION_GROUP
        + r"\s+"
        + _WIDTH_GROUP
        + r"\s+"
        + _UNIT_GROUP
        + _STRIP_OBJECT
        + _PURPOSE_TAIL
        + _STRIP_END,
        re.IGNORECASE,
    ),
    # "Subject to an Easement for Private Road Purposes over the West 30 Feet thereof"
    re.compile(
        r"subject\s+to\s+(?:an?\s+)?(?P<purpose>[^.]*?)"
        + r"\s+over\s+(?:the\s+)"
        + _DIRECTION_GROUP
        + r"\s+"
        + _WIDTH_GROUP
        + r"\s+"
        + _UNIT_GROUP
        + r"(?:\s+thereof)?"
        + _STRIP_END,
        re.IGNORECASE,
    ),
]

# Pattern to detect a metes-and-bounds traverse inside an exception clause.
# If an EXCEPT clause contains "THENCE" or a quadrant bearing like "S 45 degrees",
# it is a geometric exception (not a simple strip), and should NOT be removed.
_METES_INDICATOR = re.compile(
    r"\bthence\b|"
    r"\b[NS]\s*\d+\s*(?:degree|°)",
    re.IGNORECASE,
)
# The end of a sentence: a strip's clause never continues past it.


def _normalize_direction(raw: str) -> str:
    """Normalize a direction token to its full canonical name (title case).

    >>> _normalize_direction("E")
    'East'
    >>> _normalize_direction("south")
    'South'
    >>> _normalize_direction("westerly")
    'West'
    """
    upper = raw.upper().strip()
    if upper in _DIRECTION_ABBREV:
        return _DIRECTION_ABBREV[upper]
    return re.sub(r"(?:erly|wardly)$", "", raw.strip(), flags=re.IGNORECASE).capitalize()


def _clean_purpose(raw: str | None) -> str | None:
    """Clean and normalize the purpose string, or return None."""
    if raw is None:
        return None
    cleaned = re.sub(r"^thereof\s+", "", raw.strip().rstrip("."), flags=re.IGNORECASE)
    if not cleaned or cleaned.lower() == "thereof":
        return None
    # Collapse "deeded for roadway" → "roadway"
    deeded_match = re.match(r"deeded\s+for\s+(\S+)", cleaned, re.IGNORECASE)
    if deeded_match:
        return deeded_match.group(1).lower()
    return cleaned


def strip_exception_spans(text: str) -> list[tuple[int, int, _StripException]]:
    """Return each uniform-width strip with its span, in text order.

    The span covers the strip's wording ("except the East 20 feet deeded for
    roadway"), not the clause punctuation after it. See ``detect_strip_exceptions``.
    """
    if not text:
        return []

    results: list[tuple[int, int, _StripException]] = []

    for pattern in _STRIP_PATTERNS:
        for match in pattern.finditer(text):
            span = (match.start(), match.end())
            # Avoid duplicate matches from overlapping patterns
            if any(span[0] < end and start < span[1] for start, end, _ in results):
                continue

            original = match.group(0).strip().rstrip(".")

            # Guard: a THENCE or quadrant bearing inside the strip's own clause makes
            # it a geometric exception, not a simple strip. A later sentence (the
            # next tract, a following description) is not part of the clause.
            clause = match.group(0)
            if not clause.rstrip().endswith("."):
                following = text[match.end() : match.end() + 200]
                sentence_end = next(
                    (
                        i
                        for i in _periods(following)
                        if following[i + 1 : i + 2].isspace() and breaks_at_period(following, i)
                    ),
                    None,
                )
                clause += following[:sentence_end] if sentence_end is not None else following
            if _METES_INDICATOR.search(clause):
                continue

            direction_raw = match.group("dir")
            width = parse_number(match.group("width"))

            # Extract purpose -- not all patterns define this named group
            purpose_raw = None
            if "purpose" in pattern.groupindex:
                purpose_raw = match.group("purpose")

            results.append(
                (
                    match.start(),
                    match.start() + len(match.group(0).rstrip(". \t\n\r")),
                    _StripException(
                        direction=_normalize_direction(direction_raw),
                        width_ft=width,
                        purpose=_clean_purpose(purpose_raw),
                        original_text=original,
                    ),
                )
            )

    return sorted(results, key=lambda item: item[0])


def detect_strip_exceptions(text: str) -> list[_StripException]:
    """Detect uniform-width strip exceptions in legal description text.

    Strip exceptions are area deductions like "except the East 20 feet
    deeded for roadway" that describe a uniform strip removed from one side
    of a parcel.  They are NOT traverse calls and should not produce DeedCall
    objects.

    Args:
        text: Legal description text (may be full or partial)

    Returns:
        List of dicts, each with:
            direction:     Canonical direction name (e.g., "East")
            width_ft:      Width in feet
            purpose:       Purpose string or None
            original_text: Verbatim matched text from the input
    """
    return [strip for _, _, strip in strip_exception_spans(text)]


def remove_strip_exceptions(text: str) -> str:
    """Remove strip exception text from a legal description.

    Strips detected by ``detect_strip_exceptions()`` are removed from the
    input text.  Exception clauses that contain metes-and-bounds calls
    (geometric exceptions) are preserved.

    Args:
        text: Legal description text

    Returns:
        Cleaned text with strip exception phrases removed
    """
    if not text:
        return ""

    strips = detect_strip_exceptions(text)
    if not strips:
        return text

    result = text
    for strip in strips:
        original = strip["original_text"]
        # Remove the matched text.  Also remove leading punctuation/whitespace
        # (comma, semicolon, period) that attached to the strip.
        # Build a pattern that matches optional leading punct + the literal text.
        escaped = re.escape(original)
        # Allow for trailing period or whitespace that wasn't captured
        removal_pattern = re.compile(
            r"[,;\s]*" + escaped + r"[.\s]*",
            re.IGNORECASE,
        )
        result = removal_pattern.sub(" ", result, count=1)

    # Clean up any trailing/leading whitespace artifacts
    result = re.sub(r"\s{2,}", " ", result).strip()
    return result
