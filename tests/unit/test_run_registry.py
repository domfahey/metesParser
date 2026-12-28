"""Tests for run_registry.py — run manifest models and I/O."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from metesparser.run_registry import (
    PromptVersion,
    RunManifest,
    RunResults,
)


class TestRunManifest:
    def test_roundtrip_json(self) -> None:
        m = RunManifest(
            run_id="test-uuid",
            timestamp_utc=datetime(2026, 2, 16, tzinfo=UTC),
            source_pdf="test.pdf",
            llm_provider="openai",
            llm_model="gpt-5.2",
            cache_enabled=False,
            prompt_versions={
                "extract_text_from_pdf": PromptVersion(git_sha="abc1234", content_hash="sha256a"),
                "normalize_text": PromptVersion(git_sha=None, content_hash="sha256b"),
            },
            results=RunResults(
                call_count=4,
                closure_passed=False,
                misclosure_ft=0.5,
                area_sq_ft=10000.0,
                confidence_score=0.6,
                warnings=["Misclosure exceeds tolerance"],
            ),
            parser_version="0.4.0",
        )
        restored = RunManifest.model_validate_json(m.model_dump_json())
        assert restored == m
        assert restored.schema_version == "1.0.0"


class TestGetPromptVersions:
    def test_versions_follow_only_the_changed_prompt_bytes(self, tmp_path: Path) -> None:
        from metesparser.run_registry import get_prompt_versions

        target = tmp_path / "extract.yaml"
        target.write_bytes(b"version: 1\n")
        (tmp_path / "normalize.yaml").write_bytes(b"version: 2\r\n")
        (tmp_path / "notes.txt").write_text("unrelated", encoding="utf-8")
        versions = get_prompt_versions(tmp_path)
        assert versions == {
            "extract": PromptVersion(content_hash=hashlib.sha256(b"version: 1\n").hexdigest()),
            "normalize": PromptVersion(content_hash=hashlib.sha256(b"version: 2\r\n").hexdigest()),
        }
        target.write_bytes(b"version: 3\n")
        refreshed = get_prompt_versions(tmp_path)
        assert refreshed["normalize"] == versions["normalize"]
        assert refreshed["extract"].content_hash == hashlib.sha256(b"version: 3\n").hexdigest()


def _manifest(minute: int) -> RunManifest:
    return RunManifest(
        run_id=f"run-{minute}",
        timestamp_utc=datetime(2026, 2, 16, 15, minute, tzinfo=UTC),
        source_pdf="18 Pennbrook Dr - Deed Image (11985 - 00829).pdf",
        llm_provider="openai",
        llm_model="gpt-5.2",
        cache_enabled=False,
        prompt_versions={"normalize": PromptVersion(content_hash=f"hash-{minute}")},
        results=RunResults(
            call_count=4,
            closure_passed=True,
            misclosure_ft=0.0,
            area_sq_ft=10000.0,
            confidence_score=0.9,
            warnings=[],
        ),
        parser_version="0.4.0",
    )


class TestWriteRunManifest:
    def test_new_directory_receives_complete_timestamped_deed_record(self, tmp_path: Path) -> None:
        from metesparser.run_registry import write_run_manifest

        manifest = _manifest(30)
        runs_dir = tmp_path / "runs"
        path = write_run_manifest(manifest, runs_dir)
        assert path.parent == runs_dir
        assert path.name.startswith("2026-02-16T153000-18-pennbrook")
        assert path.suffix == ".json"
        assert json.loads(path.read_bytes()) == manifest.model_dump(mode="json")


class TestLoadRunManifests:
    def test_loads_all_manifests(self, tmp_path: Path) -> None:
        from metesparser.run_registry import load_run_manifests, write_run_manifest

        first, second, third = (_manifest(i) for i in range(3))
        for manifest in (third, first, second):
            write_run_manifest(manifest, tmp_path)
        # One corrupt run must not hide the later valid records.
        (tmp_path / "deep.json").write_text("[" * 50000 + "]" * 50000)
        (tmp_path / "2026-02-16T150030-bad.json").write_text("{invalid json", encoding="utf-8")
        (tmp_path / "2026-02-16T150130-incomplete.json").write_text("{}", encoding="utf-8")
        assert load_run_manifests(tmp_path) == [first, second, third]

    def test_empty_dir_returns_empty_list(self, tmp_path: Path) -> None:
        from metesparser.run_registry import load_run_manifests

        manifests = load_run_manifests(tmp_path)
        assert manifests == []

    def test_nonexistent_dir_returns_empty_list(self, tmp_path: Path) -> None:
        from metesparser.run_registry import load_run_manifests

        assert load_run_manifests(tmp_path / "missing_runs_dir") == []


class TestFormatComparisonTable:
    def test_formats_grouped_by_pdf(self) -> None:
        from metesparser.run_registry import format_comparison_table

        manifests = [
            RunManifest(
                run_id="uuid-1",
                timestamp_utc=datetime(2026, 2, 16, 15, 0, 0, tzinfo=UTC),
                source_pdf="deed_a.pdf",
                llm_provider="openai",
                llm_model="gpt-5.2",
                cache_enabled=False,
                prompt_versions={
                    "normalize_text": PromptVersion(git_sha="aaa1111bbb2222ccc", content_hash="x"),
                },
                results=RunResults(
                    call_count=4,
                    closure_passed=True,
                    misclosure_ft=0.001,
                    area_sq_ft=10000.0,
                    confidence_score=0.9,
                    warnings=[],
                ),
                parser_version="0.4.0",
            ),
            RunManifest(
                run_id="uuid-2",
                timestamp_utc=datetime(2026, 2, 16, 16, 0, 0, tzinfo=UTC),
                source_pdf="deed_a.pdf",
                llm_provider="openai",
                llm_model="gpt-5.2",
                cache_enabled=False,
                prompt_versions={
                    "normalize_text": PromptVersion(git_sha="ddd4444eee5555fff", content_hash="y"),
                },
                results=RunResults(
                    call_count=5,
                    closure_passed=False,
                    misclosure_ft=0.5,
                    area_sq_ft=10200.0,
                    confidence_score=0.7,
                    warnings=["Misclosure too high"],
                ),
                parser_version="0.4.0",
            ),
        ]

        output = format_comparison_table(manifests)
        assert "deed_a.pdf" in output
        assert "aaa1111" in output
        assert "ddd4444" in output
        assert "PASS" in output
        assert "FAIL" in output

    def test_empty_manifests(self) -> None:
        from metesparser.run_registry import format_comparison_table

        output = format_comparison_table([])
        assert "No runs found" in output

    def test_filter_by_pdf(self) -> None:
        from metesparser.run_registry import format_comparison_table

        manifests = [
            RunManifest(
                run_id=f"uuid-{i}",
                timestamp_utc=datetime(2026, 2, 16, 15, i, 0, tzinfo=UTC),
                source_pdf=f"deed_{c}.pdf",
                llm_provider="openai",
                llm_model="gpt-5.2",
                cache_enabled=False,
                prompt_versions={},
                results=RunResults(
                    call_count=4,
                    closure_passed=True,
                    misclosure_ft=0.0,
                    area_sq_ft=10000.0,
                    confidence_score=0.9,
                    warnings=[],
                ),
                parser_version="0.4.0",
            )
            for i, c in enumerate(["a", "b"])
        ]

        output = format_comparison_table(manifests, pdf_filter="deed_a")
        assert "deed_a.pdf" in output
        assert "deed_b.pdf" not in output

    def test_falls_back_to_content_hash_when_git_sha_missing(self) -> None:
        from metesparser.run_registry import format_comparison_table

        manifest = RunManifest(
            run_id="uuid-no-sha",
            timestamp_utc=datetime(2026, 2, 16, 15, 0, 0, tzinfo=UTC),
            source_pdf="deed_c.pdf",
            llm_provider="openai",
            llm_model="gpt-5.2",
            cache_enabled=False,
            prompt_versions={
                "normalize_text": PromptVersion(git_sha=None, content_hash="abcdef1234567890"),
            },
            results=RunResults(
                call_count=4,
                closure_passed=True,
                misclosure_ft=0.0,
                area_sq_ft=10000.0,
                confidence_score=0.9,
                warnings=[],
            ),
            parser_version="0.4.0",
        )

        output = format_comparison_table([manifest])
        assert "abcdef1" in output


def test_manifest_reader_cannot_mix_two_versions(tmp_path: Path) -> None:
    from metesparser.run_registry import write_run_manifest

    first = _manifest(1).model_copy(update={"llm_model": "old-model"})
    second = first.model_copy(update={"llm_model": "new-model", "parser_version": "1.0.0"})
    path = write_run_manifest(first, tmp_path)
    with path.open("rb", buffering=0) as reader:
        prefix = reader.read(path.read_bytes().index(b"old-model") + len(b"old-model"))
        assert write_run_manifest(second, tmp_path) == path
        assert RunManifest.model_validate_json(prefix + reader.read()) == first
    assert RunManifest.model_validate_json(path.read_bytes()) == second
