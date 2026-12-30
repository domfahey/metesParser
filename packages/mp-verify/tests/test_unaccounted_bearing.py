"""A bearing whose place in the course is not accounted for is removed, never replaced."""

from __future__ import annotations

import math
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from mp_export import calls_to_csv, csv_to_calls
from mp_models import (
    UNACCOUNTED_BEARING_NOTE_PREFIX,
    AuditContext,
    DeedCall,
    RunMetadata,
    split_notes,
)
from mp_parse import bearing_evidence
from mp_parse import calls as calls_module
from mp_parse.calls import enrich_calls_with_azimuths, extract_calls
from mp_verify import verify_closure

_FIELDS = {"bearing_azimuth_deg_from_north", "bearing_quadrant", "notes"}
_CURVE = (
    "along a curve to the right with a radius of 100 feet, an arc length of 50 feet, "
    "chord bearing N 60°00'00\" E, chord distance 49.48 feet"
)
_TANGENT = "N 45°40'33.80\" E"


def _square(first: str) -> str:
    return (
        f"BEGINNING at a pin; THENCE {first}; THENCE due East 100 feet; "
        "THENCE due South 100 feet; THENCE due West 100 feet to the POINT OF BEGINNING."
    )


def _tilted(first: str) -> str:
    return (
        f"BEGINNING at a pin; THENCE {first}; THENCE S 45° E 100 feet; "
        "THENCE S 45° W 100 feet; THENCE N 45° W 100 feet to the POINT OF BEGINNING."
    )


def _curved(first: str) -> str:
    east = 49.48 * math.sin(math.radians(60))
    north = 49.48 * math.cos(math.radians(60))
    return (
        f"BEGINNING at a pin; THENCE {first}; THENCE due East 100 feet; THENCE due South "
        f"{north:.2f} feet; THENCE due West {100 + east:.2f} feet to the POINT OF BEGINNING."
    )


def _read(deed: str) -> list[DeedCall]:
    return enrich_calls_with_azimuths(extract_calls(deed)[0])


def _assert_blocked(deed: str) -> None:
    calls = _read(deed)
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert UNACCOUNTED_BEARING_NOTE_PREFIX in (calls[0].notes or "")
    assert not verify_closure(calls).is_fully_verified()


DUE_BLOCKED = [
    "N 45o E 100 feet to a pin",
    "N 45 1/2 degrees E 100 feet",
    "N 45:30 E 100 feet",
    "N 45-30ʹ-15ʺ E 100 feet",
    "N 45 and 30 mins E 100 feet to a pin",
    "N 45 and one fourth E 100 feet",
    "N 45 more or less E 100 feet",
    "N 45o E 100 feet along a fence which runs due East",
    "due North East 100 feet",
    "due North NE 100 feet",
    "due North, N.E. 100 feet",
    "due North by East 100 feet",
    "DUE NORTH BY EAST ALONG THE ROAD 100 FEET",
    "due North forty-five degrees East 100 feet",
    "due North of the road 100 feet",
    "100 feet to a point due North of a stone",
    "100 feet to a spot due North",
    "100 feet to an iron pin (found) due North",
    "at right angles to a road running due North 100 feet",
    "at right angles to due North 100 feet",
    "10 degrees east of due North 100 feet",
    "along Due North Drive 100 feet",
    "nearly due North 100 feet",
    "formerly due North 100 feet",
    "N 45; 30' E 100 feet",
    "N 45'; E 100 feet",
    "N 45 (forty-five) feet E 100",
    "N 45' more or less E 100 feet",
    "N 45' R 100 feet",
    "N 88 to one-half W 100 feet",
    "due North 50' & E 100' to a pin",
    "due North by half East 100 feet",
    "crossing a road running due North 100 feet",
    "Southerly along the west line of Smith bearing due North 100 feet",
    "due North along the road and NE with a wall 100 feet",
    "due North along the wall, East along the road 100 feet",
    "due North to a stone and N 45o E 100 feet",
    "due North with 45 degrees East 100 feet",
    "due North by 45 East 100 feet",
    "due North on 45 degrees East 100 feet",
    "due North by  West 100 feet",
    "100 feet due North, by East, to a pin",
    "100 feet due North, NE, to a pin",
    "100 feet due North, forty-five degrees East, to a pin",
    "100 feet due North along the road and NE with a wall",
    "100 feet due North, of a stone",
    "100 feet due North, now due South",
    "due North in a northeasterly direction 100 feet",
    "due North by three points East 100 feet",
    "due North at forty-five degrees East 100 feet",
    "due North to the East 100 feet",
    "due North a little East of North 100 feet",
    "due North on a course of 45 degrees East 100 feet",
]


@pytest.mark.parametrize("wording", DUE_BLOCKED)
def test_due_direction_not_stated_as_the_course_blocks(wording: str) -> None:
    _assert_blocked(_square(wording))


BORROWED_BLOCKED = [
    "parallel with N 45° E, S 45° E 100 feet to a pin",
    "parallel with N 45° E 100 feet to a point of curve",
    "Northeasterly 100 feet to a pin, said pin being N 45° E 100 feet from a stone",
    "along the south line of Smith which bears N 45° E, S 10° E 100 feet",
    "Northeasterly formerly N 45° E 100 feet",
    "perpendicular to N 45° E 100 feet",
    "at right angles to a line bearing N 45° E 100 feet",
    "100 feet to the SE line of Jones bearing N 45° E",
    "100 feet to the south line of lands conveyed to Jones which bears N 45° E",
    "N 45° E, S 45° E 100 feet",
    "Southwesterly along the west line of Smith bearing N 45° E 100 feet",
    "along the road southwesterly N 45° E 100 feet",
    "along the Westerly line of Lot 5 in a Southwesterly direction N 45° E 100 feet",
    "by turning 5 degrees right from N 45° E 100 feet",
    "along the wall, 5 degrees more than N 45° E, 100 feet",
    "with the line of Smith, erroneously N 45° E, 100 feet",
    "along the road, a fence running N 45° E, 100 feet to a pin",
    "N 45° E of an oak 100 feet",
    "crossing a road having a bearing of N 45° E 100 feet",
    "N 45° E reversed, 100 feet to a spike",
    "across a road whose centerline bears N 45° E, a distance of 100 feet to a post",
    "crossing Birch Road whose bearing is N 45° E, a distance of 100 feet to a spike",
    "along Kerr Lane, crossing the centerline of Route 11 which bears N 45° E, a distance of 100 feet",
    "along a line 100 feet ending at a pin which bears N 45° E from a boulder",
    "along the fence in the opposite direction from the bearing of N 45° E, a distance of 100 feet",
    "on a course 15 degrees west of the bearing of N 45° E, a distance of 100 feet",
    "south-westerly along the division line bearing N 45° E, a distance of 100 feet",
    "southward along a line bearing N 45° E, a distance of 100 feet",
    "N 45° E running southwesterly along the fence 100 feet",
    "along the road southwesterly on a bearing of N 45° E 100 feet",
    "N 45° E 100 feet per map, N 12° E as measured",
    "N 45° E on the old plat, now N 12-20 E 100 feet",
    "along the old road, formerly bearing N 45° E 100 feet",
    "along the fence, recorded as N 45° E 100 feet",
    "along the wall, erroneously bearing N 45° E 100 feet",
    "along the ridge, not bearing N 45° E 100 feet",
    "along the meadow, turning 30 degrees right from a line bearing N 45° E 100 feet",
    "along a ditch crossing a road bearing N 45° E 100 feet",
    "N 45° E of Smith's oak 100 feet",
    "100 feet N 45° E, S 45° E to a pin",
    "with Smith 100 feet where an oak bears N 45° E",
    "with Smith 100 feet, the oak bearing N 45° E",
    "along the road, passing an oak which stands N 45° E, 100 feet",
]


@pytest.mark.parametrize("wording", BORROWED_BLOCKED)
def test_straight_course_does_not_borrow_a_bearing(wording: str) -> None:
    _assert_blocked(_tilted(wording))


CURVE_BLOCKED = [
    f"{_CURVE}, S 10*30' W",
    f"{_CURVE}, N 10°00' E",
    f"{_TANGENT} {_CURVE}, S 95°30'00\" W",
    f"{_CURVE}, convex to {_TANGENT}",
    f"{_CURVE}, to a point due North of a stone",
    f"{_CURVE}, the tangent bearing being {_TANGENT}, S 10° E 200 feet",
    f"{_CURVE}, the forward tangent bearing {_TANGENT}",
    f"{_CURVE}, tangent to Smith's curve bearing {_TANGENT}",
    f"{_CURVE} to point of tangency, the tangent of which bears {_TANGENT}",
    f"{_CURVE}, tangent bearing {_TANGENT} at the point of tangency",
    f"{_CURVE}, having a tangent bearing {_TANGENT} a length of 25.54 feet",
    f"along the line of Smith which bears {_TANGENT} {_CURVE}",
    f"{_CURVE}, with a tangent bearing of {_TANGENT}, at the end of the curve",
    f"{_CURVE}, with a tangent bearing of {_TANGENT} leaving said curve",
    f"{_CURVE}, whose next course is on tangent {_TANGENT}",
    f"crossing a road running {_TANGENT} {_CURVE}",
    f"N 45o E {_CURVE}",
    f"N 45:30 E {_CURVE}",
    f"due North East {_CURVE}",
    f"{_CURVE}, the tangent bears {_TANGENT} on leaving the curve",
    f"{_CURVE}, tangent bearing {_TANGENT}, at the PT",
    f"{_CURVE}, tangent bearing {_TANGENT} out",
    f"{_CURVE}, having a tangent bearing of {_TANGENT}, 25.54 feet",
    f"{_CURVE}, the adjacent highway having a tangent bearing {_TANGENT}",
    f"along a curve to the right, parallel with {_TANGENT}, {_CURVE[25:]}",
    f"{_CURVE}, and leaving with a tangent bearing {_TANGENT}",
    f"{_CURVE}, concluding with a tangent bearing {_TANGENT}",
    f"{_CURVE}, whose end is on a tangent bearing {_TANGENT}",
    f"{_TANGENT} {_CURVE}, the beginning tangent bears N 60°00'00\" E",
]


@pytest.mark.parametrize("wording", CURVE_BLOCKED)
def test_curve_with_an_unplaced_bearing_blocks(wording: str) -> None:
    calls = _read(_curved(wording))
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


DUE_KEPT = [
    "due North 100 feet to a pin",
    "North 100 feet",
    "N 100 feet to a pin 3 feet from an oak",
    "N 100' to West Street",
    "N 100' to E. Smith's line",
    "N 100', passing a stone, to a pin",
    "N 100' (record 101') to a pin",
    "due North 100', passing a stone, to a pin",
    "N 100 feet W of the barn",
    "due North, 100 feet",
    "due North a distance of 100 feet",
    "due North along West Street 100 feet",
    "due North along the road for a distance of 100 feet",
    "due North with the line of Smith 100 feet",
    "100 feet due North to a pin",
    "a distance of 100 feet due North",
    "on a due North line 100 feet to a pin",
    "running due North 100 feet",
    "on a bearing of due North 100 feet",
    "on a course of due North 100 feet",
    "from said pin due North 100 feet",
    "from the fence due North 100 feet",
    "at right angles to said line, due North 100 feet to a pin",
    "along land conveyed to John Stone, due North 100 feet",
    "along land of Smith due North 100 feet",
    "along land now or formerly of Smith due North 100 feet",
    "along lands of Smith, now or   formerly due North 100 feet",
    "turning and running due North 100 feet",
    "from said pin running due North 100 feet",
    "N 100 (one hundred) feet to a pin",
    "continue due North 100 feet",
    "due North approximately 100 feet",
    "due North about 100 feet",
    "due North, more or less, 100 feet",
    "due North in the center of the road 100 feet",
    "due North from said point 100 feet",
    "in a due North direction 100 feet",
    "due North running 100 feet",
    "due North along 5th Street 100 feet",
    "due North 60 feet to a stone and 40 feet more, in all 100 feet",
    'due North 100 feet 2" iron pipe',
    "due North 100' 1\" iron pin",
    "due North 100 feet, 10 feet from the oak, to a pin",
    "due North 100 feet, West line of Lot 5",
    "due North 100 feet and 1 iron pin",
    "due North approx. 100 feet",
    "due North, total 100 feet",
    "due North, bounded by land of Smith, 100 feet",
    "due North, adjoining land of Smith, 100 feet",
    "due North, leaving Main Street, 100 feet",
    "due North following West Street 100 feet",
    "due North from West Avenue 100 feet",
    "due North up the hill 100 feet",
    "due North by West Avenue 100 feet",
    "due North the distance of 100 feet",
    "due North and binding on Smith 100 feet",
    "due North between Lots 1 and 2 100 feet",
    "due North; 100 feet",
    "due North along the line between the NE 1/4 and NW 1/4 of Section 5, 100 feet",
    "Fourth, due North 100 feet",
    "turning left due North 100 feet",
    "between Lots 5 and 6 due North 100 feet",
    "within the right of way of said road due North 100 feet",
    "due North, a total distance of 100 feet to a pin",
    "due North and continuing 100 feet to a pin",
    "to and along said road due North 100 feet",
    "as surveyed due North 100 feet",
]


@pytest.mark.parametrize("wording", DUE_KEPT)
def test_due_course_is_kept(wording: str) -> None:
    calls = _read(_square(wording))
    assert calls[0].bearing_azimuth_deg_from_north == 0.0
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    ("wording", "feet"), [("N 100' 6 1/2\" to a pin", 100.54), ("N 6 chains 25 links", 412.5)]
)
def test_compound_due_length_is_kept(wording: str, feet: float) -> None:
    call = _read(_square(wording))[0]
    assert call.bearing_azimuth_deg_from_north == 0.0
    assert call.distance_ft == pytest.approx(feet, abs=0.01)


QUADRANT_KEPT = [
    "N 45° E 100 feet to a pin",
    "N 45° E 100 feet to a pin, said pin being S 80° E 20 feet from a stone",
    "N 45° E, along the road, a distance of 100 feet",
    "Northeasterly along the road, N 45° E 100 feet",
    "along the west line of Smith bearing N 45° E 100 feet",
    "along the west line of Smith N 45° E 100 feet to the southerly sideline of Elm Street",
    "leaving the road, along the west line of Smith bearing N 45° E 100 feet",
    "leaving the southerly line of Main Street, bearing N 45° E 100 feet to a pin",
    "at right angles to the last course, bearing N 45° E, 100 feet to a pin",
    "with the center of a 50 foot road, N 45° E 100 feet",
    "running N 45° E 100 feet",
    "back along the west line of Smith bearing N 45° E 100 feet",
    "Northerly along the west line of Smith bearing N 45° E 100 feet",
    "on a course of N 45° E 100 feet",
    "a distance of 100 feet on a bearing of N 45° E",
    "100 feet, N 45° E to a pin",
    "continue N 45° E 100 feet",
    "continue along said line N 45° E 100 feet",
    "continues N 45° E 100 feet",
    "proceed N 45° E 100 feet",
    "extending N 45° E 100 feet",
    "in a northeasterly direction N 45° E 100 feet",
    "in a northeasterly direction along said road N 45° E 100 feet",
    "running northeasterly N 45° E 100 feet",
    "running northeasterly by land of Smith N 45° E 100 feet",
    "running in a northeasterly direction along said road N 45° E 100 feet",
    "turning and running northeasterly N 45° E 100 feet",
    "in the line of Smith N 45° E 100 feet",
    "on the south line of said Lot 5 N 45° E 100 feet",
    "on and along said road N 45° E 100 feet",
    "still in line of said Smith N 45° E 100 feet",
    "in the center of said road N 45° E 100 feet",
    "along the south line of Lot 5 on a bearing of N 45° E a distance of 100 feet",
    "along said line having a bearing of N 45° E 100 feet",
    "departing said right-of-way, on a bearing of N 45° E, 100 feet",
    "departing said right-of-way line N 45° E 100 feet",
    "along the road leading to Trenton N 45° E 100 feet",
    "along the line of land conveyed by Smith to Jones N 45° E 100 feet",
    "along land described in deed to Jones N 45° E 100 feet",
    "along land devised to Smith N 45° E 100 feet",
    "on an assumed bearing of N 45° E a distance of 100 feet",
    "on a grid bearing of N 45° E 100 feet",
    "by a new line N 45° E 100 feet",
    "a new line N 45° E 100 feet",
    "in a straight line N 45° E 100 feet",
    "up said road N 45° E 100 feet",
    "adjoining land of Smith N 45° E 100 feet",
    "bounded by land of Smith N 45° E 100 feet",
    "COURSE NO. 1 - N 45° E 100 feet",
    "No. 1 N 45° E 100 feet",
    "L1 N 45° E 100 feet",
    "N 45° E (N 44° E record) 100 feet",
    "along the North line of said Section 5, Township 2 South, Range 3 West, N 45° E 100 feet",
    "along the easterly line of U.S. Highway 31 West, N 45° E 100 feet",
    "along the line of Park Avenue South N 45° E 100 feet",
    "along 5th Avenue SW N 45° E 100 feet",
    "with the line of Smith on the west, N 45° E 100 feet",
    "along land of John West, N 45° E 100 feet",
    "N 45° E, along the north line of the NE 1/4, SE 1/4 of Section 12, 100 feet",
    "N 45° E along the line between the NW 1/4 and SW 1/4 of Section 5, 100 feet",
    "N 45° E along the N 1/2 and S 1/2 of Lot 5, 100 feet",
    "N 45° E along Lot 1, West 10th Street, 100 feet",
    "N 45° E along lands of Smith and North to the creek, 100 feet",
    "at right angles to said road N 45° E 100 feet",
    "turning left N 45° E 100 feet",
    "along the center of the road from Trenton to Princeton N 45° E 100 feet",
    "radial to said curve N 45° E 100 feet",
    "in, along and across said road N 45° E 100 feet",
    "between Lots 5 and 6 N 45° E 100 feet",
    "along land patented to Smith N 45° E 100 feet",
    "1st N 45° E 100 feet",
    "Fourth N 45° E 100 feet",
    "Course #1 N 45° E 100 feet",
    "Line 1 N 45° E 100 feet",
    "ii) N 45° E 100 feet",
    "again N 45° E 100 feet",
    "as surveyed N 45° E 100 feet",
    "about N 45° E 100 feet",
    "100 feet N 45° E by land of Smith to a pin",
    "100 feet N 45° E passing an oak tree to a pin",
    "100 feet more or less N 45° E to a pin",
    "100 feet to a pin on a course of N 45° E",
    "from an angle point in said road N 45° E 100 feet",
    "along land of Th. Smith N 45° E 100 feet",
    "along 5 th Street N 45° E 100 feet",
    "N 45° E along the North 1/2 East boundary 100 feet",
    "N 45° E along the South 20' West side of Lot 1, 100 feet",
    "along South 400 East, N 45° E 100 feet",
    "leaving the line of Smith which line bears S 88° W 200 feet, N 45° E 100 feet",
    "N 45° E, parallel with the north line of Lot 5, which bears S 88° W, 100 feet",
    "N 45° E, called N 44° E, 100 feet",
    "from the south line of Smith bearing N 45° E 100 feet",
    "Smith's line N 45° E 100 feet",
    "along the road, the centerline of which bears N 45° E, 100 feet",
]


@pytest.mark.parametrize("wording", QUADRANT_KEPT)
def test_quadrant_course_is_kept(wording: str) -> None:
    calls = _read(_tilted(wording))
    assert calls[0].bearing_azimuth_deg_from_north == 45.0
    assert calls[0].distance_ft == 100.0
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize("quadrant", ["N 45° E", "S 45° E", "S 45° W", "N 45° W"])
@pytest.mark.parametrize("wording", QUADRANT_KEPT)
def test_wording_is_kept_in_every_quadrant(wording: str, quadrant: str) -> None:
    ns = {"N": "north", "S": "south"}[quadrant[0]]
    ew = {"E": "east", "W": "west"}[quadrant[-1]]
    turned = wording.replace("N 45° E", quadrant).replace("northeasterly", f"{ns}{ew}erly")
    turned = turned.replace("Northeasterly", f"{ns}{ew}erly").replace("Northerly", f"{ns}erly")
    expected = extract_calls(f"THENCE {quadrant} 100 feet")[0][0].bearing_azimuth_deg_from_north
    call = extract_calls(f"THENCE {turned}")[0][0]
    assert call.bearing_azimuth_deg_from_north == expected


CURVE_KEPT = [
    f"{_TANGENT} {_CURVE}",
    f"{_TANGENT} along S 12th Street {_CURVE}",
    f"leaving said curve, {_TANGENT} {_CURVE}",
    f"DELTA=28°38'52\", {_TANGENT} {_CURVE}",
    f"{_CURVE}, having a tangent bearing of {_TANGENT}",
    f"{_CURVE}, the initial tangent bearing {_TANGENT}",
    f"{_TANGENT} {_CURVE} to a point on the line of lands bearing N 10° E",
    f"from a tangent which bears {_TANGENT} {_CURVE}",
    f"{_CURVE}, from a tangent that bears {_TANGENT}",
    f"{_CURVE}, whose initial tangent bears {_TANGENT}",
    f"{_CURVE}, having a tangent bearing of {_TANGENT} at the PC",
    f"{_CURVE}, tangent bearing {_TANGENT} at the point of curvature",
    f"{_CURVE}, the tangent bears {_TANGENT} at the beginning of the curve",
    f"{_CURVE} along land conveyed to Smith, having a tangent bearing of {_TANGENT}",
    f"{_CURVE} to an iron pin, having an initial tangent bearing of {_TANGENT}",
    f"{_CURVE}, said tangent bearing {_TANGENT}",
    f"{_CURVE}, whose tangent runs {_TANGENT}",
    f"{_CURVE}, where the tangent bears {_TANGENT}",
    f"leaving the road, on a bearing of {_TANGENT} {_CURVE}",
    f"from said iron pin, on a course of {_TANGENT} {_CURVE}",
    f"{_CURVE}, the tangent of such curve bears {_TANGENT}",
    f"{_CURVE}, the tangent at Pt. of Curve bears {_TANGENT}",
    f"{_CURVE}, tangent to a line which bears {_TANGENT}",
    f"{_CURVE}, initial tangent bearing {_TANGENT}, final tangent bearing N 74°19'26\" E",
    f"{_CURVE}, said curve having an initial tangent bearing of {_TANGENT}",
    f"with a curve whose initial tangent bears {_TANGENT}, {_CURVE}",
    f"{_CURVE}, being tangent to a bearing of {_TANGENT}",
    f"{_CURVE}, the tangent to the curve at the point of beginning bearing {_TANGENT}",
    f"tangent to the previous course bearing {_TANGENT}, {_CURVE}",
]


@pytest.mark.parametrize("wording", CURVE_KEPT)
def test_curve_tangent_is_kept(wording: str) -> None:
    calls = _read(_curved(wording))
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(45.676, abs=0.001)
    assert verify_closure(calls).is_fully_verified()


def test_chord_positioned_curve_without_other_bearings_is_kept() -> None:
    calls = _read(_curved(f"{_CURVE}, chord bearing and distance as shown on Map 5"))
    assert UNACCOUNTED_BEARING_NOTE_PREFIX not in (calls[0].notes or "")
    assert verify_closure(calls).is_fully_verified()


def _commenced(*ties: str) -> str:
    courses = "".join(f"THENCE {tie}; " for tie in ties)
    return (
        f"COMMENCING on the north line of Main Street; {courses}THENCE due East 100 feet to a pin; "
        "THENCE due South 100 feet to a pin; THENCE due West 100 feet to a pin; "
        "THENCE due North 100 feet to the POINT OF BEGINNING."
    )


# Whether a course is a tie is inferred from closure, so it must not depend on the check.
CLOSING_WITH_THEIR_TIES = [
    _commenced("formerly N 10° E 30 feet to a pin", "S 10° W 30 feet to a pin"),
    _commenced("to a point due North 30 feet to a pin", "due South 30 feet to a pin"),
    _commenced(
        "N 45o W 50 feet to a pin",
        "due West 50 feet to a pin",
        "due South 50 feet to a pin",
        "due East 50 feet to a pin",
    ),
]
TIED_DEEDS = [
    *CLOSING_WITH_THEIR_TIES,
    _commenced("formerly N 45° E 50 feet to a pin"),
    _commenced(
        "N 45° E 50 feet to a pin",
        "formerly N 10° E 30 feet to a pin",
        "S 10° W 30 feet to a pin",
    ),
    _commenced("N 10° E 20 feet to a pin").replace("due East 100", "nearly due East 100"),
]


@pytest.mark.parametrize("deed", CLOSING_WITH_THEIR_TIES)
def test_removed_bearing_does_not_turn_courses_into_ties(deed: str) -> None:
    calls = _read(deed)
    assert not any(call.is_tie_in for call in calls)
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "deed",
    [_square(w) for w in (*DUE_BLOCKED, *DUE_KEPT)]
    + [_tilted(w) for w in (*BORROWED_BLOCKED, *QUADRANT_KEPT)]
    + [_curved(w) for w in (*CURVE_BLOCKED, *CURVE_KEPT)]
    + TIED_DEEDS,
)
def test_check_only_removes_a_bearing(deed: str, monkeypatch: pytest.MonkeyPatch) -> None:
    checked = extract_calls(deed)[0]
    monkeypatch.setattr(calls_module, "_block_unaccounted_bearing", lambda call, *_: call)
    plain = extract_calls(deed)[0]
    assert verify_closure(plain).is_fully_verified() or not (
        verify_closure(checked).is_fully_verified()
    )
    assert [c.model_dump(exclude=_FIELDS) for c in checked] == [
        c.model_dump(exclude=_FIELDS) for c in plain
    ]
    for new, old in zip(checked, plain, strict=True):
        if new == old:
            continue
        assert new.bearing_azimuth_deg_from_north is None
        assert new.bearing_quadrant is None
        assert all(note in (new.notes or "") for note in split_notes(old.notes))
        assert UNACCOUNTED_BEARING_NOTE_PREFIX in (new.notes or "")


def test_removed_bearing_is_not_restored_from_its_words() -> None:
    calls = extract_calls(_square("N 45o E 100 feet to a pin"))[0]
    assert enrich_calls_with_azimuths(enrich_calls_with_azimuths(calls)) == calls


@pytest.mark.parametrize(
    "deed", [_square("N 45o E 100 feet to a pin"), _curved(f"{_CURVE}, N 10°00' E")]
)
def test_removed_bearing_still_blocks_after_a_csv_round_trip(deed: str, tmp_path: Path) -> None:
    path = tmp_path / "calls.csv"
    calls_to_csv(_read(deed), str(path))
    calls = enrich_calls_with_azimuths(csv_to_calls(str(path)))
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


def test_reviewer_can_supply_the_bearing() -> None:
    calls = _read(_curved(f"{_CURVE}, to the south line of Smith, {_TANGENT}"))
    assert not verify_closure(calls).is_fully_verified()
    calls[0] = calls[0].model_copy(update={"bearing_azimuth_deg_from_north": 45.6760555})
    assert verify_closure(calls).is_fully_verified()


def test_removed_due_bearing_is_flagged_in_the_audit() -> None:
    audit = AuditContext(
        run_metadata=RunMetadata(
            parser_version="test",
            llm_provider="none",
            llm_model="none",
            prompt_hash="0" * 64,
            timestamp_utc=datetime(2026, 1, 1, tzinfo=UTC),
            source_pdf="test.pdf",
            cache_enabled=False,
        )
    )
    extract_calls(_square("N 45o E 100 feet to a pin"), audit_context=audit)
    assert "incomplete_bearing" in audit.call_audits[0].flags
    assert "incomplete_bearing" not in audit.call_audits[1].flags


def _tied(tie: str) -> str:
    deed = _commenced(f"{tie} 50 feet to the POINT OF BEGINNING")
    return deed.replace("COMMENCING on the north line of Main Street", "COMMENCING at a stone")


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("formerly N 45° E", "formerly N 55° E"),
        ("parallel with N 45° E", "parallel with S 10° W"),
        ("N 45o E", "S 10o W"),
    ],
)
def test_double_entry_reports_different_removed_bearings(first: str, second: str) -> None:
    one, two = _read(_tied(first)), _read(_tied(second))
    assert one[0].is_tie_in and one[0].bearing_azimuth_deg_from_north is None
    result = verify_closure(one, double_entry_calls=two)
    assert not result.is_fully_verified()
    assert any("Removed bearing mismatch" in w for w in result.warnings)


def test_double_entry_accepts_the_same_removed_bearing_in_another_notation() -> None:
    one, two = _read(_tied("formerly N 45° E")), _read(_tied("formerly N 45°00' E"))
    assert verify_closure(one, double_entry_calls=two).is_fully_verified()


@pytest.mark.parametrize("strict", [True, False])
@pytest.mark.parametrize(
    "deed",
    [
        _square(f'due North 100 feet {"9" * 309}" iron pipe'),
        _square("due North 100 feet to a stake due We\u017ft of a spring"),
        _square("due North 100 feet")
        + f" THENCE due North {'9' * 309} [N 33° E] feet, a total distance of 19 [N 33° E] feet.",
        _square(f"due North {'9' * 5000}' to a pin"),
    ],
)
def test_check_never_raises_or_drops_a_course(
    deed: str, strict: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read() -> tuple[object, bool]:
        try:
            calls = extract_calls(deed, strict=strict, skipped_courses=[])[0]
        except ValueError as exc:
            return str(exc), False
        lengths = [c.distance_ft for c in calls]
        return lengths, verify_closure(calls).is_fully_verified()

    checked = read()
    monkeypatch.setattr(calls_module, "_block_unaccounted_bearing", lambda call, *_: call)
    plain = read()
    assert checked[0] == plain[0]
    assert plain[1] or not checked[1]


def test_a_failure_inside_the_check_blocks_the_course(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> None:
        raise KeyError("boom")

    monkeypatch.setattr(bearing_evidence, "_evidence_spans", fail)
    calls = _read(_square("due North 100 feet"))
    assert len(calls) == 4
    assert all(c.bearing_azimuth_deg_from_north is None for c in calls)
    assert not verify_closure(calls).is_fully_verified()


def test_note_quotes_the_bearing_it_removed() -> None:
    notes = _read(_curved(f"{_CURVE}, tangent bearing {_TANGENT} at the PT"))[0].notes or ""
    assert notes.replace("\\'", "'").count("45°40'33.80") == 2


_FILLERS = [
    "north east ",
    "along the ",
    "N 45 ",
    "tangent ",
    " ",
    "due North ",
    "100 feet, ",
    "bearing ",
    "a bearing ",
    "in a direction ",
    "in an east direction ",
    "line bearing ",
    "on a line running ",
    "a course running ",
    "north east direction ",
    "still ",
    "and  ",
    "and , ",
    "running ",
    "to a ",
    "crossing a road ",
    "which bears ",
    "said line bears ",
    "conveyed by A to ",
    "from A to ",
    "half ",
    "1 ",
    "1/2 ",
    "45 minutes ",
    "( ",
    "(a) ",
    "1st ",
    "of ",
    "the tangent of ",
    "east, ",
]


@pytest.mark.parametrize("filler", _FILLERS)
def test_check_has_bounded_cost(filler: str) -> None:
    """Repeated wording never costs more than a small multiple of its length."""
    many = filler * 400
    texts = [
        f"{lead}{many}{tail}"
        for lead in ("", "x ", "foo, ", "100 feet ", "due North ", "N 45° E ")
        for tail in (
            "x N 45° E 100 feet",
            "N 45° E 100 feet",
            "x 100 feet",
            "by due North 100 feet",
        )
    ]
    for azimuth, quadrant in ((45.0, "N 45°00' E"), (0.0, None)):
        call = DeedCall(
            course=1,
            direction_text="x",
            bearing_quadrant=quadrant,
            bearing_azimuth_deg_from_north=azimuth,
            distance_ft=100.0,
        )
        for text in texts:
            for info in ({}, {"radius_ft": 1.0}):
                start = time.perf_counter()
                calls_module._block_unaccounted_bearing(call, text, info)
                assert time.perf_counter() - start < 2.0, text[:40]
