"""``along`` names what a course runs along, without the course's own figures.

The course's own bearing, the words leading into it, a conjunction left by wording
kept in notes, and a curve's side, radius and arc (each read into its own field)
are not part of it. Wording that is recorded nowhere else stays.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mp_models import DeedCall
from mp_parse.calls import extract_calls, extract_single_call

SAMPLES = Path(__file__).resolve().parents[3] / "sample_deeds"


def _call(course: str) -> DeedCall:
    call = extract_single_call(f"THENCE {course}", 1)
    assert call is not None
    return call


@pytest.mark.parametrize(
    "course",
    [
        "along lands of Ward, North 43 degrees 31 minutes and 49 seconds West, 235 feet to a pin",
        "along lands of Ward North 43 degrees 31 minutes and 49 seconds West 235 feet to a pin",
        "along lands of Ward 235 feet, North 43 degrees 31 minutes and 49 seconds West, to a pin",
        "North 43 degrees 31 minutes and 49 seconds West along lands of Ward 235 feet to a pin",
    ],
)
def test_bearing_with_and_before_its_seconds_leaves_along(course: str) -> None:
    call = _call(course)
    assert call.bearing_azimuth_deg_from_north == pytest.approx(360 - (43 + 31 / 60 + 49 / 3600))
    assert (call.along, call.to, call.distance_ft) == ("lands of Ward", "a pin", 235.0)


def test_bearing_with_and_before_its_seconds_reads_like_its_neighbours() -> None:
    deed = (
        "BEGINNING at a pin; thence (1) South 43 degrees 31 minutes 49 seconds East, 245 feet "
        "to a pin; thence (2) along lands of Ward, North 43 degrees 31 minutes and 49 seconds "
        "West, 245 feet to the place of beginning."
    )
    calls, _ = extract_calls(deed, strict=False)
    assert [c.direction_text for c in calls] == ["S 43\u00b031'49\" E", "N 43\u00b031'49\" W"]
    assert [c.along for c in calls] == [None, "lands of Ward"]


def test_second_bearing_with_and_before_its_seconds_is_a_second_course() -> None:
    course = (
        "THENCE N 10 degrees 20 minutes 30 seconds E 100 feet, "
        "S 43 degrees 31 minutes and 49 seconds E 50 feet to a pin"
    )
    with_and, _ = extract_calls(f"BEGINNING at a pin; {course}.", strict=False, skipped_courses=[])
    without = course.replace("minutes and 49", "minutes 49")
    plain, _ = extract_calls(f"BEGINNING at a pin; {without}.", strict=False, skipped_courses=[])
    assert [c.distance_ft for c in with_and] == [c.distance_ft for c in plain]


@pytest.mark.parametrize(
    "lead",
    [
        "on a course of",
        "on a bearing of",
        "on the course of",
        ", on a course of",
        "and on a course of",
    ],
)
def test_words_leading_into_the_bearing_leave_along(lead: str) -> None:
    call = _call(f"along the side line of Oak Road {lead} North 35 degrees East, 97 feet to a pin")
    assert call.bearing_azimuth_deg_from_north == 35.0
    assert call.along == "the side line of Oak Road"


def test_wording_like_a_lead_stays_when_no_bearing_follows_it() -> None:
    call = _call("North 35 degrees East 97 feet along a wall on a course of brick to a pin")
    assert call.along == "a wall on a course of brick"


def test_conjunction_before_a_passing_call_leaves_along() -> None:
    call = _call(
        "North 56 degrees East along said division line and passing through a party wall "
        "75.0 feet to a point"
    )
    assert call.along == "said division line"
    assert call.notes and "passing through a party wall" in call.notes


@pytest.mark.parametrize(
    "course",
    [
        "North 56 degrees East along said division line and continuing 75 feet to a point",
        "North 56 degrees East 75 feet along the line of Oak Road and continuing",
    ],
)
def test_continuing_wording_stays_for_the_continuing_line_check(course: str) -> None:
    assert "continuing" in (_call(course).along or "")


@pytest.mark.parametrize(
    "curve",
    [
        " curving to the left with a radius of 275 feet an arc distance of 67.62 feet",
        ", curving to the left with a radius of 275 feet, an arc distance of 67.62 feet",
        ", curving to the left having a radius of 275 feet, an arc length of 67.62 feet",
        " curving to the left with a radius of 275 feet and an arc distance of 67.62 feet",
    ],
)
def test_curve_figures_read_into_their_fields_leave_along(curve: str) -> None:
    call = _call(f"Northeasterly along the curved line of Oak Road{curve} to a pin")
    assert (call.curve_dir, call.radius_ft, call.arc_length_ft) == ("left", 275.0, 67.62)
    assert call.along == "the curved line of Oak Road"


@pytest.mark.parametrize(
    "along",
    [
        # The line run along is itself the curve.
        "a curve to the left having a radius of 275 feet, an arc distance of 67.62 feet",
        # A chord is not among the figures removed: the wording stays whole.
        "Oak Road, curving to the left with a radius of 275 feet, an arc distance of 67.62 feet "
        "and a chord of 67.45 feet",
        # So does wording after the figures.
        "Oak Road, curving to the left with a radius of 275 feet, an arc distance of 67.62 feet "
        "and the lands of Smith",
    ],
)
def test_other_curve_wording_stays_whole(along: str) -> None:
    assert _call(f"Northeasterly along {along} to a pin").along == along


def test_interior_angle_stays_in_along() -> None:
    call = _call(
        "North 35 degrees East along said line forming an interior angle of 89 degrees "
        "30 minutes with the last course 97 feet to a pin"
    )
    assert call.along and "interior angle of 89 degrees" in call.along


@pytest.mark.parametrize(
    ("deed", "course"),
    [
        ("112 Pedrick St", 3),
        ("173 Friendship Rd", 4),
        ("713 Green St", 2),
        ("713 Green St", 4),
        ("2109 Arleigh Rd", 1),
        ("425 Hubbs Dr", 1),
        ("89 Haddon Ave - Deed Image (4455", 2),
        ("One Centennial Square - Deed Image (9528", 8),
    ],
)
def test_sample_deed_along_matches_ground_truth(deed: str, course: int) -> None:
    (path,) = SAMPLES.glob(f"{deed}*.ground_truth.json")
    truth = json.loads(path.read_text(encoding="utf-8"))
    calls, _ = extract_calls(truth["expected_legal_description"], strict=False)
    found = calls[course - 1].along
    assert found is not None
    assert " ".join(found.split()) == truth["expected_calls"][course - 1]["along"]
