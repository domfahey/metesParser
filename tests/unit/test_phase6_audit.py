"""Tests for Phase 6: Audit Sidecar — data models, CallExtractor audit, and PDFProcessor audit."""

import json
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from metesparser.call_extractor import CallExtractor
from metesparser.closure_checker import ClosureChecker
from metesparser.models import (
    AuditContext,
    CallAudit,
    CheckResult,
    ClosureResult,
    Decision,
    DeedCall,
    ExtractionRecord,
    LegalDescription,
    RunMetadata,
    Transformation,
    VerificationAudit,
)
from metesparser.pdf_processor import PDFProcessor


def _verified_square_calls() -> tuple[list[DeedCall], ClosureResult]:
    calls = [
        DeedCall(
            course=i + 1,
            direction_text="boundary",
            bearing_azimuth_deg_from_north=azimuth,
            distance_ft=100.0,
        )
        for i, azimuth in enumerate((0.0, 90.0, 180.0, 270.0))
    ]
    return calls, ClosureChecker.verify_closure(calls)


class TestTransformation:
    def test_frozen(self):
        t = Transformation(step="x", input="a", output="b")
        with pytest.raises(ValidationError, match="frozen_instance"):
            t.step = "y"

    def test_extra_forbidden(self):
        with pytest.raises(ValidationError, match="extra_forbidden"):
            Transformation(step="x", input="a", output="b", bogus="nope")


class TestDecision:
    def test_confidence_bounds(self):
        low = Decision(field="f", value="v", reason="r", confidence=0.0)
        high = Decision(field="f", value="v", reason="r", confidence=1.0)
        assert (low.confidence, high.confidence) == (0.0, 1.0)
        with pytest.raises(ValidationError, match="greater_than_equal"):
            Decision(field="f", value="v", reason="r", confidence=-0.1)
        with pytest.raises(ValidationError, match="less_than_equal"):
            Decision(field="f", value="v", reason="r", confidence=1.1)


class TestAuditContext:
    def test_json_roundtrip(self):
        ctx = AuditContext(
            run_metadata=RunMetadata(
                parser_version="0.2.0",
                llm_provider="openai",
                llm_model="gpt-5.2",
                prompt_hash="abc",
                timestamp_utc=datetime(2026, 2, 16, tzinfo=UTC),
                source_pdf="test.pdf",
                cache_enabled=False,
            ),
            extraction_record=ExtractionRecord(
                raw_llm_response="BEGINNING at...",
                normalized_text="BEGINNING at...",
            ),
            call_audits=[
                CallAudit(
                    course=1,
                    source_excerpt="thence North 100 feet",
                    transformations=[
                        Transformation(
                            step="extract_bearing",
                            input="S 56°40' W",
                            output="236.675",
                            rule="quadrant",
                        )
                    ],
                    decisions=[
                        Decision(
                            field="monument_type",
                            value="iron_pin",
                            reason="matched",
                            alternatives=["iron_rod"],
                            confidence=0.90,
                        )
                    ],
                    flags=["incomplete_bearing"],
                ),
            ],
            verification_audit=VerificationAudit(
                checks=[
                    CheckResult(
                        name="traverse_closure",
                        passed=True,
                        detail="ok",
                        inputs={"misclosure_ft": 0.003, "tolerance_ft": 0.01},
                    )
                ],
                closure_summary={"status": "EXCELLENT"},
            ),
        )
        json_str = ctx.model_dump_json(indent=2)
        restored = AuditContext.model_validate_json(json_str)
        assert restored == ctx

    def test_call_audits_are_isolated_across_runs(self):
        first, second = _make_audit_context(), _make_audit_context()
        audit = CallAudit(course=1, source_excerpt="North 100 feet to a pin")
        first.call_audits.append(audit)
        assert second.call_audits == []
        restored = AuditContext.model_validate_json(first.model_dump_json())
        assert restored.call_audits == [audit]

    def test_mutable_attribute_assignment(self):
        """AuditContext must allow setting extraction_record and verification_audit."""
        ctx = _make_audit_context()
        ctx.extraction_record = ExtractionRecord(
            raw_llm_response="raw deed",
            normalized_text="normalized deed",
        )
        ctx.verification_audit = VerificationAudit(
            checks=[CheckResult(name="traverse_closure", passed=True, detail="0.000 ft")],
            closure_summary={"status": "EXCELLENT"},
        )
        assert ctx.extraction_record.raw_llm_response == "raw deed"
        assert ctx.verification_audit.checks[0].name == "traverse_closure"
        assert ctx.verification_audit.closure_summary == {"status": "EXCELLENT"}


# ---------------------------------------------------------------------------
# CallExtractor audit tests
# ---------------------------------------------------------------------------


def _make_audit_context() -> AuditContext:
    """Helper to create a minimal AuditContext for testing."""
    return AuditContext(
        run_metadata=RunMetadata(
            parser_version="0.2.0",
            llm_provider="test",
            llm_model="test",
            prompt_hash="test",
            timestamp_utc=datetime(2026, 2, 16, tzinfo=UTC),
            source_pdf="test.pdf",
            cache_enabled=False,
        ),
    )


class TestSourceExcerptCapture:
    def test_extract_calls_populates_call_audits(self):
        ctx = _make_audit_context()
        excerpts = [
            "North 45 degrees East 100.00 feet to a point",
            "South 45 degrees East 100.00 feet to a point",
            "South 45 degrees West 100.00 feet to a point",
            "North 45 degrees West 100.00 feet to the POINT OF BEGINNING",
        ]
        text = "BEGINNING at a point; THENCE " + "; THENCE ".join(excerpts) + "."
        calls = CallExtractor.extract_calls(text, audit_context=ctx)
        assert [c.bearing_azimuth_deg_from_north for c in calls] == [45, 135, 225, 315]
        assert [(entry.course, entry.source_excerpt) for entry in ctx.call_audits] == list(
            enumerate(excerpts, start=1)
        )

    def test_extract_calls_no_audit_context(self):
        text = (
            "BEGINNING at a point; "
            "THENCE North 45 degrees East 100.00 feet to a point; "
            "THENCE South 45 degrees East 100.00 feet to a point."
        )
        calls = CallExtractor.extract_calls(text)
        assert [(c.course, c.bearing_azimuth_deg_from_north, c.distance_ft) for c in calls] == [
            (1, 45, 100),
            (2, 135, 100),
        ]


class TestTransformationRecording:
    def test_bearing_transformation_recorded(self):
        ctx = _make_audit_context()
        text = (
            "BEGINNING at a point; "
            "THENCE South 56 degrees 40 minutes West 150.00 feet to an iron pin found."
        )
        CallExtractor.extract_calls(text, audit_context=ctx)
        assert len(ctx.call_audits) == 1
        audit = ctx.call_audits[0]
        step_names = [t.step for t in audit.transformations]
        assert "extract_bearing" in step_names
        assert "compute_azimuth" in step_names

    def test_monument_decision_recorded(self):
        ctx = _make_audit_context()
        text = (
            "BEGINNING at a point; THENCE North 45 degrees East 100.00 feet to an iron pin found."
        )
        CallExtractor.extract_calls(text, audit_context=ctx)
        assert len(ctx.call_audits) == 1
        audit = ctx.call_audits[0]
        monument_decisions = [d for d in audit.decisions if d.field == "monument_type"]
        assert len(monument_decisions) == 1
        assert monument_decisions[0].value == "iron_pin"
        assert monument_decisions[0].confidence >= 0.8

    def test_monument_status_decision_recorded(self):
        ctx = _make_audit_context()
        text = (
            "BEGINNING at a point; THENCE North 45 degrees East 100.00 feet to an iron pin found."
        )
        CallExtractor.extract_calls(text, audit_context=ctx)
        audit = ctx.call_audits[0]
        status_decisions = [d for d in audit.decisions if d.field == "monument_status"]
        assert len(status_decisions) == 1
        assert status_decisions[0].value == "found"

    def test_incomplete_bearing_flag(self):
        ctx = _make_audit_context()
        text = "BEGINNING at a point; THENCE southwesterly 150.00 feet to a point."
        CallExtractor.extract_calls(text, audit_context=ctx)
        assert len(ctx.call_audits) == 1
        assert "incomplete_bearing" in ctx.call_audits[0].flags

    def test_exact_bearing_high_confidence(self):
        ctx = _make_audit_context()
        text = (
            "BEGINNING at a point; THENCE South 56 degrees 40 minutes West 150.00 feet to a point."
        )
        CallExtractor.extract_calls(text, audit_context=ctx)
        bearing_decisions = [
            d
            for ca in ctx.call_audits
            for d in ca.decisions
            if d.field == "bearing_azimuth_deg_from_north"
        ]
        assert len(bearing_decisions) == 1
        assert bearing_decisions[0].confidence == 0.95

    def test_malformed_call_fails_closed_and_recovery_is_explicit(self):
        """Mixed input raises by default; explicit recovery audits only accepted calls."""
        text = "THENCE North 45 degrees East 100.00 feet; THENCE N 12.5960° E 75.00 feet"

        with pytest.raises(ValueError, match=r"course 2"):
            CallExtractor.extract_calls(text, audit_context=_make_audit_context())

        ctx = _make_audit_context()
        calls = CallExtractor.extract_calls(text, audit_context=ctx, strict=False)
        assert len(calls) == 1
        assert calls[0].course == 1
        assert calls[0].bearing_azimuth_deg_from_north == pytest.approx(45.0)
        assert len(ctx.call_audits) == 1
        assert ctx.call_audits[0].course == 1
        assert ctx.call_audits[0].source_excerpt == "North 45 degrees East 100.00 feet"


# ---------------------------------------------------------------------------
# ClosureChecker verification audit tests
# ---------------------------------------------------------------------------


class TestVerificationAuditRecording:
    def test_verify_closure_populates_audit(self, deed_call_factory):
        ctx = _make_audit_context()
        calls = [
            deed_call_factory(course=1, bearing_azimuth_deg_from_north=0.0, distance_ft=100.0),
            deed_call_factory(course=2, bearing_azimuth_deg_from_north=90.0, distance_ft=100.0),
            deed_call_factory(course=3, bearing_azimuth_deg_from_north=180.0, distance_ft=100.0),
            deed_call_factory(course=4, bearing_azimuth_deg_from_north=270.0, distance_ft=100.0),
        ]
        result = ClosureChecker.verify_closure(calls, audit_context=ctx)
        assert ctx.verification_audit is not None
        assert len(ctx.verification_audit.checks) >= 3
        check_names = [c.name for c in ctx.verification_audit.checks]
        assert "traverse_closure" in check_names
        assert "interior_angles" in check_names
        assert "curve_consistency" in check_names
        assert ctx.verification_audit.closure_summary["status"] == result.get_closure_status()

    def test_verify_closure_no_audit_context(self, deed_call_factory):
        calls = [
            deed_call_factory(course=1, bearing_azimuth_deg_from_north=0.0, distance_ft=100.0),
            deed_call_factory(course=2, bearing_azimuth_deg_from_north=90.0, distance_ft=100.0),
            deed_call_factory(course=3, bearing_azimuth_deg_from_north=180.0, distance_ft=100.0),
            deed_call_factory(course=4, bearing_azimuth_deg_from_north=270.0, distance_ft=100.0),
        ]
        result = ClosureChecker.verify_closure(calls)
        assert result.closure_passed  # normal behavior unchanged

    def test_traverse_closure_check_has_inputs(self, deed_call_factory):
        ctx = _make_audit_context()
        calls = [
            deed_call_factory(course=1, bearing_azimuth_deg_from_north=0.0, distance_ft=100.0),
            deed_call_factory(course=2, bearing_azimuth_deg_from_north=90.0, distance_ft=100.0),
            deed_call_factory(course=3, bearing_azimuth_deg_from_north=180.0, distance_ft=100.0),
            deed_call_factory(course=4, bearing_azimuth_deg_from_north=270.0, distance_ft=100.0),
        ]
        ClosureChecker.verify_closure(calls, audit_context=ctx)
        closure_check = next(
            c for c in ctx.verification_audit.checks if c.name == "traverse_closure"
        )
        assert "misclosure_total_ft" in closure_check.inputs
        assert "tolerance_ft" in closure_check.inputs
        assert closure_check.passed is True

    def test_closure_summary_has_precision_ratio(self, deed_call_factory):
        ctx = _make_audit_context()
        calls = [
            deed_call_factory(course=1, bearing_azimuth_deg_from_north=0.0, distance_ft=100.0),
            deed_call_factory(course=2, bearing_azimuth_deg_from_north=90.0, distance_ft=100.0),
            deed_call_factory(course=3, bearing_azimuth_deg_from_north=180.0, distance_ft=100.0),
            deed_call_factory(course=4, bearing_azimuth_deg_from_north=270.0, distance_ft=100.0),
        ]
        ClosureChecker.verify_closure(calls, audit_context=ctx)
        summary = ctx.verification_audit.closure_summary
        assert "misclosure_ft" in summary
        assert "area_sq_ft" in summary
        assert "perimeter_ft" in summary
        assert "confidence_score" in summary
        assert "status" in summary

    def test_bearing_reversal_check_recorded(self, deed_call_factory):
        ctx = _make_audit_context()
        # Two adjacent courses ~180 degrees apart should trigger reversal warning
        calls = [
            deed_call_factory(course=1, bearing_azimuth_deg_from_north=0.0, distance_ft=100.0),
            deed_call_factory(course=2, bearing_azimuth_deg_from_north=179.0, distance_ft=100.0),
            deed_call_factory(course=3, bearing_azimuth_deg_from_north=270.0, distance_ft=100.0),
            deed_call_factory(course=4, bearing_azimuth_deg_from_north=90.0, distance_ft=100.0),
        ]
        ClosureChecker.verify_closure(calls, audit_context=ctx)
        reversal_check = next(
            c for c in ctx.verification_audit.checks if c.name == "bearing_reversals"
        )
        assert reversal_check.passed is False


# ---------------------------------------------------------------------------
# CSVBuilder audit JSON + HTML report tests
# ---------------------------------------------------------------------------


class TestAuditJsonSerialization:
    def test_audit_json_written_alongside_csv(self, tmp_path):
        from metesparser.csv_builder import CSVBuilder

        ctx = AuditContext(
            run_metadata=RunMetadata(
                parser_version="0.2.0",
                llm_provider="openai",
                llm_model="gpt-5.2",
                prompt_hash="abc123",
                timestamp_utc=datetime(2026, 2, 16, tzinfo=UTC),
                source_pdf="test.pdf",
                cache_enabled=False,
            ),
            extraction_record=ExtractionRecord(
                raw_llm_response="raw text",
                normalized_text="normalized text",
            ),
            call_audits=[
                CallAudit(course=1, source_excerpt="thence North 100 feet"),
            ],
        )

        calls, closure = _verified_square_calls()

        output_path = str(tmp_path / "test.csv")
        CSVBuilder.export_verified_csv(calls, closure, output_path, audit_context=ctx)

        audit_path = tmp_path / "test_verified.audit.json"
        assert audit_path.exists()
        data = json.loads(audit_path.read_text())
        assert data["schema_version"] == "1.0.0"
        assert data["run_metadata"]["parser_version"] == "0.2.0"
        assert len(data["call_audits"]) == 1

    def test_no_audit_json_without_context(self, tmp_path):
        from metesparser.csv_builder import CSVBuilder

        calls, closure = _verified_square_calls()

        output_path = str(tmp_path / "test.csv")
        CSVBuilder.export_verified_csv(calls, closure, output_path)
        audit_path = tmp_path / "test_verified.audit.json"
        assert not audit_path.exists()


class TestAuditReporter:
    def test_generate_html_contains_key_sections(self):
        from metesparser.audit_reporter import AuditReporter

        ctx = AuditContext(
            run_metadata=RunMetadata(
                parser_version="0.2.0",
                llm_provider="openai",
                llm_model="gpt-5.2",
                prompt_hash="abc123",
                timestamp_utc=datetime(2026, 2, 16, tzinfo=UTC),
                source_pdf="test_deed.pdf",
                cache_enabled=False,
            ),
            extraction_record=ExtractionRecord(
                raw_llm_response="BEGINNING at an iron pin...",
                normalized_text="BEGINNING at an iron pin...",
                llm_confidence=0.85,
            ),
            call_audits=[
                CallAudit(
                    course=1,
                    source_excerpt="thence S 56 deg 40 min W 150.00 feet to an iron pin found",
                    transformations=[
                        Transformation(
                            step="extract_bearing",
                            input="S 56 deg 40 min W",
                            output="236.675",
                        ),
                    ],
                    decisions=[
                        Decision(
                            field="monument_type",
                            value="iron_pin",
                            reason="matched pattern",
                            confidence=0.90,
                        ),
                    ],
                ),
            ],
            verification_audit=VerificationAudit(
                checks=[
                    CheckResult(name="traverse_closure", passed=True, detail="0.003 ft"),
                ],
                closure_summary={"status": "EXCELLENT", "misclosure_ft": 0.003},
            ),
        )

        html = AuditReporter.generate_html(ctx)
        assert "<!DOCTYPE html>" in html
        assert "test_deed.pdf" in html
        assert "0.2.0" in html
        assert "<style>" in html
        assert "iron_pin" in html
        assert "EXCELLENT" in html

    def test_write_report_creates_file(self, tmp_path):
        from metesparser.audit_reporter import AuditReporter

        ctx = _make_audit_context()
        ctx.call_audits.append(CallAudit(course=1, source_excerpt="N 45° E to Smith & Jones"))
        output_path = tmp_path / "test.audit.html"
        AuditReporter.write_report(ctx, output_path)
        content = output_path.read_text(encoding="utf-8")
        assert "<!DOCTYPE html>" in content
        assert "test.pdf" in content
        assert "N 45° E to Smith &amp; Jones" in content
        assert "N 45° E to Smith & Jones" not in content

    def test_confidence_color_coding(self):
        from metesparser.audit_reporter import AuditReporter

        assert AuditReporter._confidence_class(0.95) == "confidence-high"
        assert AuditReporter._confidence_class(0.65) == "confidence-medium"
        assert AuditReporter._confidence_class(0.30) == "confidence-low"

    def test_html_escapes_user_content(self):
        from metesparser.audit_reporter import AuditReporter

        ctx = AuditContext(
            run_metadata=RunMetadata(
                parser_version="0.2.0",
                llm_provider="test",
                llm_model="test",
                prompt_hash="test",
                timestamp_utc=datetime(2026, 2, 16, tzinfo=UTC),
                source_pdf="test.pdf",
                cache_enabled=False,
            ),
            call_audits=[
                CallAudit(
                    course=1,
                    source_excerpt='<script>alert("xss")</script> thence North 100 feet',
                ),
            ],
        )
        html = AuditReporter.generate_html(ctx)
        assert "<script>" not in html
        assert "&lt;script&gt;" in html

    def test_html_escapes_decision_field_names(self):
        """S-5: Decision field names should be html-escaped in report output."""
        from metesparser.audit_reporter import AuditReporter

        ctx = AuditContext(
            run_metadata=RunMetadata(
                parser_version="0.2.0",
                llm_provider="test",
                llm_model="test",
                prompt_hash="test",
                timestamp_utc=datetime(2026, 2, 16, tzinfo=UTC),
                source_pdf="test.pdf",
                cache_enabled=False,
            ),
            call_audits=[
                CallAudit(
                    course=1,
                    source_excerpt="test",
                    decisions=[
                        Decision(
                            field='<img src="x">',
                            value="safe_value",
                            reason="test",
                            confidence=0.9,
                        ),
                    ],
                ),
            ],
        )
        html = AuditReporter.generate_html(ctx)
        assert '<img src="x">' not in html
        assert "&lt;img" in html

    def test_no_dead_confidence_bar_css(self):
        """S-3: Dead .confidence-bar CSS class should be removed."""
        from metesparser.audit_reporter import AuditReporter

        css = AuditReporter._css()
        assert ".confidence-bar" not in css

    def test_renders_confidence_signals_transformation_rule_and_empty_section_guards(self):
        """Confidence signals table, transformation rule, and None-section guards render cleanly."""
        from metesparser.audit_reporter import AuditReporter

        empty_html = AuditReporter.generate_html(_make_audit_context())
        assert "<summary>Extraction</summary>" not in empty_html
        assert "<summary>Verification</summary>" not in empty_html

        ctx = AuditContext(
            run_metadata=RunMetadata(
                parser_version="0.2.0",
                llm_provider="gemini",
                llm_model="gemini-3.6-flash",
                prompt_hash="abc",
                timestamp_utc=datetime(2026, 2, 16, tzinfo=UTC),
                source_pdf="signals.pdf",
                cache_enabled=True,
            ),
            extraction_record=ExtractionRecord(
                raw_llm_response="raw text",
                normalized_text="normalized text",
                llm_confidence=0.85,
                confidence_signals={"has_pob": True, "has_plss": False},
            ),
            call_audits=[
                CallAudit(
                    course=1,
                    source_excerpt="THENCE N 45° E 100 ft",
                    transformations=[
                        Transformation(
                            step="extract_bearing",
                            input="N 45° E",
                            output="45.0",
                            rule="QUADRANT_PATTERN",
                        )
                    ],
                )
            ],
        )
        html = AuditReporter.generate_html(ctx)
        assert "<h4>Confidence Signals</h4>" in html
        assert "<tr><td>has_pob</td><td class='pass'>PASS</td></tr>" in html
        assert "<tr><td>has_plss</td><td class='fail'>FAIL</td></tr>" in html
        assert "<em>(rule: QUADRANT_PATTERN)</em>" in html

    def test_html_report_written_alongside_csv(self, tmp_path):
        from metesparser.csv_builder import CSVBuilder

        ctx = AuditContext(
            run_metadata=RunMetadata(
                parser_version="0.2.0",
                llm_provider="test",
                llm_model="test",
                prompt_hash="test",
                timestamp_utc=datetime(2026, 2, 16, tzinfo=UTC),
                source_pdf="test.pdf",
                cache_enabled=False,
            ),
        )
        calls, closure = _verified_square_calls()
        output_path = str(tmp_path / "test.csv")
        CSVBuilder.export_verified_csv(calls, closure, output_path, audit_context=ctx)
        saved = json.loads((tmp_path / "test_verified.audit.json").read_bytes())
        assert saved["run_metadata"] == ctx.run_metadata.model_dump(mode="json")
        html_content = (tmp_path / "test_verified.audit.html").read_text(encoding="utf-8")
        assert "test.pdf" in html_content
        assert "0.2.0" in html_content


# ---------------------------------------------------------------------------
# PDFProcessor audit integration tests
# ---------------------------------------------------------------------------

_SAMPLE_LEGAL_TEXT = (
    "BEGINNING at an iron pin found; "
    "THENCE South 33 degrees East 60.00 feet to a point; "
    "THENCE South 56 degrees West 125.00 feet to corner; "
    "THENCE North 33 degrees West 60.00 feet to a point; "
    "THENCE North 56 degrees East 125.00 feet to the "
    "POINT OF BEGINNING. Section 12, Township 15 North."
)


def _make_mock_client(
    extract_text_return: str = "Full document text from PDF",
    extract_legal_return: str = _SAMPLE_LEGAL_TEXT.replace("feet", "ft"),
    normalize_return: str | None = None,
) -> MagicMock:
    """Build a MagicMock that satisfies the BaseLLMClient protocol.

    By default ``side_effect`` expects 1 ``generate_text`` call (Stage 2:
    ``extract_legal_description``); pass ``normalize_return`` when opting into
    Stage 3 (``skip_llm_normalize=False``) for 2 ``generate_text`` calls.
    Call ``_assert_mock_client_exhausted(mock)`` after processing to verify
    no unexpected extra calls were made.
    """
    mock = MagicMock()
    mock.generate_text_with_pdf.return_value = extract_text_return
    side_effects = [extract_legal_return]
    if normalize_return is not None:
        side_effects.append(normalize_return)
    mock.generate_text.side_effect = side_effects
    return mock


def _assert_mock_client_exhausted(mock: MagicMock, *, expected_calls: int = 1) -> None:
    """Verify mock_client received exactly the expected number of LLM calls."""
    assert mock.generate_text.call_count == expected_calls, (
        f"Expected {expected_calls} generate_text calls, got {mock.generate_text.call_count}"
    )


class TestPDFProcessorAudit:
    """Test PDFProcessor audit context creation."""

    def test_process_deed_pdf_returns_audit_context(self):
        """audit=True returns (LegalDescription, AuditContext) tuple."""
        mock_client = _make_mock_client()
        processor = PDFProcessor(client=mock_client, cache=False)
        result = processor.process_deed_pdf("/fake/path.pdf", audit=True)

        assert isinstance(result, tuple)
        assert len(result) == 2
        legal_desc, ctx = result
        assert isinstance(legal_desc, LegalDescription)
        assert isinstance(ctx, AuditContext)
        assert ctx.run_metadata.source_pdf == "path.pdf"
        import metesparser

        assert ctx.run_metadata.parser_version == metesparser.__version__
        _assert_mock_client_exhausted(mock_client)

    def test_process_deed_pdf_default_returns_legal_desc(self):
        """Default (audit=False) returns LegalDescription directly."""
        mock_client = _make_mock_client()
        processor = PDFProcessor(client=mock_client, cache=False)
        result = processor.process_deed_pdf("/fake/path.pdf")

        assert isinstance(result, LegalDescription)
        assert result.source_doc == "path.pdf"
        assert [(c.bearing_azimuth_deg_from_north, c.distance_ft) for c in result.calls] == [
            (147, 60),
            (236, 125),
            (327, 60),
            (56, 125),
        ]
        assert (result.section, result.township) == ("12", "15 N")
        _assert_mock_client_exhausted(mock_client)

    def test_audit_captures_extraction_record(self):
        """AuditContext captures raw LLM response and leaves normalized_text equal by default."""
        raw_llm = _SAMPLE_LEGAL_TEXT.replace("feet", "ft")
        mock_client = _make_mock_client(extract_legal_return=raw_llm)
        processor = PDFProcessor(client=mock_client, cache=False)
        _, ctx = processor.process_deed_pdf("/fake/deed.pdf", audit=True)

        assert ctx.extraction_record is not None
        assert ctx.extraction_record.raw_llm_response == raw_llm
        assert ctx.extraction_record.normalized_text == raw_llm
        assert [s.stage for s in ctx.extraction_record.llm_stages] == [
            "extract_text_from_pdf",
            "extract_legal_description",
        ]
        _assert_mock_client_exhausted(mock_client, expected_calls=1)

    def test_audit_captures_stage3_normalization_when_opted_in(self):
        """skip_llm_normalize=False runs Stage 3 and records normalize_text provenance."""
        raw_llm = _SAMPLE_LEGAL_TEXT.replace("feet", "ft")
        normalized = _SAMPLE_LEGAL_TEXT
        mock_client = _make_mock_client(
            extract_legal_return=raw_llm,
            normalize_return=normalized,
        )
        processor = PDFProcessor(client=mock_client, cache=False, skip_llm_normalize=False)
        _, ctx = processor.process_deed_pdf("/fake/deed.pdf", audit=True)

        assert ctx.extraction_record is not None
        assert ctx.extraction_record.raw_llm_response == raw_llm
        assert ctx.extraction_record.normalized_text == normalized
        assert [s.stage for s in ctx.extraction_record.llm_stages] == [
            "extract_text_from_pdf",
            "extract_legal_description",
            "normalize_text",
        ]
        assert ctx.run_metadata.prompt_hash == processor._compute_prompt_hash("normalize_text")
        _assert_mock_client_exhausted(mock_client, expected_calls=2)

    def test_process_legal_text_respects_skip_llm_normalize_override_provenance(self):
        """Direct process_legal_text(..., skip_llm_normalize=...) records matching provenance."""
        mock_client = _make_mock_client()
        processor = PDFProcessor(client=mock_client, cache=False, skip_llm_normalize=True)

        result = processor.process_legal_text(
            "/fake/deed.pdf",
            legal_desc_text=_SAMPLE_LEGAL_TEXT,
            normalized_text=_SAMPLE_LEGAL_TEXT,
            audit=True,
            skip_llm_normalize=False,
        )
        assert isinstance(result, tuple)
        legal_desc, ctx = result
        assert legal_desc.num_calls() == 4
        assert ctx.run_metadata.config["skip_llm_normalize"] is False
        assert ctx.run_metadata.prompt_hash == processor._compute_prompt_hash("normalize_text")

    def test_audit_captures_llm_confidence(self):
        """AuditContext captures LLM confidence score."""
        mock_client = _make_mock_client()
        processor = PDFProcessor(client=mock_client, cache=False)
        _, ctx = processor.process_deed_pdf("/fake/deed.pdf", audit=True)

        assert ctx.extraction_record is not None
        assert isinstance(ctx.extraction_record.llm_confidence, float)
        assert 0.0 <= ctx.extraction_record.llm_confidence <= 1.0

    def test_audit_llm_provider_detection_openai(self):
        """LLM provider is detected as 'openai' when using OpenAIClient."""
        mock_client = _make_mock_client()
        # Patch the inner client to look like an OpenAIClient
        with patch.object(PDFProcessor, "_unwrap_client") as unwrap:
            from metesparser.llm_clients import OpenAIClient

            fake_openai = MagicMock(spec=OpenAIClient)
            fake_openai.model = "gpt-5.2"
            unwrap.return_value = fake_openai

            processor = PDFProcessor(client=mock_client, cache=False)
            _, ctx = processor.process_deed_pdf("/fake/deed.pdf", audit=True)

            assert ctx.run_metadata.llm_provider == "openai"
            assert ctx.run_metadata.llm_model == "gpt-5.2"

    def test_audit_llm_provider_detection_gemini(self):
        """LLM provider is detected as 'gemini' in both stage records and RunMetadata."""
        mock_client = _make_mock_client()
        with patch.object(PDFProcessor, "_unwrap_client") as unwrap:
            from metesparser.llm_clients import GeminiClient

            fake_gemini = MagicMock(spec=GeminiClient)
            fake_gemini.model = "gemini-3.6-flash"
            unwrap.return_value = fake_gemini

            processor = PDFProcessor(client=mock_client, cache=False)
            _, ctx = processor.process_deed_pdf("/fake/deed.pdf", audit=True)

            assert ctx.run_metadata.llm_provider == "gemini"
            assert ctx.run_metadata.llm_model == "gemini-3.6-flash"
            assert ctx.extraction_record is not None
            assert [s.stage for s in ctx.extraction_record.llm_stages] == [
                "extract_text_from_pdf",
                "extract_legal_description",
            ]
            assert all(stage.provider == "gemini" for stage in ctx.extraction_record.llm_stages)

    def test_audit_llm_provider_detection_unknown(self):
        """Unknown client types get provider='unknown'."""
        mock_client = _make_mock_client()
        processor = PDFProcessor(client=mock_client, cache=False)
        _, ctx = processor.process_deed_pdf("/fake/deed.pdf", audit=True)

        # MagicMock is not OpenAIClient or GeminiClient
        assert ctx.run_metadata.llm_provider == "unknown"

    def test_audit_prompt_hash_is_sha256(self):
        """Prompt hash should be a 64-char hex string matching extract_legal_description."""
        mock_client = _make_mock_client()
        processor = PDFProcessor(client=mock_client, cache=False)
        _, ctx = processor.process_deed_pdf("/fake/deed.pdf", audit=True)

        assert len(ctx.run_metadata.prompt_hash) == 64
        # Should be valid hex
        int(ctx.run_metadata.prompt_hash, 16)
        assert ctx.run_metadata.prompt_hash == processor._compute_prompt_hash(
            "extract_legal_description"
        )

    def test_audit_config_snapshot(self):
        """RunMetadata.config includes closure_tolerance_ft and distance_unit."""
        mock_client = _make_mock_client()
        processor = PDFProcessor(client=mock_client, cache=False)
        _, ctx = processor.process_deed_pdf("/fake/deed.pdf", audit=True)

        assert ctx.run_metadata.config["closure_tolerance_ft"] == 0.01
        assert ctx.run_metadata.config["distance_unit"] == "feet"
        assert "log_level" in ctx.run_metadata.config

    def test_audit_call_audits_populated_via_pipeline(self):
        """Critical: call_audits must be populated when audit=True (pipeline threading)."""
        mock_client = _make_mock_client()
        processor = PDFProcessor(client=mock_client, cache=False)
        legal_desc, ctx = processor.process_deed_pdf("/fake/deed.pdf", audit=True)

        # The sample text has 4 bearing calls — all should have CallAudit entries
        assert len(ctx.call_audits) == len(legal_desc.calls) == 4
        assert [ca.source_excerpt for ca in ctx.call_audits] == [
            "South 33 degrees East 60.00 ft to a point",
            "South 56 degrees West 125.00 ft to corner",
            "North 33 degrees West 60.00 ft to a point",
            "North 56 degrees East 125.00 ft to the POINT OF BEGINNING.",
        ]

        # Each call audit records the exact deterministic parsing transformation steps
        for ca in ctx.call_audits:
            assert [t.step for t in ca.transformations] == [
                "extract_bearing",
                "compute_azimuth",
                "extract_distance",
            ]


class TestLLMConfidenceScoring:
    """Test _compute_llm_confidence heuristic."""

    def test_high_confidence_complete_description(self):
        text = (
            "BEGINNING at an iron pin found; "
            "THENCE South 33 degrees East 60.00 feet; "
            "THENCE South 56 degrees West 125.00 feet; "
            "THENCE North 33 degrees West 60.00 feet; "
            "THENCE North 56 degrees East 125.00 feet to the "
            "POINT OF BEGINNING. Section 12, Township 15 North."
        )
        confidence, signals = PDFProcessor._compute_llm_confidence(text)
        assert confidence >= 0.8
        assert signals["has_pob"] is True
        assert signals["has_bearing_calls"] is True
        assert signals["has_closure_language"] is True

    def test_low_confidence_garbled(self):
        # Non-ASCII garbled characters fail no_garbled_chars too -> 0.0 score
        text = "Th3nc3 \ufffd\ufffd\ufffd @#$ \x00\x01\x02"
        confidence, signals = PDFProcessor._compute_llm_confidence(text)
        assert confidence == pytest.approx(0.0)
        assert all(v is False for v in signals.values())

    def test_missing_closure_reduces_confidence(self):
        open_text = (
            "BEGINNING at a point; "
            "THENCE North 45 degrees East 100.00 feet; "
            "THENCE South 45 degrees East 100.00 feet; "
            "THENCE South 45 degrees West 100.00 feet."
        )
        closed_text = open_text.removesuffix(".") + " to the POINT OF BEGINNING."

        open_confidence, open_signals = PDFProcessor._compute_llm_confidence(open_text)
        closed_confidence, closed_signals = PDFProcessor._compute_llm_confidence(closed_text)

        assert open_signals["has_closure_language"] is False
        assert closed_signals["has_closure_language"] is True
        assert closed_confidence - open_confidence == pytest.approx(0.15)

    def test_empty_text(self):
        confidence, signals = PDFProcessor._compute_llm_confidence("")
        assert confidence == pytest.approx(0.10)
        assert signals == {
            "has_pob": False,
            "has_bearing_calls": False,
            "has_closure_language": False,
            "has_distances": False,
            "text_length_reasonable": False,
            "has_plss": False,
            "no_garbled_chars": True,
        }

    def test_all_signals_present(self):
        """When all signals present, confidence should be 1.0."""
        text = (
            "BEGINNING at an iron pin found in Section 12, Township 15 North, Range 3 East; "
            "THENCE South 33 degrees East 60.00 feet; "
            "THENCE South 56 degrees West 125.00 feet; "
            "THENCE North 33 degrees West 60.00 feet; "
            "THENCE North 56 degrees East 125.00 feet to the "
            "POINT OF BEGINNING."
        )
        confidence, signals = PDFProcessor._compute_llm_confidence(text)
        assert confidence == 1.0
        assert all(signals.values())

    def test_only_pob_signal(self):
        """Only the POB deed signal is present; length and text sanity still contribute."""
        text = "POB " + "legal description text " * 3
        confidence, signals = PDFProcessor._compute_llm_confidence(text)
        assert signals["has_pob"] is True
        assert signals["has_bearing_calls"] is False
        assert signals["has_distances"] is False
        assert signals["has_closure_language"] is False
        assert signals["has_plss"] is False
        assert signals["text_length_reasonable"] is True
        assert signals["no_garbled_chars"] is True
        assert confidence == pytest.approx(0.40)

    def test_garbled_non_ascii_fails_signal(self):
        """Text with >5% non-ASCII (excluding DMS symbols) fails no_garbled_chars."""
        # Build a string that's 10% non-ASCII junk
        junk = "\xff" * 10 + "a" * 90
        _, signals = PDFProcessor._compute_llm_confidence(junk)
        assert signals["no_garbled_chars"] is False

    def test_dms_symbols_not_counted_as_garbled(self):
        """Degree/minute/second symbols should not trigger garbled detection."""
        text = (
            "BEGINNING at a point; "
            "THENCE S 33\u00b020\u203200\u2033 E 60.00 feet to the POINT OF BEGINNING."
        )
        _, signals = PDFProcessor._compute_llm_confidence(text)
        assert signals["no_garbled_chars"] is True

    def test_bare_beginning_not_matched_as_pob(self):
        """I-2: Bare word 'BEGINNING' in non-deed context should not trigger has_pob."""
        text = "BEGINNING of the fiscal year, the department reviewed its policies."
        _, signals = PDFProcessor._compute_llm_confidence(text)
        assert signals["has_pob"] is False

    def test_closure_language_without_trailing_punctuation(self):
        """S-2: 'POINT OF BEGINNING' at end-of-string (no trailing .; ) should match."""
        text = (
            "THENCE South 33 degrees East 60.00 feet; "
            "THENCE North 56 degrees East 125.00 feet to the "
            "POINT OF BEGINNING"
        )
        _, signals = PDFProcessor._compute_llm_confidence(text)
        assert signals["has_closure_language"] is True
