"""Tests for bare cardinal + distance normalization (deed 50058-00465).

Bare cardinal patterns like "thence S 289.81 feet" (no degree notation)
should be normalized to "thence due South 289.81 feet" so the existing
due-cardinal extraction logic in calls.py can handle them.

Also tests `&` and `and` as call separators between bearings.
"""

from __future__ import annotations

import pytest
from mp_parse.calls import extract_calls
from mp_parse.metadata import split_into_calls
from mp_parse.normalizer import (
    expand_assessor_abbreviations,
    normalize_legal_description,
)


class TestBareCardinalNormalization:
    """expand_assessor_abbreviations() converts bare cardinal+distance to due cardinal."""

    def test_thence_s_distance(self) -> None:
        """'thence S 289.81 feet' -> 'thence due South 289.81 feet'."""
        assert (
            expand_assessor_abbreviations("thence S 289.81 feet") == "thence due South 289.81 feet"
        )

    def test_thence_w_distance(self) -> None:
        """'thence W 199.44 feet' -> 'thence due West 199.44 feet'."""
        assert (
            expand_assessor_abbreviations("thence W 199.44 feet") == "thence due West 199.44 feet"
        )

    def test_thence_n_distance(self) -> None:
        """'thence N 45.00 feet' -> 'thence due North 45.00 feet'."""
        assert expand_assessor_abbreviations("thence N 45.00 feet") == "thence due North 45.00 feet"

    def test_thence_e_distance(self) -> None:
        """'thence E 100.50 feet' -> 'thence due East 100.50 feet'."""
        assert (
            expand_assessor_abbreviations("thence E 100.50 feet") == "thence due East 100.50 feet"
        )

    def test_thence_south_word_distance(self) -> None:
        """'thence South 289.81 feet' -> 'thence due South 289.81 feet'."""
        assert (
            expand_assessor_abbreviations("thence South 289.81 feet")
            == "thence due South 289.81 feet"
        )

    def test_thence_west_word_distance(self) -> None:
        """'thence West 199.44 feet' -> 'thence due West 199.44 feet'."""
        assert (
            expand_assessor_abbreviations("thence West 199.44 feet")
            == "thence due West 199.44 feet"
        )

    def test_thence_north_word_distance(self) -> None:
        """'thence North 45.00 feet' -> 'thence due North 45.00 feet'."""
        assert (
            expand_assessor_abbreviations("thence North 45.00 feet")
            == "thence due North 45.00 feet"
        )

    def test_thence_east_word_distance(self) -> None:
        """'thence East 100.50 feet' -> 'thence due East 100.50 feet'."""
        assert (
            expand_assessor_abbreviations("thence East 100.50 feet")
            == "thence due East 100.50 feet"
        )

    def test_integer_distance(self) -> None:
        """'thence S 100 feet' -> 'thence due South 100 feet' (no decimal)."""
        assert expand_assessor_abbreviations("thence S 100 feet") == "thence due South 100 feet"

    def test_no_unit_suffix(self) -> None:
        """'thence S 289.81' (no unit) should still be normalized."""
        assert expand_assessor_abbreviations("thence S 289.81") == "thence due South 289.81"


class TestBareCardinalNotFalsePositive:
    """Quadrant bearings with degree notation must NOT be modified."""

    def test_full_quadrant_bearing_unchanged(self) -> None:
        """'thence S 69° 53' 23\" W 82.00 feet' should NOT get 'due' inserted."""
        text = "thence S 69° 53' 23\" W 82.00 feet"
        result = expand_assessor_abbreviations(text)
        assert "due" not in result.lower()

    def test_nw_quadrant_bearing_unchanged(self) -> None:
        """'thence N 00° 32' 30\" W 128.78 feet' should NOT be modified."""
        text = "thence N 00° 32' 30\" W 128.78 feet"
        result = expand_assessor_abbreviations(text)
        assert "due" not in result.lower()

    def test_ne_quadrant_bearing_unchanged(self) -> None:
        """'thence N 15° 21' 23\" E 49.18 feet' should NOT be modified."""
        text = "thence N 15° 21' 23\" E 49.18 feet"
        result = expand_assessor_abbreviations(text)
        assert "due" not in result.lower()

    def test_bearing_with_degrees_word_unchanged(self) -> None:
        """'thence S 45 degrees 30 minutes E' should NOT be modified."""
        text = "thence S 45 degrees 30 minutes E 100 feet"
        result = expand_assessor_abbreviations(text)
        assert "due" not in result.lower()

    def test_northerly_unchanged(self) -> None:
        """Cardinal-ly directions like 'northerly' should not be touched."""
        text = "thence northerly 90 feet"
        result = expand_assessor_abbreviations(text)
        assert "due" not in result.lower()

    def test_southwesterly_unchanged(self) -> None:
        """Compound cardinals like 'southwesterly' should not be touched."""
        text = "thence southwesterly 50 feet"
        result = expand_assessor_abbreviations(text)
        assert "due" not in result.lower()


class TestAmpersandAndSeparator:
    """The `&` and `and` between bearings should be normalized to `thence`."""

    def test_ampersand_between_bearings(self) -> None:
        """'113.41 feet & N 69° 53' 23\" E 109.98 feet' -> inserts 'thence'."""
        text = "N 48° 03' 44\" E 113.41 feet & N 69° 53' 23\" E 109.98 feet"
        result = expand_assessor_abbreviations(text)
        assert result == "N 48° 03' 44\" E 113.41 feet thence N 69° 53' 23\" E 109.98 feet"

    def test_and_between_bearings(self) -> None:
        """'49.18 feet and N 48° 03' 44\" E 113.41 feet' -> inserts 'thence'."""
        text = "N 15° 21' 23\" E 49.18 feet and N 48° 03' 44\" E 113.41 feet"
        result = expand_assessor_abbreviations(text)
        assert result == "N 15° 21' 23\" E 49.18 feet thence N 48° 03' 44\" E 113.41 feet"


class TestDeed50058FullText:
    """Integration test: full deed 50058-00465 text should yield 7 calls."""

    FULL_TEXT = (
        "Commencing at the NE corner of Lot 13 of Newman Orchards a subdivision "
        "of part of the NW 36 of Sec. 19 and proceeding th. S 69° 53' 23\" W "
        "82.00 ft. to the POB, proceeding th. S 289.81 ft. th. W 199.44 ft. to "
        "a point on the easterly right of way line of Rawsonville Rd. th. along "
        "said line N 00° 32' 30\" W 128.78 ft. to a point on the southerly right "
        "of way line of the I-94 Expressway th. along said line N 15° 21' 23\" E "
        "49.18 ft. and N 48° 03' 44\" E. 113.41 ft. & N 69° 53' 23\" E 109.98 "
        "feet to the point of beginning"
    )

    def test_normalized_courses_split_at_both_conjunctions(self) -> None:
        normalized = normalize_legal_description(self.FULL_TEXT)
        segments = split_into_calls(normalized)
        assert segments[1] == "due South 289.81 feet"
        assert segments[2].startswith("due West 199.44 feet")
        lengths = ["82.00", "289.81", "199.44", "128.78", "49.18", "113.41", "109.98"]
        for segment, length in zip(segments, lengths, strict=True):
            assert f"{length} feet" in segment

    def test_cardinals_and_quadrants_keep_one_tie_and_six_boundary_courses(self) -> None:
        calls, tracts = extract_calls(self.FULL_TEXT)
        assert tracts == []
        assert [c.is_tie_in for c in calls] == [True] + [False] * 6
        assert [c.distance_ft for c in calls] == [82, 289.81, 199.44, 128.78, 49.18, 113.41, 109.98]
        assert [c.bearing_azimuth_deg_from_north for c in calls] == pytest.approx(
            [
                180 + 69 + 53 / 60 + 23 / 3600,
                180,
                270,
                360 - 32 / 60 - 30 / 3600,
                15 + 21 / 60 + 23 / 3600,
                48 + 3 / 60 + 44 / 3600,
                69 + 53 / 60 + 23 / 3600,
            ],
            abs=1e-8,
        )
        assert calls[-1].to == "the point of beginning"
