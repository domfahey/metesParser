"""Provider-free pipeline regressions for the OCR audit findings."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mp_ocr import PDFProcessor as OCRProcessor
from mp_review.api import review_text
from mp_verify import verify_closure

from metesparser.pdf_processor import PDFProcessor


@pytest.mark.parametrize(
    "endpoint",
    [
        "a point at the beginning of a curve",
        "the point of beginning of a curve",
        "the point of beginning of the next course",
        "a pin at the beginning point of a curve",
        "a pin at the beginning corner of Lot 2",
        "a pin at the point of commencement of a curve",
    ],
)
def test_page_triage_recovers_missing_curve_after_intermediate_endpoint(endpoint: str) -> None:
    fragment = (
        "BEGINNING at a pin; THENCE N 0° E 100 feet; THENCE N 90° E 100 feet; "
        f"THENCE S 0° E 100 feet to {endpoint}"
    )
    complete = (
        f"{fragment}; THENCE S 0° E along a curve to the right, radius of 50 feet, "
        "delta of 180 degrees to the point of beginning."
    )
    processor = PDFProcessor(
        client=SimpleNamespace(model="fixture"), cache=False, triage_primary_pages=True
    )
    with (
        patch("metesparser.pdf_processor.count_pdf_pages", return_value=4),
        patch.object(
            processor,
            "extract_primary_legal_text_with_triage",
            return_value=(fragment, fragment, [1, 2]),
        ),
        patch.object(processor, "extract_legal_description", return_value=complete) as retry,
    ):
        result = processor.process_deed_pdf("offline-fixture.pdf")

    retry.assert_called_once_with("offline-fixture.pdf")
    assert len(result.calls) == 4
    assert verify_closure(result.calls).is_fully_verified()


@pytest.mark.parametrize(
    ("course_start", "rewritten_start"),
    [
        ("SW curving", "NE curving"),
        ("South curving", "North curving"),
        ("SW curving on a curve", "NE curving on a curve"),
        ("SW following a curve", "NE following a curve"),
        ("SW around a curve", "NE around a curve"),
        ("SW curving along Lot 1.01 on a curve", "NE curving along Lot 1.01 on a curve"),
        ("SW curv-\ning", "NE curv-\ning"),
        ("South curving", "S curving"),
        ("South along a curve", "S along a curve"),
    ],
)
def test_stage3_direction_rewrite_cannot_clear_curve_chord_conflict(
    course_start: str, rewritten_start: str, tmp_path: Path
) -> None:
    source = (
        f"BEGINNING at a point; THENCE {course_start} to the right having a radius of "
        "100 feet, central angle of 90 degrees, the chord bears N 45° E; "
        "THENCE S 0° E 100 feet; THENCE N 90° W 100 feet to the point of beginning."
    )
    assert review_text(source, output_dir=tmp_path / "original")["status"] == "needs_review"
    rewritten = source.replace(course_start, rewritten_start)
    client = SimpleNamespace(model="fixture", generate_text=lambda *_args, **_kwargs: rewritten)
    processor = OCRProcessor(client=client, cache=False, skip_llm_normalize=False)

    accepted = processor.normalize_legal_description(source, audit=True)
    output = tmp_path / "normalized"
    assert review_text(accepted, output_dir=output)["status"] == "needs_review"
    assert not (output / "calls_verified.csv").exists()
    assert accepted == source
    assert processor.pop_audit_stage_records()[0].response == rewritten


def test_page_triage_recovers_missing_leg_when_endpoint_is_offset_from_start() -> None:
    fragment = (
        "BEGINNING at a pin; THENCE N 0° E 100 feet; THENCE N 90° E 100 feet; "
        "THENCE S 0° E 100 feet to a pin 100 feet from the point of beginning"
    )
    complete = f"{fragment}; THENCE N 90° W 100 feet to the point of beginning."
    processor = PDFProcessor(
        client=SimpleNamespace(model="fixture"), cache=False, triage_primary_pages=True
    )
    with (
        patch("metesparser.pdf_processor.count_pdf_pages", return_value=4),
        patch.object(
            processor,
            "extract_primary_legal_text_with_triage",
            return_value=(f"{fragment}.", f"{fragment}.", [1, 2]),
        ),
        patch.object(processor, "extract_legal_description", return_value=complete) as retry,
    ):
        result = processor.process_deed_pdf("offline-fixture.pdf")

    retry.assert_called_once_with("offline-fixture.pdf")
    assert [(c.bearing_azimuth_deg_from_north, c.distance_ft) for c in result.calls] == [
        (0, 100),
        (90, 100),
        (180, 100),
        (270, 100),
    ]
    assert result.calls[2].to == "a pin 100 feet from the point of beginning"
    assert result.calls[3].to == "the point of beginning"
    closure = verify_closure(result.calls)
    assert closure.is_fully_verified()
    assert closure.area_sq_ft == pytest.approx(10_000)
