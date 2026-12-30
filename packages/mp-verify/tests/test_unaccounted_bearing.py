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


@pytest.mark.parametrize(
    "filler", ["north east ", "along the ", "N 45 ", "tangent ", " ", "due North ", "100 feet, "]
)
def test_check_has_bounded_cost(filler: str) -> None:
    start = time.perf_counter()
    for text in (f"x {filler * 1500}N 45° E 100 feet", f"due North {filler * 1500}100 feet"):
        call = DeedCall(
            course=1,
            direction_text="x",
            bearing_quadrant="N 45°00' E",
            bearing_azimuth_deg_from_north=45.0,
            distance_ft=100.0,
        )
        calls_module._block_unaccounted_bearing(call, text, {})
        calls_module._block_unaccounted_bearing(call, text, {"radius_ft": 1.0})
    assert time.perf_counter() - start < 2.0
