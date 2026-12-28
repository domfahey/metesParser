"""Sentence, punctuation, and bracket-boundary utilities for legal descriptions."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator
from itertools import pairwise

from .source_text import _join, _SourceText

# Sentence-boundary markers where the legal description ends and post-description
# metadata begins.  The pattern requires ". " before the keyword so that phrases
# embedded *within* a call (e.g., "subject to easement rights") are not matched.
_METADATA_BOUNDARY = re.compile(
    r"\.\s+(?:"
    r"THE ABOVE DESCRIBED"
    r"|BEING (?:the same|all that|lot|part)"
    r"|CONTAINING"
    r"|SUBJECT TO"
    r"|UNDER AND SUBJECT"
    r"|TOGETHER WITH"
    r"|RESERVING"
    r"|Said premises"
    r"|This conveyance"
    r"|I hereby certify"
    r"|Certified by"
    r"|Surveyed by"
    r"|AS SHOWN ON"
    r")",
    re.IGNORECASE,
)

# Words whose trailing period abbreviates them ("Main St.", "Acme Co.", "Deed Bk. 12").
_ABBREVIATIONS = frozenset(
    {
        "ave", "blvd", "dr", "ft", "in", "no", "rd", "st",
        "bk", "co", "corp", "inc", "jr", "ltd", "mr", "mrs", "ms", "pg", "sr", "vol", "wm",
    }
)  # fmt: skip
# A word opening a new deed clause or description; a period before it ends a sentence
# even after an initial or abbreviation ("Lot B. Subject to ...", "Acme Inc. ALSO ...").
_CLAUSE_OPENING_WORD = re.compile(
    r"\s+(?:ALSO|BEING|BEGINNING|COMMENCING|CONTAINING|EXCEPT\w*|INCLUDING|LESS|RESERVING"
    r"|SAVE|SAVING|SUBJECT|THENCE|TOGETHER|UNDER|PARCEL|TRACT)\b",
    re.IGNORECASE,
)


# A lot/block/section label before a single letter ("Lot B", "Tract C"): the letter is
# the label, not an initial, so a period after it is not an abbreviation period.
_LABEL_BEFORE = re.compile(
    r"(?<![A-Za-z])(?:lots?|blocks?|sections?|parcels?|tracts?|units?)\s+$", re.IGNORECASE
)
_SENTENCE_START = re.compile(r"\s+[A-Z(]")
_BLANK_REST = re.compile(r"\s*$")
# Document structure that ends any wording before it, with or without a period: a
# paragraph break (blank line), a markdown heading ("#" at a line start, "##"+ after
# whitespace: normalization flattens line breaks), a markdown bullet at a line start
# or a checkbox bullet ("- [ ]"), a markdown table cell border ("|") or an HTML tag
# ("</td>", "<tr>").
STRUCTURE_BREAK = re.compile(
    r"\n[ \t]*\n|\|"
    r"|(?:^|\n)[ \t]*(?:#{1,6}|[-*+])[ \t]"
    r"|(?<=\s)#{2,6}[ \t]"
    r"|(?<=\s)[-*+][ \t]+\[[ xX]?\]"
    r"|</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>\n]*)?/?>",
    re.MULTILINE,
)
_SPACES = re.compile(r"[ \t]*")


def _structure_follows(text: str, index: int) -> bool:
    """Return whether document structure (``STRUCTURE_BREAK``) follows ``text[index]``."""
    after = _SPACES.match(text, index + 1)
    return after is not None and STRUCTURE_BREAK.match(text, after.end()) is not None


def is_abbreviation_period(
    text: str, index: int, *, abbreviations: frozenset[str] = _ABBREVIATIONS
) -> bool:
    """Return whether the period at ``text[index]`` belongs to a word, not a sentence.

    A decimal point ("1.5"), a single-letter initial or acronym letter ("John A.
    Smith", "U.S."), or a known abbreviation ("Co.", "Bk.", "Jr.") keeps its period.
    A single letter labelled by "Lot", "Block", "Section", "Parcel", "Tract" or
    "Unit" ("Lot B.") is a label, not an initial. Only the word before ``index``
    is read, so the check costs the same anywhere in a long text.
    """
    if text[index + 1 : index + 2].isdigit():
        return True
    start = index
    while start > 0 and text[start - 1].isascii() and text[start - 1].isalpha():
        start -= 1
    word = text[start:index]
    if not word:
        return False
    if len(word) == 1:
        return not _LABEL_BEFORE.search(text, max(0, start - 12), start)
    return word.lower() in abbreviations


def ends_sentence(text: str, index: int) -> bool:
    """Return whether the period at ``text[index]`` ends a sentence.

    It ends one before the end of ``text``, before document structure (a paragraph
    break, a markdown heading, bullet or table border, an HTML tag: ``STRUCTURE_BREAK``),
    or before whitespace and a capital or "(", unless it is an initial, acronym,
    abbreviation or decimal point. Before a clause opening word ("Subject to", "ALSO",
    "Being") a period always ends the sentence.
    """
    if _BLANK_REST.match(text, index + 1) or _structure_follows(text, index):
        return True
    if not _SENTENCE_START.match(text, index + 1):
        return False
    return bool(_CLAUSE_OPENING_WORD.match(text, index + 1)) or not is_abbreviation_period(
        text, index
    )


def breaks_at_period(text: str, index: int) -> bool:
    """Return whether the period at ``text[index]`` ends the wording before it.

    It does unless it is part of a word (``is_abbreviation_period``) that no new
    sentence follows (``ends_sentence``: "Main St. Subject to ..."). At the end of
    ``text`` an abbreviation keeps its period ("to a point on Main St.").
    """
    if not is_abbreviation_period(text, index) or _structure_follows(text, index):
        return True
    return bool(_SENTENCE_START.match(text, index + 1)) and ends_sentence(text, index)


def _periods(text: str, start: int = 0) -> Iterator[int]:
    """Yield the index of each period in ``text`` from ``start`` on."""
    index = text.find(".", start)
    while index >= 0:
        yield index
        index = text.find(".", index + 1)


def _closed_bracket_spans(text: str) -> tuple[list[int], list[int]]:
    """Starts and ends of the closed top-level bracketed groups, for ``_in_spans``."""
    closed = [(s, e) for s, e, is_closed in bracket_groups(text) if is_closed]
    return [s for s, _ in closed], [e for _, e in closed]


def _in_spans(spans: tuple[list[int], list[int]], position: int) -> bool:
    """Return whether ``position`` lies strictly inside one of the sorted ``spans``."""
    starts, ends = spans
    index = bisect_right(starts, position - 1) - 1
    return index >= 0 and position < ends[index]


def _is_lexical_period(text: str, index: int) -> bool:
    """Recognize a period belonging to original wording, including expanded abbreviations."""
    if isinstance(text, _SourceText) and (origin := text.origins[index]) is not None:
        start, end = origin
        if end == start + 1 and text.source[start] == ".":
            return is_abbreviation_period(text.source, start)
    return is_abbreviation_period(text, index)


def _trim_clause_tail(text: str) -> str:
    """Trim separators at a course boundary while retaining an abbreviation's period."""
    end = len(text)
    while end and ((char := text[end - 1]).isspace() or char in ",;."):
        if char == "." and _is_lexical_period(text, end - 1):
            break
        end -= 1
    return text[:end]


def _before_clause_delimiter(text: str) -> str:
    """Trim a call at sentence punctuation without splitting decimals or abbreviations.

    A period ends the wording unless it belongs to a word ("John A. Smith", "Main
    St.") that no sentence follows (``breaks_at_period``). A ';' inside a closed
    bracketed group is part of the group, never a delimiter.
    """
    bracketed: tuple[list[int], list[int]] | None = None
    for match in re.finditer(r"[;.]", text):
        if match.group() == ".":
            if not breaks_at_period(text, match.start()):
                continue
            if _BLANK_REST.match(text, match.end()) and _is_lexical_period(text, match.start()):
                continue
        if match.group() == ";":
            if bracketed is None:
                bracketed = _closed_bracket_spans(text)
            if _in_spans(bracketed, match.start()):
                continue
        return text[: match.start()]
    return text


def split_outside_brackets(text: str, separator: str = ";") -> list[str]:
    """Split ``text`` at ``separator`` except inside a closed bracketed group."""
    if separator not in text:
        return [text]
    bracketed = _closed_bracket_spans(text)
    pieces: list[str] = []
    start = 0
    index = text.find(separator)
    while index >= 0:
        if not _in_spans(bracketed, index):
            pieces.append(text[start:index])
            start = index + 1
        index = text.find(separator, index + 1)
    pieces.append(text[start:])
    return pieces


def _scan_brackets(text: str) -> tuple[list[tuple[int, int, bool]], list[int]]:
    """Scan ``text`` once: top-level bracketed groups and stray closing brackets.

    Groups are (start, end, closed), nested-aware; an unclosed group runs to the end
    of ``text``. A stray closer is a closing bracket with no opener in ``text``.
    """
    groups: list[tuple[int, int, bool]] = []
    strays: list[int] = []
    depth = 0
    start = 0
    for index, char in enumerate(text):
        if char in "([":
            if depth == 0:
                start = index
            depth += 1
        elif char in ")]":
            if depth:
                depth -= 1
                if depth == 0:
                    groups.append((start, index + 1, True))
            else:
                strays.append(index)
    if depth:
        groups.append((start, len(text), False))
    return groups, strays


def bracket_groups(text: str) -> list[tuple[int, int, bool]]:
    """Return top-level bracketed groups (nested-aware) as (start, end, closed)."""
    return _scan_brackets(text)[0]


def _unmatched_close(text: str, start: int) -> int | None:
    """Index of the first closing bracket after ``start`` that closes an earlier bracket."""
    strays = _scan_brackets(text[start:])[1]
    return start + strays[0] if strays else None


def _remove_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """Return ``text`` with ``spans`` replaced by one space each."""
    merged: list[tuple[int, int]] = []
    for s, e in sorted(spans):
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(e, merged[-1][1]))
        else:
            merged.append((s, e))
    if not merged:
        return text
    parts = [text[: merged[0][0]].rstrip()]
    for (_, end), (start, _) in pairwise(merged):
        if gap := text[end:start].strip():
            parts.append(gap)
    parts.append(text[merged[-1][1] :].lstrip())
    return _join(" ", parts)
