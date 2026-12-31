"""A length in words that only locates or describes something never hides a foot mark.

The check can only make a course ambiguous; it never changes which length is read.
"""

import copy
import itertools
import pickle

import pytest
from mp_parse import extract_calls, extract_single_call, lengths
from mp_parse.lengths import read_course_length

BEARINGS = ["N 45°00'00\" E", "N 45° E", "N 45 30' E", "due North"]
IN_DOUBT = [
    "to a pin 10 feet from the road",
    "to a stone 2 rods from the oak",
    "by a stone 10 feet of the wall",
    "to a road at a distance of 10 feet",
    "to a wall 10 feet long",
    "to a pin 10 feet outside the wall",
    "to a pin 10 feet +/- from the road",
    "to a pin 10 feet away from the road",
    "to a pin 10 feet, more or less, from the road",
    "to a pin 10 feet beyond the wall",
    "to a pin 10 feet, more or less, of the wall",
    "to a pin 10 feet clear of the wall",
    "to a pin 10 feet upstream of the bridge",
    "to a pin 10 feet due north of the wall",
    "to a pin 10 feet N. of the wall",
    "to a pin 10 feet east side of the road",
    "to a pin 10 feet (more or less) of the wall",
    "to a pin 10 feet rear of the house",
    "to a pin 10 feet short of the wall",
]
MARKS = [
    "150'",
    "150.00',",
    "150′ more or less",
    "150' +/-",
    "150' and",
    "150' in all,",
    "150' 6\"",
    "150'-6\"",
    "a total distance of 150'",
    "for a distance of 150.00'",
    "(150' per deed)",
    "One Hundred Fifty (150') feet",
    "along Oak Street 150'",
    "at an angle of 90 degrees 150'",
    "150' +/- along Oak Street, width 60',",
]


@pytest.mark.parametrize("bearing", BEARINGS)
@pytest.mark.parametrize("mark", MARKS)
@pytest.mark.parametrize("tail", IN_DOUBT)
def test_length_in_doubt_after_a_foot_mark_is_ambiguous(bearing, mark, tail):
    reading = read_course_length(f"{bearing} {mark} {tail}")
    assert reading.value == 0.0
    assert len(reading.ambiguous) == 2


@pytest.mark.parametrize(
    "text",
    [
        "running 150' N 45° E to a pin 10 feet from the road",
        "N 45° E, 8' chain link fence 150 feet long, to a pin",
        "N 45° E along Oak Street, width 60', 150 feet from the corner to a pin",
        "due North a distance of 60' to a pin 10 feet from the road",
        "due North about 60' to a pin 10 feet from the road",
        "due North 60' to a pin 60.5 feet from the road",
    ],
)
def test_either_number_may_be_the_course_length(text):
    assert read_course_length(text).value == 0.0


@pytest.mark.parametrize("bearing", BEARINGS)
@pytest.mark.parametrize(
    "rest",
    [
        # A plain length in words, or a stated total, measures the course.
        "along Oak Street, width 60', 150 feet to a pin",
        "along Oak Street, width 60', 150 feet to the corner of Main Street",
        # "of" in the next clause names an adjoiner; it does not locate the length.
        "passing an iron pin at 30', a distance of 150.00 feet, a corner of lands of Jones",
        "passing a pin at 30' and continuing 150 feet, northeast corner of Lot 5",
        "parallel with and 25' from the centerline of Oak Street, 150 feet, northeast corner "
        "of Lot 5",
        "along Oak Street, width 60', 150 feet, more or less, a corner of Jones",
        "along Oak Street, width 60', 150 feet, line of Jones, to a pin",
        "passing a stake 30', in all 150 feet",
        # No foot mark, or one that is plainly a width, a radius or the same length.
        "150 feet from the road to a pin",
        "along Oak Street (60' wide) 150 feet from the corner to a pin",
        "along a 20' alley 150 feet from the corner to a pin",
        "150', 150 feet from the road to a pin",
        # A compass offset is a tie, so the foot mark is the length.
        "150' to a pin 10 feet north of the wall",
        "150' to a pin 10 feet, more or less, southwesterly of the wall",
        # A foot mark after the length in words.
        "150 feet from the road to a pin 10' from the wall",
        "150 feet to a pin 10' from the wall",
    ],
)
def test_clear_lengths_in_words_are_still_read(bearing, rest):
    reading = read_course_length(f"{bearing} {rest}")
    assert (reading.value, reading.ambiguous) == (150.0, ())


@pytest.mark.parametrize(
    "bearing",
    ["N 45°30' E", "N 45°, 30' E", "N 45 degrees 30' E", "N 45 deg. 30' 15\" E", "N 45-30' E"],
)
def test_minutes_of_a_bearing_are_not_feet(bearing):
    assert read_course_length(f"{bearing} 150 feet from the road to a pin").value == 150.0


def test_rounded_equivalent_in_another_unit_is_the_same_length():
    reading = read_course_length("N 45° E 25', 7.6 meters from the road")
    assert (reading.value, reading.unit) == (7.6, "meters")


@pytest.mark.parametrize("tail", ["F. 100 feet", "100 feet from the road", "to a pin, 100 feet"])
def test_possible_degrees_after_a_due_direction_stay_with_the_misread_check(tail):
    """ "N 45' F. 100 feet" reaches the lengths as "due North 45' ...": 45 may be degrees."""
    calls, _ = extract_calls(
        f"BEGINNING at a pin; THENCE N 45' {tail}; THENCE due East 20 feet to the POINT OF "
        "BEGINNING."
    )
    assert calls[0].distance_ft == 100.0
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert "bearing not accounted for" in calls[0].notes


def test_course_is_reported_as_ambiguous():
    with pytest.raises(ValueError, match=r"course length ambiguous: 150', 10 feet"):
        extract_calls(
            "BEGINNING at a pin; THENCE N 45° E 150' to a pin 10 feet from the road; "
            "THENCE due East 20 feet to the POINT OF BEGINNING."
        )


def test_check_only_blocks(monkeypatch):
    """Every reading is the one made without the check, or ambiguous."""
    described = ["", "along Oak Street, width 60',", "8' chain link fence", "60' by", "at 89 43',"]
    tails = [*IN_DOUBT, "to a pin", "to a pin, 10 feet to a stone", "150 feet deep", "150 feet"]
    texts = [
        " ".join(parts) for parts in itertools.product(BEARINGS, described, ["", *MARKS], tails)
    ]
    checked = [read_course_length(text) for text in texts]
    monkeypatch.setattr(lengths, "_mark_in_doubt", lambda *_: None)
    plain = [read_course_length(text) for text in texts]
    blocked = [(new, old) for new, old in zip(checked, plain, strict=True) if new != old]
    assert blocked
    assert all(new.value == 0.0 and new.ambiguous and old.value for new, old in blocked)


SQUARE = (
    "BEGINNING at a pin; THENCE N 0°00'00\" E 100 feet to a pin; "
    "THENCE N 90°00'00\" E 100 feet to a pin; THENCE S 0°00'00\" E 100 feet to a pin; "
    "THENCE S 90°00'00\" W 100 feet to the POINT OF BEGINNING"
)
EXTRA_COURSES = [
    "with the meanders of the creek 150' to a stone 10 feet from the oak",
    "along the creek 150' to a stone 10 feet from the oak",
    "along Oak Street, width 60', 150 feet from the corner to a pin",
    # Ambiguous without the foot-mark check too.
    "along the creek 150 feet to a stone, 10 feet to an oak",
]
PLACES = {
    "before": "All that lot in Oak Township, thence {extra}; {square}.",
    "between": "{first}; THENCE {extra}; THENCE {rest}.",
    "after, new sentence": "{square}. Thence {extra}.",
    "after, same sentence": "{square}; THENCE {extra}.",
    "after a subject-to clause": "{square}. Subject to an easement; thence {extra}.",
    "numbered, after": "{square}.\n5. {extra}.\n6. No signs.",
}


PROSE = [
    "No building shall be erected nearer than 25 feet to the street line, nor nearer than "
    "10 feet to any side line",
    "No building shall be erected nearer than 25' to the street line or nearer than 10' to any "
    "side line",
    "No dwelling shall be nearer than 30 feet to the front lot line, or nearer than 15 feet to "
    "any side street line",
    "Easements for utilities are reserved over the rear 5 feet of each lot and 10 feet along "
    "the side line",
    "Setback of 25' along Oak Street and 10 feet from the side line",
    "Said lot has a frontage along Oak Street of 50 feet and a depth of 100 feet",
]


@pytest.mark.parametrize("prose", PROSE)
@pytest.mark.parametrize(("first", "second"), [("1.", "2."), ("(a)", "(b)"), ("(1)", "(2)")])
def test_numbered_restrictions_are_not_courses(prose, first, second):
    text = f"{SQUARE}.\nSUBJECT TO the following:\n{first} {prose}.\n{second} No signs."
    assert len(extract_calls(text)[0]) == 4
    skipped = []
    calls, _ = extract_calls(text, strict=False, skipped_courses=skipped)
    assert (len(calls), skipped) == (4, [])


def test_ambiguous_length_error_can_be_copied():
    with pytest.raises(lengths.AmbiguousCourseLengthError) as caught:
        extract_single_call("N 45° E 150' to a pin 10 feet from the road", 1)
    message = "course length ambiguous: 150', 10 feet"
    assert str(caught.value) == message
    assert str(copy.copy(caught.value)) == message
    assert str(pickle.loads(pickle.dumps(caught.value))) == message


def _deed_with(place, extra):
    first, rest = SQUARE.split("; THENCE N 90", 1)
    return PLACES[place].format(extra=extra, square=SQUARE, first=first, rest="N 90" + rest)


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("extra", EXTRA_COURSES)
def test_course_with_an_ambiguous_length_is_never_dropped(place, extra):
    """Without a bearing it was taken for text outside the description and left no trace."""
    text = _deed_with(place, extra)
    with pytest.raises(ValueError, match="course length ambiguous"):
        extract_calls(text)
    skipped = []
    calls, _ = extract_calls(text, strict=False, skipped_courses=skipped)
    assert len(calls) == 4
    assert ["course length ambiguous" in skip.error for skip in skipped] == [True]


@pytest.mark.parametrize(
    "tail",
    [
        "CONTAINING 50 feet front and 100 feet deep.",
        "Being a lot 50 feet front, 100 feet deep.",
        "Said premises are 150' from Elm Street, 10 feet from the road.",
        "Subject to a right of way 20 feet wide, 100 feet long.",
    ],
)
def test_lengths_in_text_after_the_description_are_not_courses(tail):
    skipped = []
    calls, _ = extract_calls(f"{SQUARE}. {tail}", strict=False, skipped_courses=skipped)
    assert (len(calls), skipped) == (4, [])
    assert len(extract_calls(f"{SQUARE}. {tail}")[0]) == 4
