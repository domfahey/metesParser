"""A course after "Containing ...", "Being the same ..." and the like is never dropped."""

import pytest
from mp_parse import extract_calls, split_into_calls

NORTH = "THENCE N 0°00'00\" E 100 feet to a pin"
REST = (
    "THENCE N 90°00'00\" E 100 feet to a pin; THENCE S 0°00'00\" E 100 feet to a pin; "
    "THENCE S 90°00'00\" W 100 feet to the POINT OF BEGINNING"
)
SQUARE = f"BEGINNING at a pin; {NORTH}; {REST}"
LEADS = [
    "Containing 1 acre",
    "CONTAINING 10,000 sq. ft",
    "Containing 1 acre, more or less",
    "Being the same premises conveyed to John A. Smith by deed dated May 1, 1950",
    "Surveyed by John Smith",
    "As shown on a plan by J. Doe",
]
COURSES = [
    "N 45°00'00\" E 150 feet to a stone",
    "North 45 degrees East 150 feet",
    "Running N 45°00'00\" E 150 feet to a stone",
    "Then running S 45°00'00\" E 150 feet",
    "Along Oak Street N 45°00'00\" E 150 feet",
    "Due North 150 feet",
    "Northerly 150 feet to a stone",
    "Along a curve to the left having a radius of 50 feet an arc distance of 30 feet",
    "Running along the creek 150 feet to a stone",
    "Along the creek 150' to a stone",
    "N 45°00'00\" E 150 feet to the point of beginning",
]


def _read(text):
    skipped = []
    calls, _ = extract_calls(text, strict=False, skipped_courses=skipped)
    return len(calls), skipped


def _blocked(text, excerpt):
    with pytest.raises(ValueError, match="closing text .* states a course"):
        extract_calls(text)
    calls, skipped = _read(text)
    assert (calls, [s.error_type for s in skipped]) == (4, ["CourseAfterClosing"])
    assert excerpt in skipped[0].source_excerpt


@pytest.mark.parametrize("course", COURSES)
@pytest.mark.parametrize("lead", LEADS)
@pytest.mark.parametrize("joint", [". ", "; ", ". The plan is on file. "])
def test_course_after_closing_text_stops_the_review(lead, course, joint):
    _blocked(f"{SQUARE}. {lead}{joint}{course}.", course)


@pytest.mark.parametrize("course", COURSES[:-1])
def test_course_after_an_area_between_courses_stops_the_review(course):
    text = f"BEGINNING at a pin; {NORTH}. Containing 1 acre. {course}; {REST}."
    _blocked(text, course)


@pytest.mark.parametrize(
    "lead", ["Subject to restrictions of record", "Under and subject to taxes"]
)
def test_course_in_its_own_sentence_after_a_burden_stops_the_review(lead):
    _blocked(f"{SQUARE}. {lead}. {COURSES[0]}.", COURSES[0])


def test_each_course_after_closing_text_is_recorded():
    calls, skipped = _read(f"{SQUARE}. Containing 1 acre. {COURSES[0]}; {COURSES[8]}.")
    assert (calls, len(skipped)) == (4, 2)


@pytest.mark.parametrize(
    "tail",
    [
        "Containing 1 acre. The North 40 feet are paved.",
        "Containing 1 acre. North 40 feet of said lot is paved.",
        "Containing 50 feet in front and 100 feet deep.",
        "Containing 1 acre. Together with a right of way 10 feet wide; N 45°00'00\" E 150 feet.",
        "Subject to an easement 10 feet wide; running N 45°00'00\" E 150 feet to a stone.",
        "Containing 1 acre. Along with the right to use a lane running N 45°00'00\" E 150 feet.",
        "Containing 1 acre. Bearings are based on N 45°00'00\" E along Oak Street, 150 feet.",
        "Containing 1 acre. Along the rear line is an easement 5 feet wide.",
        "Containing 1 acre. Running with the land, no building within 25 feet of the street.",
        "Being the same premises conveyed by deed dated May 1, 1950. N. J. Title Co. 10 feet.",
    ],
)
def test_other_closing_text_is_ignored(tail):
    assert _read(f"{SQUARE}. {tail}") == (4, [])


def test_split_into_calls_still_leaves_closing_text_out():
    calls = split_into_calls(f"{SQUARE}. Containing 1 acre. {COURSES[0]}.")
    assert len(calls) == 4
    assert calls[-1].endswith("BEGINNING")
