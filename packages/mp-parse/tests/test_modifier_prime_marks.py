"""Modifier-letter primes read exactly as the ASCII minute and second marks."""

import pytest
from mp_parse import extract_calls
from mp_parse.normalizer import VERBATIM_BEARING, normalize_dms_symbols


def test_modifier_primes_normalize_to_ascii_marks():
    assert normalize_dms_symbols("N 45°30ʹ15ʺ E 100ʹ") == "N 45°30'15\" E 100'"
    assert VERBATIM_BEARING.fullmatch("N 45°30ʹ15ʺ E")


@pytest.mark.parametrize(
    "course",
    [
        "N 45°30ʹ E 100 feet",
        "N 45°30ʹ15ʺ E 100 feet",
        "N 45°30ʹ15ʹʹ E 100 feet",
        "N 45-30ʹ-15ʺ E 100 feet",
        "North 45 degrees 30ʹ East 100 feet",
        "N 45°30ʺ E 100 feet",
        "N 45°99ʹ E 100 feet",
        "N 45°30ʹ E 100ʹ 6ʺ to a pin",
        "S 289.81ʹ to a pin",
    ],
)
def test_a_course_with_modifier_primes_reads_as_its_ascii_form(course):
    ascii_course = course.replace("ʹ", "'").replace("ʺ", '"')
    (call,), _ = extract_calls(f"THENCE {course}")
    (expected,), _ = extract_calls(f"THENCE {ascii_course}")
    assert call == expected


def test_a_hyphenated_bearing_with_modifier_primes_is_not_read_as_due_north():
    (call,), _ = extract_calls("THENCE N 45-30ʹ-15ʺ E 100 feet")
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45.5 + 15 / 3600)
