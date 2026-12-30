"""A straight course never takes its bearing from another line (ADR 0013)."""

import pytest
from mp_export import calls_to_csv, csv_to_calls
from mp_models import DeedCall
from mp_parse import enrich_calls_with_azimuths, extract_calls
from mp_verify import verify_closure

from metesparser import CallExtractor

BORROWED_NOTE = "tie, adjoiner or reference bearing not used as course bearing: "
# Each figure closes only when its first course runs as named.
FIGURES = {
    "north": (
        "BEGINNING at a pin; THENCE {course}; THENCE due East 100 feet; "
        "THENCE due South 100 feet; THENCE due West 100 feet to the POINT OF BEGINNING."
    ),
    "N 45 E": (
        "BEGINNING at a pin; THENCE {course}; THENCE S 45° E 100 feet; "
        "THENCE S 45° W 100 feet; THENCE N 45° W 100 feet to the POINT OF BEGINNING."
    ),
    "S 45 E": (
        "BEGINNING at a pin; THENCE {course}; THENCE S 45° W 100 feet; "
        "THENCE N 45° W 100 feet; THENCE N 45° E 100 feet to the POINT OF BEGINNING."
    ),
    "S 10 W": (
        "BEGINNING at a pin; THENCE {course}; THENCE S 80° E 100 feet; "
        "THENCE N 10° E 100 feet; THENCE N 80° W 100 feet to the POINT OF BEGINNING."
    ),
    "N 45 30 E": (
        "BEGINNING at a pin; THENCE {course}; THENCE S 44°30' E 100 feet; "
        "THENCE S 45°30' W 100 feet; THENCE N 44°30' W 100 feet to the POINT OF BEGINNING."
    ),
}


def _package(text: str) -> list[DeedCall]:
    calls, _tracts = extract_calls(text)
    return enrich_calls_with_azimuths(calls)


def _monolith(text: str) -> list[DeedCall]:
    return CallExtractor().extract_calls(text)


PARSERS = pytest.mark.parametrize("parse", [_package, _monolith], ids=["package", "monolith"])


def _calls(course: str, figure: str = "N 45 E") -> list[DeedCall]:
    return _package(FIGURES[figure].format(course=course))


def _verifies(course: str, figure: str) -> bool:
    return verify_closure(_calls(course, figure)).is_fully_verified()


# --- Fail-opens: a bearing taken from another line -------------------------------------


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "parallel with N 45° E, S 45° E 100 feet to a pin",
        "parallel to N 45° E, S 45° E 100 feet to a pin",
        "at right angles to N 45° E, S 45° E 100 feet to a pin",
        "at right angles to the last course which bears N 45° E, S 45° E 100 feet to a pin",
        "along the south line of Smith which bears N 45° E, S 45° E 100 feet to a pin",
        "along the southerly line of lands of Smith, which bears N 45° E, S 45° E 100 feet",
        "along said north line of Smith bearing N 45° E 300 feet, S 45° E 100 feet to a pin",
    ],
)
def test_the_course_keeps_its_own_bearing_beside_a_reference_line(parse, course):
    call = parse(FIGURES["S 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(135.0)
    assert call.distance_ft == pytest.approx(100.0)
    assert _verifies(course, "S 45 E")
    assert not _verifies(course, "N 45 E")


@PARSERS
def test_an_adjoiner_line_that_which_bears_does_not_replace_the_stated_bearing(parse):
    course = "along the south line of Smith which bears S 10° E, N 45° E 100 feet to a pin"
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45.0)
    assert call.direction_text == "N 45° E"
    assert BORROWED_NOTE not in (call.notes or "")


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "Northeasterly 100 feet to a pin, said pin being N 45° E 100 feet from a stone",
        "Northeasterly 100 feet to a pin, said pin being N 45° E of a stone",
        "northeasterly 100 feet to a pin distant N 45° E 20 feet from a stone",
        "Northeasterly 100 feet to a point in the line of Smith, which line bears N 45° E",
    ],
)
def test_a_cardinal_only_course_stays_cardinal_only_beside_a_tie_or_adjoiner(parse, course):
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert call.bearing_quadrant is None
    assert call.direction_text == "northeasterly"
    assert call.distance_ft == pytest.approx(100.0)
    notes = call.notes or ""
    assert "incomplete bearing - cardinal only" in notes
    assert BORROWED_NOTE in notes
    assert not _verifies(course, "N 45 E")


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "100 feet to a pin, said pin being N 45° E 20 feet from a stone",
        "100 feet to a pin in the line of Smith, which line bears N 45° E",
        "100 feet to the south line of Smith which bears N 45° E",
        # A second bearing left once the tie is removed may be another tie the parser
        # does not recognise, so it never stands in for the course bearing.
        "100 feet to a pin being N 45° E 20 feet from a stone, an oak standing N 45° E thereof",
        "to a pin being N 30° E 2 feet from a stone, 100 feet N 45° E",
        "100 feet to a pin, said pin being due North 20 feet from a stone",
    ],
)
def test_a_course_without_a_bearing_does_not_borrow_one(parse, course):
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert call.bearing_quadrant is None
    assert call.distance_ft == pytest.approx(100.0)
    assert BORROWED_NOTE in (call.notes or "")
    assert not _verifies(course, "N 45 E")


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "perpendicular to N 45° E 100 feet",
        "at right angles to N 45° E 100 feet",
        "at right angles with N 45° E 100 feet to a pin",
        "parallel with N 45° E 100 feet to a pin",
        "parallel with a line bearing N 45° E 100 feet to a pin",
    ],
)
def test_a_reference_line_bearing_is_not_the_course_bearing(parse, course):
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert call.bearing_quadrant is None
    assert call.distance_ft == pytest.approx(100.0)
    assert BORROWED_NOTE + '"N 45° E"' in (call.notes or "") or (
        BORROWED_NOTE + "'N 45° E'" in (call.notes or "")
    )
    assert not _verifies(course, "N 45 E")


@PARSERS
def test_a_reference_line_leaves_the_course_cardinal_only(parse):
    course = "Northwesterly at right angles to N 45° E 100 feet to a pin"
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert call.direction_text == "northwesterly"
    assert "incomplete bearing - cardinal only" in (call.notes or "")


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "Northeasterly formerly N 45° E 100 feet to a pin",
        "Northeasterly, formerly N 45° E, 100 feet to a pin",
        "Northeasterly 100 feet, formerly N 45° E, to a pin",
    ],
)
def test_an_unbracketed_formerly_bearing_is_a_record_call(parse, course):
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert call.direction_text == "northeasterly"
    assert call.distance_ft == pytest.approx(100.0)
    notes = call.notes or ""
    assert "incomplete bearing - cardinal only" in notes
    assert "record call: formerly N 45° E" in notes
    assert not _verifies(course, "N 45 E")


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "Northeasterly per deed N 45° E 100 feet to a pin",
        "Northeasterly 100 feet formerly N 45° E 99 feet to a pin",
    ],
)
def test_a_course_with_an_unclear_length_beside_a_record_bearing_is_rejected(parse, course):
    with pytest.raises(ValueError, match="course distance|course length ambiguous"):
        parse(FIGURES["N 45 E"].format(course=course))


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "N 45° E, formerly N 44° E, 100 feet to a pin",
        "N 45° E formerly N 44° E 100 feet to a pin",
        "N 45° E 100 feet, formerly N 44° E 99 feet, to a pin",
    ],
)
def test_the_course_keeps_its_bearing_and_length_beside_a_formerly_bearing(parse, course):
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45.0)
    assert call.distance_ft == pytest.approx(100.0)
    assert "record call: formerly N 44° E" in (call.notes or "")
    assert _verifies(course, "N 45 E")


@PARSERS
def test_a_formerly_bearing_beside_the_course_bearing_is_a_record_call(parse):
    course = "S 45° E 100 feet (formerly N 45° E) to a pin"
    call = parse(FIGURES["S 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(135.0)


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "along lands now or formerly N 45° E 100 feet to a pin",
        "Northeasterly along lands now or  formerly N 45° E 100 feet to a pin",
        "Northeasterly along lands now and formerly N 45° E 100 feet to a pin",
        "along lands of Smith, now or formerly, N 45° E 100 feet to a pin",
        "along lands now or formerly of Smith N 45° E 100 feet to a pin",
        "along lands of Smith (formerly Jones) N 45° E 100 feet to a pin",
    ],
)
def test_now_or_formerly_is_an_owner_recital_not_a_record_label(parse, course):
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45.0)
    assert call.distance_ft == pytest.approx(100.0)
    assert "record call" not in (call.notes or "")


def test_a_borrowed_bearing_note_still_blocks_after_a_csv_round_trip(tmp_path):
    path = tmp_path / "calls.csv"
    course = "Northeasterly 100 feet to a pin, said pin being N 45° E 100 feet from a stone"
    calls_to_csv(_calls(course), str(path))
    restored = csv_to_calls(str(path))
    assert restored[0].bearing_azimuth_deg_from_north is None
    assert BORROWED_NOTE in (restored[0].notes or "")
    assert restored[1].notes is None
    assert not verify_closure(restored).is_fully_verified()


# --- Over-blocks: the course's own bearing is clearly stated ---------------------------


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "along the line of Smith bearing S 10° W 100 feet to a pin",
        "along the line of Smith S 10° W 100 feet to a pin",
        "along the westerly line of lands of Smith, which bears S 10° W 100 feet to a pin",
        "southerly along said line of Smith bearing S 10° W 100 feet to a pin",
        "on the westerly line of Smith bearing S 10° W 100 feet to a pin",
        "100 feet along the line of Smith which line bears S 10° W to a stone",
        "100 feet along said line, which line runs S 10° W, to a stone",
    ],
)
def test_the_bearing_of_the_line_a_course_runs_along_is_its_bearing(parse, course):
    call = parse(FIGURES["S 10 W"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(190.0)
    assert call.distance_ft == pytest.approx(100.0)
    assert BORROWED_NOTE not in (call.notes or "")
    assert _verifies(course, "S 10 W")


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        # The point is on the line; the course is not said to run along it.
        "50 feet to a point in the line of Smith bearing S 10° W 100 feet",
        # The course states its own length, so the line's length is not the course's.
        "50 feet along the line of Smith bearing S 10° W 100 feet to a pin",
    ],
)
def test_an_adjoiner_line_bearing_is_not_borrowed_by_a_course_with_its_own_length(parse, course):
    call = parse(FIGURES["S 10 W"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert call.distance_ft == pytest.approx(50.0)
    assert BORROWED_NOTE in (call.notes or "")


@PARSERS
@pytest.mark.parametrize(
    ("course", "azimuth"),
    [
        ("N 45°30ʹ E 100 feet", 45.5),
        ("N 45°30′ E 100 feet", 45.5),
        ("N 45°30ʹ00ʺ E 100 feet", 45.5),
        ("N 45°30ʹ00ʹʹ E 100 feet", 45.5),
        ("N 45°29ʹ60ʺ E 100 feet", None),
        ("N 45º30ʹ E 100 feet to a pin", 45.5),
    ],
)
def test_modifier_letter_primes_are_minute_and_second_marks(parse, course, azimuth):
    call = parse(FIGURES["N 45 30 E"].format(course=course))[0]
    if azimuth is None:
        assert call.bearing_azimuth_deg_from_north is None
        return
    assert call.bearing_azimuth_deg_from_north == pytest.approx(azimuth)
    assert call.direction_text.startswith("N 45°30'")
    assert _verifies(course, "N 45 30 E")


# --- Unchanged: a course that states its bearing keeps it beside a tie ------------------


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "N 45° E 100 feet to a pin, said pin being N 45° E 20 feet from a stone",
        "N 45° E 100 feet to a pin, said pin being S 10° W 20 feet from a stone",
        "100 feet N 45° E to a pin, said pin being N 45° E 20 feet from a stone",
        "N 45° E 100 feet to a point in the line of Smith, which line bears S 10° W",
        "parallel with the last course, N 45° E 100 feet to a pin",
        "at right angles to the last described line N 45° E 100 feet to a pin",
        "N 45° E parallel with Main Street 100 feet to a pin",
        "N 45° E, parallel with and 50 feet from the line of Smith, 100 feet to a pin",
    ],
)
def test_a_stated_course_bearing_is_kept(parse, course):
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45.0)
    assert call.distance_ft == pytest.approx(100.0)
    assert BORROWED_NOTE not in (call.notes or "")
    assert _verifies(course, "N 45 E")


@PARSERS
def test_a_compass_word_against_the_line_bearing_keeps_the_course_rejected(parse):
    course = "Northerly along the line of Smith bearing S 10° W 100 feet"
    with pytest.raises(ValueError, match="Missing boundary course distance"):
        parse(FIGURES["S 10 W"].format(course=course))
    course = "along the line of Smith bearing S 10° W, in a northeasterly direction 100 feet"
    with pytest.raises(ValueError, match="Missing boundary course distance"):
        parse(FIGURES["S 10 W"].format(course=course))


@PARSERS
@pytest.mark.parametrize(
    ("tail", "azimuth"),
    [
        (", parallel with N 45° E", 45.0),
        (" to a point on the south line of Smith which bears N 45° E", 45.0),
        (", tangent to the southerly line of Main Street, which bears N 45° E", 45.0),
        # ADR 0010: the wording main already classified as an adjoining line.
        (" along the line of Smith bearing N 45° E 100 feet", None),
    ],
)
def test_a_curve_reads_its_tangent_as_before(parse, tail, azimuth):
    course = "along a curve to the right having a radius of 100 feet, an arc length of 50 feet"
    call = parse(FIGURES["N 45 E"].format(course=course + tail))[0]
    assert call.bearing_azimuth_deg_from_north == azimuth
    assert call.distance_ft == pytest.approx(50.0)


@PARSERS
def test_a_formerly_bearing_on_a_curve_is_read_as_before(parse):
    course = (
        "northeasterly along a curve to the right having a radius of 100 feet "
        "an arc length of 50 feet, formerly N 45° E"
    )
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45.0)
    assert "record call" not in (call.notes or "")


@PARSERS
def test_a_curve_keeps_its_labelled_tangent(parse):
    course = (
        "along a curve to the right having a radius of 100 feet an arc length of 50 feet, "
        "the tangent of which bears N 45° E"
    )
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(45.0)


# --- Review findings (PR #107) ----------------------------------------------------------


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "Northwards along the line of Smith bearing S 10° W 100 feet",
        "North-easterly along the line of Smith bearing S 10° W 100 feet",
        "North Easterly along the line of Smith bearing S 10° W 100 feet",
        "South Westerly along the line of Smith bearing N 80° W 100 feet",
        "in a north-easterly direction along the line of Smith bearing S 10° W 100 feet",
    ],
)
def test_any_spelling_of_a_contradicting_compass_word_keeps_the_course_rejected(parse, course):
    with pytest.raises(ValueError, match="Missing boundary course distance"):
        parse(FIGURES["S 10 W"].format(course=course))


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "South Westerly along the line of Smith bearing S 10° W 100 feet",
        "South-westerly along the line of Smith bearing S 10° W 100 feet",
        "Southwards along the line of Smith bearing S 10° W 100 feet",
    ],
)
def test_an_agreeing_compass_word_in_any_spelling_lets_the_line_be_run(parse, course):
    call = parse(FIGURES["S 10 W"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(190.0)
    assert call.distance_ft == pytest.approx(100.0)


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "at right angles to N 45° E 100 feet to a pin S 45° E 20 feet from an oak",
        "parallel with N 45° E 100 feet to a pin N 45° E 20 feet from an oak",
    ],
)
def test_a_tie_after_a_reference_bearing_is_not_the_course(parse, course):
    call = parse(FIGURES["S 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert call.distance_ft == pytest.approx(100.0)
    assert BORROWED_NOTE in (call.notes or "")
    assert not _verifies(course, "S 45 E")
    assert not _verifies(course, "N 45 E")


@PARSERS
@pytest.mark.parametrize(
    ("course", "direction"),
    [
        (
            "North Easterly 100 feet to a pin, said pin being N 45° E 20 feet from a stone",
            "northeasterly",
        ),
        (
            "North-Easterly 100 feet to a pin, said pin being N 45° E 20 feet from a stone",
            "northeasterly",
        ),
        (
            "in a north easterly direction 100 feet to a pin being N 45° E 20 feet from a stone",
            "northeasterly",
        ),
    ],
)
def test_a_two_word_compass_direction_is_kept_whole(parse, course, direction):
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert call.direction_text == direction
    assert "incomplete bearing - cardinal only" in (call.notes or "")


@PARSERS
@pytest.mark.parametrize("kind", ["property", "division", "dividing", "boundary", "right-of-way"])
def test_the_side_of_a_named_line_is_not_the_course_direction(parse, kind):
    course = f"50 feet to a point in the southerly {kind} line of Smith which bears N 80° E"
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.direction_text != "southerly"
    assert "cardinal only" not in (call.notes or "")
    assert call.distance_ft == pytest.approx(50.0)
    assert call.bearing_azimuth_deg_from_north is None
    assert BORROWED_NOTE in (call.notes or "")


@PARSERS
@pytest.mark.parametrize(
    "course",
    [
        "along the westerly division line of Smith bearing S 10° W 100 feet",
        "along the westerly property line of Smith bearing S 10° W 100 feet to a pin",
        "along and with the west line of Smith bearing S 10° W 100 feet",
        "with and along the west line of Smith bearing S 10° W 100 feet",
        "along the westerly line of Smith bearing S 10° W 100 feet to a pin, "
        "said pin being S 80° E 2 feet from a stone",
        "along the line of Smith bearing S 10° W 100 feet to a pin, "
        "said pin being S 80° E 2 feet from a stone",
        "S 10° W, along the westerly line of Smith which bears S 10° W, 100 feet",
        "S 10° W along the westerly line of Smith which bears S 10° W 100 feet to a pin",
        "S 10° W to the south line of Jones bearing N 80° W 100 feet",
    ],
)
def test_courses_main_read_along_a_named_line_are_still_read(parse, course):
    call = parse(FIGURES["S 10 W"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north == pytest.approx(190.0)
    assert call.distance_ft == pytest.approx(100.0)
    assert BORROWED_NOTE not in (call.notes or "")
    assert _verifies(course, "S 10 W")


@PARSERS
def test_a_reference_line_length_is_never_the_course_length(parse):
    course = "parallel with a line bearing N 45° E 300 feet, S 45° E 100 feet to a pin"
    try:
        call = parse(FIGURES["S 45 E"].format(course=course))[0]
    except ValueError:
        return
    assert call.distance_ft == pytest.approx(100.0)
    assert call.bearing_azimuth_deg_from_north in (None, pytest.approx(135.0))


@PARSERS
def test_a_comma_before_the_named_lines_bearing_does_not_make_it_the_course(parse):
    course = "100 feet to a point on the south line of Jones, bearing N 80° E"
    call = parse(FIGURES["N 45 E"].format(course=course))[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert BORROWED_NOTE in (call.notes or "")
    run = "along the west line of Smith, bearing S 10° W 100 feet"
    assert parse(FIGURES["S 10 W"].format(course=run))[0].bearing_azimuth_deg_from_north == 190.0
