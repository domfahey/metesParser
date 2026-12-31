"""A course's own foot-mark length is not replaced by a later length in words."""

import pytest
from mp_parse import extract_calls
from mp_parse.lengths import read_course_length


@pytest.mark.parametrize("bearing", ["N 45°00'00\" E", "N 45° E", "due North", "N 45 30' E"])
@pytest.mark.parametrize("mark", ["150'", "150.00'", "150′", "150.00 '"])
@pytest.mark.parametrize("end", ["", ",", ".", ";"])
@pytest.mark.parametrize(
    "tail",
    [
        " to a pin 10 feet from the road",
        " more or less, to a pin 10 feet from the road",
        " to a stone 2 rods from the oak",
        " to a pin at a distance of 10 feet from the road",
    ],
)
def test_tie_in_words_does_not_replace_foot_mark_length(bearing, mark, end, tail):
    reading = read_course_length(f"{bearing}, {mark}{end}{tail}")
    assert (reading.value, reading.unit, reading.ambiguous) == (150.0, "feet", ())


def test_foot_and_inch_marks_keep_the_course_length():
    reading = read_course_length("N 45° E 150' 6\" to a pin 10 feet from the road")
    assert reading.value == pytest.approx(150.5)


def test_extracted_call_keeps_the_foot_mark_length():
    calls, _ = extract_calls(
        "BEGINNING at a pin; THENCE N 45°00'00\" E, 150.00', to a pin 10 feet from the road; "
        "THENCE due East 20 feet to the POINT OF BEGINNING."
    )
    assert [call.distance_ft for call in calls] == [150.0, 20.0]


@pytest.mark.parametrize(
    "text",
    [
        "N 45° E 150' to a pin, 10 feet to a stone",
        "N 45° E 150', 10 feet to a stone",
        "N 45° E 150' to a pin; 10 feet along the wall",
    ],
)
def test_two_different_course_lengths_are_ambiguous(text):
    reading = read_course_length(text)
    assert reading.value == 0.0
    assert reading.ambiguous == ("150'", "10 feet")


@pytest.mark.parametrize(
    ("text", "value"),
    [
        # The same length stated both ways is one length.
        ("N 45° E 150', 150 feet to a pin", 150.0),
        # A stated total wins; a width, tie or station in marks is not a course length.
        ("N 45° E 100' to a pin, in all 150 feet", 150.0),
        ("N 45° E along Main Street (60' wide) 150 feet to a pin", 150.0),
        ("N 45° E passing a pin at 30', 150 feet to a stone", 150.0),
        ("N 45° E 150 feet to a pin 10' from the road", 150.0),
        ("N 45° E 150 feet to a pin, 10', more or less", 150.0),
        # A mark after degrees is an angle's minutes, not feet.
        ("N 45 30' E 150 feet to a pin", 150.0),
        ("Southwest, forming an interior angle of 89° 43', 150 feet to a pin", 150.0),
        ("Southwest, forming an angle of 89 degrees 43', 150 feet from the road", 150.0),
        ("Southwest, forming an angle of 89°43'10\", 150 feet from the road", 150.0),
        # Without an earlier length, the first length in words still measures the course.
        ("N 45° E 150 feet from the road to a pin", 150.0),
    ],
)
def test_other_readings_are_unchanged(text, value):
    reading = read_course_length(text)
    assert (reading.value, reading.ambiguous) == (value, ())


def test_course_wording_uses_the_same_length():
    calls, _ = extract_calls(
        "BEGINNING at a pin; THENCE N 45°00'00\" E 150' along Main Street to a pin 10 feet from "
        "the road; THENCE due East 20 feet to the POINT OF BEGINNING."
    )
    assert (calls[0].along, calls[0].to) == ("Main Street", "a pin 10 feet from the road")


@pytest.mark.parametrize(
    "bearing", ["N 45°00'00\" E", "N 45° E", "North 45 degrees East", "due North"]
)
@pytest.mark.parametrize(
    "tail",
    [
        "parallel with the road and 10 feet from it",
        "and 10 feet from the road",
        "- to a pin 10 feet from the road",
        "passing a barn 10 feet from the road",
        "10 feet to a stone",
    ],
)
def test_unread_foot_mark_after_the_bearing_is_not_replaced(bearing, tail):
    """The mark is the course's length; when it cannot be read, no other length is used."""
    assert read_course_length(f"{bearing} 150' {tail}").value == 0.0


@pytest.mark.parametrize("lead", ["from a pin 20'", "along Main Street, 60'", "distant 20'"])
@pytest.mark.parametrize(
    "bearing", ["N 45°00'00\" E", "N 45° E", "North 45 degrees East", "due North"]
)
@pytest.mark.parametrize("tail", ["to a pin", ", 10 feet from the road", "from the road to a pin"])
def test_foot_mark_before_the_bearing_is_not_the_course_length(lead, bearing, tail):
    reading = read_course_length(f"{lead}, {bearing} 150 feet {tail}")
    assert (reading.value, reading.ambiguous) == (150.0, ())


@pytest.mark.parametrize(
    "text",
    [
        "N 45° E along a 20' alley 150 feet to a pin",
        "N 45° E along the 60' road 150 feet to a pin",
        "N 45° E along a 6' fence 150 feet to a pin",
        "N 45° E 150' - 150 feet to a pin",
    ],
)
def test_marks_describing_a_feature_leave_the_course_length(text):
    assert read_course_length(text).value == 150.0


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


def test_minutes_and_seconds_of_an_angle_are_not_an_unread_length():
    reading = read_course_length("forming an angle of 89°43'30\", 150' to a pin")
    assert (reading.value, reading.ambiguous) == (150.0, ())


@pytest.mark.parametrize("metric", ["= 30.48 m", "[30.48 m]", "- 30.5 meters"])
def test_metric_equivalent_is_the_same_length(metric):
    reading = read_course_length(f"N 45° E 100' {metric} to a pin")
    assert reading.ambiguous == ()
    assert reading.value > 0


def test_stated_total_is_read_beside_an_oversized_length_without_marks():
    reading = read_course_length(f"due North {'9' * 400} feet, a total distance of 19 feet")
    assert (reading.value, reading.ambiguous) == (19.0, ())


_DESCRIBED = [
    "along Oak Street, width 60',",
    "parallel to Oak Street and distant therefrom 60',",
    "passing a stake 30',",
    "along the contour at elevation 60',",
    "crossing a brook at about 60',",
    "with an interior angle of 89 43',",
    "along Oak Street 60' +/-",
    "along Oak Street, 60' by survey,",
]


@pytest.mark.parametrize("bearing", ["N 45° E", "due North"])
@pytest.mark.parametrize("described", _DESCRIBED)
@pytest.mark.parametrize("tail", ["from the corner of Main Street to a pin", "of the wall"])
def test_mark_elsewhere_and_a_length_from_an_object_need_review(bearing, described, tail):
    """Either may be the course length: a width and then 150 feet, or 150' and then a tie."""
    reading = read_course_length(f"{bearing} {described} 150 feet {tail}")
    assert reading.value == 0.0
    assert reading.ambiguous[-1] == "150 feet"


@pytest.mark.parametrize("bearing", ["N 45° E", "due North"])
@pytest.mark.parametrize("described", _DESCRIBED)
@pytest.mark.parametrize("tail", ["to a pin", "along the wall", "more or less to a pin"])
def test_mark_elsewhere_leaves_a_plain_length_in_words(bearing, described, tail):
    reading = read_course_length(f"{bearing} {described} 150 feet {tail}")
    assert (reading.value, reading.ambiguous) == (150.0, ())


@pytest.mark.parametrize(
    "text",
    [
        "N 45° E along Oak Street 150' +/- to a pin 10 feet from the road",
        "N 45° E along Oak Street 150' by a stone 10 feet from the road",
        "N 45° E along Oak Street 150' to a pin 10 feet from the road",
        "N 45° E along Oak Street 150' to a wall 10 feet long",
        "N 45° E along Oak Street, width 60', 150 feet deep",
        "N 45° E along Oak Street (150') to a pin 10 feet from the road",
        "N 45° E One Hundred Fifty (150') feet to a pin 10 feet from the road",
        "N 45° E 150' from the road to a pin 10 feet from the wall",
        "N 45° E about 150' and 10 feet from the road",
        "running 150' N 45° E to a pin 10 feet from the road",
    ],
)
def test_tie_does_not_replace_a_mark_elsewhere(text):
    assert read_course_length(text).value == 0.0


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("N 45° E about 150' to a pin 10 feet from the road", 150.0),
        ("N 45° E 20' from the wall, 150 feet to a pin", 150.0),
        ("N 45° E along Oak Street (60' wide) 150 feet from the corner to a pin", 150.0),
        ("N 45° E 25', 7.6 meters to a pin", 7.6),
        ("N 45° E 150', 2.27 chains to a pin", 2.27),
    ],
)
def test_clear_lengths_are_read(text, value):
    reading = read_course_length(text)
    assert (reading.value, reading.ambiguous) == (value, ())
