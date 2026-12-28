"""Tract/parcel heading markers, sentence breaks, and traverse-counting primitives."""

from __future__ import annotations

import re
from collections.abc import Sequence

from mp_models import RoleBasis, TractType

from .metadata import (
    _ENUMERATOR_STYLES,
    STRUCTURE_BREAK,
    VERBATIM_BEARING,
    analyze_course_lists,
    ends_sentence,
)
from .units import LENGTH_NUMBER, LENGTH_UNIT

# TRACT/PARCEL [#|NO.] ID, where ID is a whole token: a number with an optional
# letter (2B), a Roman numeral, a single letter, or a spelled number, optionally
# hyphenated (A-1). NO is a whole token ("NO.", "NO 2", "NO #2"), never the
# start of a word ("TRACT NOW"). [IVX]+ precedes [A-Z] so "TRACT III" captures "III"; the
# closing \b rejects ordinary words ("TRACT OF LAND", "Parcel Info").
_MARKER = re.compile(
    r"\b(?P<kind>TRACT|PARCEL)\s+(?:#\s*|NO(?:\.|\s*#|\s)\s*)?"
    r"(?P<id>(?:\d+[A-Z]?|[IVX]+|[A-Z]"
    r"|ONE|TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN|ELEVEN|TWELVE)"
    r"(?:-(?:\d+|[A-Z]))?)"
    # "TRACT 12th": an ordinal suffix belongs to the number, never a letter ID.
    r"(?:(?<=\d)(?:st|nd|rd|th))?\b",
    re.IGNORECASE,
)

# SCHEDULE A-1 (one property per schedule in a multi-property deed); a lone "Schedule A"
# names the attachment, not a tract.
_SCHEDULE_MARKER = re.compile(r"\b(?P<kind>SCHEDULE)\s+(?P<id>[A-Z]-?\d+)\b", re.IGNORECASE)

# Include the full POB opening so extracted tracts retain their original wording.
_BEGINNING_PATTERN = re.compile(
    r"\b(?:(?:POINT(?:\s+AND\s+PLACE)?|PLACE)\s+OF\s+)?BEGINNING\s+(?:at|in)\b",
    re.IGNORECASE,
)

# Closure to POB
_POB_CLOSE_PATTERN = re.compile(
    r"(?:POINT\s+(?:AND\s+PLACE\s+)?OF\s+BEGINNING|place\s+of\s+BEGINNING|POB)\b",
    re.IGNORECASE,
)


# What follows the marker ID decides whether the marker is a heading.
# Strong: the marker's own colon, or a description opener directly after it
# (optionally across a line break or heading punctuation).
_STRONG_TERMINATOR = re.compile(
    r"[ \t]*:|\s*(?:[.\-\u2013\u2014]\s*)?"
    r"(?:(?:(?:POINT(?:\s+AND\s+PLACE)?|PLACE)\s+OF\s+)?BEGINNING|COMMENCING|ALL\s+THAT)\b",
    re.IGNORECASE,
)
# Weak: end of line/text, a period, or a heading dash not glued to the next word.
# Valid only when the marker is in heading position.
_WEAK_TERMINATOR = re.compile(r"[ \t]*(?:\n|$|\.|[\-\u2013\u2014](?![A-Za-z0-9]))", re.IGNORECASE)
# An uppercase TRACT/PARCEL in heading position is a heading whatever prose
# follows its ID ("TRACT 2 Situate in ...", "PARCEL TWO being all that lot"),
# unless that prose is reference wording ("TRACT 2 of the Smith subdivision",
# "PARCEL 2 as shown on", "TRACT 4567 on said map") or a recital opener.
_UPPERCASE_REFERENCE_AFTER_ID = re.compile(
    r"[ \t]*(?:(?:of|as|on|per|and|or|thence)\b|&|in\s+said\b"
    r"|being\s+(?:the\s+same|part\s+of|a\s+part\s+of)\b"
    # Predicate/recital words that cannot start a description heading
    # ("TRACT 1 CONTAINING 0.23 ACRES", "PARCEL 2 IS EXCEPTED THEREFROM").
    r"|(?:containing|contains|is|are|was|herein|hereinabove|hereinbefore|above|described"
    r"|aforesaid|excepted|excepting|subject|shall|conveyed|recorded)\b)",
    re.IGNORECASE,
)
# Sentence breaks that put the following marker in heading position.
_HEADING_POSITION_BREAKS = (".", ":", ";")
# A markdown heading prefix before the marker: any '#' run at a line start, or
# '##'+ after whitespace (normalization flattens newlines; a lone mid-line '#'
# is a number sign, not a heading).
_MARKDOWN_HEADING_PREFIX = re.compile(r"(?:(?:^|\n)[ \t]*#{1,6}|\s#{2,6})[ \t]*$")
# Label for text with boundary calls before the first marker; no heading is invented.
UNLABELLED_TRACT_LABEL = "Unlabelled tract"
# (tract_text, label, tract_type, role_basis): ``split_into_tracts_with_basis``.
BasedSegment = tuple[str, str, TractType, RoleBasis]
# A bearing or curve phrase: a direction word, an N/S-prefixed bearing, or a curve/arc.
_COURSE_WORD = (
    r"(?:(?:north|south|east|west)(?:erly|wardly)?(?![A-Za-z])"
    r"|[NS]\s*\.?\s*\d|(?:curve|arc)s?(?![A-Za-z])|curv(?:ed|ing)\b)"
)
# A course's enumerator in the course parser's own grammar (``_ENUMERATOR_STYLES``:
# "(1)", "1)", "1.", "(a)", "First,").
_COURSE_ENUMERATOR = r"(?:(?:" + "|".join(style.pattern for style in _ENUMERATOR_STYLES) + r")\s*)?"
# A THENCE that opens a real course: directly followed (after a comma or the course's
# enumerator: "thence, N ...", "thence (1) North ...", "thence 1) N ...") by a
# direction word or letter, or by along/with/by ... then a bearing or curve phrase in
# the same clause. OCR/table noise ("thence colspan=3", "thence in Southeasterly
# direction") is not mistaken for a boundary description. Numbering never changes
# which courses are recognised.
_THENCE_COURSE = re.compile(
    r"\bTHENCE[\s,]+" + _COURSE_ENUMERATOR + r"(?:"
    r"(?:(?:due|running)\s+)?(?:north|south|east|west|[NSEW]{1,2})(?:erly|wardly)?(?![A-Za-z])"
    r"|(?:along|with|by)\b[^;\n]{0,100}?" + _COURSE_WORD + r")",
    re.IGNORECASE,
)
# Parenthetical and comma after a marker ID are transparent to the heading test.
_TRANSPARENT_AFTER_ID = re.compile(r"(?:[ \t]*\([^()\n]*\))?(?:[ \t]*,)?")
# Words that make a following marker a reference to another parcel
# ("corner of Parcel 2", "lying in Tract 4567"), even across an OCR line break.
_REFERENCE_WORD_BEFORE = re.compile(
    r"\b(?:of|to|said|adjoining|adjacent|along|from|with|in|within|being)\s*$", re.IGNORECASE
)


# A marker segment that is a title recital ("TRACT #1: BEING the same lands and
# premises which became vested in ... by deed ..."), not a boundary description.
_RECITAL_OPENER = re.compile(
    r"^[^\n]{0,40}?\bBEING\s+(?:all\s+of\s+)?the\s+same\s+"
    r"(?:lands?|premises|property|tract|parcel|lot)\b",
    re.IGNORECASE,
)
_RECITAL_CONVEYANCE = re.compile(r"\b(?:conveyed|vested|deed|recorded)\b", re.IGNORECASE)
# A measured distance; a recital may name directions ("lying Northerly of ...",
# even "thence Westerly of ...") but states no course distance.
_COURSE_DISTANCE = re.compile(
    rf"{LENGTH_NUMBER}\s*{LENGTH_UNIT}",
    re.IGNORECASE,
)


# A line that runs on into a description on the next line: it ends with continuing
# punctuation, a forward-pointing phrase or a connective word ("described as follows:",
# "10 feet wide,", "over the following", "described as").
_LINE_CONTINUES = re.compile(
    r"(?:[,:;\-\u2013\u2014]|\b(?:as|of|to|over|across|through|upon|along|and|in|on|by"
    r"|the|an?|being|follows|following|described|viz))\s*$",
    re.IGNORECASE,
)
# A description opening its own line (normalization keeps a line break before a
# BEGINNING but flattens the paragraph break before it).
_LINE_DESCRIPTION = re.compile(
    r"\n[ \t]*(?:(?:POINT(?:\s+AND\s+PLACE)?|PLACE)\s+OF\s+)?(?:BEGINNING|COMMENCING)\b",
    re.IGNORECASE,
)


# How far past a description's start ``_grant_takes`` reads for the line it opens.
_OPENING_LOOKAHEAD = 20
# A period closing a course's enumerator after THENCE ("thence 2. N 80° E") ends no
# sentence.
_ENUMERATOR_BEFORE_PERIOD = re.compile(r"\bTHENCE[\s,]+\d{1,3}$", re.IGNORECASE)


def _sentence_break(text: str, start: int, end: int) -> int | None:
    """Return where the sentence from ``start`` breaks before ``end``, or None.

    The one sentence-end rule of this module. A sentence breaks at a sentence-ending
    period (``ends_sentence``: never at an initial, abbreviation or decimal, nor at a
    course's enumerator: "thence 2. N 80° E"), at document structure
    (``STRUCTURE_BREAK``: a paragraph break, a markdown heading, bullet or table
    border, an HTML tag), or at a line break before a description opening its own line
    when the line before does not run on into it (``_LINE_CONTINUES``): normalization
    reduces a paragraph break before a BEGINNING to one line break ("SUBJECT to a
    right of way over the driveway\nBEGINNING ..."). Returns the period's position, or
    where the structure or line break starts.
    """
    structure = STRUCTURE_BREAK.search(text, start, end)
    limit = end if structure is None else structure.start()
    for line in _LINE_DESCRIPTION.finditer(text, start, limit):
        if not _LINE_CONTINUES.search(text, start, line.start()):
            limit = line.start()
            break
    period = next(
        (
            i
            for i in range(start, limit)
            if text[i] == "."
            and ends_sentence(text, i)
            and not _ENUMERATOR_BEFORE_PERIOD.search(text, max(0, i - 16), i)
        ),
        None,
    )
    if period is not None:
        return period
    return None if limit == end else limit


def _sentence_limit(text: str, start: int, end: int) -> int:
    """Return where the sentence from ``start`` ends (``_sentence_break``), at most ``end``."""
    found = _sentence_break(text, start, end)
    return end if found is None else found


_COMMENCING = re.compile(r"\bCOMMENCING\b", re.IGNORECASE)


# A complete course: a quadrant bearing and a measured distance in the same clause.
# The bearing is any form the course parser reads verbatim (``VERBATIM_BEARING``:
# symbols, words, dashed DMS, symbol-less "N 80 E"); one it then cannot parse fails
# its course closed rather than being set aside.
_COMPLETE_COURSE = re.compile(
    VERBATIM_BEARING.pattern + r"[^;]{0,80}?" + _COURSE_DISTANCE.pattern,
    re.IGNORECASE,
)
# Course wording: any THENCE, or a complete course. A bearing alone ("lying north of
# a line running N 80 degrees E from the pin") locates a dividing line; it is no course.
_TRAVERSE_WORDING = re.compile(r"\bTHENCE\b|" + _COMPLETE_COURSE.pattern, re.IGNORECASE)


# A point of beginning reached by a course ("to the point of beginning", "to the POB").
_POB_REACHED = re.compile(
    r"\bto\s+(?:(?:the|said|a|aforesaid|original|true|initial)\s+)*" + _POB_CLOSE_PATTERN.pattern,
    re.IGNORECASE,
)


def _opening_after(text: str, start: int, end: int | None = None) -> int | None:
    """Return where the first description after ``start`` (before ``end``) opens.

    Its BEGINNING at/in or COMMENCING (never a point of beginning reached: "to the point
    of beginning at ..."), or else its first THENCE course; None without one.
    """
    end = len(text) if end is None else end
    found = [
        match.start()
        for match in (
            next(
                (
                    m
                    for m in _BEGINNING_PATTERN.finditer(text, start, end)
                    if not _reached_before(text, m.start())
                ),
                None,
            ),
            _COMMENCING.search(text, start, end),
            _THENCE_COURSE.search(text, start, end),
        )
        if match is not None
    ]
    return min(found, default=None)


def _after_boundary(boundary_ends: Sequence[int], position: int) -> bool:
    """Return whether any of the (sorted) ``boundary_ends`` is at or before ``position``."""
    return bool(boundary_ends) and boundary_ends[0] <= position


def _opener_start(match: re.Match[str]) -> int:
    """Return where an ``_EASEMENT_OPENER`` match's opener word starts."""
    return match.start("open") if match["open"] else match.start("also")


# Fewest courses of a closed boundary: two (a curve and its chord line); a description
# that COMMENCES, or reaches "the true point of beginning", with fewer than three is a
# tie to the point of beginning.
_BOUNDARY_COURSES = 2
_TIE_BOUNDARY_COURSES = 3


def _course_count(text: str, start: int, end: int) -> int:
    """Return how many courses ``text[start:end]`` states.

    In each ';'-separated clause every THENCE opens a course, and a complete course
    (bearing and distance) before its first THENCE is one more ("BEGINNING ... S 61° W
    50 feet; thence ...", "Beginning ...; S 80-00-00 E 10 feet; S 10-00-00 W 10 feet;
    ..."). An enumerated course list is read as the course parser reads it
    (``analyze_course_lists``): its enumerators are its courses, in place of the THENCE
    words within it ("thence the following four courses: (1) ..., (2) ..., (3) ... and
    (4) ..." states four, as does "thence (1) ...; thence (2) ...; ...").

    Callers compare the count with at most ``_TIE_BOUNDARY_COURSES``; once THENCE
    courses reach it the lists are not read again (the course parser reads each
    tract's lists once).
    """
    courses = 0
    clause_starts = [start, *(i + 1 for i in range(start, end) if text[i] == ";")]
    for clause_start, clause_end in zip(clause_starts, [*clause_starts[1:], end], strict=True):
        first = _THENCE_WORD.search(text, clause_start, clause_end)
        courses += len(_THENCE_WORD.findall(text, clause_start, clause_end)) + bool(
            _COMPLETE_COURSE.search(text, clause_start, first.start() if first else clause_end)
        )
    if courses >= _TIE_BOUNDARY_COURSES:
        return courses
    segment = text[start:end]
    for course_list in analyze_course_lists(segment).lists:
        last = course_list.enumerators[-1].end()
        courses += len(course_list.enumerators) - len(
            _THENCE_WORD.findall(segment, course_list.start, last)
        )
    return courses


def _describes_traverse(text: str, start: int, end: int) -> bool:
    """Return whether ``text[start:end]`` describes an exception traverse.

    A traverse has courses (``_course_count``): two or more, or one reaching a point of
    beginning. A single bearing and distance ("lying North of a line running N 80° E
    100 feet from the pin", "a line running thence N 80° E 100 feet to the river")
    locates a dividing line; it is no traverse.
    """
    courses = _course_count(text, start, end)
    return courses >= 2 or (courses == 1 and _POB_REACHED.search(text, start, end) is not None)


def _is_title_recital(segment: str) -> bool:
    """Return whether a marker segment is a BEING-the-same recital with no boundary call.

    A boundary call needs a BEGINNING clause or a recognised THENCE course with a
    measured distance; direction words alone in a recital are not courses.
    """
    if not (_RECITAL_OPENER.match(segment) and _RECITAL_CONVEYANCE.search(segment)):
        return False
    if _BEGINNING_PATTERN.search(segment):
        return False
    return not any(
        _COURSE_DISTANCE.search(segment, course.end(), course.end() + 200)
        for course in _THENCE_COURSE.finditer(segment)
    )


def _inside_open_description(prefix: str) -> bool:
    """Return whether a BEGINNING in prefix has no later point-of-beginning closure."""
    starts = list(_BEGINNING_PATTERN.finditer(prefix))
    if not starts:
        return False
    return _POB_CLOSE_PATTERN.search(prefix, starts[-1].end()) is None


# A description opener; with no course before it, the marker's own text begins a
# description ("Parcel 2 being all that lot BEGINNING at a pin").
_DESCRIPTION_OPENER = re.compile(
    r"\b(?:(?:POINT(?:\s+AND\s+PLACE)?|PLACE)\s+OF\s+)?BEGINNING\b|\bCOMMENCING\b|\bALL\s+THAT\b",
    re.IGNORECASE,
)
# Wording right after an ID that makes the marker a reference whatever follows.
_REFERENCE_AFTER_ID = re.compile(
    r"[ \t]*(?:(?:of|as|on|per|thence)\b|in\s+said\b"
    r"|being\s+(?:the\s+same|part\s+of|a\s+part\s+of)\b)",
    re.IGNORECASE,
)


def _opens_description_before_course(text: str, end: int) -> bool:
    """Return whether a description opener precedes any THENCE course after a marker ID.

    Looks only at the marker's own segment, up to the next TRACT/PARCEL marker.
    """
    following = _MARKER.search(text, end)
    segment = text[end : following.start() if following else len(text)]
    opener = _DESCRIPTION_OPENER.search(segment)
    if opener is None:
        return False
    course = _THENCE_COURSE.search(segment)
    return course is None or opener.start() < course.start()


def _is_heading_marker(text: str, match: re.Match[str]) -> bool:
    """Return whether a TRACT/PARCEL match is a heading rather than a reference.

    A heading is a whole heading unit: nothing but a terminator follows its ID.
    A marker followed by ordinary prose ("Parcel 2 on a plan", "Tract 4567,
    thence", "Parcel 3; THENCE") is a reference.

    * Strong terminator (own colon, or BEGINNING/COMMENCING/ALL THAT next):
      a heading anywhere, including headings the normalizer merged into the
      preceding sentence, except a reference-word mention inside a boundary
      description that is still open ("BEGINNING at a point lying in
      Tract 4567 BEGINNING ...").
    * Heading position (start of text, after a sentence break . : ; or behind a
      markdown '#' prefix) is required otherwise. There a weak terminator (end of
      line, '.', spaced dash) makes any marker a heading, and an uppercase
      TRACT/PARCEL is a heading whatever follows its ID unless reference or
      recital wording does ("TRACT 2 of ...", "PARCEL 2 as shown", "TRACT 2
      BEING THE SAME ..."). Titlecase or lowercase markers followed by prose
      stay references unless the segment opens a description (BEGINNING,
      COMMENCING, ALL THAT) before any THENCE course and the previous description
      is closed. Leading text with calls is kept as its own tract by
      split_on_markers, so an OCR-dropped heading no longer loses data.
    """
    prefix = text[: match.start()]
    skipped = _TRANSPARENT_AFTER_ID.match(text, match.end())
    end = skipped.end() if skipped else match.end()
    if _STRONG_TERMINATOR.match(text, end):
        return not (_REFERENCE_WORD_BEFORE.search(prefix) and _inside_open_description(prefix))
    stripped = prefix.rstrip()
    heading_position = (
        not stripped
        or stripped.endswith(_HEADING_POSITION_BREAKS)
        or _MARKDOWN_HEADING_PREFIX.search(prefix) is not None
    )
    if not heading_position:
        return False
    if _WEAK_TERMINATOR.match(text, end):
        return True
    # Structural signal, in any case: the prior description is closed and this
    # segment opens its own description before any course.
    if (
        not _REFERENCE_AFTER_ID.match(text, end)
        and not _inside_open_description(prefix)
        and _opens_description_before_course(text, end)
    ):
        return True
    # Heading position already excludes a marker right after a reference word.
    return match["kind"].isupper() and not _UPPERCASE_REFERENCE_AFTER_ID.match(text, end)


def find_tract_markers(
    text: str,
) -> list[tuple[int, str, str]]:
    """Find explicit TRACT, PARCEL or SCHEDULE markers.

    Returns: list of (position, label, marker_kind)
    """
    matches = sorted(
        [*_MARKER.finditer(text), *_SCHEDULE_MARKER.finditer(text)], key=lambda m: m.start()
    )
    return [
        (
            m.start(),
            f"{m['kind'].capitalize()} "
            + (m["id"].upper() if m["kind"].lower() == "schedule" else m["id"]),
            m["kind"].lower(),
        )
        for m in matches
        if _is_heading_marker(text, m)
    ]


def _label_key(label: str) -> str:
    """Identity of a tract label for folding: the ID's case is not significant.

    The displayed label stays the first occurrence's wording ("Tract ONE").
    Number spellings are not folded: the codebase keeps no word-to-digit mapping
    for tract IDs, so "Tract ONE" and "Tract 1" remain distinct tracts.
    """
    return label.casefold()


# A point of beginning reached ("to the point of beginning at ..."), not an opening.
_REACHED_MODIFIER = re.compile(r"a|the|said|aforesaid|original|true|initial", re.IGNORECASE)
_REACHED_BEFORE = re.compile(
    rf"\b(?:to|being)\s+(?:(?:{_REACHED_MODIFIER.pattern})\s+)*$", re.IGNORECASE
)


def _reached_before(text: str, end: int) -> bool:
    """Look back through just the possible modifiers, including OCR spacing."""
    pos = end
    while pos and text[pos - 1].isspace():
        while pos and text[pos - 1].isspace():
            pos -= 1
        stop = pos
        while pos and text[pos - 1].isalpha():
            pos -= 1
        if not _REACHED_MODIFIER.fullmatch(text, pos, stop):
            break
    return _REACHED_BEFORE.search(text, pos, end) is not None


def _beginning_starts(text: str) -> list[re.Match[str]]:
    """Keep POB openings; exclude references reached 'to' or 'being' the POB."""
    openings = []
    previous_end = 0
    for match in _BEGINNING_PATTERN.finditer(text):
        # A reaching phrase cannot span another "BEGINNING at/in".
        if not _REACHED_BEFORE.search(text, previous_end, match.start()):
            openings.append(match)
        previous_end = match.end()
    return openings


_THENCE_WORD = re.compile(r"\bTHENCE\b", re.IGNORECASE)
# A point of beginning reached by a tie and followed by more courses ("... to a point
# and place of beginning, thence; (1) ...") is not the description's closure.
_POB_CONTINUES = re.compile(r"\s*[,;]?\s*thence\b", re.IGNORECASE)


# A description opens at its commencement or point of beginning.
_DESCRIPTION_OPENING = re.compile(r"\b(?:COMMENCING|BEGINNING)\s+at\b", re.IGNORECASE)
_CLAUSE_KEYWORD = re.compile(
    r"\b(?:(?:LESS\s+AND\s+)?EXCEPT(?:ING)?|EXCLUDING|ALSO|INCLUDING|EASEMENT)\b", re.IGNORECASE
)


# Wording between an easement and the description after it ("ALSO all that lot")
# is that description's lead-in; punctuation alone is no lead-in.
_LEAD_IN_PUNCTUATION = " \t\n.;,:"


# How far past a description's opening a parcel intro is read (``_grant_takes``).
_LABEL_LOOKAHEAD = 40


# Any course wording: a THENCE course, a complete course or a description opening.
_COURSE_TEXT = re.compile(
    _THENCE_COURSE.pattern + "|" + _COMPLETE_COURSE.pattern + r"|\b(?:BEGINNING|COMMENCING)\b",
    re.IGNORECASE,
)


def _sentence_start(text: str, position: int) -> int:
    """Return where the sentence holding ``position`` starts.

    After the last document structure (``STRUCTURE_BREAK``: a paragraph break, a
    markdown heading, a table border, an HTML tag) or sentence-ending period before it.
    """
    start = 0
    for brk in STRUCTURE_BREAK.finditer(text, 0, position):
        start = brk.end()
    period = text.rfind(".", start, position)
    while period >= 0 and not ends_sentence(text, period):
        period = text.rfind(".", start, period)
    return max(start, period + 1)
