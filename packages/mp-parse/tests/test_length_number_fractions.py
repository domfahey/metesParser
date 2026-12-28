"""One length-number grammar: fractions are read whole or not at all (PR #60 r36)."""

from __future__ import annotations

import re

import pytest
from mp_parse import extract_distance_alternate
from mp_parse.calls import extract_calls, extract_curve_info, extract_single_call
from mp_parse.course_clauses import extract_along_to_fields
from mp_parse.metadata import extract_distance, read_course_length
from mp_parse.units import LENGTH_NUMBER, parse_number

_BEARING = "N 45° E"

# --- units: parse_number and LENGTH_NUMBER --------------------------------------------


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("100", 100.0),
        ("100.25", 100.25),
        ("1,200.50", 1200.5),
        ("100 1/2", 100.5),
        ("100-1/2", 100.5),
        ("100 - 1/2", 100.5),
        ("1,200 1/4", 1200.25),
        ("3/4", 0.75),
        ("1⁄2", 0.5),
        ("½", 0.5),
        ("¾", 0.75),
        ("⅛", 0.125),
        ("6½", 6.5),
        ("6 ¼", 6.25),
    ],
)
def test_parse_number_reads_every_number_form(text: str, value: float) -> None:
    assert parse_number(text) == pytest.approx(value)


@pytest.mark.parametrize(
    ("text", "expected_error"),
    [
        ("", "not a length number"),
        ("abc", "not a length number"),
        ("1/0", "zero denominator"),
        ("100.5 1/2", "not a length number"),
        ("1/2/3", "not a length number"),
        ("100 1/2 3/4", "not a length number"),
        ("1/", "not a length number"),
    ],
)
def test_parse_number_rejects_fragments(text: str, expected_error: str) -> None:
    with pytest.raises(ValueError, match=expected_error):
        parse_number(text)


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("100 1/2 feet", ["100 1/2"]),
        ("100-1/2 feet", ["100-1/2"]),
        ("3/4 mile", ["3/4"]),
        ("6½ inches", ["6½"]),
        ("1,200 feet", ["1,200"]),
        # A half-read number is no number at all, never a fragment of one.
        ("100.5 1/2 feet", []),
        ("100.5  1/2 feet", []),
        ("1/2/3 feet", []),
        ("100 1/0 feet", []),
        ("100, 1/2 mile", ["100"]),
    ],
)
def test_length_number_never_starts_or_stops_inside_a_fraction(
    text: str, numbers: list[str]
) -> None:
    assert [m.group(0) for m in re.finditer(LENGTH_NUMBER, text)] == numbers


# --- straight-course lengths -----------------------------------------------------------

_COURSE_LENGTHS = [
    ("100 1/2 feet", 100.5),
    ("100-1/2 feet", 100.5),
    ("100 - 1/2 feet", 100.5),
    ("100½ feet", 100.5),
    ("1,200 1/4 feet", 1200.25),
    ("3/4 mile", 3960.0),
    ("½ mile", 2640.0),
    ("2 1/2 chains", 165.0),
    ("10 3/4 rods", 177.375),
    ("10 feet 6-1/2 inches", 10 + 6.5 / 12),
    ("10 feet 6 1/2 inches", 10 + 6.5 / 12),
    ("10 feet 6½ inches", 10 + 6.5 / 12),
    ("10 feet 6.5 inches", 10 + 6.5 / 12),
    ("100 feet 6 inches", 100.5),
    ('100 feet 6"', 100.5),
    ("100 feet 6″", 100.5),
    ('100 feet, 6"', 100.5),
    ('100 feet 6 1/2"', 100 + 6.5 / 12),
    ("100' 6\"", 100.5),
    ("100 1/2'", 100.5),
]


@pytest.mark.parametrize(("length", "feet"), _COURSE_LENGTHS)
def test_course_length_reads_the_whole_number(length: str, feet: float) -> None:
    call = extract_single_call(f"thence {_BEARING} {length} to a point", 1)
    assert call is not None
    assert call.distance_ft == pytest.approx(feet)


@pytest.mark.parametrize(
    ("text", "value", "unit"),
    [
        ("100 1/2 feet", 100.5, "feet"),
        ("3/4 mile", 0.75, "miles"),
        ("2¼ chains", 2.25, "chains"),
    ],
)
def test_extract_distance_reads_fractions(text: str, value: float, unit: str) -> None:
    assert extract_distance(f"{_BEARING} {text} to a point") == (pytest.approx(value), unit)


@pytest.mark.parametrize(
    ("length", "expected_error"),
    [
        ("100.5 1/2 feet", "Missing boundary course distance"),
        ("100 1/2/3 feet", "Missing boundary course distance"),
        ("100 1/0 feet", "Missing boundary course distance"),
        ("1/2/3 mile", "Missing boundary course distance"),
        ("6 inches 10 feet", "course length ambiguous: 6 inches, 10 feet"),
        ("6 1/2 inches 10 feet", "course length ambiguous: 6 1/2 inches, 10 feet"),
        ('100 feet 15"', 'course length ambiguous: 100 feet, 15"'),
        ('100 feet and 6"', 'course length ambiguous: 100 feet, and 6"'),
    ],
)
def test_unreadable_or_ascending_length_fails_closed(length: str, expected_error: str) -> None:
    text = f"thence {_BEARING} {length} to a point"
    reading = read_course_length(f"{_BEARING} {length} to a point")
    assert reading.value == 0.0
    with pytest.raises(ValueError, match=expected_error):
        extract_single_call(text, 1)


def test_ascending_inch_compound_is_ambiguous() -> None:
    reading = read_course_length(f"{_BEARING} 6 inches 10 feet to a point")
    assert reading.ambiguous == ("6 inches", "10 feet")


def test_inch_mark_after_bearing_minutes_stays_seconds() -> None:
    call = extract_single_call("thence N 45° 30' 15\" E 100 feet to a point", 1)
    assert call is not None
    assert call.distance_ft == 100.0
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45 + 30 / 60 + 15 / 3600)


def test_fractional_monument_size_is_not_a_length() -> None:
    for tail in ('100 feet to a 3/4" iron pipe', "100 feet to a 3/4 inch iron pipe"):
        call = extract_single_call(f"thence {_BEARING} {tail}", 1)
        assert call is not None
        assert call.distance_ft == 100.0


def test_fractional_lengths_in_extract_calls() -> None:
    skipped: list = []
    calls, _ = extract_calls(
        "Beginning at a point; thence N 45° E 100 1/2 feet to a pin; "
        "thence S 45° E 3/4 mile to a pin; thence S 45° W 10 feet 6-1/2 inches to a pin.",
        skipped_courses=skipped,
    )
    assert skipped == []
    assert [c.distance_ft for c in calls] == pytest.approx([100.5, 3960.0, 10 + 6.5 / 12])


@pytest.mark.parametrize("break_text", ["\n", " \r\n  ", "\t\n\t"])
@pytest.mark.parametrize(("start", "end"), [("100-", "1/2"), ("100.", "50"), ("100 1/", "2")])
def test_wrapped_numeric_lengths_keep_their_value(start: str, break_text: str, end: str) -> None:
    [call], _ = extract_calls(f"THENCE {_BEARING} {start}{break_text}{end} feet to a pin.")
    assert call.distance_ft == pytest.approx(100.5)


@pytest.mark.parametrize("line_break", ["\n\n", "\r", "\r\n\r\n"])
def test_unambiguous_decimal_wrap_after_bearing_is_reassembled(line_break: str) -> None:
    [call], _ = extract_calls(f"THENCE {_BEARING} 100.{line_break}50 feet to a pin.")
    assert call.distance_ft == pytest.approx(100.5)


@pytest.mark.parametrize(
    "bearing",
    [
        "N 45-30-00 E",
        "N 45d30m E",
        "North 45 degrees East",
        "North 45 degrees, 00 minutes, 00 seconds East",
        "North 45 degrees, 00 minutes and 00 seconds East",
    ],
)
def test_decimal_wrap_uses_the_existing_bearing_forms(bearing: str) -> None:
    [call], _ = extract_calls(f"THENCE {bearing} 100.\n50 feet to a pin.")
    assert call.distance_ft == pytest.approx(100.5)


@pytest.mark.parametrize(
    "lead", ["for ", "a distance of about ", "for a total of ", "along said line "]
)
def test_decimal_wrap_after_course_wording_keeps_the_whole_length(lead: str) -> None:
    [call], _ = extract_calls(f"THENCE {_BEARING} {lead}100.\n50 feet to a pin.")
    assert call.distance_ft == pytest.approx(100.50)


@pytest.mark.parametrize(
    "length",
    [
        "along the line of Smith 100.\n50",
        "along Old Road 100.\n50",
        "for -100.\n50",
        "for 1.2.100.\n50",
        "for 1e3.\n50",
        "for 100.\n50.25",
        "for 100.\n+50",
        "for 100.\n.50",
        "for 100.\n50 1/2",
    ],
)
def test_unresolved_decimal_wrap_cannot_be_read_as_its_suffix(length: str) -> None:
    with pytest.raises(ValueError, match="[Ww]rapped|[Aa]mbiguous|[Mm]issing"):
        extract_calls(f"THENCE {_BEARING} {length} feet to a pin.")


def test_decimal_wrap_keeps_value_in_single_call_entry_point() -> None:
    call = extract_single_call(f"THENCE {_BEARING} for 100.\n50 feet to a pin.", 1)
    assert call is not None
    assert call.distance_ft == pytest.approx(100.50)


def test_decimal_wrap_before_parenthetical_measurement_note() -> None:
    [call], _ = extract_calls(f"THENCE {_BEARING} for 100.\n50 (measured) feet to a pin.")
    assert call.distance_ft == pytest.approx(100.50)


@pytest.mark.parametrize(
    ("wording", "expected"), [("for 100.\n50 feet", 100.50), ("along Smith 100.\n50 feet", 0.0)]
)
def test_distance_readers_reassemble_only_clear_decimal_wraps(
    wording: str, expected: float
) -> None:
    source = f"THENCE {_BEARING} {wording}"
    assert extract_distance(source) == (expected, "feet")
    assert extract_distance_alternate(source) == expected
    assert read_course_length(source).value == expected


def test_decimal_wrap_preserves_course_clause_offsets() -> None:
    source = f"THENCE {_BEARING} to a pin a distance of 100.\n50 feet along Oak Road"
    assert extract_along_to_fields(source) == ("Oak Road", "a pin")


def test_curve_radius_reader_never_uses_part_of_a_wrapped_decimal() -> None:
    source = (
        f"THENCE {_BEARING} along a curve to the right, radius of {{}} feet, delta of 90 degrees"
    )
    assert extract_curve_info(source.format("100.\n50"))["radius_ft"] == pytest.approx(100.50)
    ambiguous = extract_curve_info(source.format("100.\n50.25"))
    assert "radius_ft" not in ambiguous
    assert "malformed_element_error" in ambiguous


def test_decimal_wrap_in_compound_feet_and_inches() -> None:
    [call], _ = extract_calls(f"THENCE {_BEARING} 100 feet 6.\n5 inches to a pin.")
    assert call.distance_ft == pytest.approx(100 + 6.5 / 12)


@pytest.mark.parametrize(
    "identifier",
    [
        "Station 100",
        "Sta. 10+00",
        "point 100",
        "Road A100",
        "the road numbered 100",
        "Lot 100",
        "Lot 3.01",
        "Route 100",
    ],
)
def test_reference_numbers_stay_in_adjoiner_at_a_line_break(identifier: str) -> None:
    [call], _ = extract_calls(f"THENCE {_BEARING} along {identifier}.\n50 feet to a pin.")
    assert call.distance_ft == 50.0
    assert call.along == identifier


@pytest.mark.parametrize("token", ["A100-\n1/2", "A100/\n2", "E100-\n1/2"])
def test_wrapped_fraction_does_not_turn_an_identifier_into_a_distance(token: str) -> None:
    with pytest.raises(ValueError, match="Missing boundary course distance"):
        extract_calls(f"THENCE {_BEARING} along the line of sign {token} feet to a pin.")


@pytest.mark.parametrize(
    ("course", "distance"),
    [
        ("N45°E100-\n1/2FT", 100.5),
        ("N45D E100.\r\n50FT", 100.5),
        ("N45°E100/\n2 feet", 50.0),
    ],
)
def test_wrapped_length_can_follow_a_compact_bearing(course: str, distance: float) -> None:
    [call], _ = extract_calls(f"THENCE {course} to a pin.")
    assert call.bearing_azimuth_deg_from_north == 45.0
    assert call.distance_ft == pytest.approx(distance)


@pytest.mark.parametrize("gap", ["", " "])
def test_degree_sign_decimal_bearing_allows_attached_distance(gap: str) -> None:
    [whole], _ = extract_calls(f"THENCE N 45.0000° E{gap}100FT to a pin.")
    assert whole.bearing_azimuth_deg_from_north == 45.0
    assert whole.distance_ft == 100.0
    # The distance is still read when the bearing is ambiguous.
    [ambiguous], _ = extract_calls(f"THENCE N 45.3000° E{gap}100FT to a pin.")
    assert ambiguous.bearing_azimuth_deg_from_north is None
    assert ambiguous.distance_ft == 100.0


def test_identifier_and_malformed_length_guards_remain_for_attached_distances() -> None:
    with pytest.raises(ValueError, match="Missing boundary course distance"):
        extract_calls("THENCE N 45.3000° E100.5 1/2FT to a pin.")

    with pytest.raises(ValueError, match="Missing boundary course distance"):
        extract_calls("THENCE N 45° E along sign A100FT to a pin.")


@pytest.mark.parametrize("distance", ["36.50", "36.\n50"])
def test_attached_distance_after_an_explicit_length_lead_is_not_an_identifier(
    distance: str,
) -> None:
    [call], _ = extract_calls(
        "THENCE Southwestwardly and forming an interior angle of 90 degrees 23 minutes "
        "20 seconds with the last course and along the division line of Lot herein described "
        f"and Lot 38 a distance of{distance} feet to a point"
    )
    assert call.distance_ft == 36.50


@pytest.mark.parametrize(
    "token",
    [
        "-100",
        "-\n100",
        "- \r\n 100",
        "−\n100",
        "100-\n50",
        "100-50",
        "100 - 50",
        "100–\n1/2",
        "having measured -\n100",
        "having measured –\n100",
    ],
)
def test_signed_or_unreadable_wrapped_lengths_fail_closed(token: str) -> None:
    with pytest.raises(ValueError, match="Missing boundary course distance"):
        extract_calls(f"THENCE {_BEARING} {token} feet to a pin.")


def test_fractional_tie_length_is_not_the_course_length() -> None:
    call = extract_single_call(
        f"thence {_BEARING} 100 1/2 feet to a pin, said pin being 2 1/2 feet from a wall", 1
    )
    assert call is not None
    assert call.distance_ft == 100.5


# --- curve elements --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "curving to the right with a radius of 50 1/2 feet and a delta of 10°",
            {"radius_ft": 50.5, "delta_deg": 10.0},
        ),
        (
            "curving to the right with a radius of 50-1/2 feet, an arc length of 20 1/4 feet",
            {"radius_ft": 50.5, "arc_length_ft": 20.25},
        ),
        (
            "curving to the right, radius 50½ feet, arc length 20¼ feet",
            {"radius_ft": 50.5, "arc_length_ft": 20.25},
        ),
        (
            "curving to the left with a radius of 3/4 mile, chord bears N 10° E 19 3/4 feet",
            {"radius_ft": 3960.0, "chord_length_ft": 19.75},
        ),
        (
            "curving to the left with a radius of 50 1/2 feet, a chord length of 19 3/4 feet",
            {"radius_ft": 50.5, "chord_length_ft": 19.75},
        ),
    ],
)
def test_curve_elements_read_fractions(text: str, expected: dict[str, float]) -> None:
    info = extract_curve_info(text)
    for key, value in expected.items():
        assert info.get(key) == pytest.approx(value), key


def test_curve_radius_fragment_is_not_read() -> None:
    info = extract_curve_info("curving to the right with a radius of 50.5 1/2 feet")
    assert info.get("radius_ft") is None


@pytest.mark.parametrize(
    ("prefix", "is_course"),
    [
        ("North 1/2 of Section 5 ", False),
        ("NE 1/4 of the NW 1/4 ", False),
        ("Northerly 1/2 mile ", True),
        ("North 100 feet ", True),
    ],
)
def test_aliquot_fraction_is_not_an_initial_course(prefix: str, is_course: bool) -> None:
    from mp_parse.calls import _is_initial_course_prefix

    assert _is_initial_course_prefix(prefix) is is_course


@pytest.mark.parametrize("gap", [" ", "   ", "\t   ", " " * 80])
@pytest.mark.parametrize("fraction", ["1/2", "1⁄2", "½"])
def test_decimal_followed_by_fraction_never_yields_fragment(gap, fraction):
    for unit in (" feet", "′"):
        assert read_course_length(f"10.5{gap}{fraction}{unit}").value == 0
        assert read_course_length(f"10{gap}{fraction}{unit}").value == 10.5


@pytest.mark.parametrize(
    "number", ["9" * 400, "9" * 400 + "/2", "9" * 400 + "½", "9" * 400 + ",50"]
)
def test_overflowing_lengths_are_invalid_numbers(number):
    with pytest.raises(ValueError):
        parse_number(number)


def test_overflowing_fraction_retains_course_numbers_in_recovery():
    text = f"Thence N 45° E {'9' * 400}/2 feet; thence due south 10 feet."
    with pytest.raises(ValueError, match="Malformed course 1"):
        extract_calls(text)
    skipped = []
    calls, _ = extract_calls(text, strict=False, skipped_courses=skipped)
    assert [record.course for record in skipped] == [1]
    assert [(call.course, call.distance_ft) for call in calls] == [(2, 10)]
