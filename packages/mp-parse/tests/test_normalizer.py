"""Tests for mp_parse.normalizer — text normalization functions."""

from __future__ import annotations

from time import process_time

import pytest
from mp_parse import extract_calls
from mp_parse.normalizer import merge_line_wrapped_calls


def test_word_wrap_does_not_consume_a_course_opener() -> None:
    assert merge_line_wrapped_calls("THENCE along a road-\nTHENCE south 20 feet") == (
        "THENCE along a road-\nTHENCE south 20 feet"
    )


@pytest.mark.parametrize("reference", ["Lot 100.", "Lot 100,", "Station 10+00,", "Road A100,"])
def test_number_wrap_does_not_join_a_reference_and_distance(reference: str) -> None:
    assert merge_line_wrapped_calls(f"from {reference}\n 50 feet to a stake") == (
        f"from {reference} 50 feet to a stake"
    )


@pytest.mark.parametrize(
    "wrapped", ["1,\n200", "1,\n200.50", "12,\n345,678", "12,345,\n678", "300,\n07"]
)
def test_wrapped_commas_keep_the_same_length_as_inline_text(wrapped: str) -> None:
    course = f"THENCE N 0° E {wrapped} feet to a pin"
    assert merge_line_wrapped_calls(course) == course.replace("\n", "")


@pytest.mark.parametrize("lead", ["N 0° E", "N 0° E a distance of", "N 45.3000° E"])
def test_bad_comma_group_attached_to_a_bearing_or_length_cue_is_not_a_reference(lead: str) -> None:
    with pytest.raises(ValueError, match="Ambiguous wrapped decimal"):
        extract_calls(f"THENCE {lead}1,\n23 feet to a pin.")


def test_internal_whitespace_without_a_line_break_scales_linearly() -> None:
    def elapsed(spaces: int) -> float:
        source = "THENCE N 0° E 100 feet" + " " * spaces + "to a pin."
        samples = []
        for _ in range(3):
            start = process_time()
            result = merge_line_wrapped_calls(source)
            samples.append(process_time() - start)
            assert result == source
        return min(samples)

    small, large = elapsed(4000), elapsed(16000)
    # Four times the whitespace should take about four times the work.
    assert large < max(0.01, 8 * small), (small, large)


class TestExpandAbbreviations:
    def test_iron_pin_found(self) -> None:
        from mp_parse.normalizer import expand_abbreviations

        text = "to an IPF in the line of N/F Smith"
        result = expand_abbreviations(text)
        assert "iron pin found" in result
        assert "now or formerly" in result

    def test_iron_pin_set(self) -> None:
        from mp_parse.normalizer import expand_abbreviations

        result = expand_abbreviations("set an IPS at the corner")
        assert "iron pin set" in result

    def test_iron_rod_found_and_set(self) -> None:
        from mp_parse.normalizer import expand_abbreviations

        result = expand_abbreviations("IRF to IRS")
        assert "iron rod found" in result
        assert "iron rod set" in result

    def test_capped_iron_pin(self) -> None:
        from mp_parse.normalizer import expand_abbreviations

        result = expand_abbreviations("a CIP marked LS 1234")
        assert "capped iron pin" in result

    def test_right_of_way(self) -> None:
        from mp_parse.normalizer import expand_abbreviations

        result = expand_abbreviations("along the R/W of Route 30")
        assert "right-of-way" in result

    def test_pk_nail(self) -> None:
        from mp_parse.normalizer import expand_abbreviations

        result = expand_abbreviations("to a PK in the curb")
        assert "pk nail" in result

    def test_concrete_monument(self) -> None:
        from mp_parse.normalizer import expand_abbreviations

        result = expand_abbreviations("Con Mon F at corner")
        assert "concrete monument found" in result


class TestNormalizeDmsSymbols:
    def test_degree_symbol_variants(self) -> None:
        from mp_parse.normalizer import normalize_dms_symbols

        assert normalize_dms_symbols("45\u00ba") == "45\u00b0"  # ordinal to degree
        assert normalize_dms_symbols("45\u00b0") == "45\u00b0"  # already correct

    def test_single_quote_variants(self) -> None:
        from mp_parse.normalizer import normalize_dms_symbols

        result = normalize_dms_symbols("N 45\u00b030\u2018 E")
        assert result == "N 45\u00b030' E"  # left single quote -> straight quote

    def test_double_quote_variants(self) -> None:
        from mp_parse.normalizer import normalize_dms_symbols

        result = normalize_dms_symbols("30\u201c")
        assert result == '30"'  # left double quote -> straight quote


class TestMergeLineWrappedCalls:
    def test_merges_continuation_lines(self) -> None:
        from mp_parse.normalizer import merge_line_wrapped_calls

        text = "THENCE North 45 degrees\n30 minutes East\nTHENCE South"
        result = merge_line_wrapped_calls(text)
        lines = result.split("\n")
        assert len(lines) == 2
        assert "North 45 degrees 30 minutes East" in lines[0]

    def test_joins_hyphenated_lines(self) -> None:
        from mp_parse.normalizer import merge_line_wrapped_calls

        text = "along the south-\nerly line"
        result = merge_line_wrapped_calls(text)
        assert "southerly" in result

    def test_skips_empty_lines(self) -> None:
        from mp_parse.normalizer import merge_line_wrapped_calls

        text = "THENCE North\n\n\n100 feet"
        result = merge_line_wrapped_calls(text)
        assert "THENCE North 100 feet" in result


class TestStandardizeCardinalDirections:
    def test_written_out_dms(self) -> None:
        from mp_parse.normalizer import standardize_cardinal_directions

        text = "North 45 degrees 30 minutes 15 seconds East"
        result = standardize_cardinal_directions(text)
        assert result == "N 45\u00b030'15\" E"

    def test_written_out_dm(self) -> None:
        from mp_parse.normalizer import standardize_cardinal_directions

        text = "South 67 degrees 42 minutes West"
        result = standardize_cardinal_directions(text)
        assert "S 67\u00b042' W" in result

    def test_symbol_spacing(self) -> None:
        from mp_parse.normalizer import standardize_cardinal_directions

        text = "N45\u00b030'15\"E"
        result = standardize_cardinal_directions(text)
        assert "N 45\u00b030'15\" E" in result


class TestCleanOcrErrors:
    def test_fixes_5_to_s(self) -> None:
        from mp_parse.normalizer import clean_ocr_errors

        result = clean_ocr_errors("5outh 45 degrees")
        assert "South" in result

    def test_fixes_0_to_degree(self) -> None:
        from mp_parse.normalizer import clean_ocr_errors

        result = clean_ocr_errors("N 45 0 30' E")
        assert result == "N 45\u00b030' E"


class TestNormalizeLegalDescription:
    def test_full_pipeline(self) -> None:
        from mp_parse.normalizer import normalize_legal_description

        text = "5outh 45 degrees 30 minutes East to an IPF"
        result = normalize_legal_description(text)
        assert result == "S 45\u00b030' E to an iron pin found"
