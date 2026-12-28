"""Identity and delegation parity tests for thin monolith package facades."""

from __future__ import annotations

import inspect
import json
from datetime import UTC, datetime
from pathlib import Path

import mp_bearing
import mp_bearing.azimuth as pkg_azimuth
import mp_bearing.curves as pkg_curves
import mp_bearing.deltas as pkg_deltas
import mp_export.audit_html as pkg_audit_html
import mp_models
import mp_ocr.cache as pkg_cache
import mp_ocr.clients as pkg_clients
import mp_ocr.extract as pkg_extract
import pytest

import metesparser.audit_reporter as mono_audit_reporter
import metesparser.bearing_converter as mono_bearing
import metesparser.llm_cache as mono_cache
import metesparser.llm_clients as mono_clients
import metesparser.pdf_processor as mono_pdf
from metesparser.models import (
    AuditContext,
    CheckResult,
    DeedCall,
    ExtractionRecord,
    LLMStageRecord,
    Point,
    RunMetadata,
    VerificationAudit,
)


class TestLlmClientAndCacheReExports:
    """metesparser.llm_clients and metesparser.llm_cache directly re-export mp_ocr."""

    def test_llm_clients_reexports_mp_ocr_clients_identically(self) -> None:
        for symbol in (
            "BaseLLMClient",
            "OpenAIClient",
            "GeminiClient",
            "OpenRouterClient",
            "LLMClientError",
            "LLMConfigurationError",
            "_read_pdf",
            "_read_image",
            "_validate_image_paths",
            "_MAX_PDF_BYTES",
            "_MAX_IMAGE_BYTES",
            "_IMAGE_MIME_TYPES",
            "_is_retryable_status",
            "_has_invalid_header_chars",
        ):
            assert getattr(mono_clients, symbol) is getattr(pkg_clients, symbol), symbol

    def test_llm_cache_reexports_mp_ocr_cache_identically(self) -> None:
        for symbol in (
            "CachedLLMClient",
            "_unwrap_client_chain",
            "_is_cache_wrapper",
            "_CACHE_KEY_VERSION",
            "_MODEL_CONFIG_FIELDS",
            "_SHARED_CLIENT_ALIASES",
        ):
            assert getattr(mono_cache, symbol) is getattr(pkg_cache, symbol), symbol


class TestPdfProcessorFacade:
    """metesparser.pdf_processor.PDFProcessor subclasses mp_ocr.extract.PDFProcessor."""

    def test_subclasses_package_pdf_processor_and_accepts_audit_flag(self, tmp_path: Path) -> None:
        assert issubclass(mono_pdf.PDFProcessor, pkg_extract.PDFProcessor)

        for method_name in (
            "extract_text_from_pdf",
            "extract_legal_description",
            "normalize_legal_description",
        ):
            mono_sig = inspect.signature(getattr(mono_pdf.PDFProcessor, method_name))
            pkg_sig = inspect.signature(getattr(pkg_extract.PDFProcessor, method_name))
            assert "audit" in mono_sig.parameters, method_name
            assert mono_sig.parameters["audit"].default is False
            assert mono_sig == pkg_sig

        class RecordingClient:
            model = "facade-test-model"

            def generate_text_with_pdf(
                self, prompt: str, pdf_path: str, *, response_mime_type: str | None = None
            ) -> str:
                return "OCR RAW"

            def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
                return "BEGINNING at a point; THENCE N 0° E 100 feet to the POINT OF BEGINNING."

        pdf = tmp_path / "deed.pdf"
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        proc = mono_pdf.PDFProcessor(
            client=RecordingClient(), cache=False, skip_llm_normalize=False
        )

        assert proc.extract_text_from_pdf(str(pdf), audit=True) == "OCR RAW"
        stages = proc.pop_audit_stage_records()
        assert [s.stage for s in stages] == ["extract_text_from_pdf"]

        legal = proc.extract_legal_description(str(pdf), audit=True)
        norm = proc.normalize_legal_description(legal, audit=True)
        assert "100 feet" in norm
        stages = proc.pop_audit_stage_records()
        assert [s.stage for s in stages] == [
            "extract_text_from_pdf",
            "extract_legal_description",
            "normalize_text",
        ]

    def test_monolith_calls_prompt_has_parseable_json_example(self) -> None:
        prompt = Path(mono_pdf.__file__).parent / "prompts" / "extract_calls.yaml"
        example = (
            prompt.read_text(encoding="utf-8").split("<json_schema>")[1].split("</json_schema>")[0]
        )
        assert json.loads(example)["calls"][0]["course"] == 1

    def test_prompts_directories_remain_byte_identical(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        pkg_prompts = repo_root / "packages" / "mp-ocr" / "src" / "mp_ocr" / "prompts"
        root_prompts = repo_root / "prompts"
        mono_prompts = repo_root / "src" / "metesparser" / "prompts"

        pkg_files = sorted(p.name for p in pkg_prompts.glob("*.yaml"))
        assert len(pkg_files) == 5
        assert sorted(p.name for p in root_prompts.glob("*.yaml")) == pkg_files
        assert sorted(p.name for p in mono_prompts.glob("*.yaml")) == pkg_files
        for name in pkg_files:
            expected = (pkg_prompts / name).read_bytes()
            assert (root_prompts / name).read_bytes() == expected
            assert (mono_prompts / name).read_bytes() == expected


class TestAuditReporterFacade:
    """metesparser.audit_reporter delegates HTML generation to mp_export.audit_html."""

    def test_generate_html_and_write_report_match_package_output(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        ts = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
        stage_kwargs = {
            "stage": "extract_text_from_pdf",
            "prompt": "Prompt <1>",
            "prompt_sha256": "a" * 64,
            "response": "Response & text",
            "response_sha256": "b" * 64,
            "provider": "openai",
            "model": "gpt-5.2",
            "requested_model": "primary",
        }
        mono_ctx = AuditContext(
            run_metadata=RunMetadata(
                parser_version="0.7.1",
                llm_provider="openai",
                llm_model="gpt-5.2",
                prompt_hash="abc123",
                timestamp_utc=ts,
                source_pdf="sample.pdf",
                cache_enabled=True,
            ),
            extraction_record=ExtractionRecord(
                raw_llm_response="RAW",
                normalized_text="NORM",
                llm_confidence=0.85,
                confidence_signals={"has_pob": True},
                llm_stages=[LLMStageRecord(**stage_kwargs)],
            ),
            verification_audit=VerificationAudit(
                checks=[
                    CheckResult(name="traverse_closure", status="passed", detail="0.000 ft"),
                    CheckResult(
                        name="interior_angles",
                        status="not_applicable",
                        reason="curved_boundary",
                        detail="Skipped",
                    ),
                ],
                closure_summary={"misclosure_ft": "0.0000"},
            ),
        )
        pkg_ctx = mp_models.AuditContext.model_validate(mono_ctx.model_dump())
        assert pkg_ctx.extraction_record.llm_stages[0].requested_model == "primary"
        assert pkg_ctx.extraction_record.llm_stages[0].model == "gpt-5.2"

        expected_html = pkg_audit_html.generate_html(pkg_ctx)
        pkg_out = tmp_path / "pkg.html"
        pkg_audit_html.write_report(pkg_ctx, pkg_out)

        delegated: list[str] = []
        orig_gen = pkg_audit_html.generate_html
        orig_write = pkg_audit_html.write_report

        def _spy_gen(ctx: mp_models.AuditContext) -> str:
            delegated.append("generate_html")
            assert isinstance(ctx, mp_models.AuditContext)
            return orig_gen(ctx)

        def _spy_write(ctx: mp_models.AuditContext, path: Path) -> None:
            delegated.append("write_report")
            assert isinstance(ctx, mp_models.AuditContext)
            orig_write(ctx, path)

        monkeypatch.setattr(pkg_audit_html, "generate_html", _spy_gen)
        monkeypatch.setattr(pkg_audit_html, "write_report", _spy_write)

        assert mono_audit_reporter.AuditReporter.generate_html(mono_ctx) == expected_html
        # Package AuditContext is also accepted directly without failing conversion
        assert mono_audit_reporter.AuditReporter.generate_html(pkg_ctx) == expected_html

        mono_out = tmp_path / "mono.html"
        mono_audit_reporter.AuditReporter.write_report(mono_ctx, mono_out)
        assert mono_out.read_text(encoding="utf-8") == pkg_out.read_text(encoding="utf-8")
        # write_report delegates to pkg_audit_html.write_report, which internally calls generate_html
        assert delegated == ["generate_html", "generate_html", "write_report", "generate_html"]


class TestBearingConverterFacade:
    """metesparser.bearing_converter.BearingConverter delegates math to mp_bearing."""

    def test_constants_and_math_delegate_to_mp_bearing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bc = mono_bearing.BearingConverter
        assert bc.QUADRANT_PATTERN is mp_bearing.QUADRANT_PATTERN
        assert bc.COMPASS_POINTS == mp_bearing.COMPASS_POINTS

        # Verify actual delegation (not duplicate implementation) across submodules
        calls_seen: list[str] = []

        orig_q2a = pkg_azimuth.quadrant_to_azimuth
        orig_deltas = pkg_deltas.calculate_deltas
        orig_missing = pkg_curves.calculate_missing_curve_elements
        orig_endpoint = pkg_curves.compute_curve_endpoint

        def _spy_q2a(c1: str, deg: float, c2: str) -> float:
            calls_seen.append("quadrant_to_azimuth")
            return orig_q2a(c1, deg, c2)

        def _spy_deltas(az: float, dist: float) -> tuple[float, float]:
            calls_seen.append("calculate_deltas")
            return orig_deltas(az, dist)

        def _spy_missing(**kw: float | None) -> dict[str, float]:
            calls_seen.append("calculate_missing_curve_elements")
            return orig_missing(**kw)

        def _spy_endpoint(
            start: mp_models.Point, az: float, r: float, d: float, cdir: str
        ) -> mp_models.Point:
            calls_seen.append("compute_curve_endpoint")
            assert isinstance(start, mp_models.Point)
            return orig_endpoint(start, az, r, d, cdir)

        monkeypatch.setattr(pkg_azimuth, "quadrant_to_azimuth", _spy_q2a)
        monkeypatch.setattr(pkg_deltas, "calculate_deltas", _spy_deltas)
        monkeypatch.setattr(pkg_curves, "calculate_missing_curve_elements", _spy_missing)
        monkeypatch.setattr(pkg_curves, "compute_curve_endpoint", _spy_endpoint)

        assert bc.quadrant_to_azimuth("N", 45.0, "E") == 45.0
        assert bc.calculate_deltas(90.0, 100.0) == (pytest.approx(100.0), pytest.approx(0.0))
        # Positional arguments still work even though mp_bearing is keyword-only
        solved = bc.calculate_missing_curve_elements(100.0, 90.0)
        assert solved["radius_ft"] == pytest.approx(100.0)
        props = bc.calculate_curve_properties(100.0, 90.0)
        assert props["radius_ft"] == pytest.approx(100.0)
        end = bc.compute_curve_endpoint(Point(x=0.0, y=0.0), 0.0, 100.0, 90.0, "right")
        assert isinstance(end, Point)
        assert end.x == pytest.approx(100.0)
        assert end.y == pytest.approx(100.0)

        assert calls_seen == [
            "quadrant_to_azimuth",
            "calculate_deltas",
            "calculate_missing_curve_elements",
            "compute_curve_endpoint",
        ]

    def test_enrich_call_with_azimuth_preserves_blocking_notes(self) -> None:
        call = DeedCall(
            course=1,
            direction_text="due East",
            distance_ft=50.0,
            notes="incomplete bearing - cardinal only; non-boundary tract",
        )
        enriched = mono_bearing.BearingConverter.enrich_call_with_azimuth(call)
        assert enriched.bearing_azimuth_deg_from_north == 90.0
        assert enriched.notes == "non-boundary tract"
