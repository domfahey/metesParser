"""PLSS, witness-tree, and coordinate-system metadata extraction."""

from __future__ import annotations

import re

_PLSS_SEC_PATTERN = re.compile(r"\b(SECTION|SEC\.?)\s+(\d+)\b")
_PLSS_SEC_SURVEY_REF_BEFORE = re.compile(
    r"(?:\b(?:LOT|BLOCK|BLK|TRACT|PARCEL|PLAT|PAGE|BOOK|UNIT|PART|PT|"
    r"RANGE|TOWNSHIP|CLAIM|GRANT|GOVERNMENT|GOVT\.?)\s+\d+|\d/\d+)\s+$"
)
_PLSS_SEC_NUMERIC_BEFORE = re.compile(r"\d+(?:\.\d+)?\s+$")
_PLSS_SEC_LENGTH_FOLLOW = re.compile(
    r"\s*(?:FT\b\.?|FEET\b|FOOT\b|M\b(?!\s*\d)|METERS?\b|METRES?\b|"
    r"YARDS?\b|YDS?\b\.?|CHAINS?\b|RODS?\b|LINKS?\b|POLES?\b|PERCH(?:ES)?\b)"
)
_PLSS_PM_TIME_PHRASE = re.compile(r"\b(?:O(?:'|\s+)?CLOCK|AT\s+\d+|NOON)\b")
_PLSS_ALIQUOT_PART = r"(?:NE|NW|SE|SW|N|S|E|W)\s*(?:1/\d+|½|¼)"
_PLSS_ALIQUOT_PATTERN = re.compile(
    rf"\b(?P<prefix>(?:{_PLSS_ALIQUOT_PART}\s+OF\s+(?:THE\s+)?)+)?{_PLSS_ALIQUOT_PART}(?![A-Z0-9/])"
)
_PLSS_DISQUALIFYING_FOLLOW = re.compile(
    r"(?:\s*['′\"″]"
    r"|\s*-\s*IN\b"
    r"|[\s-]+(?:°|º|DEG(?:REES?)?\b|MILES?\b|FT\b\.?|FEET\b|FOOT\b|"
    r"INCH(?:ES)?\b|IN\.|RODS?\b|POLES?\b|PERCH(?:ES)?\b|CHAINS?\b|LINKS?\b|"
    r"METERS?\b|METRES?\b|YARDS?\b|YDS?\b\.?|ACRES?\b)"
    r"|\s*(?:°|º))"
)
_PLSS_ANCHOR_FOLLOW = re.compile(
    r"\s+OF\s+(?:THE\s+)?(?:SECTION|SEC\.?|LOT|TRACT|GOVERNMENT|GOVT\.?)\b"
)


def extract_plss_metadata(text: str) -> dict[str, str | None]:
    """Extract PLSS (Public Land Survey System) metadata from text.

    Args:
        text: Legal description text

    Returns:
        Dict with section, township, range, principal_meridian, aliquot
    """
    plss_data: dict[str, str | None] = {
        "section": None,
        "township": None,
        "range": None,
        "principal_meridian": None,
        "aliquot": None,
    }

    text_upper = text.upper()

    for section_match in _PLSS_SEC_PATTERN.finditer(text_upper):
        keyword = section_match.group(1)
        sec_num = section_match.group(2)
        if keyword != "SECTION":
            try:
                number = int(sec_num)
            except ValueError:  # Exceeds Python's integer conversion limit.
                continue
            if not 1 <= number <= 36:
                continue
            if _PLSS_SEC_LENGTH_FOLLOW.match(text_upper, section_match.end()):
                continue
            before_sec = text_upper[max(0, section_match.start() - 32) : section_match.start()]
            if _PLSS_SEC_NUMERIC_BEFORE.search(before_sec) and not (
                _PLSS_SEC_SURVEY_REF_BEFORE.search(before_sec)
            ):
                continue
        plss_data["section"] = sec_num
        break

    township_match = re.search(
        r"\b(?:TOWNSHIP|TOWN|T\.?)\s*(\d+)\s*(NORTH|N\.?|SOUTH|S\.?)\b", text_upper
    )
    if township_match:
        township_num = township_match.group(1)
        direction_token = township_match.group(2)
        direction = "N" if direction_token.startswith("N") else "S"
        plss_data["township"] = f"{township_num} {direction}"

    range_match = re.search(r"\b(?:RANGE|R\.?)\s*(\d+)\s*(EAST|E\.?|WEST|W\.?)\b", text_upper)
    if range_match:
        range_num = range_match.group(1)
        direction_token = range_match.group(2)
        direction = "W" if direction_token.startswith("W") else "E"
        plss_data["range"] = f"{range_num} {direction}"

    pm_patterns = [
        r"\b(?:IN\s+|THE\s+)?([A-Z0-9]+(?:\s+[A-Z0-9]+){0,4})\s+PRINCIPAL\s+MERIDIAN\b",
        r"\b(?:IN\s+|THE\s+)?([A-Z0-9]+(?:\s+[A-Z0-9]+){0,4})\s+P\.?M\.?\b",
    ]
    for pattern_idx, pattern in enumerate(pm_patterns):
        for pm_match in re.finditer(pattern, text_upper):
            raw_meridian = pm_match.group(1).strip()
            # Reject time-of-day phrases like "AT 3 P.M." or "AT 3 O'CLOCK P.M."
            if re.search(r"(?:^|\s)\d+$", raw_meridian):
                continue
            if pattern_idx == 1:
                clause_start = max(
                    text_upper.rfind(sep, 0, pm_match.start()) for sep in (";", ",", "\n", ". ")
                )
                clause_before_pm = text_upper[clause_start + 1 : pm_match.end()]
                if _PLSS_PM_TIME_PHRASE.search(clause_before_pm):
                    continue
            meridian_name = raw_meridian.title()
            plss_data["principal_meridian"] = f"{meridian_name} Principal Meridian"
            break
        if plss_data["principal_meridian"] is not None:
            break

    has_plss_anchor = any(
        plss_data[key] is not None for key in ("section", "township", "range", "principal_meridian")
    )
    for aliquot_match in _PLSS_ALIQUOT_PATTERN.finditer(text_upper):
        if _PLSS_DISQUALIFYING_FOLLOW.match(text_upper, aliquot_match.end()):
            continue
        is_multi_level = aliquot_match.group("prefix") is not None
        if not is_multi_level and not (
            has_plss_anchor or _PLSS_ANCHOR_FOLLOW.match(text_upper, aliquot_match.end())
        ):
            continue
        aliquot_text = aliquot_match.group(0)
        aliquot_text = aliquot_text.replace("½", "1/2").replace("¼", "1/4")
        plss_data["aliquot"] = aliquot_text
        break

    return plss_data


_WITNESS_TREE_SPECIES = re.compile(
    r"\b(?:a(?>\s+))?(?:\w+(?>\s+))?\b(?:oak|hickory|elm|pine|walnut|sycamore|maple|beech|"
    r"poplar|cedar|ash|birch|chestnut|cottonwood|willow|cypress)\b",
    re.IGNORECASE,
)
_WITNESS_BEARS = re.compile(r"\bbears?\b", re.IGNORECASE)
_WITNESS_DISTANCE = re.compile(r"(?:dist(?:ant)?|links?|feet|ft)", re.IGNORECASE)


def extract_witness_trees(text: str) -> list[str]:
    """Extract witness tree / reference mark descriptions.

    Historical surveyors recorded trees near corners with species,
    diameter, bearing and distance. Stored verbatim per architecture
    principle #3 (preserve deed language).

    Args:
        text: Legal description text

    Returns:
        List of verbatim witness tree descriptions
    """
    trees: list[str] = []

    for clause in re.split(r";|\.(?!\d)", text):
        species = _WITNESS_TREE_SPECIES.search(clause)
        if species is None:
            continue
        bears = _WITNESS_BEARS.search(clause, species.end())
        if bears is None:
            continue
        if _WITNESS_DISTANCE.search(clause, bears.end()) is None:
            continue
        trees.append(clause[species.start() :].strip())

    return trees


def extract_coordinate_system(text: str) -> tuple[str | None, str | None]:
    """Extract State Plane or other coordinate system reference.

    Advisory only -- no grid correction computation.

    Args:
        text: Legal description text

    Returns:
        Tuple of (coordinate_system, fips_code) -- both may be None
    """
    coordinate_system = None
    fips_code = None

    spcs_match = re.search(
        r"(State\s+Plane\s+Coordinate\s+System[^.;]*?)(?:\.|;|$)",
        text,
        re.IGNORECASE,
    )
    if spcs_match:
        coordinate_system = spcs_match.group(1).strip()

    fips_match = re.search(r"\bFIPS\s+(?:Zone\s+)?(\d{4})\b", text, re.IGNORECASE)
    if fips_match:
        fips_code = fips_match.group(1)

    return (coordinate_system, fips_code)
