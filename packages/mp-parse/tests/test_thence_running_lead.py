""" "Thence running:" on its own line introduces the courses; it is not a lost course."""

import pytest
from mp_parse import extract_calls
from mp_verify import verify_closure

COURSES = [
    "N 90°00'00\" E 100.00 feet to a pin; thence",
    "S 00°00'00\" E 50.00 feet to a pin; thence",
    "N 90°00'00\" W 100.00 feet to a pin; thence",
    "N 00°00'00\" E 50.00 feet to the point of beginning.",
]


def _read(lead: str, marker: str):
    body = "\n\n".join(f"{marker.format(i)} {c}" for i, c in enumerate(COURSES, 1))
    skipped = []
    text = f"BEGINNING at a point in the line of Lot 5 {lead}\n\n{body}"
    calls, _ = extract_calls(text, strict=False, skipped_courses=skipped)
    return calls, skipped


@pytest.mark.parametrize("marker", ["({})", "{}."])
@pytest.mark.parametrize(
    "lead",
    [
        "and from thence running:",
        "and from thence running;",
        "and from said point, thence running,",
        "thence running",
        "thence, running:",
        "thence continuing:",
        "thence proceeding:",
        "thence extending:",
        "thence running as follows:",
        "thence from the beginning point running:",
    ],
)
def test_lead_is_not_a_lost_course(lead: str, marker: str) -> None:
    calls, skipped = _read(lead, marker)
    assert skipped == []
    assert [c.course for c in calls] == [1, 2, 3, 4]
    assert verify_closure(calls, skipped_courses=skipped).is_fully_verified()


@pytest.mark.parametrize(
    "lead",
    ["thence running 50 feet:", "thence running along the creek:", "thence running Northerly:"],
)
def test_lead_stating_part_of_a_course_is_still_recorded(lead: str) -> None:
    calls, skipped = _read(lead, "({})")
    assert skipped or not verify_closure(calls, skipped_courses=skipped).is_fully_verified()
