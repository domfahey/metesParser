"""A curve verifies by its chord only when no other bearing is stated for it (ADR 0012)."""

import math

import pytest
from mp_export import calls_to_csv, csv_to_calls, export_verified_csv
from mp_models import DeedCall
from mp_parse import enrich_calls_with_azimuths, extract_calls
from mp_verify import verify_closure

HALF_DELTA = math.degrees(50 / 100) / 2
UNREAD = "tangent bearing not read: "
NEIGHBOUR = "tie or adjoiner bearing not used as tangent: "


def _quadrant(azimuth: float) -> str:
    azimuth %= 360
    if azimuth <= 90:
        angle, first, second = azimuth, "N", "E"
    elif azimuth <= 180:
        angle, first, second = 180 - azimuth, "S", "E"
    elif azimuth <= 270:
        angle, first, second = azimuth - 180, "S", "W"
    else:
        angle, first, second = 360 - azimuth, "N", "W"
    minutes, seconds = divmod(round(angle * 3600, 4), 60)
    degrees, minutes = divmod(minutes, 60)
    return f"{first} {int(degrees)}°{int(minutes):02d}'{seconds:07.4f}\" {second}"


def _curve(chord_azimuth: float = 60.0, kind: str = "a curve") -> str:
    return (
        f"along {kind} to the right with a radius of 100 feet, an arc length of 50 feet, "
        f"chord bearing {_quadrant(chord_azimuth)}, chord distance 49.48 feet"
    )


CURVE = _curve()
NON_TANGENT = _curve(kind="a non-tangent curve")
# The chord a tangent of exactly N 45° E gives this curve.
CURVE_FROM_45 = _curve(45 + HALF_DELTA)


def _closed_deed(first_course: str, chord_azimuth: float = 60.0) -> str:
    """The curve's chord and three straight courses close, whatever else the curve states."""
    x = 49.48 * math.sin(math.radians(chord_azimuth))
    y = 49.48 * math.cos(math.radians(chord_azimuth))
    corners = [(x, y), (x, y - 150), (0.0, y - 150), (0.0, 0.0)]
    lines = "".join(
        f"; THENCE {_quadrant(math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])))} "
        f"{math.dist(a, b):.4f} feet"
        for a, b in zip(corners, corners[1:], strict=False)
    )
    return f"BEGINNING at a pin; THENCE {first_course}{lines} to the point of beginning."


def _calls(first_course: str, chord_azimuth: float = 60.0) -> list[DeedCall]:
    calls, _tracts = extract_calls(_closed_deed(first_course, chord_azimuth))
    return enrich_calls_with_azimuths(calls)


def _assert_blocked(calls: list[DeedCall], tmp_path, note: str = UNREAD) -> None:
    assert len(calls) == 4
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert note in (calls[0].notes or "")
    result = verify_closure(calls)
    assert not result.is_fully_verified()
    with pytest.raises(ValueError):
        export_verified_csv(calls, result, str(tmp_path / "parcel.csv"))
    # The block survives a CSV round trip.
    calls_to_csv(calls, str(tmp_path / "draft.csv"))
    assert not verify_closure(csv_to_calls(str(tmp_path / "draft.csv"))).is_fully_verified()


def test_the_template_parcel_verifies_by_its_chord():
    calls = _calls(CURVE)
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "tangent",
    [
        "S 10*30' W",
        "S 1O°30' W",
        "S l0°30' W",
        "S. 10 :30 W",
        "5 10*30' W",
    ],
)
@pytest.mark.parametrize("placement", ["before", "labelled"])
def test_garbled_stated_tangent_blocks(tmp_path, tangent, placement):
    course = (
        f"{tangent} {CURVE}" if placement == "before" else f"{CURVE}, tangent bearing {tangent}"
    )
    _assert_blocked(_calls(course), tmp_path)


@pytest.mark.parametrize("stated", ["S IO 30 W", "190 30 West", "South IO-3O West"])
@pytest.mark.parametrize("label", ["tangent bearing", "the tangent of which is"])
def test_tangent_label_followed_by_an_unread_angle_blocks(tmp_path, label, stated):
    _assert_blocked(_calls(f"{CURVE}, {label} {stated}"), tmp_path)


def test_readable_stated_tangent_is_still_read_and_checked():
    calls = _calls(f"S 10°30' W {CURVE}")
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(190.5)
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "trailing",
    [
        ", N 10°00' E",
        ", N 45°40' E",
        " N 10°00' E",
        "; N 10°00' E",
        ", S 10°00'00\" W to a pin",
    ],
)
def test_unlabelled_bearing_after_the_chord_clause_blocks(tmp_path, trailing):
    _assert_blocked(_calls(f"{CURVE}{trailing}"), tmp_path)


def test_labelled_tangent_after_the_chord_clause_is_still_read():
    calls = _calls(f"{CURVE}, tangent bearing N 10°00' E")
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(10.0)
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "unread",
    ["S 95°30'00\" W", "S 10.3000° W", "S 10°75' W", "N 10*30' E"],
)
@pytest.mark.parametrize("place", ["after the chord", "after the turn"])
def test_unread_bearing_blocks_even_when_a_tangent_was_read(tmp_path, unread, place):
    curve = CURVE if place == "after the chord" else CURVE.replace("right", f"right, {unread},")
    trailing = f", {unread}" if place == "after the chord" else ""
    _assert_blocked(_calls(f"N 45°40'33.80\" E {curve}{trailing}"), tmp_path)


@pytest.mark.parametrize(
    "wording",
    [
        "convex to N 45°40' E",
        "convex to the N 45°40' E",
        "being convex N 45°40' E",
        "bulging N 45°40' E",
        "radius point N 45°40' E",
        "centre N 45°40' E",
        "running N 45°40' E",
    ],
)
def test_unlabelled_bearing_after_the_curve_wording_is_not_the_tangent(tmp_path, wording):
    # N 45°40' E is the tangent this curve's chord implies, so it verified when stored.
    _assert_blocked(_calls(f"{CURVE}, {wording}"), tmp_path)


@pytest.mark.parametrize("curve", [CURVE, NON_TANGENT])
def test_bare_radius_point_bearing_is_not_the_tangent(tmp_path, curve):
    _assert_blocked(_calls(f"{curve}, radius point N 10°00' E"), tmp_path)


def test_radius_point_with_a_verb_is_still_the_radial():
    calls = _calls(f"{NON_TANGENT}, the radius point bears N 10°00' E")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert UNREAD not in (calls[0].notes or "")
    assert calls[0].radial_bearing is not None


@pytest.mark.parametrize("tangent", ["N 45.0000° E", "N 45.00° E", "N 45.000000° E"])
def test_all_zero_decimal_tangent_is_read(tangent):
    calls = _calls(f"{tangent} {CURVE_FROM_45}", 45 + HALF_DELTA)
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(45.0)
    assert UNREAD not in (calls[0].notes or "")
    assert verify_closure(calls).is_fully_verified()


def test_all_zero_decimal_tangent_is_checked_against_the_chord():
    calls = _calls(f"N 45.0000° E {_curve(75.0)}", 75.0)
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(45.0)
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize("tangent", ["N 45.3000° E", "N 45.30° E", "N 45.5° E"])
def test_nonzero_decimal_tangent_still_blocks(tmp_path, tangent):
    _assert_blocked(_calls(f"{tangent} {CURVE}"), tmp_path, note="")


@pytest.mark.parametrize(
    "label",
    [
        "the tangent of which is",
        "the tangent of which bears",
        "the tangent to which is",
        "tangent bearing",
        "the tangent bearing of which is",
    ],
)
def test_own_labelled_tangent_is_read(label):
    calls = _calls(f"{CURVE}, {label} N 45°40' E")
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(45 + 40 / 60)
    assert verify_closure(calls).is_fully_verified()


def test_own_labelled_tangent_is_checked_against_the_chord():
    calls = _calls(f"{CURVE}, the tangent of which is N 10°00' E")
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(10.0)
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "wording",
    [
        "the tangent is 25.54 feet",
        "tangent length 25.54 feet",
        "having a tangent of 25.5 feet",
        "tangent to the last course",
        "concave to the northwest",
        "delta angle of 28°38'52\"",
    ],
)
def test_curve_wording_that_states_no_bearing_still_verifies_by_chord(wording):
    calls = _calls(f"{CURVE}, {wording}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "head",
    [
        "50 feet",
        "(3)",
        "along Route 30",
        "along the N 1/2 of Section 5",
        "northeasterly",
        "running S 10.5 feet",
        "running S 10 1/2 feet",
        "running S 10½ feet",
        "along Lot 5 E",
    ],
)
def test_wording_before_the_curve_that_states_no_angle_still_verifies_by_chord(head):
    calls = _calls(f"{head} {CURVE}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "tail",
    [
        "S IO°30' W",
        "convex to S 10°30'",
        "10°30' W",
        "$ 10°30' W",
        "5 10*30' W",
        "South 10 degrees 3O minutes West",
    ],
)
def test_part_of_a_bearing_after_the_curve_wording_blocks(tmp_path, tail):
    _assert_blocked(_calls(f"{CURVE}, {tail}"), tmp_path)


@pytest.mark.parametrize(
    "wording",
    [
        "non-tangent to the last course bearing N 10°00' E",
        "not tangent, bearing N 10°00' E",
        "to the point of tangent being N 45°40' E 20 feet from a stone",
    ],
)
def test_wording_that_denies_or_only_mentions_tangency_is_not_a_tangent_label(wording):
    calls = _calls(f"{CURVE}, {wording}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


def test_second_chord_bearing_that_restates_the_first_is_not_a_conflict():
    calls = _calls(f"{CURVE}, long chord N 60°00'00\" E")
    assert UNREAD not in (calls[0].notes or "")
    assert verify_closure(calls).is_fully_verified()


def test_garbled_colon_bearing_is_not_read_as_due_south():
    calls = _calls(f"S 10:30 W {NON_TANGENT}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "tie",
    [
        "to a point which is N 45°40' E 20 feet from a stone",
        "to a point on the line of lands of Smith, which is N 45°40' E of a stone",
        "to a point lying N 45°40' E of a monument",
    ],
)
def test_a_tie_after_the_curve_is_never_the_tangent(tie):
    calls = _calls(f"{CURVE}, {tie}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "tie",
    [
        "the tangent bearing being N 45°40' E 20 feet from a stone",
        "the tangent bearing being N 45°40' E, 20 feet from a stone",
        "the tangent of which is N 45°40' E 20 feet from a stone",
        "the tangent of which is N 45°40' E, said point lying 20 feet from a stone",
    ],
)
def test_tangent_wording_with_a_tie_length_stays_a_tie(tie):
    calls = _calls(f"{CURVE}, {tie}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert NEIGHBOUR in (calls[0].notes or "")
    assert not verify_closure(calls).is_fully_verified()


def test_own_tangent_before_the_curve_elements_is_read():
    curve = CURVE.replace("right with", "right, the tangent of which is N 45°40' E, with")
    calls = _calls(curve)
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(45 + 40 / 60)
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "ending",
    [
        "to the beginning of a curve, the tangent of which is N 45°40' E 25.54 feet",
        "to the beginning of a curve, the tangent of which is N 45°40' E",
        "to a point of curvature, the tangent bearing being N 45°40' E",
        "to a point on a curve to the right having a radius of 50 feet, "
        "the tangent of which is N 45°40' E",
    ],
)
@pytest.mark.parametrize("bearing", ["N 10°00' E", "due North"])
def test_straight_course_ending_at_a_curve_keeps_its_own_bearing(ending, bearing):
    calls, _tracts = extract_calls(
        f"BEGINNING at a pin; THENCE {bearing} 100 feet {ending}; THENCE due East 50 feet; "
        "THENCE S 20° W 120 feet to the point of beginning."
    )
    if bearing == "due North":
        assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(0.0)
        return
    assert [(call.bearing_azimuth_deg_from_north, call.distance_ft) for call in calls] == [
        (pytest.approx(10.0), pytest.approx(100.0)),
        (pytest.approx(90.0), pytest.approx(50.0)),
        (pytest.approx(200.0), pytest.approx(120.0)),
    ]


@pytest.mark.parametrize(
    "negation",
    [
        "non-tangent",
        "non\u2010tangent",
        "non\u2011tangent",
        "non\u2012tangent",
        "non\u2013tangent",
        "non\u2014tangent",
        "non\u2212tangent",
        "non tangent",
        "non - tangent",
        "nontangent",
        "not tangent",
        "not  tangent",
        "Non\u2011Tangent",
        "non.tangent",
        "non/tangent",
        "non\u00adtangent",
        "un-tangent",
        "no tangent",
        "not a tangent",
        "not being tangent",
    ],
)
def test_every_spelling_of_non_tangent_is_not_a_tangent_label(tmp_path, negation):
    curve = CURVE.replace("a curve to the right", f"a {negation} curve to the right N 45°40' E")
    _assert_blocked(_calls(curve), tmp_path)


@pytest.mark.parametrize(
    "ending",
    [
        "to a point of reverse curve, the tangent bearing being N 74° E",
        "to a point of tangency, the tangent of which is N 74°19' E",
        "to a point on a non-tangent curve, the tangent of which is N 80° E",
    ],
)
def test_tangent_stated_at_the_end_of_a_curve_is_not_its_course_bearing(ending):
    calls = _calls(f"{CURVE} {ending}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


TANGENT = "N 45°40'33.80\" E"


@pytest.mark.parametrize(
    "label",
    [
        "the forward tangent of which is",
        "the forward tangent bears",
        "forward tangent bearing",
        "the ahead tangent of which is",
        "the leaving tangent bearing being",
        "the exit tangent bearing is",
        "the ending tangent of which is",
        "the terminal tangent of which is",
        "the final tangent bearing being",
        "the second tangent of which is",
        "the tangent at the end of which is",
        "the tangent at the P.T. being",
        "the tangent at the point of tangency bears",
        "tangent ahead bearing",
        "tangent out",
    ],
)
def test_tangent_at_the_end_of_a_curve_is_not_its_start_tangent(label):
    calls = _calls(f"{CURVE}, {label} {TANGENT}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "label",
    [
        "the tangent of the adjoining curve is",
        "the tangent line of Smith's curve is",
        "the tangent of the next curve bears",
        "the tangent of the last course is",
        "the tangent bearing of the preceding curve being",
        "the tangent of said other curve is",
        "the tangent of said road bears",
        "Smith's tangent bearing",
        "said stone having a tangent bearing of",
    ],
)
def test_tangent_of_another_curve_or_object_is_not_this_curves_tangent(label):
    calls = _calls(f"{CURVE}, {label} {TANGENT}")
    assert calls[0].bearing_azimuth_deg_from_north is None
    assert not verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "label",
    [
        "the tangent of which is",
        "the tangent of said curve bears",
        "the tangent of the curve bears",
        "tangent bearing being",
        "having a tangent bearing of",
        "the initial tangent of which is",
        "the back tangent bearing",
        "the beginning tangent bearing being",
        "tangent to the last course bearing",
    ],
)
def test_own_and_start_tangent_labels_are_read(label):
    calls = _calls(f"{CURVE}, {label} {TANGENT}")
    assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(45.676056, abs=1e-5)
    assert verify_closure(calls).is_fully_verified()
