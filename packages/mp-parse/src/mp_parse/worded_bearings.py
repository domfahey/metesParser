"""Bearings written in words: "North thirty-five degrees twelve minutes East".

The words are read only when each part states exactly one number and the whole is a
quadrant bearing. Figures in brackets after them must state the same bearing. Otherwise
the wording is left as it is, and its course has no bearing and stops for review.
"""

from __future__ import annotations

import re
from re import Match

from .source_text import _sub
from .worded_lengths import _WORDS, _worded_values

_NUMBER = rf"(?:\d{{1,2}}|no|zero|{_WORDS})"
_AND = r"\s*,?\s*(?:and\s+)?"
_WORDED_BEARING = re.compile(
    r"\b(?P<first>north|south|[NS]\b\.?)\s*,?\s*"
    rf"(?P<degrees>{_NUMBER})\s*(?:degrees?|deg\b\.?)"
    rf"(?:{_AND}(?P<minutes>{_NUMBER})\s*(?:minutes?|min\b\.?))?"
    rf"(?:{_AND}(?P<seconds>{_NUMBER})\s*(?:seconds?|sec\b\.?))?"
    r"\s*,?\s*(?P<last>(?:east|west|[EW])\b)"
    r"(?P<figures>\.?\s*\(\s*[NS](?:orth|outh)?\b[^()]{0,60}\))?",
    re.IGNORECASE,
)
# "due North forty-five degrees East" contradicts itself (ADR 0011).
_DUE_BEFORE = re.compile(r"\bdue[\s,]*$", re.IGNORECASE)
_FIGURES = re.compile(
    r"\.?\s*\(\s*([NS])(?:orth|outh)?\.?\s*(\d{1,2})\s*(?:[°º˚]|degrees?|deg\.?)"
    r"\s*(?:(\d{1,2})\s*(?:['’′]|minutes?|min\.?)\s*)?"
    r"(?:(\d{1,2})\s*(?:[\"”″]|''|seconds?|sec\.?)\s*)?([EW])(?:ast|est)?\.?\s*\)",
    re.IGNORECASE,
)


def _number(words: str | None) -> int | None:
    """Return the whole number ``words`` state (0 for a part left out), else None."""
    if words is None or words.lower() in ("no", "zero"):
        return 0
    if words.isdigit():
        return int(words)
    values = _worded_values(words)
    value = values.pop() if len(values) == 1 else None
    return int(value) if value is not None and value == int(value) else None


def _in_figures(match: Match[str]) -> str:
    """Return the bearing with its numbers in figures, or the wording when it is not read."""
    stated = [part for part in ("degrees", "minutes", "seconds") if match[part]]
    due = _DUE_BEFORE.search(match.string[max(0, match.start() - 20) : match.start()])
    if due or all(match[part].isdigit() for part in stated):
        return match[0]
    degrees, minutes, seconds = (_number(match[p]) for p in ("degrees", "minutes", "seconds"))
    if degrees is None or minutes is None or seconds is None:
        return match[0]
    if minutes >= 60 or seconds >= 60 or degrees * 3600 + minutes * 60 + seconds > 90 * 3600:
        return match[0]
    if match["figures"]:
        figures = _FIGURES.fullmatch(match["figures"])
        if figures is None:
            return match[0]
        angle = [int(part or 0) for part in figures.group(2, 3, 4)]
        quadrant = (figures[1] + figures[5]).upper()
        if (
            angle != [degrees, minutes, seconds]
            or quadrant != (match["first"][0] + match["last"][0]).upper()
        ):
            return match[0]
    numbers = {"degrees": degrees, "minutes": minutes, "seconds": seconds}
    parts = " ".join(f"{numbers[part]} {part}" for part in stated)
    return f"{match['first']} {parts} {match['last']}"


def read_worded_bearings(text: str) -> str:
    """Replace each bearing whose words can be read by the same bearing in figures."""
    return _sub(_WORDED_BEARING, _in_figures, text)
