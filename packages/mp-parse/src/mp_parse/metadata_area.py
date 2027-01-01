"""Stated area extraction from metes and bounds legal descriptions."""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from typing import TypedDict

from mp_models import ConversionFactors

from .text_boundaries import _ABBREVIATIONS, _SENTENCE_START, is_abbreviation_period
from .units import LENGTH_NUMBER, VULGAR_FRACTIONS, parse_number
from .unreadable_digits import unreadable_number_spans


class _AreaStatement(TypedDict):
    value_sq_ft: float
    unit: str
    approximate: bool


_SQ_FT_UNIT = r"sq\.?\s*ft\.?|square\s+(?:feet|foot)"
_AREA_LEAD_UNIT = rf"(?:{_SQ_FT_UNIT}|acres?)"
_AREA_COMPONENT_UNIT = (
    rf"{_SQ_FT_UNIT}|acres?|roods?|(?:(?:square|sq\.?)\s*)?(?:perch(?:es)?|rods?|poles?)"
)
_SIGNED_AREA_NUM_START = rf"(?=\d|\.\d|[{VULGAR_FRACTIONS}])"
_SIGNED_AREA_NEG_BODY = (
    rf"\.\d+(?!\d|[.,]\d|[eE][+\-\u2212]?\d|[/\u2044]|[{VULGAR_FRACTIONS}])|{LENGTH_NUMBER}"
)
# Later components of a compound area ("2 acres and 50 perches", "2 acres, 3 roods
# and 10 perches"): after an area, a perch, rod or pole is a square perch. Signed
# negative components ("and -50 perches", "and - 50 perches") are captured so the
# compound fails closed rather than silently dropping the negative term.
_SQ_PERCH_FEET = ConversionFactors.PERCH_TO_FEET**2
_AREA_COMPONENT = re.compile(
    rf"(?:\s*(?:,\s*)?and\s+(?:(?P<and_sign>[-\u2212])[ \t]*{_SIGNED_AREA_NUM_START}"
    rf"(?P<and_neg>{_SIGNED_AREA_NEG_BODY})|(?P<and_pos>{LENGTH_NUMBER}))"
    rf"|(?:\s*,\s*|\s+)(?:(?P<sign>[-\u2212])[ \t]*{_SIGNED_AREA_NUM_START}"
    rf"(?P<neg_value>{_SIGNED_AREA_NEG_BODY})|(?P<pos_value>{LENGTH_NUMBER})))"
    rf"\s*(?P<unit>{_AREA_COMPONENT_UNIT})(?![a-z])",
    re.IGNORECASE,
)
# "2 acres and 50 feet": a further joined value that is not a read area unit. The
# area is then unavailable, never reported without it.
_UNREAD_AREA_COMPONENT = re.compile(
    rf"\s*(?:,\s*)?and\s+(?:[-\u2212][ \t]*)?(?:{LENGTH_NUMBER}|"
    r"(?:\d+(?:\.\d+)?|\.\d+)[eE][+\-\u2212]?\d+|"
    r"(?:\d+(?:\s+|\s*-\s*))?\d+\s*[/\u2044]\s*\d+)\s*[a-z]",
    re.IGNORECASE,
)
_AREA_JOINER = re.compile(r"\s*(?:,\s*)?(?:and\s+)?", re.IGNORECASE)
_SPACED_MINUS_TRIGGER = re.compile(
    r"(?:[:~(]|\b(?:containing|contains|comprising|consisting\s+of|"
    r"approximately|approx\.?|about|nearly|roughly|of|all|or|and))$",
    re.IGNORECASE,
)
_UNSIGNED_AREA_GUARD = r"(?:(?<=[\w][-\u2212])|(?<![-\u2212]))"
_SCI_AREA_BODY = r"(?<![A-Za-z0-9.])(?:[-\u2212][ \t]*)?(?:\d+(?:\.\d+)?|\.\d+)[eE][+\-\u2212]?\d+"
_SIGNED_AREA_VALUE = (
    rf"(?:(?P<sci_value>{_SCI_AREA_BODY})"
    rf"|(?<![\w])(?P<sign>[-\u2212]){_SIGNED_AREA_NUM_START}"
    rf"(?P<neg_value>{_SIGNED_AREA_NEG_BODY})"
    rf"|{_UNSIGNED_AREA_GUARD}(?P<pos_value>{LENGTH_NUMBER}))"
)
_AREA_PATTERN = re.compile(
    rf"{_SIGNED_AREA_VALUE}\s*(?P<unit>{_AREA_LEAD_UNIT})(?![a-z])",
    re.IGNORECASE,
)
_STANDALONE_AREA_PATTERN = re.compile(
    rf"\s*(?:(?:approximately|approx\.?|about|nearly|roughly|~)\s+)?"
    rf"(?:{_SCI_AREA_BODY}"
    rf"|(?<![\w])[-\u2212][ \t]*{_SIGNED_AREA_NUM_START}(?:{_SIGNED_AREA_NEG_BODY})"
    rf"|{_UNSIGNED_AREA_GUARD}{LENGTH_NUMBER})"
    rf"\s*{_AREA_LEAD_UNIT}"
    r"(?:\s+more\s+or\s+less)?\s*(?:[.]\s*)?",
    re.IGNORECASE,
)
_PARCEL_AREA_LEAD = re.compile(
    r"\b(?:containing|contains|comprising|consisting\s+of)\b"
    r"|\barea\s*:\s*(?:(?:approximately|approx\.?|about|nearly|roughly|~)\s*)?(?:[-\u2212][ \t]+)?$",
    re.IGNORECASE,
)
_APPROX_WORD = re.compile(r"\bapprox(?:imately)?\.?\b", re.IGNORECASE)
_PARENT_PREFIX_PATTERN = re.compile(
    r"\b(?:parent|larger|original)\s+(?:tract|parcel|lot)\b"
    r"|\boriginally\s+(?:containing|contains|comprising|consisting\s+of)\b"
)
_PARENT_AFTER_PATTERN = re.compile(r"\b(?:parent|larger|original)\s+(?:tract|parcel|lot)\b")
_CONVEYED_PORTION_RECITAL = re.compile(
    r"^\s*(?:,?\s*(?:more\s+or\s+less|m\.o\.l\.?))?"
    r"(?:\s*,\s*(?:(?:and\s+)?(?:said\s+(?:land|parcel|tract|premises)\s+)?(?:being|which\s+is)\s+)?"
    r"|\s+(?:and\s+)?being\s+)"
    r"(?:a\s+)?(?:part|portion)\s+of\s+(?:the\s+|a\s+|an\s+|said\s+)?"
    r"(?:parent|larger|original)\s+(?:tract|parcel|lot)\b",
    re.IGNORECASE,
)
_SQ_FT_SENTENCE_BREAK = re.compile(
    r"\s+(?:being|said|this|that|the|part|portion|all|also|subject|reserving|together|"
    r"except\w*|less|save|saving|beginning|commencing|thence|parent|larger|original|"
    r"tract|parcel|lot|containing|contains|comprising|consisting)\b",
    re.IGNORECASE,
)


def _has_spaced_minus_before(text: str, start: int) -> bool:
    """Return True in O(1) when ``text[:start]`` ends with a spaced unary minus."""
    if start <= 0 or text[start - 1] not in " \t":
        return False
    idx = start - 1
    while idx >= 0 and text[idx] in " \t":
        idx -= 1
    if idx < 0 or text[idx] not in "-\u2212":
        return False
    before = idx
    while before > 0 and text[before - 1] in " \t\r\n":
        before -= 1
    if before == 0:
        return True
    return bool(_SPACED_MINUS_TRIGGER.search(text[max(0, before - 32) : before]))


def _area_sq_ft(value: str, unit: str) -> float:
    try:
        number = parse_number(value)
    except ValueError:
        # Treat an unrepresentable token like overflow during conversion or addition.
        return math.inf
    unit = unit.lower()
    if unit.startswith("acre"):
        return number * ConversionFactors.ACRE_TO_SQ_FEET
    if unit.startswith("rood"):
        return number * (ConversionFactors.ACRE_TO_SQ_FEET / 4)
    if re.search(r"perch|rod|pole", unit):
        return number * _SQ_PERCH_FEET
    return number


_AREA_CONTEXT_ABBREVS = _ABBREVIATIONS | frozenset({"approx", "sq", "sec", "etc"})


def _area_clause_start_in_range(s: str, low: int, pos: int) -> int:
    stop = max(s.rfind(";", low, pos), s.rfind("\n", low, pos))
    dot_low = max(low, stop + 1)
    dot = s.rfind(".", dot_low, pos)
    while dot >= dot_low:
        if not is_abbreviation_period(s, dot, abbreviations=_AREA_CONTEXT_ABBREVS):
            return dot
        dot = s.rfind(".", dot_low, dot)
    return stop


def _area_clause_start_before(s: str, pos: int) -> int:
    return _area_clause_start_in_range(s, 0, pos)


def _area_clause_end_after(s: str, pos: int, limit: int) -> int:
    semi = s.find(";", pos, limit)
    nl = s.find("\n", pos, limit)
    stop = min((idx for idx in (semi, nl) if idx >= 0), default=limit)
    dot = s.find(".", pos, stop)
    while dot >= 0:
        if not is_abbreviation_period(s, dot, abbreviations=_AREA_CONTEXT_ABBREVS):
            return dot
        dot = s.find(".", dot + 1, stop)
    return stop


def _holds(ordered: list[int], value: int) -> bool:
    index = bisect_right(ordered, value) - 1
    return index >= 0 and ordered[index] == value


def extract_area_statement(text: str) -> _AreaStatement | None:
    """Extract the stated area statement from legal text.

    Returns a dict with:
        value_sq_ft: numeric area in square feet
        unit: original unit label ("sq_ft" or "acres"; "compound" for a sum such
            as "2 acres and 50 perches"; or "unsupported scientific notation (...)"
            when a parcel-context statement uses scientific notation)
        approximate: whether wording indicates approximation

    Values use the shared length-number grammar (".5", "2 1/2", "1,234.5"). A
    compound area sums its components (acres, roods, square perches/rods/poles,
    square feet); a joined component that cannot be read makes the statement
    unavailable rather than partial, as does an unreadable digit. Any non-positive stated area (zero,
    negative, scientific notation, numeric overflow, or a negative component)
    takes fail-closed precedence over earlier positive or unreadable statements.
    If no parseable area statement exists, returns None.
    """
    if not isinstance(text, str):
        return None

    normalized_text = text.lower()
    if not normalized_text:
        return None

    matches = list(_AREA_PATTERN.finditer(normalized_text))
    if not matches:
        return None

    has_mixed_case = len(text) == len(normalized_text) and any(c.islower() for c in text)
    parent_prefixes = [
        (m.start(), m.end()) for m in _PARENT_PREFIX_PATTERN.finditer(normalized_text)
    ]
    parent_prefix_ends = [end for _, end in parent_prefixes]
    has_parent_after = bool(_PARENT_AFTER_PATTERN.search(normalized_text))
    last_boundary = -1
    boundary_scan_pos = 0

    def is_parent_area_context(match: re.Match[str]) -> bool:
        nonlocal last_boundary, boundary_scan_pos
        if parent_prefixes:
            if match.start() > boundary_scan_pos:
                found = _area_clause_start_in_range(
                    normalized_text, boundary_scan_pos, match.start()
                )
                if found >= boundary_scan_pos:
                    last_boundary = found
                boundary_scan_pos = match.start()
            p_idx = bisect_right(parent_prefix_ends, match.start()) - 1
            if p_idx >= 0 and parent_prefixes[p_idx][0] > last_boundary:
                return True
        if not has_parent_after:
            return False
        comp_end = match.end()
        while comp := _AREA_COMPONENT.match(normalized_text, comp_end):
            comp_end = comp.end()
        if normalized_text[comp_end - 1 : comp_end] == "." and (
            _SQ_FT_SENTENCE_BREAK.match(normalized_text, comp_end)
            or (has_mixed_case and _SENTENCE_START.match(text, comp_end))
        ):
            return False
        limit = min(len(normalized_text), comp_end + 45)
        clause_end = _area_clause_end_after(normalized_text, comp_end, limit)
        clause_after = normalized_text[comp_end:clause_end]
        if _CONVEYED_PORTION_RECITAL.match(clause_after):
            return False
        return bool(_PARENT_AFTER_PATTERN.search(clause_after))

    # A bare area remains a supported API input, but an area embedded in a
    # legal description must be tied to the described parcel, not its parent.
    standalone = _STANDALONE_AREA_PATTERN.fullmatch(normalized_text)
    parcel_matches = [
        match
        for match in matches
        if _PARCEL_AREA_LEAD.search(normalized_text, max(0, match.start() - 55), match.start())
        and not is_parent_area_context(match)
    ]
    if not parcel_matches and not standalone:
        return None

    first_positive: _AreaStatement | None = None
    first_unread = False
    unreadable = list(unreadable_number_spans(normalized_text))
    unreadable_starts = [start for start, _ in unreadable]
    for match in parcel_matches or matches[:1]:
        unit = match.group("unit")
        unit_key = "acres" if "acre" in unit else "sq_ft"
        if match.group("sci_value") is not None:
            prefix = normalized_text[max(0, match.start() - 45) : match.end() + 45]
            approximate = bool(
                "~" in prefix or _APPROX_WORD.search(prefix) or "more or less" in prefix
            )
            return {
                "value_sq_ft": 0.0,
                "unit": f"unsupported scientific notation ({unit_key})",
                "approximate": approximate,
            }

        # "4[?]2.50 acres" is not 2.50 acres, nor "2 acres and 4[?]0 perches" 2 acres.
        before = bisect_right(unreadable_starts, match.start("unit")) - 1
        joined = _AREA_JOINER.match(normalized_text, match.end())
        if (before >= 0 and unreadable[before][1] >= match.start()) or (
            joined and _holds(unreadable_starts, joined.end())
        ):
            first_unread = first_unread or first_positive is None
            continue

        raw_value = match.group("neg_value") or match.group("pos_value")
        magnitude = _area_sq_ft(raw_value, unit)
        end = match.end()
        has_negative_component = False
        negative_component_sum = 0.0
        while component := _AREA_COMPONENT.match(normalized_text, end):
            comp_raw = (
                component.group("and_neg")
                or component.group("and_pos")
                or component.group("neg_value")
                or component.group("pos_value")
            )
            comp_val = _area_sq_ft(comp_raw, component.group("unit"))
            if component.group("and_sign") is not None or component.group("sign") is not None:
                has_negative_component = True
                negative_component_sum -= comp_val
            magnitude += comp_val
            unit_key = "compound"
            end = component.end()

        is_negative = match.group("sign") is not None or _has_spaced_minus_before(
            normalized_text, match.start()
        )
        if not math.isfinite(magnitude):
            # Use the same blocking sentinel as unsupported scientific notation.
            value_sq_ft = 0.0
            unit_key = f"outside numeric range ({unit_key})"
        elif is_negative:
            value_sq_ft = 0.0 if magnitude == 0.0 else -magnitude
        elif has_negative_component:
            signed_sum = magnitude + negative_component_sum + negative_component_sum
            value_sq_ft = (
                signed_sum
                if signed_sum <= 0.0
                else (negative_component_sum if negative_component_sum < 0.0 else 0.0)
            )
        else:
            value_sq_ft = magnitude
        has_unread = bool(_UNREAD_AREA_COMPONENT.match(normalized_text, end))

        if value_sq_ft <= 0:
            prefix = normalized_text[max(0, match.start() - 45) : end + 45]
            approximate = bool(
                "~" in prefix or _APPROX_WORD.search(prefix) or "more or less" in prefix
            )
            return {
                "value_sq_ft": value_sq_ft,
                "unit": unit_key,
                "approximate": approximate,
            }
        if has_unread:
            if first_positive is None:
                first_unread = True
            continue
        if first_positive is None and not first_unread:
            prefix = normalized_text[max(0, match.start() - 45) : end + 45]
            approximate = bool(
                "~" in prefix or _APPROX_WORD.search(prefix) or "more or less" in prefix
            )
            first_positive = {
                "value_sq_ft": value_sq_ft,
                "unit": unit_key,
                "approximate": approximate,
            }

    return None if first_unread else first_positive
