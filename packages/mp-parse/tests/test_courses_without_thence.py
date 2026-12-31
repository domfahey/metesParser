"""A course outside the THENCE courses is never dropped because it lacks THENCE."""

import pytest
from mp_parse import extract_calls

FIRST = "THENCE N 0°00'00\" E 100 feet to a pin"
REST = (
    "THENCE N 90°00'00\" E 100 feet to a pin; THENCE S 0°00'00\" E 100 feet to a pin; "
    "THENCE S 90°00'00\" W 100 feet to the POINT OF BEGINNING"
)
SQUARE = f"BEGINNING at a pin; {FIRST}; {REST}"
COURSES = [
    "along the creek 150 feet to a stone",
    "along the creek 150' to a stone",
    "along Oak Street 150 feet to a pin",
    "with the meanders of the creek 150 feet to a stone",
    "by the lands of Jones 9 chains to a stake",
    "down the creek 150 feet to a stone",
]


def _blocked(text, message):
    with pytest.raises(ValueError, match=message):
        extract_calls(text)
    skipped = []
    calls, _ = extract_calls(text, strict=False, skipped_courses=skipped)
    assert (len(calls), len(skipped)) == (4, 1)
    return skipped[0]


@pytest.mark.parametrize(
    "course", [*COURSES, "along the creek 150' to a stone 10 feet from the oak"]
)
@pytest.mark.parametrize("lead", ["Running ", "Then ", "And running ", "Then running still ", ""])
@pytest.mark.parametrize("before", ["", "The same is shown on a plan. "])
def test_course_after_the_closing_course_stops_the_review(course, lead, before):
    sentence = lead + course if lead else course[0].upper() + course[1:]
    skip = _blocked(f"{SQUARE}. {before}{sentence}.", "after the closing course")
    assert skip.error_type == "CourseAfterClosing"
    assert course.lower() in skip.source_excerpt.lower()


def test_running_course_without_an_endpoint_after_the_closing_course():
    _blocked(f"{SQUARE}. Running by lands of Jones 150 feet.", "after the closing course")


@pytest.mark.parametrize(
    "course", [*COURSES, "along the creek 150' to a stone 10 feet from the oak"]
)
@pytest.mark.parametrize("joint", ["; ", ", running ", " and running "])
def test_course_before_the_first_thence_stops_the_review(course, joint):
    text = f"BEGINNING at a pin{joint}{course}; {FIRST}; {REST}."
    skip = _blocked(text, "BEGINNING/COMMENCING clause states a course")
    assert skip.error_type == "CourseInPreamble"


@pytest.mark.parametrize(
    "clause",
    [
        "; northerly 150 feet to a pin",
        ", running northerly 150 feet to a pin",
        ", running southeastwardly 150 feet",
        ", running by lands of Jones 150 feet",
        " and running along Oak Street 150 feet",
    ],
)
def test_running_course_or_direction_word_before_the_first_thence(clause):
    _blocked(f"BEGINNING at a pin{clause}; {FIRST}; {REST}.", "BEGINNING/COMMENCING clause")


@pytest.mark.parametrize(
    "tail",
    [
        "Being the same premises conveyed by deed dated May 1, 1950.",
        "Containing 50 feet in front and 100 feet deep.",
        "Subject to a right of way 10 feet wide running along the rear line to a point.",
        "Together with a right of way 10 feet wide along the creek to a stone.",
        "Along the rear line is an easement 5 feet wide.",
        "With the right to use a driveway 10 feet wide to the garage.",
        "By deed dated May 1, 1950, a strip 10 feet wide was conveyed to Jones.",
        "Running with the land, no building shall stand within 25 feet of the street.",
        "The covenants run with the land. No fence over 6 feet high.",
        "Then came the grantor, who owned 50 feet of land.",
    ],
)
def test_other_text_after_the_closing_course_is_ignored(tail):
    skipped = []
    calls, _ = extract_calls(f"{SQUARE}. {tail}", strict=False, skipped_courses=skipped)
    assert (len(calls), skipped) == (4, [])


@pytest.mark.parametrize(
    "tie",
    [
        ", said point being 129.04 feet westerly along Oak Street to a pin",
        " in the line of Oak Street, 129 feet westerly from the corner of Elm Street",
        "; along the line of Oak Street 129 feet from the corner of Elm Street",
        ", running along Oak Street 129 feet from a stone to a pin",
        ", running northerly 129 feet from the corner of Elm Street",
        "; northerly 129 feet from the corner of Elm Street to a pin",
        " in Oak Street (50 feet wide)",
        " in Oak Street, distant 129 feet along the same to a point from Elm Street",
    ],
)
def test_ties_locating_the_point_of_beginning_are_not_courses(tie):
    skipped = []
    text = f"BEGINNING at a pin{tie}; {FIRST}; {REST}."
    calls, _ = extract_calls(text, strict=False, skipped_courses=skipped)
    assert (len(calls), skipped) == (4, [])
