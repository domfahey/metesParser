#!/usr/bin/env python3
"""Generate ground truth JSON files for all sample PDFs."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from metesparser.call_extractor import CallExtractor
from metesparser.closure_checker import ClosureChecker
from metesparser.pdf_processor import PDFProcessor
from metesparser.text_parser import TextParser

# Deed metadata (from test files and visual inspection)
DEED_METADATA = {
    "18 Pennbrook Dr - Deed Image (11985 - 00829).pdf": {
        "address": "18 Pennbrook Drive",
        "city": "Haddonfield",
        "state": "NJ",
        "book": "11985",
        "page": "00829",
        "parcel_shape": "Rectangle",
        "dimensions": "60 ft × 125 ft",
    },
    "24 Pennbrook Dr - Deed Image (11793 - 00217).pdf": {
        "address": "24 Pennbrook Drive",
        "city": "Haddonfield",
        "state": "NJ",
        "book": "11793",
        "page": "00217",
        "parcel_shape": "Irregular polygon",
        "dimensions": "Multiple calls with curves",
    },
    "31 Pennbrook Dr - Deed Image (4618 - 717).pdf": {
        "address": "31 Pennbrook Drive",
        "city": "Haddonfield",
        "state": "NJ",
        "book": "4618",
        "page": "717",
        "parcel_shape": "Polygon",
        "dimensions": "5-sided parcel",
    },
    "31 Pennbrook Dr - Deed Image (9777 - 1354).pdf": {
        "address": "31 Pennbrook Drive",
        "city": "Haddonfield",
        "state": "NJ",
        "book": "9777",
        "page": "1354",
        "parcel_shape": "Polygon",
        "dimensions": "Chain of title deed",
    },
    "31 Pennbrook Dr - Deed Image (10989 - 916).pdf": {
        "address": "31 Pennbrook Drive",
        "city": "Haddonfield",
        "state": "NJ",
        "book": "10989",
        "page": "916",
        "parcel_shape": "Polygon",
        "dimensions": "Chain of title deed",
    },
    "31 Pennbrook Dr - Deed Image (11191 - 01716).pdf": {
        "address": "31 Pennbrook Drive",
        "city": "Haddonfield",
        "state": "NJ",
        "book": "11191",
        "page": "01716",
        "parcel_shape": "Polygon",
        "dimensions": "Chain of title deed (newest)",
    },
}


def generate_ground_truth(pdf_path: Path, processor: PDFProcessor) -> dict[str, Any]:
    """Generate ground truth data for a PDF."""
    print(f"\n{'=' * 80}")
    print(f"Processing: {pdf_path.name}")
    print("=" * 80)

    # Get metadata
    metadata = DEED_METADATA.get(
        pdf_path.name,
        {
            "address": "Unknown",
            "city": "Unknown",
            "state": "NJ",
            "book": "Unknown",
            "page": "Unknown",
        },
    )

    print("Steps 1–2/5: Extracting raw text and legal description from PDF...")
    if hasattr(processor, "pop_audit_stage_records"):
        legal_desc_text = processor.extract_legal_description(str(pdf_path), audit=True)
        stages = processor.pop_audit_stage_records()
        raw_text = next(
            stage.response for stage in stages if stage.stage == "extract_text_from_pdf"
        )
    else:
        # Legacy processors supply the two stages independently.
        raw_text = processor.extract_text_from_pdf(str(pdf_path))
        legal_desc_text = processor.extract_legal_description(str(pdf_path))

    # Normalize
    print("Step 3/5: Normalizing text...")
    import inspect

    norm_params = inspect.signature(processor.normalize_legal_description).parameters
    if "skip_llm_normalize" in norm_params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in norm_params.values()
    ):
        normalized_text = processor.normalize_legal_description(
            legal_desc_text, skip_llm_normalize=False
        )
    else:
        normalized_text = processor.normalize_legal_description(legal_desc_text)

    # Extract POB/POC
    print("Step 4/5: Extracting POB/POC...")
    poc, pob = TextParser.extract_poc_and_pob(normalized_text)

    # Extract calls
    print("Step 5/5: Extracting calls...")
    calls = CallExtractor.extract_calls(normalized_text)
    calls = CallExtractor.enrich_calls_with_azimuths(calls)

    print(f"  ✓ Extracted {len(calls)} calls")

    # Verify closure if we have calls
    closure_data = {}
    if calls:
        result = ClosureChecker.verify_closure(calls)
        closure_data = {
            "misclosure_ft": round(result.misclosure_ft, 4)
            if result.misclosure_available
            else None,
            "misclosure_available": result.misclosure_available,
            "area_sq_ft": round(result.area_sq_ft, 2) if result.area_available else None,
            "area_acres": round(result.area_acres, 4) if result.area_available else None,
            "area_available": result.area_available,
            "perimeter_ft": round(result.perimeter_ft, 2) if result.perimeter_available else None,
            "perimeter_available": result.perimeter_available,
            "closure_passed": result.closure_passed,
        }
        misclosure_text = (
            f"{result.misclosure_ft:.4f} ft" if result.misclosure_available else "not determined"
        )
        print(f"  ✓ Misclosure: {misclosure_text}")
        area_text = (
            f"{result.area_sq_ft:.2f} sq ft ({result.area_acres:.4f} acres)"
            if result.area_available
            else "not determined"
        )
        print(f"  ✓ Area: {area_text}")

    expected_calls = [call.model_dump(mode="json") for call in calls]

    # Build ground truth
    ground_truth = {
        "deed_info": metadata,
        "raw_ocr_text": raw_text[:1000] + "..."
        if len(raw_text) > 1000
        else raw_text,  # Truncate for size
        "expected_legal_description": legal_desc_text,
        "expected_normalized_text": normalized_text,
        "expected_poc": poc if poc else None,
        "expected_pob": pob,
        "expected_calls": expected_calls,
        "expected_closure": closure_data,
        "critical_assertions": {
            "num_calls": {
                "expected": len(calls),
                "operator": "==",
                "description": f"MUST extract exactly {len(calls)} calls",
            },
        },
        "notes": f"Ground truth generated at {datetime.now(UTC).isoformat()}",
    }

    return ground_truth


def main() -> None:
    """Generate ground truth for all PDFs."""
    sample_deeds_dir = Path(__file__).parent.parent / "sample_deeds"
    pdfs = sorted(sample_deeds_dir.glob("*.pdf"))

    print(f"Found {len(pdfs)} PDFs to process")

    processor: PDFProcessor | None = None

    for pdf_path in pdfs:
        # Check if ground truth already exists
        output_path = pdf_path.with_suffix(".ground_truth.json")

        if output_path.exists():
            print(f"\n⏭️  Skipping {pdf_path.name} (ground truth already exists)")
            continue

        try:
            if processor is None:
                processor = PDFProcessor(skip_llm_normalize=False)
            ground_truth = generate_ground_truth(pdf_path, processor)

            # Publish only complete JSON and never replace a concurrent review.
            with TemporaryDirectory(dir=sample_deeds_dir) as staging:
                staged = Path(staging) / "ground_truth.json"
                with staged.open("w", encoding="utf-8") as f:
                    json.dump(ground_truth, f, indent=2, ensure_ascii=False)
                try:
                    output_path.hardlink_to(staged)
                except FileExistsError:
                    print(f"Skipping {pdf_path.name} (ground truth already exists)")
                    continue

            print(f"  ✅ Saved to: {output_path.name}")

        except Exception as e:
            print(f"  ❌ Error: {e}")
            import traceback

            traceback.print_exc()

    print(f"\n{'=' * 80}")
    print("Ground truth generation complete!")
    print(f"{'=' * 80}\n")

    # Summary
    ground_truth_files = list(sample_deeds_dir.glob("*.ground_truth.json"))
    print(f"Total ground truth files: {len(ground_truth_files)}")
    for gt_file in sorted(ground_truth_files):
        print(f"  ✓ {gt_file.name}")


if __name__ == "__main__":
    main()
