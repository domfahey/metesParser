"""Remove a course bearing that the deed's wording gives to something else.

This check runs after a course has been read (ADR 0011). It never supplies a bearing, a
length or an endpoint. A clearly written bearing ("N 45 E" with its degree mark) stays
unless the wording shows it is not the course's own. A due direction may be a misread
quadrant, so it stays only when the wording shows it is complete and the course's own.

Patterns repeat only over a fixed count or over single words that cannot be split two
ways, and searches that end at the bearing see a bounded tail, so cost stays bounded.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from mp_bearing import normalize_cardinal_word
from mp_models import (
    AMBIGUOUS_DECIMAL_DEGREES_NOTE,
    NEIGHBOUR_BEARING_NOT_TANGENT_NOTE_PREFIX,
    UNACCOUNTED_BEARING_NOTE_PREFIX,
    UNREAD_CHORD_BEARING_NOTE_PREFIX,
    UNREAD_TANGENT_BEARING_NOTE_PREFIX,
    VERBATIM_NOTE_PREFIXES,
    DeedCall,
    split_notes,
)

from .curve_extract import (
    _LENGTH_TOKEN,
    CURVE_KEYWORD_PATTERN,
    _boundary_course_text,
    _describes_curve,
)
from .curve_tangents import _azimuth_of
from .dms_forms import (
    _DASHED_LABEL_BEFORE,
    _IDENTIFIER_BEFORE,
    _course_bearing_spans,
    _ends_with,
    _normalize_bearing_segments,
    extract_direction,
)
from .record_calls import (
    _CONCAVITY_CLAUSE,
    _bearing_pairs,
    _is_tie_or_adjoiner,
    _prepare_course_text,
)
from .source_text import _source_excerpt
from .units import LENGTH_NUMBER, LENGTH_UNIT

_I = re.IGNORECASE
_SAME = 1 / 3600  # one arcsecond, in degrees
_TAIL = 200  # characters before a bearing that can say whose it is
_NEXT = 300  # characters after a bearing that can still qualify it

_POINT = r"(?:(?:north|south)(?:[\s-]?(?:east|west))?|east|west)"
_COMPASS = rf"(?:{_POINT}|[NS]\.?\s?[EW]|[NSEW])(?:erly|wardly|wards?)?(?![A-Za-z])"
# A compass word that names a side or a street, not a way to go.
_NAMES = (
    r"(?=\.?\s+(?:(?:side|street|road|avenue|boundary|right)?\s?-?lines?|sidelines?|side|boundary"
    r"|bank|bound|margin|edge|end|corner|half|quarter|part|portion|street|st|avenue|ave|road|rd"
    r"|drive|lane|of|and)\b|\s+\d+(?:/\d|st\b|nd\b|rd\b|th\b))"
)
# "N" or "S", a number, then "E" or "W" with nothing but numbers, marks and angle words
# between: a bearing in some notation, readable or not.
_BEARING_LIKE = re.compile(
    r"(?<![A-Za-z0-9])(?:N|S|north|south)\.?\s*(\d+)(/?)(?:[^A-Za-z,;()]|(?<![A-Za-z])"
    r"(?:degrees?|deg|minutes?|mins?|seconds?|secs?|and|half|quarter|fourth|[odms])(?![A-Za-z])"
    r"|(?<=\d)[odms](?![A-Za-z])){0,40}(?<![A-Za-z])(?:E|W|east|west)(?:erly)?(?![A-Za-z])",
    _I,
)
_NOW = re.compile(r"\bnow\s*$", _I)


class _Span(NamedTuple):
    start: int
    end: int
    azimuth: float | None


# --- Wording before a bearing that gives it to something else -------------------------
_FILL = r"(?:(?:as|at|being|bears|bearing|running|on|an?|the|course|line|of)\s+){0,4}"
_QUALIFIED = re.compile(
    r"\b(?:(?<!now or )formerly|previously|originally|recorded|not|erroneous(?:ly)?|incorrectly"
    r"|nearly|instead\s+of|(?:less|more|other)\s+than|reverse\s+of|convex|concave"
    rf"|opposite\s+(?:direction\s+)?(?:of|from|to))\s+{_FILL}$",
    _I,
)
_LINE_OF = (
    r"(?:(?:an?|the|said)\s+)?(?:(?:line|course|bearing|direction)\s+)?"
    r"(?:(?:which|bears|bearing|running|having\s+an?\s+bearing|of|is)\s+){0,3}$"
)
# "at right angles to a line bearing N 45 E", "30 degrees right from N 45 E"
_MEASURED = re.compile(
    r"(?:\u00b0|\b(?:degrees?|right|left|angles?|perpendicular|normal|parallel|radial|convex|concave"
    r"|east|west|north|south))\s+(?:(?:right|left|east|west|north|south|more|less)\s+)?"
    rf"(?:to|from|of|than|with)\s+{_LINE_OF}",
    _I,
)
_TO_A_BEARING = re.compile(
    rf"(?<!tangent )(?<!turning )(?<!changing )(?<![A-Za-z])to\s+{_LINE_OF}", _I
)
_VERB = re.compile(
    r"\b(?:(?P<run>running|runs)|bears|bearing|stands|lies|being|is|having\s+an?\s+(?:tangent\s+)?bearing)"
    r"(?:\s+(?:of|is|on))?\s*$",
    _I,
)
_A_LENGTH = re.compile(
    rf"(?:\b(?:a|the)\s+)?(?:\bdistance\s+of\s+)?{LENGTH_NUMBER}\s*{LENGTH_UNIT}\.?", _I
)
_RELATIVE = re.compile(r"\b(?:which|that|whose|said|it)\b", _I)
_GOVERNS = re.compile(
    r"\b(?:(?P<own>along|with|by|following|from)"
    r"|(?P<cross>crossing|across|leaving|departing|passing|over|through|where)|(?P<end>to|at))\b",
    _I,
)
# Words that name the course itself rather than another object.
_OWN = frozenset(
    "thence the a an said its and line course tangent bearing direction running new straight direct"
    " initial beginning starting back entering incoming true magnetic assumed grid last same on in"
    " with by at of from having still again continuing continue going proceeding turning".split()
)
_OBJECT_FIRST = frozenset(("a", "an", "the", "where"))
_RECORD_LABEL = re.compile(
    r"\b(?:formerly|previously|called|deed|(?:of\s+)?record(?:ed)?(?:\s+as)?)\s*$", _I
)
_NOW_LABEL = re.compile(
    r"\b(?:now|actually|presently|corrected(?:\s+to)?|by\s+(?:recent\s+)?survey)\s+(?:due\s*)?$", _I
)
_MEASURED_LABEL = re.compile(r"\s*,?\s*(?:as\s+)?(?:measured|surveyed|actual)\b", _I)
# Wording whose "to" does not end the course.
_NAMED = r"(?:(?!to\b)[\w.'&]+\s+)"
_LEAD_NOISE = (
    (re.compile(r"\bparallel to\b", _I), "parallel with"),
    (
        re.compile(
            r"\b(?:common|adjacent|belonging|leading|corner|conveyed|granted|deeded|devised|assigned"
            r"|allotted|sold|leased|transferred|quitclaimed|patented|dedicated|deed)"
            rf"\s+(?:(?:by|from)\s+{_NAMED}{{1,10}})?to\b",
            _I,
        ),
        "of",
    ),
    (re.compile(rf"\b(road|street|highway|turnpike)\s+from\s+{_NAMED}{{1,4}}to\b", _I), r"\1 of"),
    (re.compile(r"\b(?:measured )?at right angles from\b", _I), "from"),
    (re.compile(r"\bfrom and parallel\b", _I), "distant from and parallel"),
)
_COURSE_OPENS = re.compile(r"\bthence\b|^\s*th\.?(?=\s)", _I)
_LIST_MARK = re.compile(
    r"\s*(?:[-*;:,)\u2013\u2022]|[(\[]?(?:\d{1,3}|[A-Za-z]|[ivx]{1,4})[.)\]]"
    r"|(?:(?:course|line|call)\s+)?(?:no\.?|number|#)\s?\d{1,3}\b|(?:course\s+|line\s+|call\s+|L)\d{1,3}\b"
    r"|\d{1,2}(?:st|nd|rd|th)\b"
    r"|(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|then)\b"
    r"|the following courses?\b(?: and distances?\b)?)",
    _I,
)

# --- The way a course is said to run ---------------------------------------------------
_WAY = rf"({_POINT})(?:erly|wardly|wards?)?(?![A-Za-z])(?!{_NAMES[3:-1]})"
_HEADINGS = (
    re.compile(rf"^\s*(?:in an? )?{_WAY}", _I),
    re.compile(rf"\b(?:in an?|running|proceeding|going|continuing) {_WAY}", _I),
    re.compile(
        rf"(?<![A-Za-z])({_POINT})(?:erly|wardly|wards?)(?: direction)?[\s,]*"
        r"(?:(?:on|with|at|an?|the|bearing|course|of)\s+){0,4}$",
        _I,
    ),
)
_THEN_RUNS = re.compile(rf"\s*,?\s*(?:and )?running {_WAY}", _I)

# --- Wording after the bearing --------------------------------------------------------
_NOT_THE_COURSE = re.compile(r"\s*,?\s*(?:of\s+(?!\d|and\b|record\b)|(?:in\s+)?reversed?\b)", _I)
_TIED_LENGTH = re.compile(
    rf"[\s,]*(?:(?:a|the)\s+)?(?:distance\s+of\s+)?{LENGTH_NUMBER}\s*{LENGTH_UNIT}\.?\s*,?\s*"
    r"(?:distant\s+)?(?:from|of|off)\b(?!\s+and\s+parallel)",
    _I,
)
# "along the road and NE with a wall": a second leg before the course's length.
_SECOND_LEG = re.compile(
    rf"(?:[,;]|\band\b|&)\s*(?:and\s+|then\s+)?(?:due\s+)?{_COMPASS}\s+"
    r"(?:(?:along|with|by)\b|\d+(?:\.\d+)?\s*(?:\u00b0|'|feet|foot|ft|rods?|poles?|chains?))",
    _I,
)
_ANGLE_PART = (
    r"(?:[\d.,/'\"\u00b0\u2032\u2033\u02b9\u02ba\s-]|(?<![A-Za-z])(?:degrees?|deg|minutes?|mins?|seconds?"
    r"|secs?|inch(?:es)?|and|half|quarter|[odms])(?![A-Za-z])|(?<=\d)[odms](?![A-Za-z])){0,30}"
)
# E or W that ends a bearing, not one that starts a name or a place ("W of the barn").
_ENDS_BEARING = (
    r"(?<![A-Za-z])(?:E|W|east|west)(?:erly)?(?![A-Za-z])(?!/)\.?\s*"
    r"(?:$|[,;)]|\d|(?:along|to|with|by|a|for|and|the)\b)"
)
_STILL_A_BEARING = re.compile(rf"{_ANGLE_PART}\(?{_ENDS_BEARING}", _I)
_NUMBER_WORD = (
    r"(?:one|two|three|five|ten|fifteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|half|quarter"
    r"|little|slightly|few)\b"
)
_QUALIFIES_DUE = re.compile(
    r"\s*,?\s*(?:(?:and|by|to|at|with|on|in|for|over|through|now|then|an?|the|course|direction|of)\s+){0,5}"
    rf"(?:{_COMPASS}(?!{_NAMES[3:-1]})(?!\.?\s+(?-i:[A-Z][a-z]))|{_NUMBER_WORD}"
    r"|\d[\d.\s-]*(?:\u00b0|degrees?\b|deg\b|o\b|(?:E|W|east|west)\b))",
    _I,
)
_ANGLE_WORD = re.compile(r"\b(?:degrees?|deg|half\s+(?:east|west)|points?\s+(?:east|west))\b", _I)
_ZERO_ANGLE = re.compile(
    r"\s*,?\s*\(?0{1,2}\s*\u00b0(?:\s*0{1,2}\s*['\u2032])?(?:\s*0{1,2}\s*[\"\u2033])?\)?(?=[\s,])"
)
_DUE_LENGTH = re.compile(
    r"\s*[,;]?\s*(?:(?:running|and continuing|measuring|extending|total|of|approximately|approx\.?|about"
    rf"|more or less)\s*,?\s*){{0,2}}(?P<number>{LENGTH_NUMBER})\s*"
    rf"(?:(?P<mark>'(?!')|\u2032(?!\u2032))|{LENGTH_UNIT})\.?",
    _I,
)
_NUMBER_FIRST = re.compile(
    r"\s*[,;]?\s*(?:(?:running|and continuing|measuring|extending|total|of|approximately|approx\.?|about"
    r"|more or less)\s*,?\s*){0,2}[.]?\d",
    _I,
)
_GOES_ON = re.compile(
    r"\s*[,;]?\s*(?:(?:and|line|course|direction|running|still|again|continuing|for|a|the|said|being)"
    r"\s*,?\s*){0,4}(?:along|with|by|on|through|over|across|crossing|passing|following|parallel|at|to"
    r"|in|from|up|down|upon|leaving|departing|between|within|under|near|bounded|bounding|binding"
    r"|adjoining|(?:total )?distance|line\s+of)\b",
    _I,
)
_OWN_LINE = re.compile(r"^\s*,?\s*(?:line|course|direction)\b", _I)
_BRACKETED = re.compile(r"\([^()]*\)")

# --- Curves ---------------------------------------------------------------------------
_START_PLACE = (
    r"at\s+(?:(?:the|said|its)\s+)?(?:p\.?\s?c\b\.?|pt\.?\s+of\s+curv\w*|point\s+of\s+(?:curv\w*"
    r"|beginning)|beginning|start)(?:\s+of\s+(?:the|said)\s+curve)?"
)
_AT_START = re.compile(rf"\s*,?\s*{_START_PLACE}", _I)
_START_LABEL = re.compile(
    r"\b(?:initial|beginning|starting|back|entering|incoming)\s+(?:tangent|bearing)\b"
    rf"|\btangent\b.*\b{_START_PLACE}",
    _I,
)
_TANGENT_LABEL = re.compile(r"\btan(?:gent)?\b|\bT\.\s?B\.", _I)
_END_LABEL = re.compile(
    r"\b(?:end(?:ing|s)?|final|forward|ahead|outgoing|exit|terminal|concluding|leaving|departing"
    r"|reverse|out|next|following\s+(?:course|call|line))\b",
    _I,
)
_AT_END = re.compile(
    r"\s*[,(]?\s*(?:at\s+(?:(?:the|its|said)\s+)?(?:end|terminus|p\.?\s?t\b|point\s+of\s+tangency)"
    r"|(?:(?:on|upon|when)\s+)?(?:leaving|departing|exiting)\b|ahead\b|out\b|the\s+forward\s+tangent)",
    _I,
)
_WITH_LENGTH = re.compile(
    r"\s*,?\s*(?:(?:for|an?|the|of|being|approximately|distance|length)\s+){0,5}"
    rf"{LENGTH_NUMBER}\s*{LENGTH_UNIT}",
    _I,
)
_ENDPOINT = re.compile(
    r"(?<!tangent )\b(?:to\s+(?!(?:the\s+)?(?:left|right)\b)|until|ending|terminating|meeting|passing)\b",
    _I,
)
_TANGENT_TO = re.compile(
    r"(?<!not )(?<!non-)(?<!non )\btangent\s+to\s+(?:(?:an?|the|said)\s+)?(?:(?:last|preceding|previous)\s+)?"
    r"(?:line|course|bearing)\b[^,;]*$",
    _I,
)
_OF_ITS_CURVE = re.compile(r"\b(?:of|to)\s+(?:the|said|such|which)(?:\s+curve)?\b", _I)
_THIS_CURVE = re.compile(
    r"^.*\b(?:curve\s+to\s+the\s+(?:left|right)|along\s+(?:the\s+arc\s+of\s+)?(?:an?|the|said)"
    r"\s+(?:curve|arc))\b",
    _I,
)
_CURVE_ELEMENT = re.compile(r"\b(?:radius|arc|chord|delta|central\s+angle)\b", _I)


def _block_unaccounted_bearing(
    call: DeedCall, reading: str, curve_info: dict[str, float | str | None]
) -> DeedCall:
    """Return ``call``, without its bearing when the wording does not account for it.

    ``reading`` and ``curve_info`` are what the course was read from. Only the azimuth,
    the quadrant bearing and the notes can change, and a bearing is only ever removed.
    A failure inside the check blocks the course; it never drops it.
    """
    is_curve = _describes_curve(curve_info)
    if call.bearing_azimuth_deg_from_north is None and (not is_curve or _already_blocked(call)):
        return call
    try:
        reason = _unaccounted(call, reading, curve_info, is_curve=is_curve)
    except Exception:  # an error here must not turn into a skipped course
        reason = call.direction_text
    if reason is None:
        return call
    note = f"{UNACCOUNTED_BEARING_NOTE_PREFIX}{reason!r} in {_quoted(reading, reason)!r}"
    # Verbatim notes stay last: a later fixed note is split from them as it was before.
    notes = split_notes(call.notes)
    at = next((i for i, n in enumerate(notes) if n.startswith(VERBATIM_NOTE_PREFIXES)), len(notes))
    return call.model_copy(
        update={
            "bearing_azimuth_deg_from_north": None,
            "bearing_quadrant": None,
            "notes": "; ".join((*notes[:at], note, *notes[at:])),
        }
    )


def _quoted(reading: str, reason: str) -> str:
    """At most 80 characters of the course, around the bearing in question."""
    wording = " ".join(_source_excerpt(reading).split())
    if len(wording) <= 80:
        return wording
    end = wording.find(reason) + len(reason)
    start = max(0, min(end + 20, len(wording)) - 74) if end > 74 else 0
    return f"{'...' if start else ''}{wording[start : start + 74]}..."


def _already_blocked(call: DeedCall) -> bool:
    return any(
        note == AMBIGUOUS_DECIMAL_DEGREES_NOTE
        or note.startswith(
            (UNREAD_TANGENT_BEARING_NOTE_PREFIX, NEIGHBOUR_BEARING_NOT_TANGENT_NOTE_PREFIX)
        )
        for note in split_notes(call.notes)
    )


def _unaccounted(
    call: DeedCall, reading: str, curve_info: dict[str, float | str | None], *, is_curve: bool
) -> str | None:
    """Return the bearing that is not accounted for, as written, or None."""
    if is_curve:
        # Chord and radial clauses stay in: a bearing next to one is not always its own.
        text = _normalize_bearing_segments([_boundary_course_text(reading)])[0]
    else:
        text = _prepare_course_text(reading, curve_info).normalized
    text = " ".join(_CONCAVITY_CLAUSE.sub(" ", text).split())
    spans = _evidence_spans(text)
    if is_curve:
        return _curve_problem(call, text, spans)
    azimuth = call.bearing_azimuth_deg_from_north
    if azimuth is None or _states_course(text, spans, azimuth, call.distance_ft):
        return None
    return call.direction_text


def _evidence_spans(text: str) -> list[_Span]:
    """Every bearing in ``text``, readable or not, in order and without overlaps."""
    spans = [_Span(a, b, _azimuth_at(text[a:b])) for a, b in _course_bearing_spans(text)]
    readable = list(spans)
    for match in _BEARING_LIKE.finditer(text):
        if any(s.start < match.end() and match.start() < s.end for s in readable):
            continue
        # "South 400 East", "North 1/2 East boundary" and "South 20' West side" name places.
        marked = re.search(r"[\u00b0:-]|deg", match.group(), _I) is not None
        over = len(match.group(1)) > 2 or int(match.group(1)) > 90
        if match.group(2) or (over and not marked):
            continue
        if re.match(r"\s+(?:side|line|half|boundary|part|corner)\b", text[match.end() :][:12], _I):
            continue
        labels = (_IDENTIFIER_BEFORE, _DASHED_LABEL_BEFORE)
        if any(_ends_with(label, text, match.start()) for label in labels) and not _ends_with(
            _NOW, text, match.start()
        ):
            continue  # "Lot N 12-3 E" names a lot
        spans.append(_Span(*match.span(), None))
    return sorted(spans)


def _azimuth_at(written: str) -> float | None:
    return _azimuth_of(extract_direction(written.replace("\u017f", "s")))


def _same(first: float | None, second: float | None) -> bool:
    return first is not None and second is not None and _apart(first, second) <= _SAME


def _apart(first: float, second: float) -> float:
    return abs((first - second + 180.0) % 360.0 - 180.0)


def _lead(before: str) -> str:
    """The wording between the opening of the course and its bearing."""
    opened = [match.end() for match in _COURSE_OPENS.finditer(before)]
    before = before[opened[-1] :] if opened else before
    for pattern, plain in _LEAD_NOISE:
        before = pattern.sub(plain, before)
    return before


def _tail(before: str) -> str:
    return before[-_TAIL:].rstrip() + " "


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z]+|\d+|[^\sa-z\d]", text.lower())


def _belongs_to_other(before: str, *, tangent: bool) -> bool:
    """Return True when "... bears" before the bearing speaks of another object.

    "along the line of Smith bearing N 45 E" gives the course's own bearing, since the
    course runs along it; "crossing a road bearing N 45 E" does not. A curve's tangent
    is neither.
    """
    verb = _VERB.search(before)
    if verb is None:
        return False
    subject = before[: verb.start()].rstrip()
    clause = _A_LENGTH.sub(" ", re.split(r"[,;:]", subject)[-1]).strip()
    if tangent:
        if _TANGENT_TO.search(clause):
            return False
        clause = _THIS_CURVE.sub("", clause)
        clause = _OF_ITS_CURVE.sub(" ", re.sub(_START_PLACE, " ", clause, flags=_I))
        about_tangent = _TANGENT_LABEL.search(f"{clause} {verb.group()}") is not None
        relative = {"which", "that", "whose", "where"} if about_tangent else set()
        words = (
            set(_words(clause))
            - _OWN
            - relative
            - {"direction", "t", "b", "brg", "tan", "curve", "."}
        )
        return bool(words) and not re.match(r"from\b", clause, _I)
    words_in = _words(clause)
    if all(word in _OWN or re.fullmatch(_COMPASS, word, _I) for word in words_in):
        return False
    region = subject if _RELATIVE.search(clause) else clause
    governing = list(_GOVERNS.finditer(region))
    if not governing:
        return words_in[0] in _OBJECT_FIRST
    if governing[-1].group("cross"):
        return True
    return bool(governing[-1].group("end")) and not verb.group("run")


def _given_to_other(before: str, *, tangent: bool = False) -> bool:
    """Return True when the wording before a bearing says it is not the course's own."""
    for tail in {_tail(_BRACKETED.sub(" ", before)), _tail(re.sub(r"[()]", " ", before))}:
        tail = " ".join(tail.split()) + " "
        if _QUALIFIED.search(tail):
            return True
        if tangent and _TANGENT_TO.search(tail):
            continue
        if _belongs_to_other(tail, tangent=tangent):
            return True
        if _MEASURED.search(tail) or _TO_A_BEARING.search(tail):
            return True
    return False


def _runs_another_way(before: str, after: str, azimuth: float) -> bool:
    """Return True when the course is said to run away from ``azimuth``."""
    found = [m for pattern in _HEADINGS for m in pattern.finditer(before[-2 * _TAIL :])]
    then = _THEN_RUNS.match(after)
    for match in [*found, then] if then else found:
        word = re.sub(r"[\s-]", "", match.group(1)).lower().replace("\u017f", "s")
        if normalize_cardinal_word(word) and _apart(_HEADING_AZIMUTH[word], azimuth) > 89.99:
            return True
    return False


_HEADING_AZIMUTH = {
    word: 45.0 * i
    for i, word in enumerate(
        ("north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest")
    )
}


def _attributed(text: str, span: _Span) -> bool:
    """Return True when a bearing beside the course's own is said to be another's."""
    before = _tail(_lead(text[: span.start]))
    if _RECORD_LABEL.search(before) or _is_tie_or_adjoiner(text, span.start):
        return True
    verb = _VERB.search(before)
    clause = re.split(r"[,;:]", before[: verb.start()])[-1] if verb else ""
    return any(word not in _OWN for word in _words(clause))


def _states_course(
    text: str, spans: list[_Span], azimuth: float, distance_ft: float | None
) -> bool:
    """Return True when ``azimuth`` may stand as the straight course's own bearing."""
    own = next((i for i, span in enumerate(spans) if _same(span.azimuth, azimuth)), None)
    if own is None:
        return False
    start, end, _ = spans[own]
    is_due = text[start : start + 3].lower() == "due"
    before, after = _lead(text[:start]), text[end:]
    others = [span for span in spans if not _same(span.azimuth, azimuth)]
    length_first = _LENGTH_TOKEN.search(before) is not None
    length = None if length_first else _LENGTH_TOKEN.search(after)
    limit = end + length.start() if length else len(text)
    if length_first:  # the course ends at the next clause
        limit = min(limit, *(text.find(mark, end + 2) % (len(text) + 1) for mark in ",;"), limit)
        limit = max(limit, others[0].end if others and text[end : others[0].start] == ", " else 0)
    for span in others:
        labelled_now = _NOW_LABEL.search(_tail(text[: span.start]))
        if labelled_now or _MEASURED_LABEL.match(text, span.end):
            return False
        # Another bearing before the length leaves open which of them the length runs on.
        if span.start < limit and not _attributed(text, span):
            return False
    if _SECOND_LEG.search(text[end:limit]) or _NOT_THE_COURSE.match(after):
        return False
    if _given_to_other(before) or _runs_another_way(before, after, azimuth):
        return False
    ended = length_first and re.search(r"\b(?:to|at|where)\b", before, _I)
    if ended and re.match(r"\s*(?:from|of)\b", after, _I):
        return False
    if _strip_marks(before) and _TIED_LENGTH.match(after) and not _only_running(before):
        return False
    if not is_due:
        return True
    return _due_is_led(before) and _due_goes_on(after, distance_ft, length_first=length_first)


def _strip_marks(before: str) -> str:
    """``before`` without the course number, bullet or list wording that opens it."""
    before = _BRACKETED.sub(lambda m: m.group() if len(m.group()) < 6 else " ", before)
    for _ in range(4):
        mark = _LIST_MARK.match(before)
        if mark is None:
            break
        before = before[mark.end() :]
    return before.strip()


_RUNNING = _OWN | frozenset(
    "along radially run runs go goes proceed proceeds continues extend extends extending following"
    " bears azimuth heading radial left right as surveyed to , .".split()
) - {"to", "of", "at"}
_LABELS = frozenset(("bearing", "course", "direction", "azimuth", "heading"))
_LEADS_ON = frozenset(
    "along with by on in up down across adjoining following from leaving departing crossing bounded"
    " between within follow bounding binding passing over through parallel beginning commencing upon".split()
)


def _only_running(before: str) -> bool:
    """Return True when nothing but words of motion or labels stand before a bearing."""
    words = _words(_strip_marks(before))
    for i, word in enumerate(words):
        if word == "of":
            if i == 0 or words[i - 1] not in _LABELS:
                return False
        elif word not in _RUNNING and not re.fullmatch(_COMPASS, word, _I):
            return False
    return True


def _due_is_led(before: str) -> bool:
    """Return True when a due direction stands where a deed states a course's own."""
    before = _strip_marks(before)
    if _only_running(before):
        return True
    length = _LENGTH_TOKEN.search(before)
    if length:
        opening = [
            w for w in _words(before[: length.start()]) if w not in ("for", "distance", "of")
        ]
        rest = before[length.end() :]
        if all(word in _RUNNING for word in opening) and _only_running(rest):
            return True
        if re.search(r"\bto\b", rest, _I):
            return False  # the course's length and end came first
    clauses = re.split(r"[,:;]", before)
    if len(clauses) > 1 and _only_running(clauses[-1]):
        return True
    before = re.sub(r"^to and (?=along|with)", "", before, flags=_I)
    if re.search(r"\b(?:to|(?:angles?|perpendicular|normal)\s+(?:to|with|from))\b", before, _I):
        return False
    for word in _words(before):
        if word in _LEADS_ON:
            return True
        if word not in _RUNNING and not re.fullmatch(_COMPASS, word, _I):
            return False
    return False


def _due_goes_on(after: str, distance_ft: float | None, *, length_first: bool) -> bool:
    """Return True when a due direction is complete and the course goes on after it.

    A number directly after the direction must be a length. A foot mark may be a minute
    mark, so that length must also be the one the course was given: in "N 45'; E 100
    feet" it is not, and the number belongs to a bearing.
    """
    after = " ".join(_BRACKETED.sub(" ", after[:_NEXT]).split())
    after = _ZERO_ANGLE.sub("", f" {after} ", count=1)
    after = _OWN_LINE.sub("", after, count=1)
    if _QUALIFIES_DUE.match(after):
        return False
    length = _LENGTH_TOKEN.search(after)
    if _ANGLE_WORD.search(after[: length.start() if length else len(after)]):
        return False
    if _NUMBER_FIRST.match(after):
        stated = _DUE_LENGTH.match(after)
        if stated is None or _STILL_A_BEARING.match(after, stated.end()):
            return False
        if stated.group("mark") is None:
            return True
        whole = re.match(r"\d*", stated.group("number").replace(",", ""))
        digits = whole.group() if whole else ""
        if distance_ft is None or not 0 < len(digits) < 10:
            return False
        return int(digits) <= distance_ft < int(digits) + 1
    if length_first and re.match(r"\s*(?:$|[;,.]|and\b)", after):
        return True
    return _GOES_ON.match(after) is not None


def _curve_problem(call: DeedCall, text: str, spans: list[_Span]) -> str | None:
    """Return the bearing in a curve's text that is not accounted for, if any."""
    azimuth = call.bearing_azimuth_deg_from_north
    placed = [_azimuth_of(b) for b in (call.chord_bearing, call.radial_bearing) if b]
    chord_unread = any(
        note.startswith(UNREAD_CHORD_BEARING_NOTE_PREFIX) for note in split_notes(call.notes)
    )
    neighbours = [(pair.start, pair.end) for pair in _bearing_pairs(text) if not pair.boundary]
    stated = False
    unstated = None
    ends = [0, *(span.end for span in spans)]
    for previous, span in zip(ends, spans, strict=False):
        written = text[span.start : span.end]
        if chord_unread and span.azimuth is None:
            continue  # blocks already
        if any(low <= span.start < high for low, high in neighbours) or (
            span.azimuth is None and _is_tie_or_adjoiner(text, span.start)
        ):
            continue
        clause = re.split(r"[,;(]", text[: span.start])[-1]
        if _same(span.azimuth, azimuth):
            if _states_tangent(text, span, previous):
                stated = True
            else:
                unstated = unstated or written
        elif any(_same(span.azimuth, value) for value in placed):
            if azimuth is not None and _START_LABEL.search(clause):
                return written  # two starting tangents that differ
        elif not (_TANGENT_LABEL.search(clause) and _END_LABEL.search(clause)):
            return written
    if stated or azimuth is None:
        return None
    return unstated or call.direction_text


def _states_tangent(text: str, span: _Span, previous: int) -> bool:
    """Return True for a bearing that may stand as this curve's own starting tangent.

    ``previous`` is where the bearing before it ends.
    """
    before, after = _lead(text[: span.start]), text[span.end :]
    if text[span.start : span.start + 3].lower() == "due" and (
        _QUALIFIES_DUE.match(after)
        or (_NUMBER_FIRST.match(after) and not _due_goes_on(after, None, length_first=False))
    ):
        return False
    if _given_to_other(_lead(text[previous : span.start]), tangent=True) or _AT_END.match(after):
        return False
    if re.match(r"\s*(?:of|from)\b", after, _I):
        return False
    curve = CURVE_KEYWORD_PATTERN.search(before)
    if curve is None or not _LENGTH_TOKEN.search(before):
        return True
    # After the curve's elements, only a labelled tangent is its start.
    clause = re.split(r"[,;(]", before)[-1]
    starts = _START_LABEL.search(clause) or _AT_START.match(after)
    if starts:
        return True
    if not _TANGENT_LABEL.search(clause) or _END_LABEL.search(clause) or _WITH_LENGTH.match(after):
        return False
    # Once the curve's end has been named, "the tangent" may be the end's, unless the
    # curve's own elements are still being listed.
    return _ENDPOINT.search(before) is None or _CURVE_ELEMENT.search(after) is not None
