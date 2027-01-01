"""A number with a digit marked unreadable is never read as the digits beside the mark."""

import time

import pytest
from mp_parse import extract_area_statement, extract_calls
from mp_parse.unreadable_digits import unreadable_measure
from mp_verify import verify_closure

UNREADABLE = "unreadable digit"


def _rectangle(length: str) -> str:
    return (
        f"BEGINNING at a point; THENCE N 00°00'00\" E {length} to a pin; "
        "THENCE N 90°00'00\" E 100.00 feet to a pin; THENCE S 00°00'00\" E 6.00 feet to a pin; "
        "THENCE N 90°00'00\" W 100.00 feet to the point of beginning."
    )


def _read(text: str):
    skipped = []
    calls, _ = extract_calls(text, strict=False, skipped_courses=skipped)
    return calls, skipped


@pytest.mark.parametrize(
    "length",
    [
        "4[?]6.00 feet",
        "1?6.00 feet",
        "4??6.00 feet",
        "4_6.00 feet",
        "4__6.00 feet",
        "4*6.00 feet",
        "4#6.00 feet",
        "4~6.00 feet",
        "4|6.00 feet",
        "4[illegible]6.00 feet",
        "4[ ]6.00 feet",
        "4[.]6.00 feet",
        "4(?)6.00 feet",
        "1[7]6.00 feet",
        "4□6.00 feet",
        "4\ufffd6.00 feet",
        "4…6.00 feet",
        "1,[?]46.00 feet",
        "[?]6.00 feet",
        "?6.00 feet",
        "____6.00 feet",
        "□6.00 feet",
        "4[?] 6.00 feet",
        "4 [?]6.00 feet",
        "4[?]6.00'",
        "4[?]6.00' ",
        "a distance of 4[?]6.00 feet",
        "(4[?]6.00) feet",
        "6.0[?] feet",
        "6[?].00 feet",
        "6.00 feet 4[?]6 inches",
    ],
)
def test_length_with_an_unreadable_digit_is_recorded(length: str) -> None:
    text = _rectangle(length)
    calls, skipped = _read(text)
    assert len(calls) == 3
    assert [UNREADABLE in s.error for s in skipped] == [True]
    assert not verify_closure(calls, skipped_courses=skipped).is_fully_verified()
    with pytest.raises(ValueError, match=UNREADABLE):
        extract_calls(text)


def test_the_record_shows_the_whole_number() -> None:
    _, skipped = _read(_rectangle("138.1[?] feet"))
    assert skipped[0].error == "unreadable digit in '138.1[?] feet'"


def test_another_length_in_the_course_is_not_read_instead() -> None:
    calls, skipped = _read(_rectangle("4[?].00 feet along a wall, 6.00 feet"))
    assert len(calls) == 3
    assert UNREADABLE in skipped[0].error


@pytest.mark.parametrize(
    "length",
    [
        "6.00 feet",
        "**6.00 feet**",
        "**6.00** feet",
        "~6.00 feet",
        "along Lot #4, 6.00 feet",
        "along Lot 4[?], 6.00 feet",
        "along lands of Jones [?] 6.00 feet",
        "along [illegible] Street 6.00 feet",
        "6.00 feet (4[?]6.00 feet per deed)",
        "6.00 feet [sic]",
    ],
)
def test_other_marks_do_not_block_a_readable_length(length: str) -> None:
    expected, _ = _read(_rectangle(length.replace("**6.00** feet", "**6.00 feet**")))
    calls, skipped = _read(_rectangle(length))
    assert not any(UNREADABLE in s.error for s in skipped)
    if length != "**6.00** feet":
        assert [c.distance_ft for c in calls] == [6.0, 100.0, 6.0, 100.0]
        assert len(expected) == 4


@pytest.mark.parametrize(
    "bearing", ["N 4[?]0°00'00\" E", "N 00°4?0'00\" E", "N 00°00'4[?]0\" E", "N 0[?]°00'00\" E"]
)
def test_unreadable_bearing_keeps_its_course_without_an_azimuth(bearing: str) -> None:
    calls, skipped = _read(_rectangle("6.00 feet").replace("N 00°00'00\" E", bearing))
    assert not skipped
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert calls[0].distance_ft == 6.0


CURVE = (
    "along a curve to the right having a radius of {r} feet, a central angle of {d}°00'00\", "
    "an arc length of {a} feet, a chord bearing N 45°00'00\" E a chord distance of {c} feet"
)
GOOD = {"r": "50.00", "d": "30", "a": "26.18", "c": "25.88"}


@pytest.mark.parametrize("element", list(GOOD))
@pytest.mark.parametrize("mark", ["[?]", "?", "_", "*"])
def test_curve_element_with_an_unreadable_digit_is_recorded(element: str, mark: str) -> None:
    good = f"BEGINNING at a pin; THENCE {CURVE.format(**GOOD)} to a pin."
    calls, skipped = _read(good)
    assert (len(calls), skipped) == (1, [])
    bad = {**GOOD, element: f"4{mark}{GOOD[element]}"}
    calls, skipped = _read(f"BEGINNING at a pin; THENCE {CURVE.format(**bad)} to a pin.")
    assert not calls
    assert UNREADABLE in skipped[0].error


def test_radius_without_a_unit_is_recorded() -> None:
    _, skipped = _read(
        "BEGINNING at a pin; THENCE along a curve to the left, radius 4[?]50.00, "
        "an arc length of 26.18 feet to a pin."
    )
    assert UNREADABLE in skipped[0].error


@pytest.mark.parametrize("tail", ["4[?]6.00 feet", "6.0[?] feet"])
def test_course_after_the_closing_one_is_recorded(tail: str) -> None:
    for lead in ("THENCE N 45°00'00\" E", "Containing 1 acre. N 45°00'00\" E"):
        _, skipped = _read(f"{_rectangle('6.00 feet')} {lead} {tail} to a stone.")
        assert len(skipped) == 1


@pytest.mark.parametrize(
    "area",
    [
        "4[?]2.50 acres",
        "4?500 square feet",
        "4_2.50 acres",
        "[?]2.50 acres",
        "2[?] acres",
        "2 acres and 4[?]0 perches",
    ],
)
def test_area_with_an_unreadable_digit_is_not_reported(area: str) -> None:
    assert extract_area_statement(f"Containing {area}, more or less.") is None


def test_readable_area_is_still_reported() -> None:
    area = extract_area_statement("Lot 4[?]2, containing 500 square feet.")
    assert area is not None
    assert area["value_sq_ft"] == 500


def test_long_runs_of_marks_stay_fast() -> None:
    runs = (
        "1?" * 20000,
        "_" * 40000,
        "4[" * 20000,
        "1" * 40000 + "?",
        "1 ? " * 10000,
        "[?]" * 9999,
    )
    start = time.perf_counter()
    for text in runs:
        unreadable_measure(text)
    extract_area_statement("Containing 4?6 acres; " * 5000)
    assert time.perf_counter() - start < 5
