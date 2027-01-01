"""A THENCE course with a length but no direction is never dropped outside the description."""

import pytest
from mp_parse import extract_calls
from mp_verify import verify_closure

SQUARE = (
    "BEGINNING at a pin; THENCE N 0°00'00\" E 100 feet to a pin; THENCE N 90°00'00\" E 100 feet"
    " to a pin; THENCE S 0°00'00\" E 100 feet to a pin; THENCE S 90°00'00\" W 100 feet to the"
    " POINT OF BEGINNING."
)
COURSES = [
    "Thence 150 feet to a pin",
    "Thence one hundred fifty feet to a pin",
    "Thence one hundred fifty (150) feet to a pin",
    "Thence 150' to a pin",
    "Thence a distance of 150 feet to a pin",
    "Thence along Main Street 150 feet to Elm Street",
    "Thence 150 feet to lands of Smith",
    "Thence on a straight line 150 feet to a stone",
    "Thence to a pin 150 feet",
    "Thence 150 feet",
    "Thence to the street 50 feet from the corner",
]


def _read(text: str):
    skipped = []
    calls, _ = extract_calls(text, strict=False, skipped_courses=skipped)
    return calls, skipped


@pytest.mark.parametrize("course", COURSES)
@pytest.mark.parametrize("layout", ["{square} {course}.", "All that lot, {course}; {square}"])
def test_course_is_recorded(layout: str, course: str) -> None:
    text = layout.format(square=SQUARE, course=course)
    calls, skipped = _read(text)
    assert len(calls) == 4
    assert len(skipped) == 1
    assert not verify_closure(calls, skipped_courses=skipped).is_fully_verified()
    with pytest.raises(ValueError):
        extract_calls(text, strict=True)


@pytest.mark.parametrize(
    "other",
    [
        "Said pin is 50 feet from the corner",
        "No building nearer than 25 feet to the street",
        "Being 150 feet to a pin",
        "Subject to an easement 10 feet wide",
        "Together with a right of way 10 feet wide",
    ],
)
def test_other_text_is_still_ignored(other: str) -> None:
    calls, skipped = _read(f"{SQUARE} {other}.")
    assert skipped == []
    assert verify_closure(calls, skipped_courses=skipped).is_fully_verified()


@pytest.mark.parametrize(
    "right",
    [
        "Together with a right of way 10 feet wide; {}",
        "Together with a right of way 10 feet wide beginning at a stone; {}",
        "Subject to an easement 10 feet wide from the street {}",
        "TOGETHER with a right of way over a strip 10 feet wide. BEGINNING at a stone; {}",
    ],
)
@pytest.mark.parametrize("course", ["thence 150 feet to a pin", "thence N 45° E 150 feet to a pin"])
def test_course_describing_a_right_is_still_ignored(right: str, course: str) -> None:
    calls, skipped = _read(f"{SQUARE} {right.format(course)}.")
    assert skipped == []
    assert verify_closure(calls, skipped_courses=skipped).is_fully_verified()


def test_course_after_a_finished_sentence_about_a_right_is_recorded() -> None:
    _, skipped = _read(f"{SQUARE} Subject to an easement. Thence 150 feet to a pin.")
    assert len(skipped) == 1


def test_a_right_repeating_an_earlier_length_is_still_ignored() -> None:
    _, skipped = _read(f"{SQUARE} Subject to an easement; thence 100 feet to a pin.")
    assert skipped == []


def test_a_course_repeated_in_a_right_is_still_recorded() -> None:
    _, skipped = _read(
        f"{SQUARE} Thence 150 feet to a pin. Together with a right of way 10 feet wide; "
        "thence 150 feet to a pin."
    )
    assert skipped
