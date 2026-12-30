"""DMS notation shared by deed-text extraction and structured bearing checks."""

import re

from .azimuth import parse_quadrant_bearing, quadrant_to_azimuth

# A decimal before a degree sign may be packed DD.MM[SS] or decimal degrees. Only
# whole degrees are read; see is_ambiguous_packed_dms.
_PACKED_DMS_NUMBER = r"(\d{1,3}\.\d+)"
PACKED_DMS_PATTERN = re.compile(rf"(N|S)\s+{_PACKED_DMS_NUMBER}°\s*(E|W)", re.IGNORECASE)
# A complete imported field can use full cardinal names or omit spaces.
_STRUCTURED_PACKED_DMS = re.compile(
    rf"(North|South|[NS])\.?\s*{_PACKED_DMS_NUMBER}\s*°\s*(East|West|[EW])", re.IGNORECASE
)

_DOTTED_DEGREE = r"d\.(?=\s*\d)"
_DEGREE_WORD = rf"degrees?|deg\.?|{_DOTTED_DEGREE}|d"

COMPACT_DMS_BEARING = re.compile(
    rf"\b([NS])\s*(\d{{1,3}})\s*(?:-|{_DOTTED_DEGREE}|d\b|d(?=\d)|deg\.?|degrees?)\s*"
    r"(?:(\d{1,2})\s*(?:-|m\b|m(?=\d)|min\.?|minutes?)\s*)?"
    r"(?:(\d{1,2}(?:\.\d+)?)\s*(s\b|sec\.?|seconds?)?\s*)?([EW])\b",
    re.IGNORECASE,
)

# Markers may run into the closing cardinal, even in mixed symbol and word forms.
MARK_END = r"(?!(?!(?:East|West|E|W)\b)[a-z])"
DEGREE_MARK = rf"(?:\u00b0|\u00ba|\u02da|{_DEGREE_WORD}){MARK_END}"
# U+02B9 and U+02BA are the modifier-letter primes some PDFs carry for U+2032/U+2033.
MINUTE_MARK = rf"(?:'|\u2019|\u2032|\u02b9|minutes?|min\.?|m){MARK_END}"
SECOND_MARK = (
    rf"(?:\"|\u2033|\u02ba|\u201d|''|\u2019\u2019|\u02b9\u02b9|seconds?|sec\.?|s){MARK_END}"
)
MARKED_DMS_BEARING = re.compile(
    rf"\b(N|S|North|South)\.?\s*(\d{{1,3}})\s*{DEGREE_MARK}\s*"
    rf"(?:(\d{{1,2}})\s*{MINUTE_MARK}\s*)?"
    rf"(?:(\d{{1,2}}(?:\.\d+)?)\s*{SECOND_MARK}\s*)?(E|W|East|West)\b",
    re.IGNORECASE,
)

# The minute mark makes the hyphen a degree separator (N 45-30'-15" E).
HYPHEN_MARKED_DMS_BEARING = re.compile(
    r"\b([NS])\.?\s*(\d{1,3})\s*-\s*(\d{1,2})\s*(?:'|\u2019|\u2032|\u02b9)\s*-?\s*"
    r"(?:(\d{1,2}(?:\.\d+)?)\s*(?:\"|\u2033|\u02ba|\u201d|''|\u2019\u2019|\u02b9\u02b9)\s*)?"
    r"([EW])\b",
    re.IGNORECASE,
)

COMMA_WORD_DMS = re.compile(
    rf"\b(North|South)\s+(\d{{1,3}})\s*(?:{_DEGREE_WORD})\s*,?\s*(\d{{1,2}})\s+minutes?\s*,?\s*"
    r"(?:(?:and\s+)?(\d{1,2}(?:\.\d+)?)\s+seconds?\s*,?\s*)?(East|West)\b",
    re.IGNORECASE,
)

# Older structured rows also used bare degree counts, full cardinal names with
# hyphens, and comma-separated mixed markers. Keep these as full-field forms.
_LEGACY_STRUCTURED_QUADRANT = re.compile(
    r"(North|South|[NS])\.?\s*+(\d++)"
    r"(?:\s*+(?:°|d(?:eg(?:rees?)?)?\.?)\s*+,?\s*+"
    r"(?:(\d++)\s*+(?:'|m(?:in(?:utes?)?)?\.?)\s*+,?\s*+)?"
    r'(?:(\d++(?:\.\d++)?)\s*+(?:"|s(?:ec(?:onds?)?)?\.?))?'
    r"|-(\d++)(?:-(\d++(?:\.\d++)?))?)?"
    r"\s*+(East|West|[EW])",
    re.IGNORECASE,
)

_STRUCTURED_DMS_SYMBOLS = str.maketrans("º˚‘’`′ʹ“”″ʺ", "°°'''''\"\"\"\"")


def compact_dms_parts(match: re.Match[str]) -> tuple[str | None, str | None]:
    """Return minutes and seconds from a match of COMPACT_DMS_BEARING."""
    minutes, seconds = match.group(3, 4)
    if minutes is None and seconds is not None and match[5] is None:
        # Two unmarked parts (N 45-30 E, N 45d 30 E) state degrees and minutes.
        return seconds, None
    return minutes, seconds


def is_ambiguous_packed_dms(value: str) -> bool:
    """Recognize a numeric token that may be decimal degrees rather than packed DMS.

    One or three decimals cannot be DD.MM[SS]. Otherwise the two readings differ
    (45.50 is 45°50' packed, 45.5° decimal; 46.1631 is 46°16'31" or 46.1631°) unless
    the decimals are zero. Sixty or more cannot be minutes or seconds, but that may be
    a misprint rather than proof of decimal degrees, so every nonzero value is
    treated as ambiguous rather than converted.
    """
    decimals = value.partition(".")[2]
    return len(decimals) in (1, 3) or decimals.strip("0") != ""


def _structured_dms_parts(text: str) -> tuple[str, str, str | None, str | None, str] | None:
    for pattern in (COMMA_WORD_DMS, HYPHEN_MARKED_DMS_BEARING, MARKED_DMS_BEARING):
        if match := pattern.fullmatch(text):
            return match[1], match[2], match[3], match[4], match[5]
    if match := COMPACT_DMS_BEARING.fullmatch(text):
        minutes, seconds = compact_dms_parts(match)
        return match[1], match[2], minutes, seconds, match[6]
    if match := _LEGACY_STRUCTURED_QUADRANT.fullmatch(text):
        return match[1], match[2], match[3] or match[5], match[4] or match[6], match[7]
    return None


def structured_quadrant_to_azimuth(text: str) -> float | None:
    """Read an entire structured quadrant field as an azimuth.

    Return None for descriptive text or an unrecognized form. Raise ValueError
    for a recognized form with ambiguous or out-of-range numeric components.
    """
    token = " ".join(text.split()).strip(" ()[]{}.,;").translate(_STRUCTURED_DMS_SYMBOLS)
    if packed := _STRUCTURED_PACKED_DMS.fullmatch(token):
        if is_ambiguous_packed_dms(packed[2]):
            raise ValueError("Ambiguous packed DMS precision")
        return quadrant_to_azimuth(packed[1][0], float(packed[2]), packed[3][0])

    parts = _structured_dms_parts(token)
    if parts is None:
        return None
    north_or_south, degrees, minutes, seconds, east_or_west = parts
    parsed = parse_quadrant_bearing(
        f"{north_or_south} {degrees}°{minutes or '0'}'{seconds or '0'}\" {east_or_west}"
    )
    if parsed is None:
        raise ValueError("Invalid quadrant bearing components")
    return quadrant_to_azimuth(*parsed)
