"""A length stated only in words ("one hundred feet") is read, and never replaced by another."""

import pytest
from mp_parse import extract_calls, extract_single_call, normalize_legal_description
from mp_verify import verify_closure

SQUARE = (
    "BEGINNING at a pin; thence N 0°00'00\" E 100 feet to a pin; thence N 90°00'00\" E 50 feet"
    " to a pin; thence S 0°00'00\" E {} to a pin; thence N 90°00'00\" W 50 feet"
    " to the point of beginning."
)


@pytest.mark.parametrize("rest", ["", ", along a wall 30 feet long,", " along a road 50 feet wide"])
@pytest.mark.parametrize(
    "length",
    [
        "one hundred feet",
        "a distance of One Hundred Feet, more or less,",
        "one\nhundred feet",
        "a hundred feet",
    ],
)
def test_parcel_with_a_worded_length_verifies(length: str, rest: str) -> None:
    skipped = []
    calls, _ = extract_calls(SQUARE.format(length + rest), strict=False, skipped_courses=skipped)
    if "long" in rest:
        # The wall's own length is a second length: never read in place of the course's.
        assert 30.0 not in [c.distance_ft for c in calls]
        return
    assert skipped == []
    assert [c.distance_ft for c in calls] == [100.0, 50.0, 100.0, 50.0]
    assert verify_closure(calls, skipped_courses=skipped).is_fully_verified()


@pytest.mark.parametrize(
    ("length", "feet"),
    [
        ("twenty-five feet", 25.0),
        ("two hundred eight and fifty hundredths feet", 208.5),
        ("one hundred and thirty feet", 130.0),
        ("one hundred and 50/100 feet", 100.5),
        ("ten and one-half feet", 10.5),
        ("ten rods", 165.0),
        ("one foot", 1.0),
        ("one-half mile", 2640.0),
        ("twenty feet eight inches", 20 + 8 / 12),
        ("twenty feet eight and five eighths inches", 20 + 8.625 / 12),
        ("twenty feet and 8 inches", 20 + 8 / 12),
        ("ten rods and five links", 165 + 3.3),
        ("twenty (20) feet eight inches", 20 + 8 / 12),
        ("twenty (20) feet and eight and one half inches", 20 + 8.5 / 12),
    ],
)
def test_worded_values(length: str, feet: float) -> None:
    call = extract_single_call(f"N 45° E {length} to a stone", 1)
    assert call is not None
    assert call.distance_ft == pytest.approx(feet)


@pytest.mark.parametrize("rest", ["", ", along a wall 30 feet,"])
@pytest.mark.parametrize(
    "length",
    [
        "one hunderd fifty feet",
        "one [illegible] fifty feet",
        "one ten feet",
        "twenty one hundredths feet",
        "(100) and fifty hundredths feet",
        "100 and fifty hundredths feet",
        "one hundred feet and twenty-five hundredths of a foot",
        "along Route Nine one hundred feet",
        "along Route Twenty five hundred feet",
        "along Lot Twenty one hundred feet",
    ],
)
def test_words_that_are_not_one_number_stop_the_course(length: str, rest: str) -> None:
    with pytest.raises(ValueError):
        extract_single_call(f"N 45° E {length}{rest} to a stone", 1)


@pytest.mark.parametrize(
    "along",
    [
        "Three Mile Creek",
        "Five Mile Road",
        "a fifty foot road",
        "a ten foot wide alley",
        "an alley twenty feet wide",
        "a fifty foot right of way",
    ],
)
def test_names_and_widths_are_not_the_length(along: str) -> None:
    call = extract_single_call(f"N 45° E along {along} 100 feet to a stone", 1)
    assert call is not None
    assert call.distance_ft == 100.0
    assert call.along == along


def test_a_tie_in_words_is_not_the_length() -> None:
    call = extract_single_call("N 45° E 100 feet to a pin ten feet from an oak", 1)
    assert call is not None
    assert call.distance_ft == 100.0
    assert call.to == "a pin ten feet from an oak"


def test_a_course_number_before_the_words_is_not_part_of_them() -> None:
    for length in ("one hundred (100) feet", "one hundred feet"):
        call = extract_single_call(f"(1) {length} Northerly to a stone", 1)
        assert call is not None
        assert call.distance_ft == 100.0


@pytest.mark.parametrize(
    "text",
    [
        "twenty (20) feet eight inches",
        "twenty (20) feet eight nine inches",
        "one hundred feet (150 feet)",
        "one hundred (100) feet and fifty hundredths of a foot",
        "one hundred and fifty feet one (1) inch",
        "one hunderd fifty feet",
    ],
)
def test_normalizing_twice_changes_nothing_more(text: str) -> None:
    once = normalize_legal_description(f"N 45° E {text} to a stone")
    assert normalize_legal_description(once) == once


@pytest.mark.parametrize("text", ["two acres", "forty-nine degrees", "the two following courses"])
def test_other_words_are_left_alone(text: str) -> None:
    assert normalize_legal_description(text) == text
