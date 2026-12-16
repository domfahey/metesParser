"""Regression tests for audited parser defects across package and monolith APIs."""

from __future__ import annotations

import math

import pytest
from mp_parse.metadata import extract_along_to_fields as package_extract_along_to_fields

from metesparser.call_extractor import CallExtractor as MonolithCallExtractor
from metesparser.text_parser import TextParser as MonolithTextParser
from tests.fixtures.package_parser import extract_calls as package_extract_calls

NUMBERED_CALLS = (
    "1. N 45° E 100 feet to an iron pin;\n"
    "2. S 45° E 100 feet to a stone;\n"
    "3. S 45° W 100 feet to an iron pipe;\n"
    "4. N 45° W 100 feet to the point of beginning."
)


@pytest.mark.parametrize(
    "marker", ["1.", "1)", "(1)"], ids=["period", "bare-paren", "parenthesized"]
)
@pytest.mark.parametrize(
    "extract_calls",
    [package_extract_calls, MonolithCallExtractor.extract_calls],
    ids=["package", "monolith"],
)
def test_numbered_multiline_calls_are_preserved(marker, extract_calls) -> None:
    text = NUMBERED_CALLS.replace("1.", marker, 1).replace("2.", marker.replace("1", "2"), 1)
    calls = extract_calls(text)
    assert [(c.course, c.bearing_azimuth_deg_from_north, c.distance_ft, c.to) for c in calls] == [
        (1, 45, 100, "an iron pin"),
        (2, 135, 100, "a stone"),
        (3, 225, 100, "an iron pipe"),
        (4, 315, 100, "the point of beginning"),
    ]


@pytest.mark.parametrize(
    "extract_calls",
    [package_extract_calls, MonolithCallExtractor.extract_calls],
    ids=["package", "monolith"],
)
def test_wrapped_numbered_call_keeps_its_continuation(extract_calls) -> None:
    text = (
        "1. N 45° E 100 feet along the north\n"
        "boundary to an iron pin;\n"
        "2. S 45° W 100 feet to a stone"
    )
    calls = extract_calls(text)
    assert len(calls) == 2
    assert calls[0].along == "the north\nboundary"
    assert calls[0].to == "an iron pin"


@pytest.mark.parametrize(
    "extract_calls",
    [package_extract_calls, MonolithCallExtractor.extract_calls],
    ids=["package", "monolith"],
)
@pytest.mark.parametrize("decimals", ["00", "0000"])
def test_whole_degree_decimals_still_read(extract_calls, decimals: str) -> None:
    call = extract_calls(f"THENCE N 46.{decimals}° E 100 feet to an iron pin")[0]
    assert math.isclose(call.bearing_azimuth_deg_from_north, 46.0, abs_tol=1e-8)


@pytest.mark.parametrize(
    "extract_calls",
    [package_extract_calls, MonolithCallExtractor.extract_calls],
    ids=["package", "monolith"],
)
@pytest.mark.parametrize("value", ["46.16", "46.1631", "12.3045", "46.16315", "12.5960"])
def test_degree_sign_decimals_fail_closed_instead_of_reading_packed_dms(
    extract_calls, value: str
) -> None:
    # 46.1631° is 46°16'31" packed but 46.1631° decimal; neither reading is assumed.
    call = extract_calls(f"THENCE N {value}° E 100 feet to an iron pin")[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert "incomplete bearing - ambiguous decimal degrees" in (call.notes or "")


@pytest.mark.parametrize(
    "extract_calls,extract_along_to_fields",
    [
        (package_extract_calls, package_extract_along_to_fields),
        (MonolithCallExtractor.extract_calls, MonolithTextParser.extract_along_to_fields),
    ],
    ids=["package", "monolith"],
)
@pytest.mark.parametrize(
    "delimiter",
    [";", ". The next corner", ""],
    ids=["semicolon", "sentence period", "end"],
)
@pytest.mark.parametrize(
    "monument_text",
    ["a 1.5 inch iron pipe", "a 1.5 in. iron pipe"],
    ids=["decimal", "inch abbreviation"],
)
def test_decimal_monument_size_is_not_a_sentence_boundary(
    extract_calls, extract_along_to_fields, delimiter: str, monument_text: str
) -> None:
    text = f"THENCE N 45° E 100 feet along the boundary to {monument_text}{delimiter}"
    call = extract_calls(text)[0]
    assert call.to == monument_text
    assert call.monument_type == "iron_pipe"
    along, to = extract_along_to_fields(text)
    assert along == "the boundary"
    assert to == call.to


@pytest.mark.parametrize(
    "extract_calls,extract_along_to_fields",
    [
        (package_extract_calls, package_extract_along_to_fields),
        (MonolithCallExtractor.extract_calls, MonolithTextParser.extract_along_to_fields),
    ],
    ids=["package", "monolith"],
)
def test_endpoint_preserves_route_initials(extract_calls, extract_along_to_fields) -> None:
    text = "THENCE N 45° E 100 feet to the corner of U.S. Route 1. The next call follows."
    call = extract_calls(text)[0]
    assert call.to == "the corner of U.S. Route 1"
    assert extract_along_to_fields(text)[1] == call.to
