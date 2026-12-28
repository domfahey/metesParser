#!/usr/bin/env python3
"""Backfill the run registry from ground truth JSON files.

Reads each .ground_truth.json in sample_deeds/, builds DeedCalls from
expected_calls, runs ClosureChecker.verify_closure(), and writes a
RunManifest to output/runs/.

Usage:
    uv run python scripts/backfill_run_registry.py
    uv run python scripts/backfill_run_registry.py --runs-dir output/runs
    uv run python scripts/backfill_run_registry.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import metesparser
from metesparser.closure_checker import ClosureChecker
from metesparser.models import DeedCall
from metesparser.run_registry import (
    RunManifest,
    RunResults,
    get_prompt_versions,
    write_run_manifest,
)

SAMPLE_DEEDS_DIR = Path(__file__).parent.parent / "sample_deeds"
PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
DEFAULT_RUNS_DIR = Path(__file__).parent.parent / "output" / "runs"


def _build_calls(expected_calls: list[dict[str, Any]]) -> list[DeedCall]:
    """Build DeedCall objects from ground truth expected_calls."""
    if not isinstance(expected_calls, list):
        raise ValueError("expected_calls must be a list")
    calls: list[DeedCall] = []
    for raw in expected_calls:
        if not isinstance(raw, dict) or "course" not in raw:
            raise ValueError("each expected call must be an object with a course")
        calls.append(
            DeedCall(
                course=raw["course"],
                direction_text=raw.get("direction_text", ""),
                bearing_quadrant=raw.get("bearing_quadrant"),
                bearing_azimuth_deg_from_north=raw.get("bearing_azimuth_deg_from_north"),
                distance_ft=raw.get("distance_ft"),
                along=raw.get("along"),
                to=raw.get("to"),
                monument_type=raw.get("monument_type"),
                monument_status=raw.get("monument_status"),
                is_exception=raw.get("is_exception", False),
                is_meander=raw.get("is_meander", False),
                is_tie_in=raw.get("is_tie_in", False),
                non_tangent=raw.get("non_tangent", False),
                radial_bearing=raw.get("radial_bearing"),
                is_indefinite=raw.get("is_indefinite", False),
                quality=raw.get("quality"),
                notes=raw.get("notes"),
                curve_dir=raw.get("curve_dir"),
                radius_ft=raw.get("radius_ft"),
                delta_deg=raw.get("delta_deg"),
                arc_length_ft=raw.get("arc_length_ft"),
                chord_bearing=raw.get("chord_bearing"),
                chord_length_ft=raw.get("chord_length_ft"),
                curve_type=raw.get("curve_type"),
            )
        )
    return calls


def _status_label(results: RunResults) -> str:
    """Classify run results as FAIL, WARN, or PASS consistently with run_registry."""
    if not results.closure_passed:
        return "FAIL"
    if results.warnings:
        return "WARN"
    return "PASS"


def backfill(runs_dir: Path, *, dry_run: bool = False) -> int:
    """Backfill run registry from ground truth files.

    Returns the number of manifests written.
    """
    gt_files = sorted(SAMPLE_DEEDS_DIR.glob("*.ground_truth.json"))
    if not gt_files:
        print("No ground truth files found in sample_deeds/")
        return 0

    prompt_versions = get_prompt_versions(PROMPTS_DIR)
    written = 0
    # Stagger timestamps by 1 second each to avoid filename collisions
    base_time = datetime.now(UTC)

    for idx, gt_file in enumerate(gt_files):
        # Derive PDF filename from ground truth filename
        pdf_name = gt_file.name.removesuffix(".ground_truth.json") + ".pdf"

        try:
            data = json.loads(gt_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("ground truth must be a JSON object")
            stated_area_sq_ft = data.get("stated_area_sq_ft")
            calls = _build_calls(data.get("expected_calls", []))
            if calls:
                closure_result = ClosureChecker.verify_closure(
                    calls,
                    stated_area_sq_ft=stated_area_sq_ft if stated_area_sq_ft is not None else 0.0,
                )
        except (ValueError, RecursionError, OverflowError) as exc:
            reason = " ".join(str(exc).split())
            print(f"  NOT BACKFILLABLE: {pdf_name} — {reason}; no run entry written")
            continue
        if not calls:
            # 0-call deeds (e.g., missing Schedule C) still get a manifest
            # so comparisons don't produce false regressions
            manifest = RunManifest(
                run_id=str(uuid.uuid4()),
                timestamp_utc=base_time + timedelta(seconds=idx),
                source_pdf=pdf_name,
                llm_provider="ground_truth",
                llm_model="human_verified",
                cache_enabled=False,
                prompt_versions=prompt_versions,
                results=RunResults(
                    call_count=0,
                    closure_passed=False,
                    misclosure_ft=0.0,
                    misclosure_available=False,
                    area_sq_ft=None,
                    confidence_score=0.0,
                    warnings=["No expected calls in ground truth"],
                ),
                parser_version=metesparser.__version__,
            )
        else:
            manifest = RunManifest(
                run_id=str(uuid.uuid4()),
                timestamp_utc=base_time + timedelta(seconds=idx),
                source_pdf=pdf_name,
                llm_provider="ground_truth",
                llm_model="human_verified",
                cache_enabled=False,
                prompt_versions=prompt_versions,
                results=RunResults.from_closure(closure_result, len(calls)),
                parser_version=metesparser.__version__,
            )

        status = _status_label(manifest.results)
        if dry_run:
            misclosure = (
                f"{manifest.results.misclosure_ft:.4f} ft"
                if manifest.results.misclosure_available
                else "not determined"
            )
            print(
                f"  DRY RUN: {pdf_name} — {manifest.results.call_count} calls, "
                f"misclosure={misclosure}, {status}"
            )
        else:
            path = write_run_manifest(manifest, runs_dir)
            print(f"  WROTE: {path.name} — {manifest.results.call_count} calls, {status}")

        written += 1

    print(f"\nDone: {written} manifests {'(dry run)' if dry_run else 'written'}")
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill run registry from ground truth")
    parser.add_argument(
        "--runs-dir",
        type=Path,
        default=DEFAULT_RUNS_DIR,
        help="Directory to write manifests (default: output/runs/)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be written without writing",
    )
    args = parser.parse_args()

    count = backfill(args.runs_dir, dry_run=args.dry_run)
    if count == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
