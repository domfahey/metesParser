"""Remove a due direction that is left over from a misread quadrant bearing (ADR 0011).

"N 45o E 100 feet" is normalized to "due North 45o E 100 feet", which reads as due North.
This check runs after a course has been read and looks only for such leftovers beside the
due direction: degrees, or a second direction. It does not judge whose bearing a direction
is. It can only remove a bearing; it never supplies one, nor a length or an endpoint.

It reads a bounded number of characters beside each due direction, token by token.
"""

from __future__ import annotations

import re

from mp_bearing import due_cardinal_to_azimuth
from mp_models import (
    UNACCOUNTED_BEARING_NOTE_PREFIX,
    VERBATIM_NOTE_PREFIXES,
    DeedCall,
    split_notes,
)

from .dms_forms import _DUE_COURSE_BEARING

_I = re.IGNORECASE
_WINDOW = 120  # characters read after a due direction
_MISREAD_TOKENS = 12  # a misread quadrant closes within this many tokens
_TOKEN = re.compile(r"[NS]\.\s?[EW]\b\.?|[A-Za-z]+|\d+(?:[.,]\d+)*|[^\sA-Za-z\d]", _I)

_LETTER = r"n|s|e|w"
_WORD = r"north|south|east|west"
_COMPOUND = r"[ns]\.?\s?[ew]\.?|(?:north|south)(?:east|west)"
_DIRECTION = re.compile(rf"(?:{_LETTER}|ea|(?:{_WORD}|{_COMPOUND})(?:erly|wardly|wards?)?)$", _I)
_NUMBER_WORD = re.compile(
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
    r"|(?:thir|four|fif|six|seven|eigh|nine)teen"
    r"|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|half)$",
    _I,
)
_DEGREE_WORD = re.compile(r"(?:o|d|dgs?|degs?|degre+s*|points?|pts?)$", _I)
_DEGREE_MARKS = frozenset("°º˚*~^")
_ANGLE_PART = re.compile(r"(?:and|m|mins?|minutes?|s|secs?|seconds?)$", _I)
_VARIATION = frozenset(("variation", "declination"))  # of the compass, not the course
_MISREAD_MARKS = frozenset("o*~^")  # these never belong to a quadrant that was read
_LENGTH_UNIT = re.compile(
    r"(?:feet|foot|ft|chains?|chs?|links?|lks?|rods?|poles?|perch(?:es)?|yards?|yds?"
    r"|met(?:er|re)s?|miles?|varas?)$",
    _I,
)
# Words that lead from the due direction to a number that still belongs to it.
_CONNECTORS = frozenset(
    "by with on at to in a an the of bearing course angle line along ( ,".split()
)
# After a direction, these words go on with the course; another word makes it a name or a
# side ("West Street", "East line of Lot 5").
_GOES_ON = frozenset(
    "a about along and approximately at by continuing crossing distance following for in "
    "more on parallel passing running the thence through to with".split()
)
# After a single letter, these make it a place: "the W line", "E Street".
_PLACES = frozenset(
    "ave avenue boundary corner drive from half line of quarter rd road side st street".split()
)
_ANGLE_BEFORE = re.compile(rf"(?:degrees?|deg\.?|[°º˚])\s*(?:{_WORD}|[NSEW])\s+(?:of|from)\s+$", _I)


def _block_misread_quadrant(call: DeedCall, reading: str) -> DeedCall:
    """Return ``call``, without its due direction when a misread quadrant left it.

    ``reading`` is what the course was read from. Only the azimuth and the notes can
    change. A failure inside the check blocks the course; it never drops it.
    """
    azimuth = call.bearing_azimuth_deg_from_north
    if azimuth is None or call.bearing_quadrant:
        return call
    try:
        phrase = _leftover(reading, azimuth)
        if phrase is None:
            return call
        note = f"{UNACCOUNTED_BEARING_NOTE_PREFIX}{' '.join(phrase.split())!r}"
        # Verbatim notes stay last: a later fixed note is split from them as before.
        notes = split_notes(call.notes)
        verbatim = (i for i, n in enumerate(notes) if n.startswith(VERBATIM_NOTE_PREFIXES))
        at = next(verbatim, len(notes))
        joined = "; ".join((*notes[:at], note, *notes[at:]))
    except Exception:  # an error here must not turn into a skipped course
        note = f"{UNACCOUNTED_BEARING_NOTE_PREFIX}check failed on {reading[:80]!r}"
        joined = f"{note}; {call.notes}" if call.notes else note
    return call.model_copy(update={"bearing_azimuth_deg_from_north": None, "notes": joined})


def _leftover(text: str, azimuth: float) -> str | None:
    """The wording from a due direction to the leftover of a misread quadrant beside it.

    ``text`` is normalized, so "N 45o E" is quoted as "due North 45o E".
    """
    for due in _DUE_COURSE_BEARING.finditer(text):
        if due_cardinal_to_azimuth(due.group().replace("ſ", "s")) != azimuth:
            continue
        if _ANGLE_BEFORE.search(text[max(0, due.start() - 30) : due.start()]):
            return due.group()
        after = text[due.end() : due.end() + _WINDOW]
        tokens = list(_TOKEN.finditer(after))
        found = _leftover_token([t.group() for t in tokens], azimuth)
        if found is not None:
            return text[due.start() : due.end() + tokens[found].end()]
    return None


def _leftover_token(tokens: list[str], azimuth: float) -> int | None:
    """Index of the token that shows a misread quadrant after a due direction."""
    start = 0
    while start < len(tokens) and tokens[start].lower() in _CONNECTORS | {".", ";", ":"}:
        start += 1
    if start < len(tokens) and _is_second(tokens, start, azimuth):
        # "due North by East", but not "due North to East Street" or "due North, West line".
        return start if all(t.lower() in {"by", ",", ".", "("} for t in tokens[:start]) else None
    if start < len(tokens) and _is_number(tokens[start]):
        found = _closing_direction(tokens, start, azimuth)
        if found is None and start + 1 < len(tokens) and _is_degree(tokens[start + 1]):
            found = start + 1  # "N 45o 100 feet": degrees, whatever follows
        if found is not None:
            return found
    return _angle_or_second_leg(tokens, azimuth)


def _closing_direction(
    tokens: list[str], start: int, azimuth: float, *, only_angles: bool = False
) -> int | None:
    """The E or W that closes "45o E", "45 and 30 minutes E" after a due direction.

    With ``only_angles`` nothing but numbers, marks and minutes may stand between.
    """
    for i in range(start + 1, min(start + _MISREAD_TOKENS, len(tokens))):
        if _is_second(tokens, i, azimuth):
            return i
        if only_angles and not (
            _is_number(tokens[i]) or _ANGLE_PART.match(tokens[i]) or tokens[i] in "'\"′″’”-"
        ):
            return None
        if _LENGTH_UNIT.match(tokens[i]):
            # "N 45 feet E 100 feet" is misread; "100 feet to the East line" is a length.
            after = i + 1 + (tokens[i + 1 : i + 2] == ["."])
            return after if after < len(tokens) and _is_second(tokens, after, azimuth) else None
    return None


def _angle_or_second_leg(tokens: list[str], azimuth: float) -> int | None:
    """Degrees with no quadrant of their own, or a second leg's direction and length."""
    for i, token in enumerate(tokens):
        before = tokens[i - 1].lower() if i else ""
        if _is_degree(token):
            own = tokens[i - 2] if i > 1 else ""
            if any(t.lower() in _VARIATION for t in tokens[max(0, i - 5) : i]):
                continue
            misread = token.lower() in _MISREAD_MARKS
            if _is_number(before) and (misread or not _DIRECTION.match(own)):
                found = _closing_direction(tokens, i, azimuth, only_angles=True)
                if found is not None:
                    return found
        elif (
            before in {",", "and", "then", "&"}
            and _DIRECTION.match(token)
            and _is_second(tokens, i, azimuth)
            and i + 1 < len(tokens)
            and tokens[i + 1][0].isdigit()
            and tokens[i + 2 : i + 3] != ["/"]  # "the NE 1/4 and NW 1/4"
        ):
            return i
    return None


def _is_degree(token: str) -> bool:
    return token in _DEGREE_MARKS or _DEGREE_WORD.match(token) is not None


def _is_number(token: str) -> bool:
    return token[:1].isdigit() or _NUMBER_WORD.match(token) is not None


def _is_second(tokens: list[str], i: int, azimuth: float) -> bool:
    """True when ``tokens[i]`` is a direction across ``azimuth``, and not part of a name."""
    token = tokens[i]
    if not _DIRECTION.match(token):
        return False
    first = token[0].lower()
    if len(token) > 5 or len(token.replace(".", "")) == 2 and token.lower() != "ea":
        across = True  # a compound such as NE, or "easterly"
    else:
        across = first in ("ew" if azimuth in (0.0, 180.0) else "ns")
    if not across:
        return False
    dotted = tokens[i + 1 : i + 2] == ["."]
    following = "".join(tokens[i + 1 + dotted : i + 2 + dotted])
    if not following[:1].isalpha():
        return True
    if following.lower() in _GOES_ON or _is_number(following):
        return True
    # "E. Smith" is a name; "45 E Smith" is not.
    is_name = dotted and following[0].isupper()
    return len(token) == 1 and following.lower() not in _PLACES and not is_name
