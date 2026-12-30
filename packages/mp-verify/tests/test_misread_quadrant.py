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
    "due North on 45 degrees East 100 feet",
    "due North at forty-five degrees East 100 feet",
    "due North on a bearing of 45° E 100 feet",
    "due North (45 degrees East) 100 feet",
    "due North along a line 15° East of North 100 feet",
    "due North 50' & E 100' to a pin",
    "due North along the wall, East 100 feet",
    "due North to a stone and East 100 feet",
    "100 feet due North, by East, to a pin",
    "100 feet due North, NE, to a pin",
    "100 feet due North, forty-five degrees East, to a pin",
    "10 degrees east of due North 100 feet",
    "due North to a stone and N 45o E 100 feet",
    "along the line of Smith which line bears N 0° E 200 feet, proceeding N 45o E 100 feet",
]
MISREAD_CURVES = [
    "N 45o E, along a curve to the right with a radius of 100 feet and an arc length of 50 feet",
    "due North by 3 points East, along a curve to the right with a radius of 100 feet "
    "and an arc length of 50 feet",
    "due North (45 degrees East), along a curve to the right with a radius of 100 feet "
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


def test_double_entry_agrees_on_the_same_removed_wording() -> None:
    one, two = _read(_commenced("N 45o E")), _read(_commenced("N  45o  E"))
    assert verify_closure(one, double_entry_calls=two).is_fully_verified()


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
    notes = _read(_square("N 45o E 100 feet to a pin"))[0].notes
    assert notes == f"{UNACCOUNTED_BEARING_NOTE_PREFIX}'due North 45o E'"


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
