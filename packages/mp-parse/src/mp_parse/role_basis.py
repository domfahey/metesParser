"""Allow-listed description role basis classification (single, heading, inferred)."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Sequence

from mp_models import RoleBasis, TractType, is_boundary_tract

from .metadata import STRUCTURE_BREAK, ends_sentence
from .tract_grammar import (
    _EXCLUDING_LEAD,
    _LAND_NOUN,
    _LOCATING_BEFORE,
    _NAMED_PARCEL_DESCRIBED,
    _OF_RECORD,
    _PARCEL_LAND_LEAD,
    _RIGHTS_RECITAL,
    _after_joined_lead,
)
from .tract_index import _index, _TextIndex
from .tract_markers import (
    _ENUMERATOR_BEFORE_PERIOD,
    _LINE_CONTINUES,
    _LINE_DESCRIPTION,
    _MARKER,
    _OPENING_LOOKAHEAD,
    UNLABELLED_TRACT_LABEL,
    BasedSegment,
    _opening_after,
    _sentence_start,
    find_tract_markers,
)

# --- r59: the certain role bases are allow-listed ---------------------------------------
#
# Role wording: a noun naming land as an easement or a right in it ("easement", "right of
# way", "right of ingress", "the right to construct", "ingress and egress"), or a verb
# reciting, taking or reserving ("subject to", "together with", "except", "exclude",
# "reserve", "save", "less", "deduct"). Plural "easements" and "rights of way" name no
# specific easement (a generic recital); "more or less", "or less" and "less than" take
# nothing. "License" and "the right to convey" are left out: surveyors' license numbers
# and the grantor's covenants fill deed forms.
_ROLE_NOUN = (
    r"easement(?!s)|right[\s-]+of[\s-]+way|(?:rights?|privileges?)\s+(?:of\s+(?:ingress|egress"
    r"|access|passage|use)|to\s+(?:use|construct|reconstruct|install|lay|maintain|operate"
    r"|repair|replace|inspect|enter|pass|cross|travel|access|drain|park|erect|place|excavate"
    r"|remove)\b)"
    r"|ingress|egress"
)
_RECITAL_VERB = (
    r"(?:under\s+and\s+)?subject\s+to|together\s+with|reserv(?:e|es|ed|ing|ations?)"
    r"|except(?:s|ed|ing|ions?)?|exclud(?:e|es|ed|ing)|exclusions?|sav(?:e|ing)"
    r"|(?<!or\s)less(?!\s+than)|deduct(?:s|ed|ing|ions?)?"
)
_ROLE_WORD = re.compile(rf"\b(?:(?P<verb>{_RECITAL_VERB})|(?P<noun>{_ROLE_NOUN}))\b", re.IGNORECASE)
# With no role noun these recite encumbrances or appurtenances ("SUBJECT to easements of
# record", "TOGETHER WITH all improvements"), never land; nor with one recorded elsewhere
# ("SUBJECT to an easement of record").
_GENERIC_VERB = re.compile(r"(?:under\s+and\s+)?subject\s+to|together\s+with", re.IGNORECASE)
# A role noun locating land rather than naming its role ("a portion of the former right
# of way", "lying within the right of way of Main Street", "along the easement line").
_LOCATED_NOUN = re.compile(
    r"\b(?:(?:portions?|parts?|lines?|sides?|corners?|beds?|limits?|edges?|center(?:line)?)\s+of"
    r"|in|into|within|on|upon|along|over|across|through|under|adjoining|adjacent|abutting"
    r"|from|by|at|between|near|beside)\s+(?:(?:the|a|an|said|such|that|this|its|their)\s+)?"
    r"(?:[\w'-]+\s+){0,3}$",
    re.IGNORECASE,
)
# Wording pointing on to a description ("the following", "hereinafter described", "as
# follows", "described below", "the land described as Parcel 2").
_FORWARD_REFERENCE = re.compile(
    r"\b(?:following|herein\s*after|below|as\s+follows|described\s+as)\b", re.IGNORECASE
)
# The parcel's own intro, besides ``_PARCEL_LAND_LEAD`` and ``_NAMED_PARCEL_DESCRIBED``:
# "Being Lot 5", "Being known as", "BEING the same premises", a lot reference ("Lot 5,
# Block 3"), "The land referred to herein", "The premises hereby conveyed", "The property
# consists of".
_OWN_PARCEL_LEAD = re.compile(
    r"\bBEING\s+(?:all\s+(?:of\s+)?|(?:a\s+)?part\s+of\s+)?(?:(?:tax\s+)?lots?\b|known\s+as\b"
    r"|the\s+same\s+(?:lands?|premises|property|tracts?|parcels?|lots?)\b"
    r"|(?:that|those)\s+certain\b|all\s+(?:that|those)\b)"
    r"|(?<![\w-])(?:tax\s+)?lots?\s+(?:no\.?\s*)?\d"
    r"|\bthe\s+(?:lands?|premises|property|real\s+(?:property|estate))\s+(?:referred\s+to"
    r"|herein|hereby|hereinafter|conveyed|situated?|located|lying|consists?)\b",
    re.IGNORECASE,
)
# Wording that introduces a parcel's description without naming land ("Situate in ...,
# bounded and described as follows:").
_INTRO_PHRASE = re.compile(
    r"\b(?:described|as\s+follows|bounded|situated?|lying|located)\b", re.IGNORECASE
)
# A plain heading label after the marker's ID: at most ':', '.' or a dash (markdown
# emphasis allowed), never a parenthetical or words of its own.
_PLAIN_LABEL_END = re.compile(r"[ \t*_]*(?:[:.\-–—](?![\w-])[ \t*_]*)?")
_STRIP_LABEL = " \t\n*_#>.:;,-–—|"


def _sentence_spans(text: str, start: int, end: int) -> list[tuple[int, int, bool]]:
    """Return the sentences of ``text[start:end]`` as (start, end, ended), in one pass.

    The breaks ``_sentence_break`` reads: a sentence-ending period, document structure, a
    line break before a description opening its own line (one at ``end`` included) when
    the line before does not run on. ``ended`` is False for a last sentence that runs on
    into ``end``. Blank sentences are left out.
    """
    breaks: dict[int, int] = {}
    for structure in STRUCTURE_BREAK.finditer(text, start, end):
        breaks.setdefault(structure.start(), structure.end())
    for line in _LINE_DESCRIPTION.finditer(text, start, min(len(text), end + _OPENING_LOOKAHEAD)):
        if line.start() < end and not _LINE_CONTINUES.search(
            text, max(start, line.start() - 200), line.start()
        ):
            breaks.setdefault(line.start(), line.start() + 1)
    period = text.find(".", start, end)
    while period >= 0:
        if ends_sentence(text, period) and not _ENUMERATOR_BEFORE_PERIOD.search(
            text, max(0, period - 16), period
        ):
            breaks.setdefault(period + 1, period + 1)
        period = text.find(".", period + 1, end)
    spans: list[tuple[int, int, bool]] = []
    cursor = start
    for stop in sorted(breaks):
        if stop >= cursor:
            spans.append((cursor, stop, True))
            cursor = max(stop, breaks[stop])
    spans.append((cursor, end, False))
    return [span for span in spans if text[span[0] : span[1]].strip(_STRIP_LABEL)]


def _rights_recital_spans(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Return the rights recitals in ``text[start:end]``: a recital verb and its rights.

    The verb's object is rights (``_RIGHTS_RECITAL``: mineral, oil and gas rights, plural
    easements or rights of way, rights of the public, any portion within a street) naming
    no land after it ("EXCEPTING AND RESERVING all oil, gas and mineral rights", "EXCEPT
    the rights of the public in Main Street", "RESERVING unto the Grantor the coal and
    mining rights"). A second lead after the first ("EXCEPTING AND RESERVING") is part
    of it.
    """
    spans: list[tuple[int, int]] = []
    for word in _ROLE_WORD.finditer(text, start, end):
        if word["verb"] is None or (spans and word.start() < spans[-1][1]):
            continue
        rights = _RIGHTS_RECITAL.match(text, _after_joined_lead(text, word.end(), end), end)
        if rights is not None and not _LAND_NOUN.search(text, rights.end(), end):
            spans.append((word.start(), rights.end()))
    return spans


def _role_words(text: str, start: int, end: int) -> list[re.Match[str]]:
    """Return the role words of ``text[start:end]`` (``_ROLE_WORD``) that name a role.

    Never one inside a rights recital (``_rights_recital_spans``), nor a role noun locating
    land ("a portion of the former right of way", ``_LOCATED_NOUN``). SUBJECT TO and
    TOGETHER WITH are kept (``_only_generic`` reads them).
    """
    covered = _rights_recital_spans(text, start, end)
    return [
        word
        for word in _ROLE_WORD.finditer(text, start, end)
        if not any(s <= word.start() < e for s, e in covered)
        and not (
            word["noun"] is not None
            and _LOCATED_NOUN.search(text, max(start, word.start() - 60), word.start())
        )
    ]


def _only_generic(words: Sequence[re.Match[str]]) -> bool:
    """Return whether ``words`` are only SUBJECT TO / TOGETHER WITH (or none)."""
    return all(word["verb"] is not None and _GENERIC_VERB.fullmatch(word["verb"]) for word in words)


def _sentence_role(text: str, start: int, end: int, *, runs_on: bool = False) -> str:
    """Return how the sentence ``text[start:end]`` bears on a description's role.

    * "plain": no role wording (``_role_words``: rights recitals and land located by a
      right of way are none), only SUBJECT TO / TOGETHER WITH with no role noun (generic
      recitals: "SUBJECT to easements of record", "TOGETHER WITH all improvements
      thereon") or with one of record ("SUBJECT to an easement of record"), or a taking
      verb with no role noun that points nowhere ("EXCEPT the South 10 feet thereof",
      "No. of Pages (excluding Summary Sheet)");
    * "recital": a recital naming an easement or right whose first role word is its verb
      ("TOGETHER with a non-exclusive easement over the common driveway", "SUBJECT to a
      right of way along the Westerly 10 feet thereof"): it encumbers or benefits the
      parcel it follows and names no land described;
    * "role": anything else with role wording: a statement whose first role word is a
      noun ("Parcel B is a non-exclusive easement", "The foregoing describes an access
      easement", "SANITARY SEWER EASEMENT"), wording pointing on to a description ("the
      following described land", "described as Parcel 2") or naming a tract, or a
      sentence running on into what follows it (``runs_on``).
    """
    words = _role_words(text, start, end)
    if _only_generic(words):
        return "plain"
    nouns = [word for word in words if word["noun"] is not None]
    points = runs_on or bool(
        _FORWARD_REFERENCE.search(text, start, end) or _MARKER.search(text, start, end)
    )
    if not nouns:
        return "role" if points else "plain"
    if (
        not points
        and words[0]["verb"] is not None
        and _GENERIC_VERB.fullmatch(words[0]["verb"])
        and _OF_RECORD.search(text, start, end)
    ):
        return "plain"
    if points:
        return "role"
    return "recital" if words[0]["verb"] is not None else "role"


def _own_parcel_lead(text: str, start: int, end: int) -> int | None:
    """Return where the parcel's own intro starts in ``text[start:end]``, or None.

    "ALL THAT CERTAIN lot" (``_PARCEL_LAND_LEAD``, no role word among its modifiers,
    never land a grant runs over), "said lot being described" (``_NAMED_PARCEL_DESCRIBED``)
    or ``_OWN_PARCEL_LEAD`` ("Being Lot 5", "Lot 5, Block 3", "The land referred to
    herein"), never after a locating word ("over Lot 5").
    """
    found = [
        match.start()
        for pattern in (_PARCEL_LAND_LEAD, _NAMED_PARCEL_DESCRIBED, _OWN_PARCEL_LEAD)
        for match in pattern.finditer(text, start, end)
        if not _LOCATING_BEFORE.search(text, max(start, match.start() - 20), match.start())
        and not (pattern is _PARCEL_LAND_LEAD and _ROLE_WORD.search(match.group()))
    ]
    return min(found, default=None)


def _introduces_parcel(text: str, start: int, end: int) -> tuple[bool, bool]:
    """Return whether ``text[start:end]`` introduces the parcel, and with its full intro.

    Each sentence is read up to the parcel's own intro in it (``_own_parcel_lead``:
    recitals inside the parcel's own sentence are the parcel's); the last one, running
    on into the description, may not name a role on its own (it would introduce the
    described land as that role). No sentence may state a role (``_sentence_role``);
    a recital about other land is harmless only with the parcel's own intro (the full
    intro: "TOGETHER with a right of way over the driveway as shown on the plan. ALL
    THAT CERTAIN lot ..."). Plain sentences are always harmless.
    """
    sentences = _sentence_spans(text, start, end)
    roles: list[str] = []
    full = False
    for sentence_start, sentence_end, ended in sentences:
        lead = _own_parcel_lead(text, sentence_start, sentence_end)
        full = full or lead is not None
        roles.append(
            _sentence_role(
                text,
                sentence_start,
                sentence_end if lead is None else lead,
                runs_on=lead is None and not ended,
            )
        )
    ok = not any(role == "role" or (role == "recital" and not full) for role in roles)
    return ok, full


# Wording referring back to the land just described ("The foregoing", "the above
# described premises", "said strip", "Being ...").
_BACK_REFERENCE = re.compile(
    r"\b(?:foregoing|aforesaid|above(?:[\s-]+(?:described|mentioned))?"
    r"|herein(?:above|before)?[\s-]+described"
    r"|(?:said|this|the\s+(?:described|same))\s+(?:premises|lands?|lots?|parcels?|tracts?|strips?"
    r"|property|area|description))\b"
    r"|^[\s*_#>]*(?:it\s+)?being\b",
    re.IGNORECASE,
)


def _states_role_after(text: str, start: int) -> bool:
    """Return whether wording after a closed description states a described land's role.

    A sentence naming a tract with role wording ("Parcel B is a non-exclusive easement
    appurtenant to Parcel A", "EXCEPTING from Parcel 1 the land described as Parcel 2"),
    or a statement whose first role word is a noun about the land just described ("The
    foregoing describes a 20 foot wide access easement", "Being an easement for ingress
    and egress"). Recitals ("SUBJECT to a right of way ...", "TOGETHER with ...") and the
    deed's form text after the description (covenants, transfer-fee forms) state none.
    """
    for s, e, _ in _sentence_spans(text, start, len(text)):
        words = _role_words(text, s, e)
        if _only_generic(words):
            continue
        if _MARKER.search(text, s, e) is not None:
            return True
        first_noun = next((word for word in words if word["noun"] is not None), None)
        if (
            first_noun is not None
            and words[0] is first_noun
            and _BACK_REFERENCE.search(text[s : first_noun.start()])
        ):
            return True
    return False


def _closure_after(index: _TextIndex, position: int) -> int | None:
    """Return where the first description closing after ``position`` closes, or None."""
    j = bisect_right(index.closure_ends, position)
    return index.closure_ends[j] if j < len(index.closure_ends) else None


def sole_description_basis(text: str, basis: RoleBasis, unblanked: str | None = None) -> RoleBasis:
    """Return the role basis of a deed's only (MAIN) description: "single" or "inferred".

    ``basis`` is the description's basis from the tract split. Under a heading it is
    "single" only when the heading established it ("heading"); otherwise (the split
    infers every role) the deed's wording decides. It is "single" only when nothing that
    introduces, titles or follows the description names a role (``_introduces_parcel``,
    ``_states_role_after``): an easement deed ("SANITARY SEWER EASEMENT", "Grantor grants
    the perpetual right to construct a pipeline over the following described land:"),
    or a statement after it ("The foregoing describes an access easement"), leaves it
    "inferred", so it is never verified or exported (fail closed). Rights recitals,
    generic recitals, recitals inside the parcel's own intro sentence and recitals
    followed by the parcel's own intro keep it "single". ``unblanked`` is ``text``
    before wording was set aside (same offsets).
    """
    if basis == "inferred" and find_tract_markers(text):
        return "inferred"
    source = text if unblanked is None or len(unblanked) != len(text) else unblanked
    opening = _opening_after(text, 0)
    if opening is None:
        return "single"
    if not _introduces_parcel(source, 0, opening)[0]:
        return "inferred"
    closed = _closure_after(_index(text), opening)
    if closed is not None and _states_role_after(source, closed):
        return "inferred"
    return "single"


def _heading_basis(
    index: _TextIndex,
    label: str,
    tract_type: TractType,
    position: int,
    markers: Sequence[int],
    source: str,
) -> RoleBasis:
    """Role basis of a segment split on tract markers, its heading at ``position``.

    A heading proves a description exists, not its role. It is "heading" (r59: an
    allow-list) only for a MAIN or ADDITION tract when all of these hold; otherwise the
    role is "inferred" (fail closed), whatever typing made of the wording:

    1. No role lead in the heading's own text before its opening: an EXCEPT / LESS / SAVE
       / RESERVING lead (``index.except_leads``, ``index.taking``: "PARCEL TWO: ALL THAT
       tract, EXCEPTING AND RESERVING the oil and gas rights, ..."), or a grant of one
       specific easement or right of way (``index.grants``: "TRACT 2: A non-exclusive
       easement ..."). EXCLUDING / SAVING inside the parcel's own intro ("ALL THAT lot,
       excluding the street, described as follows:") is none.
    2. A plain label: the marker's identifier, then at most ':', '.' or a dash
       (``_PLAIN_LABEL_END``), followed by nothing or the parcel's own intro ("ALL THAT
       CERTAIN lot ...", "Being Lot 5", "Being known as ...", "The land referred to
       herein ...", or wording with no role word introducing it: "Situate in ..., bounded
       and described as follows:"). A parenthetical ("PARCEL B (Ingress and Egress):"),
       or a role named after the colon ("PARCEL B: ACCESS EASEMENT", "PARCEL B: The
       non-exclusive easement area described as follows:") is not plain.
    3. Between the previous description's closure and the heading, only plain sentences
       (``_sentence_role``: no role wording, rights or generic recitals), or recitals
       about the previous parcel naming no described land when the parcel's own intro
       follows the label ("TOGETHER with an easement over the common driveway as shown
       on the plan. PARCEL TWO: ALL THAT CERTAIN lot ..."). A lead running on into the
       heading ("EXCLUDING therefrom the following:", "ACCESS EASEMENT PARCEL B:") or a
       role statement is never harmless.
    4. After the last description, no role statement (``_states_role_after``: "Parcel
       B is a non-exclusive easement appurtenant to Parcel A").

    The previous description ends at its first closure after the previous heading
    (``markers``), or, unclosed, at the sentence holding this heading. Before the first
    heading there is no previous description: its window starts with the sentence
    running on into it (``_sentence_start``), never in a recording cover sheet or a
    warranty clause before it. The wording around the heading is read in ``source``
    (the text before wording was set aside: stated exceptions after a description
    count).
    """
    if label == UNLABELLED_TRACT_LABEL or not is_boundary_tract(tract_type):
        return "inferred"
    text = index.text
    k = bisect_left(markers, position)
    following = markers[k + 1] if k + 1 < len(markers) else len(text)
    opening = _opening_after(text, position, following)
    end = following if opening is None else opening
    leads = (
        *(lead.start() for lead in index.except_leads),
        *(
            start
            for start, lead_end in index.taking
            if not _EXCLUDING_LEAD.fullmatch(text, start, lead_end)
        ),
        *(start for start, _ in index.grants),
    )
    if any(position <= start < end for start in leads):
        return "inferred"
    marker = _MARKER.match(text, position)
    if marker is None:
        return "inferred"
    skipped = _PLAIN_LABEL_END.match(source, marker.end(), end)
    label_end = marker.end() if skipped is None else skipped.end()
    rest = source[label_end:end].strip(_STRIP_LABEL)
    full = _own_parcel_lead(source, label_end, end)
    if rest.startswith("("):
        return "inferred"
    # Whatever names a role before the parcel's own intro (or with none) is a label.
    if rest and not (
        _only_generic(_role_words(source, label_end, end if full is None else full))
        and (full is not None or _INTRO_PHRASE.search(source, label_end, end))
    ):
        return "inferred"
    floor = _sentence_start(text, position)
    if k:
        closed = _closure_after(index, markers[k - 1])
        floor = closed if closed is not None and closed <= position else max(floor, markers[k - 1])
    for start, stop, ended in _sentence_spans(source, floor, position):
        role = _sentence_role(source, start, stop, runs_on=not ended)
        if role == "role" or (role == "recital" and full is None):
            return "inferred"
    if k == len(markers) - 1:
        closed = _closure_after(index, position)
        if closed is not None and _states_role_after(source, closed):
            return "inferred"
    return "heading"


def _inferred(segments: list[tuple[str, str, TractType]]) -> list[BasedSegment]:
    return [(text, label, tract_type, "inferred") for text, label, tract_type in segments]
