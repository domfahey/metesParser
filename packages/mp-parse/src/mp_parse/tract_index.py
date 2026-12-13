"""Structural text index: closures, easement openers, and introduced clause roles."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache

from mp_models import TractType

from .metadata import STRUCTURE_BREAK, _is_lot_qualifier_except, ends_sentence
from .source_text import _SourceText
from .tract_grammar import (
    _ADDITION_START,
    _EASEMENT_OPENER,
    _EXCEPTED_LEAD,
    _FROM_LANDS_DESCRIBED_LATER,
    _LEAD_ALONE,
    _NAMED_PARCEL_DESCRIBED,
    _NO_DESCRIPTION,
    _OBJECT_DESCRIBED,
    _OBJECT_GRANT,
    _OPENER_CLAUSE_BREAK,
    _PARCEL_INTRO,
    _PLURAL_EASEMENT_END,
    _STATED_EXCEPT_LEAD,
    _TAKING_LEAD,
    _is_generic_encumbrance,
    _names_specific_easement,
    _parcel_lead_between,
    _rights_recital,
)
from .tract_markers import (
    _BOUNDARY_COURSES,
    _COMMENCING,
    _COURSE_DISTANCE,
    _DESCRIPTION_OPENER,
    _LABEL_LOOKAHEAD,
    _LEAD_IN_PUNCTUATION,
    _MARKER,
    _OPENING_LOOKAHEAD,
    _POB_CLOSE_PATTERN,
    _POB_CONTINUES,
    _THENCE_COURSE,
    _THENCE_WORD,
    _TIE_BOUNDARY_COURSES,
    _TRANSPARENT_AFTER_ID,
    _TRAVERSE_WORDING,
    _after_boundary,
    _beginning_starts,
    _course_count,
    _describes_traverse,
    _opener_start,
    _opening_after,
    _sentence_break,
    _sentence_limit,
    find_tract_markers,
)


@dataclass(frozen=True)
class _Closure:
    """A point-of-beginning closure and the description opening it closes.

    ``opening`` is the (start, end) of the BEGINNING or COMMENCING the description
    opened with, None when no opening precedes it; ``commencing`` marks COMMENCING.
    """

    start: int
    end: int
    opening: tuple[int, int] | None
    commencing: bool


@dataclass(frozen=True)
class _TextIndex:
    """The clause structure of one text, computed once per text (``_index``).

    Positions are sorted; lookups bisect them instead of re-scanning the text.
    """

    text: str
    # Where a clause after a closed description can end (``_index``).
    stops: tuple[int, ...]
    # Where each description opening (BEGINNING, COMMENCING, THENCE) ends.
    openings: tuple[int, ...]
    # Point-of-beginning closures (start, end) (``_course_closures``), and their ends.
    closures: tuple[tuple[int, int], ...]
    closure_ends: tuple[int, ...]
    # Where each closed MAIN or ADDITION boundary description ends (``_closes_boundary``).
    boundary_ends: tuple[int, ...]
    # Where each closed BEGINNING description that is no tie ends (``_described_ends``).
    described_ends: tuple[int, ...]
    # Where each THENCE course (``_THENCE_COURSE``) starts: a description has started.
    description_starts: tuple[int, ...]
    except_leads: tuple[re.Match[str], ...]
    # Where each tract heading starts.
    headings: tuple[int, ...]
    # Where each easement opener starts and ends, and the easement descriptions they open.
    openers: tuple[int, ...]
    opener_ends: tuple[int, ...]
    # Where an easement deed's own grant starts (``_is_easement_deed_grant``), if any.
    deed_grant: int | None
    # Leads that can introduce a description as an exception (stated EXCEPT leads,
    # ``_TAKING_LEAD`` and ``_EXCEPTED_LEAD``) or an easement (openers granting one
    # easement, never plural "easements", and ``_OBJECT_GRANT`` grants): (start, end).
    taking: tuple[tuple[int, int], ...]
    grants: tuple[tuple[int, int], ...]
    # Per closure: whether a separate description (a traverse) opens after it.
    follows: tuple[bool, ...]
    easements: tuple[tuple[int, int], ...]
    # Easement clauses after a closed description whose courses are no traverse.
    easement_clauses: tuple[tuple[int, int], ...] = ()
    # Grants of one easement named without an opener word (``_OBJECT_GRANT``).
    object_grants: tuple[tuple[int, int], ...] = ()

    @cached_property
    def text_role(self) -> TractType | None:
        """Role of the text's first description when a lead introduces it, computed once.

        ``_introduced_role`` of the first description (``_opening_after``): EXCEPTION or
        EASEMENT, or None when no lead introduces it (the parcel's own).
        """
        opening = _opening_after(self.text, 0)
        found = None if opening is None else self.introduced(opening)
        return None if found is None else found[1]

    def next_stop(self, position: int) -> int:
        """Return the first clause stop after ``position``, or the end of the text."""
        i = bisect_right(self.stops, position)
        return self.stops[i] if i < len(self.stops) else len(self.text)

    def after_boundary(self, position: int) -> bool:
        """Return whether a closed MAIN or ADDITION boundary ends before ``position``."""
        return _after_boundary(self.boundary_ends, position)

    def may_grant(self, opener: int) -> bool:
        """Return whether the opener at ``opener`` may type a description an easement.

        After a closed boundary (INV-2), or as an easement deed's own grant; before the
        first boundary any other opener is the parcel's preamble (INV-1).
        """
        return self.after_boundary(opener) or opener == self.deed_grant

    def introduced(self, description: int, floor: int = 0) -> tuple[int, TractType] | None:
        """Return the lead introducing the description at ``description`` and its role.

        ``_introduced_role`` with this text's leads after ``floor``.
        """
        return _introduced_role(self.text, description, floor, self.taking, self.grants)


def _starts_clause(text: str, position: int) -> bool:
    """Return whether ``position`` starts a sentence or clause of its own.

    Only whitespace or markdown separates it from the start of the text, a colon, a
    semicolon, a line break or a sentence-ending period. A lead after other wording
    ("ALL THAT lot, SUBJECT to ...") is a recital inside that wording's sentence.
    """
    i = position
    while i > 0 and text[i - 1] in " \t*_#":
        i -= 1
    if i == 0 or text[i - 1] in ":;\n":
        return True
    return text[i - 1] == "." and ends_sentence(text, i - 1)


_OBJECT_PHRASE_END = re.compile(r"[,;:]")
# Where a lead's object phrase names land a later "said <noun>" refers back to: its
# direct object ("EXCEPTING THEREFROM Lot 5A", "a tract of land") or land after a
# preposition of the object ("a strip of land", "an easement over a tract"); never land
# the lead takes something from ("from the premises hereinafter described").
_REFERS_BACK = (
    r"(?:^[\s,]*(?:(?:there|here)(?:from|out|of)\b[\s,]*)?"
    r"(?:(?:an?|that|those|the(?:\s+following)?|one|certain)\s+)?"
    r"(?:(?!(?:of|from|in|on|to|for|by|at|with|over|across|upon|through|along|within|under)\b)"
    r"[\w-]+\s+){0,3}?"
    r"|\b(?:of|over|across|upon|through|along|in|within)\s+(?:(?:an?|the|that|said)\s+)?"
    r"(?:[\w-]+\s+){0,2}?)"
)


def _parcel_intro_after(text: str, lead_end: int, end: int, own_sentence: bool) -> int | None:
    """Return where the parcel's own intro after a lead starts, before ``end``, or None.

    The parcel lead (``_PARCEL_LAND_LEAD``: "ALL THAT CERTAIN lot"), the conveyed land
    named as the one described ("the premises being described", "said lot being
    described", "The land referred to herein is described": ``_NAMED_PARCEL_DESCRIBED``,
    unless the lead's own object phrase, up to its first comma or colon, names the same
    land, which it then refers back to (``_REFERS_BACK``: "EXCEPTING THEREFROM a strip
    of land, said land being described"), or, for a recital inside the parcel's sentence
    (not ``own_sentence``), the comma intro (``_PARCEL_INTRO``: "..., bounded and
    described as follows:"). Wording from it on is the parcel's.
    """
    lead = _parcel_lead_between(text, lead_end, end)
    found = [] if lead is None else [lead]
    for named in _NAMED_PARCEL_DESCRIBED.finditer(text, lead_end, end):
        phrase_end = _OBJECT_PHRASE_END.search(text, lead_end, named.start())
        phrase = text[lead_end : named.start() if phrase_end is None else phrase_end.start()]
        if not re.search(_REFERS_BACK + rf"{named['noun']}s?\b", phrase, re.IGNORECASE):
            found.append(named.start())
            break
    if not own_sentence:
        intro = _PARCEL_INTRO.search(text, lead_end, end)
        if intro is not None:
            found.append(intro.start())
    return min(found, default=None)


def _lead_introduces(text: str, lead_start: int, lead_end: int, description: int) -> bool:
    """Return whether the lead ``text[lead_start:lead_end]`` introduces ``description``.

    Its clause must run on into the description: no sentence break
    (``_sentence_break``), semicolon, THENCE or course between. Then, in order:

    1. The lead's own clause (up to the parcel's intro after it,
       ``_parcel_intro_after``) names its object as the one described ("EXCEPTING
       THEREFROM the following described parcel:", "LESS AND EXCEPT that part described
       as follows:", "over the following described strip:", "an easement for drainage
       described as follows:", "EXCEPTING THEREFROM:", "LESS PARCEL B:"): the
       description is the lead's, even against the parcel's own intro in the sentence
       (two claims on one description fail closed: never the parcel).
    2. The parcel's own intro after the lead ("ALL THAT CERTAIN lot", "the premises
       being described", "..., bounded and described as follows:"): the lead is a
       recital inside the parcel's sentence and the description is the parcel's
       ("Being Lot 5, RESERVING unto the Grantor the mineral rights, the premises being
       described as follows: BEGINNING ...").
    3. A rights recital (``_rights_recital``: mineral, oil and gas rights, rights of way
       of record, any portion within a right of way, a public road's right of way under
       SUBJECT TO) introduces no description ("ALL THAT CERTAIN lot more particularly
       described as follows, SUBJECT TO the right of way of Main Street: BEGINNING ...").
    4. Otherwise a colon in the lead's clause, or the lead starting its own sentence and
       running on into the description, introduces it, whatever parcel intro precedes
       the lead: "ALL THAT CERTAIN lot known as Lot 5, EXCEPTING THEREFROM a strip 10
       feet wide along Main Street: BEGINNING ..." most likely describes the strip, so
       the two claims fail closed (r58) and the description is never the parcel. A lead
       inside the parcel's sentence that neither has a colon nor starts its own sentence
       ("ALL THAT CERTAIN lot, TOGETHER WITH an easement for access, BEGINNING ...")
       introduces nothing (INV-1).
    """
    # The break test reads the description's own opening word (a line break before a
    # BEGINNING breaks the sentence only when that BEGINNING is in view).
    brk = _sentence_break(text, lead_end, min(len(text), description + _OPENING_LOOKAHEAD))
    if (
        (brk is not None and brk < description)
        or _OPENER_CLAUSE_BREAK.search(text, lead_end, description)
        or _TRAVERSE_WORDING.search(text, lead_end, description)
    ):
        return False
    own_sentence = _starts_clause(text, lead_start)
    intro = _parcel_intro_after(text, lead_end, description, own_sentence)
    own_end = description if intro is None else intro
    clause = text[lead_end:own_end]
    if _OBJECT_DESCRIBED.search(clause) or (
        _LEAD_ALONE.fullmatch(clause) and (":" in clause or _MARKER.match(text, own_end))
    ):
        return True
    if intro is not None or _rights_recital(text, lead_start, lead_end, own_end):
        return False
    return ":" in clause or own_sentence


def _introduced_role(
    text: str,
    description: int,
    floor: int,
    taking: Sequence[tuple[int, int]],
    grants: Sequence[tuple[int, int]],
) -> tuple[int, TractType] | None:
    """Return where the lead introducing the description at ``description`` starts, and its role.

    The nearest lead after ``floor`` whose own clause introduces the description
    (``_lead_introduces``): an EXCEPT / LESS / SAVE / RESERVING lead (``taking``) makes
    it an EXCEPTION, a grant of one easement (``grants``) an EASEMENT. Such a
    description is never the parcel (INV-1 covers only preamble recitals the parcel's
    own lead introduces), even when it is the deed's only traverse. None when no lead
    introduces it.
    """
    candidates = [(start, end, TractType.EXCEPTION) for start, end in taking]
    candidates += [(start, end, TractType.EASEMENT) for start, end in grants]
    for start, end, role in sorted(
        (c for c in candidates if floor <= c[0] < description),
        key=lambda c: (c[0], c[2] == TractType.EASEMENT),
        reverse=True,
    ):
        if _lead_introduces(text, start, end, description):
            return start, role
    return None


def _index(text: str) -> _TextIndex:
    index = _cached_index(str(text))
    return replace(index, text=text) if isinstance(text, _SourceText) else index


@lru_cache(maxsize=32)
def _cached_index(text: str) -> _TextIndex:
    """Return the clause structure of ``text`` (cached: one computation per text)."""
    except_leads = tuple(_STATED_EXCEPT_LEAD.finditer(text))
    headings = tuple(position for position, _, _ in find_tract_markers(text))
    # A structural stated-exception lead, an ALSO/INCLUDING addition, a tract heading
    # or an easement opener starts a new clause.
    structural_leads = [m for m in except_leads if not _is_lot_qualifier_except(text, m)]
    structural = sorted(
        {
            *(m.start() for m in structural_leads),
            *(m.end() - len(m.group().lstrip(";\n. \t")) for m in _ADDITION_START.finditer(text)),
            *headings,
        }
    )
    beginnings = [m.span() for m in _beginning_starts(text)]
    commencings = [m.span() for m in _COMMENCING.finditer(text)]
    openings = sorted(
        {
            *(end for _, end in [*beginnings, *commencings]),
            *(m.end() for m in _THENCE_WORD.finditer(text)),
        }
    )
    closures = _course_closures(text, beginnings, commencings, structural)
    described_ends = _described_ends(text, closures)
    # Read only for an EXCEPT lead taking land "from the lands hereinafter described"
    # (course lists are then read once more per later description).
    follows = (
        _traverses_after(text, closures, [*beginnings, *commencings])
        if _FROM_LANDS_DESCRIBED_LATER.search(text)
        else (False,) * len(closures)
    )
    # A BEGINNING opening alone starts none: recording references read as one
    # ("recorded in Deed Book 5264, beginning at Page 849").
    description_starts = tuple(m.start() for m in _THENCE_COURSE.finditer(text))
    opener_matches = list(_EASEMENT_OPENER.finditer(text))
    # A RESERVING that opens an easement grant ("RESERVING to the grantor the right of
    # way ...") is that grant, never an exception lead.
    grant_words = {_opener_start(m) for m in opener_matches}
    # One lead per start, its whole wording ("SAVE AND EXCEPT", never "SAVE" alone).
    leads: dict[int, int] = {}
    for start, end in (
        *(m.span() for m in structural_leads),
        *(
            m.span("lead")
            for m in _TAKING_LEAD.finditer(text)
            if m.start("lead") not in grant_words
        ),
        *(m.span("lead") for m in _EXCEPTED_LEAD.finditer(text)),
    ):
        leads[start] = max(end, leads.get(start, end))
    taking = tuple(sorted(leads.items()))
    # A grant named without an opener word, unless an opener already grants it.
    opener_spans = [(_opener_start(m), m.end()) for m in opener_matches]
    object_grants = tuple(
        m.span("grant")
        for m in _OBJECT_GRANT.finditer(text)
        if not any(start <= m.start("grant") < end for start, end in opener_spans)
    )
    # One pass in text order: whether an opener is a generic recital depends on the
    # boundaries closed before it, and whether a closure closes a boundary on the
    # openers before it.
    openers: list[re.Match[str]] = []
    grants: list[tuple[int, int]] = list(object_grants)
    boundary_ends: list[int] = []
    pending = list(enumerate(closures))
    floor = 0

    def settle(position: int) -> None:
        nonlocal floor
        while pending and pending[0][1].start < position:
            number, closure = pending.pop(0)
            if _closes_boundary(
                text,
                closure,
                floor,
                structural_leads,
                openers,
                boundary_ends,
                (described_ends, description_starts),
                (taking, grants),
                follows[number],
            ):
                boundary_ends.append(closure.end)
            floor = closure.end

    for match in opener_matches:
        start = _opener_start(match)
        settle(start)
        if not _is_generic_encumbrance(
            text, match, after_boundary=_after_boundary(boundary_ends, start)
        ):
            openers.append(match)
            # One easement can introduce a description; plural ones ("all easements
            # appurtenant thereto") describe none.
            if not _PLURAL_EASEMENT_END.search(match.group("open") or match.group("also")):
                grants.append((start, match.end()))
    settle(len(text) + 1)
    opener_starts = tuple(_opener_start(m) for m in openers)
    stops = sorted({*structural, *opener_starts})
    index = _TextIndex(
        text=text,
        stops=tuple(stops),
        openings=tuple(openings),
        closures=tuple((c.start, c.end) for c in closures),
        closure_ends=tuple(c.end for c in closures),
        boundary_ends=tuple(boundary_ends),
        described_ends=described_ends,
        description_starts=description_starts,
        except_leads=except_leads,
        headings=headings,
        openers=opener_starts,
        opener_ends=tuple(m.end() for m in openers),
        deed_grant=(
            opener_starts[0] if openers and _is_easement_deed_grant(text, openers[0]) else None
        ),
        taking=taking,
        grants=tuple(sorted(grants)),
        follows=follows,
        easements=(),
        object_grants=object_grants,
    )
    easements, clauses = _easement_spans(index)
    return replace(index, easements=tuple(easements), easement_clauses=tuple(clauses))


def _traverses_after(
    text: str, closures: Sequence[_Closure], openings: Sequence[tuple[int, int]]
) -> tuple[bool, ...]:
    """Return, per closure, whether a separate description opens after it.

    A separate description is a traverse (``_describes_traverse``: two or more courses,
    or one reaching a point of beginning) after a BEGINNING or COMMENCING opening. A tie
    line or one-course clause after the closure ("The said point of beginning being
    located from the monument as follows: thence N 10° E 50 feet.") is none.
    """
    ends = [closure.end for closure in closures]
    traverses = sorted(
        start
        for start, end in openings
        if _describes_traverse(
            text,
            end,
            next((e for e in ends if e > end), len(text)),
        )
    )
    return tuple(bisect_left(traverses, end) < len(traverses) for end in ends)


def _described_ends(text: str, closures: Sequence[_Closure]) -> tuple[int, ...]:
    """Return where each closed BEGINNING description that is no tie ends.

    A closure whose description opened with BEGINNING and does not reach "the true
    point of beginning", whatever its course count: never a COMMENCING tie or a
    recital mentioning the point of beginning. EXCEPT wording after one follows a
    described parcel, so it is no preamble (``_except_may_type``).
    """
    return tuple(
        closure.end
        for closure in closures
        if closure.opening is not None
        and not closure.commencing
        and _TRUE_BEFORE.search(text, max(0, closure.start - 20), closure.start) is None
    )


def _closes_boundary(
    text: str,
    closure: _Closure,
    floor: int,
    except_leads: Sequence[re.Match[str]],
    openers: Sequence[re.Match[str]],
    boundary_ends: Sequence[int],
    descriptions: tuple[Sequence[int], Sequence[int]] = ((), ()),
    leads: tuple[Sequence[tuple[int, int]], Sequence[tuple[int, int]]] = ((), ()),
    follows: bool = False,
) -> bool:
    """Return whether ``closure`` closes a MAIN or ADDITION boundary description.

    ``floor`` is where the previous closure ended. None of these is a boundary:

    * a recital mentioning the point of beginning ("Being the premises whose corner is
      at the point of beginning hereinafter described"): no courses reach it;
    * a tie: a COMMENCING description (or one reaching "the true point of beginning")
      with fewer than three courses (``_TIE_BOUNDARY_COURSES``);
    * a description its lead introduces (``_introduced_role`` over ``leads``: the taking
      leads and specific grants): the lead's exception or easement, before or after
      any boundary;
    * an exception description: an EXCEPT lead runs on into its opening with no
      sentence end or course between ("EXCEPTING from the lands hereinafter described
      the following: BEGINNING ...");
    * an easement description: the grant of the last opener before its opening takes
      it (``_grant_takes``).

    Before any boundary has closed (INV-1) neither a preamble EXCEPT lead nor a grant
    makes a description no boundary: only a lead introducing it, an EXCEPT lead that is
    no preamble (after a closed BEGINNING description or inside one still open,
    ``descriptions``: the ``_described_ends`` and the description starts, as
    ``_except_may_type`` reads them) or that takes its exception from lands described
    later (``_FROM_LANDS_DESCRIBED_LATER``, when a separate description ``follows``
    this one), or an easement deed's own grant (``_is_easement_deed_grant``).
    """
    described_ends, starts = descriptions
    opening = closure.opening
    courses = _course_count(text, floor if opening is None else opening[1], closure.start)
    tie = closure.commencing or _TRUE_BEFORE.search(text, max(0, closure.start - 20), closure.start)
    if courses < (_TIE_BOUNDARY_COURSES if tie else _BOUNDARY_COURSES):
        return False
    if opening is None:
        return True
    description = opening[0]
    if _introduced_role(text, description, floor, *leads) is not None:
        return False
    for lead in except_leads:
        if (
            floor <= lead.start() < description
            and _sentence_break(text, lead.end(), description) is None
            and _TRAVERSE_WORDING.search(text, lead.end(), description) is None
            and (
                bool(boundary_ends)
                or _after_boundary(described_ends, lead.start())
                # A description opened since the last closure is still open.
                or bisect_left(starts, floor) < bisect_left(starts, lead.start())
                or (
                    _FROM_LANDS_DESCRIBED_LATER.search(text, lead.start(), description) is not None
                    and follows
                )
            )
        ):
            return False
    grant = next(
        (m for m in reversed(openers) if floor <= _opener_start(m) < description),
        None,
    )
    if grant is None or not (boundary_ends or _is_easement_deed_grant(text, grant)):
        return True
    start = _opener_start(grant)
    return not _grant_takes(text, start, description, _after_boundary(boundary_ends, start))


# Whitespace and markdown before a document's first words.
_BEFORE_FIRST_WORDS = " \t\r\n#*_>"
_TOGETHER_WITH = re.compile(r"TOGETHER\s+WITH\b", re.IGNORECASE)


def _is_easement_deed_grant(text: str, opener: re.Match[str]) -> bool:
    """Return whether ``opener`` is the operative grant of an easement deed.

    An opener-word easement-deed signal (INV-1's exception): the document itself opens
    with a TOGETHER WITH grant naming a specific easement ("TOGETHER WITH an easement
    for access as follows: BEGINNING ..."), with no parcel wording before it. Its grant
    then takes the first description when its clause runs on into it (``_grant_takes``)
    and no parcel intro lies between. A grant of one easement introducing the first
    description in any other form (``_OBJECT_GRANT``, ``_lead_introduces``) makes an
    easement deed too (r58). A deed title alone ("GRANT OF EASEMENT") is not recognised.
    """
    start = _opener_start(opener)
    return (
        start == len(text) - len(text.lstrip(_BEFORE_FIRST_WORDS))
        and _TOGETHER_WITH.match(text, start) is not None
        and _names_specific_easement(text, start, opener.end())
    )


# A point of beginning a course leaves from ("and from said point of beginning running").
_FROM_BEFORE = re.compile(
    r"\bfrom\s+(?:(?:the|said|a|aforesaid|original|true|initial)\s+)*$", re.IGNORECASE
)
# "the true point of beginning": the point a tie reaches, whatever opened its description.
_TRUE_BEFORE = re.compile(r"\btrue\s+$", re.IGNORECASE)


def _course_closures(
    text: str,
    beginnings: Sequence[tuple[int, int]],
    commencings: Sequence[tuple[int, int]],
    structural: Sequence[int],
) -> tuple[_Closure, ...]:
    """Return the point-of-beginning mentions that close a description, in text order.

    A closure is a course's destination: a point of beginning reached after the
    description's opening clause, by a THENCE course or by the last course of a
    BEGINNING description stated without THENCE ("...; N 10 E 10 feet to the point of
    beginning"). These mentions close nothing:

    * one inside an opening: in the BEGINNING/COMMENCING clause itself, before any
      THENCE or semicolon ("BEGINNING at an iron pin marking the point of beginning,
      together with ...; thence ..."), or one that opens a description ("POINT OF
      BEGINNING at a pin");
    * a point a course leaves from ("and from said point of beginning running thence");
    * a point of beginning followed directly by THENCE (a tie, as in
      ``find_beginning_blocks``: "to a point and place of beginning, thence; (1) ...");
    * a tie: the first point of beginning reached after COMMENCING, or any "true point
      of beginning", when a THENCE follows in its sentence before any structural clause
      (EXCEPT, ALSO, a tract heading) or another opening ("COMMENCING ...; thence ... to
      the true point of beginning, subject to a right of way ...; thence ..."). The tie
      opens the boundary; it never closes it. Reached with no course after it, the same
      point closes the description.

    Each closure records the opening of the description it closes (``_Closure``).
    """
    starts = sorted(
        [(start, end, False) for start, end in beginnings]
        + [(start, end, True) for start, end in commencings],
        key=lambda opening: opening[1],
    )
    ends = [end for _, end, _ in starts]
    closures: list[_Closure] = []
    for mention in _POB_CLOSE_PATTERN.finditer(text):
        start, end = mention.span()
        i = bisect_right(ends, start)
        if i < len(starts) and starts[i][0] <= start:
            continue  # "POINT OF BEGINNING at ...": an opening
        if i and _OPENER_CLAUSE_BREAK.search(text, ends[i - 1], start) is None:
            continue
        if _FROM_BEFORE.search(text, max(0, start - 60), start) or _POB_CONTINUES.match(text, end):
            continue
        commencing_tie = bool(
            i and starts[i - 1][2] and not (closures and closures[-1].start >= ends[i - 1])
        )
        if commencing_tie or _TRUE_BEFORE.search(text, max(0, start - 20), start):
            course = _THENCE_WORD.search(text, end)
            if (
                course is not None
                and _sentence_break(text, end, course.start()) is None
                and not (i < len(ends) and ends[i] <= course.start())
                and not any(end <= stop < course.start() for stop in structural)
            ):
                continue
        opening = starts[i - 1] if i else None
        closures.append(
            _Closure(
                start,
                end,
                None if opening is None else (opening[0], opening[1]),
                bool(opening and opening[2]),
            )
        )
    return tuple(closures)


def _last_closure_end(
    index: _TextIndex, position: int, closed: Sequence[tuple[int, int]] = ()
) -> int | None:
    """Return where the last description before ``position`` closed.

    A description is open from its last BEGINNING, COMMENCING or THENCE until a
    point-of-beginning closure (``_course_closures``). Returns None while one is still
    open and ``_NO_DESCRIPTION`` when none has opened. ``closed`` spans (easement descriptions
    and exceptions set aside on their own) close where they end, whether or not their
    courses return to a point of beginning; openings inside them are theirs.
    """
    last_end = max((end for _, end in closed if end <= position), default=_NO_DESCRIPTION)
    i = bisect_right(index.openings, position)
    opening = None
    while i > 0:
        i -= 1
        if not any(start <= index.openings[i] <= end for start, end in closed):
            opening = index.openings[i]
            break
    if opening is None or last_end > opening:
        return last_end
    j = bisect_right(index.closure_ends, position)
    if j and index.closures[j - 1][0] >= opening:
        return index.closure_ends[j - 1]
    return None


def _easement_spans(index: _TextIndex) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Return the spans of appurtenant easement descriptions stated by their own courses.

    An opener inside an open description ("BEGINNING at a pin, subject to a right of
    way, thence ...", "Commencing at a corner, also being ...") qualifies that
    description; it never starts an easement. An opener without a THENCE course
    (``_THENCE_COURSE``, numbered or not) before the next clause stop is a clause
    (metadata), not a description. The description after the opener (its opening, or
    its first course) is the easement's only when the grant takes it (``_grant_takes``,
    the rule every path shares), and only after a closed boundary (INV-1, INV-2): an
    opener before the first boundary is that parcel's preamble, unless its own clause
    introduces the description (``_introduced_role``: "TOGETHER WITH a perpetual
    easement over the following described strip: BEGINNING ..."), whose span then ends
    with that description's closing sentence. A grant named without an opener word
    (``_OBJECT_GRANT``: "An easement for ingress and egress described as follows:")
    takes a description only that way, wherever it stands. A span ends with the
    sentence of its last course when only wording without a course follows it before
    the stop (wording already set aside, a recital); otherwise at the stop, so no course
    is ever left behind on a boundary.

    Returns the spans and, separately, the easement clauses whose courses describe no
    traverse (``_describes_traverse``: "SUBJECT TO a sewer easement which begins at the
    northeast corner and runs thence South 10 feet."): such a clause is no description,
    so it is noted (``easement_clause_spans``), never an easement tract or a course.
    """
    text = index.text
    spans: list[tuple[int, int]] = []
    clauses: list[tuple[int, int]] = []
    # Openers, and grants named without an opener word (r58: ``_OBJECT_GRANT``), which
    # take a description only when their own clause introduces it.
    leads = sorted(
        [*((s, e, True) for s, e in zip(index.openers, index.opener_ends, strict=True))]
        + [(s, e, False) for s, e in index.object_grants]
    )
    for start, opener_end, is_opener in leads:
        if spans and start < spans[-1][1]:
            continue
        # An earlier easement description closes where it ends.
        if _last_closure_end(index, start, spans) is None:
            continue
        stop = index.next_stop(start)
        introduced = not (is_opener and index.may_grant(start))
        if introduced:
            opening = _opening_after(text, opener_end)
            if opening is None:
                continue
            found = index.introduced(opening, start)
            if found is None or found[0] != start:
                continue
            stop = _closing_sentence_end(index, opening)
            # A tract heading directly before the grant labels the easement ("TRACT 2: A
            # non-exclusive easement ... described as follows:"), as on its own segment.
            start = _heading_before(index, start)
        courses = list(_THENCE_COURSE.finditer(text, start, stop))
        if not courses:
            continue
        first = courses[0].start()
        description = _DESCRIPTION_OPENER.search(text, opener_end, first)
        if not introduced and not _grant_takes(
            text,
            start,
            first if description is None else description.start(),
            index.after_boundary(start),
            index.headings,
        ):
            continue
        end = stop
        sentence_end = _sentence_break(text, courses[-1].end(), stop)
        if sentence_end is not None and not (
            _TRAVERSE_WORDING.search(text, sentence_end, stop)
            or _COURSE_DISTANCE.search(text, sentence_end, stop)
        ):
            end = sentence_end + (text[sentence_end] == ".")
        if not _describes_traverse(text, opener_end, end):
            clauses.append((start, start + len(text[start:end].rstrip(" \t\n,;:."))))
            continue
        spans.append((start, start + len(text[start:end].rstrip())))
    return spans, clauses


# What may separate a tract heading's ID (and parenthetical) from the wording it labels.
_HEADING_GAP = re.compile(r"[\s:.\-–—]*")


def _heading_before(index: _TextIndex, position: int) -> int:
    """Return where a tract heading directly before ``position`` starts, else ``position``.

    Directly before: only its terminator (a colon, period, dash) and whitespace lie
    between the heading's ID (and parenthetical) and ``position`` ("TRACT 2: A ...").
    """
    i = bisect_left(index.headings, position)
    if not i:
        return position
    heading = index.headings[i - 1]
    marker = _MARKER.match(index.text, heading)
    if marker is None:
        return position
    skipped = _TRANSPARENT_AFTER_ID.match(index.text, marker.end())
    end = marker.end() if skipped is None else skipped.end()
    gap = _HEADING_GAP.match(index.text, end, position)
    return heading if gap is not None and gap.end() == position else position


def _closing_sentence_end(index: _TextIndex, opening: int) -> int:
    """Return where the sentence closing the description opened at ``opening`` ends.

    After its period when the closing course's sentence ends with one; the next clause
    stop when the description never closes.
    """
    text = index.text
    j = bisect_right(index.closure_ends, opening)
    if j == len(index.closure_ends):
        return index.next_stop(opening)
    closed = index.closure_ends[j]
    end = _sentence_limit(text, closed, len(text))
    return end + 1 if text[end : end + 1] == "." else end


# A sentence introducing the easement's description after its grant sentence ("The
# said easement is bounded and described as follows:", "Said right of way is
# described as follows:", "which easement being more particularly described as").
_EASEMENT_DESCRIPTION_SENTENCE = re.compile(
    r"\s*(?:the\s+)?(?:said|such|this|which)\s+(?:easements?|rights?[\s-]+of[\s-]+way)\b"
    r"[^.;]{0,120}?\bdescribed\b[^.;]{0,60}?[:,.]?\s*",
    re.IGNORECASE,
)


def _grant_takes(
    text: str,
    opener: int,
    description: int,
    after_boundary: bool,
    headings: Sequence[int] = (),
) -> bool:
    """Return whether the grant opened at ``opener`` takes the description at ``description``.

    The one rule deciding whether an easement opener's grant takes the description
    after it, used by every path: easement spans, BEGINNING blocks and tract markers
    (``_easement_lead``), and boundary closures (``_closes_boundary``). Course
    numbering plays no part in it.

    * A grant clause running on into the description (no sentence break, semicolon or
      THENCE between: ``_sentence_break``, ``_OPENER_CLAUSE_BREAK``) takes it ("TOGETHER
      WITH an easement 10 feet wide, BEGINNING ...", "... as follows: PARCEL B: ...").
    * Across that break, wording introducing the description as the easement's takes it
      ("The said easement is bounded and described as follows:").
    * After a closed MAIN or ADDITION boundary (``after_boundary``), a description
      with nothing but punctuation or document structure between it and the grant's
      sentence end is the easement's ("<boundary> TOGETHER WITH an easement for
      ingress and egress.\nBEGINNING ..."): easement land never becomes a fee tract.
      A tract heading at ``description`` (one of ``headings``) is the heading's tract.
    * Before any boundary the grant sentence never takes the description after it
      ("TOGETHER WITH an easement for utilities. BEGINNING ..."): that description
      is the parcel.
    * The parcel's own intro between the grant and the description, or opening it
      ("TOGETHER WITH an easement 10 feet wide ALL THAT CERTAIN lot, ... described as
      follows: BEGINNING ...", "... The land referred to herein is described as
      follows:", ``_parcel_intro_after``), gives the description to the parcel (r58),
      wherever the grant stands.
    """
    intro = _parcel_intro_after(
        text, opener, min(len(text), description + _LABEL_LOOKAHEAD), own_sentence=True
    )
    if intro is not None and intro <= description:
        return False
    limit = min(len(text), description + _OPENING_LOOKAHEAD)
    sentence = _sentence_break(text, opener, limit)
    clause = _OPENER_CLAUSE_BREAK.search(text, opener, description)
    ends = [
        *([sentence] if sentence is not None and sentence < description else []),
        *([clause.start()] if clause is not None else []),
    ]
    if not ends:
        return True
    between = text[min(ends) : description]
    if _EASEMENT_DESCRIPTION_SENTENCE.fullmatch(between.lstrip(_LEAD_IN_PUNCTUATION)):
        return True
    if description in headings or STRUCTURE_BREAK.sub(" ", between).strip(
        _LEAD_IN_PUNCTUATION + "#"
    ):
        return False
    return after_boundary
