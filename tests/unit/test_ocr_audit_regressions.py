"""Provider-free pipeline regressions for the OCR audit findings."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mp_verify import verify_closure

from metesparser.pdf_processor import PDFProcessor


@pytest.mark.parametrize(
    "endpoint",
    [
        "a point at the beginning of a curve",
        "the point of beginning of a curve",
        "the point of beginning of the next course",
    ],
)
def test_page_triage_recovers_missing_curve_after_endpoint_at_curve_start(endpoint: str) -> None:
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
    assert len(result.calls) == 4
