"""Tests for mp_parse.calls -- call extraction functions."""

from __future__ import annotations

import pytest


class TestExtractCalls:
    def test_basic_four_sided_parcel(self) -> None:
        from mp_parse.calls import extract_calls

        text = (
            "BEGINNING at an iron pin; thence South 56 degrees 40 minutes West, "
            "150.00 feet to an iron pin; thence North 33 degrees 20 minutes West, "
            "125.00 feet to an iron pin; thence North 56 degrees 40 minutes East, "
            "150.00 feet to an iron pin; thence South 33 degrees 20 minutes East, "
            "125.00 feet to the POINT OF BEGINNING."
        )
        calls, _ = extract_calls(text)
        assert [(c.course, c.bearing_quadrant, c.distance_ft, c.monument_type) for c in calls] == [
            (1, "S 56°40' W", 150, "iron_pin"),
            (2, "N 33°20' W", 125, "iron_pin"),
            (3, "N 56°40' E", 150, "iron_pin"),
            (4, "S 33°20' E", 125, None),
        ]
        assert [c.bearing_azimuth_deg_from_north for c in calls] == pytest.approx(
            [236 + 40 / 60, 326 + 40 / 60, 56 + 40 / 60, 146 + 40 / 60], abs=1e-8
        )
        assert calls[-1].to == "the POINT OF BEGINNING"

    def test_skips_beginning_text(self) -> None:
        """BEGINNING preamble should not produce a call."""
        from mp_parse.calls import extract_calls

        text = (
            "BEGINNING at an iron pin on the south side; thence North 45 degrees East, "
            "100.00 feet to a point; thence South 45 degrees East, "
            "100.00 feet to the POINT OF BEGINNING."
        )
        calls, _ = extract_calls(text)
        assert [(c.course, c.direction_text, c.to) for c in calls] == [
            (1, "N 45° E", "a point"),
            (2, "S 45° E", "the POINT OF BEGINNING"),
        ]

    def test_empty_text_returns_empty(self) -> None:
        from mp_parse.calls import extract_calls

        calls, _ = extract_calls("")
        assert calls == []


class TestExtractDirection:
    def test_quadrant_bearing(self) -> None:
        from mp_parse.calls import extract_direction

        # Standard DMS notation matches the QUADRANT_PATTERN
        result = extract_direction("S 56°40' W, 150.00 feet")
        assert result == "S 56°40' W"

    def test_cardinal_words_direction(self) -> None:
        from mp_parse.calls import extract_direction

        # "South ... degrees ... minutes ... West" matched as cardinal "south"
        # until the text is normalized by standardize_cardinal_directions
        result = extract_direction("South 56 degrees 40 minutes West, 150.00 feet")
        assert result == "south"

    def test_cardinal_direction(self) -> None:
        from mp_parse.calls import extract_direction

        result = extract_direction("northerly along the road 100.00 feet")
        assert result == "northerly"

    def test_empty_for_no_direction(self) -> None:
        from mp_parse.calls import extract_direction

        result = extract_direction("100.00 feet along the fence")
        assert result == ""

    def test_degree_sign_decimal_is_converted_only_when_whole(self) -> None:
        from mp_parse.calls import extract_direction

        # Packed DMS or decimal degrees: kept verbatim, never converted (ADR 0009)
        assert extract_direction("N 46.1631° E") == "N 46.1631° E"
        assert extract_direction("N 46.0000° E") == "N 46°00'00\" E"


class TestExtractCurveInfo:
    def test_basic_curve(self) -> None:
        from mp_parse.calls import extract_curve_info

        text = (
            "curve to the right, radius of 250.00 feet, delta angle of 30 degrees "
            "15 minutes, arc length of 132.00 feet"
        )
        info = extract_curve_info(text)
        assert info.get("direction") == "right"
        assert info.get("radius_ft") is not None
        assert abs(info["radius_ft"] - 250.0) < 0.01

    def test_no_curve_returns_empty(self) -> None:
        from mp_parse.calls import extract_curve_info

        info = extract_curve_info("South 56 degrees 40 minutes West, 150.00 feet")
        assert info == {}

    def test_chord_bearing(self) -> None:
        from mp_parse.calls import extract_curve_info

        text = (
            "curve to the left, radius of 500.00 feet, delta angle of 20 degrees, "
            "arc length of 174.53 feet, the chord of which bears S 34°57' E"
        )
        info = extract_curve_info(text)
        assert info.get("chord_bearing") == "S 34°57' E"

    def test_chord_bearing_phrasing(self) -> None:
        from mp_parse.calls import extract_curve_info

        info = extract_curve_info(
            "a curve to the right, radius of 50 feet, delta angle of 90 degrees, "
            "chord bearing North 45\u00b0 East 70.71 feet"
        )
        assert info["chord_bearing"] == "N 45\u00b0 E"
        assert info["chord_length_ft"] == 70.71

    def test_non_tangent_detection(self) -> None:
        from mp_parse.calls import extract_curve_info

        text = "non-tangent curve to the right, radius of 300.00 feet, delta angle of 15 degrees"
        info = extract_curve_info(text)
        assert info.get("non_tangent") is True

    def test_radial_bearing_detection(self) -> None:
        from mp_parse.calls import extract_curve_info

        text = (
            "curve to the right, radial line bears N 45°00' E, "
            "radius of 300.00 feet, delta angle of 15 degrees"
        )
        info = extract_curve_info(text)
        assert info.get("non_tangent") is True
        assert info.get("radial_bearing") is not None

    def test_compound_curve_type(self) -> None:
        from mp_parse.calls import extract_curve_info

        text = (
            "curve to the right at a point of compound curvature, "
            "radius of 400.00 feet, delta angle of 10 degrees"
        )
        info = extract_curve_info(text)
        assert info.get("curve_type") == "compound"

    def test_reverse_curve_type(self) -> None:
        from mp_parse.calls import extract_curve_info

        text = (
            "curve to the left at the point of reverse curvature, "
            "radius of 400.00 feet, delta angle of 10 degrees"
        )
        info = extract_curve_info(text)
        assert info.get("curve_type") == "reverse"


class TestExtractDistanceAlternate:
    def test_apostrophe_distance(self) -> None:
        from mp_parse.calls import extract_distance_alternate

        result = extract_distance_alternate("125.26' along the road")
        assert abs(result - 125.26) < 0.01

    def test_feet_unit(self) -> None:
        from mp_parse.calls import extract_distance_alternate

        result = extract_distance_alternate("250.00 feet along the road")
        assert abs(result - 250.0) < 0.01

    def test_no_distance_returns_zero(self) -> None:
        from mp_parse.calls import extract_distance_alternate

        result = extract_distance_alternate("along the road to a point")
        assert result == 0.0


class TestMarkTieInCalls:
    def test_no_poc_returns_unchanged(self) -> None:
        from mp_models import DeedCall
        from mp_parse.calls import mark_tie_in_calls

        calls = [
            DeedCall(course=1, direction_text="N 45°00' E", distance_ft=100.0),
            DeedCall(course=2, direction_text="S 45°00' E", distance_ft=100.0),
        ]
        expected = [c.model_copy(deep=True) for c in calls]
        assert mark_tie_in_calls(calls, poc_description=None) == expected

    def test_marks_calls_before_pob(self) -> None:
        from mp_models import DeedCall
        from mp_parse.calls import mark_tie_in_calls

        calls = [
            DeedCall(
                course=1,
                direction_text="N 45°00' E",
                distance_ft=100.0,
                to="the point of beginning",
            ),
            DeedCall(course=2, direction_text="S 45°00' E", distance_ft=100.0),
        ]
        expected = [calls[0].model_copy(update={"is_tie_in": True}), calls[1].model_copy()]
        assert mark_tie_in_calls(calls, poc_description="a reference point") == expected


class TestEnrichCallsWithAzimuths:
    def test_adds_missing_azimuth(self) -> None:
        from mp_models import DeedCall
        from mp_parse.calls import enrich_calls_with_azimuths

        calls = [
            DeedCall(
                course=1,
                direction_text="N 45°00' E",
                bearing_quadrant="N 45°00' E",
                distance_ft=100.0,
                bearing_azimuth_deg_from_north=None,
            ),
        ]
        result = enrich_calls_with_azimuths(calls)
        assert result[0].bearing_azimuth_deg_from_north is not None
        assert abs(result[0].bearing_azimuth_deg_from_north - 45.0) < 0.01

    def test_preserves_existing_azimuth(self) -> None:
        from mp_models import DeedCall
        from mp_parse.calls import enrich_calls_with_azimuths

        calls = [
            DeedCall(
                course=1,
                direction_text="N 45°00' E",
                bearing_quadrant="N 45°00' E",
                distance_ft=100.0,
                bearing_azimuth_deg_from_north=45.0,
            ),
        ]
        result = enrich_calls_with_azimuths(calls)
        assert result[0].bearing_azimuth_deg_from_north == 45.0


class TestChordBearingNotTangent:
    CURVE = (
        "thence along a curve to the right having a radius of 100.00 feet, "
        "a delta of 90°00'00\", an arc length of 157.08 feet, chord bears {chord} 141.42 feet"
    )

    def test_abbreviated_and_spelled_chord_agree(self) -> None:
        from mp_parse.calls import extract_single_call

        a = extract_single_call(self.CURVE.format(chord="N 45°00'00\" E"), 1)
        b = extract_single_call(self.CURVE.format(chord="North 45°00'00\" East"), 1)
        assert a is not None and b is not None
        # No tangent is stated, so none is derived or stored (round 21).
        assert a.bearing_azimuth_deg_from_north is None
        assert b.bearing_azimuth_deg_from_north is None
        assert a.chord_bearing is not None and b.chord_bearing is not None
        assert a.bearing_quadrant is None
        assert "tangent bearing not stated" in (a.notes or "")

    def test_separate_tangent_bearing_kept(self) -> None:
        from mp_parse.calls import extract_single_call

        text = (
            "thence N 10°00'00\" E along a curve to the right having a radius of 100.00 feet, "
            "a delta of 90°00'00\", an arc length of 157.08 feet, chord bears N 55°00'00\" E 141.42 feet"
        )
        c = extract_single_call(text, 1)
        assert c is not None
        assert c.bearing_azimuth_deg_from_north == 10.0


class TestChordDegreesNeverDelta:
    ARC_CHORD = (
        "thence along a curve to the right having a radius of 100.00 feet, an arc length of "
        "50.00 feet, the chord of which bears N 45°00'00\" E 49.00 feet{along} to a point"
    )

    def test_chord_bearing_degrees_are_not_delta(self) -> None:
        from mp_parse.calls import extract_curve_info

        assert extract_curve_info(self.ARC_CHORD.format(along="")).get("delta_deg") is None

    def test_arc_radius_curve_keeps_tangent_unstated_with_along_text(self) -> None:
        from mp_parse.calls import extract_single_call

        for along in ("", " along the Northerly line of Pennbrook Drive"):
            c = extract_single_call(self.ARC_CHORD.format(along=along), 1)
            assert c is not None
            # No tangent is derived (round 21); chord and arc/radius stay as stated.
            assert c.bearing_azimuth_deg_from_north is None
            assert c.delta_deg is None
            assert c.arc_length_ft == 50.0
            assert "tangent bearing not stated" in (c.notes or "")


def test_radial_bearing_clause_is_not_a_stated_tangent():
    from mp_parse.calls import extract_single_call

    call = extract_single_call(
        "thence along a curve to the right whose radius point bears S 10° W, "
        "radius 500 feet, an arc length of 50 feet to a point",
        1,
    )
    assert call is not None
    assert call.radial_bearing == "S 10° W"
    assert call.bearing_azimuth_deg_from_north is None
    assert call.radius_ft == 500.0
