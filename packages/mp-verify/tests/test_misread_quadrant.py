"""A due direction left over from a misread quadrant is removed, never replaced (ADR 0011)."""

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
from mp_parse import misread_quadrant
from mp_parse.calls import enrich_calls_with_azimuths, extract_calls
from mp_parse.misread_quadrant import _leftover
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


MISREAD = [
    "N 45o E 100 feet to a pin",
    "N 45 1/2 degrees E 100 feet",
    "N 45:30 E 100 feet",
    "N 45-30ʹ-15ʺ E 100 feet",
    "N 45 and 30 mins E 100 feet to a pin",
    "N 45 and one fourth E 100 feet",
    "N 45 more or less E 100 feet",
    "N 45o E 100 feet along a fence which runs due East",
    "N 45; 30' E 100 feet",
    "N 45'; E 100 feet",
    "N 45' more or less E 100 feet",
    "N 88 to one-half W 100 feet",
    "N 22 dg 30' W 100 feet to a pin",
    "N 10.5 degress 30' 15\" E 100 feet",
    "N 45 and 30 minuets E 100 feet to a pin",
    "N 45 and 30 minutes to the E 100 feet to a pin",
    "N 45 chs. E 100 feet",
    "N 45' along E 100 feet to a pin",
    "N 88u 1/2 W 100 feet along Smith to a pin",
    "N 45o 100 feet to a pin",
    "due North East 100 feet",
    "due North NE 100 feet",
    "due North, N.E. 100 feet",
    "due North by East 100 feet",
    "DUE NORTH BY EAST ALONG THE ROAD 100 FEET",
    "due North forty-five degrees East 100 feet",
    "due North by half East 100 feet",
    "due North by 1/2 East 100 feet",
    "due North by 3 points East 100 feet",
    "due North by three points East 100 feet",
    "due North by 45 East 100 feet",
    "due North 50' & E 100' to a pin",
    "100 feet due North, by East, to a pin",
    "100 feet due North, NE, to a pin",
    "10 degrees east of due North 100 feet",
    "along the line of Smith which line bears N 0° E 200 feet, proceeding N 45o E 100 feet",
    "North 45 1/2° East binding on Smith 100 feet to a pin",
    "North 45 and one-half degrees East between Lots 5 and 6 100 feet",
    "North 45 1/2 West across Main Street 100 feet",
    "N 45' 30\" 100 feet",
    "N 35oE 100 feet",
    "N 35OE 100 feet",
    "N 35 20mE 100 feet",
    "N 35 20' 15\" 100 feet",
    "N 35 20' VV 100 feet",
    "N 35⁰ 20' 100 feet",
    "N 35-20-15 100 feet",
    "N 35:20 100 feet",
    "N 35:20 E. PROCEEDING 100 FEET",
    "N 37½° E. DIST. 100 feet",
    "N 35 1/2 East measuring 100 feet",
    "N 35 (thirty-five) degrees, 20 minutes, 15 seconds East 100 feet",
    "N 45 degrccs Bast 100 feet",
    "N 88 feet 30 W 100' to a pin",
    "37°30' east of due North 100 feet",
    "12 degrees 30 minutes east of due North 100 feet",
    "12° E. of due North 100 feet",
    "2 points east of due North 100 feet",
    "12° East of a due North line 100 feet",
    "due North-by-East 100 feet",
    "due North-East 100 feet",
    "due North by East proceeding 100 feet",
    "N 88' one-half E 100 feet to a pin",
    "N 45' thirty E 100 feet to a pin",
    "N 45' and 30 minutes to the E 100 feet to a pin",
    "N 45m 1/2 W 100 feet along Smith to a pin",
    "N 100 feet 45° E to a pin",
    "N 100 feet, 45 degrees East, to a pin",
    "N 45' F. 100 feet",
    "N 45' 30\" F 100 feet",
    "N 45' Bast 100 feet",
    "N 45' VV 100 feet",
    "N 45' OO' E 100 feet",
    "N 45' a distance of 100 feet",
    "N 45. F. 100 feet",
    "N 45; F 100 feet",
    "N 45 along land of Smith 100 feet to a pin",
    "N 45'| E 100 feet",
    "N 45' (E) 100 feet",
]
MISREAD_CURVES = [
    "N 45o E, along a curve to the right with a radius of 100 feet and an arc length of 50 feet",
    "due North by 3 points East, along a curve to the right with a radius of 100 feet "
    "and an arc length of 50 feet",
]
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
    "due North for 100 feet to a pin",
    "due North for about 100 feet to a pin",
    "due North: 100 feet",
    "running due North for 100 feet",
    "due North a total of 100 feet to a pin",
    "due North, true, 100 feet to a pin",
    "due North as shown on said plat 100 feet",
    "due North per plat 100 feet",
    "due North 100' to a point 20 feet West from the road",
    "due North 100', more or less, to the W line of Section 5",
    "due North 100' along E Street",
    "due North 100 feet to a stone due Ea\u017ft of an elm",
    "due North (magnetic variation 3 degrees West) 100 feet",
    "due North, declination 3° West, 100 feet",
    "due North on the west right-of-way of the road 100 feet",
    "due North on easterly right of way line 100 feet",
    "due North on the east property line of Smith 100 feet",
    "due North on the east section line 100 feet",
    "due North with the west fence of Smith 100 feet",
    "DUE NORTH ON WEST BOULEVARD 100 FEET",
    "DUE NORTH ALONG WEST PARKWAY 100 FEET",
    "DUE NORTH BY WEST DR 100 FEET",
    "due North on Five Mile Road 100 feet",
    "due North to the Two Oaks 100 feet",
    "due North along U.S. Route 9 West 100 feet",
    "due North 100 feet to West Street",
    "due North 100 feet to the East line of Lot 5",
    "due North 100 feet, the East side of Main Street",
    "100 feet more or less due North to a pin",
    "about 100 feet due North to a pin",
    "a total distance of 100 feet due North to a pin",
    "along the road to Boston due North 100 feet",
    "returning due North 100 feet",
    "leaving said right of way and running due North 100 feet",
    "turn right and go due North 100 feet",
    "due North 100 feet; bounded on the East by Smith",
    "due North 100 feet to the intersection of Elm Street and East 5th Street",
    "due North along 5th Street East 100 feet",
    "due North along 15th Avenue West, 100 feet to a fence post",
    "due North along 100 East 100 feet",
    "due North along the line between the E 1⁄2 and W 1⁄2 of Lot 4, 100 feet",
    "due North, West half of Section 14, 100 feet",
    "due North, E property line of Brown, 100 feet",
    "due North by E Smith 100 feet",
    "N 100' to the NE 1/4 of Section 14",
    "N 100' to the East-West section line",
    "N 100' to E Main Street",
    "N 100' to land of John E Brown",
    "N 100' to the W right-of-way of Elm Street",
    "N 100' along the East line of the NE 1/4 to a pin",
    "N 100' to the E edge of the road",
    "N 100' to the E'ly line of Main Street",
    "N 100' to East 5th Street",
    "N 100' along US 31 W",
    "N 100' to a stone; bounded East by Smith",
    "N 100' along Smith's fence to a pin",
    "N 100' to a stake, from which an oak bears E 18 feet",
    "N 100 feet w/ the section line to an iron pipe",
    "N 100 (one hundred) feet, more or less, to a pin",
    "due North 100 feet to a pipe, from which a black oak bears N. 21° W. 7.4 feet",
    "due North 100 feet to a stone, from which a pine bears 12 degrees east of due North 15 feet",
    "due North 100 feet to a pin, West 20 feet from an oak",
    "due North, northerly along Elm Street, 100 feet",
    "due North (3° West variation) 100 feet",
    "due North (var. 3° W) 100 feet",
    "due North, Var. 5° 30' E, 100 feet",
    "due North at a 90° angle to Elm Street 100 feet",
    "due North (0°00'00\") 100 feet",
    "due North along a 5° curve in the road 100 feet",
    "due North 100 feet to S 1/4 corner of Section 9",
    "due North 100 feet to E 1/4 corner of Section 9",
    "due North 100 feet to E 1/4 COR SEC 9",
    "due North 100 feet to E1/4 corner of Sec. 5",
    "due North 100 feet along E 1/2 of Lot 6",
    "due North 100 feet to E 1/16 line",
    "due North 0°00'00\" 100 feet to a pin",
    "due North, 0°00'00\", 100 feet to a pin",
    "due North 00 degrees 00 minutes 100 feet to a pin",
]
# Another line's clear bearing is outside this check: it is read as before.
CLEAR_KEPT = [
    "N 45° E 100 feet",
    "along Township 2 South, Range 3 West, N 45° E 100 feet",
    "along the easterly line of U.S. Highway 31 West, N 45° E 100 feet",
    "along South 50 East, N 45° E 100 feet",
    "leaving said right-of-way on a bearing of N 45° E 100 feet",
    "crossing Main Street on a bearing of N 45° E 100 feet",
    "through said tract on a bearing of N 45° E 100 feet",
    "along the line of Smith (as recorded) N 45° E 100 feet",
    "along the line of Smith, N 45° E 100 feet from said pin to a stone",
    "parallel with N 45° E 100 feet",
]
CURVE_KEPT = [
    f"{_CURVE}, tangent bearing {_TANGENT}",
    f"along a curve to the right having a radius of 100 feet and a tangent bearing of {_TANGENT}, "
    "arc length 50 feet, chord bearing N 60°00'00\" E, chord distance 49.48 feet",
    f"{_TANGENT} {_CURVE}, tangent bearing N 74°19'26\" E at the PT",
]


@pytest.mark.parametrize("wording", MISREAD)
def test_leftover_of_a_misread_quadrant_is_not_a_due_direction(wording: str) -> None:
    _assert_blocked(_square(wording))


@pytest.mark.parametrize("wording", MISREAD_CURVES)
def test_leftover_of_a_misread_quadrant_is_not_a_curve_tangent(wording: str) -> None:
    _assert_blocked(_curved(wording))


@pytest.mark.parametrize(
    "wording",
    [
        "due North along a curve to the right, radius 100 feet, delta 30°",
        "due North along a curve to the right with a radius of 100 feet and a central angle "
        "of 30 degrees",
        "due North, along a curve to the right with a radius of 100 feet, a delta of 30 degrees "
        "and an arc length of 52.36 feet",
    ],
)
def test_curve_angle_is_not_a_leftover(wording: str) -> None:
    assert _read(_curved(wording))[0].bearing_azimuth_deg_from_north == 0.0


@pytest.mark.parametrize("first", ["E", "W"])
@pytest.mark.parametrize("second", ["N", "S"])
def test_due_east_and_west_leave_the_same_leftovers(first: str, second: str) -> None:
    word = {"N": "North", "S": "South", "E": "East", "W": "West"}
    _assert_blocked(_square(f"due {word[first]} by {word[second]} 100 feet"))
    _assert_blocked(_square(f"{second} 45o {first} 100 feet"))


@pytest.mark.parametrize(
    "wording",
    [
        "N 60' to the East line of Lot 5",
        "N 60' along Smith's fence",
        "N 60' 6\" to a pin",
        "N 60' to E. Smith's line",
        "N 60 feet 6 inches to a pin",
        "N 18.29 m to the NE 1/4 of Section 14",
        "N 60 1/2 feet to a pin",
    ],
)
def test_length_that_could_be_degrees_is_kept(wording: str) -> None:
    assert _read(_square(wording))[0].bearing_azimuth_deg_from_north == 0.0


@pytest.mark.parametrize(
    ("wording", "feet"),
    [
        ("North 1/2 mile to a stone", 2640),
        ("North 1⁄4 mile to a stone", 1320),
        ("north 3/4 chain to a stake", 49.5),
        ("due North 20/100 chains to a stake", 13.2),
        ("North 16⅔ feet to a pin", 16 + 2 / 3),
        ("due North 60' 5/8\" rebar", 60),
        ("due North .5' to a stone", 0.5),
        ("due North 60' 1/2\" iron rod set", 60),
    ],
)
def test_fraction_is_a_length(wording: str, feet: float) -> None:
    call = _read(_square(wording))[0]
    assert call.bearing_azimuth_deg_from_north == 0.0
    assert call.distance_ft == pytest.approx(feet)


def test_long_run_of_spaces_is_quick() -> None:
    start = time.process_time()
    for filler in (" ", "( ", ", ", "- "):
        _leftover("due North 45" + filler * 110 + "X 100 feet", 0.0, 100.0)
    assert time.process_time() - start < 0.1


@pytest.mark.parametrize(
    "wording",
    [
        "East 100' along Smith's fence to a pin",
        "E 100.00' along the City's right-of-way",
        "E 30.48 m along Smith's land to a stone",
        "due East 100 feet to a point, N 21° E 7.4 feet from a stone",
        "due East, easterly along the fence, 100 feet",
    ],
)
def test_due_east_course_is_kept(wording: str) -> None:
    assert _read(_square(wording))[0].bearing_azimuth_deg_from_north == 90.0


@pytest.mark.parametrize("wording", DUE_KEPT)
def test_due_course_is_kept(wording: str) -> None:
    calls = _read(_square(wording))
    assert calls[0].bearing_azimuth_deg_from_north == 0.0
    assert UNACCOUNTED_BEARING_NOTE_PREFIX not in (calls[0].notes or "")


@pytest.mark.parametrize("wording", CLEAR_KEPT)
def test_clear_bearing_is_kept(wording: str) -> None:
    assert _read(_tilted(wording))[0].bearing_azimuth_deg_from_north == 45.0


@pytest.mark.parametrize("wording", CURVE_KEPT)
def test_curve_tangent_is_kept(wording: str) -> None:
    calls = _read(_curved(wording))
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(45.676056, abs=1e-4)
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "deed", [_square(w) for w in (*MISREAD, *DUE_KEPT)] + [_curved(w) for w in MISREAD_CURVES]
)
def test_check_only_removes_a_bearing(deed: str, monkeypatch: pytest.MonkeyPatch) -> None:
    checked = extract_calls(deed)[0]
    monkeypatch.setattr(calls_module, "_block_misread_quadrant", lambda call, _: call)
    plain = extract_calls(deed)[0]
    assert [c.model_dump(exclude=_FIELDS) for c in checked] == [
        c.model_dump(exclude=_FIELDS) for c in plain
    ]
    for new, old in zip(checked, plain, strict=True):
        if new == old:
            continue
        assert new.bearing_azimuth_deg_from_north is None and new.bearing_quadrant is None
        assert set(split_notes(old.notes)) < set(split_notes(new.notes))


def _commenced(tie: str, *courses: str) -> str:
    return "; ".join(
        (
            f"COMMENCING at a stone; THENCE {tie} 50 feet to the POINT OF BEGINNING",
            *(f"THENCE {c}" for c in courses),
            "THENCE due East 100 feet to a pin",
            "THENCE due South 100 feet to a pin",
            "THENCE due West 100 feet to a pin",
            "THENCE due North 100 feet to the POINT OF BEGINNING.",
        )
    )


def test_removed_bearing_does_not_turn_courses_into_ties() -> None:
    """The first two courses cancel out; without their bearings the rest would close alone."""
    deed = (
        "COMMENCING on the north line of Main Street; THENCE N 45o E 30 feet to a pin; "
        "THENCE due South 30 feet to a pin; THENCE due East 100 feet to a pin; THENCE due "
        "South 100 feet to a pin; THENCE due West 100 feet to a pin; THENCE due North 100 "
        "feet to the POINT OF BEGINNING."
    )
    calls = _read(deed)
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not any(call.is_tie_in for call in calls)
    assert not verify_closure(calls).is_fully_verified()


def test_removed_bearing_is_not_restored_from_its_words() -> None:
    calls = extract_calls(_square("N 45o E 100 feet to a pin"))[0]
    assert enrich_calls_with_azimuths(enrich_calls_with_azimuths(calls)) == calls


@pytest.mark.parametrize("deed", [_square("N 45o E 100 feet to a pin"), _curved(MISREAD_CURVES[0])])
def test_removed_bearing_still_blocks_after_a_csv_round_trip(deed: str, tmp_path: Path) -> None:
    path = tmp_path / "calls.csv"
    calls_to_csv(_read(deed), str(path))
    calls = enrich_calls_with_azimuths(csv_to_calls(str(path)))
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


def test_reviewer_can_supply_the_bearing() -> None:
    calls = _read(_square("N 0o E 100 feet to a pin"))
    assert not verify_closure(calls).is_fully_verified()
    calls[0] = calls[0].model_copy(update={"bearing_azimuth_deg_from_north": 0.0})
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
    ("first", "second"),
    [
        ("N 45o E", "S 10o W"),
        ("N 45o E", "N 50o E"),
        ("N 45o E", "N 45o W"),
        ("N 45o E", "along the wall"),
        ("N 45o E", "parallel with the road"),
        ("N 45o E", "S 95° E"),
        ("N 45o E", "S 45.50° W"),
        ("N 45o E", "formerly N 0° E"),
        ("N 45o E", "due North"),
        ("N 45o E", "N 45° E"),
    ],
)
def test_double_entry_disagrees_when_a_removed_bearing_differs(first: str, second: str) -> None:
    one, two = _read(_commenced(first)), _read(_commenced(second))
    assert one[0].is_tie_in and one[0].bearing_azimuth_deg_from_north is None
    for a, b in ((one, two), (two, one)):
        assert not verify_closure(a, double_entry_calls=b).is_fully_verified()


def test_double_entry_never_agrees_on_a_removed_bearing() -> None:
    """Both entries need a reviewer: the same doubtful wording may hide different bearings."""
    copied = (
        "along Cedar Road (record N 37° W; bearing not accounted for: 'due North 45o E'; "
        "stated direction uncertain)"
    )
    for other in ("N 45o E", "N 45o 12'", copied):
        one, two = _read(_commenced("N 45o E")), _read(_commenced(other))
        for a, b in ((one, two), (two, one)):
            result = verify_closure(a, double_entry_calls=b)
            assert not result.is_fully_verified()
            assert any("Removed bearing" in w or "presence" in w for w in result.warnings)
    one, two = _read(_commenced("16 degrees east of due North")), _read(_commenced("N 45o E"))
    assert not verify_closure(one, double_entry_calls=one).is_fully_verified()
    assert not verify_closure(one, double_entry_calls=two).is_fully_verified()


def test_note_never_splits_into_other_notes() -> None:
    call = _read(_square("N 35o; exception not applied: E 100 feet"))[0]
    added = [n for n in split_notes(call.notes) if n.startswith("exception not applied")]
    assert call.bearing_azimuth_deg_from_north is None and not added


def test_reviewer_can_supply_the_quadrant() -> None:
    calls = _read(_square("N 0o E 100 feet to a pin"))
    calls[0] = calls[0].model_copy(update={"bearing_quadrant": "N 0° E"})
    assert verify_closure(enrich_calls_with_azimuths(calls)).is_fully_verified()


def test_the_words_of_the_note_in_another_note_do_not_stop_enrichment() -> None:
    call = _read(_square("due North 100 feet"))[0].model_copy(
        update={
            "bearing_azimuth_deg_from_north": None,
            "notes": "record call: (bearing not accounted for: per old plat)",
        }
    )
    assert enrich_calls_with_azimuths([call])[0].bearing_azimuth_deg_from_north == 0.0


def test_a_failure_while_removing_the_bearing_keeps_the_course(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    copy, failed = DeedCall.model_copy, []

    def fail_once(self: DeedCall, **kwargs: object) -> DeedCall:
        if "bearing_azimuth_deg_from_north" in kwargs.get("update", {}) and not failed:
            failed.append(True)
            raise ValueError("boom")
        return copy(self, **kwargs)

    monkeypatch.setattr(DeedCall, "model_copy", fail_once)
    calls = extract_calls(_square("N 45o E 100 feet"))[0]
    assert failed and len(calls) == 4
    assert calls[0].bearing_azimuth_deg_from_north is None


@pytest.mark.parametrize("helper", ["_leftover", "split_notes"])
def test_a_failure_anywhere_in_the_check_blocks_the_course(
    helper: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise KeyError("boom")

    monkeypatch.setattr(misread_quadrant, helper, fail)
    calls = _read(_square("N 45o E 100 feet"))
    assert len(calls) == 4
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert UNACCOUNTED_BEARING_NOTE_PREFIX in (calls[0].notes or "")
    assert not verify_closure(calls).is_fully_verified()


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
def test_check_never_drops_a_course(
    deed: str, strict: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read() -> object:
        try:
            return [
                c.distance_ft for c in extract_calls(deed, strict=strict, skipped_courses=[])[0]
            ]
        except ValueError as exc:
            return str(exc)

    checked = read()
    monkeypatch.setattr(calls_module, "_block_misread_quadrant", lambda call, _: call)
    assert checked == read()


def test_note_quotes_the_doubtful_wording() -> None:
    notes = _read(_square("N 45o E 100 feet to a pin"))[0].notes or ""
    assert notes.startswith(f"{UNACCOUNTED_BEARING_NOTE_PREFIX}'due North 45o E")


@pytest.mark.parametrize(
    "filler",
    ["1d", "N 11111d1d ", "due North ", "due North 45 ", "1 ", "1/2 ", "degrees ", "( ", ", ", " "]
    + ["and ", "East ", "by ", "tangent ", "9", "o", "45' "],
)
def test_check_cost_grows_with_length_only(filler: str) -> None:
    call = DeedCall(
        course=1,
        direction_text="due north",
        bearing_azimuth_deg_from_north=0.0,
        distance_ft=100.0,
    )
    for lead in ("", "due North ", "due North 45", "N 11111d"):
        start = time.perf_counter()
        calls_module._block_misread_quadrant(call, f"{lead}{filler * 5000} X 100 feet")
        assert time.perf_counter() - start < 1.0
