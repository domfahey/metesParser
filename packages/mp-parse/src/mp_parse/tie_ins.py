"""Course-region framing, preamble course extraction, and tie-in course marking."""

from __future__ import annotations

import math
import re
from collections.abc import Callable

from mp_bearing import calculate_deltas, due_cardinal_to_azimuth, parse_quadrant_bearing
from mp_models import AuditContext, CallAudit, Decision, DeedCall

from .curve_extract import (
    CURVE_KEYWORD_PATTERN,
    CURVE_WORD,
    _describes_curve,
    extract_curve_info,
)
from .dms_forms import (
    _CARDINAL_ONLY_PATTERN,
    PACKED_DMS_PATTERN,
    extract_direction,
)
from .lengths import AmbiguousCourseLengthError, read_course_length
from .metadata import (
    CONVEYANCING_ALONG_WITH,
    COURSE_LIST_MARKER,
    CallFragment,
    CourseListAnalysis,
    _tie_clause_start,
    breaks_at_period,
    detect_meander,
    extract_poc,
    is_closure_to_pob,
    split_call_fragments,
    unlisted_course_lists,
)
from .numbers import COMMA_NUMBER
from .record_calls import (
    _bearing_pairs,
    _prepare_course_text,
    _scan_record_calls,
)
from .units import LENGTH_NUMBER, LENGTH_UNIT, UNIT_TOKEN
from .unreadable_digits import unreadable_measure
from .worded_lengths import unread_worded_length

_INITIAL_CURVE_PREFIX = re.compile(
    r"^(?:(?:along|with|following)\s+)?(?:(?:a|the)\s+)?"
    r"(?:(?:non[-\s\u2010-\u2015\u2212]?tangent(?:ial)?|reverse|compound|spiral|transition)\s+)?"
    rf"(?:{CURVE_WORD}|spiral)\b",
    re.IGNORECASE,
)


def _is_initial_course_prefix(prefix: str) -> bool:
    """Return whether text before THENCE starts with a supported bearing or curve course."""
    candidate = re.sub(r"^\s*(?:(?:\(\d+\)|\([A-Za-z]\)|\d+[.)])\s*)?", "", prefix)
    if PACKED_DMS_PATTERN.match(candidate):
        return True
    if _INITIAL_CURVE_PREFIX.match(candidate.lstrip()) and _describes_curve(
        extract_curve_info(candidate)
    ):
        return True

    direction = extract_direction(candidate)
    if not direction or not candidate.lstrip().lower().startswith(direction.lower()):
        return False
    if _CARDINAL_ONLY_PATTERN.fullmatch(direction):
        remainder = candidate.lstrip()[len(direction) :]
        # A fraction opens a course only with its unit ("North 1/2 of Section 5" is
        # an aliquot part, "Northerly 1/2 mile" a course).
        return bool(
            re.match(
                rf"\s+(?:{COMMA_NUMBER}(?:\s|$)|{LENGTH_NUMBER}\s*{LENGTH_UNIT})",
                remainder,
                re.IGNORECASE,
            )
        )
    return bool(parse_quadrant_bearing(direction) or due_cardinal_to_azimuth(direction) is not None)


_TRAILING_LEAD = re.compile(
    r"(?:subject\s+to|under\s+and\s+subject|being\s+(?:the\s+same|all\s+that)|together\s+with"
    rf"|{CONVEYANCING_ALONG_WITH}|the\s+above\s+described|containing|excepting|reserving"
    r"|said\s+premises)\b",
    re.IGNORECASE,
)
# A return to the point of beginning, wherever it stands in a fragment.
# "to a point and place of beginning" reaches it as "to the point ..." does, and so does
# a course "to the Northwesterly line of Clement Street and place of beginning".
_CLOSING_PHRASE = re.compile(
    r"\bto\s+(?:the\s+|a\s+)?(?:(?:first\s+mentioned|true|remote)\s+)?"
    r"(?:(?:point|place)(?:\s+(?:and|or)\s+place)?\s+of\s+)?beginning\b"
    r"|\bto\s+(?:the\s+)?(?:[TR]\.?)?P\.?O\.?B\b"
    r"|\bto\s+[^;.]{1,80}?\band\s+(?:the\s+)?(?:point|place)\s+of\s+beginning\b",
    re.IGNORECASE,
)
# A ';' or a period before whitespace that ends the wording before it
# (``breaks_at_period``: never an initial or abbreviation inside a sentence).
_SENTENCE_END = re.compile(r"\.(?=\s|$)|;")
_BLOCK_LEAD = re.compile(r"(?:BEGINNING|COMMENCING|POB|POINT)", re.IGNORECASE)
_BEGINNING_BLOCK = re.compile(r"\b(?:BEGINNING|COMMENCING)\s+(?:at|in|on|for|from)\b", re.I)
_COURSE_DISTANCE = re.compile(
    rf"{LENGTH_NUMBER}\s*{LENGTH_UNIT}",
    re.IGNORECASE,
)


def _states_complete_course(text: str) -> bool:
    """Return whether text states a bearing (or curve) together with a distance.

    A bearing too malformed to read still counts as stated, so its course fails closed.
    """
    if not (
        _COURSE_DISTANCE.search(text) or unreadable_measure(text) or unread_worded_length(text)
    ):
        return False
    if re.search(r"\b(?:[NSEW])\s+\d", text, re.I) or CURVE_KEYWORD_PATTERN.search(text):
        return True
    return bool(extract_direction(text))


# A course written without THENCE or a bearing ("Running along the creek 150 feet to a
# stone"). "Running with the land" is a covenant.
_UNMARKED_COURSE = re.compile(
    r"\s*(?P<lead>(?:(?:and|then|running|continuing|proceeding|extending|still)\b[\s,]*)*)"
    r"(?:(?:(?:north|south)(?:east|west)?|east|west)(?:er|ward)ly"
    r"|along|following|down|up|by\s+(?:the\s+|said\s+)?(?:lands?|lines?|property|same)"
    r"|with\s+(?:the\s+|said\s+)?(?:meanders?|courses?|lines?|lands\b|creek|river|stream))\b",
    re.IGNORECASE,
)
_STATED_LENGTH = re.compile(rf"{LENGTH_NUMBER}\s*(?:{LENGTH_UNIT}|'(?!')|′(?!′))", re.IGNORECASE)
COURSE_AFTER_CLOSING_ERROR = "text after the closing course states a course that is not extracted"


def _is_unmarked_course(text: str) -> bool:
    """Return whether text opens as a course without THENCE or a bearing and has a length.

    It must run to a point ("to a stone"), unless a word such as "running" leads it. A
    length measured "from" an object before that point is a tie.
    """
    opening = _UNMARKED_COURSE.match(text)
    if not opening:
        return False
    endpoint = _BOUNDARY_ENDPOINT.search(text, opening.end())
    if not endpoint and not opening["lead"].strip():
        return False
    course = text[opening.end() : endpoint.start() if endpoint else len(text)]
    return bool(_STATED_LENGTH.search(course)) and not re.search(r"\bfrom\b", course, re.I)


def _unmarked_courses_after_closing(tail: str) -> list[str]:
    """Return the sentences after the closing course that state a course without THENCE."""
    ends = [m.end() for m in _SENTENCE_END.finditer(tail) if breaks_at_period(tail, m.start())]
    bounds = [0, *ends, len(tail)]
    sentences = [tail[a:b].strip() for a, b in zip(bounds, bounds[1:], strict=False)]
    return [
        _UnextractedCourse(s, "CourseAfterClosing", COURSE_AFTER_CLOSING_ERROR)
        for s in sentences
        if _is_unmarked_course(s)
    ]


COURSE_IN_CLOSING_TEXT_ERROR = "closing text (area, title, survey) states a course not extracted"
# Rights over other land: a course in the same sentence describes the right.
_RIGHTS_WORDS = (
    r"(?:subject\s+to|under\s+and\s+subject|together\s+with|along\s+with|reserving|excepting)\b"
)
_RIGHTS_LEAD = re.compile(rf"\s*{_RIGHTS_WORDS}", re.IGNORECASE)
_RIGHTS_ANYWHERE = re.compile(rf"\b{_RIGHTS_WORDS}", re.IGNORECASE)
_COURSE_LEAD_WORDS = re.compile(
    r"\s*(?:(?:and|then|running|continuing|proceeding|extending|still)\b[\s,]*)+", re.IGNORECASE
)
# "Containing 10,000 sq. ft. Running ...": the area's unit ends its sentence.
_AREA_UNIT_END = re.compile(r"\b(?:sq|square)\.?\s*ft$", re.IGNORECASE)
# "North 40 feet of said lot": part of a lot, not a course.
_PART_OF_LOT = re.compile(
    rf"\s*(?:north|south|east|west)(?:erly|ern)?\s+{LENGTH_NUMBER}\s*{LENGTH_UNIT}\s+of\b",
    re.IGNORECASE,
)


def _opens_as_course(sentence: str) -> bool:
    """Return whether a sentence of closing text states a course from its first words."""
    if _RIGHTS_LEAD.match(sentence) or _PART_OF_LOT.match(sentence):
        return False
    if _is_unmarked_course(sentence):
        return True
    lead = _COURSE_LEAD_WORDS.match(sentence)
    course = sentence[lead.end() :] if lead else sentence
    return _states_complete_course(course) and bool(
        _is_initial_course_prefix(course) or _UNMARKED_COURSE.match(course)
    )


def _courses_in_closing_text(text: str) -> list[str]:
    """Return the sentences of a call's cut-off closing text that state a course.

    The text opens with the wording that cut it ("Containing 1 acre"), which is not a
    course. A ';' does not end a sentence granting or burdening rights.
    """
    pieces: list[str] = []
    start = 0
    for match in _SENTENCE_END.finditer(text):
        if match.group() == ";":
            if _RIGHTS_LEAD.match(text, start):
                continue
        elif not breaks_at_period(text, match.start()) and not _AREA_UNIT_END.search(
            text, max(0, match.start() - 12), match.start()
        ):
            continue
        pieces.append(text[start : match.end()].strip())
        start = match.end()
    pieces.append(text[start:].strip())
    return [
        _UnextractedCourse(piece, "CourseAfterClosing", COURSE_IN_CLOSING_TEXT_ERROR)
        for piece in pieces[1:]
        if _opens_as_course(piece)
    ]


def _cut_closing_sentence(text: str) -> tuple[str, str] | None:
    """Split text after the sentence holding its last return to the point of beginning.

    ';'-separated wording after the closing phrase that is the closing course's own
    (``closing_tail_end``: "; passing a monument at 30 feet") stays in the head.

    Returns ``(head, tail)``, or None when there is no closing phrase or sentence end.
    """
    from .tracts import closing_tail_end

    closings = list(_CLOSING_PHRASE.finditer(text))
    if not closings:
        return None
    sentence_end = next(
        (
            match
            for match in _SENTENCE_END.finditer(text, closings[-1].end())
            if match.group() == ";" or breaks_at_period(text, match.start())
        ),
        None,
    )
    if not sentence_end:
        return None
    end = closing_tail_end(text, sentence_end.start()) + 1
    return text[:end], text[end:].strip()


def _course_region(call_texts: list[str], *, starts_with_course: bool) -> range:
    """Return the indices of a tract's course fragments, cutting its closing course.

    The region starts at the first fragment (``starts_with_course``: the text
    begins with its first course or right after its BEGINNING/COMMENCING block),
    otherwise at the first fragment stating a complete course or following a
    BEGINNING/COMMENCING block. It ends at the closing course: the last fragment
    returning to the point of beginning anywhere in it, before any metadata lead
    ("Subject to", "BEING the same", ...); failing that, at that lead.

    The closing fragment is cut in place at the end of its closing sentence; a
    cut-off remainder stating a complete course (not a BEGINNING/COMMENCING tie)
    is kept as the next fragment, and a course there without THENCE or a bearing is
    kept as one that fails closed.
    Fragments outside the region are not course material unless they state a
    complete course.
    """
    start = 0
    if not starts_with_course:
        start = next(
            (
                index + 1
                if _BEGINNING_BLOCK.search(text) and index + 1 < len(call_texts)
                else index
                for index, text in enumerate(call_texts)
                if _states_complete_course(text) or _BEGINNING_BLOCK.search(text)
            ),
            0,
        )
    lead_end = next(
        (
            index
            for index in range(start + 1, len(call_texts))
            if _TRAILING_LEAD.match(call_texts[index].lstrip())
        ),
        len(call_texts),
    )
    for index in range(lead_end - 1, start - 1, -1):
        text = call_texts[index]
        if isinstance(text, _UnextractedCourse) or not _CLOSING_PHRASE.search(text):
            continue
        cut = _cut_closing_sentence(text)
        if cut:
            head, tail = cut
            # As in split_into_calls, a BEGINNING/COMMENCING tie is not a course.
            keep_tail = tail and _states_complete_course(tail) and not _BLOCK_LEAD.match(tail)
            call_texts[index : index + 1] = (
                [head, tail] if keep_tail else [head, *_unmarked_courses_after_closing(tail)]
            )
        return range(start, index + 1)
    return range(start, lead_end)


# A course stated without a bearing: it opens with a cardinal or ends at a point.
_CARDINAL_LEAD = re.compile(r"^\s*(?:THENCE\s+)?(?:N|S|E|W|NE|NW|SE|SW)\b", re.IGNORECASE)
_BOUNDARY_ENDPOINT = re.compile(
    r"\bto\s+(?:(?:a|an|the)\s+)?(?:point|corner|pin|rod|monument|stone|stake)\b",
    re.IGNORECASE,
)


def _worded_as_course(text: str) -> bool:
    """Return whether text without a bearing is still worded as a boundary course."""
    return bool(
        _CARDINAL_LEAD.match(text) or _BOUNDARY_ENDPOINT.search(text) or detect_meander(text)
    )


def _thence_starts(call_text: str, tract_text: str) -> list[int]:
    """Return each place in the tract's text where THENCE introduces the fragment."""
    opening = re.escape(call_text[:80])
    thence = re.compile(rf"\bTHENCE\b[\s,:;]*{opening}", re.IGNORECASE)
    return [match.start() for match in thence.finditer(tract_text)]


def _describes_a_right(before: str) -> bool:
    """Return whether a course after ``before`` continues a grant or burden.

    "Together with a right of way 10 feet wide; thence ..." runs to the end of its
    sentence, or on through its own BEGINNING.
    """
    closings = list(_CLOSING_PHRASE.finditer(before))
    after_closing = before[closings[-1].end() :] if closings else before
    leads = list(_RIGHTS_ANYWHERE.finditer(after_closing))
    if not leads:
        return False
    right = after_closing[leads[-1].end() :]
    return bool(_BEGINNING_BLOCK.search(right)) or not any(
        end.group() == "." and breaks_at_period(right, end.start())
        for end in _SENTENCE_END.finditer(right)
    )


def _states_undirected_course(call_text: str, tract_text: str) -> bool:
    """Return whether THENCE introduces a course length ("Thence 150 feet to a pin").

    A length that only locates or describes ("10 feet wide") is no course, nor is one that
    describes a right over other land.
    """
    starts = _thence_starts(call_text, tract_text)
    if all(_describes_a_right(tract_text[:start]) for start in starts):
        return False
    length = read_course_length(call_text)
    return bool(length.value or length.ambiguous)


def _is_outside_region(
    region: range,
    index: int,
    call_text: str,
    error: Exception | None = None,
    tract_text: str = "",
) -> bool:
    """Return whether a fragment is non-course text outside the course region.

    Text that states a complete course (bearing or curve plus distance) is never
    outside: it stays a recorded or raised course. Neither is a course that failed
    because its length is ambiguous, when THENCE introduces it or it is worded as a
    course, nor a length that THENCE introduces without a direction. Other text ("1. No building nearer than 25 feet to ..., nor 10 feet to ...")
    is dropped.
    """
    if isinstance(error, AmbiguousCourseLengthError) and (
        _worded_as_course(call_text) or _thence_starts(call_text, tract_text)
    ):
        return False
    return (
        index not in region
        and not _states_complete_course(call_text)
        and not _states_undirected_course(call_text, tract_text)
    )


# The text a description drops as its BEGINNING/COMMENCING preamble is split as its
# courses are (``split_call_fragments``) and its bearings are read by the course
# parser's own pair reader (``_bearing_pairs``), so a course stated there is never
# lost: in its own clause it is extracted, joined to the BEGINNING clause it fails
# closed, and a tie locating the point is not a course.
_PREAMBLE_OPENER = re.compile(r"\b(?:BEGINNING|COMMENCING)\b", re.IGNORECASE)
_PREAMBLE_WORD = re.compile(r"^\s*(?:BEGINNING|COMMENCING|POB|POINT)\b", re.IGNORECASE)
# "<BEGINNING clause>, running <course>" / "... and running <course>".
_RUNNING_SEPARATOR = re.compile(r"(?:,|\band)\s+running\b[\s,;:]*", re.IGNORECASE)
# Locating wording earlier in a bearing's own comma clause ("distant 167.66 feet
# N 36° W along ...", "being distant ... on a bearing of S 32° E").
_LOCATING_BEFORE = re.compile(
    r"\b(?:being|distant|distance|measured|located|situated|lying|which\s+(?:is|lies))\b",
    re.IGNORECASE,
)
_CLAUSE_SEPARATOR = re.compile(r"[,;]")
# Pairs chained by "and", a comma or "; and" share the role of the pair after them.
_AND_JOINED = re.compile(r"[\s,;]*(?:(?:and|&)[\s,;]*)?", re.IGNORECASE)
COURSE_IN_PREAMBLE_ERROR = "BEGINNING/COMMENCING clause states a course that is not extracted"


class _UnextractedCourse(str):
    """A fragment stating a course that is not extracted, so it fails closed."""

    text: str
    error_type: str
    error: str

    def __new__(
        cls,
        text: str,
        error_type: str = "CourseInPreamble",
        error: str = COURSE_IN_PREAMBLE_ERROR,
    ) -> _UnextractedCourse:
        fragment = super().__new__(cls, text)
        fragment.text = text
        fragment.error_type = error_type
        fragment.error = error
        return fragment


def _states_boundary_course(text: str) -> bool:
    """Return whether preamble ``text`` states a boundary course.

    A course is a complete boundary bearing pair as the course parser reads it
    (``_bearing_pairs``: a bearing with its length, not a tie or adjoiner pair).
    Preamble text locates its point, so a pair is also a tie when it follows a
    "said point being ..." clause (every later length locates that point, as in
    ``read_course_length``), when locating wording precedes it in its own comma
    clause, or when its clause runs "from" an object. Pairs joined by "and" share
    the role of the pair after them, as do pairs chained by a comma or "; and"
    ("distant N 2° W 955 feet, and S 87° W 1782 feet from the corner": both are ties).
    """
    if not _states_complete_course(text):
        return False
    reading = _scan_record_calls(text).reading
    normalized = _prepare_course_text(reading, extract_curve_info(reading)).normalized
    tie_from = _tie_clause_start(normalized)
    pairs = _bearing_pairs(normalized)
    tied_to_next = False
    for index in range(len(pairs) - 1, -1, -1):
        pair = pairs[index]
        opened = max(normalized.rfind(",", 0, pair.start), normalized.rfind(";", 0, pair.start))
        closed = _CLAUSE_SEPARATOR.search(normalized, pair.end)
        clause_end = closed.start() if closed else len(normalized)
        joined = index + 1 < len(pairs) and _AND_JOINED.fullmatch(
            normalized, pair.end, pairs[index + 1].start
        )
        is_tie = bool(
            not pair.boundary
            or pair.start >= tie_from
            or (joined and tied_to_next)
            or _LOCATING_BEFORE.search(normalized, opened + 1, pair.start)
            or re.search(r"\bfrom\b", normalized[pair.start : clause_end], re.IGNORECASE)
        )
        if pair.complete and not is_tie:
            return True
        tied_to_next = is_tie
    return False


def _locates_point(text: str) -> bool:
    """Return whether a preamble clause locates its point from an object."""
    return _tie_clause_start(text) <= len(text) or bool(re.search(r"\bfrom\b", text, re.I))


def _preamble_courses(fragment: str, *, opens_clause: bool) -> list[str]:
    """Return the course fragments held by text dropped as preamble.

    ``opens_clause`` marks a fragment opening with BEGINNING/COMMENCING/POB/POINT;
    otherwise the fragment is its own clause of the stripped preamble. A course in
    its own clause, or after "running", is returned as a course fragment; a course
    joined to the BEGINNING clause otherwise, or stated without a bearing, is returned
    as an ``_UnextractedCourse``, which fails closed.
    """
    if not opens_clause:
        if _states_boundary_course(fragment):
            return [fragment]
        return [_UnextractedCourse(fragment)] if _is_unmarked_course(fragment) else []
    separator = _RUNNING_SEPARATOR.search(fragment)
    lead = fragment[: separator.start()] if separator else fragment
    courses: list[str] = []
    if _states_boundary_course(_PREAMBLE_WORD.sub("", lead, count=1)):
        courses.append(_UnextractedCourse(lead.strip()))
    if separator:
        course = fragment[separator.end() :].strip()
        if course and _states_boundary_course(course):
            courses.append(course)
        elif _is_unmarked_course(f"running {course}"):
            courses.append(_UnextractedCourse(course))
    return courses


_CHAINED_CLAUSE = re.compile(r"\s*(?:and|&)\b", re.IGNORECASE)


# A new sentence, or an enumerated course: "... side of Arbegast Drive, (a) North 47° ...".
_TRAILING_COURSE_START = re.compile(r"[.;:]\s+|\n|\s(?=\((?:[a-z]|\d{1,2})\)\s)", re.IGNORECASE)


def _trailing_course(clause: str) -> str:
    """Return the clause's last sentence or enumerated item when it opens with a course."""
    boundaries = list(_TRAILING_COURSE_START.finditer(clause))
    tail = clause[boundaries[-1].end() :] if boundaries else ""
    return tail if tail.strip() and _is_initial_course_prefix(tail) else ""


def _course_fragments(
    preamble: str,
    body: str,
    course_lists: CourseListAnalysis,
    *,
    split_fragments_fn: Callable[..., list[CallFragment]] | None = None,
) -> list[str]:
    """Return a tract's course fragments, with those held by its dropped preamble.

    ``preamble`` is the BEGINNING/COMMENCING clause stripped before the first
    THENCE; it and ``body`` are split by ``split_call_fragments``, and every
    fragment ``split_into_calls`` would drop is read by ``_preamble_courses``.
    """
    texts: list[str] = []
    # The preamble's clauses are not course lists (course-list detection runs once,
    # on the tract's courses); a numbered line still splits.
    splitter = split_fragments_fn if split_fragments_fn is not None else split_call_fragments
    pieces = splitter(preamble, course_lists=unlisted_course_lists(preamble)) if preamble else []
    # After a clause locating the point from an object, later clauses may continue
    # that tie: through the last clause reaching the point of beginning they are the
    # tie; a course stated after them cannot be told from a tie, so it fails closed.
    locating = next((i for i, piece in enumerate(pieces) if _locates_point(piece.text)), None)
    closing = max(
        (i for i, piece in enumerate(pieces) if _CLOSING_PHRASE.search(piece.text)), default=-1
    )
    # "...445.93 feet and S 32° W 144.24 feet; and N 73° W 49.61 feet from the corner":
    # clauses chained by "; and" to one locating the point from an object are that tie.
    chained_tie = [False] * len(pieces)
    for index in range(len(pieces) - 2, -1, -1):
        following = pieces[index + 1].text
        chained_tie[index] = bool(_CHAINED_CLAUSE.match(following)) and (
            _locates_point(following) or chained_tie[index + 1]
        )
    # "said point being the following courses and distances from the intersection": the
    # courses after the locating clause are the announced ties, extracted and marked so.
    announced_ties = bool(_PREAMBLE_TIE_COURSES_PATTERN.search(preamble))
    for index, fragment in enumerate(pieces):
        if chained_tie[index]:
            continue
        if announced_ties and fragment.preamble and (tail := _trailing_course(fragment.text)):
            # "...with Burnt Mill Road. N 40°41'31\" E ... 483.13 feet to a point thence;":
            # the first announced tie ends the BEGINNING clause.
            head = fragment.text[: len(fragment.text) - len(tail)]
            texts.extend(_preamble_courses(head, opens_clause=True))
            texts.append(tail.strip())
        elif locating is None or index <= locating or fragment.preamble:
            texts.extend(_preamble_courses(fragment.text, opens_clause=fragment.preamble))
        elif announced_ties and _states_boundary_course(fragment.text):
            texts.append(fragment.text)
        elif index > closing and _states_boundary_course(fragment.text):
            texts.append(_UnextractedCourse(fragment.text))
        texts.extend(_courses_in_closing_text(fragment.closing_text))
    for fragment in splitter(body, course_lists=course_lists):
        if fragment.preamble:
            texts.extend(_preamble_courses(fragment.text, opens_clause=True))
        elif not COURSE_LIST_MARKER.fullmatch(fragment.text):
            texts.append(fragment.text)
        texts.extend(_courses_in_closing_text(fragment.closing_text))
    return texts


# "...to a point corner to X, which last mentioned point is the place of beginning":
# the course ends at the true POB, so it and the courses before it (back to the
# previous closing course) are tie lines.
_RESTATED_POB_PATTERN = re.compile(
    r"\blast\s+mentioned\s+point\s+is\s+the\s+(?:place|point)\s+of\s+beginning\b",
    re.IGNORECASE,
)
_CLOSES_TO_POB_PATTERN = re.compile(
    r"\b(?:to|for)\s+(?:the\s+|a\s+)?(?:(?:point|place)\s+(?:and\s+place\s+)?of\s+)?beginning\b",
    re.IGNORECASE,
)


def _mark_restated_pob_tie_lines(calls: list[DeedCall], call_texts: list[str]) -> list[DeedCall]:
    """Mark courses leading to a restated place of beginning as tie lines."""
    segment_start = 0
    tie_end: tuple[int, int] | None = None
    for i, call_text in enumerate(call_texts):
        if _CLOSES_TO_POB_PATTERN.search(call_text):
            segment_start = i + 1
        elif _RESTATED_POB_PATTERN.search(call_text):
            tie_end = (segment_start, i)
    if tie_end is None:
        return calls
    start, end = tie_end
    return [
        call.model_copy(update={"is_tie_in": True}) if start <= i <= end else call
        for i, call in enumerate(calls)
    ]


# "said point being the following two courses and distances from the intersection", or
# "... the following three courses along the side of Gull Cove from a point": the first courses run from the reference point to the POB, so they are tie lines.
_PREAMBLE_TIE_COURSES_PATTERN = re.compile(
    r"\b(?:being|located\s+at)\s+the\s+following\s+(?:(\w+)(?:\s+\(\d+\))?\s+)?courses?"
    r"(?:\s+and\s+distances?)?(?:\s+along\s+[^;:.()]{1,120}?)?\s+from\b",
    re.IGNORECASE,
)
_COUNT_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}

# "Commencing at the corner of Lot 15; thence ... for the point of beginning; thence ...":
# the courses from the commencement point to the POB are tie lines.
_COMMENCEMENT_PATTERN = re.compile(r"\b(?:COMMENCING|STARTING)\s+at\b", re.IGNORECASE)


def _preamble_tie_course_count(preamble: str, call_texts: list[str]) -> int:
    """Return how many leading courses the preamble says lead to the POB.

    Without a count ("the following courses and distances from", or a commencement
    point), the tie courses end at the first course reaching the place of beginning while
    more courses follow.
    """
    match = _PREAMBLE_TIE_COURSES_PATTERN.search(preamble)
    if not match and not _COMMENCEMENT_PATTERN.search(preamble):
        return 0
    if match is None or match.group(1) is None:
        return next(
            (
                i + 1
                for i, text in enumerate(call_texts[:-1])
                if _CLOSES_TO_POB_PATTERN.search(text)
            ),
            0,
        )
    count = match.group(1).lower()
    return int(count) if count.isdigit() else _COUNT_WORDS.get(count, 0)


def _mark_preamble_tie_courses(calls: list[DeedCall], count: int) -> list[DeedCall]:
    """Mark the leading courses the preamble counts as tie lines."""
    if not count or count >= len(calls):
        return calls
    return [
        call.model_copy(update={"is_tie_in": True}) if i < count else call
        for i, call in enumerate(calls)
    ]


# "Commencing at the corner; thence along the South line 505.00 feet; thence ... to the point
# of beginning": when the point of beginning is never stated, the leading courses reaching it
# are found by closure: the fewest whose removal lets the remaining 3+ courses close.
_LOOSE_COMMENCEMENT_PATTERN = re.compile(r"\b(?:COMMENCING|STARTING)\b", re.IGNORECASE)
_INFERRED_TIE_TOLERANCE_FT = 0.01
_INFERRED_TIE_REASON = "tie course inferred from closure: the point of beginning is not stated"


def _straight_misclosure_ft(calls: list[DeedCall]) -> float | None:
    """Return the misclosure of straight courses, or None if one is a curve or lacks a bearing or distance."""
    dx = dy = 0.0
    for call in calls:
        azimuth = call.bearing_azimuth_deg_from_north
        if azimuth is None or call.distance_ft is None or call.curve_dir is not None:
            return None
        course_dx, course_dy = calculate_deltas(azimuth, call.distance_ft)
        dx += course_dx
        dy += course_dy
    return math.hypot(dx, dy)


def _inferred_tie_course_count(
    preamble: str,
    calls: list[DeedCall],
    call_texts: list[str],
    azimuths_read: list[float | None],
) -> int:
    """Return how many leading courses reach an unstated point of beginning, found by closure.

    Closure uses the azimuths as read: a bearing removed as a misread quadrant (ADR 0011)
    must not turn the courses before the next closing group into ties.
    """
    if not _LOOSE_COMMENCEMENT_PATTERN.search(preamble) or any(call.is_tie_in for call in calls):
        return 0
    if not call_texts or not _CLOSES_TO_POB_PATTERN.search(call_texts[-1]):
        return 0
    if any(_CLOSES_TO_POB_PATTERN.search(text) for text in call_texts[:-1]):
        return 0
    calls = [
        call.model_copy(update={"bearing_azimuth_deg_from_north": azimuth})
        for call, azimuth in zip(calls, azimuths_read, strict=True)
    ]
    full = _straight_misclosure_ft(calls)
    if full is not None and full < _INFERRED_TIE_TOLERANCE_FT:
        return 0
    for count in range(1, len(calls) - 2):
        remainder = _straight_misclosure_ft(calls[count:])
        if remainder is not None and remainder < _INFERRED_TIE_TOLERANCE_FT:
            return count
    return 0


def _mark_inferred_tie_courses(
    calls: list[DeedCall], count: int, audits: list[CallAudit] | None
) -> list[DeedCall]:
    """Mark the leading courses as inferred tie lines, noting and auditing the inference."""
    for i in range(count):
        if audits is not None:
            audits[i] = audits[i].model_copy(
                update={
                    "decisions": [
                        *audits[i].decisions,
                        Decision(
                            field="is_tie_in",
                            value="true",
                            reason=_INFERRED_TIE_REASON,
                            alternatives=["false"],
                            confidence=0.8,
                        ),
                    ],
                    "flags": [*audits[i].flags, "tie_inferred_from_closure"],
                }
            )
    return [
        call.model_copy(
            update={
                "is_tie_in": True,
                "notes": "; ".join(filter(None, [call.notes, _INFERRED_TIE_REASON])),
            }
        )
        if i < count
        else call
        for i, call in enumerate(calls)
    ]


def _mark_tie_courses_from_wording(
    calls: list[DeedCall],
    texts_and_azimuths: list[tuple[str, float | None]],
    preamble: str,
    audit_positions: list[int | None],
    audit_context: AuditContext | None,
) -> list[DeedCall]:
    """Mark tie courses the courses' own wording establishes, when none are marked yet.

    A counted preamble ("the following two courses and distances from") or a
    commencement reaching the point of beginning before the last course, then a
    restated point of beginning, then (only when the point of beginning is never
    stated) the fewest leading courses whose removal closes the rest.
    """
    call_texts = [text for text, _ in texts_and_azimuths]
    if any(call.is_tie_in for call in calls) or len(call_texts) != len(calls):
        return calls
    calls = _mark_preamble_tie_courses(calls, _preamble_tie_course_count(preamble, call_texts))
    calls = _mark_restated_pob_tie_lines(calls, call_texts)
    azimuths_read = [azimuth for _, azimuth in texts_and_azimuths]
    inferred = _inferred_tie_course_count(preamble, calls, call_texts, azimuths_read)
    if not inferred:
        return calls
    audits = None
    if audit_context is not None and all(pos is not None for pos in audit_positions):
        audits = [audit_context.call_audits[pos] for pos in audit_positions if pos is not None]
    calls = _mark_inferred_tie_courses(calls, inferred, audits)
    if audit_context is not None and audits is not None:
        for pos, audit in zip(audit_positions, audits, strict=True):
            if pos is not None:
                audit_context.call_audits[pos] = audit
    return calls


# "thence", "thence:", "thence running:" or "thence from the beginning point;" before the
# first numbered course
_STANDALONE_THENCE = (
    r"\s*THENCE(?:\s+from\s+the\s+(?:beginning\s+point|point\s+of\s+beginning))?"
    r"(?:[\s,]+(?:running|runs|continuing|proceeding|extending)\b)?(?:\s+as\s+follows\b)?"
    r"\s*[:;,]?\s*"
)

# "thence along the line of lands of X, the following two courses and distances;" introduces
# the next courses and carries none itself
_COURSE_INTRO_PATTERN = re.compile(
    r"\bthe\s+following\s+(?:\w+\s+)?(?:\(\d+\)\s+)?courses?(?:\s+and\s+distances?)?\s*[:;,.]?\s*$",
    re.IGNORECASE,
)

# "BEING Lot 1.01, Block 21 on the tax map ... Kings Highway East": with no THENCE, numbered
# course, distance, bearing or curve, a lot reference describes no courses.
_NUMBERED_COURSE_MARKER = re.compile(
    r"(?:^|\n)\s*(?:\(\d+\)|\([A-Za-z]\)|\d+[.)])\s+", re.MULTILINE
)
_COURSE_EVIDENCE = re.compile(
    rf"\bTHENCE\b|{COMMA_NUMBER}\s*(?:{UNIT_TOKEN}\b|')"
    r"|\b[NS]\s*\d{1,3}\s*°|\bdue\s+(?:north|south|east|west)\b|\bcurv",
    re.IGNORECASE,
)


def _describes_no_courses(text: str) -> bool:
    """Return whether text is a lot reference with nothing that could be a course."""
    return not (_NUMBERED_COURSE_MARKER.search(text) or _COURSE_EVIDENCE.search(text))


def _mark_commencement_tie_ins(
    calls: list[DeedCall], tract_text: str, first_course: int
) -> list[DeedCall]:
    """Mark courses from COMMENCING to the point of beginning as tie-ins.

    Only a description with a point of commencement has tie-ins. Nothing is marked
    when the first course reaching the point of beginning is the last course (it
    closes the boundary) or a course before it was skipped (a skipped course may
    be the real tie to the point of beginning): the boundary is never guessed.
    """
    poc = extract_poc(tract_text)
    if not poc or not calls:
        return calls
    marked = mark_tie_in_calls(calls, poc)
    ties = sum(call.is_tie_in for call in marked)
    contiguous = [c.course for c in calls[:ties]] == list(range(first_course, first_course + ties))
    if ties == len(calls) or not contiguous:
        return calls
    return marked


def mark_tie_in_calls(calls: list[DeedCall], poc_description: str | None) -> list[DeedCall]:
    """Mark calls between POC and POB as tie-in calls.

    When a POC exists, calls before (and including) the first call whose
    'to' field references the Point of Beginning are marked as tie-in.

    Args:
        calls: List of DeedCall objects
        poc_description: POC description (None or empty means no POC)

    Calls already marked from their course text are kept, and a closing course is not a
    tie line: marking across the flat calls would otherwise reach into another tract.

    Returns:
        List of DeedCall objects with is_tie_in set appropriately
    """
    if not poc_description or any(call.is_tie_in for call in calls):
        return calls

    pob_index = None
    for i, call in enumerate(calls):
        if call.to and is_closure_to_pob("to " + call.to):
            pob_index = i
            break

    if pob_index is None or pob_index == len(calls) - 1:
        return calls

    result = []
    for i, call in enumerate(calls):
        if i <= pob_index:
            result.append(call.model_copy(update={"is_tie_in": True}))
        else:
            result.append(call)
    return result
