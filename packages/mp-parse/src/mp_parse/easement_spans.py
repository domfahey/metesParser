"""Easement and stated-exception span detection, lead typing, and easement separation."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right

from mp_models import TractType

from .metadata import CONDITIONAL_EXCEPT_AFTER, _is_lot_qualifier_except, ends_sentence
from .source_text import _join
from .tract_grammar import (
    _ADDITION_START,
    _EASEMENT_OPENER,
    _FROM_LANDS_DESCRIBED_LATER,
    _NO_DESCRIPTION,
    _PRECEDING_EXCEPT,
    _STATED_EXCEPT_LEAD,
    EASEMENT_LABEL,
)
from .tract_index import _grant_takes, _index, _last_closure_end, _TextIndex
from .tract_markers import (
    _BEGINNING_PATTERN,
    _COMPLETE_COURSE,
    _DESCRIPTION_OPENER,
    _POB_CLOSE_PATTERN,
    _TRAVERSE_WORDING,
    BasedSegment,
    _after_boundary,
    _describes_traverse,
    _sentence_break,
    _sentence_limit,
    find_tract_markers,
)


def easement_description_spans(text: str) -> list[tuple[int, int]]:
    """Return the spans of appurtenant easement descriptions stated by their own courses.

    A span runs from its opener to the next clause stop (a structural EXCEPT, an
    ALSO/INCLUDING addition, a tract heading or another opener), or to the end of
    the sentence of its last course (``_easement_spans``).
    """
    return list(_index(text).easements)


# Wording that resumes the course after a comma (its destination or its length): an
# easement clause followed by it is part of the course and is not set aside.
_COURSE_RESUMES = re.compile(r",\s*(?:to\b|a\s+distance\b|\d)", re.IGNORECASE)
# Where an easement clause inside a description ends: a semicolon, a THENCE, or the
# description's "running" ("..., together with an easement ..., running thence").
_EASEMENT_CLAUSE_BREAK = re.compile(
    r";|\bTHENCE\b|(?:,|\band)\s+(?:running|proceeding|continuing)\b", re.IGNORECASE
)


def easement_clause_spans(text: str) -> list[tuple[int, int]]:
    """Return easement clauses stated inside an open description without courses of their own.

    An easement opener inside an open description ("COMMENCING ...; thence ... to the
    true point of beginning, subject to a right of way for ingress and egress; thence
    ...", "BEGINNING at a pin, together with an easement for utilities over the same;
    thence ...") qualifies the description; it is never a tract and never takes a
    course. Its clause runs to the next semicolon, THENCE, "running", sentence end or
    clause stop.
    A clause stating a course or an opening of its own, or followed after a comma by
    its course's destination or length ("..., subject to a right of way, to a pin"), is
    left to its course.

    An easement clause after a closed description whose THENCE courses describe no
    traverse ("SUBJECT TO a sewer easement which begins at the northeast corner of
    said lot and runs thence South 10 feet.": one course, not closing) is returned too
    (``_easement_spans``): it is never an easement tract, nor a course of the boundary.
    """
    index = _index(text)
    spans: list[tuple[int, int]] = list(index.easement_clauses)
    for start in index.openers:
        if _last_closure_end(index, start, index.easements) is not None:
            continue
        brk = _EASEMENT_CLAUSE_BREAK.search(text, start)
        limit = min(brk.start() if brk else len(text), index.next_stop(start))
        clause = text[start : _sentence_limit(text, start, limit)]
        if (
            _DESCRIPTION_OPENER.search(clause)
            or _COMPLETE_COURSE.search(clause)
            or _COURSE_RESUMES.search(clause)
        ):
            continue
        spans.append((start, start + len(clause.rstrip(" \t\n,;:."))))
    return sorted(spans)


def stated_exception_spans(text: str) -> list[tuple[int, int]]:
    """Return the spans of stated exceptions that describe no traverse.

    A stated exception follows a closed description (an easement description set
    aside on its own counts as closed), at a clause start ("... to the point of
    beginning. EXCEPT the South 43.65 feet of said Lot in even width conveyed to
    Jones.") or after wording that states no course ("... to the point of beginning,
    containing 0.23 acres, more or less, EXCEPT that portion conveyed to the State").
    When it describes no traverse before the next clause stop (``_describes_traverse``),
    reading its wording as a course invents one (or fails the deed on a bearing
    without a distance), and splitting on it makes an exception tract without calls
    or a one-course "traverse". Its span runs from its lead to the end of its sentence
    (``ends_sentence``: never at an initial, abbreviation or decimal). An EXCEPT
    inside an open description qualifies that description and is kept.
    """
    index = _index(text)
    spans: list[tuple[int, int]] = []
    for lead in index.except_leads:
        start = lead.start()
        if spans and start < spans[-1][1]:
            continue
        if CONDITIONAL_EXCEPT_AFTER.match(text, lead.end()):
            continue
        closed_at = _last_closure_end(index, start, [*index.easements, *spans])
        if closed_at is None or closed_at == _NO_DESCRIPTION:
            continue
        if _TRAVERSE_WORDING.search(text, closed_at, start):
            continue
        extent_end = index.next_stop(start)
        # A lead introducing a described parcel ("the following described parcel:
        # PARCEL A: BEGINNING ...") runs on over the parcel's heading.
        while (
            extent_end in index.headings and _sentence_break(text, lead.end(), extent_end) is None
        ):
            extent_end = index.next_stop(extent_end)
        if _describes_traverse(text, lead.end(), extent_end):
            continue
        sentence_end = _sentence_break(text, lead.end(), extent_end)
        end = (
            sentence_end
            if sentence_end is not None
            else start + len(text[start:extent_end].rstrip(" \t\n.;,:"))
        )
        spans.append((start, start + len(text[start:end].rstrip())))
    return spans


def _inside_open_course(text: str, position: int) -> bool:
    """Return whether ``position`` is inside a course that has not ended.

    Its description is open (no point-of-beginning closure since its last opening,
    no easement description closing it) and no sentence has ended since then.
    """
    index = _index(text)
    if _last_closure_end(index, position, index.easements) is not None:
        return False
    i = bisect_right(index.openings, position)
    return i > 0 and _sentence_break(text, index.openings[i - 1], position) is None


def stated_clause_end(text: str, end: int, start: int | None = None) -> int:
    """Return where the clause of wording ending at ``end`` ends.

    Wording continued after a comma or semicolon ("EXCEPT the North 10 feet thereof,
    conveyed to X by deed recorded in Book 12, page 4.") belongs to the clause up to
    its sentence end, unless a traverse, a structural clause, a tract heading or a
    point of beginning starts before it. So is wording after a period that ends no
    sentence ("conveyed to John A. Smith", "the U.S. Government"). Wording starting
    at ``start`` inside a course ("thence N 90° W 100 feet, except the North 10 feet
    thereof, to the point of beginning") never extends: what follows is the course's
    own destination. Otherwise the clause ends at ``end``.
    """
    if text[end : end + 1] not in (",", ";") and not (
        text[end : end + 1] == "." and not ends_sentence(text, end)
    ):
        return end
    if start is not None and _inside_open_course(text, start):
        return end
    sentence_end = _sentence_break(text, end, len(text))
    stop = sentence_end if sentence_end is not None else len(text.rstrip(" \t\n.;,:"))
    rest = text[end:stop]
    if (
        _TRAVERSE_WORDING.search(rest)
        or _STATED_EXCEPT_LEAD.search(rest)
        or _ADDITION_START.search(rest)
        or _EASEMENT_OPENER.search(rest)
        or _POB_CLOSE_PATTERN.search(rest)
        or _BEGINNING_PATTERN.search(rest)
        or find_tract_markers(rest)
    ):
        return end
    return end + len(rest.rstrip(" \t\n;,:"))


def _separate_easements(
    segments: list[BasedSegment], indexes: dict[str, _TextIndex] | None = None
) -> list[BasedSegment]:
    """Split easement descriptions out of each segment into EASEMENT tracts.

    Generated easement labels are numbered in order of appearance. A split-out
    easement's role is inferred (from its grant wording); the remainder keeps the
    segment's own role basis. ``indexes`` are clause structures already built for some
    segment texts; the others are built here.
    """
    known = indexes or {}
    result: list[BasedSegment] = []
    for segment, label, tract_type, basis in segments:
        index = known.get(segment)
        spans = (
            []
            if tract_type == TractType.EASEMENT
            else list((_index(segment) if index is None else index).easements)
        )
        if not spans:
            result.append((segment, label, tract_type, basis))
            continue
        kept: list[str] = []
        cursor = 0
        for start, end in spans:
            kept.append(segment[cursor:start])
            cursor = end
        kept.append(segment[cursor:])
        remainder = _join(" ", [part.strip() for part in kept if part.strip()])
        if remainder:
            result.append((remainder, label, tract_type, basis))
        result.extend(
            (segment[start:end].strip(), EASEMENT_LABEL, TractType.EASEMENT, "inferred")
            for start, end in spans
        )
    count = 0
    numbered: list[BasedSegment] = []
    for segment, label, tract_type, basis in result:
        if tract_type == TractType.EASEMENT and re.fullmatch(
            re.escape(EASEMENT_LABEL) + r"(?: \d+)?", label
        ):
            count += 1
            label = f"{EASEMENT_LABEL} {count}"
        numbered.append((segment, label, tract_type, basis))
    return numbered


def _easement_lead(text: str, position: int, floor: int = 0) -> int | None:
    """Return where the easement opener of the tract starting at ``position`` starts.

    The opener is the last one after ``floor`` (the end of the previous tract) and its
    grant takes the description at ``position`` (``_grant_takes``, the rule the easement
    spans share): its clause runs on to it, however long its grantee wording
    ("RESERVING unto the grantor, its successors and assigns, a perpetual non-exclusive
    easement ... as follows: BEGINNING ..."), or it follows a closed boundary with
    nothing but punctuation or structure after the grant's sentence end. An opener
    before the first closed boundary types nothing (INV-1) unless its own clause
    introduces the description (``_introduced_role``).
    """
    index = _index(text)
    # A description the easement spans claim (one introduced as the easement's
    # across its grant sentence's end) is the easement's.
    for span_start, span_end in index.easements:
        if floor <= span_start < position < span_end:
            return span_start
    i = bisect_left(index.openers, position)
    if i and index.openers[i - 1] >= floor:
        opener = index.openers[i - 1]
        if index.may_grant(opener) and _grant_takes(
            text, opener, position, index.after_boundary(opener), index.headings
        ):
            return opener
    found = index.introduced(position, floor)
    return found[0] if found is not None and found[1] == TractType.EASEMENT else None


def _except_may_type(index: _TextIndex, position: int) -> bool:
    """Return whether EXCEPT wording at ``position`` may type the description after it.

    After a closed boundary (INV-2), after a closed BEGINNING description that is no tie
    (``_described_ends``: one whose courses an OCR error or a single course keeps from
    counting as a boundary), or inside a description still open (a THENCE course
    (``_THENCE_COURSE``) precedes it with no point of beginning reached since:
    "THENCE ...; THENCE ... EXCEPT THENCE ..."; neither an OCR table tag read as THENCE
    nor a recording reference "beginning at Page 849" opens one). There the wording is
    no preamble, and
    reading the description it introduces as the boundary's would join the exception's
    courses to the boundary. Before the first description, or after only a tie or a
    recital, it is a preamble recital (INV-1).
    """
    if index.after_boundary(position) or _after_boundary(index.described_ends, position):
        return True
    i = bisect_right(index.description_starts, position)
    if not i:
        return False
    j = bisect_right(index.closure_ends, position)
    return not (j and index.closure_ends[j - 1] > index.description_starts[i - 1])


def _described_after(index: _TextIndex, position: int) -> bool:
    """Return whether a separate description follows the one at ``position``.

    The description at ``position`` ends at the first point-of-beginning closure after
    it; another description is a traverse opened by BEGINNING or COMMENCING after that
    closure (``_traverses_after``), never a tie line or one-course clause.
    """
    j = bisect_right(index.closure_ends, position)
    return j < len(index.closure_ends) and index.follows[j]


def _excepts_from_later_description(index: _TextIndex, lead: int, end: int, position: int) -> bool:
    """Return whether the EXCEPT lead at ``lead`` excepts land from a later description.

    Its wording (up to ``end``) takes the exception "from the lands hereinafter
    described" and a separate description does follow the one at ``position``. With
    none after it, the lands described later are that description itself: the lead is
    its preamble ("ALL THAT tract, EXCEPTING AND RESERVING from the premises
    hereinafter described all oil, gas and minerals, BEGINNING ...") and types nothing
    (INV-1).
    """
    return _FROM_LANDS_DESCRIBED_LATER.search(
        index.text, lead, end
    ) is not None and _described_after(index, position)


def _except_lead(text: str, position: int, floor: int = 0) -> int | None:
    """Return where the EXCEPT lead introducing the tract starting at ``position`` starts.

    The lead follows ``floor`` (the end of the previous tract), may type a description
    there (``_except_may_type``: INV-1, INV-2), and its wording runs on to ``position``
    with no sentence end and no course ("EXCEPTING THEREFROM the following described
    parcel: PARCEL A: ...", "LESS AND EXCEPT that part described as follows: Tract 2:
    ..."). Elsewhere only a lead taking its exception from lands described later
    (``_FROM_LANDS_DESCRIBED_LATER``) introduces an exception, and only when a
    separate description follows (``_described_after``), or a lead whose own clause
    introduces the description (``_introduced_role``: "EXCEPTING THEREFROM the
    following described parcel:", "LESS PARCEL B:"), before or after any boundary.
    """
    index = _index(text)
    found = index.introduced(position, floor)
    if found is not None and found[1] == TractType.EXCEPTION:
        return found[0]
    leads = [
        lead
        for lead in index.except_leads
        if floor <= lead.start() < position and not _is_lot_qualifier_except(text, lead)
    ]
    if not leads:
        return None
    lead = leads[-1]
    if (
        _sentence_break(text, lead.end(), position) is None
        and _TRAVERSE_WORDING.search(text, lead.end(), position) is None
        and (
            _except_may_type(index, lead.start())
            or _excepts_from_later_description(index, lead.start(), position, position)
        )
    ):
        return lead.start()
    return None


def _tract_type_at(text: str, position: int, floor: int = 0) -> TractType:
    """Type of the tract whose wording starts at ``position`` in ``text``.

    An easement opener (``_easement_lead``) makes it an easement and an EXCEPT lead
    introducing it (``_except_lead``) an exception; otherwise EXCEPT wording that may
    type it (``_except_may_type``) and ALSO wording in the 80 characters before
    ``position`` type it.
    """
    if _easement_lead(text, position, floor) is not None:
        return TractType.EASEMENT
    if _except_lead(text, position, floor) is not None:
        return TractType.EXCEPTION
    window = max(0, position - 80)
    preceding = text[window:position]
    index = _index(text)
    if any(
        _except_may_type(index, window + match.start())
        for match in _PRECEDING_EXCEPT.finditer(preceding)
    ):
        return TractType.EXCEPTION
    if re.search(r"\b(?:ALSO|INCLUDING)\b", preceding, re.IGNORECASE):
        return TractType.ADDITION
    return TractType.MAIN
