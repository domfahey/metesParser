"""A due cardinal direction is read only when the deed states it as the course's own.

Three ways text could become "due North" (azimuth 0) without saying so:

- a quadrant bearing the parser cannot read ("N 45o E", "N 45 1/2 degrees E") was
  rewritten to "due North 45 ..." because the number was taken for a distance;
- a compound direction ("due North East", "due north by east") was cut to "due North";
- a phrase locating the end point ("to a point due North of a stone") was taken as
  the course's direction.

Each must leave the azimuth empty, so a parcel built on it cannot verify. Courses that
do state a due direction keep it.
"""

from __future__ import annotations

import pytest
from mp_models import DeedCall
from mp_parse import enrich_calls_with_azimuths, extract_calls
from mp_verify import verify_closure

from metesparser import CallExtractor


def _package(text: str) -> list[DeedCall]:
    calls, _ = extract_calls(text)
    return enrich_calls_with_azimuths(calls)


def _azimuths(text: str) -> list[float | None]:
    package = [c.bearing_azimuth_deg_from_north for c in _package(text)]
    monolith = [
        c.bearing_azimuth_deg_from_north
        for c in CallExtractor.enrich_calls_with_azimuths(CallExtractor.extract_calls(text))
    ]
    assert package == monolith
    return package


def _square(first_course: str) -> str:
    return (
        f"BEGINNING at a pin; THENCE {first_course}; THENCE due East 100 feet; "
        "THENCE due South 100 feet; THENCE due West 100 feet to the POINT OF BEGINNING."
    )


def _first_course_not_due(first_course: str) -> None:
    """The square's first course gets no azimuth (or is not read) and nothing verifies."""
    text = _square(first_course)
    try:
        calls = _package(text)
    except ValueError:
        return  # strict parsing rejects the course: nothing is invented
    assert calls[0].bearing_azimuth_deg_from_north is None, calls[0]
    assert not verify_closure(calls).is_fully_verified()
    monolith = CallExtractor.enrich_calls_with_azimuths(CallExtractor.extract_calls(text))
    assert monolith[0].bearing_azimuth_deg_from_north is None


# Quadrant bearings whose degree mark, fraction or separator the parser cannot read.
UNREAD_QUADRANTS = [
    "N 45o E 100 feet",
    "N 45 and 30 minutes E 100 feet to a pin",
    "N 45 and 1/2 E 100 feet",
    "N 45 and one-half E 100 feet",
    "N 45 and a half degrees E 100 feet",
    "N 45 and thirty minutes E 100 feet",
    "N 45 and 30 seconds W 100 feet",
    "N 45 and 30 min. 15 sec. E 100 feet",
    "N 45 more or less E 100 feet",
    "N 45, more or less, East 100 feet",
    "N 45O E 100 feet",
    "N 45 o E 100 feet",
    "N 45, E 100 feet",
    "N 45◦ E 100 feet",
    "N 45∘ E 100 feet",
    "N 45∘30' E 100 feet",
    "N 45· E 100 feet",
    "N 45•30' E 100 feet",
    "N 45 1/2 degrees E 100 feet",
    "N 45 1/2 E 100 feet",
    "N 22½° E 100 feet",
    "N 22½ E 100 feet",
    "N 45:30 E 100 feet",
    "N 45:30:15 E 100 feet",
    "N 45–30 E 100 feet",
    "N 45—30—00 E 100 feet",
    "N 45−30 E 100 feet",
    "N 45/30 E 100 feet",
    "N 10*30' 100 feet",  # E/W lost
    "S 10o30' 100 feet",  # E/W lost
    "N 45 30 E 100 feet",
    "North 45o East 100 feet",
    "N 45o E\n100 feet",
    "N 45" + "." * 60 + " E 100 feet",  # garble longer than any fixed look-ahead
    # A minute mark misread for the degree mark: the mark is not a foot length.
    "N 45' 30 E 100 feet",
    "N 45'30 W 100 feet",
    "N 45′ 30 E 100 feet",
    "N 45'\n30 E 100 feet",
    "N 45' 30' E 100 feet",
    "N 45' 30' 00\" E 100 feet",
    "N 45' 30 East 100 feet",
    "N 45' 30 min. E 100 feet",
    "N 45' 30° E 100 feet",
    "N 45'. E 100 feet",
    "N 45'- E 100 feet",
    "N 45' Easterly 100 feet",
    "N 45', E 100 feet",
    "N 45' and E 100 feet",
    "N 45' 100 feet",
    "N 45' to E 100 feet",
    "N 45, more E 100 feet",
    "N 45 to E 100 feet",
    "N 45; E 100 feet",
    "N 45') E 100 feet",
    "N 45 and 30 E 100 feet",
    "N 45' and 30' E 100 feet",
    "N 1m.1 E 100 feet",  # "m" is a minutes mark here, not metres
    "N 45 m 30 s E 100 feet",
    "N 45' 30\" E 100 feet",  # minutes and seconds, not feet and inches
    "N 45' 30 inches E 100 feet",
    "N 45 feet E 100 feet",
    "N 45' 30\" to E 100 feet",
    "N 45' 30\"; E 100 feet",
]

# A compound direction is not the due direction it starts with.
COMPOUND_DUE = [
    "due North East 100 feet",
    "due north-east 100 feet",
    "due North-East 100 feet",
    "due N.E. 100 feet",
    "due N E 100 feet",
    "due north by east 100 feet",
    "due north-northeast 100 feet",
    "due North 45o E 100 feet",  # a bearing in degrees follows, unread
    "due North/East 100 feet",
    "due North–East 100 feet",
    "due North & East 100 feet",
    "due North and East 100 feet",
    "due North (East) 100 feet",
    "due North, 45 degrees East, 100 feet",
    "due North about 45 degrees East 100 feet",
    "due N. 45 E. 100 feet",
    "10 degrees east of due North 100 feet",
    "deflecting 45 degrees from due North 100 feet",
    "northeasterly, not due North, 100 feet",
    "due North: East 100 feet",
    "due North + East 100 feet",
    "due North E/ly 100 feet",
    "due North N/E 100 feet",
    "due North, East 100 feet",
    "due North, E. 100 feet",
    "due North or East 100 feet",
    "due North then East 100 feet",
    "due Northeastern 100 feet",
]

# The due direction locates the end point (or another line), not this course.
RELATIVE_DUE = [
    "100 feet to a point due North of a stone",
    "100 feet to a point due North",
    "100 feet to a point due North, of a stone",
    "100 feet to a point due North and 20 feet from a stone",
    "100 feet to a point due north 20 feet from a stone",
    "100 feet to a point due N. of a stone",
    "due north-northeast by Elm Street 100 feet",
    "100 feet to a point lying due North therefrom",
    "100 feet to a point due North thereof",
    "100 feet to a stake 20 feet due North of the corner",
    "at right angles to due East 100 feet",
    "parallel to a line running due North 100 feet",
    "from a point due North of the oak, 100 feet",
    "along land situate due North of the road, 100 feet",
    "unto a point due North of a stone, 100 feet",
    "toward a stake due North of the oak, 100 feet",
    "along Due North Drive 100 feet",
    "along Due North Trail 100 feet",
    "along Due North Parkway 100 feet",
    "unto a point due North 100 feet",
    "100 feet to another point due North",
    "deflecting from a line due North 100 feet",
    "at right angles to a line due North 100 feet",
    "perpendicular to the line running due North 100 feet",
    "parallel with the line which runs due North 100 feet",
    "measured from the meridian due North 100 feet",
    "making an angle of 45 degrees with due North 100 feet",
    "10 degrees east of a bearing of due North 100 feet",
    "parallel with a bearing of due North 100 feet",
    "parallel with a bearing due North 100 feet",
    "parallel to a direction due North 100 feet",
    "at right angles to a bearing due North 100 feet",
    "10 degrees east of a bearing due North 100 feet",
    "45 degrees from a direction due North 100 feet",
    "at an angle of 45 degrees with a bearing of due North 100 feet",
    "at right angles to a bearing of due North 100 feet",
    "turning at right angles to a course of due North 100 feet",
    "turning perpendicular to a course due North 100 feet",
    "due North turning through an angle of 45 degrees 100 feet",
    "variation from a course of due North 100 feet",
    "due North, delta 45 degrees East 100 feet",
    "due North a central angle of 45 degrees East 100 feet",
]


@pytest.mark.parametrize("first_course", UNREAD_QUADRANTS + COMPOUND_DUE + RELATIVE_DUE)
def test_unstated_due_direction_gives_no_azimuth_and_does_not_verify(first_course: str) -> None:
    _first_course_not_due(first_course)


@pytest.mark.parametrize(
    ("course", "azimuth"),
    [
        ("THENCE S 289.81 feet to a pin", 180.0),
        ("THENCE N 1,289.81 feet to a pin", 0.0),
        ("THENCE S 100' to a pin", 180.0),
        ("THENCE S 100.5 ft. to a pin", 180.0),
        ("THENCE S 100-1/2 feet to a pin", 180.0),
        ("THENCE S 100 1/2 feet to a pin", 180.0),
        ("THENCE S 100½ feet to a pin", 180.0),
        ("THENCE North 3 chains to a pin", 0.0),
        ("THENCE E 50 rods to a pin", 90.0),
        ("THENCE W 12.5 meters to a pin", 270.0),
        ("THENCE S 100 feet 6 inches to a pin", 180.0),
        ("THENCE due North 100 feet to a pin", 0.0),
        ("THENCE due North 100 feet to a point due West of the oak", 0.0),
        ("THENCE running due East from said point 100 feet to a pin", 90.0),
        ("THENCE due West from the corner 100 feet to a pin", 270.0),
        ("THENCE due South along the line of Smith 100 feet to a pin", 180.0),
        ("THENCE along the line of Smith due South 100 feet to a pin", 180.0),
        (
            "THENCE due North along a curve to the right with a radius of 100 feet, "
            "an arc length of 50 feet to a pin",
            0.0,
        ),
        ("THENCE N 45° E 100 feet to a point due North of a stone", 45.0),
        # Wording before or after the due direction that does not make it another's.
        ("THENCE along the line of land belonging to John Smith due North 100 feet", 0.0),
        ("THENCE still with the line of lands conveyed to Smith, due North 100 feet", 0.0),
        ("THENCE leaving said road and running to the rear, due North 100 feet", 0.0),
        ("THENCE to and with the line of Jones due North 100 feet", 0.0),
        ("THENCE continuing to run due North 100 feet", 0.0),
        ("THENCE turning to right due East 100 feet", 90.0),
        ("THENCE parallel with Main Street, due East 100 feet", 90.0),
        ("THENCE along a line parallel to the first course due West 100 feet", 270.0),
        ("THENCE at right angles to Main Street due East 100 feet", 90.0),
        ("THENCE at right angles, due East 100 feet", 90.0),
        ("THENCE 100 feet due North to a stake", 0.0),
        ("THENCE running 100 feet due North", 0.0),
        ("THENCE a distance of 100 feet due East", 90.0),
        ("THENCE for a distance of 100 feet, due East, to a pin", 90.0),
        ("THENCE due East by Northern Boulevard 100 feet", 90.0),
        ("THENCE due North by West Street 100 feet", 0.0),
        ("THENCE due South by Eastman's lot 100 feet", 180.0),
        ("THENCE due North by E. Smith's land 100 feet", 0.0),
        ("THENCE due North by east side of Elm Street 100 feet", 0.0),
        ("THENCE due North 100 (one hundred) feet to a pin", 0.0),
        ("THENCE S 100 (one hundred) feet along the East line of Lot 4", 180.0),
        ("THENCE S 100 (+/-) feet to a pin", 180.0),
        ("THENCE S 100' to a pin", 180.0),
        ("THENCE S 100', more or less, to a pin", 180.0),
        ("THENCE S 100'; THENCE due East 50 feet", 180.0),
        ("THENCE due North of 100 feet to a stone", 0.0),
        ("THENCE from said point due North 100 feet", 0.0),
        ("THENCE running to the rear of said stone wall, due North 100 feet", 0.0),
        ("THENCE turning to the right at the stake due North 100 feet", 0.0),
        ("THENCE along said road to the iron pipe and continuing due North 100 feet", 0.0),
        ("THENCE running to an iron pin and due North 100 feet", 0.0),
        ("THENCE from a stake next to the large oak tree due North 100 feet", 0.0),
        ("THENCE parallel to the old post road due North 100 feet", 0.0),
        ("THENCE along land conveyed to the Iron Works due North 100 feet", 0.0),
        ("THENCE due South by East Market Street 100 feet", 180.0),
        ("THENCE due West by South Orange Avenue 100 feet", 270.0),
        ("THENCE due North by West bank of the river 100 feet", 0.0),
        ("THENCE due North and E. J. Brown 100 feet", 0.0),
        ("THENCE due North 100' feet to a pin", 0.0),
        ("THENCE S 100' feet to a pin", 180.0),
        # Review of PR #105: wordings that state the course's own due direction.
        ("THENCE on a bearing of due North 100 feet to a pin", 0.0),
        ("THENCE in a direction of due North 100 feet to a pin", 0.0),
        ("THENCE with said line due North 100 feet to a pin", 0.0),
        ("THENCE with the fence due North 100 feet to a pin", 0.0),
        ("THENCE along the line of said fence due North 100 feet to a pin", 0.0),
        ("THENCE due East 100 feet W of the barn", 90.0),
        ("THENCE S 100 ft E of the barn", 180.0),
        ("THENCE due North 100 feet, E. Smith's line", 0.0),
        ("THENCE due North 100' 6\" to a pin", 0.0),
        ("THENCE S 100' 6\" to a pin", 180.0),
        ("THENCE S 100' 6 inches to a pin", 180.0),
        ("THENCE due North w/ the line of Smith 100 feet to a pin", 0.0),
        ("THENCE due North w/Smith 100 feet to a pin", 0.0),
        ("THENCE due North n/f Smith 100 feet to a pin", 0.0),
        ("THENCE with a bearing of due North 100 feet to a pin", 0.0),
        ("THENCE along a line with a bearing of due North 100 feet to a pin", 0.0),
        ("THENCE turning to a course of due North 100 feet to a pin", 0.0),
        ("THENCE turning left to a bearing of due North 100 feet to a pin", 0.0),
        ("THENCE changing to a course due North 100 feet to a pin", 0.0),
        ("THENCE deflecting to a bearing of due North 100 feet to a pin", 0.0),
        ("THENCE with a bearing due North 100 feet to a pin", 0.0),
        ("THENCE S 100' along E. Smith's land", 180.0),
        ("THENCE S 100' to W/S of road", 180.0),
        ("THENCE S 100' more or less along the West line of Smith", 180.0),
        ("THENCE S 100 feet and along the East line of Smith", 180.0),
        ("THENCE due North, East of the road, 100 feet to a pin", 0.0),
        ("THENCE due North, Easterly along the road, 100 feet to a pin", 0.0),
        ("THENCE due North, West Elm Street being the line, 100 feet to a pin", 0.0),
        ("THENCE due North, E. J. Brown's line, 100 feet to a pin", 0.0),
        ("THENCE S 10°30' W 100 feet to a pin", 190.5),
    ],
)
def test_stated_due_direction_is_still_read(course: str, azimuth: float) -> None:
    assert _azimuths(course)[0] == pytest.approx(azimuth)


@pytest.mark.parametrize(
    "curve",
    [
        "along a curve to the left, concave due North, having a radius of 100 feet and an arc "
        "length of 50 feet",
        "along a curve to the left, from a tangent bearing due North and East, radius 100 feet, "
        "arc length 50 feet",
    ],
)
def test_curve_due_phrase_that_is_not_its_tangent_gives_no_azimuth(curve: str) -> None:
    assert _package("THENCE " + curve + " to a pin")[0].bearing_azimuth_deg_from_north is None


@pytest.mark.parametrize(
    "curve",
    [
        "along a curve to the right, from a tangent bearing due North, with a central angle of "
        "30 degrees, radius 100 feet, arc length 52.36 feet",
        "due North, along a curve to the right with a delta of 30°00'00\" and a radius of 100 feet",
        "along a curve to the right, from a tangent bearing of due North, radius 100 feet, "
        "arc length 52.36 feet",
        "due North along a curve to the right through an angle of 30 degrees, radius 100 feet, "
        "arc length 52.36 feet",
        "due North along a curve to the right with an included angle of 30°, radius 100 feet, "
        "arc length 52.36 feet",
        "due North along a curve to the right with a total angle of 30°, radius 100 feet, "
        "arc length 52.36 feet",
        "due North along a curve to the right through 30 degrees, radius 100 feet, "
        "arc length 52.36 feet",
    ],
)
def test_curve_with_its_own_due_tangent_keeps_it(curve: str) -> None:
    assert _package("THENCE " + curve + " to a pin")[0].bearing_azimuth_deg_from_north == 0.0


def test_due_square_still_verifies() -> None:
    calls = _package(_square("due North 100 feet"))
    assert [c.bearing_azimuth_deg_from_north for c in calls] == [0.0, 90.0, 180.0, 270.0]
    assert verify_closure(calls).is_fully_verified()


def test_bare_cardinal_square_still_verifies() -> None:
    text = (
        "BEGINNING at a pin; THENCE N 100 feet; THENCE E 100 feet; "
        "THENCE S 100 feet; THENCE W 100 feet to the POINT OF BEGINNING."
    )
    calls = _package(text)
    assert [c.bearing_azimuth_deg_from_north for c in calls] == [0.0, 90.0, 180.0, 270.0]
    assert verify_closure(calls).is_fully_verified()


def test_relative_due_phrase_is_kept_verbatim_with_a_note() -> None:
    call = _package("THENCE 100 feet to a point due North of a stone")[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert "due north" not in {call.direction_text.lower().strip()}
    assert call.notes and "incomplete bearing" in call.notes


@pytest.mark.parametrize(
    "text",
    [
        "to a point " + "20 feet " * 2000 + "x due North",
        "to a " + "point " * 3000 + "due North",
        "to " * 5000 + "due North",
        "of the line which runs " * 1000 + "due North",
        "to a point" + " " * 20000 + "due North",
        "due North" + ".,:+|-" * 5000 + "x",
        "due North " + "1" * 20000,
        "to a point" + " " * 20000 + "x due North",
        "of the" + " " * 20000 + "x due North",
        "with the line" + " " * 20000 + "x due North",
    ],
)
def test_due_direction_patterns_do_not_backtrack(text: str) -> None:
    import time

    from mp_parse.dms_forms import extract_direction

    start = time.perf_counter()
    extract_direction(text)
    assert time.perf_counter() - start < 1.0


def test_course_length_check_does_not_backtrack_on_space_runs() -> None:
    import time

    from mp_parse.normalizer import expand_assessor_abbreviations, is_course_length

    text = "thence S 100" + " " * 20000 + "x"
    start = time.perf_counter()
    is_course_length(text, text.index("100"))
    expand_assessor_abbreviations(text)
    assert time.perf_counter() - start < 1.0


@pytest.mark.parametrize("opening", ["due North East", "due North by East", "due N.E."])
def test_unread_due_course_before_the_first_thence_is_kept(opening: str) -> None:
    """It stays in the call list with no azimuth; dropping it would hide a course."""
    text = (
        f"{opening} 100 feet THENCE due East 100 feet THENCE due South 100 feet "
        "THENCE due West 100 feet to the point of beginning"
    )
    assert _azimuths(text) == [None, 90.0, 180.0, 270.0]
    first = _package(text)[0]
    assert first.distance_ft == 100.0
    assert "incomplete bearing" in (first.notes or "")
