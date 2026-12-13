"""Split legal descriptions into tracts.

Detects multi-tract patterns in priority order:
1. Explicit markers: TRACT #N, TRACT A, PARCEL N
2. Multiple BEGINNING...POB blocks (text-pattern based)
3. EXCEPT/ALSO clauses (reuses split_exception_clauses)

An appurtenant easement or right of way described by its own courses ("Together
with an easement ... BEGINNING ...; thence ...") is split from whichever tract
holds it into an EASEMENT tract, so its legs never join a parcel boundary.

Classification keeps three invariants, whatever the wording:

* INV-1: the first described parcel, and any description before a closed MAIN
  boundary, is never an EASEMENT or EXCEPTION because of its own preamble (SUBJECT
  TO / TOGETHER WITH / EXCEPTING recitals before it). Two explicit signals are kept:
  an EXCEPT lead taking its exception from lands described later
  (``_FROM_LANDS_DESCRIBED_LATER``) when a separate description does follow
  (``_described_after``; with none, the lead is the sole description's preamble, such
  as a mineral reservation), and an easement deed whose document opens with
  its own grant (``_is_easement_deed_grant``). A deed title alone ("GRANT OF
  EASEMENT") is not recognised. A recital is a preamble only when it does not
  introduce the description: a description introduced by an EXCEPT / LESS / SAVE /
  RESERVING lead (or "Excepted from the above is", "There is excepted",
  ``_EXCEPTED_LEAD``) or a grant of one easement (an opener, or ``_OBJECT_GRANT``: "An
  easement for ingress and egress described as follows:", "GRANTOR grants unto
  GRANTEE a perpetual easement over the following described land:") whose own
  clause runs on into it is that lead's EXCEPTION or EASEMENT, even as the only
  traverse (``_introduced_role``, ``_lead_introduces``); such a document is an
  easement deed. The parcel keeps the description only when its own intro follows
  the lead ("ALL THAT CERTAIN lot, EXCEPTING the mineral rights, bounded and described
  as follows:", "..., said lot being described as follows:") or the lead recites
  rights ("the mineral rights", "the rights of way of record", "SUBJECT TO the right
  of way of Main Street"); a lead taking land or granting one easement that runs on
  to the description after the parcel's intro ("ALL THAT CERTAIN lot known as Lot 5,
  EXCEPTING THEREFROM a strip 10 feet wide along Main Street: BEGINNING") claims it
  too, and two claims fail closed (r58).
* INV-2: only a description after a closed MAIN (or ADDITION) boundary is typed
  EASEMENT (by the grant rule, ``_grant_takes``) or EXCEPTION (by an EXCEPT lead
  introducing it), besides a description its lead introduces (INV-1). An EXCEPT
  inside a description still open keeps typing the description it introduces
  (``_except_may_type``): it is no preamble, and joining the exception's courses to
  the boundary would invent boundary courses. An easement clause whose courses are no
  traverse (one course not closing) is noted, never a description.
* INV-3: whether a boundary closed is decided from the parser's own course reading
  (``_course_count``: THENCE courses and enumerated course lists), never from THENCE
  words alone; a separate description after a closure is a traverse, never a tie line.

Each segment also records its role basis (``split_into_tracts_with_basis``). The certain
bases are allow-listed (r59), never decided by a deny-list of role wording:
"heading" for a TRACT/PARCEL heading typed MAIN or ADDITION whose plain label is
followed by nothing or the parcel's own intro, with only harmless sentences before it
(``_sentence_role``: no role wording, generic or rights recitals, or a recital about the
previous parcel when the parcel's own intro follows) and no role statement after the
last description (``_heading_basis``); "single" for a deed's only MAIN description when
nothing that introduces, titles or follows it names a role outside those recitals and
the parcel's own intro sentence (``sole_description_basis``, decided by
``extract_calls``); "inferred" for every other role, decided by the wording rules above
(or assumed from position). The rules are heuristics, so a deed with any inferred role,
a single description's included, is never eligible for verified export
(``mp_models.roles_need_review``, fail closed).
"""

from __future__ import annotations

import re

import structlog
from mp_models import TractType, is_boundary_tract

from .easement_spans import _COURSE_RESUMES as _COURSE_RESUMES
from .easement_spans import _EASEMENT_CLAUSE_BREAK as _EASEMENT_CLAUSE_BREAK
from .easement_spans import _described_after as _described_after
from .easement_spans import _easement_lead as _easement_lead
from .easement_spans import _except_lead as _except_lead
from .easement_spans import _except_may_type as _except_may_type
from .easement_spans import _excepts_from_later_description as _excepts_from_later_description
from .easement_spans import _inside_open_course as _inside_open_course
from .easement_spans import _separate_easements as _separate_easements
from .easement_spans import _tract_type_at as _tract_type_at
from .easement_spans import easement_clause_spans as easement_clause_spans
from .easement_spans import easement_description_spans as easement_description_spans
from .easement_spans import stated_clause_end as stated_clause_end
from .easement_spans import stated_exception_spans as stated_exception_spans
from .metadata import CLOSING_ALONG_WITH, split_exception_clauses
from .role_basis import _BACK_REFERENCE as _BACK_REFERENCE
from .role_basis import _FORWARD_REFERENCE as _FORWARD_REFERENCE
from .role_basis import _GENERIC_VERB as _GENERIC_VERB
from .role_basis import _INTRO_PHRASE as _INTRO_PHRASE
from .role_basis import _LOCATED_NOUN as _LOCATED_NOUN
from .role_basis import _OWN_PARCEL_LEAD as _OWN_PARCEL_LEAD
from .role_basis import _PLAIN_LABEL_END as _PLAIN_LABEL_END
from .role_basis import _RECITAL_VERB as _RECITAL_VERB
from .role_basis import _ROLE_NOUN as _ROLE_NOUN
from .role_basis import _ROLE_WORD as _ROLE_WORD
from .role_basis import _STRIP_LABEL as _STRIP_LABEL
from .role_basis import _closure_after as _closure_after
from .role_basis import _heading_basis as _heading_basis
from .role_basis import _inferred as _inferred
from .role_basis import _introduces_parcel as _introduces_parcel
from .role_basis import _only_generic as _only_generic
from .role_basis import _own_parcel_lead as _own_parcel_lead
from .role_basis import _rights_recital_spans as _rights_recital_spans
from .role_basis import _role_words as _role_words
from .role_basis import _sentence_role as _sentence_role
from .role_basis import _sentence_spans as _sentence_spans
from .role_basis import _states_role_after as _states_role_after
from .role_basis import sole_description_basis as sole_description_basis
from .tract_grammar import _ADDITION_START as _ADDITION_START
from .tract_grammar import _BEING_RECITAL as _BEING_RECITAL
from .tract_grammar import _COLON_DESCRIPTION as _COLON_DESCRIPTION
from .tract_grammar import _DESCRIPTION_INTRO as _DESCRIPTION_INTRO
from .tract_grammar import _EASEMENT_DETERMINER as _EASEMENT_DETERMINER
from .tract_grammar import _EASEMENT_GRANTEE as _EASEMENT_GRANTEE
from .tract_grammar import _EASEMENT_INTEREST as _EASEMENT_INTEREST
from .tract_grammar import _EASEMENT_MODIFIER as _EASEMENT_MODIFIER
from .tract_grammar import _EASEMENT_NOUN as _EASEMENT_NOUN
from .tract_grammar import _EASEMENT_OPENER as _EASEMENT_OPENER
from .tract_grammar import _EASEMENT_PARTY as _EASEMENT_PARTY
from .tract_grammar import _EASEMENT_SUCCESSORS as _EASEMENT_SUCCESSORS
from .tract_grammar import _EASEMENT_WORD as _EASEMENT_WORD
from .tract_grammar import _EXCEPTED_LEAD as _EXCEPTED_LEAD
from .tract_grammar import _EXCLUDING_LEAD as _EXCLUDING_LEAD
from .tract_grammar import _FROM_LANDS_DESCRIBED_LATER as _FROM_LANDS_DESCRIBED_LATER
from .tract_grammar import _GRANT_VERB as _GRANT_VERB
from .tract_grammar import _GRANT_VERB_GRANTEE as _GRANT_VERB_GRANTEE
from .tract_grammar import _JOINED_LEAD as _JOINED_LEAD
from .tract_grammar import _LAND_NOUN as _LAND_NOUN
from .tract_grammar import _LEAD_ALONE as _LEAD_ALONE
from .tract_grammar import _LOCATING_BEFORE as _LOCATING_BEFORE
from .tract_grammar import _NAMED_PARCEL_DESCRIBED as _NAMED_PARCEL_DESCRIBED
from .tract_grammar import _NO_DESCRIPTION as _NO_DESCRIPTION
from .tract_grammar import _NOT_AREA as _NOT_AREA
from .tract_grammar import _OBJECT_DESCRIBED as _OBJECT_DESCRIBED
from .tract_grammar import _OBJECT_GRANT as _OBJECT_GRANT
from .tract_grammar import _OF_RECORD as _OF_RECORD
from .tract_grammar import _OPENER_CLAUSE_BREAK as _OPENER_CLAUSE_BREAK
from .tract_grammar import _OPENING_WORD as _OPENING_WORD
from .tract_grammar import _PARCEL_INTRO as _PARCEL_INTRO
from .tract_grammar import _PARCEL_LAND_LEAD as _PARCEL_LAND_LEAD
from .tract_grammar import _PLURAL_EASEMENT_END as _PLURAL_EASEMENT_END
from .tract_grammar import _PRECEDING_EXCEPT as _PRECEDING_EXCEPT
from .tract_grammar import _RECITAL_CLAUSE_END as _RECITAL_CLAUSE_END
from .tract_grammar import _RECITAL_WINDOW as _RECITAL_WINDOW
from .tract_grammar import _RIGHTS_RECITAL as _RIGHTS_RECITAL
from .tract_grammar import _SPECIFIC_EASEMENT as _SPECIFIC_EASEMENT
from .tract_grammar import _STATED_EXCEPT_LEAD as _STATED_EXCEPT_LEAD
from .tract_grammar import _STREET_RIGHT_OF_WAY as _STREET_RIGHT_OF_WAY
from .tract_grammar import _TAKING_LEAD as _TAKING_LEAD
from .tract_grammar import EASEMENT_LABEL as EASEMENT_LABEL
from .tract_grammar import _after_joined_lead as _after_joined_lead
from .tract_grammar import _is_generic_encumbrance as _is_generic_encumbrance
from .tract_grammar import _names_specific_easement as _names_specific_easement
from .tract_grammar import _parcel_lead_between as _parcel_lead_between
from .tract_grammar import _rights_recital as _rights_recital
from .tract_index import _BEFORE_FIRST_WORDS as _BEFORE_FIRST_WORDS
from .tract_index import _EASEMENT_DESCRIPTION_SENTENCE as _EASEMENT_DESCRIPTION_SENTENCE
from .tract_index import _FROM_BEFORE as _FROM_BEFORE
from .tract_index import _HEADING_GAP as _HEADING_GAP
from .tract_index import _OBJECT_PHRASE_END as _OBJECT_PHRASE_END
from .tract_index import _REFERS_BACK as _REFERS_BACK
from .tract_index import _TOGETHER_WITH as _TOGETHER_WITH
from .tract_index import _TRUE_BEFORE as _TRUE_BEFORE
from .tract_index import _closes_boundary as _closes_boundary
from .tract_index import _closing_sentence_end as _closing_sentence_end
from .tract_index import _Closure as _Closure
from .tract_index import _course_closures as _course_closures
from .tract_index import _described_ends as _described_ends
from .tract_index import _easement_spans as _easement_spans
from .tract_index import _grant_takes as _grant_takes
from .tract_index import _heading_before as _heading_before
from .tract_index import _index as _index
from .tract_index import _introduced_role as _introduced_role
from .tract_index import _is_easement_deed_grant as _is_easement_deed_grant
from .tract_index import _last_closure_end as _last_closure_end
from .tract_index import _lead_introduces as _lead_introduces
from .tract_index import _parcel_intro_after as _parcel_intro_after
from .tract_index import _starts_clause as _starts_clause
from .tract_index import _TextIndex as _TextIndex
from .tract_index import _traverses_after as _traverses_after
from .tract_markers import _BEGINNING_PATTERN as _BEGINNING_PATTERN
from .tract_markers import _BOUNDARY_COURSES as _BOUNDARY_COURSES
from .tract_markers import _CLAUSE_KEYWORD as _CLAUSE_KEYWORD
from .tract_markers import _COMMENCING as _COMMENCING
from .tract_markers import _COMPLETE_COURSE as _COMPLETE_COURSE
from .tract_markers import _COURSE_DISTANCE as _COURSE_DISTANCE
from .tract_markers import _COURSE_ENUMERATOR as _COURSE_ENUMERATOR
from .tract_markers import _COURSE_TEXT as _COURSE_TEXT
from .tract_markers import _COURSE_WORD as _COURSE_WORD
from .tract_markers import _DESCRIPTION_OPENER as _DESCRIPTION_OPENER
from .tract_markers import _DESCRIPTION_OPENING as _DESCRIPTION_OPENING
from .tract_markers import _ENUMERATOR_BEFORE_PERIOD as _ENUMERATOR_BEFORE_PERIOD
from .tract_markers import _HEADING_POSITION_BREAKS as _HEADING_POSITION_BREAKS
from .tract_markers import _LABEL_LOOKAHEAD as _LABEL_LOOKAHEAD
from .tract_markers import _LEAD_IN_PUNCTUATION as _LEAD_IN_PUNCTUATION
from .tract_markers import _LINE_CONTINUES as _LINE_CONTINUES
from .tract_markers import _LINE_DESCRIPTION as _LINE_DESCRIPTION
from .tract_markers import _MARKDOWN_HEADING_PREFIX as _MARKDOWN_HEADING_PREFIX
from .tract_markers import _MARKER as _MARKER
from .tract_markers import _OPENING_LOOKAHEAD as _OPENING_LOOKAHEAD
from .tract_markers import _POB_CLOSE_PATTERN as _POB_CLOSE_PATTERN
from .tract_markers import _POB_CONTINUES as _POB_CONTINUES
from .tract_markers import _POB_REACHED as _POB_REACHED
from .tract_markers import _REACHED_BEFORE as _REACHED_BEFORE
from .tract_markers import _RECITAL_CONVEYANCE as _RECITAL_CONVEYANCE
from .tract_markers import _RECITAL_OPENER as _RECITAL_OPENER
from .tract_markers import _REFERENCE_AFTER_ID as _REFERENCE_AFTER_ID
from .tract_markers import _REFERENCE_WORD_BEFORE as _REFERENCE_WORD_BEFORE
from .tract_markers import _SCHEDULE_MARKER as _SCHEDULE_MARKER
from .tract_markers import _STRONG_TERMINATOR as _STRONG_TERMINATOR
from .tract_markers import _THENCE_COURSE as _THENCE_COURSE
from .tract_markers import _THENCE_WORD as _THENCE_WORD
from .tract_markers import _TIE_BOUNDARY_COURSES as _TIE_BOUNDARY_COURSES
from .tract_markers import _TRANSPARENT_AFTER_ID as _TRANSPARENT_AFTER_ID
from .tract_markers import _TRAVERSE_WORDING as _TRAVERSE_WORDING
from .tract_markers import _UPPERCASE_REFERENCE_AFTER_ID as _UPPERCASE_REFERENCE_AFTER_ID
from .tract_markers import _WEAK_TERMINATOR as _WEAK_TERMINATOR
from .tract_markers import UNLABELLED_TRACT_LABEL as UNLABELLED_TRACT_LABEL
from .tract_markers import BasedSegment as BasedSegment
from .tract_markers import _after_boundary as _after_boundary
from .tract_markers import _beginning_starts as _beginning_starts
from .tract_markers import _course_count as _course_count
from .tract_markers import _describes_traverse as _describes_traverse
from .tract_markers import _inside_open_description as _inside_open_description
from .tract_markers import _is_heading_marker as _is_heading_marker
from .tract_markers import _is_title_recital as _is_title_recital
from .tract_markers import _label_key as _label_key
from .tract_markers import _opener_start as _opener_start
from .tract_markers import _opening_after as _opening_after
from .tract_markers import _opens_description_before_course as _opens_description_before_course
from .tract_markers import _sentence_break as _sentence_break
from .tract_markers import _sentence_limit as _sentence_limit
from .tract_markers import _sentence_start as _sentence_start
from .tract_markers import find_tract_markers as find_tract_markers

logger = structlog.get_logger(__name__)


def split_on_markers(
    text: str,
    markers: list[tuple[int, str, str]],
) -> list[tuple[str, str, TractType]]:
    """Split text on explicit markers.

    Inspects text preceding each marker to detect EXCEPT/ALSO keywords
    and assign the correct TractType.
    """
    return [segment[:3] for segment in _split_on_markers(text, markers)]


def _split_on_markers(
    text: str, markers: list[tuple[int, str, str]]
) -> list[tuple[str, str, TractType, int]]:
    """``split_on_markers`` with the position of each segment's marker (0 for text before
    the first marker)."""
    result: list[tuple[str, str, TractType, int]] = []
    recitals: list[tuple[str, str, TractType, int]] = []
    # A tract introduced by an EXCEPT lead ("EXCEPTING THEREFROM the following
    # described parcel: PARCEL A: ...") or by the grant of one easement whose own clause
    # introduces it ("subject to the following easement: PARCEL B: ...", r58) starts at
    # its lead: the lead types it and is never left on the tract before it.
    index = _index(text)
    starts: list[int] = []
    for i, (pos, _, _) in enumerate(markers):
        floor = markers[i - 1][0] if i else 0
        lead = _except_lead(text, pos, floor)
        if lead is None:
            found = index.introduced(pos, floor)
            lead = found[0] if found is not None and found[1] == TractType.EASEMENT else None
        starts.append(pos if lead is None else lead)

    # Boundary calls before the first marker belong to a tract whose heading was
    # not found (e.g. lost by OCR). Keep them under a neutral label; recitals
    # and headers without calls are still dropped.
    if markers and starts[0] > 0:
        pre_text = text[: starts[0]].strip()
        if not _THENCE_COURSE.search(pre_text):
            if re.search(r"\bTHENCE\b", pre_text, re.IGNORECASE):
                logger.warning(
                    "Dropping text before first tract marker: THENCE without a recognised course",
                    preview=pre_text[:120],
                    characters=len(pre_text),
                )
        else:
            logger.warning(
                "Tract heading not found before first marker; keeping leading text as unlabelled tract",
                preview=pre_text[:120],
                characters=len(pre_text),
            )
            result.append((pre_text, UNLABELLED_TRACT_LABEL, TractType.MAIN, 0))

    for i, (pos, label, _kind) in enumerate(markers):
        end = starts[i + 1] if i + 1 < len(markers) else len(text)
        segment = text[starts[i] : end].strip()

        # Check preceding text for easement/EXCEPT/ALSO wording to assign the TractType
        tract_type = _tract_type_at(text, pos, markers[i - 1][0] if i else 0)
        if is_boundary_tract(tract_type):
            # A lead in the heading's own text introducing its description ("TRACT 2: A
            # non-exclusive easement ... described as follows:") types it (r58).
            opening = _opening_after(text, pos, end)
            found = None if opening is None else index.introduced(opening, pos)
            if found is not None:
                tract_type = found[1]

        # A title recital is never a tract of its own; it is resolved after all
        # descriptions are known (a same-label description may follow it).
        if _is_title_recital(segment):
            recitals.append((segment, label, tract_type, pos))
            continue

        # A repeated label whose segment has no calls is prose about an earlier
        # tract (area, exception recital), not a new tract: fold it back.
        if not (_BEGINNING_PATTERN.search(segment) or _THENCE_COURSE.search(segment)):
            earlier = next(
                (j for j, r in enumerate(result) if _label_key(r[1]) == _label_key(label)), None
            )
            if earlier is not None:
                prev_text, prev_label, prev_type, prev_pos = result[earlier]
                result[earlier] = (
                    (prev_text + " " + segment).strip(),
                    prev_label,
                    prev_type,
                    prev_pos,
                )
                continue

        result.append((segment, label, tract_type, pos))

    described = bool(result)
    for segment, label, tract_type, pos in recitals:
        same = next(
            (j for j, r in enumerate(result) if _label_key(r[1]) == _label_key(label)), None
        )
        if same is not None:
            prev_text, prev_label, prev_type, prev_pos = result[same]
            result[same] = ((prev_text + " " + segment).strip(), prev_label, prev_type, prev_pos)
        elif described:
            # No described tract carries this label (e.g. its heading was OCR-garbled):
            # the recital has no calls, so it is dropped rather than made a tract.
            logger.warning(
                "Dropping title recital whose label matches no described tract",
                label=label,
                preview=segment[:120],
            )
        else:
            result.append((segment, label, tract_type, pos))
    return result


def split_complete_descriptions(text: str) -> list[str]:
    """Split text holding complete descriptions in sequence.

    "...to the point of beginning. Combined Legal Description: ... Commencing at ..." opens
    another description once the previous one has closed at its point of beginning (a point
    of beginning followed by THENCE is a tie, not a closure). An excepted, added or easement
    parcel ("..., EXCEPT ... beginning at ...") stays with its description.
    """
    parts: list[str] = []
    start = 0
    # The first description runs from the text's start (it may open with assessor wording,
    # "BEG N89DEG ..."); every later one opens with BEGINNING/COMMENCING at.
    anchor = 0
    while first_thence := _THENCE_WORD.search(text, anchor):
        close = next(
            (
                mention
                for mention in _POB_CLOSE_PATTERN.finditer(text, first_thence.end())
                if not _POB_CONTINUES.match(text, mention.end())
            ),
            None,
        )
        if close is None:
            break
        following = _DESCRIPTION_OPENING.search(text, close.end())
        # A later opening with no courses after it ("... Beginning at a point in the line
        # of Lot 10, said point being ...") is a recital, not another description.
        if following is None or not _THENCE_WORD.search(text, following.end()):
            break
        between = text[close.end() : following.start()]
        if _THENCE_WORD.search(between):
            break
        # Wording taking, granting or reciting land between them ("SUBJECT to the right of
        # way over the following:") ties the next description to this one.
        if not (_CLAUSE_KEYWORD.search(between) or _ROLE_WORD.search(between)):
            parts.append(text[start : close.end()])
            start = close.end()
        anchor = following.end()
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


def find_beginning_blocks(text: str) -> list[tuple[int, int]]:
    """Find BEGINNING...POB blocks.

    A block closes at the first point-of-beginning mention after its first
    THENCE that no further THENCE follows: preamble wording ("said point of
    beginning being distant ...", "from said point of beginning running thence")
    and a tie to the point of beginning ("to a point and place of beginning,
    thence; (1) ...") are not closures. ';'-separated wording after the closure that
    is the closing course's own ("; passing a monument at 30 feet") stays in the block
    (``closing_tail_end``).

    Returns: list of (start, end) positions
    """
    blocks: list[tuple[int, int]] = []
    for m in _beginning_starts(text):
        # The block's courses start at its first THENCE; a closure precedes none.
        first_thence = _THENCE_WORD.search(text, m.end())
        if not first_thence:
            logger.warning(
                "BEGINNING block without THENCE calls",
                position=m.start(),
                preview=text[m.start() : m.start() + 80],
            )
            continue
        close = next(
            (
                mention
                for mention in _POB_CLOSE_PATTERN.finditer(text, first_thence.end())
                if not _POB_CONTINUES.match(text, mention.end())
            ),
            None,
        )
        if not close:
            logger.warning(
                "BEGINNING block without matching POB closure",
                position=m.start(),
                preview=text[m.start() : m.start() + 80],
            )
            continue

        # Ensure no intervening BEGINNING between this one and its POB
        intervening = _beginning_starts(text[m.end() : close.start()])
        if intervening:
            logger.warning(
                "BEGINNING block has an intervening BEGINNING before its POB; "
                "its text is kept by split_into_tracts if it holds courses",
                position=m.start(),
                preview=text[m.start() : m.start() + 120],
            )
            continue

        # ';'-separated wording after the closure is the closing course's own.
        brk = _CLAUSE_BREAK_CHARACTER.search(text, close.end())
        end = close.end()
        if brk is not None and text[brk.start()] == ";":
            tail = closing_tail_end(text, brk.start())
            if tail > brk.start():
                end = tail
        blocks.append((m.start(), end))
    return blocks


# The first clause break after a closure.
_CLAUSE_BREAK_CHARACTER = re.compile(r"[;.]")
# A ';'-separated clause after a closing course that is no wording of that course: a
# later clause, a deed clause, a heading or another description.
_CLAUSE_AFTER_CLOSING = re.compile(
    r"\s*(?:(?:AND|BUT)\s+)?(?:ALSO|INCLUDING|(?:LESS|SAVE)\s+AND|EXCEPT\w*|TRACTS?|PARCELS?|LOTS?"
    r"|TOGETHER|SUBJECT|UNDER|RESERVING|BEING|CONTAINING|BEGINNING|COMMENCING|POINT|PLACE|POB"
    r"|THE\s+ABOVE|SAID\s+PREMISES)\b"
    # "along with" opening the wording is conveyancing, not adjoiner wording, unless
    # it names a line or lands.
    rf"|\s*{CLOSING_ALONG_WITH}",
    re.IGNORECASE,
)


def closing_tail_end(text: str, end: int) -> int:
    """Return where the closing course's ';'-separated wording starting at ``end`` ends.

    ``end`` is where the closing course's clause ends (its first semicolon or
    sentence end after the point of beginning). Wording after a semicolon there
    ("... to the point of beginning; passing a monument at 30 feet.", "...; along the
    line of Smith.") belongs to the closing course, as it would to any course: it is
    read by the course's clause (``extract_course_clause``: a passing call is noted,
    adjoiner wording fails the course closed), never dropped. It runs to the sentence
    end; a clause stating a course, a THENCE, a heading, an easement or another clause
    (``_CLAUSE_AFTER_CLOSING``) ends it. Returns the position of the semicolon or
    sentence end closing the attached wording (``end`` when none is attached).
    """
    while end < len(text) and text[end] == ";":
        semicolon = text.find(";", end + 1)
        sentence_end = _sentence_break(text, end + 1, len(text) if semicolon < 0 else semicolon)
        piece_end = (
            sentence_end if sentence_end is not None else len(text) if semicolon < 0 else semicolon
        )
        piece = text[end + 1 : piece_end]
        if (
            not piece.strip()
            or _CLAUSE_AFTER_CLOSING.match(piece)
            or _TRAVERSE_WORDING.search(piece)
            or _EASEMENT_OPENER.search(piece)
            or find_tract_markers(piece)
        ):
            break
        end = piece_end
    return end


def _with_unassigned_course_text(
    blocks: list[tuple[int, int]], text: str
) -> list[tuple[int, int, TractType | None, int]]:
    """Return blocks plus any text between or around them that holds courses.

    Each entry is (start, end, kind, typed_at): kind None for a BEGINNING block,
    EASEMENT for an easement description, MAIN for other course text; typed_at is
    where the wording that types a block ends (its BEGINNING). Course text outside
    every block (an unclosed description, a block dropped for an intervening
    BEGINNING) is kept as its own span so it is never silently lost; text without a
    course (schedule headings, recitals) is still dropped. When a gap's only courses
    are easement descriptions, each is its own span and the wording left after the
    last ("ALSO all that lot") is the following block's lead-in, never a tract.
    """
    spans: list[tuple[int, int, TractType | None, int]] = []
    easements = easement_description_spans(text)

    def keep_gap(start: int, end: int, before_block: bool) -> int | None:
        """Keep the gap's course text; return the following block's lead-in start."""
        gap = text[start:end]
        if not _THENCE_COURSE.search(gap):
            return None
        inside = [(s, e) for s, e in easements if start <= s and e <= end]
        remainder = gap
        for s, e in inside:
            remainder = remainder[: s - start] + " " * (e - s) + remainder[e - start :]
        if inside and not _THENCE_COURSE.search(remainder):
            spans.extend((s, e, TractType.EASEMENT, s) for s, e in inside)
            tail = inside[-1][1]
            while tail < end and text[tail] in _LEAD_IN_PUNCTUATION:
                tail += 1
            return tail if before_block and tail < end else None
        logger.warning(
            "Course text outside every BEGINNING block; keeping it as an unlabelled tract",
            position=start,
            preview=gap.strip()[:120],
            characters=len(gap.strip()),
        )
        spans.append((start, end, TractType.MAIN, start))
        return None

    cursor = 0
    for start, end in blocks:
        lead_in = keep_gap(cursor, start, before_block=True)
        spans.append((start if lead_in is None else lead_in, end, None, start))
        cursor = end
    keep_gap(cursor, len(text), before_block=False)
    return spans


def label_beginning_blocks(
    blocks: list[tuple[int, int]],
    text: str,
) -> list[tuple[str, str, TractType]]:
    """Label multiple BEGINNING blocks as tracts.

    Inspects the text preceding each block to detect ALSO/EXCEPT keywords
    and assign the correct TractType. Course text outside every block is kept
    under the unlabelled-tract label (numbered when there is more than one); an
    easement description between blocks is an easement tract.
    """
    result: list[tuple[str, str, TractType]] = []
    main_count = 0
    exception_count = 0
    addition_count = 0
    unlabelled_count = 0

    floor = 0
    for start, end, kind, typed_at in _with_unassigned_course_text(blocks, text):
        segment = text[start:end].strip()
        previous_end, floor = floor, end
        if kind == TractType.EASEMENT:
            # Numbered with every other easement by _separate_easements.
            result.append((segment, EASEMENT_LABEL, TractType.EASEMENT))
            continue
        if kind is not None:
            unlabelled_count += 1
            label = UNLABELLED_TRACT_LABEL
            if unlabelled_count > 1:
                label = f"{UNLABELLED_TRACT_LABEL} {unlabelled_count}"
            result.append((segment, label, TractType.MAIN))
            continue

        # Check text before this block (and its lead-in) for easement/EXCEPT/ALSO wording
        tract_type = _tract_type_at(text, typed_at, previous_end)
        if tract_type == TractType.EASEMENT:
            # The easement's tract keeps its grant wording and its sentence's period
            # (as when it is set aside from one description); numbered with every
            # other easement by _separate_easements.
            lead = _easement_lead(text, typed_at, previous_end)
            stop = end + 1 if text[end : end + 1] == "." else end
            segment = text[start if lead is None else min(lead, start) : stop].strip()
            label = EASEMENT_LABEL
        elif tract_type == TractType.EXCEPTION:
            exception_count += 1
            label = f"Exception {exception_count}"
        elif tract_type == TractType.ADDITION:
            addition_count += 1
            label = f"Addition {addition_count}"
        else:
            main_count += 1
            label = f"Tract {main_count}"

        result.append((segment, label, tract_type))

    return result


def split_into_tracts(text: str) -> list[tuple[str, str, TractType]]:
    """Split legal description text into tract segments.

    Detection priority:
    1. Explicit TRACT/PARCEL markers
    2. Multiple BEGINNING blocks
    3. EXCEPT/ALSO clauses (fallback)

    An easement described by its own courses is then split from the tract holding
    it into an EASEMENT tract ("Easement N").

    Returns: list of (tract_text, label, tract_type)
    """
    return [segment[:3] for segment in split_into_tracts_with_basis(text)]


def split_into_tracts_with_basis(text: str, unblanked: str | None = None) -> list[BasedSegment]:
    """``split_into_tracts`` with each segment's role basis.

    "heading" when an explicit TRACT/PARCEL heading (``find_tract_markers``) starts a
    MAIN or ADDITION segment and the wording around it is allow-listed
    (``_heading_basis``); every other role is "inferred" from wording or position. (A
    deed's sole MAIN description is "single" when ``sole_description_basis`` allows it,
    decided by ``extract_calls`` once segments without calls are dropped.)
    ``unblanked`` is ``text`` before wording was set aside (blanked to spaces, offsets
    kept): the wording around a heading is read there.

    Returns: list of (tract_text, label, tract_type, role_basis)
    """
    # The text's clause structure is built once and passed to every step (r58).
    index = _index(text)
    source = text if unblanked is None or len(unblanked) != len(text) else unblanked
    return _separate_easements(_split_tract_segments(index, source), {text: index})


def _split_tract_segments(index: _TextIndex, source: str | None = None) -> list[BasedSegment]:
    """Split ``index.text`` by markers, BEGINNING blocks or EXCEPT/ALSO clauses.

    ``source`` is the text before wording was set aside (``_heading_basis``).
    """
    text = index.text
    # 1. Try explicit TRACT/PARCEL markers
    markers = find_tract_markers(text)
    if markers:
        positions = [position for position, _, _ in markers]
        segments: list[BasedSegment] = []
        for segment, label, tract_type, position in _split_on_markers(text, markers):
            basis = _heading_basis(
                index, label, tract_type, position, positions, text if source is None else source
            )
            # A further description under the same heading has no heading of its own.
            for number, description in enumerate(split_complete_descriptions(segment), start=1):
                if number == 1:
                    segments.append((description, label, tract_type, basis))
                else:
                    segments.append(
                        (description, f"{label}, description {number}", tract_type, "inferred")
                    )
        return segments

    # 2. Try multiple BEGINNING blocks
    blocks = find_beginning_blocks(text)
    if len(blocks) > 1:
        return _inferred(label_beginning_blocks(blocks, text))

    # 3. Complete descriptions in sequence that are not both BEGINNING blocks ("BEG
    # N89DEG ... to the point of beginning ... And 10M6B1A1 THAT PART ... DESCRIBED AS
    # BEGINNING AT ...").
    descriptions = split_complete_descriptions(text)
    if len(descriptions) > 1:
        return [
            (segment, f"Tract {number}" if label == "Tract 1" else label, tract_type, "inferred")
            for number, description in enumerate(descriptions, start=1)
            for segment, label, tract_type, _basis in _split_tract_segments(
                _index(description), None
            )
        ]

    # Easements are separated before clause splitting, which would cut an "ALSO an
    # easement ..." opener off its description.
    separated = _separate_easements([(text, "Tract 1", TractType.MAIN, "inferred")], {text: index})
    if len(separated) > 1:
        easements = [segment for segment in separated if segment[2] == TractType.EASEMENT]
        parcel = [segment[0] for segment in separated if segment[2] != TractType.EASEMENT]
        # An easement deed's grant words or title left with no course and naming no land
        # ("GRANTOR hereby grants and conveys unto GRANTEE") describe no tract. A parcel
        # named by reference only stays a tract (strict extraction refuses it).
        if not parcel or not (_COURSE_TEXT.search(parcel[0]) or _LAND_NOUN.search(parcel[0])):
            return easements
        return _inferred(_split_clauses(parcel[0])) + easements
    return _inferred(_split_clauses(text, index))


def split_boundary_clauses(text: str) -> list[tuple[str, bool]]:
    """Return ``split_exception_clauses(text)`` with preamble exceptions kept on the parcel.

    An EXCEPT clause whose lead may not type a description (``_except_may_type``:
    before the first description, or after a tie or recital with no closed boundary)
    is the first description's preamble ("ALL THAT tract, EXCEPTING AND RESERVING the
    oil and gas rights, BEGINNING ..."): it never makes that description an exception
    (INV-1). Its wording, lead included, is joined to the clause before it, unless its
    lead takes the exception from lands described later and a separate description
    does follow (``_excepts_from_later_description``), or its own clause introduces the
    clause's description (``_introduced_role``: "EXCEPTING THEREFROM the following
    described parcel: BEGINNING ..."). A text whose one description a LESS / SAVE /
    RESERVING lead introduces (no EXCEPT to split on) is one exception clause.
    """
    return _boundary_clauses(_index(text))


def _lone_rights_preamble(index: _TextIndex) -> bool:
    """Return whether a text opening with an EXCEPT lead opens with a rights recital.

    "EXCEPTING AND RESERVING all oil, gas and mineral rights. BEGINNING ..." (r59): the
    lead recites rights (``_rights_recital``), may not type the description after it
    (``_except_may_type``: nothing is described before it) and does not introduce it, so
    it is the description's preamble (INV-1) and the description is the parcel. Every
    course was read as an exception before, so no traverse was computable. A lead taking
    land ("LESS AND EXCEPT any portion thereof conveyed to the State.") stays an exception
    clause (fail closed).
    """
    text = index.text
    opening = _opening_after(text, 0)
    lead = None if opening is None else _STATED_EXCEPT_LEAD.search(text, 0, opening)
    if opening is None or lead is None:
        return False
    own_end = _sentence_limit(text, lead.end(), opening)
    return (
        _rights_recital(text, lead.start(), lead.end(), own_end)
        and not _except_may_type(index, lead.start())
        and index.introduced(opening) is None
    )


def _boundary_clauses(index: _TextIndex) -> list[tuple[str, bool]]:
    """``split_boundary_clauses`` of ``index.text``, with its clause structure built."""
    text = index.text
    clauses = split_exception_clauses(text)
    if len(clauses) < 2:
        if clauses and clauses[0][1]:
            # A lone exception clause: the text opens with its EXCEPT lead.
            return [(clauses[0][0], not _lone_rights_preamble(index))]
        if clauses and index.text_role == TractType.EXCEPTION:
            return [(clauses[0][0], True)]
        return clauses
    # (start, end, is_exception) of each clause in ``text``, in order.
    spans: list[tuple[int, int, bool]] = []
    # Where a recital before the first kept clause starts (it joins that clause).
    pending: int | None = None
    cursor = 0
    for clause, is_exception in clauses:
        start = text.find(clause, cursor)
        if start < 0:
            return clauses
        previous_end, cursor = cursor, start + len(clause)
        leads = list(_PRECEDING_EXCEPT.finditer(text, previous_end, start))
        lead = leads[-1].start() if leads else start
        opening = _opening_after(text, start, cursor)
        # The clause split cuts a lead in two ("SAVE AND | EXCEPT"): its whole wording
        # may introduce the clause's description.
        floor = min(
            (s for s, e in index.taking if s < previous_end and lead < e), default=previous_end
        )
        preamble = (
            is_exception
            and not _except_may_type(index, lead)
            and not _excepts_from_later_description(index, lead, cursor, start)
            and (opening is None or index.introduced(opening, floor) is None)
        )
        if preamble:
            if spans:
                first, _, kind = spans.pop()
                spans.append((first, cursor, kind))
            else:
                spans.append((0, cursor, False))
                pending = None
            continue
        # A course-free BEING recital split off by ALSO / INCLUDING ("ALSO BEING known
        # as Block 91 Lot 32 ...", "Also being the same premises ...") describes no land:
        # it stays with the clause before it (or the first clause after it). Any THENCE,
        # course or BEGINNING / COMMENCING word keeps the clause (an OCR-scrambled
        # description is never folded away).
        if (
            not is_exception
            and _BEING_RECITAL.match(text, start)
            and not _TRAVERSE_WORDING.search(text, start, cursor)
            and not _OPENING_WORD.search(text, start, cursor)
        ):
            if spans:
                first, _, kind = spans.pop()
                spans.append((first, cursor, kind))
            elif pending is None:
                pending = start
            continue
        spans.append((start if pending is None else pending, cursor, is_exception))
        pending = None
    if pending is not None:
        spans.append((pending, cursor, False))
    return [(text[start:end].strip(), kind) for start, end, kind in spans]


def _split_clauses(text: str, index: _TextIndex | None = None) -> list[tuple[str, str, TractType]]:
    """Split ``text`` by EXCEPT/ALSO clauses, or keep it as one tract.

    ``index`` is the text's clause structure when already built.
    """
    index = _index(text) if index is None else index
    # 3. Fall back to EXCEPT/ALSO splitting
    clauses = _boundary_clauses(index)
    if len(clauses) > 1:
        result: list[tuple[str, str, TractType]] = []
        main_idx = 0
        exc_idx = 0
        for clause_text, is_exc in clauses:
            if is_exc:
                exc_idx += 1
                result.append((clause_text, f"Exception {exc_idx}", TractType.EXCEPTION))
            else:
                main_idx += 1
                result.append((clause_text, f"Tract {main_idx}", TractType.MAIN))
        return result

    # The one description introduced by its own lead is that lead's, never the parcel.
    role = index.text_role
    if role is not None:
        label = "Exception 1" if role == TractType.EXCEPTION else EASEMENT_LABEL
        return [(text, label, role)]

    # Single tract — pass through (log if multiple BEGINNINGs detected but unmatched)
    beginning_count = len(_beginning_starts(text))
    if beginning_count > 1:
        logger.warning(
            "Single-tract fallback with multiple BEGINNING keywords",
            beginning_count=beginning_count,
            text_length=len(text),
        )
    return [(text, "Tract 1", TractType.MAIN)]
