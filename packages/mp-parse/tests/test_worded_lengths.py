"""A length written in words and figures ("one hundred (100) feet") is read when they agree."""

import time

import pytest
from mp_parse import extract_calls, extract_single_call, normalize_legal_description
from mp_verify import verify_closure

SQUARE = (
    "BEGINNING at a pin; thence N 0°00'00\" E 100 feet to a pin; thence N 90°00'00\" E 50 feet"
    " to a pin; thence S 0°00'00\" E {} to a pin; thence N 90°00'00\" W 50 feet"
    " to the point of beginning."
)


def _read(length: str):
    skipped = []
    calls, _ = extract_calls(SQUARE.format(length), strict=False, skipped_courses=skipped)
    return calls, skipped


@pytest.mark.parametrize(
    "length",
    [
        "one hundred (100) feet",
        "One Hundred (100)feet",
        "ONE HUNDRED (100.00) FEET",
        "a distance of one hundred (100) feet, more or less,",
        "one hundred (100') feet",
        "one hundred (100 feet)",
        "one hundred (100 ft.)",
        "one hundred feet (100 feet)",
        "one hundred feet (100')",
        "one hundred feet (100)",
        "one hundred\n(100) feet",
        "one\nhundred (100) feet",
        "one hundred and no hundredths (100.00) feet",
    ],
)
def test_agreeing_words_and_figures_are_read(length: str) -> None:
    calls, skipped = _read(length)
    assert skipped == []
    assert [c.distance_ft for c in calls] == [100.0, 50.0, 100.0, 50.0]
    assert verify_closure(calls, skipped_courses=skipped).is_fully_verified()


@pytest.mark.parametrize(
    ("length", "feet"),
    [
        ("twenty-five (25) feet", 25.0),
        ("twenty five (25) feet", 25.0),
        ("Four hundred Eighteen (418) feet", 418.0),
        ("Two hundred Eight and Fifty hundredths (208.50) feet", 208.5),
        ("Five hundred and Fifty hundredths (500.50) feet", 500.5),
        ("THREE HUNDRED AND THREE ONE-HUNDREDTHS (300.03) FEET", 300.03),
        ("FIFTY THREE AND SIXTY-THREE ONE-HUNDREDTHS (53.63) FEET", 53.63),
        ("ONE HUNDRED SIXTEEN AND TWENTY-TWO ONE-HUNDREDTHS FEET (116.22')", 116.22),
        ("one hundred and thirty (130) feet", 130.0),
        ("one thousand, two hundred fifty (1,250) feet", 1250.0),
        ("eighteen hundred (1800) feet", 1800.0),
        ("a hundred (100) feet", 100.0),
        ("ten and one-half (10 1/2) feet", 10.5),
        ("ten and five-tenths (10.5) feet", 10.5),
        ("one hundred and 50/100 (100.50) feet", 100.5),
        ("ten (10) rods", 165.0),
        ("twenty (20) feet eight (8) inches", 20 + 8 / 12),
    ],
)
def test_worded_values(length: str, feet: float) -> None:
    call = extract_single_call(f"N 45° E {length} to a stone", 1)
    assert call is not None
    assert call.distance_ft == pytest.approx(feet)


@pytest.mark.parametrize(
    "length",
    [
        "one hundred (150) feet",
        "one hundred (10) feet",
        "one hundred fifty (50) feet",
        "one hundred feet (150 feet)",
        "one hundred feet (100 rods)",
        "one hunderd fifty (50) feet",
        "one hunderd (100) feet",
        "one [illegible] fifty (50) feet",
        "one ten (10) feet",
        "twenty one hundred fifty one (51) feet",
        "twenty (20) feet eight nine inches",
        "one hundred (100) feet and fifty hundredths of a foot",
        "twenty (20) feet and one hunderd eight inches",
    ],
)
@pytest.mark.parametrize("rest", ["", " along a wall 30 feet", " along a road 50 feet wide"])
def test_disagreeing_or_unread_words_stop_the_course(length: str, rest: str) -> None:
    with pytest.raises(ValueError):
        extract_single_call(f"N 45° E {length}{rest} to a stone", 1)
    calls, skipped = _read(length + rest)
    assert len(skipped) == 1
    assert [c.distance_ft for c in calls] == [100.0, 50.0, 50.0]


def test_disagreement_names_the_wording() -> None:
    with pytest.raises(ValueError, match=r"one hundred \(150\) feet"):
        extract_single_call("N 45° E one hundred (150) feet to a stone", 1)


def test_width_and_tie_in_words_are_not_the_course_length() -> None:
    call = extract_single_call(
        "N 45° E along a road fifty (50) feet wide one hundred (100) feet to a pin "
        "distant ten (10) feet from an oak",
        1,
    )
    assert call is not None
    assert call.distance_ft == 100.0


def test_verbatim_wording_is_kept() -> None:
    call = extract_single_call(
        "N 45° E 100 feet along a road fifty (50) feet wide to a pin ten (10) feet from an oak", 1
    )
    assert call is not None
    assert "fifty (50) feet wide" in (call.along or "")
    assert "ten (10) feet from an oak" in (call.to or "")


@pytest.mark.parametrize("length", ["one hundred (100) feet", "one hundred (150) feet"])
def test_worded_course_after_the_closing_course_is_not_dropped(length: str) -> None:
    text = SQUARE.format("100 feet") + f" Thence N 45° E {length} to a stone."
    skipped = []
    calls, _ = extract_calls(text, strict=False, skipped_courses=skipped)
    assert len(calls) + len(skipped) == 5
    assert not verify_closure(calls, skipped_courses=skipped).is_fully_verified()


def test_curve_elements_in_words_are_read() -> None:
    call = extract_single_call(
        "ALONG A CURVE TO THE RIGHT WITH A RADIUS OF THREE HUNDRED AND THREE ONE-HUNDREDTHS "
        "(300.03) FEET AN ARC DISTANCE OF FIFTY THREE AND SIXTY-THREE ONE-HUNDREDTHS (53.63) "
        "FEET TO A POINT",
        1,
    )
    assert call is not None
    assert (call.curve_dir, call.radius_ft, call.arc_length_ft) == ("right", 300.03, 53.63)


@pytest.mark.parametrize(
    "text",
    ["Lot ten (10) in Block two (2)", "two (2) acres", "the two (2) following courses", "(1) feet"],
)
def test_other_numbers_are_left_alone(text: str) -> None:
    assert normalize_legal_description(text) == text


def test_long_runs_are_read_quickly() -> None:
    start = time.perf_counter()
    normalize_legal_description("one hundred and " * 2500 + "(100) feet")
    assert time.perf_counter() - start < 5


@pytest.mark.parametrize(
    "length",
    [
        "one hundred (100) and 50/100 feet",
        "100 and 50/100 feet",
        "100 & 50/100 feet",
    ],
)
def test_a_fraction_is_never_read_without_its_whole_number(length: str) -> None:
    with pytest.raises(ValueError, match="50/100 feet"):
        extract_single_call(f"N 45° E {length} to a stone", 1)
    _, skipped = _read(length)
    assert len(skipped) == 1


def test_fraction_after_another_word_is_still_read() -> None:
    call = extract_single_call("N 45° E along the creek and 1/2 mile to a stone", 1)
    assert call is not None
    assert call.distance_ft == 2640.0
