"""Prior conveyance, deed clauses, and subdivision reference extraction."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal

from .course_clauses import CLOSING_ALONG_WITH, CONVEYANCING_ALONG_WITH
from .course_lists import _THENCE
from .text_boundaries import _periods, ends_sentence, is_abbreviation_period

if TYPE_CHECKING:
    from mp_models import DeedClause, SubdivisionReference


_PRIOR_BEING_ANCHOR = re.compile(r"BEING\s+the\s+same\s+premises\s+", re.IGNORECASE)
_PRIOR_BOOK_ANCHOR = re.compile(
    r"(?:Deed|Official\s+Records)\s+Book\s+\d+(?:(?>\s*)(?:,(?>\s*))?(?:at\s+)?Page\s+\d+)?",
    re.IGNORECASE,
)
_PRIOR_INSTRUMENT_ANCHOR = re.compile(r"Instrument\s+Number\s+\d+", re.IGNORECASE)
_PRIOR_CONVEYANCE_END = re.compile(r"\.(?!\d)|\n")


def _prior_end(text: str, start: int) -> int:
    for match in _PRIOR_CONVEYANCE_END.finditer(text, start):
        index = match.start()
        if (
            text[index] == "\n"
            or not is_abbreviation_period(text, index)
            or ends_sentence(text, index)
        ):
            return index
    return len(text)


def extract_prior_conveyance(text: str) -> str | None:
    """Extract prior conveyance reference from legal description text.

    Args:
        text: Legal description text

    Returns:
        Prior conveyance string or None if not found
    """
    being_match = _PRIOR_BEING_ANCHOR.search(text)
    if being_match is not None:
        end = _prior_end(text, being_match.end())
        if end > being_match.end():
            return text[being_match.start() : end].strip()

    book_match = _PRIOR_BOOK_ANCHOR.search(text)
    if book_match is not None:
        return book_match.group(0).strip()

    inst_match = _PRIOR_INSTRUMENT_ANCHOR.search(text)
    if inst_match is not None:
        end = _prior_end(text, inst_match.end())
        return text[inst_match.start() : end].strip()

    return None


def extract_deed_clauses(text: str) -> list[DeedClause]:
    """Extract deed clauses (reservations, subject-to, together-with).

    These are metadata clauses that don't change the boundary geometry.

    Args:
        text: Legal description text

    Returns:
        List of DeedClause objects
    """
    from mp_models import DeedClause

    clauses: list[DeedClause] = []
    ClauseType = Literal["reservation", "subject_to", "together_with"]

    # Each clause runs to its sentence end (``ends_sentence``: never at an initial,
    # abbreviation or decimal point); a together-with clause also ends at a THENCE.
    # "along with" is the conveyancing phrase before a conveyancing object or opening a
    # sentence (``CLOSING_ALONG_WITH``); inside a course it is adjoiner wording.
    patterns: list[tuple[str, ClauseType]] = [
        (r"\bRESERVING\b", "reservation"),
        (r"\bSUBJECT\s+TO\b", "subject_to"),
        (
            rf"\bTOGETHER\s+WITH\b|\b{CONVEYANCING_ALONG_WITH}|(?:^|(?<=[.\n]))\s*{CLOSING_ALONG_WITH}",
            "together_with",
        ),
    ]

    for pattern, clause_type in patterns:
        position = 0
        for match in re.finditer(pattern, text, re.IGNORECASE):
            if match.start() < position:
                continue
            end = next(
                (i for i in _periods(text, match.end()) if ends_sentence(text, i)), len(text)
            )
            if clause_type == "together_with":
                course = _THENCE.search(text, match.end(), end)
                end = end if course is None else course.start()
            position = end
            clause_text = text[match.start() : end].strip().rstrip(".")
            if clause_type == "together_with":
                clause_text = clause_text.rstrip(" \t\n,;:")
            if clause_text:
                clauses.append(DeedClause(clause_type=clause_type, text=clause_text))

    return clauses


_SUBDIVISION_LEADING_STOPWORDS = frozenset(
    {
        "BEGINNING",
        "THENCE",
        "COMMENCING",
        "EXCEPT",
        "EXCEPTING",
        "RESERVING",
        "SUBJECT",
        "TOGETHER",
        "BEING",
        "DESCRIBED",
        "CONTAINING",
        "LOCATED",
        "SITUATED",
        "SITUATE",
        "LYING",
        "SAID",
        "LESS",
        "SAVE",
        "ALSO",
        "PART",
        "PLAT",
        "RECORDED",
        "OF",
        "IN",
        "ON",
        "AT",
        "TO",
        "FOR",
        "WITH",
        "FROM",
        "BY",
        "AND",
        "OR",
        "AS",
        "POINT",
        "CORNER",
        "LINE",
        "SECTION",
        "TOWNSHIP",
        "RANGE",
        "COUNTY",
        "STATE",
        "THEREFROM",
        "THEREOF",
        "HEREIN",
        "POB",
        "TPOB",
        "RPOB",
    }
)

_SUBDIVISION_ALL_STOPWORDS = _SUBDIVISION_LEADING_STOPWORDS | frozenset(
    {
        "THE",
        "NORTH",
        "SOUTH",
        "EAST",
        "WEST",
        "NORTHEAST",
        "NORTHWEST",
        "SOUTHEAST",
        "SOUTHWEST",
        "NORTHERLY",
        "SOUTHERLY",
        "EASTERLY",
        "WESTERLY",
        "N",
        "S",
        "E",
        "W",
        "NE",
        "NW",
        "SE",
        "SW",
        "FEET",
        "FOOT",
        "ACRES",
        "MORE",
    }
)

_SUBDIVISION_EXPLICIT_SUFFIXES = frozenset(
    {
        "ESTATE",
        "ESTATES",
        "SUBDIVISION",
        "ADDITION",
        "HEIGHT",
        "HEIGHTS",
        "HILL",
        "HILLS",
        "PARK",
        "PLACE",
        "MANOR",
        "ACRES",
        "VILLAGE",
        "LANDING",
        "TERRACE",
        "GARDEN",
        "GARDENS",
    }
)

_SUBDIVISION_ARTICLE_RECITAL_WORDS = frozenset(
    {
        "FOLLOWING",
        "ABOVE",
        "FOREGOING",
        "PREMISES",
        "PROPERTY",
        "PARCEL",
        "TRACT",
        "LAND",
        "MAP",
        "SURVEY",
        "DEED",
        "PUBLIC",
        "OFFICIAL",
        "HALF",
        "QUARTER",
        "REMAINDER",
        "BALANCE",
        "WHOLE",
        "ENTIRE",
        "SAME",
        "REAL",
        "WITHIN",
        "HEREINAFTER",
        "AFORESAID",
        "AFOREMENTIONED",
        "RIGHT",
        "LEFT",
        "CENTER",
        "CENTERLINE",
        "BOUNDARY",
        "ROAD",
        "STREET",
        "HIGHWAY",
        "AVENUE",
        "DRIVE",
        "LANE",
        "WAY",
    }
)


_SUBDIVISION_ARTICLE_RECITAL_ANY_WORDS = frozenset(
    {
        "HALF",
        "QUARTER",
        "LINE",
        "CORNER",
        "PART",
        "PORTION",
        "REMAINING",
        "SAID",
        "OF",
        "THEREOF",
    }
)


def extract_subdivision_reference(text: str) -> SubdivisionReference | None:
    """Extract subdivision lot/block reference from deed text.

    Args:
        text: Legal description text

    Returns:
        SubdivisionReference or None if no subdivision reference found
    """
    from mp_models import SubdivisionReference

    lot = None
    block = None
    subdivision_name = None
    plat_book = None
    plat_page = None

    lot_match = re.search(r"\bLot\s+(\w+)", text, re.IGNORECASE)
    if lot_match:
        lot = lot_match.group(1)

    block_match = re.search(r"\bBlock\s+(\w+)", text, re.IGNORECASE)
    if block_match:
        block = block_match.group(1)

    # Subdivision name: typically in ALL CAPS after Lot/Block
    name_match = re.search(
        r"\b(?:Block\s+\w+|Lot\s+\w+),?\s+([A-Z][A-Z\s]+(?:ESTATES?|SUBDIVISION|ADDITION|HEIGHTS?|HILLS?|PARK|PLACE|MANOR|ACRES|VILLAGE|LANDING|TERRACE|GARDENS?)?)\b",
        text,
    )
    if name_match:
        candidate = name_match.group(1).strip()
        words = candidate.split()
        if words:
            if words[0] == "THE":
                has_suffix = len(words) >= 3 and words[-1] in _SUBDIVISION_EXPLICIT_SUFFIXES
                second_blocked = len(words) < 2 or (
                    words[1] in _SUBDIVISION_LEADING_STOPWORDS
                    or words[1] in _SUBDIVISION_ARTICLE_RECITAL_WORDS
                    or (not has_suffix and words[1] in _SUBDIVISION_ALL_STOPWORDS)
                )
                has_recital_word = any(
                    w in _SUBDIVISION_ARTICLE_RECITAL_ANY_WORDS for w in words[1:]
                )
                valid_name = (
                    not second_blocked
                    and not has_recital_word
                    and not all(w in _SUBDIVISION_ALL_STOPWORDS for w in words)
                )
            else:
                valid_name = words[0] not in _SUBDIVISION_LEADING_STOPWORDS and not all(
                    w in _SUBDIVISION_ALL_STOPWORDS for w in words
                )
            if valid_name:
                subdivision_name = candidate

    plat_match = re.search(r"Plat\s+Book\s+(\d+),?\s*Page\s+(\d+)", text, re.IGNORECASE)
    if plat_match:
        plat_book = plat_match.group(1)
        plat_page = plat_match.group(2)

    if any([lot, block, subdivision_name, plat_book]):
        return SubdivisionReference(
            lot=lot,
            block=block,
            subdivision_name=subdivision_name,
            plat_book=plat_book,
            plat_page=plat_page,
        )

    return None
