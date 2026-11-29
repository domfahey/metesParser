"""Easement, grant, parcel-lead, and rights-recital regex grammar for tract parsing."""

from __future__ import annotations

import re

from .tract_markers import _sentence_limit

# An appurtenant easement or right of way granted, reserved or excepted to at a
# clause start ("Together with an easement 10 feet wide, BEGINNING ...", "ALSO an
# easement ...", "Subject to a right of way described as follows: ...", "RESERVING
# unto the grantor, its successors and assigns, a perpetual easement ..."). The
# easement is the clause's object, after an optional grantee ("unto the grantor, its
# successors and assigns,", "to the grantor"): a determiner and modifiers ("a
# perpetual, non-exclusive", "a 20 foot wide") then the noun, or a grant of its use
# ("the use of an easement", "the use of a 10 foot wide right of way", "the right to
# use ...", "the free and uninterrupted use of ...", "a right of ingress and egress").
# A fee parcel that merely mentions one ("ALSO all that tract of land adjoining the
# railroad right of way", "ALSO the land within the former easement area", "ALSO a
# strip of land for a right of way") is not an easement: a parcel word, preposition
# or participle before the noun, or an area/line noun after it, keeps the clause a
# parcel, so its courses stay on a boundary (an addition) rather than being set
# aside. ALSO opens one only at a sentence start: after a comma it continues a call
# ("..., also being the Southerly right of way of Mack Avenue").
_EASEMENT_PARTY = r"(?:grantors?|grantees?|sellers?|purchasers?|buyers?|owners?|part(?:y|ies))\b"
_EASEMENT_SUCCESSORS = r"(?:heirs|successors|assigns|(?:legal|personal)\s+representatives)"
_EASEMENT_GRANTEE = (
    r"(?:\s*,?\s*(?:unto|to|for)\s+(?:the\s+)?(?:said\s+)?"
    + _EASEMENT_PARTY
    # "..., its successors and assigns," / "and their heirs and assigns", commas optional
    + r"(?:(?:\s*,?\s*(?:and\s+)?(?:its|his|her|their)\s+"
    + _EASEMENT_SUCCESSORS
    + r"(?:\s*,?\s*(?:and\s+)?"
    + _EASEMENT_SUCCESSORS
    + r")*)?\s*,?"
    # any other grantee wording, closed by a comma
    + r"|[^.;:]{0,60}?,))?"
)
_EASEMENT_DETERMINER = (
    r"\s*,?\s*(?:(?:an?|the|said|all|any|such|its|their|his|her|(?:that|those)\s+certain)\s+)?"
)
# Modifier words; never a word that makes the noun part of another object.
_EASEMENT_MODIFIER = (
    r"(?:(?!(?:of|in|on|to|into|within|adjoining|adjacent|abutting|along|over|across|upon"
    r"|lying|being|situate|situated|bounded|near|from|by|at|with|under|through|between"
    r"|subject|except\w*|thence|tracts?|lots?|parcels?|lands?|pieces?|premises|portions?"
    r"|parts?|strips?|areas?)\b)[\w'%°-]+,?\s+){0,6}"
)
# An area or line noun after the easement noun makes it part of another object
# ("the easement area", "the right of way line").
_NOT_AREA = r"(?![\s-]+(?:areas?|lines?|lands?|tracts?|parcels?|lots?|premises|portions?|parts?)\b)"
_EASEMENT_WORD = r"(?:easements?|rights?[\s-]+of[\s-]+way)\b" + _NOT_AREA
# A grant of the easement's benefit or of an interest in it ("the benefit of an
# easement", "all (of the grantor's) right, title and interest in and to the ...
# easement"). The object that follows is still the easement noun, so "all right,
# title and interest in and to the land lying within the easement area" stays a parcel.
_EASEMENT_INTEREST = (
    r"(?:(?:the\s+)?benefits?\s+of\b"
    r"|all\s+(?:of\s+)?(?:(?:the|its|his|her|their)\s+|(?:the\s+)?[\w]+'s?\s+)?"
    r"(?:right|title|interest)[\w\s,]{0,40}?interests?\s+(?:in\s+and\s+to|in|to)\b)"
)
_EASEMENT_NOUN = (
    _EASEMENT_GRANTEE
    + r"(?:\s*,?\s*"
    + _EASEMENT_INTEREST
    + r")?"
    + _EASEMENT_DETERMINER
    + r"(?:free\s+and\s+uninterrupted\s+(?:use|rights?|passage)\b|"
    + _EASEMENT_MODIFIER
    + r"(?:"
    + _EASEMENT_WORD
    + r"|(?:rights?|privileges?)\s+(?:to\s+(?:the\s+)?use|of\s+(?:ingress|egress|access|passage))\b"
    + r"|use\s+of"
    + _EASEMENT_DETERMINER
    + _EASEMENT_MODIFIER
    + _EASEMENT_WORD
    + r"))"
)
_EASEMENT_OPENER = re.compile(
    r"(?:(?:^|(?<=[.;:,\n]))\s*(?P<open>(?:TOGETHER\s+WITH|SUBJECT\s+TO|RESERVING)\b"
    + _EASEMENT_NOUN
    + r")|(?:^|(?<=[.;:\n]))\s*(?P<also>ALSO\b"
    + _EASEMENT_NOUN
    + r"))",
    re.IGNORECASE,
)
# A generic encumbrance recital ("SUBJECT to easements of record", "subject to
# easements and restrictions of record, if any", "SUBJECT to zoning ordinances,
# easements, conditions and restrictions of record"): plural easements of record
# describe no easement, so the recital opens none (it is a deed clause).
_PLURAL_EASEMENT_END = re.compile(r"(?:easements|rights[\s-]+of[\s-]+way)$", re.IGNORECASE)
_OF_RECORD = re.compile(r"\b(?:of\s+record|if\s+any)\b", re.IGNORECASE)
_RECITAL_CLAUSE_END = re.compile(r"[;:]|\b(?:THENCE|BEGINNING|COMMENCING)\b", re.IGNORECASE)
# How far a recital's clause is read for "of record".
_RECITAL_WINDOW = 300
# A specific easement named in a recital: a singular easement or right of way as the
# grant's object ("and to an easement for drainage", "including a drainage easement",
# "a right of way 20 feet wide"), with the grant grammar's modifiers
# (``_EASEMENT_MODIFIER``). Land located by one is no grant object ("that portion
# lying within a right of way", "a portion of the former right of way"): a locating
# word before it (``_LOCATING_BEFORE``) or a parcel word among its modifiers.
_SPECIFIC_EASEMENT = re.compile(
    r"\b(?:an?|that\s+certain|said)\s+"
    + _EASEMENT_MODIFIER
    + r"(?:easement|right[\s-]+of[\s-]+way)\b"
    + _NOT_AREA,
    re.IGNORECASE,
)
_LOCATING_BEFORE = re.compile(
    r"\b(?:of|in|into|within|on|upon|along|over|across|through|under|adjoining|adjacent|abutting"
    r"|lying|being|situate|situated|near|from|by|at|between)\s+$",
    re.IGNORECASE,
)


def _names_specific_easement(text: str, start: int, end: int) -> bool:
    """Return whether ``text[start:end]`` names a specific easement as a grant object."""
    return any(
        not _LOCATING_BEFORE.search(text, start, match.start())
        for match in _SPECIFIC_EASEMENT.finditer(text, start, end)
    )


# A grant of one easement or right of way named without an opener word (r58): the
# object at a clause start ("An easement for ingress and egress described as follows:",
# "A 20 foot wide right of way ...", "TRACT 2: A non-exclusive easement ..."), after a
# grant verb ("GRANTOR hereby grants and conveys unto GRANTEE a perpetual non-exclusive
# easement ...", "The Grantor grants a sanitary sewer easement ...") or after SUBJECT TO
# / TOGETHER WITH / RESERVING inside a sentence ("Said Parcel A is subject to the
# following easement:"). Like an opener's grant, it types a description only when its
# own clause introduces it (``_lead_introduces``); an easement deed is a document whose
# only description such a grant introduces.
_GRANT_VERB = (
    r"\b(?:grants?|conveys?|releases?|dedicates?)(?:\s*,?\s*(?:and\s+)?"
    r"(?:grants?|conveys?|releases?|bargains?|sells?|confirms?|warrants?|dedicates?)\b)*"
)
_GRANT_VERB_GRANTEE = (
    r"(?:\s*,?\s*(?:unto|to)\s+(?:the\s+)?(?:said\s+)?\w+(?:\s*,?\s*(?:and\s+)?(?:its|his|her"
    r"|their)\s+"
    + _EASEMENT_SUCCESSORS
    + r"(?:\s*,?\s*(?:and\s+)?"
    + _EASEMENT_SUCCESSORS
    + r")*)?\s*,?)?"
)
_OBJECT_GRANT = re.compile(
    r"(?:(?:^|(?<=[.;:\n]))[ \t*_#>]*|" + _GRANT_VERB + _GRANT_VERB_GRANTEE + r"\s*"
    r"|\b(?:subject\s+to|together\s+with|reserving)\s+)"
    r"(?P<grant>(?:an?|that\s+certain|the\s+following)\s+"
    + _EASEMENT_MODIFIER
    + r"(?:easement|right[\s-]+of[\s-]+way)\b"
    + _NOT_AREA
    + r")",
    re.IGNORECASE,
)


# Wording that introduces a description ("described as follows", "the following
# described land").
_DESCRIPTION_INTRO = re.compile(
    r"\b(?:described\s+as\s+follows|as\s+follows|following\s+described)\b", re.IGNORECASE
)
# A colon directly before a description ("of record: BEGINNING").
_COLON_DESCRIPTION = re.compile(
    r":\s*(?:(?:POINT(?:\s+AND\s+PLACE)?|PLACE)\s+OF\s+)?(?:BEGINNING|COMMENCING)\b",
    re.IGNORECASE,
)


def _is_generic_encumbrance(text: str, match: re.Match[str], after_boundary: bool) -> bool:
    """Return whether an easement opener match is a generic encumbrance recital.

    The opener names plural easements (or rights of way) and its clause, up to its
    sentence end, a semicolon, colon, THENCE or description opening, says "of record"
    or "if any". A specific easement ("a right of way for ingress and egress",
    "an easement of record for utilities") is never generic, nor is a recital whose
    sentence (up to its end, document structure or a semicolon) also names a specific
    easement as a grant object (``_names_specific_easement``: "the easements of record
    and an easement for drainage", never "the portion lying within a right of way").
    After a closed boundary (``after_boundary``) a recital whose sentence introduces a
    description ("described as follows", "following described", or a colon running on
    into a BEGINNING) introduces an easement's description. Before any boundary that
    description is the parcel: the deed's own intro ("subject to easements of record,
    bounded and described as follows:") makes no recital specific.
    """
    if not _PLURAL_EASEMENT_END.search(match.group("open") or match.group("also")):
        return False
    end = _sentence_limit(text, match.end(), min(len(text), match.end() + _RECITAL_WINDOW))
    semicolon = text.find(";", match.end(), end)
    sentence_end = end if semicolon < 0 else semicolon
    if _names_specific_easement(text, match.end(), sentence_end) or (
        after_boundary
        and (
            _DESCRIPTION_INTRO.search(text, match.end(), sentence_end)
            or _COLON_DESCRIPTION.search(text, match.end(), end + 1)
        )
    ):
        return False
    clause_end = _RECITAL_CLAUSE_END.search(text, match.end(), end)
    return (
        _OF_RECORD.search(text, match.end(), end if clause_end is None else clause_end.start())
        is not None
    )


_ADDITION_START = re.compile(r"(?:^|[;\n.])\s*(?:ALSO|INCLUDING)\b", re.IGNORECASE)
_PRECEDING_EXCEPT = re.compile(r"\b(?:LESS\s+AND\s+)?EXCEPT(?:ING)?\b", re.IGNORECASE)
# An EXCEPT lead taking its exception from lands described later ("EXCEPTING from the
# lands hereinafter described the following: BEGINNING ..."): the one preamble wording
# that types the first description (INV-1).
_FROM_LANDS_DESCRIBED_LATER = re.compile(
    r"\bfrom\s+(?:the\s+|said\s+)?(?:lands?|premises|property|tracts?|parcels?|lots?)\s+"
    r"(?:(?:herein\s*after|below)\s+(?:described|set\s+forth)"
    r"|(?:described|set\s+forth)\s+(?:herein\s*after|below))\b",
    re.IGNORECASE,
)


# A lead taking land out of the grant that is no stated EXCEPT lead: LESS, SAVE,
# RESERVING, or (r59) EXCLUDING / SAVING at a clause start ("LESS PARCEL B:",
# "RESERVING unto the Grantor the following described tract:", "EXCLUDING therefrom the
# following described parcel:", "SAVING AND EXCLUDING PARCEL B:"); "more or less" is
# never one.
# "LOT 48 EXCLUDING THAT PART DESCRIBED AS ...": that phrase takes a described part out
# of the grant even mid-sentence (deed 50428).
_TAKING_LEAD = re.compile(
    r"(?:^|(?<=[.;:,\n])|(?<=\s)(?=EXCLUDING\s+THAT\s+PART\b))[ \t]*"
    r"(?P<lead>(?:(?:ALSO|AND|BUT)\s+)?"
    r"(?:(?:LESS|SAVE|SAVING)(?:\s+AND\s+EXCLUDING)?|EXCLUDING|RESERVING)\b)",
    re.IGNORECASE,
)
# The r59 leads alone (EXCLUDING, SAVING): they type a description they introduce, but
# inside a parcel's own intro ("ALL THAT lot, excluding the street, described as
# follows:") they are no role lead for a heading (``_heading_basis``).
_EXCLUDING_LEAD = re.compile(r"(?:(?:ALSO|AND|BUT)\s+)?(?:EXCLUDING|SAVING)\b", re.IGNORECASE)
# Exception leads with no EXCEPT verb lead (r58): "Excepted from the above is ...",
# "There is (also) excepted therefrom ...", "The following is excepted: ...". They take
# land out of the grant like a stated EXCEPT lead ("Excepting out of", "Less and
# excepting" already are).
_EXCEPTED_LEAD = re.compile(
    r"(?:^|(?<=[.;:,\n]))[ \t]*(?P<lead>(?:(?:ALSO|AND|BUT)\s+)?(?:"
    r"THERE\s+(?:IS|ARE)\s+(?:ALSO\s+)?(?:HEREBY\s+)?EXCEPTED"
    r"|EXCEPTED\s+(?:THEREFROM|HEREFROM|FROM|OUT\s+OF)"
    r"|THE\s+FOLLOWING\s+(?:IS|ARE)\s+(?:ALSO\s+)?(?:HEREBY\s+)?EXCEPTED)\b)",
    re.IGNORECASE,
)
# The parcel's own lead naming conveyed land ("ALL THAT CERTAIN lot", "ALL THOSE TWO
# tracts", "ALL THAT PORTION of ..."), never land a grant runs over ("an easement over
# all that strip": ``_LOCATING_BEFORE``). From it on, wording introduces the parcel,
# not a lead's object, and no grant takes the description it introduces (r58).
_PARCEL_LAND_LEAD = re.compile(
    r"\bALL\s+(?:THAT|THOSE)\s+(?:[\w-]+,?\s+){0,3}?(?:lots?|tracts?|parcels?|pieces?|lands?"
    r"|premises|property|real\s+(?:estate|property)|units?|portions?|parts?)\b",
    re.IGNORECASE,
)


def _parcel_lead_between(text: str, start: int, end: int) -> int | None:
    """Return where the parcel's own lead (``_PARCEL_LAND_LEAD``) in ``text[start:end]`` starts."""
    return next(
        (
            match.start()
            for match in _PARCEL_LAND_LEAD.finditer(text, start, end)
            if not _LOCATING_BEFORE.search(text, max(start, match.start() - 20), match.start())
        ),
        None,
    )


# The parcel's description intro after a recital set off by commas inside the parcel's
# sentence ("ALL THAT lot, SUBJECT to ..., bounded and described as follows:", "...,
# being more particularly described as follows:").
_PARCEL_INTRO = re.compile(
    r",\s*(?:and\s+)?(?:(?:being|which\s+is|that\s+is)\s+)?(?:more\s+)?(?:particularly\s+)?"
    r"(?:bounded\s+and\s+described|described|bounded)\b",
    re.IGNORECASE,
)
# The conveyed land named as the one described after a lead ("..., the premises being
# described as follows:", "..., said lot being described as follows:"); never a lead's
# own object ("the parcel described as follows"). The same noun in the lead's own
# clause ("EXCEPTING a tract of land, said tract being described ...") refers back to
# the lead's object, so it is no parcel intro there.
_NAMED_PARCEL_DESCRIBED = re.compile(
    r"\b(?:the|said)\s+(?P<noun>premises|lot|land|tract|parcel|property)s?\s+"
    r"(?:(?:referred\s+to\s+herein|herein\s+referred\s+to|herein|aforesaid)\s+)?"
    r"(?:is|are|being|which\s+(?:is|are))\s+(?:more\s+)?(?:particularly\s+)?"
    r"(?:bounded\s+and\s+)?described\b",
    re.IGNORECASE,
)
# A lead's own clause naming its object as the one described ("the following described
# parcel", "that part described as follows", "an easement ... described as follows",
# "the following:"): the description is the lead's even against a parcel intro in the
# same sentence (two claims on one description fail closed). So is a lead running
# straight into it ("EXCEPTING THEREFROM:", "LESS PARCEL B:").
_OBJECT_DESCRIBED = re.compile(
    r"\b(?:described\s+as\s+follows|as\s+follows|following\s+described|the\s+following)\b",
    re.IGNORECASE,
)
_LEAD_ALONE = re.compile(
    r"\s*(?:(?:there|here)(?:from|out|of)\b\s*)?(?::\s*)?(?:(?:TRACT|PARCEL)\b[^:\n]{0,20}:\s*)?",
    re.IGNORECASE,
)
# A rights recital (r58): a lead's object that is rights, never land that is described:
# mineral, oil and gas rights, plural easements or rights of way, rights of the public,
# or any portion lying within a right of way, street or bed ("RESERVING unto the Grantor
# the mineral rights", "LESS the rights of way of record", "SAVE AND EXCEPT any portion
# lying within the right of way of Main Street"). It never introduces a description,
# unless its clause goes on to name land (``_LAND_NOUN``: "... and the parcel conveyed
# to Smith:"). "That portion lying within ..." may be the excepted strip described next,
# so only "any" or "all" portions are rights.
_RIGHTS_RECITAL = re.compile(
    r"[\s,]*(?:(?:unto|to|for)\s+[^,:;]{0,80}?(?:,\s*|\s+(?=(?:all|any|the|its|their)\b)))?"
    r"(?:(?:there|here)(?:from|out|of)\s+)?(?:"
    r"(?:(?:all|any)\s+(?:(?:and|or)\s+(?:all|any)\s+)?(?:of\s+)?)?(?:(?:the|its|their|such|said)\s+)?"
    r"(?:(?:[\w-]+,?\s+(?:(?:and|or|&)\s+)?){0,4}?(?:minerals?|oil|gas|coal|timber|petroleum"
    r"|hydrocarbons?)\b"
    r"|(?:[\w-]+\s+){0,2}?(?:easements|rights[\s-]+of[\s-]+way)\b"
    r"|rights?\s+of\s+the\s+public\b)"
    r"|(?:all|any)\s+(?:(?:and|or)\s+(?:all|any)\s+)?(?:portions?|parts?)\s+(?:thereof\s+)?"
    r"(?:(?:lying|being|located|situated?|falling)\s+)?(?:with)?in\s+(?:(?:the|a|any)\s+)?"
    r"(?:[\w-]+\s+){0,3}?(?:rights?[\s-]+of[\s-]+way|streets?|roads?|highways?|avenues?|lanes?"
    r"|alleys?|beds?)\b)",
    re.IGNORECASE,
)
_LAND_NOUN = re.compile(
    r"\b(?:parcels?|tracts?|lots?|strips?|pieces?|lands?|premises|portions?|parts?|areas?)\b",
    re.IGNORECASE,
)
# A public road's right of way recited as an encumbrance ("SUBJECT TO the right of way
# of Main Street:"): a rights recital. Taken out of the grant ("EXCEPTING the right of
# way of Route 30:") it may be the strip described next, so only SUBJECT TO recites it.
_STREET_RIGHT_OF_WAY = re.compile(
    r"SUBJECT\s+TO\s+(?:the\s+)?(?:(?:existing|public|legal)\s+)?rights?[\s-]+of[\s-]+way\s+"
    r"(?:of|in)\s+(?:the\s+)?(?:[\w'.-]+\s+){0,4}?(?:streets?|roads?|avenues?|highways?|lanes?"
    r"|drives?|boulevards?|pikes?|turnpikes?|routes?)\b(?:\s+(?:no\.?\s*)?\d+[A-Z]?)?[\s,:]*",
    re.IGNORECASE,
)


# A second lead word joined to a lead ("EXCEPTING AND RESERVING", "SAVE AND EXCEPT"): part
# of the lead, never of its object.
_JOINED_LEAD = re.compile(
    r"(?:\s*,?\s*(?:and|&)\s+(?:reserv(?:e|es|ed|ing)|except(?:s|ed|ing)?|exclud(?:e|es|ed|ing)"
    r"|sav(?:e|ing)))+\b",
    re.IGNORECASE,
)


def _after_joined_lead(text: str, position: int, end: int) -> int:
    """Return where a lead's object starts after ``position`` (past any ``_JOINED_LEAD``)."""
    joined = _JOINED_LEAD.match(text, position, end)
    return position if joined is None else joined.end()


def _rights_recital(text: str, lead_start: int, lead_end: int, own_end: int) -> bool:
    """Return whether the lead ``text[lead_start:lead_end]`` with its clause recites rights.

    ``_RIGHTS_RECITAL`` for the clause after any joined lead word ("EXCEPTING AND
    RESERVING unto the Grantor all oil, gas and minerals": ``_JOINED_LEAD``), naming no
    land after it, or a public road's right of way under SUBJECT TO
    (``_STREET_RIGHT_OF_WAY``).
    """
    # TODO(r59): adopt rights.is_rights_clause from fix/pr60-r59-rights once merged.
    clause = text[_after_joined_lead(text, lead_end, own_end) : own_end]
    rights = _RIGHTS_RECITAL.match(clause)
    if rights is not None and not _LAND_NOUN.search(clause, rights.end()):
        return True
    return _STREET_RIGHT_OF_WAY.fullmatch(text, lead_start, own_end) is not None


# A BEING recital ("BEING known as Block 91 Lot 32", "being the same premises ...").
_BEING_RECITAL = re.compile(r"\s*BEING\b", re.IGNORECASE)
_OPENING_WORD = re.compile(r"\b(?:BEGINNING|COMMENCING)\b", re.IGNORECASE)
EASEMENT_LABEL = "Easement"
# The whole lead of a stated exception ("SAVE AND EXCEPT", "ALSO EXCEPTING").
_STATED_EXCEPT_LEAD = re.compile(
    r"\b(?:(?:ALSO|AND|BUT)\s+)?(?:(?:LESS|SAVE)\s+AND\s+)?EXCEPT(?:ING)?\b", re.IGNORECASE
)


# ``_last_closure_end`` when no description has opened.
_NO_DESCRIPTION = -1


# Wording between an easement opener and the tract it types that ends the opener's
# clause: a THENCE (the opener's own courses) or a semicolon.
_OPENER_CLAUSE_BREAK = re.compile(r";|\bTHENCE\b", re.IGNORECASE)
