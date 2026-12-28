"""POB/POC, basis-of-bearing, surveyor certification, and unit inference extraction."""

from __future__ import annotations

import re

from .text_boundaries import ends_sentence, is_abbreviation_period

_POB_OPENERS = (
    re.compile(r"BEGINNING\s+at\s+", re.IGNORECASE),
    re.compile(r"POB\s+at\s+", re.IGNORECASE),
    re.compile(r"POINT\s+OF\s+BEGINNING\s+at\s+", re.IGNORECASE),
    re.compile(r"commencing\s+at\s+", re.IGNORECASE),
    re.compile(r"TRUE\s+POINT\s+OF\s+BEGINNING\s+at\s+", re.IGNORECASE),
    re.compile(r"TPOB\s+at\s+", re.IGNORECASE),
    re.compile(r"T\.P\.O\.B\.\s+at\s+", re.IGNORECASE),
    re.compile(r"REMOTE\s+POINT\s+OF\s+BEGINNING\s+at\s+", re.IGNORECASE),
    re.compile(r"RPOB\s+at\s+", re.IGNORECASE),
)
_POB_TERMINATOR = re.compile(r"\.(?!\d)|;|THENCE", re.IGNORECASE)


def extract_pob(text: str) -> str:
    """Extract Point of Beginning description.

    Args:
        text: Legal description text

    Returns:
        POB description string
    """
    no_terminator_from = len(text) + 1
    for opener in _POB_OPENERS:
        match = opener.search(text)
        if match is None or match.end() >= no_terminator_from:
            continue
        for end in _POB_TERMINATOR.finditer(text, match.end()):
            stop = end.start()
            if end.group() == "." and is_abbreviation_period(text, stop):
                if not ends_sentence(text, stop):
                    continue
                stop += 1
            return text[match.end() : stop].strip()
        no_terminator_from = match.end()

    return ""


def is_closure_to_pob(text: str) -> bool:
    """Detect if call text indicates closure back to Point of Beginning.

    Args:
        text: Call text to check

    Returns:
        True if text indicates returning to POB, False otherwise
    """
    closure_patterns = [
        r"\bto\s+(?:the\s+)?(?:point(?:\s+and\s+place)?\s+of\s+)?beginning\b",
        r"\bto\s+(?:the\s+)?(?:POB\b|P\.O\.B\.?(?!\w))",
        r"\breturning\s+to\s+(?:the\s+)?(?:point(?:\s+and\s+place)?\s+of\s+)?beginning\b",
        r"\bback\s+to\s+(?:the\s+)?(?:point(?:\s+and\s+place)?\s+of\s+)?beginning\b",
        r"\bback\s+to\s+(?:the\s+)?(?:POB\b|P\.O\.B\.?(?!\w))",
        r"\bto\s+(?:the\s+)?(?:true\s+point(?:\s+and\s+place)?\s+of\s+beginning\b|TPOB\b|T\.P\.O\.B\.?(?!\w))",
        r"\bto\s+(?:the\s+)?(?:remote\s+point(?:\s+and\s+place)?\s+of\s+beginning\b|RPOB\b|R\.P\.O\.B\.?(?!\w))",
    ]

    text_lower = text.lower()

    for pattern in closure_patterns:
        last_part = text_lower[-60:] if len(text_lower) > 60 else text_lower
        if re.search(pattern, last_part, re.IGNORECASE):
            return True

    return False


def extract_poc(text: str) -> str:
    """Extract Point of Commencement (distinct from Point of Beginning).

    POC is the reference point where the survey starts, often distinct from
    where the parcel boundary begins (POB). Common pattern:
    "COMMENCING at [POC]; THENCE ... to the POINT OF BEGINNING; THENCE ..."

    Args:
        text: Legal description text

    Returns:
        POC description string (empty if no separate POC found)
    """
    pob_pattern = r"\b(?:point\s+of\s+beginning|beginning|POB)\b"

    has_later_pob = bool(re.search(pob_pattern, text, re.IGNORECASE))

    if not has_later_pob:
        return ""

    # A later opener cannot have a terminator if the first has none.
    for opener, delimiter in (
        (r"COMMENCING\s+at\s+", r";|THENCE"),
        (r"STARTING\s+at\s+", r",|;|THENCE"),
    ):
        match = re.search(opener, text, re.IGNORECASE)
        if match:
            end = re.compile(delimiter, re.IGNORECASE).search(text, match.end())
            if end and re.compile(pob_pattern, re.IGNORECASE).search(text, end.end()):
                return text[match.end() : end.start()].strip()

    return ""


def extract_poc_and_pob(text: str) -> tuple[str, str]:
    """Extract both Point of Commencement and Point of Beginning.

    Args:
        text: Legal description text

    Returns:
        Tuple of (poc_description, pob_description)
    """
    poc = extract_poc(text)
    pob = extract_pob(text)

    return (poc, pob)


def extract_basis_of_bearing(text: str) -> str | None:
    """Extract basis of bearing from legal description text.

    Args:
        text: Legal description text

    Returns:
        Basis of bearing string or None if not found
    """
    patterns = [
        (r"basis\s+of\s+bearings?\s*:\s*(.+?)(?:\.(?!\d)|$)", re.IGNORECASE),
        (r"bearings?\s+(?:are\s+)?based\s+on\s+(.+?)(?:\.(?!\d)|$)", re.IGNORECASE),
        (r"bearings?\s+referenced\s+to\s+(.+?)(?:\.(?!\d)|$)", re.IGNORECASE),
        (
            r"bearings?\s+(?:herein\s+)?are\s+(magnetic|assumed|true\s+north|grid\s+north)(?:\b.*?)(?:\.|$)",
            re.IGNORECASE,
        ),
    ]

    for pattern, flags in patterns:
        match = re.search(pattern, text, flags)
        if match:
            return match.group(1).strip()

    return None


def extract_surveyor_certification(text: str) -> str | None:
    """Extract surveyor certification from legal description text.

    Args:
        text: Legal description text

    Returns:
        Surveyor certification string or None if not found
    """
    opener = re.search(r"That\s+I,\s+", text, re.IGNORECASE)
    if opener:
        qualification_pattern = re.compile(
            r",\s+(?:a\s+)?(?:Licensed|Registered|Professional)", re.IGNORECASE
        )
        qualification = qualification_pattern.search(text, opener.end() + 1)
        # The original nonempty capture could hold a space after the separator.
        if not qualification and text[opener.end() - 2].isspace():
            qualification = qualification_pattern.match(text, opener.end())
        if qualification:
            return text[opener.end() : qualification.start()].strip()

    patterns = [
        (r"(?:Certified\s+by:\s*)(.+?)(?:\.|$)", re.IGNORECASE),
        (r"(?:Surveyed\s+by\s+)(.+?)(?:\.|$)", re.IGNORECASE),
        (r"(I\s+hereby\s+certify\s+.+?)(?:\.|$)", re.IGNORECASE),
    ]

    for pattern, flags in patterns:
        match = re.search(pattern, text, flags)
        if match:
            return match.group(1).strip()

    return None


def infer_distance_unit(text: str, state: str | None = None, year: int | None = None) -> str | None:
    """Infer the primary distance unit from context.

    Advisory only -- returns a suggestion, caller decides whether to apply it.

    Args:
        text: Legal description text
        state: US state abbreviation (e.g., "TX", "LA")
        year: Year of the deed

    Returns:
        Suggested unit string or None if no inference
    """
    text_lower = text.lower()

    if re.search(r"\bvaras?\b", text_lower):
        return "varas"
    if re.search(r"\bchains\s+and\s+links\b", text_lower):
        return "chains"
    if re.search(r"\barpents?\b", text_lower):
        return "arpents"

    state_upper = state.upper() if state else None
    if state_upper == "TX" and year is not None and year < 1900:
        return "varas"
    if state_upper == "LA":
        return "arpents"

    new_england = {"MA", "CT", "ME", "NH", "VT", "RI"}
    if state_upper in new_england and year is not None and year < 1850:
        return "rods"

    return None
