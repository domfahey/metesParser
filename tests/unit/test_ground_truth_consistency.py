"""Internal consistency of the sample-deed ground truths.

Each ground truth records its deed's legal description and the courses read from it. These
checks catch a course that disagrees with its own description or with itself; they do not
establish that the description matches the recorded deed (the PDF checks did that).
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import TypeGuard

import pytest
from mp_models import DeedCall
from mp_parse.monuments import classify_monument
from mp_verify import verify_closure

SAMPLE_DEEDS = Path(__file__).resolve().parents[2] / "sample_deeds"
GROUND_TRUTHS = sorted(SAMPLE_DEEDS.glob("*.ground_truth.json"))

_DEG_UNIT = r"(?:[°\u00ba]|deg(?:rees?)?\.?|d\.?(?![a-z]))"
_MIN_UNIT = r"(?:'(?!')|\u2019(?!\u2019)|\u2032(?!\u2032)|min(?:utes?)?\.?|m\.?(?![a-z]))"
_SEC_UNIT = r"(?:[\"\u201d\u2033]|''|\u2019\u2019|\u2032\u2032|sec(?:onds?)?\.?|s\.?(?![a-z]))"

_QUADRANT = re.compile(
    rf"\b(?P<ns>North|South|N|S)(?![a-z])\.?\s*"
    rf"(?P<deg>\d{{1,3}})\s*{_DEG_UNIT}"
    rf"(?:\s*,?\s*(?P<min>\d{{1,2}})\.?\s*{_MIN_UNIT})?"
    rf"(?:\s*,?\s*(?:and\s+)?(?P<sec>\d{{1,2}}(?:\.\d+)?)\s*{_SEC_UNIT})?"
    rf"\s*,?\s*(?P<ew>East|West|E|W)\b\.?",
    re.IGNORECASE,
)
_DUE_CARDINAL = re.compile(r"\bdue\s+(north|south|east|west)\b", re.IGNORECASE)
_DUE_CARDINAL_AZIMUTH = {"north": 0.0, "east": 90.0, "south": 180.0, "west": 270.0}
_OVERRIDE_PREFIXES = ("printed_", "intended_", "corrected_")
_CLOSURE_FIELDS = {
    "course",
    "direction_text",
    "bearing_quadrant",
    "bearing_azimuth_deg_from_north",
    "distance_ft",
    "curve_dir",
    "radius_ft",
    "delta_deg",
    "arc_length_ft",
    "chord_bearing",
    "chord_length_ft",
    "non_tangent",
    "is_indefinite",
    "along",
    "to",
    "notes",
}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# Zero-course records still exercise their count, source text, and closure assertions.
COURSE_CASES = [path for path in GROUND_TRUTHS if _load(path).get("expected_calls")]


def _squash(text: str) -> str:
    return " ".join(text.split())


def _is_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _parse_direction(text: str) -> tuple[float, str] | None:
    """Parse a DMS or 'due <cardinal>' bearing into (azimuth_deg, description_regex)."""
    match = _QUADRANT.search(text)
    if match:
        ns = match.group("ns")[0].upper()
        ew = match.group("ew")[0].upper()
        deg = int(match.group("deg"))
        mins = int(match.group("min") or 0)
        secs_str = match.group("sec")
        secs = float(secs_str or 0.0)
        angle = deg + mins / 60 + secs / 3600
        if deg > 90 or mins >= 60 or secs >= 60 or angle > 90.0:
            return None
        azimuth = {"NE": angle, "SE": 180 - angle, "SW": 180 + angle, "NW": 360 - angle}[
            ns + ew
        ] % 360

        ns_pat = "(?:North|N)" if ns == "N" else "(?:South|S)"
        ew_pat = "(?:East|E)" if ew == "E" else "(?:West|W)"
        min_clause = rf"\s*,?\s*0?{mins}\.?\s*{_MIN_UNIT}"
        min_pat = rf"(?:{min_clause})?" if mins == 0 else min_clause
        if secs == 0:
            sec_clause = rf"\s*,?\s*0?0(?:\.0+)?\s*{_SEC_UNIT}"
            sec_pat = rf"(?:{sec_clause})?"
        elif secs.is_integer():
            sec_pat = rf"\s*,?\s*(?:and\s+)?0?{int(secs)}(?:\.0+)?\s*{_SEC_UNIT}"
        else:
            assert secs_str is not None
            whole_part, frac_part = secs_str.split(".", 1)
            frac_trimmed = frac_part.rstrip("0")
            sec_pat = rf"\s*,?\s*0?{int(whole_part)}\.{re.escape(frac_trimmed)}0*\s*{_SEC_UNIT}"

        pattern = (
            rf"\b{ns_pat}(?![a-z])\.?\s*0?{deg}\s*{_DEG_UNIT}"
            rf"{min_pat}{sec_pat}\s*,?\s*{ew_pat}\b\.?"
        )
        return azimuth, pattern

    due_match = _DUE_CARDINAL.search(text)
    if due_match:
        cardinal = due_match.group(1).lower()
        return _DUE_CARDINAL_AZIMUTH[cardinal], rf"\bdue\s+{cardinal}\b"

    return None


def _quadrant_azimuth(quadrant: str) -> float | None:
    parsed = _parse_direction(quadrant)
    return parsed[0] if parsed is not None else None


_UNQUALIFIED_ANGLE = re.compile(
    rf"\b\d{{1,3}}(?:\.\d+)?\s*{_DEG_UNIT}"
    rf"(?:\s*[,:]?\s*\d{{1,2}}(?:\.\d+)?\.?\s*{_MIN_UNIT}"
    r"(?!\s*,?\s*\d+(?:\.\d+)?\s*inch(?:es)?\b))?"
    rf"(?:\s*[,:]?\s*\d{{1,2}}(?:\.\d+)?\s*{_SEC_UNIT})?",
    re.IGNORECASE,
)
_FEET = re.compile(
    r"(?:\b(?P<label>radius|arc|chord|width|total)\b(?:\s+(?:length|distance))?"
    r"(?:\s+(?:of|is))?\s*[:=]?\s*)?"
    r"(?:(?P<sign>[-+−])\s*|(?<![\d.,+−/-]))"
    r"(?:(?P<grouped>\d{1,3}(?:,\d{3})+(?:\.\d+)?)|(?P<plain>\d+(?:[.,]\d+)?))"
    # "four hundred Eighteen (418) feet" repeats a worded length in figures.
    r"\)?\s*(?:feet\b|foot\b|ft\b\.?|['’′])"
    r'(?:\s*,?\s*(?P<inches>\d+(?:\.\d+)?)\s*(?:inch(?:es)?\b|["″]))?',
    re.IGNORECASE,
)
# "In width or breadth" describes a parcel course in the Euclid Avenue deeds.
_REFERENCE_AFTER = re.compile(
    r"[\s-]*(?:wide|right[\s-]+of[\s-]+way|in\s+width(?!\s+or\s+breadth)"
    r"|(?:\w+wardly\s+)?therefrom)\b",
    re.IGNORECASE,
)
_CURVE_FIELDS = {"radius": "radius_ft", "arc": "arc_length_ft", "chord": "chord_length_ft"}
# Outside an explicit transition, an enumerator needs a clause boundary and course wording.
_DIRECTION_START = (
    r"\b(?:due\s+(?:north|south|east|west)\b|"
    r"(?:north|south|east|west|northeast|northwest|southeast|southwest)(?:erly|wardly)?\b|"
    r"[NS][EW]\b|[NSEW]\.?\s*\d)"
)
_COURSE_START = rf"(?:\b(?:in\s+an?\s+)?{_DIRECTION_START}|\b(?:an?\s+)?curv(?:e|ing)\b)"
_COURSE_NUMBER = r"(?:\((?:\d+|[a-z])\)|\d+[.)])"
_COURSE_ORDINAL = (
    r"(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|"
    r"thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth|twentieth)\b,?"
)
_COURSE_BREAK = re.compile(
    rf"""
    \b(?:thence|then)\b (?:\s*[,;:]?\s*{_COURSE_NUMBER}(?=\s|{_COURSE_START}))?
    # A lot number, including "Lot No. (2)", is part of the current course.
    | (?: ^[ \t]* | (?<=[;:,])\s* | (?<!\bNo\.)(?<=[.)])\s+ | (?<=\band)\s+ )
      (?:{_COURSE_NUMBER}|{_COURSE_ORDINAL})\s*
      (?={_COURSE_START}|\b(?:along|(?:still\s+)?continuing\s+along)\b)
    # A lettered tie can follow its street name directly: "side of Arbegast Drive (a) North 47".
    | \([a-z]\)\s* (?=(?:North|South)\s+\d)
    | ;\s* (?={_COURSE_START})
    # Require stronger evidence after an abbreviation or a possible line wrap.
    | (?: (?:\.|\brunning)\s+ | (?:(?<=\bfeet)|(?<=\bfoot)|(?<=\bft))[ \t]*\n\s* )
      (?=(?:due\s+)?(?:north|south|east|west)\b|[NSEW]\.?\s*\d)
    """,
    re.IGNORECASE | re.MULTILINE | re.VERBOSE,
)


def _printed_feet(text: str) -> dict[str, float | None]:
    """Keep each course's first length per role, giving an explicit total precedence."""
    lengths: dict[str, float | None] = {}
    # A separator prevents the feet and inches on opposite sides of an angle from joining.
    text = _UNQUALIFIED_ANGLE.sub("|", _QUADRANT.sub("|", text))
    for match in _FEET.finditer(text):
        label = (match.group("label") or "").lower()
        if label == "width" or _REFERENCE_AFTER.match(text, match.end()):
            continue
        field = _CURVE_FIELDS.get(label, "distance_ft")
        if field in lengths and label != "total":
            continue
        if match.group("sign") in ("-", "−"):
            # Preserve the role so neither an omitted field nor a later offset can match it.
            lengths[field] = None
            continue
        grouped = match.group("grouped")
        amount = grouped.replace(",", "") if grouped else match.group("plain").replace(",", ".")
        feet = float(amount)
        if inches := match.group("inches"):
            # The Kings Highway fixtures transcribe feet plus inches to four decimal places.
            feet = round(feet + float(inches) / 12, 4)
        lengths[field] = feet
    return lengths


def _course_evidence(text: str, calls: list[dict]) -> Iterator[tuple[str, dict[str, float | None]]]:
    """Split before normalizing whitespace so line-initial course numbers survive."""
    clauses = _COURSE_BREAK.split(text)
    if (
        len(clauses) > 1
        and not (calls and calls[0].get("is_tie_in"))
        and re.search(r"\b(?:beginning|commencing)\b", clauses[0], re.IGNORECASE)
    ):
        clauses = clauses[1:]
    for clause in clauses:
        # A later tract's point of beginning can describe its own locating course.
        clause = re.split(r"\b(?:beginning|commencing)\s+at\b", clause, maxsplit=1, flags=re.I)[0]
        clause = _squash(clause)
        lengths = _printed_feet(clause)
        if lengths or re.match(_COURSE_START, clause, re.IGNORECASE):
            yield clause, lengths


def _ids(paths: list[Path]) -> list[str]:
    return [path.name.removesuffix(".ground_truth.json") for path in paths]


@pytest.mark.parametrize("path", COURSE_CASES, ids=_ids(COURSE_CASES))
def test_azimuth_range_and_quadrant_agreement(path):
    for call in _load(path)["expected_calls"]:
        quadrant = call.get("bearing_quadrant")
        azimuth = call.get("bearing_azimuth_deg_from_north")
        assert azimuth is None or (_is_number(azimuth) and 0 <= azimuth < 360), (
            f"course {call['course']}: invalid azimuth {azimuth!r}"
        )
        if not quadrant:
            continue
        assert azimuth is not None, f"course {call['course']}: {quadrant!r} without an azimuth"
        expected = _quadrant_azimuth(quadrant)
        assert expected is not None, f"course {call['course']}: unparsed {quadrant!r}"
        difference = abs(azimuth - expected) % 360
        assert min(difference, 360 - difference) <= 30.5 / 3600, (
            f"course {call['course']}: quadrant does not match azimuth"
        )


@pytest.mark.parametrize("path", COURSE_CASES, ids=_ids(COURSE_CASES))
def test_bearing_appears_in_the_description(path):
    """Use each course's own bearing, excluding adjoining lines and endpoints."""
    gt = _load(path)
    calls = gt["expected_calls"]
    courses = _course_evidence(gt.get("expected_legal_description") or "", calls)
    for call in calls:
        direction = call.get("direction_text") or ""
        azimuth = call.get("bearing_azimuth_deg_from_north")
        parsed = _parse_direction(direction)
        if azimuth is not None:
            assert parsed is not None, (
                f"course {call['course']}: numeric azimuth {azimuth} with unparsed "
                f"direction_text {direction!r}"
            )
            expected_azimuth, _ = parsed
            difference = abs(azimuth - expected_azimuth) % 360
            assert min(difference, 360 - difference) < 1e-6, (
                f"course {call['course']}: direction_text {direction!r} gives "
                f"{expected_azimuth:.8f}° but bearing_azimuth_deg_from_north is {azimuth}"
            )
        elif parsed is not None:
            raise AssertionError(
                f"course {call['course']}: parsed bearing {direction!r} without an azimuth"
            )
        assert direction.strip(), f"course {call['course']}: empty direction"
        if parsed is not None:
            patterns = [parsed[1]]
            bearing_start = rf"{_QUADRANT.pattern}|{_DUE_CARDINAL.pattern}"
        else:
            # A curve can quote a direction and a turn separated by the along clause.
            patterns = [rf"\b{re.escape(part)}\b" for part in _squash(direction).split(", ")]
            bearing_start = _DIRECTION_START
        clause, _ = next(courses, ("", {}))
        for field in ("along", "to"):
            if reference := call.get(field):
                clause = clause.replace(_squash(reference), " ")
        # An unlabelled endpoint can also include a bearing to another monument.
        for endpoint in re.finditer(r"\bto\b", clause, re.IGNORECASE):
            if "distance_ft" in _printed_feet(clause[: endpoint.start()]):
                clause = clause[: endpoint.start()]
                break
        for pattern in patterns:
            match = re.search(pattern, clause, re.IGNORECASE)
            # A reference can repeat the expected bearing after a different course bearing.
            assert match and not re.search(bearing_start, clause[: match.start()], re.IGNORECASE), (
                f"course {call['course']}: {direction!r} not found in legal description "
                f"for this course: {clause!r}"
            )
            clause = clause[match.end() :]


@pytest.mark.parametrize("path", GROUND_TRUTHS, ids=_ids(GROUND_TRUTHS))
def test_source_phrases_and_monuments_match_the_description(path):
    gt = _load(path)
    legal = _squash(gt.get("expected_legal_description") or "")
    assert legal, "missing legal description"
    for field in ("expected_pob", "expected_poc"):
        value = gt.get(field)
        if value:
            assert _squash(value) in legal, f"{field} not found verbatim in legal description"
    for call in gt.get("expected_calls") or []:
        for field in ("along", "to"):
            value = call.get(field)
            if value:
                assert _squash(value) in legal, f"course {call['course']} {field}: {value!r}"
        monument_type = call.get("monument_type")
        if monument_type is not None:
            to_text = call.get("to") or ""
            assert classify_monument(to_text) == monument_type, (
                f"course {call['course']}: monument_type={monument_type!r} "
                f"not supported by to={to_text!r}"
            )


@pytest.mark.parametrize("path", GROUND_TRUTHS, ids=_ids(GROUND_TRUTHS))
def test_text_has_no_duplicate_words_or_line_break_hyphens(path):
    gt = _load(path)
    for field in ("expected_legal_description", "expected_normalized_text"):
        text = gt.get(field) or ""
        if not text:
            continue
        dup = re.search(r"\b([A-Za-z]{2,})\s+\1\b", text, re.IGNORECASE)
        assert dup is None, f"{field}: duplicate consecutive word {dup.group(0)!r}"
        broken = re.search(r"[A-Za-z]+-\n[A-Za-z]+", text)
        assert broken is None, f"{field}: unjoined line-break hyphen {broken.group(0)!r}"
        split_dir = re.search(
            r"\b(?:North|South)-(?:east|west)(?:erly|wardly)\b"
            r"|\b(?:North|South)(?:east|west)-(?:erly|wardly)\b",
            text,
            re.IGNORECASE,
        )
        assert split_dir is None, f"{field}: soft-hyphenated direction {split_dir.group(0)!r}"


@pytest.mark.parametrize("path", GROUND_TRUTHS, ids=_ids(GROUND_TRUTHS))
def test_course_lengths_match_printed_measurements(path):
    gt = _load(path)
    _check_course_lengths(gt.get("expected_legal_description") or "", gt["expected_calls"])


def _check_course_lengths(legal: str, calls: list[dict]) -> None:
    """Match each course to its own measurements, in either arc/radius order."""
    courses = _course_evidence(legal, calls)
    for call in calls:
        _, printed = next(courses, ("", {}))
        if (
            "arc_length_ft" not in printed
            and "distance_ft" in printed
            and printed.keys() & {"radius_ft", "chord_length_ft"}
        ):
            # A curve's unlabelled length ("radius 500 feet, a distance of 87.27 feet") is its arc.
            printed = printed | {"arc_length_ft": printed["distance_ft"]}
        radius = call.get("radius_ft")
        arc = call.get("arc_length_ft")
        delta = call.get("delta_deg")
        distance = call.get("distance_ft")
        for field in _CURVE_FIELDS.values():
            value = call.get(field)
            if value is not None or field in printed:
                assert _is_number(value) and printed.get(field) == value, (
                    f"course {call['course']} {field}: recorded {value!r}, "
                    f"printed {printed.get(field)!r}"
                )
        if arc is None:
            assert _is_number(distance) and printed.get("distance_ft") == distance, (
                f"course {call['course']}: {distance} feet missing or out of order"
            )
        elif distance is not None:
            assert _is_number(distance) and abs(arc - distance) <= 1e-4, (
                f"course {call['course']}: distance_ft != arc_length_ft"
            )
        if radius is not None and arc is not None and delta is not None:
            expected_arc = radius * math.radians(delta)
            assert abs(expected_arc - arc) <= 0.05, (
                f"course {call['course']}: R*delta={expected_arc:.4f} != arc={arc}"
            )
    extra = next(courses, None)
    assert extra is None, f"unmatched source course {len(calls) + 1}: {extra}"


@pytest.mark.parametrize("path", COURSE_CASES, ids=_ids(COURSE_CASES))
def test_ground_truth_records_printed_values_without_overrides(path):
    """Ground truths store verbatim transcribed deed values, never corrected substitutes."""
    for call in _load(path).get("expected_calls") or []:
        overrides = [key for key in call if key.startswith(_OVERRIDE_PREFIXES)]
        assert not overrides, f"course {call['course']}: unexpected override fields {overrides}"


@pytest.mark.parametrize("path", GROUND_TRUTHS, ids=_ids(GROUND_TRUTHS))
def test_call_count_assertion_matches_the_courses(path):
    gt = _load(path)
    assertion = (gt.get("critical_assertions") or {}).get("num_calls")
    calls = gt.get("expected_calls")
    assert isinstance(calls, list), "expected_calls must be a list, including for zero courses"
    assert isinstance(assertion, dict) and assertion.get("operator") == "==", (
        "num_calls must specify an exact count"
    )
    expected = assertion.get("expected")
    assert type(expected) is int and expected == len(calls), (
        f"num_calls expected {expected!r}, found {len(calls)} courses"
    )


@pytest.mark.parametrize("path", GROUND_TRUTHS, ids=_ids(GROUND_TRUTHS))
def test_no_html_entities(path):
    assert not re.search(r"&(?:amp|lt|gt|quot|#\d+);", path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", GROUND_TRUTHS, ids=_ids(GROUND_TRUTHS))
def test_expected_closure_is_structured_dict(path):
    """Every ground truth stores a structured expected_closure with boolean closure_passed."""
    gt = _load(path)
    closure = gt.get("expected_closure")
    assert isinstance(closure, dict), f"expected_closure must be a dict, got {closure!r}"
    assert isinstance(closure.get("closure_passed"), bool), (
        f"expected_closure.closure_passed must be bool, got {closure.get('closure_passed')!r}"
    )
    if not (gt.get("expected_calls") or []):
        assert closure["closure_passed"] is False, (
            "zero-call ground truth cannot have closure_passed=True"
        )


def _single_figure(gt: dict) -> list[dict] | None:
    """Return the courses of a ground truth's only figure (tie courses excluded), if one."""
    figures: dict[str, list[dict]] = defaultdict(list)
    for call in gt.get("expected_calls") or []:
        if not call.get("is_tie_in"):
            figures[call.get("tract") or "all"].append(call)
    return next(iter(figures.values())) if len(figures) == 1 else None


# Ground truths storing one closure for one figure; multi-figure deeds note theirs per figure.
CLOSURE_CASES = [
    path
    for path in GROUND_TRUTHS
    if _single_figure(_load(path))
    and _is_number((_load(path).get("expected_closure") or {}).get("misclosure_ft"))
]


@pytest.mark.parametrize("path", CLOSURE_CASES, ids=_ids(CLOSURE_CASES))
def test_stored_closure_matches_the_courses(path):
    """The stored misclosure and area are recomputed from the courses."""
    gt = _load(path)
    stored = gt["expected_closure"]
    calls = _single_figure(gt)
    assert calls, "expected one nonempty boundary for stored closure"
    assert all(
        call.get("bearing_azimuth_deg_from_north") is not None or call.get("curve_dir")
        for call in calls
    ), "a misclosure is stored for courses without bearings"
    misclosure_ft = stored.get("misclosure_ft")
    assert _is_number(misclosure_ft), f"misclosure_ft must be numeric, got {misclosure_ft!r}"
    raw_tolerance = stored.get("misclosure_tolerance_ft", 0.01)
    tolerance = 0.01 if raw_tolerance is None else raw_tolerance
    assert _is_number(tolerance), f"misclosure_tolerance_ft must be numeric, got {tolerance!r}"
    result = verify_closure(
        [
            DeedCall(**{key: value for key, value in call.items() if key in _CLOSURE_FIELDS})
            for call in calls
        ],
        closure_tolerance_ft=tolerance,
    )
    assert result.misclosure_available, "misclosure_ft stored but misclosure is unavailable"
    assert result.misclosure_ft == pytest.approx(misclosure_ft, abs=0.002), "misclosure_ft mismatch"
    assert stored["closure_passed"] == result.closure_passed, "closure_passed mismatch"
    perimeter_ft = stored.get("perimeter_ft")
    if perimeter_ft is not None:
        assert _is_number(perimeter_ft), f"perimeter_ft must be numeric, got {perimeter_ft!r}"
        assert result.perimeter_available, "perimeter_ft stored but perimeter is unavailable"
        assert result.perimeter_ft == pytest.approx(perimeter_ft, abs=0.05), "perimeter_ft mismatch"
    area_sq_ft = stored.get("area_sq_ft")
    if area_sq_ft is not None:
        assert _is_number(area_sq_ft), f"area_sq_ft must be numeric, got {area_sq_ft!r}"
        assert result.area_available, "area_sq_ft stored but area is unavailable"
        assert result.area_sq_ft == pytest.approx(area_sq_ft, abs=0.05), "area_sq_ft mismatch"
    area_acres = stored.get("area_acres")
    if area_acres is not None:
        assert _is_number(area_acres), f"area_acres must be numeric, got {area_acres!r}"
        assert result.area_available, "area_acres stored but area is unavailable"
        assert result.area_acres == pytest.approx(area_acres, abs=0.002), "area_acres mismatch"


def _write_gt(tmp_path: Path, name: str, payload: dict) -> Path:
    path = tmp_path / f"{name}.ground_truth.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _square_calls(closing_distance_ft: float = 100.0) -> list[dict]:
    return [
        {
            "course": 1,
            "direction_text": "N 0°00'00\" E",
            "bearing_quadrant": "N 0°00'00\" E",
            "bearing_azimuth_deg_from_north": 0.0,
            "distance_ft": 100.0,
        },
        {
            "course": 2,
            "direction_text": "N 90°00'00\" E",
            "bearing_quadrant": "N 90°00'00\" E",
            "bearing_azimuth_deg_from_north": 90.0,
            "distance_ft": 100.0,
        },
        {
            "course": 3,
            "direction_text": "S 0°00'00\" E",
            "bearing_quadrant": "S 0°00'00\" E",
            "bearing_azimuth_deg_from_north": 180.0,
            "distance_ft": 100.0,
        },
        {
            "course": 4,
            "direction_text": "S 90°00'00\" W",
            "bearing_quadrant": "S 90°00'00\" W",
            "bearing_azimuth_deg_from_north": 270.0,
            "distance_ft": closing_distance_ft,
        },
    ]


class TestPrintedDistanceChecks:
    @pytest.mark.parametrize(
        "courses",
        [
            "(1) due North 100 feet; (2) due East 125 feet.",
            "1) due North 100 feet; 2) due East 125 feet.",
            "1. due North 100 feet; 2. due East 125 feet.",
            "First, due North 100 feet; Second, due East 125 feet.",
            "(1)due North 100 feet;(2)due East 125 feet.",
            "(1) due North 100 feet, (2) due East 125 feet.",
            "(1) due North 100 feet; and (2) due East 125 feet.",
            "(1) due North 100 feet\n(2) due East 125 feet.",
        ],
    )
    def test_numbered_courses_keep_their_bearings_and_lengths(self, tmp_path, courses):
        payload = {
            "expected_legal_description": "THENCE the following two courses and distances: "
            + courses,
            "expected_calls": [
                {
                    "course": 1,
                    "direction_text": "due North",
                    "bearing_azimuth_deg_from_north": 0,
                    "distance_ft": 100,
                },
                {
                    "course": 2,
                    "direction_text": "due East",
                    "bearing_azimuth_deg_from_north": 90,
                    "distance_ft": 125,
                },
            ],
        }
        path = _write_gt(tmp_path, "numbered", payload)
        test_course_lengths_match_printed_measurements(path)
        test_bearing_appears_in_the_description(path)

    @pytest.mark.parametrize(
        "prefix",
        ["a distance of -", "a distance of −", "a distance of - ", "a distance of − ", ",- "],
    )
    def test_negative_distance_cannot_use_its_magnitude_or_an_incidental_length(self, prefix):
        source = f"North {prefix}2.86 feet to a pin, which is 40 feet from the avenue."
        for distance in (2.86, 40):
            with pytest.raises(AssertionError, match="course 1: .* feet"):
                _check_course_lengths(source, [{"course": 1, "distance_ft": distance}])

    def test_negative_radius_cannot_disappear_from_a_curve(self):
        source = "Curving right, radius - 565.45 feet, arc 304.57 feet."
        call = {"course": 1, "curve_dir": "right", "arc_length_ft": 304.57}
        with pytest.raises(AssertionError, match="course 1 radius_ft"):
            _check_course_lengths(source, [call])

    @pytest.mark.parametrize("recorded", [0, 1])
    def test_source_course_cannot_be_omitted_at_the_end(self, recorded):
        source = "THENCE North 100 feet to a stake; THENCE due East 25 feet to the beginning."
        calls = [{"course": 1, "distance_ft": 100}, {"course": 2, "distance_ft": 25}]
        _check_course_lengths(source, calls)
        with pytest.raises(AssertionError, match="unmatched source course"):
            _check_course_lengths(source, calls[:recorded])

    @pytest.mark.parametrize("field", ["radius_ft", "arc_length_ft", "chord_length_ft"])
    def test_each_printed_curve_dimension_is_required(self, field):
        source = "Curving right, radius 565.45 feet, arc 304.57 feet, chord 300.90 feet."
        call = {
            "course": 1,
            "curve_dir": "right",
            "radius_ft": 565.45,
            "arc_length_ft": 304.57,
            "distance_ft": 304.57,
            "chord_length_ft": 300.90,
        }
        _check_course_lengths(source, [call])
        with pytest.raises(AssertionError, match=f"course 1 {field}"):
            _check_course_lengths(source, [call | {field: None}])

    @pytest.mark.parametrize(
        "source",
        [
            "THENCE N 0° E 100 feet; S 90° E 125 feet.",
            "Beginning at an iron pin, running North 100 feet to a stake; thence East 125 feet.",
            "THENCE N 45° E along Lot (2) 100 feet to a stake; THENCE S 45° W 125 feet.",
            "THENCE N 45° E 100 feet along Lot No. (2) South 10° E 25 feet from a stone; "
            "THENCE S 45° W 125 feet.",
            "THENCE N 45° E 100 feet along U.S. Eastwardly Line to a pin; THENCE S 45° W 125 feet.",
            "BEGINNING 15 feet from a pin, running due North 100 feet; due East 125 feet.",
            "THENCE the following two courses and distances: Northeast 100 feet; SW 125 feet.",
            "THENCE the following two courses: Northwest 100 feet; in a Southerly direction 125 feet.",
            "THENCE N 45° E 100 feet\nS 45° W 125 feet.",
        ],
    )
    def test_only_course_transitions_split_measurements(self, source):
        _check_course_lengths(
            source, [{"course": 1, "distance_ft": 100}, {"course": 2, "distance_ft": 125}]
        )

    @pytest.mark.parametrize(
        ("distance", "other", "source"),
        [
            (
                141.73,
                66,
                "BEGINNING at Haddon Avenue (66 feet wide); thence Northeast 141.73 feet.",
            ),
            (141.73, 66, "THENCE Northeast along Haddon Avenue, 66 feet in width, 141.73 feet."),
            (
                141.73,
                66,
                "THENCE Northeast 141.73 feet to Haddon Avenue, having a width of 66 feet.",
            ),
            (
                141.73,
                60,
                "BEGINNING 60 feet from a point; running thence (1) Northeast 141.73 feet.",
            ),
            (
                307.52,
                292.51,
                "North passing a stone 292.51 feet from the avenue, a total distance of 307.52 feet.",
            ),
            (
                158.6667,
                10,
                "North parallel to the first course and distant 10 feet eastwardly therefrom 158 feet 8 inches.",
            ),
            (217.14, 68, "East 217.14 feet to a stake, said stake being 68 feet from other lands."),
            (125, 100, "North along Road - 100 feet wide, 125 feet to a stake."),
            (100, 10, "North 100 feet to a pin - 10 feet from the avenue."),
            (100, 10, "North passing a pin - 10 feet from the road, a total distance of 100 feet."),
            (1025.25, 15, "North +1,025.25 feet to a pin, 15 feet from a road."),
            (1025.25, 15, "North + 1,025.25 feet to a pin, 15 feet from a road."),
        ],
    )
    def test_width_or_offset_cannot_replace_the_course_length(self, distance, other, source):
        _check_course_lengths(source, [{"course": 1, "distance_ft": distance}])
        with pytest.raises(AssertionError, match="course 1: .* feet"):
            _check_course_lengths(source, [{"course": 1, "distance_ft": other}])

    def test_one_course_cannot_borrow_a_measurement_from_the_next(self):
        source = (
            "THENCE (1) North 100 feet; THENCE (2) East passing a pin at 75 feet, "
            "a total distance of 125 feet."
        )
        calls = [{"course": 1, "distance_ft": 100}, {"course": 2, "distance_ft": 125}]
        _check_course_lengths(source, calls)
        calls[0]["distance_ft"] = 75
        with pytest.raises(AssertionError, match="course 1: 75 feet"):
            _check_course_lengths(source, calls)

    def test_missing_length_does_not_shift_following_courses(self):
        source = "THENCE North 100 feet; THENCE East to a point; THENCE South 125 feet."
        with pytest.raises(AssertionError, match="course 2: 125 feet"):
            _check_course_lengths(
                source, [{"course": 1, "distance_ft": 100}, {"course": 2, "distance_ft": 125}]
            )

    @pytest.mark.parametrize(
        "source",
        [
            "Northwestwardly an arc distance of 182.19 feet along a curve of radius 4173.79 feet.",
            "Curving left with a radius of 4173.79 feet, an arc distance of 182.19 feet.",
        ],
    )
    def test_curve_labels_distinguish_the_arc_from_the_radius(self, source):
        call = {
            "course": 1,
            "curve_dir": "left",
            "radius_ft": 4173.79,
            "arc_length_ft": 182.19,
            "distance_ft": 182.19,
        }
        _check_course_lengths(source, [call])
        call.update(radius_ft=182.19, arc_length_ft=4173.79, distance_ft=4173.79)
        with pytest.raises(AssertionError, match="course 1 radius_ft"):
            _check_course_lengths(source, [call])

    def test_unlabelled_curve_length_is_the_arc(self):
        source = (
            "THENCE along a curve to the right having a radius of 500.00 feet, "
            "a distance of 87.27 feet to a pin."
        )
        call = {
            "course": 1,
            "curve_dir": "right",
            "radius_ft": 500.0,
            "arc_length_ft": 87.27,
            "distance_ft": 87.27,
        }
        _check_course_lengths(source, [call])
        with pytest.raises(AssertionError, match="course 1 arc_length_ft"):
            _check_course_lengths(source, [call | {"arc_length_ft": None}])
        with pytest.raises(AssertionError, match="course 1 arc_length_ft"):
            _check_course_lengths(source, [call | {"arc_length_ft": 500.0, "distance_ft": 500.0}])

    def test_curve_chord_cannot_replace_arc_length(self):
        source = "Curve right, arc 100 feet, chord length 98 feet."
        call = {"course": 1, "curve_dir": "right", "arc_length_ft": 100, "chord_length_ft": 98}
        _check_course_lengths(source, [call])
        call.update(arc_length_ft=98, chord_length_ft=100)
        with pytest.raises(AssertionError, match="course 1 arc_length_ft"):
            _check_course_lengths(source, [call])

    def test_reversing_two_lengths_preserves_the_set_but_breaks_course_order(self, tmp_path):
        path = _write_gt(
            tmp_path,
            "reversed",
            {
                "expected_legal_description": "North 100 feet, then East 125 feet.",
                "expected_calls": [
                    {"course": 1, "distance_ft": 125},
                    {"course": 2, "distance_ft": 100},
                ],
            },
        )
        with pytest.raises(AssertionError, match="course 1: 125 feet"):
            test_course_lengths_match_printed_measurements(path)

    def test_a_line_and_curve_cannot_share_one_printed_length(self, tmp_path):
        payload = {
            "expected_legal_description": "North 100 feet, then a curve right, radius 500 feet.",
            "expected_calls": [
                {"course": 1, "distance_ft": 100},
                {"course": 2, "curve_dir": "right", "radius_ft": 500, "arc_length_ft": 100},
            ],
        }
        path = _write_gt(tmp_path, "missing_arc", payload)
        with pytest.raises(AssertionError, match="course 2 arc_length_ft"):
            test_course_lengths_match_printed_measurements(path)
        payload["expected_legal_description"] += " Arc 100 feet."
        path = _write_gt(tmp_path, "with_arc", payload)
        test_course_lengths_match_printed_measurements(path)

    @pytest.mark.parametrize(
        ("distance", "source"),
        [
            (125.75, "125 feet"),
            (25, "125 feet"),
            (125, "125.75 feet"),
            (25, "-25 feet"),
            (2, "25 1/2 feet"),
            (True, "1 ft"),
            (25, "1,025.00 ft"),
            (25, "N 25 degrees E 100 feet"),
            (25, "N 40°25' 30\" E 100 feet"),
            (92, "92 feet, 4 inches"),
            (92.3333, "92 feet, 5 inches"),
        ],
    )
    def test_a_different_measurement_cannot_support_a_course(self, tmp_path, distance, source):
        path = _write_gt(
            tmp_path,
            "different",
            {
                "expected_legal_description": f"THENCE {source}",
                "expected_calls": [{"course": 1, "distance_ft": distance}],
            },
        )
        with pytest.raises(AssertionError, match="course 1: .* feet"):
            test_course_lengths_match_printed_measurements(path)

    @pytest.mark.parametrize(
        ("angle", "distance"),
        [
            ("89°43'30\"", 45.5),
            ("89º 43′ 6″", 43.5),
            ("89 degrees, 43’ 6″", 43.5),
            ("89°43’6’’", 43),
            ("89°43′6′′", 6),
            ("89°43′", 43),
        ],
    )
    def test_angle_minutes_cannot_support_a_course(self, angle, distance):
        source = f"Interior angle {angle} with last course, 200 feet."
        _check_course_lengths(source, [{"course": 1, "distance_ft": 200}])
        with pytest.raises(AssertionError, match="course 1: .* feet"):
            _check_course_lengths(source, [{"course": 1, "distance_ft": distance}])

    @pytest.mark.parametrize(
        ("source", "distance"),
        [
            ("Interior angle 89°43′ 200' 6\"", 200.5),
            ("Interior angle 89°43′ 6″; then 43' 6\"", 43.5),
            ("Interior angle 89° 43 feet, 6 inches", 43.5),
            ("Interior angle 89°, 43' 6 inches to a monument.", 43.5),
            ("North 100 feet, 89°43'30\" 6 inches to a monument.", 100),
        ],
    )
    def test_angle_does_not_hide_adjacent_foot_measurements(self, source, distance):
        _check_course_lengths(source, [{"course": 1, "distance_ft": distance}])

    def test_each_repeated_length_needs_separate_evidence(self, tmp_path):
        calls = [{"course": i, "distance_ft": 125.25} for i in (1, 2)]
        payload = {
            "expected_legal_description": "North 125,25 FEET; East 125.2500 ft.",
            "expected_calls": calls,
        }
        test_course_lengths_match_printed_measurements(_write_gt(tmp_path, "both", payload))
        payload["expected_legal_description"] = "North 125,25 FEET; East 125.50 ft."
        with pytest.raises(AssertionError, match="course 2: .* feet"):
            test_course_lengths_match_printed_measurements(_write_gt(tmp_path, "one", payload))

    def test_curve_dimension_must_match_the_whole_printed_value(self, tmp_path):
        payload = {
            "expected_legal_description": "Curve right, radius 1,500.00 feet, arc 100'.",
            "expected_calls": [
                {"course": 1, "curve_dir": "right", "radius_ft": 1500, "arc_length_ft": 100}
            ],
        }
        test_course_lengths_match_printed_measurements(_write_gt(tmp_path, "ok", payload))
        payload["expected_calls"][0]["radius_ft"] = 500
        with pytest.raises(AssertionError, match="course 1 radius_ft"):
            test_course_lengths_match_printed_measurements(
                _write_gt(tmp_path, "truncated", payload)
            )


class TestBearingConsistencyChecks:
    """Synthetic regression tests for direction_text, azimuth, and description checks."""

    @pytest.mark.parametrize(
        "legal",
        [
            "BEGINNING at a stone N 36° W from Main Street; thence S 36° W 87.31 feet.",
            "THENCE S 36° W 87.31 feet to the beginning. TRACT 2 BEGINNING at a pin N 36° W.",
            "THENCE S 36° W 87.31 feet to a pin bearing N 36° W from the road.",
            "THENCE Northwest 87.31 feet to a pin bearing N 36° W from the road.",
        ],
    )
    def test_locator_bearing_cannot_replace_a_boundary_bearing(self, tmp_path, legal):
        call = {"course": 1, "direction_text": "N 36° W", "bearing_azimuth_deg_from_north": 324}
        payload = {"expected_legal_description": legal, "expected_calls": [call]}
        with pytest.raises(AssertionError, match="course 1: .*not found in legal description"):
            test_bearing_appears_in_the_description(_write_gt(tmp_path, "locator", payload))

    @pytest.mark.parametrize(
        "field, clause",
        [
            ("along", "Northwest along the Southwest line of Haddon Avenue 129 feet"),
            ("to", "NW 129 feet to the Southwest line of Haddon Avenue"),
        ],
    )
    @pytest.mark.parametrize("record_reference", [True, False])
    def test_direction_in_a_reference_is_not_the_course_direction(
        self, tmp_path, field, clause, record_reference
    ):
        reference = "the Southwest line of Haddon Avenue"
        call = {"course": 1, "direction_text": "Southwest"}
        if record_reference:
            call[field] = reference
        payload = {
            "expected_legal_description": f"THENCE {clause}.",
            "expected_calls": [call],
        }
        with pytest.raises(AssertionError, match="course 1: .*not found in legal description"):
            test_bearing_appears_in_the_description(_write_gt(tmp_path, "reference", payload))

    def test_bearings_must_follow_the_order_of_the_courses(self, tmp_path):
        payload = {
            "expected_legal_description": "Due East 10 feet, then due North 20 feet.",
            "expected_calls": [
                {"course": 1, "direction_text": "due North", "bearing_azimuth_deg_from_north": 0},
                {"course": 2, "direction_text": "due East", "bearing_azimuth_deg_from_north": 90},
            ],
        }
        with pytest.raises(AssertionError, match="course 1: .*not found in legal description"):
            test_bearing_appears_in_the_description(_write_gt(tmp_path, "reversed", payload))

    @pytest.mark.parametrize(
        ("direction", "azimuth", "source"),
        [
            ("N 20° E", 20, "North 20 degrees East"),
            ("southwesterly", None, "Southwesterly"),
        ],
    )
    def test_each_bearing_needs_its_own_source_occurrence(
        self, tmp_path, direction, azimuth, source
    ):
        payload = {
            "expected_legal_description": f"{source} 10 feet, then {source} 20 feet.",
            "expected_calls": [
                {
                    "course": i,
                    "direction_text": direction,
                    "bearing_azimuth_deg_from_north": azimuth,
                }
                for i in (1, 2)
            ],
        }
        test_bearing_appears_in_the_description(_write_gt(tmp_path, "twice", payload))
        payload["expected_legal_description"] = f"{source} 10 feet, then Westerly 20 feet."
        with pytest.raises(AssertionError, match="course 2: .*not found in legal description"):
            test_bearing_appears_in_the_description(_write_gt(tmp_path, "once", payload))

    def test_spelled_out_bearing_missing_from_description_fails(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "spelled_missing",
            {
                "expected_legal_description": (
                    "BEGINNING at a point; thence South 30 degrees 00 minutes 00 seconds East, "
                    "100.00 feet."
                ),
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "S 25 degrees 06 minutes 00 seconds E",
                        "bearing_quadrant": "S 25°06'00\" E",
                        "bearing_azimuth_deg_from_north": 154.9,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        with pytest.raises(AssertionError, match="not found in legal description"):
            test_bearing_appears_in_the_description(gt_path)

    def test_spelled_out_bearing_matching_description_passes(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "spelled_match",
            {
                "expected_legal_description": (
                    "BEGINNING at a point; thence South 25 degrees 06 minutes 00 seconds East, "
                    "100.00 feet."
                ),
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "S 25 degrees 06 minutes 00 seconds E",
                        "bearing_quadrant": "S 25°06'00\" E",
                        "bearing_azimuth_deg_from_north": 154.9,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        test_bearing_appears_in_the_description(gt_path)

    @pytest.mark.parametrize("legal", ["BEGINNING at a point; thence Northerly 100 feet.", ""])
    def test_numeric_azimuth_with_unparseable_direction_text_fails(
        self, tmp_path: Path, legal: str
    ) -> None:
        gt_path = _write_gt(
            tmp_path,
            "unparseable_direction",
            {
                "expected_legal_description": legal,
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "Northerly",
                        "bearing_quadrant": "N 50°45'00\" E",
                        "bearing_azimuth_deg_from_north": 50.75,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        with pytest.raises(AssertionError, match="unparsed direction_text"):
            test_bearing_appears_in_the_description(gt_path)

    @pytest.mark.parametrize(
        "legal",
        [
            "BEGINNING at a point; thence North 50 degrees 45 minutes 00 seconds East, 417.57 feet.",
            "",
        ],
    )
    def test_direction_text_diverging_from_azimuth_fails(self, tmp_path: Path, legal: str) -> None:
        gt_path = _write_gt(
            tmp_path,
            "azimuth_divergence",
            {
                "expected_legal_description": legal,
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "N 50°45'00\" E",
                        "bearing_quadrant": "N 56°45'00\" E",
                        "bearing_azimuth_deg_from_north": 56.75,
                        "distance_ft": 417.57,
                    }
                ],
            },
        )
        with pytest.raises(AssertionError, match="but bearing_azimuth_deg_from_north is"):
            test_bearing_appears_in_the_description(gt_path)

    def test_due_cardinal_direction_text_is_checked(self, tmp_path: Path) -> None:
        ok_path = _write_gt(
            tmp_path,
            "due_ok",
            {
                "expected_legal_description": "BEGINNING at a point; thence due West 100 feet.",
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "due West",
                        "bearing_quadrant": None,
                        "bearing_azimuth_deg_from_north": 270.0,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        test_bearing_appears_in_the_description(ok_path)

        wrong_az_path = _write_gt(
            tmp_path,
            "due_wrong_az",
            {
                "expected_legal_description": "BEGINNING at a point; thence due West 100 feet.",
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "due West",
                        "bearing_quadrant": None,
                        "bearing_azimuth_deg_from_north": 90.0,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        with pytest.raises(AssertionError, match="but bearing_azimuth_deg_from_north is"):
            test_bearing_appears_in_the_description(wrong_az_path)

        missing_desc_path = _write_gt(
            tmp_path,
            "due_missing_desc",
            {
                "expected_legal_description": "BEGINNING at a point; thence due East 100 feet.",
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "due West",
                        "bearing_quadrant": None,
                        "bearing_azimuth_deg_from_north": 270.0,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        with pytest.raises(AssertionError, match="not found in legal description"):
            test_bearing_appears_in_the_description(missing_desc_path)

    def test_azimuth_360_wrap_passes(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "wrap_360",
            {
                "expected_legal_description": (
                    "BEGINNING at a point; thence North 0 degrees 00 minutes 00 seconds West, "
                    "100.00 feet."
                ),
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "N 0°00'00\" W",
                        "bearing_quadrant": "N 0°00'00\" W",
                        "bearing_azimuth_deg_from_north": 0.0,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        test_bearing_appears_in_the_description(gt_path)

    @pytest.mark.parametrize(
        ("direction_text", "azimuth", "legal_bearing"),
        [
            ("N 50°45' E", 50.75, "North 50 degrees 45 minutes 00 seconds East"),
            ("N 50°45'00\" E", 50.75, "North 50 degrees 45 minutes East"),
            ("N 50°00'00\" E", 50.0, "North 50 degrees East"),
            ("N 50° E", 50.0, "North 50 degrees 00 minutes 00 seconds East"),
            ("N 50°45'05.5\" E", 50.7515278, "North 50 degrees 45 minutes 5.5 seconds East"),
            ("N 50°45'5.5\" E", 50.7515278, "North 50 degrees 45 minutes 05.5 seconds East"),
            ("N 50°45'30\" E", 50.7583333, "N 50°45\u201930\u201d E"),
            ("N 50°45\u201930\u201d E", 50.7583333, "North 50 degrees 45 minutes 30 seconds East"),
            ("N 50°45'30\" E", 50.7583333, "N 50°45'30'' E"),
            ("N 50°45'30'' E", 50.7583333, "North 50 degrees 45 minutes 30 seconds East"),
            ("N 50°45'30\" E", 50.7583333, "N 50d 45m 30s E"),
            ("N 50d 45m 30s E", 50.7583333, "North 50 degrees 45 minutes 30 seconds East"),
            ("N 50°45'30\" E", 50.7583333, "N 50\u00ba45'30\" E"),
            ("N 50\u00ba45'30\" E", 50.7583333, "North 50 degrees 45 minutes 30 seconds East"),
        ],
    )
    def test_dms_formatting_variants_pass(
        self, tmp_path: Path, direction_text: str, azimuth: float, legal_bearing: str
    ) -> None:
        gt_path = _write_gt(
            tmp_path,
            "variant",
            {
                "expected_legal_description": f"BEGINNING at a point; thence {legal_bearing} 100 ft.",
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": direction_text,
                        "bearing_quadrant": None,
                        "bearing_azimuth_deg_from_north": azimuth,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        test_bearing_appears_in_the_description(gt_path)

    @pytest.mark.parametrize(
        ("direction_text", "azimuth", "legal_bearing"),
        [
            ("N 50°45' E", 50.75, "North 50 degrees 45 minutes 30 seconds East"),
            ("N 50°45'30\" E", 50.7583333, "North 50 degrees 45 minutes East"),
            ("N 50d 45m 30s E", 50.7583333, "South 10 degrees 00 minutes 00 seconds West"),
            ("N 50°45\u201930\u201d E", 50.7583333, "South 10 degrees 00 minutes 00 seconds West"),
            ("N 50°45'30'' E", 50.7583333, "South 10 degrees 00 minutes 00 seconds West"),
            ("N 50\u00ba45'30\" E", 50.7583333, "South 10 degrees 00 minutes 00 seconds West"),
        ],
    )
    def test_nonzero_seconds_or_variant_mismatch_fails(
        self, tmp_path: Path, direction_text: str, azimuth: float, legal_bearing: str
    ) -> None:
        gt_path = _write_gt(
            tmp_path,
            "sec_mismatch",
            {
                "expected_legal_description": f"BEGINNING at a point; thence {legal_bearing} 100 ft.",
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": direction_text,
                        "bearing_quadrant": None,
                        "bearing_azimuth_deg_from_north": azimuth,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        with pytest.raises(AssertionError, match="not found in legal description"):
            test_bearing_appears_in_the_description(gt_path)

    @pytest.mark.parametrize(
        ("direction_text", "legal"),
        [
            (
                "N 50°45'00\" E",
                "BEGINNING at a point; thence North 50 degrees 45 minutes 00 seconds East, 100 ft.",
            ),
            ("due West", "BEGINNING at a point; thence due West 100 ft."),
            ("N 50°45'00\" E", ""),
        ],
    )
    def test_parsed_bearing_without_azimuth_fails(
        self, tmp_path: Path, direction_text: str, legal: str
    ) -> None:
        gt_path = _write_gt(
            tmp_path,
            "missing_azimuth",
            {
                "expected_legal_description": legal,
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": direction_text,
                        "bearing_quadrant": None,
                        "bearing_azimuth_deg_from_north": None,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        with pytest.raises(AssertionError, match="without an azimuth"):
            test_bearing_appears_in_the_description(gt_path)

    @pytest.mark.parametrize(
        "bearing",
        [
            "N 95°00'00\" E",
            "N 90°00'01\" E",
            "N 45°60'00\" E",
            "N 45°75'00\" E",
            "N 45°00'60\" E",
            "N 45°00'75\" E",
        ],
    )
    def test_out_of_range_dms_is_rejected(self, bearing: str) -> None:
        assert _parse_direction(bearing) is None


class TestStoredClosureChecks:
    """Synthetic regression tests for closure_passed, tolerance, perimeter_ft, and area_acres."""

    @pytest.mark.parametrize(
        ("field", "stale"),
        [
            ("misclosure_ft", 1.0),
            ("closure_passed", False),
            ("perimeter_ft", 410.0),
            ("area_sq_ft", 9_999.0),
            ("area_acres", 0.50),
        ],
    )
    def test_stale_measurement_fails_for_the_edited_field(self, tmp_path, field, stale):
        closure = {
            "misclosure_ft": 0.0,
            "area_sq_ft": 10_000.0,
            "area_acres": 0.2296,
            "perimeter_ft": 400.0,
            "closure_passed": True,
        }
        payload = {"expected_calls": _square_calls(), "expected_closure": closure}
        test_stored_closure_matches_the_courses(_write_gt(tmp_path, "valid", payload))
        closure[field] = stale
        with pytest.raises(AssertionError, match=f"{field} mismatch"):
            test_stored_closure_matches_the_courses(_write_gt(tmp_path, "stale", payload))

    def test_custom_misclosure_tolerance_is_respected(self, tmp_path: Path) -> None:
        base_closure = {
            "misclosure_ft": 0.03,
            "misclosure_tolerance_ft": 0.05,
            "area_sq_ft": 10000.0,
            "area_acres": 0.2296,
            "perimeter_ft": 399.97,
            "closure_passed": True,
        }
        gt_ok = _write_gt(
            tmp_path,
            "custom_tol_ok",
            {"expected_calls": _square_calls(99.97), "expected_closure": base_closure},
        )
        test_stored_closure_matches_the_courses(gt_ok)

        gt_bad = _write_gt(
            tmp_path,
            "custom_tol_bad",
            {
                "expected_calls": _square_calls(99.97),
                "expected_closure": {**base_closure, "closure_passed": False},
            },
        )
        with pytest.raises(AssertionError, match="closure_passed mismatch"):
            test_stored_closure_matches_the_courses(gt_bad)

    def test_unpositioned_curve_with_zero_misclosure_fails(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "unpositioned_curve",
            {
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "curving to the right",
                        "bearing_azimuth_deg_from_north": None,
                        "distance_ft": 100.0,
                        "curve_dir": "right",
                        "radius_ft": 500.0,
                        "arc_length_ft": 100.0,
                    }
                ],
                "expected_closure": {
                    "misclosure_ft": 0.0,
                    "closure_passed": True,
                },
            },
        )
        with pytest.raises(AssertionError, match="misclosure is unavailable"):
            test_stored_closure_matches_the_courses(gt_path)

    @pytest.mark.parametrize(
        ("field", "value", "closing_distance_ft", "base_misclosure_ft"),
        [
            ("misclosure_ft", False, 100.0, 0.0),
            ("misclosure_tolerance_ft", True, 99.5, 0.5),
            ("perimeter_ft", False, 100.0, 0.0),
            ("area_sq_ft", False, 100.0, 0.0),
            ("area_acres", False, 100.0, 0.0),
        ],
    )
    def test_boolean_numeric_closure_fields_fail(
        self,
        tmp_path: Path,
        field: str,
        value: bool,
        closing_distance_ft: float,
        base_misclosure_ft: float,
    ) -> None:
        closure: dict[str, object] = {
            "misclosure_ft": base_misclosure_ft,
            "area_sq_ft": 10000.0,
            "area_acres": 0.2296,
            "perimeter_ft": 300.0 + closing_distance_ft,
            "closure_passed": True,
        }
        closure[field] = value
        gt_path = _write_gt(
            tmp_path,
            f"bool_{field}",
            {"expected_calls": _square_calls(closing_distance_ft), "expected_closure": closure},
        )
        with pytest.raises(AssertionError, match="must be numeric"):
            test_stored_closure_matches_the_courses(gt_path)


class TestOverrideFieldChecks:
    """Synthetic regression tests banning printed_/intended_/corrected_ call override keys."""

    @pytest.mark.parametrize(
        "override_key",
        ["printed_distance_ft", "intended_distance_ft", "corrected_bearing"],
    )
    def test_override_prefix_keys_fail(self, tmp_path: Path, override_key: str) -> None:
        gt_path = _write_gt(
            tmp_path,
            f"override_{override_key}",
            {
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "N 0°00'00\" E",
                        "distance_ft": 100.0,
                        override_key: 99.0,
                    }
                ]
            },
        )
        with pytest.raises(AssertionError, match="unexpected override fields"):
            test_ground_truth_records_printed_values_without_overrides(gt_path)


class TestAdditionalGroundTruthGuards:
    """Synthetic regression tests for POB/POC, duplicate words, hyphens, quadrants, and curves."""

    @pytest.mark.parametrize(
        "declaration",
        [None, {"expected": False, "operator": "=="}, {"expected": 0, "operator": ">="}],
    )
    def test_empty_calls_require_an_explicit_exact_count(self, tmp_path, declaration):
        payload = {"expected_calls": [], "critical_assertions": {"num_calls": declaration}}
        with pytest.raises(AssertionError, match="num_calls"):
            test_call_count_assertion_matches_the_courses(_write_gt(tmp_path, "invalid", payload))

    @pytest.mark.parametrize("field", ["expected_pob", "expected_poc"])
    def test_source_point_missing_from_legal_description_fails(
        self, tmp_path: Path, field: str
    ) -> None:
        gt_path = _write_gt(
            tmp_path,
            f"bad_{field}",
            {
                "expected_calls": [],
                "expected_legal_description": "BEGINNING at a point approved Dec 15, 1931.and adopted.",
                field: "a point approved Dec 15, 1931 and adopted",
            },
        )
        with pytest.raises(AssertionError, match=field):
            test_source_phrases_and_monuments_match_the_description(gt_path)

    def test_duplicate_word_in_normalized_text_fails(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "dup_word",
            {
                "expected_legal_description": "BEGINNING at a PK nail found.",
                "expected_normalized_text": "BEGINNING at a pk nail nail found.",
            },
        )
        with pytest.raises(AssertionError, match="duplicate consecutive word"):
            test_text_has_no_duplicate_words_or_line_break_hyphens(gt_path)

    def test_unjoined_line_break_hyphen_fails(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "broken_hyphen",
            {
                "expected_legal_description": "from the inter-\nsection of Main Street",
                "expected_normalized_text": "from the intersection of Main Street",
            },
        )
        with pytest.raises(AssertionError, match="unjoined line-break hyphen"):
            test_text_has_no_duplicate_words_or_line_break_hyphens(gt_path)

    @pytest.mark.parametrize("token", ["Southwest-wardly", "Southwest-erly", "South-easterly"])
    def test_soft_hyphenated_direction_fails(self, tmp_path: Path, token: str) -> None:
        gt_path = _write_gt(
            tmp_path,
            f"split_dir_{token}",
            {
                "expected_legal_description": f"thence (1) {token} 50 feet.",
                "expected_normalized_text": f"thence (1) {token} 50 feet.",
            },
        )
        with pytest.raises(AssertionError, match="soft-hyphenated direction"):
            test_text_has_no_duplicate_words_or_line_break_hyphens(gt_path)

    def test_compound_cardinal_direction_passes(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "compound_cardinal",
            {
                "expected_legal_description": (
                    "along the North-East and South-West corners of Lot 1."
                ),
                "expected_normalized_text": (
                    "along the North-East and South-West corners of Lot 1."
                ),
            },
        )
        test_text_has_no_duplicate_words_or_line_break_hyphens(gt_path)

    def test_truncated_bearing_quadrant_fails(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "trunc_quad",
            {
                "expected_calls": [
                    {
                        "course": 1,
                        "direction_text": "S 71°54'50\" E",
                        "bearing_quadrant": "S 71°54' E",
                        "bearing_azimuth_deg_from_north": 108.08611111111111,
                        "distance_ft": 69.8,
                    }
                ]
            },
        )
        with pytest.raises(AssertionError, match="quadrant does not match azimuth"):
            test_azimuth_range_and_quadrant_agreement(gt_path)

    def test_curve_radius_missing_from_description_fails(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "bad_curve",
            {
                "expected_legal_description": "curving right radius 500.00 feet arc 100.00 feet",
                "expected_calls": [
                    {
                        "course": 1,
                        "curve_dir": "right",
                        "radius_ft": 550.0,
                        "arc_length_ft": 100.0,
                        "distance_ft": 100.0,
                    }
                ],
            },
        )
        with pytest.raises(AssertionError, match="radius_ft"):
            test_course_lengths_match_printed_measurements(gt_path)

    def test_street_name_monument_type_fails(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "street_tree",
            {
                "expected_legal_description": "THENCE TO A POINT IN THE NORTHERLY LINE OF SYCAMORE STREET (50 FEET WIDE)",
                "expected_calls": [
                    {
                        "course": 1,
                        "to": "A POINT IN THE NORTHERLY LINE OF SYCAMORE STREET (50 FEET WIDE)",
                        "monument_type": "tree",
                    }
                ],
            },
        )
        with pytest.raises(AssertionError, match="monument_type='tree'"):
            test_source_phrases_and_monuments_match_the_description(gt_path)

    @pytest.mark.parametrize("bad_closure", [None, {}])
    def test_unstructured_expected_closure_fails(
        self, tmp_path: Path, bad_closure: dict | None
    ) -> None:
        gt_path = _write_gt(tmp_path, "bad_closure", {"expected_closure": bad_closure})
        with pytest.raises(AssertionError, match="expected_closure"):
            test_expected_closure_is_structured_dict(gt_path)

    def test_zero_call_closure_passed_true_fails(self, tmp_path: Path) -> None:
        gt_path = _write_gt(
            tmp_path,
            "zero_call_true",
            {"expected_calls": [], "expected_closure": {"closure_passed": True}},
        )
        with pytest.raises(AssertionError, match="zero-call"):
            test_expected_closure_is_structured_dict(gt_path)
