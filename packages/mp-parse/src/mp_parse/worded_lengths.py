"""Lengths written in words: "one hundred (100) feet", "one hundred feet".

Figures given with the words are read only when the words state the same number. Words
alone are read only when they state exactly one number. Otherwise the length is left as
written and its course stops for review.
"""

from __future__ import annotations

import re
from difflib import get_close_matches
from re import Match

from .source_text import _sub
from .units import LENGTH_NUMBER, LENGTH_UNIT, NUMERIC_DASHES, normalize_unit_token, parse_number

_ONES = {
    word: value
    for value, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen".split(),
        1,
    )
}
_TENS = {
    word: value * 10
    for value, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)
} | {"fourty": 40, "ninty": 90}
_PARTS = {
    "half": 2, "halves": 2, "third": 3, "quarter": 4, "fourth": 4, "eighth": 8,
    "tenth": 10, "sixteenth": 16, "hundredth": 100, "thousandth": 1000,
}  # fmt: skip
_NUMBER_WORD = (
    rf"(?:{'|'.join(sorted([*_ONES, *_TENS, *_PARTS], key=len, reverse=True))}"
    r"|hundred|thousand)s?"
)
_DASH = f"[{re.escape(NUMERIC_DASHES)}]"
_JOIN = rf"(?:\s*{_DASH}\s*|\s+(?:(?:and|&)\s+(?:no\s+)?)?|(?<=thousand),\s*)"
# "one hundred seventy-six and seventy-five hundredths", "one hundred and 50/100".
_WORDS = (
    rf"\b(?:a\s+(?=hundred|thousand))?{_NUMBER_WORD}\b(?:{_JOIN}{_NUMBER_WORD}\b){{0,15}}"
    r"(?:\s+and\s+\d{1,3}/\d{1,4}(?!\d))?"
)
_UNIT = rf"(?:{LENGTH_UNIT}|inch(?:es)?\b)"
_WORDED_LENGTH = re.compile(
    rf"(?P<words>{_WORDS})\s*(?P<before>{_UNIT})?\s*"
    rf"\(\s*(?P<figures>{LENGTH_NUMBER})\s*(?:(?P<inside>{_UNIT})\.?\s*)?\)"
    rf"(?:\s*(?P<after>{_UNIT}))?",
    re.IGNORECASE,
)
# "one hundred feet". A singular unit before a noun is a width or a name ("a fifty foot
# road", "Three Mile Creek"), and figures in brackets after the unit must be compared.
_WORDS_ONLY = re.compile(
    rf"(?P<words>{_WORDS})\s*(?:{_DASH}\s*)?(?P<unit>(?:feet|ft|poles|rods|perches|chains|links"
    r"|varas|arpents|toises|furlongs|met(?:er|re)s|miles|inches)\b"
    r"|(?:foot|pole|rod|perch|chain|link|furlong|met(?:er|re)|mile|inch)\b"
    r"(?=\s*(?:[,;.]|$|(?:to|along|from|and|more|thence)\b)))"
    rf"(?!\s*\(\s*{LENGTH_NUMBER}\s*(?:{_UNIT}\.?\s*)?\))",
    re.IGNORECASE,
)
# "Route Twenty five hundred feet": the first words can be the road's number.
_NUMBERED_THING_BEFORE = re.compile(
    r"(?<!said\s)(?<!the\s)(?<!this\s)"
    r"\b(?:lots?|route|highway|road|block|section|parcel|tract|plot|number|no\.?)\s+$",
    re.IGNORECASE,
)
# "100 and fifty hundredths feet": the words are only the end of a number.
_NUMBER_JOINED_BEFORE = re.compile(r"[\d)]\s*(?:and|&)\s+$", re.IGNORECASE)
# "one hundred feet and twenty-five hundredths of a foot".
_PART_OF_A_UNIT_AFTER = re.compile(
    rf"\s*,?\s*(?:and\s+)?{_WORDS}\s+of\s+(?:an?|one)\s+{_UNIT}", re.IGNORECASE
)
# "(100) feet" after words that are not all number words ("one hunderd (100) feet").
_FIGURES = re.compile(rf"\(\s*{LENGTH_NUMBER}\s*\)\s*{_UNIT}", re.IGNORECASE)
# "one hundred and 50/100 feet" is 100.50 feet, never the fraction alone.
_SPLIT_FRACTION = re.compile(
    rf"(?:\b{_NUMBER_WORD}|(?<![\d.,])\d[\d.,]{{0,15}}\s*\)?)\s*(?:\band\b|&)\s*"
    rf"\d{{1,3}}/\d{{1,4}}\s*{_UNIT}",
    re.IGNORECASE,
)
_ANY_NUMBER_WORD = re.compile(rf"\b{_NUMBER_WORD}\b", re.IGNORECASE)
# "twenty (20) feet eight nine inches": a further part whose words are not read.
_WORDED_PART = re.compile(rf"\s*,?\s*(?:and\s+)?{_WORDS}\s*{_UNIT}", re.IGNORECASE)
_TOKEN = re.compile(r"[a-z]+|\d+/\d+")
# A bracket counts when it marks unreadable text: "[illegible] fifty", "(?) fifty".
_WORD_BEFORE = re.compile(r"([A-Za-z]+|\]|\?\)?)[\s,.\-]*$")
_TOLERANCE = 0.005


def _whole(tokens: list[str]) -> int | None:
    """Return the whole number ``tokens`` state, or None when they are not one number."""
    for word, size in (("thousand", 1000), ("hundred", 100)):
        if word in tokens:
            at = tokens.index(word)
            count = _whole(tokens[:at]) if at else 1
            tail = tokens[at + 1 :]
            if tail[:1] == ["and"] and len(tail) > 1:
                tail = tail[1:]
            rest = _whole(tail) if tail else 0
            if not count or rest is None or rest >= size or (size == 100 and count > 99):
                return None
            return count * size + rest
    if len(tokens) == 1:
        return _ONES.get(tokens[0]) or _TENS.get(tokens[0])
    if len(tokens) == 2 and tokens[0] in _TENS and _ONES.get(tokens[1], 10) < 10:
        return _TENS[tokens[0]] + _ONES[tokens[1]]
    return None


def _fraction(tokens: list[str]) -> set[float]:
    """Return every value below one that ``tokens`` can state ("fifty one-hundredths")."""
    if len(tokens) == 1 and "/" in tokens[0]:
        top, bottom = map(int, tokens[0].split("/"))
        return {top / bottom} if top < bottom else set()
    size = _PARTS.get(tokens[-1]) or _PARTS.get(tokens[-1].removesuffix("s"))
    if size is None:
        return set()
    values = set()
    # "three one-hundredths" is three of "one hundredth".
    for count in (tokens[:-1], tokens[:-2] if tokens[-2:-1] == ["one"] else []):
        parts = 0 if count == ["no"] else _whole(count) if count else None
        if parts is not None and parts < size:
            values.add(parts / size)
    return values


def _worded_values(words: str) -> set[float]:
    """Return every number the words can state; empty when they are not one number."""
    tokens = _TOKEN.findall(words.lower())
    if tokens[0] == "a":
        tokens = tokens[1:]
    whole = _whole(tokens)
    values = {float(whole)} if whole is not None else set()
    values |= _fraction(tokens)
    for at, token in enumerate(tokens[:-1]):
        if at and token == "and":
            whole = _whole(tokens[:at])
            if whole is not None:
                values |= {whole + part for part in _fraction(tokens[at + 1 :])}
    return values


def _continues_a_number(text: str, start: int) -> bool:
    """Return whether the words at ``start`` follow a part of their number that is not read."""
    before = _WORD_BEFORE.search(text[max(0, start - 40) : start])
    if before is None:
        return False
    word = before[1].lower()
    if not word.isalpha():
        return True
    return bool(
        _ANY_NUMBER_WORD.fullmatch(word)
        or get_close_matches(word, ["hundred", "thousand"], n=1, cutoff=0.75)
    )


def _unit_key(unit: str) -> str:
    return "inches" if unit.lower().startswith("inch") else normalize_unit_token(unit)


def _agreed_length(match: Match[str]) -> str | None:
    """Return "100 feet" for an agreeing worded length, else None."""
    units = [unit for unit in match.group("after", "before", "inside") if unit]
    if len({_unit_key(unit) for unit in units}) != 1:
        return None
    text, end = match.string, match.end()
    if (
        _continues_a_number(text, match.start())
        or _WORDED_PART.match(text, end)
        or _PART_OF_A_UNIT_AFTER.match(text, end)
    ):
        return None
    figures = parse_number(match["figures"])
    if not any(abs(figures - value) < _TOLERANCE for value in _worded_values(match["words"])):
        return None
    unit = next((unit for unit in units if unit.isalpha()), units[0])
    return f"{match['figures']} {unit}"


def _words_only_length(match: Match[str]) -> str:
    """Return "100 feet" for "one hundred feet", or the wording when it is not one number."""
    text, start = match.string, match.start()
    values = _worded_values(match["words"])
    before = text[max(0, start - 40) : start]
    if (
        len(values) != 1
        or _continues_a_number(text, start)
        or _NUMBERED_THING_BEFORE.search(before)
        or _NUMBER_JOINED_BEFORE.search(before)
        or _PART_OF_A_UNIT_AFTER.match(text, match.end())
    ):
        return match[0]
    return f"{values.pop():.6f}".rstrip("0").rstrip(".") + f" {match['unit']}"


def read_worded_lengths(text: str) -> str:
    """Replace each length whose words can be read by its figures and unit."""
    # Words alone first: "twenty (20) feet eight inches" needs its inches read.
    text = _sub(_WORDS_ONLY, _words_only_length, text)
    return _sub(_WORDED_LENGTH, lambda match: _agreed_length(match) or match[0], text)


def unread_worded_length(text: str) -> str | None:
    """Return the first length ``read_worded_lengths`` left as written in ``text``."""
    for match in _WORDED_LENGTH.finditer(text):
        if any(match.group("after", "before", "inside")):
            return match[0]
    words = _WORDS_ONLY.search(text)
    if words:
        return words[0]
    split = _SPLIT_FRACTION.search(text)
    if split:
        return split[0]
    for match in _FIGURES.finditer(text):
        clause = re.split(r"[;:()\d]", text[max(0, match.start() - 60) : match.start()])[-1]
        word = _ANY_NUMBER_WORD.search(clause)
        if word:
            return clause[word.start() :] + match[0]
    return None
