"""Course clause parsing: verbatim along/to fields, qualifiers, and passing calls."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from re import Match
from typing import NamedTuple

from .lengths import (
    _DIRECTION_WORD,
    _FOOT_MARK_LENGTH,
    _UNSIGNED_DEGREES_BEFORE,
    _length_role,
    _length_runs,
    _LengthRun,
    _select_course_length,
    _tie_clause_start,
    read_course_length,
)
from .normalizer import VERBATIM_BEARING as VERBATIM_BEARING
from .normalizer import _join_decimal_wraps
from .source_text import _SourceText, _sub, _verbatim_wording
from .text_boundaries import (
    _before_clause_delimiter,
    _remove_spans,
    _trim_clause_tail,
    _unmatched_close,
    bracket_groups,
)
from .units import LENGTH_NUMBER, UNIT_TOKEN, parse_number

# Relationship phrases whose "to"/"with" relates the course to an adjoiner or another
# course. They qualify the course; they are not its destination.
_QUALIFIER_PHRASE = re.compile(
    r"\b(?:(?:parallel|perpendicular|tangent|radial|adjacent|next|contiguous)\s+(?:to|with)"
    r"|at\s+(?:a\s+)?right\s+angles?\s+to)\b",
    re.IGNORECASE,
)


# The separator before the next course ("to a pin and thence ...", "to a pin, and
# running thence ..."): a trailing conjunction, never wording inside the destination.
_TRAILING_SEPARATOR = re.compile(
    r"(?:[\s,]+(?:and|&)(?:\s+(?:running|proceeding|continuing|extend(?:s|ing)))?)+[\s,]*$",
    re.IGNORECASE,
)


# Adjoiner wording that introduces what the course runs along: "along Main Street",
# "by and with the line of Lot 6", "with the line of ...", "binding on Main Street",
# "bounding on ...", "adjoining lands of ...", "following the creek". "by"/"with" only
# before a line or lands ("by the line of Smith", "by land now or formerly of Smith");
# other senses ("by deed", "with a radius of") are not adjoiners.
_LINE_OR_LANDS = r"(?=\s+(?:(?:the|said)\s+)?(?:lines?|lands?)\s+(?:of|now\s+or\s+formerly|n/f)\b)"
# What "along with" conveys when it is the conveyancing phrase (like "together with"):
# "all (the) improvements", "the hereditaments", "appurtenances", "all rights", "the
# right to ...", "the privilege", "all and singular", "the buildings". A right of way
# is a line a course runs along ("along with the right of way of Route 70").
_CONVEYANCING_OBJECT = (
    r"(?:(?:all|any)\s+and\s+(?:all|singular)\b"
    r"|(?:(?:all|any)\s+(?:of\s+)?(?:the\s+)?|(?:the|its|their|said)\s+)?"
    r"(?:improvements?|hereditaments?|appurtenances?|buildings?|tenements?|fixtures?"
    r"|privileges?|rights?(?![\s-]+of[\s-]+way)|benefits?)\b(?![\s-]+lines?\b))"
)
# "along with all improvements", "along with the right to use ...": the conveyancing
# phrase. Before anything else inside a course ("THENCE along with the Northerly side
# of Main Street ...", "... 100 feet along with said road to a pin") it is adjoiner
# wording: the course runs along that line.
CONVEYANCING_ALONG_WITH = rf"along\s+with\s+(?={_CONVEYANCING_OBJECT})"
# "along with" opening wording after the closing course ("...; along with a shared
# driveway"): conveyancing unless it names a line or lands ("along with the line of
# Smith"), which is adjoiner wording that fails closed.
CLOSING_ALONG_WITH = rf"along\s+with\b(?!{_LINE_OR_LANDS})"
_ADJOINER_LEAD = re.compile(
    rf"\b(?:binding\s+(?:on|upon|along|with)|bounding\s+(?:on|upon|along)"
    rf"|along\s+with(?!\s+(?:{_CONVEYANCING_OBJECT}))|along(?!\s+with\b)"
    rf"|by\s+and\s+with|by{_LINE_OR_LANDS}|with{_LINE_OR_LANDS}|adjoining"
    r"|(?<!the\s)following(?=\s+(?:the|said|an?|lands?|lines?)\s))\b",
    re.IGNORECASE,
)
# "to" related to the word before it ("conveyed to Smith", "belonging to", "opposite
# to", "subject to"): never the destination "to".
_RELATED_TO_BEFORE = re.compile(
    r"\b(?:conveyed|granted|deeded|sold|transferred|devised|leased|belonging|belongs"
    r"|belonged|opposite|adjacent|adjoining|close|near|nearest|common|corner|similar|equal"
    r"|according|prior|subject|due|thereto)\s+$",
    re.IGNORECASE,
)
# Wording after the destination that ends the course clause: a later course, the area,
# or a deed clause ("containing 0.23 acres", "subject to", "being the same ...").
_COURSE_CLAUSE_END = re.compile(
    r"\b(?:thence"
    r"|containing\b(?=[^;]*?\b(?:acres?|square|sq\b|perches|hectares?)\b)"
    r"|(?:under\s+and\s+)?subject\s+to|being\s+(?:the\s+same|a\s+part|part|a\s+portion|known)"
    rf"|together\s+with|{CONVEYANCING_ALONG_WITH}|(?:saving\s+and\s+)?excepting|reserving)\b",
    re.IGNORECASE,
)
# The fragment's own leading "thence" ("THENCE N 45 E", "and running thence along ...").
_LEADING_THENCE = re.compile(
    r"\W*(?:(?:and|then|running|continuing|proceeding)\s+)*thence\b", re.IGNORECASE
)
# A passing call ("passing a pipe at 50 feet"): a point passed on the line, ending at a
# comma, a semicolon, adjoiner wording, the destination or the rest of the course
# ("in all", "and continuing", "a total distance of").
_PASSING = re.compile(r"\bpassing\b", re.IGNORECASE)
# A ';'-separated piece that is only a passing call ("; passing a pipe at 30 feet").
PASSING_PIECE = re.compile(r"\s*(?:and\s+)?passing\b", re.IGNORECASE)
# A ';'-separated piece opening with course wording: an adjoiner ("along ...") or a
# qualifier ("parallel to ..."). A witness or tie ("; a hickory bears ...") is not.
_COURSE_WORDING_PIECE = re.compile(r"\s*(?:and\s+)?(?:running\s+)?(?=\w)", re.IGNORECASE)
_PASSING_END = re.compile(
    r"[,;]|\b(?:in\s+all|and\s+continuing|(?:a\s+)?total\s+distance)\b", re.IGNORECASE
)
# Wording of the course's own length when it follows the destination ("to a 5/8\"
# rebar a distance of 100 feet", "to a pipe 100 feet, more or less").
_LENGTH_LEAD_BEFORE = re.compile(
    r"[\s,]*(?:\b(?:for\s+)?(?:(?:a|the)\s+)?(?:total\s+)?distance\s+of|\bfor)?\s*$",
    re.IGNORECASE,
)
# "and continuing said course": the course continued, not what it runs along.
_CONTINUING_COURSE = re.compile(
    r"[\s,]*\band\s+continuing\s+(?:on\s+)?(?:said|the\s+same|same|this)\s+course\b",
    re.IGNORECASE,
)
_LENGTH_TAIL_AFTER = re.compile(r"\s*,?\s*more\s+or\s+less\b", re.IGNORECASE)
_COMMA_GAP = re.compile(r"[\s,]*")


def course_length_phrase_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Widen the course length ``text[start:end]`` to its wording.

    The wording is the length with a leading "a distance of" / "for" and a trailing
    "more or less"; nothing else (a monument size before it stays).
    """
    lead = _LENGTH_LEAD_BEFORE.search(text, 0, start)
    tail = _LENGTH_TAIL_AFTER.match(text, end)
    return (lead.start() if lead else start, tail.end() if tail else end)


# Punctuation left before the clause end ("to a pin, thence", "beginning -- BEING").
_CLAUSE_TRAILER = re.compile(r"[\s,;\u2013\u2014-]+$")


# "Oak Road, curving to the left with a radius of 275 feet, an arc distance of 67.62
# feet": the curve's own figures after the line it follows, to the end of the wording.
_CURVE_FIGURES_TAIL = re.compile(
    rf"(?<=\w)[\s,]++curving\s+to\s+the\s+(?:left|right)[\s,]+(?:with|having)\s+a\s+radius\s+of"
    rf"\s+{LENGTH_NUMBER}\s*{UNIT_TOKEN}\b\.?[\s,]+(?:and\s+)?an\s+arc\s+(?:distance|length)\s+of"
    rf"\s+{LENGTH_NUMBER}\s*{UNIT_TOKEN}\b[\s,;.]*$",
    re.IGNORECASE,
)


class CourseClause(NamedTuple):
    """Verbatim along/to wording of one course, read from its clause spans."""

    along: str
    to: str
    passing: tuple[str, ...] = ()  # passing calls, verbatim
    course_end: int = 0  # end of the course part (the destination "to", or the clause end)
    clause_end: int = 0  # end of this course's clause (before a later "thence")
    # ';'-separated course wording (adjoiner or qualifier) after the destination:
    # it belongs to no field, so the course fails closed on it.
    unattached: tuple[str, ...] = ()

    def along_without_curve_figures(self, curve_info: Mapping[str, float | str | None]) -> str:
        """Return ``along`` without the curve's own side, radius and arc at its end.

        Only when all three were read into their own fields (``curve_info``), and only
        that exact wording: with any other figure or wording there, or when the line
        run along is itself "a curve ...", ``along`` stays whole.
        """
        if not all(curve_info.get(key) for key in ("direction", "radius_ft", "arc_length_ft")):
            return self.along
        return _sub(_CURVE_FIGURES_TAIL, "", self.along)


def _course_length_span(text: str) -> tuple[int, int] | None:
    """Span of the length ``read_course_length`` reads as the course length, if one."""
    reading = read_course_length(text)
    if reading.ambiguous or reading.value <= 0:
        return None
    runs = _length_runs(text)
    if runs is None:
        return None
    if _select_course_length(text, runs) is None:
        # Foot-mark lengths are read only when no unit-word length is the course length.
        tie_from = _tie_clause_start(text)
        runs = []
        for mark in _FOOT_MARK_LENGTH.finditer(text):
            if _UNSIGNED_DEGREES_BEFORE.search(text, 0, mark.start()):
                continue
            if mark.group(2) is not None and parse_number(mark.group(2)) >= 12:
                continue
            role = _length_role(text, mark.start(), mark.end(), first=not runs, tie_from=tie_from)
            runs.append(_LengthRun(mark.start(), mark.end(), (), role))
    totals = [run for run in runs if run.role == "total"]
    candidates = totals or [run for run in runs if run.role in ("course", "partial")]
    return (candidates[0].start, candidates[0].end) if candidates else None


def _is_destination_to(text: str, match: Match[str], qualifiers: list[tuple[int, int]]) -> bool:
    after = text[match.end() :].lstrip()
    if re.match(r"the\s+(?:left|right)(?!\s+of)\b", after, re.IGNORECASE):
        return False  # "a curve to the left"
    if any(start <= match.start() < end for start, end in qualifiers):
        return False  # "parallel to", "at right angles to"
    return not _RELATED_TO_BEFORE.search(text, 0, match.start())


# "10 feet from and", "10 feet distant from and", "10 feet northerly of and" before a
# qualifier ("parallel to ..."): the offset belongs to the qualifier's wording.
_OFFSET_LEAD = (
    rf"{LENGTH_NUMBER}\s*{UNIT_TOKEN}\b\.?\s*(?:distant\s+)?"
    rf"(?:from|{_DIRECTION_WORD}\s+of)\s+and\s+"
)
_OFFSET_QUALIFIER_LEAD = re.compile(_OFFSET_LEAD + r"(?=" + _QUALIFIER_PHRASE.pattern + ")", re.I)
_OFFSET_LEAD_BEFORE = re.compile(_OFFSET_LEAD + "$", re.IGNORECASE)


def _opens_with_course_wording(piece: str) -> bool:
    """Return True when ``piece`` opens with adjoiner, qualifier or offset wording."""
    lead = _COURSE_WORDING_PIECE.match(piece)
    at = lead.end() if lead else 0
    return bool(
        _ADJOINER_LEAD.match(piece, at)
        or _QUALIFIER_PHRASE.match(piece, at)
        or _OFFSET_QUALIFIER_LEAD.match(piece, at)
    )


def extract_course_clause(
    call_text: str,
    drop_spans: Sequence[tuple[int, int]] = (),
    *,
    trim_course_length: bool = False,
) -> CourseClause:
    """Read along/to of one course from the spans of its clause.

    The spans are computed once: the course clause runs from the fragment's leading
    "thence" to a later "thence"; the destination starts at the FIRST destination
    "to" ("to" in a qualifier, a curve direction or a relation such as "conveyed to"
    is not one) and runs verbatim to the end of the course clause ("containing ...
    acres", "subject to", "being the same ..."). ``along`` comes only from the
    course part before the destination: the wording after adjoiner wording ("along",
    "by and with", "binding on" ...) or, without one, a qualifier phrase ("parallel
    to"). Passing calls are returned verbatim, never dropped. The course's own
    length is removed from ``to`` (a monument size is kept).

    ``drop_spans`` are spans of ``call_text`` kept in notes, never in along/to (the
    record scan's record calls, measured course lengths and alternative-length
    parentheticals); they are left out of ``along`` and ``to`` wherever they sit, so
    the result does not depend on word order. A ';'-separated passing call after the
    destination is this course's passing call; ';'-separated adjoiner or qualifier
    wording there is ``unattached`` (the caller fails the course closed).
    A passing call in brackets is the whole bracketed group and ends at its closing
    bracket; unbracketed, it never runs past an unmatched closing bracket.

    A course length stated after the destination ends it: adjoiner wording right
    after that length ("to a pin 100 feet, more or less, along the line of Jones")
    is ``along``, not destination wording. ``trim_course_length`` (a straight
    course) also leaves the course length's whole wording out of ``along``: the span
    ``read_course_length`` selects, with "a distance of" / "more or less".
    """
    lead = _LEADING_THENCE.match(call_text)
    start = lead.end() if lead else 0
    later = re.search(r"\bthence\b", call_text[start:], re.IGNORECASE)
    clause_end = start + later.start() if later else len(call_text)
    clause = call_text[:clause_end]

    qualifiers = [m.span() for m in _QUALIFIER_PHRASE.finditer(clause)]
    destination = next(
        (
            m
            for m in re.finditer(r"\bto\b", clause, re.IGNORECASE)
            if m.start() >= start and _is_destination_to(clause, m, qualifiers)
        ),
        None,
    )
    course_end = destination.start() if destination else clause_end
    course = clause[:course_end]

    # The course's own bearing and length are never part of a passing call.
    reading = clause
    for s, e in drop_spans:
        reading = reading[:s] + " " * (min(e, len(reading)) - s) + reading[e:]
    length_span = _course_length_span(reading)
    own_starts = [m.start() for m in VERBATIM_BEARING.finditer(course, start)]
    if length_span is not None and length_span[0] < course_end:
        own_starts.append(length_span[0])

    passing_spans: list[tuple[int, int]] = []
    passing_texts: list[str] = []
    groups = [(s + start, e + start) for s, e, _closed in bracket_groups(course[start:])]
    for match in _PASSING.finditer(course, start):
        if any(s <= match.start() < e for s, e in passing_spans):
            continue
        group = next((g for g in groups if g[0] <= match.start() < g[1]), None)
        if group is not None:
            closed = course[group[1] - 1] in ")]"
            inner = course[group[0] + 1 : group[1] - 1 if closed else group[1]]
            passing_spans.append(group)
            passing_texts.append(inner.strip(" ,;."))
            continue
        ends = [m.start() for m in (_PASSING_END.search(course, match.end()),) if m]
        ends += [m.start() for m in (_ADJOINER_LEAD.search(course, match.end()),) if m]
        close = _unmatched_close(course, match.end())
        ends += [close] if close is not None else []
        ends += [pos for pos in own_starts if pos >= match.end()]
        stop = min(ends, default=len(course))
        passing_spans.append((match.start(), stop))
        passing_texts.append(course[match.start() : stop].strip(" ,;."))
    passing = tuple(passing_texts)
    dropped = [(s, min(e, course_end)) for s, e in drop_spans if start <= s < course_end]
    if trim_course_length and length_span is not None and start <= length_span[0] < course_end:
        dropped.append(course_length_phrase_span(reading[:course_end], *length_span))

    along = ""
    # "parallel with the line of Smith": the "with" belongs to the qualifier phrase.
    lead_word = next(
        (
            m
            for m in _ADJOINER_LEAD.finditer(course, start)
            if not any(s <= m.start() < e for s, e in qualifiers)
        ),
        None,
    )
    if lead_word:
        # Qualifier wording (with its offset) stated before the adjoiner is kept too:
        # the course then reads from it through the adjoiner wording.
        begin = lead_word.end()
        earlier = next(
            (
                q
                for q in re.finditer(_QUALIFIER_PHRASE, course[: lead_word.start()])
                if q.start() >= start
                and not any(s <= q.start() < e for s, e in passing_spans + dropped)
            ),
            None,
        )
        if earlier is not None:
            offset = _OFFSET_LEAD_BEFORE.search(course[start : earlier.start()])
            begin = start + offset.start() if offset else earlier.start()
        removed = [span for span in passing_spans + dropped if span[0] >= begin]
        removed += [m.span() for m in _CONTINUING_COURSE.finditer(course, lead_word.end())]
        segment = _remove_spans(course, removed)
        segment = segment[begin:].strip()
        if destination is None:
            segment = _before_clause_delimiter(segment)
        along = _trim_clause_tail(segment.lstrip(" ,;."))
    else:
        along = _qualifier_wording(_remove_spans(course, passing_spans + dropped))

    to = ""
    unattached: tuple[str, ...] = ()
    if destination is not None:
        tail_start = destination.end()
        end = _COURSE_CLAUSE_END.search(clause, tail_start)
        tail_end = end.start() if end else clause_end
        tail_end = tail_start + len(_before_clause_delimiter(clause[tail_start:tail_end]))
        # Record calls, measured groups and alternative lengths after the destination
        # are kept in notes (``drop_spans``): never part of ``to``.
        cuts = [
            (max(s, tail_start) - tail_start, min(e, tail_end) - tail_start)
            for s, e in drop_spans
            if s < tail_end and e > tail_start
        ]
        span = length_span
        if span is not None and tail_start <= span[0] and span[1] <= tail_end:
            # Only the course's own length (with "a distance of" / "more or less").
            cut_start, cut_end = course_length_phrase_span(reading[:tail_end], *span)
            cuts.append((max(cut_start, tail_start) - tail_start, cut_end - tail_start))
        # A bracketed group after the destination that holds a passing call is the
        # course's passing call (the whole group wording), never part of ``to``.
        for g_start, g_end, closed in bracket_groups(clause[tail_start:tail_end]):
            if closed and _PASSING.search(clause, tail_start + g_start, tail_start + g_end):
                cuts.append((g_start, g_end))
                passing += (
                    clause[tail_start + g_start + 1 : tail_start + g_end - 1].strip(" ,;."),
                )
        to_end = tail_end
        if span is not None and tail_start <= span[0] and span[1] <= tail_end and not along:
            # "to a pin 100 feet more or less along the line of Jones": the course
            # length ends the destination; the adjoiner wording after it is along.
            length_end = _COMMA_GAP.match(reading, course_length_phrase_span(reading, *span)[1])
            adjoiner = _ADJOINER_LEAD.match(reading, length_end.end()) if length_end else None
            if adjoiner is not None:
                to_end = span[0]
                shift = adjoiner.end() - tail_start
                along_cuts = [(max(s - shift, 0), e - shift) for s, e in cuts if e > shift]
                wording = _remove_spans(clause[adjoiner.end() : tail_end], along_cuts)
                along = _sub(_TRAILING_SEPARATOR, "", _sub(_CLAUSE_TRAILER, "", wording.strip()))
                along = _trim_clause_tail(along.lstrip(" ,;."))
        to_cuts = [(s, min(e, to_end - tail_start)) for s, e in cuts if s < to_end - tail_start]
        tail = _remove_spans(clause[tail_start:to_end], to_cuts)
        to = _sub(_TRAILING_SEPARATOR, "", _sub(_CLAUSE_TRAILER, "", tail.strip()))
        # "to a pin; passing a monument at 30 feet": a ';'-separated passing call
        # after the destination belongs to this course; kept verbatim, never dropped.
        # Course wording there ("; along a line 10 feet from ...") cannot be
        # attached: it is returned so the course fails closed.
        # Wording in ``drop_spans`` there is blanked: it is already in notes.
        stop = end.start() if end else clause_end
        semicolons = [i + 1 for i in range(tail_end, stop) if reading[i] == ";"]
        piece_ends = [i - 1 for i in semicolons[1:]] + [stop] * bool(semicolons)
        for piece_start, piece_end in zip(semicolons, piece_ends, strict=True):
            piece = reading[piece_start:piece_end]
            kept = _before_clause_delimiter(piece)
            wording = clause[piece_start : piece_start + len(kept)].strip(" ,;.")
            if PASSING_PIECE.match(piece):
                passing += (wording,)
            elif _opens_with_course_wording(piece):
                unattached += (wording,)

    return CourseClause(along, to, passing, course_end, clause_end, unattached)


def extract_along_to_fields(call_text: str) -> tuple[str, str]:
    """Extract along and to fields from a call description.

    Qualifier phrases ("parallel to", "at right angles to", "tangent to" ...) are
    kept verbatim in ``along`` and never supply ``to``; ``to`` comes only from the
    destination "to" ("to a pin", "to the point of beginning"). See
    ``extract_course_clause``.

    Args:
        call_text: Single call text

    Returns:
        Tuple of (along, to) descriptions
    """
    if "\n" in call_text or "\r" in call_text:
        call_text = _join_decimal_wraps(_SourceText(str(call_text)))
    clause = extract_course_clause(call_text)
    return (_verbatim_wording(clause.along), _verbatim_wording(clause.to))


def _qualifier_wording(text: str) -> str:
    """Return the verbatim text from the first qualifier phrase on, trimmed at a clause end."""
    match = _QUALIFIER_PHRASE.search(text)
    if match is None:
        return ""
    begin = match.start()
    offset = _OFFSET_LEAD_BEFORE.search(text[:begin])
    if offset is not None:
        begin = offset.start()
    wording = _before_clause_delimiter(text[begin:])
    # "a distance of N feet" is the course's own length, not part of the qualifier.
    length_lead = re.search(r"\s+(?:a\s+)?distance\s+of\b", wording, re.I)
    if length_lead:
        wording = wording[: length_lead.start()]
    return _trim_clause_tail(wording.lstrip(" ,;."))
