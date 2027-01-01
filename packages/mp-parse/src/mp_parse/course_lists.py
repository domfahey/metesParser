"""Course-list enumeration analysis and call fragment splitting."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from re import Match
from typing import NamedTuple

from .course_clauses import PASSING_PIECE
from .source_text import _join, _split, _sub
from .text_boundaries import _METADATA_BOUNDARY, _trim_clause_tail, split_outside_brackets

_COUNT_WORDS = {
    word: number
    for number, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen twenty".split(),
        start=1,
    )
}
_ORDINAL_WORDS = {
    word: number
    for number, word in enumerate(
        "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth "
        "thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth "
        "twentieth".split(),
        start=1,
    )
}
# Enumerator styles: "(1)", "1)", "1.", "(a)" and "First,". Numbers are read from
# group 1; a letter counts a=1, b=2, ...
_ORDINAL_ENUMERATOR = re.compile(rf"\b((?a:{'|'.join(_ORDINAL_WORDS)}))\b,?", re.IGNORECASE)
_LETTER_ENUMERATOR = re.compile(r"(?<![\w(])\(([A-Za-z])\)(?=\s)")
_ENUMERATOR_STYLES = (
    re.compile(r"\((\d{1,3})\)"),
    re.compile(r"(?<![\w.(])(\d{1,3})\)"),
    re.compile(r"(?<![\w.(])(\d{1,3})\.(?=\s)"),
    _LETTER_ENUMERATOR,
    _ORDINAL_ENUMERATOR,
)

# The one course-list header grammar, shared by header removal and enumeration
# detection:
#   THENCE [by|along|with|running|continuing|in <qualifier>] the following|next
#   [N | word | (N) | word (N)] courses|calls|lines [and distances]
#   [along|with|by ... <qualifier>] [, to wit | viz | namely] [: ; , .]
# Qualifiers are bounded and never cross ';' or ':'. A trailing qualifier holds
# digits only when an explicit ':' / 'to wit' / 'viz' ends it, so a course
# ("the following course North 10 degrees East 100 feet") is never a header.
_HEADER_QUALIFIER = r"(?:(?:by|along|with|running|continuing|in)\b[^;:]{0,200}?[\s,]+)?"
_HEADER_CORE = (
    r"the\s+(?:following|next)(?:\s+(?P<count>\d{1,3}|[a-z]+))?(?:\s+\((?P<count_paren>\d{1,3})\))?"
    r"\s+(?:courses?|calls?|lines)(?:\s+and\s+distances?)?"
)
_HEADER_TAIL_WORD = r"[\s,]+(?:along|with|by|over|across|through|on|in|of|from|being)\b"
_HEADER_WIT = r"\s*,?\s*(?:to\s+wit|viz\.?|namely)"
_HEADER_REST = (
    rf"(?:{_HEADER_TAIL_WORD}[^;:]{{0,200}}?(?:{_HEADER_WIT}\s*[:;,.]?|\s*:)"
    rf"|(?:{_HEADER_TAIL_WORD}[^;:\d]{{0,200}}?)?(?:{_HEADER_WIT})?\s*[:;,.]?)\s*"
)
_THENCE = re.compile(r"\bTHENCE\b", re.IGNORECASE)
_HEADER_START = re.compile(r"THENCE\b[\s,]*" + _HEADER_QUALIFIER + _HEADER_CORE, re.IGNORECASE)
# From the end of a header's core to its first enumerator (a repeated THENCE allowed).
_HEADER_END = re.compile(_HEADER_REST + r"(?:THENCE\b[\s,]*[:;,.]?\s*)?", re.IGNORECASE)
_HEADER_REST_ONLY = re.compile(_HEADER_REST, re.IGNORECASE)
_BARE_THENCE = re.compile(r"THENCE\b[\s,]*[:;,.]?\s*", re.IGNORECASE)
# A split part that is only a THENCE or a course-list header introduces courses
# and is never a course itself.
COURSE_LIST_MARKER = re.compile(
    r"\s*(?:THENCE\b[\s,]*|(?:THENCE\b[\s,]*)?"
    + _HEADER_QUALIFIER
    + _HEADER_CORE
    + _HEADER_REST
    + r")?[:;,.]?\s*",
    re.IGNORECASE,
)
_HEADER_PREFIX = re.compile(_HEADER_QUALIFIER + _HEADER_CORE + _HEADER_REST, re.IGNORECASE)


def _split_header_led_parts(parts: list[str]) -> list[str]:
    """Split a part that opens with a course-list header on its ';'-separated courses.

    "THENCE the following two courses: N 10 E 100 feet; S 80 E 100 feet; THENCE ..."
    leaves both courses in one THENCE part. A segment with no digit continues the
    previous course (its wording is kept whole), so nothing is dropped.
    """
    result: list[str] = []
    for part in parts:
        stripped = part.lstrip()
        header = _HEADER_PREFIX.match(stripped)
        if header is None or ";" not in stripped[header.end() :]:
            result.append(part)
            continue
        courses: list[str] = []
        for segment in split_outside_brackets(stripped[header.end() :]):
            if courses and not re.search(r"\d", segment):
                courses[-1] += ";" + segment
            else:
                courses.append(segment)
        courses = [course for course in courses if course.strip()]
        if len(courses) < 2:
            result.append(part)
            continue
        result.append(stripped[: header.end()])
        result.extend(courses)
    return result


# "(1)", "1." or "1)" and lettered "(a)"/"(A)" courses.
_NUMBERED_LINE = re.compile(r"(?:^|\n)\s*(?:\(\d+\)|\([A-Za-z]\)|\d+[.)])\s+", re.MULTILINE)
_NUMBERED_SPLIT = re.compile(r"(?:^|\n)\s*(?=(?:\(\d+\)|\([A-Za-z]\)|\d+[.)])\s+)", re.MULTILINE)
_TRAILING_THENCE = re.compile(r"\bTHENCE\b[\s,]*$", re.IGNORECASE)
_GAP_END = re.compile(r"(?:[;:,.]|\band|\bthen(?:ce)?)$", re.IGNORECASE)


@dataclass(frozen=True)
class CourseListHeader:
    """A 'THENCE ... the following [N] courses' header; ``declared`` is its stated count."""

    start: int
    core_end: int
    declared: int | None


@dataclass(frozen=True)
class CourseList:
    """An enumerated course list: 1, 2, 3, ... after a header or a bare THENCE."""

    start: int
    header: CourseListHeader | None
    enumerators: tuple[Match[str], ...]


@dataclass(frozen=True)
class CourseListAnalysis:
    """Course-list structure of one text, computed once and passed through.

    ``text`` has every enumerator of a list run inline (one with any enumerator not
    starting its own line) rewritten onto its own '(n)' line; ``item_starts`` are
    the offsets of those lines in ``text`` and ``list_starts`` the offsets of the
    lines that open a list.
    """

    source: str
    text: str
    lists: tuple[CourseList, ...]
    mismatches: tuple[tuple[int, int], ...]
    mismatch_headers: tuple[str, ...]
    item_starts: frozenset[int]
    list_starts: frozenset[int]
    has_numbered_markers: bool


def _enumerator_number(match: Match[str]) -> int:
    token = match.group(1)
    if token.isdigit():
        return int(token)
    if len(token) == 1:
        return ord(token.lower()) - ord("a") + 1
    return _ORDINAL_WORDS[token.lower()]


def course_list_header_text(text: str, header: CourseListHeader) -> str:
    """The header's own wording: from THENCE through its closing punctuation."""
    rest = _HEADER_REST_ONLY.match(text, header.core_end)
    return text[header.start : rest.end() if rest else header.core_end].strip()


def _declared_course_count(header: Match[str]) -> int | None:
    for token in (header.group("count_paren"), header.group("count")):
        if token is None:
            continue
        if token.isdigit():
            return int(token)
        if token.lower() in _COUNT_WORDS:
            return _COUNT_WORDS[token.lower()]
    return None


def _course_list_headers(text: str, thence_starts: list[int]) -> list[CourseListHeader]:
    headers = []
    for start in thence_starts:
        match = _HEADER_START.match(text, start)
        if match is not None:
            headers.append(CourseListHeader(start, match.end(), _declared_course_count(match)))
    return headers


def _list_opening(
    text: str,
    position: int,
    headers: list[CourseListHeader],
    header_ends: list[int],
    thence_starts: list[int],
) -> tuple[int, CourseListHeader | None] | None:
    """Return (start, header) when a header or bare THENCE runs right up to ``position``."""
    index = bisect_right(header_ends, position) - 1
    if index >= 0:
        header = headers[index]
        if _HEADER_END.fullmatch(text, header.core_end, position):
            return header.start, header
    index = bisect_right(thence_starts, position) - 1
    if index >= 0 and _BARE_THENCE.fullmatch(text, thence_starts[index], position):
        return thence_starts[index], None
    return None


def _continues_list(text: str, previous_end: int, position: int) -> bool:
    """Whether an enumerator at ``position`` directly follows the previous course's
    punctuation, 'and', THENCE or a line break (bounded look-back, no full-gap scan)."""
    end = position
    while end > previous_end and text[end - 1].isspace():
        end -= 1
    if "\n" in text[end:position]:
        return True
    return bool(_GAP_END.search(text, max(previous_end, end - 8), end))


def _course_enumerations(text: str) -> tuple[list[CourseList], list[CourseListHeader]]:
    """Find each enumerated course list: a header or THENCE, then 1, 2, 3, ... in order.

    Each enumerator after the first must directly follow the previous course's
    punctuation (or a line break), so parenthetical numbers elsewhere ("Lot (2)",
    "(Tax ID 12-34)", "(100.00 feet)") are never taken for course numbers. Ordinal
    words ("First,") enumerate only after a real header and as a sequence of two or
    more, so prose such as "THENCE first North ..." keeps its wording. Letters
    ("(a)", "(b)") enumerate only as a sequence of two or more.
    """
    thence_starts = [m.start() for m in _THENCE.finditer(text)]
    headers = _course_list_headers(text, thence_starts)
    header_ends = [header.core_end for header in headers]
    styles = [list(style.finditer(text)) for style in _ENUMERATOR_STYLES]
    ordinal_style = len(styles) - 1
    letter_style = _ENUMERATOR_STYLES.index(_LETTER_ENUMERATOR)
    cursors = [0] * len(styles)

    def opening(match: Match[str], ordinal: bool) -> tuple[int, CourseListHeader | None] | None:
        if _enumerator_number(match) != 1:
            return None
        found = _list_opening(text, match.start(), headers, header_ends, thence_starts)
        if found is None or (ordinal and found[1] is None):
            return None
        return found

    found_lists: list[CourseList] = []
    position = 0
    while True:
        best: CourseList | None = None
        for style_index, matches in enumerate(styles):
            ordinal = style_index == ordinal_style
            needs_two = ordinal or style_index == letter_style
            while cursors[style_index] < len(matches) and (
                matches[cursors[style_index]].start() < position
            ):
                cursors[style_index] += 1
            for index in range(cursors[style_index], len(matches)):
                first = matches[index]
                if best is not None and first.start() > best.enumerators[0].start():
                    break
                start_header = opening(first, ordinal)
                if start_header is None:
                    continue
                sequence = [first]
                for offset in range(index + 1, len(matches)):
                    candidate = matches[offset]
                    if opening(candidate, ordinal) is not None:
                        break  # the next list begins
                    if _enumerator_number(candidate) == len(sequence) + 1 and _continues_list(
                        text, sequence[-1].end(), candidate.start()
                    ):
                        sequence.append(candidate)
                if needs_two and len(sequence) < 2:
                    continue
                course_list = CourseList(start_header[0], start_header[1], tuple(sequence))
                if (
                    best is None
                    or first.start() < best.enumerators[0].start()
                    or len(sequence) > len(best.enumerators)
                ):
                    best = course_list
                break
        if best is None:
            return found_lists, headers
        found_lists.append(best)
        position = best.enumerators[-1].end()


_COURSE_SEGMENT_SPLIT = re.compile(r";|\bTHENCE\b", re.IGNORECASE)


def _courses_after_header(text: str, header: CourseListHeader) -> int:
    """Courses (THENCE/semicolon segments) that follow a header within its tract."""
    opening = _HEADER_END.match(text, header.core_end)
    tail = text[opening.end() if opening is not None else header.core_end :]
    boundary = _METADATA_BOUNDARY.search(tail)
    if boundary:
        tail = tail[: boundary.start()]
    return sum(1 for part in _COURSE_SEGMENT_SPLIT.split(tail) if re.search(r"[A-Za-z]", part))


def _count_mismatches(
    text: str, lists: list[CourseList], headers: list[CourseListHeader]
) -> list[tuple[CourseListHeader, int, int]]:
    """(header, declared, found) for each counted header its enumerated courses do not satisfy.

    A header opening a list must match its length. A header inside a deed-numbered
    list ("...; thence along X, the following two courses; thence (4) ...") needs at
    least that many enumerated courses after it. A counted header with no
    enumeration needs at least that many courses after it in the tract (the list's
    end is not marked, so "at least" is the honest check); fewer is a mismatch.
    """
    mismatches = []
    # A bare THENCE can open an intervening list before the header's own list.
    opened_counts: dict[CourseListHeader, int] = {}
    for course_list in lists:
        if course_list.header is not None:
            opened_counts.setdefault(course_list.header, len(course_list.enumerators))
    current = 0
    for header in headers:
        if header.declared is None:
            continue
        found = opened_counts.get(header)
        # Headers and non-overlapping lists are both in source order.
        while current < len(lists) and lists[current].enumerators[-1].start() < header.start:
            current += 1
        if current < len(lists):
            enumerators = lists[current].enumerators
            if enumerators[0].start() < header.start < enumerators[-1].start():
                after = sum(1 for m in enumerators if m.start() > header.start)
                found = min(header.declared, after)
        if found is None:
            after = _courses_after_header(text, header)
            found = header.declared if after >= header.declared else after
        if found != header.declared:
            mismatches.append((header, header.declared, found))
    return mismatches


def _is_inline(text: str, match: Match[str]) -> bool:
    position = match.start()
    while position > 0 and text[position - 1] in " \t":
        position -= 1
    return position > 0 and text[position - 1] != "\n"


def analyze_course_lists(
    text: str,
    *,
    _enumerations_fn: Callable[[str], tuple[list[CourseList], list[CourseListHeader]]]
    | None = None,
) -> CourseListAnalysis:
    """Detect course-list headers and enumerations once for a tract's text."""
    enumerate_courses = _enumerations_fn if _enumerations_fn is not None else _course_enumerations
    lists, headers = enumerate_courses(text)
    mismatched = _count_mismatches(text, lists, headers)

    pieces: list[str] = []
    length = 0
    cursor = 0
    item_starts: set[int] = set()
    list_starts: set[int] = set()
    for course_list in lists:
        if not course_list.enumerators[0].group(1).isdigit():
            pass  # ordinal words never split as numbered lines, so always rewrite them
        elif not any(_is_inline(text, match) for match in course_list.enumerators):
            continue  # a digit list already one course per line splits as numbered lines
        for match in course_list.enumerators:
            head_end = match.start()
            while head_end > cursor and text[head_end - 1] in " \t":
                head_end -= 1
            # The enumerator replaces a THENCE keyword it follows ("thence (2) ...").
            thence = _TRAILING_THENCE.search(text, max(cursor, head_end - 40), head_end)
            if thence is not None:
                head_end = thence.start()
                while head_end > cursor and text[head_end - 1] in " \t":
                    head_end -= 1
            line = text[cursor:head_end]
            if head_end > 0 and text[head_end - 1] != "\n":
                line += "\n"
            pieces.append(line)
            length += len(line)
            item_starts.add(length)
            if match is course_list.enumerators[0]:
                list_starts.add(length)
            marker = f"({_enumerator_number(match)}) "
            pieces.append(marker)
            length += len(marker)
            cursor = match.end()
            while cursor < len(text) and text[cursor] == " ":
                cursor += 1
    pieces.append(text[cursor:])
    broken = _join("", pieces)
    return CourseListAnalysis(
        source=text,
        text=broken,
        lists=tuple(lists),
        mismatches=tuple((declared, found) for _header, declared, found in mismatched),
        mismatch_headers=tuple(
            course_list_header_text(text, header) for header, _declared, _found in mismatched
        ),
        item_starts=frozenset(item_starts),
        list_starts=frozenset(list_starts),
        has_numbered_markers=_NUMBERED_LINE.search(broken) is not None,
    )


def break_inline_course_enumerators(text: str) -> str:
    """Put each enumerated course of a course list on its own '(n)' line.

    Only a sequence 1, 2, 3, ... that follows a course-list header or THENCE is
    rewritten; the enumerator is not deed language about the course itself.
    """
    return analyze_course_lists(text).text


def course_list_count_mismatches(text: str) -> list[tuple[int, int]]:
    """Return (declared, found) for each header whose stated count is not satisfied."""
    return list(analyze_course_lists(text).mismatches)


def _enumerated_parts(analysis: CourseListAnalysis) -> list[str]:
    """Split text holding course lists; re-split on THENCE only within lists.

    The leading text, the text holding a list's header, and the list's courses are
    THENCE-split; a course numbered on its own line outside any list keeps its
    wording whole ("to a point, thence running with said line").
    """
    text = analysis.text
    bounds = []
    previous = 0
    for match in _NUMBERED_SPLIT.finditer(text):
        bounds.append((previous, match.start()))
        previous = match.end()
    bounds.append((previous, len(text)))
    parts: list[str] = []
    for index, (start, end) in enumerate(bounds):
        part = text[start:end]
        following = bounds[index + 1][0] if index + 1 < len(bounds) else None
        within = index == 0 or start in analysis.item_starts or following in analysis.list_starts
        if within:
            parts.extend(_split(_THENCE, part))
        else:
            parts.append(part)
    return parts


class CallFragment(NamedTuple):
    """One fragment of a split description.

    ``preamble`` marks a fragment opening with BEGINNING/COMMENCING/POB/POINT, which
    is not itself a call; its ``text`` is kept so a course inside it is never lost.
    ``closing_text`` is the wording cut from the end of the call ("Containing 1 acre.
    ..."), kept for the same reason.
    """

    text: str
    preamble: bool = False
    closing_text: str = ""


def unlisted_course_lists(text: str) -> CourseListAnalysis:
    """Return the analysis of ``text`` read without course-list detection."""
    return CourseListAnalysis(
        source=text,
        text=text,
        lists=(),
        mismatches=(),
        mismatch_headers=(),
        item_starts=frozenset(),
        list_starts=frozenset(),
        has_numbered_markers=_NUMBERED_LINE.search(text) is not None,
    )


_PREAMBLE_FRAGMENT = re.compile(r"^\s*(?:BEGINNING|COMMENCING|POB|POINT)", re.IGNORECASE)


def split_into_calls(text: str, *, course_lists: CourseListAnalysis | None = None) -> list[str]:
    """Split text into individual THENCE calls.

    Handles multiple formats:
    - Numbered (1., 2., 3.; 1), 2); (1), (2))
    - THENCE keyword separated
    - Semicolon separated

    Args:
        text: Legal description text
        course_lists: The text's precomputed ``analyze_course_lists`` result

    Returns:
        List of call strings; BEGINNING/COMMENCING fragments are dropped
        (``split_call_fragments`` reports them).
    """
    return [
        fragment.text
        for fragment in split_call_fragments(text, course_lists=course_lists)
        if not fragment.preamble
    ]


def split_call_fragments(
    text: str,
    *,
    course_lists: CourseListAnalysis | None = None,
    _analyze_fn: Callable[[str], CourseListAnalysis] | None = None,
) -> list[CallFragment]:
    """Split text as ``split_into_calls`` does, keeping the preamble fragments it drops.

    Fragments are in source order; a preamble fragment's text is stripped only.
    """
    analyze = _analyze_fn if _analyze_fn is not None else analyze_course_lists
    analysis = course_lists if course_lists is not None else analyze(text)
    if analysis.item_starts:
        parts = _enumerated_parts(analysis)
    elif _NUMBERED_LINE.search(text):
        parts = _split(_NUMBERED_SPLIT, text)
    elif _THENCE.search(text):
        parts = _split_header_led_parts(_split(_THENCE, text))
    else:
        parts = split_outside_brackets(text)

    calls = []
    for part in parts:
        cleaned = part.strip()
        if not cleaned:
            continue

        if _PREAMBLE_FRAGMENT.match(cleaned):
            calls.append(CallFragment(cleaned, preamble=True))
            continue

        cleaned = _sub(r"^(?:\(\d+\)|\([A-Za-z]\)|\d+[.)])\s+", "", cleaned)

        # Truncate at metadata section boundaries (e.g., "THE ABOVE DESCRIBED",
        # "CONTAINING", "BEING the same").  The pattern is sentence-boundary
        # anchored (". KEYWORD") so mid-call phrases are not affected.
        boundary = _METADATA_BOUNDARY.search(cleaned)
        closing_text = ""
        if boundary:
            closing_text = cleaned[boundary.start() + 1 :].strip()
            cleaned = cleaned[: boundary.start()]

        cleaned = _trim_clause_tail(cleaned)

        if cleaned and calls and not calls[-1].preamble and PASSING_PIECE.match(cleaned):
            # A ';'-separated passing call belongs to the course before it; with no
            # course before it, it stays a fragment of its own and fails closed.
            calls[-1] = CallFragment(
                calls[-1].text + "; " + cleaned,
                closing_text=f"{calls[-1].closing_text} {closing_text}".strip(),
            )
        elif cleaned:
            calls.append(CallFragment(cleaned, closing_text=closing_text))

    return calls
