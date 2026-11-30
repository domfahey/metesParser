"""Tests for skip_llm_normalize (default True) and triage_primary_pages in Pipeline."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import structlog.testing
from mp_models import AuditContext, ClosureResult, LegalDescription
from pypdf import PdfWriter

from metesparser.models import SkippedCourse
from metesparser.pipeline import Pipeline

_TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC"
)

_CLOSED_SQUARE = (
    "BEGINNING at an iron pin found at the southwest corner; "
    "THENCE North 00 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
    "THENCE South 90 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
    "THENCE South 00 degrees 00 minutes 00 seconds West 100.00 feet to an iron pin; "
    "THENCE North 90 degrees 00 minutes 00 seconds West 100.00 feet to the POINT OF BEGINNING. "
    "CONTAINING 10,000 square feet."
)

_BROKEN_SQUARE = (
    "BEGINNING at an iron pin; "
    "THENCE North 00 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
    "THENCE South 90 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
    "THENCE South 00 degrees 00 minutes 00 seconds West 100.00 feet to an iron pin; "
    "THENCE North 90 degrees 00 minutes 00 seconds West 99.00 feet to the POINT OF BEGINNING."
)

_PAGE1_PLUS_4_TEXT = (
    "Section 12, Township 3N, Range 2W.\n"
    "BASIS OF BEARING: Assumed North along Elm Street.\n" + _CLOSED_SQUARE
)


def _make_pdf_and_png(tmp_path: Path, n_pages: int = 5) -> tuple[Path, Path]:
    pdf = tmp_path / "deed.pdf"
    writer = PdfWriter()
    for _ in range(n_pages):
        writer.add_blank_page(width=612, height=792)
    with pdf.open("wb") as handle:
        writer.write(handle)
    png = tmp_path / "page.png"
    png.write_bytes(_TINY_PNG_BYTES)
    return pdf, png


class _StubClient:
    def __init__(
        self,
        *,
        model: str = "stub-model",
        pdf_text: str = "RAW PDF TEXT",
        legal_text: str = _CLOSED_SQUARE,
        norm_text: str = _CLOSED_SQUARE,
        locate_json: str = '{"pages": [4]}',
        img_text: str = "RAW IMG TEXT",
    ) -> None:
        self.model = model
        self._pdf_text = pdf_text
        self._legal_text = legal_text
        self._norm_text = norm_text
        self._locate_json = locate_json
        self._img_text = img_text
        self.pdf_calls = 0
        self.text_calls = 0
        self.image_calls = 0
        self.seen_prompts: list[str] = []

    def generate_text_with_pdf(
        self, prompt: str, pdf_path: str, *, response_mime_type: str | None = None
    ) -> str:
        self.pdf_calls += 1
        return self._pdf_text

    def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
        self.text_calls += 1
        self.seen_prompts.append(prompt)
        if "Normalize the legal description text" in prompt:
            return self._norm_text
        return self._legal_text

    def generate_text_with_images(
        self, prompt: str, image_paths: Any, *, response_mime_type: str | None = None
    ) -> str:
        self.image_calls += 1
        if response_mime_type == "application/json":
            return self._locate_json
        return self._img_text


def test_pipeline_defaults_skip_norm_true_and_triage_false() -> None:
    pipe = Pipeline()
    assert pipe.skip_llm_normalize is True
    assert pipe.triage_primary_pages is False


def test_pipeline_skip_llm_normalize_end_to_end_verifies_square(tmp_path: Path) -> None:
    pdf, _ = _make_pdf_and_png(tmp_path, n_pages=1)
    client = _StubClient(legal_text=_CLOSED_SQUARE)
    pipe = Pipeline(
        provider="openrouter",
        cache=False,
        audit=True,
        client=client,
        skip_llm_normalize=True,
    )

    result = pipe.run(pdf)
    assert isinstance(result, tuple)
    closure, ctx = result
    assert isinstance(closure, ClosureResult)
    assert isinstance(ctx, AuditContext)
    assert closure.closure_passed is True
    assert closure.is_fully_verified() is True
    assert closure.area_sq_ft == pytest.approx(10000.0, abs=1e-6)
    assert client.pdf_calls == 1
    assert client.text_calls == 1  # Stage 2 only; Stage 3 skipped!
    assert ctx.extraction_record is not None
    assert [s.stage for s in ctx.extraction_record.llm_stages] == [
        "extract_text_from_pdf",
        "extract_legal_description",
    ]
    assert ctx.run_metadata.config["skip_llm_normalize"] is True


def test_pipeline_skip_llm_normalize_applies_to_escalation(tmp_path: Path) -> None:
    pdf, png = _make_pdf_and_png(tmp_path, n_pages=3)
    primary = _StubClient(model="primary-stub", legal_text=_BROKEN_SQUARE)
    escalated = _StubClient(model="esc-stub", legal_text=_CLOSED_SQUARE)
    pipe = Pipeline(
        provider="openrouter",
        cache=False,
        audit=True,
        client=primary,
        escalation_policy="closure_failed",
        escalation_client=escalated,
        skip_llm_normalize=True,
    )

    with patch(
        "mp_ocr.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        detailed = pipe.run_detailed(pdf)

    assert isinstance(detailed.closure, ClosureResult)
    assert detailed.closure.closure_passed is True
    assert primary.text_calls == 1
    assert escalated.text_calls == 1
    assert detailed.audit_context is not None
    assert detailed.audit_context.extraction_record is not None
    stage_names = [s.stage for s in detailed.audit_context.extraction_record.llm_stages]
    assert "normalize_text" not in stage_names
    assert "escalation_normalize_text" not in stage_names


def test_pipeline_triage_primary_pages_retains_page1_metadata_and_legal_courses(
    tmp_path: Path,
) -> None:
    pdf, png = _make_pdf_and_png(tmp_path, n_pages=5)
    client = _StubClient(
        legal_text=_PAGE1_PLUS_4_TEXT,
        norm_text=_PAGE1_PLUS_4_TEXT,
        locate_json='{"pages": [4]}',
    )
    pipe = Pipeline(
        provider="openrouter",
        cache=False,
        audit=True,
        client=client,
        triage_primary_pages=True,
    )

    seen_pages: list[list[int]] = []

    def _fake_pre(_pdf: Any, _dir: Path, *, pages: Any = None, **kwargs: Any) -> list[Path]:
        seen_pages.append(list(pages))
        return [png] * len(pages)

    with patch("mp_ocr.extract.preprocess_pdf_pages_for_ocr", side_effect=_fake_pre):
        detailed = pipe.run_detailed(pdf)

    assert client.pdf_calls == 0
    assert seen_pages == [[1, 2, 3, 4, 5], [1, 4]]
    assert detailed.legal_description.section == "12"
    assert detailed.legal_description.township == "3 N"
    assert detailed.legal_description.range == "2 W"
    assert detailed.legal_description.basis_of_bearing == "Assumed North along Elm Street"
    assert detailed.legal_description.num_calls() == 4
    assert isinstance(detailed.closure, ClosureResult)
    assert detailed.closure.closure_passed is True
    assert detailed.audit_context is not None
    assert detailed.audit_context.run_metadata.config["triage_primary_pages"] is True


@pytest.mark.parametrize(
    "triage_text",
    [
        # Has BEGINNING + two distances (passes has_legal_measurement_signals) yet yields 0 DeedCalls:
        "BEGINNING at a point 100.00 feet from Main Street and 50.00 feet from Elm Street, Lot 14.",
        # Has bearing-only fragment that triggers strict CallExtractor ValueError on subset:
        "Bearing reference only: North 45 degrees 00 minutes East along street.",
    ],
)
def test_pipeline_triage_falls_back_to_full_pdf_when_triaged_text_parses_to_zero_calls(
    tmp_path: Path, triage_text: str
) -> None:
    pdf, png = _make_pdf_and_png(tmp_path, n_pages=5)

    class _ZeroCallTriageClient(_StubClient):
        def __init__(self) -> None:
            super().__init__(locate_json='{"pages": [4]}')
            self._s2_replies = [triage_text, _CLOSED_SQUARE]

        def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
            self.text_calls += 1
            return self._s2_replies.pop(0)

    client = _ZeroCallTriageClient()
    pipe = Pipeline(
        provider="openrouter",
        cache=False,
        audit=True,
        client=client,
        triage_primary_pages=True,
    )

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        detailed = pipe.run_detailed(pdf)

    assert client.pdf_calls == 1
    assert detailed.legal_description.num_calls() == 4
    assert isinstance(detailed.closure, ClosureResult)
    assert detailed.closure.closure_passed is True
    assert detailed.audit_context is not None
    assert detailed.audit_context.extraction_record is not None
    assert [s.stage for s in detailed.audit_context.extraction_record.llm_stages] == [
        "locate_legal_pages",
        "triage_extract_text_from_images",
        "triage_extract_legal_description",
        "extract_text_from_pdf",
        "extract_legal_description",
    ]


def test_pipeline_combined_skip_llm_normalize_and_triage_primary_pages_with_audit(
    tmp_path: Path,
) -> None:
    pdf, png = _make_pdf_and_png(tmp_path, n_pages=5)
    client = _StubClient(legal_text=_CLOSED_SQUARE, locate_json='{"pages": [4]}')
    pipe = Pipeline(
        provider="openrouter",
        cache=False,
        audit=True,
        client=client,
        skip_llm_normalize=True,
        triage_primary_pages=True,
    )

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        detailed = pipe.run_detailed(pdf)

    assert client.pdf_calls == 0
    assert client.text_calls == 1  # triage Stage 2 only; Stage 3 skipped!
    assert isinstance(detailed.closure, ClosureResult)
    assert detailed.closure.closure_passed is True
    assert detailed.audit_context is not None
    assert detailed.audit_context.run_metadata.config["skip_llm_normalize"] is True
    assert detailed.audit_context.run_metadata.config["triage_primary_pages"] is True
    assert detailed.audit_context.extraction_record is not None
    assert [s.stage for s in detailed.audit_context.extraction_record.llm_stages] == [
        "locate_legal_pages",
        "triage_extract_text_from_images",
        "triage_extract_legal_description",
    ]


def test_pipeline_legacy_custom_pdf_processor_stub_compatibility(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pdf = tmp_path / "stub.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    class _LegacyStubProcessor:
        prompts_dir = tmp_path
        model_name = "legacy-stub"

        def __init__(self, provider: str | None = None, cache: bool = True) -> None:
            self.provider = provider
            self.cache = cache

        def process_deed_pdf(self, pdf_path: str) -> LegalDescription:
            return LegalDescription(calls=[], source_doc=Path(pdf_path).name)

    monkeypatch.setattr("metesparser.pipeline.PDFProcessor", _LegacyStubProcessor)
    detailed = Pipeline(provider="openai", cache=False, audit=False).run_detailed(pdf)
    assert detailed.primary_model == "legacy-stub"


def test_pdf_processor_per_call_overrides_and_non_subset_error_propagation(
    tmp_path: Path,
) -> None:
    from metesparser.pdf_processor import PDFProcessor as MonolithPDFProcessor

    pdf5, png = _make_pdf_and_png(tmp_path, n_pages=5)
    client = _StubClient(legal_text=_CLOSED_SQUARE, locate_json='{"pages": [4]}')
    proc = MonolithPDFProcessor(
        client=client, cache=False, skip_llm_normalize=False, triage_primary_pages=False
    )

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        res_override = proc.process_deed_pdf(
            str(pdf5), audit=True, skip_llm_normalize=True, triage_primary_pages=True
        )
    assert isinstance(res_override, tuple)
    _, ctx_override = res_override
    assert ctx_override.run_metadata.config["skip_llm_normalize"] is True
    assert ctx_override.run_metadata.config["triage_primary_pages"] is True
    assert ctx_override.run_metadata.prompt_hash == proc._compute_prompt_hash(
        "extract_legal_description"
    )

    # Disabling triage/skip_llm_normalize per call also updates metadata cleanly.
    proc_enabled = MonolithPDFProcessor(
        client=client, cache=False, skip_llm_normalize=True, triage_primary_pages=True
    )
    res_disabled = proc_enabled.process_deed_pdf(
        str(pdf5), audit=True, skip_llm_normalize=False, triage_primary_pages=False
    )
    assert isinstance(res_disabled, tuple)
    _, ctx_disabled = res_disabled
    assert ctx_disabled.run_metadata.config["skip_llm_normalize"] is False
    assert "triage_primary_pages" not in ctx_disabled.run_metadata.config

    # On a 1-page PDF (not a strict subset), malformed course ValueError propagates without retry.
    pdf1, _ = (
        _make_pdf_and_png(tmp_path / "one", n_pages=1) if False else (tmp_path / "one.pdf", png)
    )
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    with pdf1.open("wb") as handle:
        writer.write(handle)
    bad_client = _StubClient(
        legal_text="Bearing reference only: North 45 degrees 00 minutes East along street.",
        norm_text="Bearing reference only: N 45°00' E along street.",
    )
    bad_proc = MonolithPDFProcessor(client=bad_client, cache=False, triage_primary_pages=True)
    with pytest.raises(ValueError, match="Malformed course"):
        bad_proc.process_deed_pdf(str(pdf1))
    assert bad_client.pdf_calls == 1


def test_pdf_processor_skip_llm_normalize_false_override_executes_stage3_and_records_provenance(
    tmp_path: Path,
) -> None:
    from metesparser.pdf_processor import PDFProcessor as MonolithPDFProcessor

    pdf1, _ = _make_pdf_and_png(tmp_path, n_pages=1)
    norm_square = (
        "BEGINNING at an iron pin found at the southwest corner; "
        "THENCE N 00°00'00\" E 100.00 feet to an iron pin; "
        "THENCE S 90°00'00\" E 100.00 feet to an iron pin; "
        "THENCE S 00°00'00\" W 100.00 feet to an iron pin; "
        "THENCE N 90°00'00\" W 100.00 feet to the POINT OF BEGINNING. "
        "CONTAINING 10,000 square feet."
    )
    client = _StubClient(legal_text=_CLOSED_SQUARE, norm_text=norm_square)
    proc = MonolithPDFProcessor(client=client, cache=False, skip_llm_normalize=True)

    result = proc.process_deed_pdf(str(pdf1), audit=True, skip_llm_normalize=False)
    assert isinstance(result, tuple)
    legal_desc, ctx = result
    assert legal_desc.num_calls() == 4
    assert client.text_calls == 2
    assert ctx.extraction_record is not None
    assert ctx.extraction_record.normalized_text == norm_square
    assert [s.stage for s in ctx.extraction_record.llm_stages] == [
        "extract_text_from_pdf",
        "extract_legal_description",
        "normalize_text",
    ]
    assert ctx.run_metadata.config["skip_llm_normalize"] is False
    assert ctx.run_metadata.prompt_hash == proc._compute_prompt_hash("normalize_text")


def test_pipeline_triage_falls_back_on_partial_truncated_subset_and_recovers_all_calls(
    tmp_path: Path,
) -> None:
    pdf4, png = _make_pdf_and_png(tmp_path, n_pages=4)
    two_call_snippet = (
        "BEGINNING at an iron pin found at the southwest corner; "
        "THENCE North 00 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
        "THENCE South 90 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin."
    )
    three_call_unclosed = (
        "BEGINNING at an iron pin found at the southwest corner; "
        "THENCE North 00 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
        "THENCE South 90 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
        "THENCE South 00 degrees 00 minutes 00 seconds West 100.00 feet to an iron pin."
    )

    for partial_text in (two_call_snippet, three_call_unclosed):

        class _PartialTriageClient(_StubClient):
            def __init__(self, snippet: str) -> None:
                super().__init__(locate_json='{"pages": [2]}')
                self._s2_replies = [snippet, _CLOSED_SQUARE]

            def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
                self.text_calls += 1
                return self._s2_replies.pop(0)

        client = _PartialTriageClient(partial_text)
        pipe = Pipeline(
            provider="openrouter",
            cache=False,
            audit=True,
            client=client,
            triage_primary_pages=True,
        )
        with patch(
            "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
            side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
        ):
            detailed = pipe.run_detailed(pdf4)

        assert client.pdf_calls == 1
        assert detailed.legal_description.num_calls() == 4
        assert isinstance(detailed.closure, ClosureResult)
        assert detailed.closure.closure_passed is True
        assert detailed.audit_context is not None
        assert detailed.audit_context.run_metadata.config["triage_primary_pages"] is True
        assert detailed.audit_context.extraction_record is not None
        assert [s.stage for s in detailed.audit_context.extraction_record.llm_stages] == [
            "locate_legal_pages",
            "triage_extract_text_from_images",
            "triage_extract_legal_description",
            "extract_text_from_pdf",
            "extract_legal_description",
        ]


def test_pipeline_triage_preserves_config_when_separate_escalation_wins(
    tmp_path: Path,
) -> None:
    pdf4, png = _make_pdf_and_png(tmp_path, n_pages=4)
    primary = _StubClient(
        model="primary-stub",
        legal_text=_BROKEN_SQUARE,
        norm_text=_BROKEN_SQUARE,
        locate_json='{"pages": [2]}',
    )
    escalated = _StubClient(
        model="esc-stub",
        legal_text=_CLOSED_SQUARE,
        norm_text=_CLOSED_SQUARE,
        locate_json='{"pages": [2]}',
    )
    pipe = Pipeline(
        provider="openrouter",
        cache=False,
        audit=True,
        client=primary,
        escalation_policy="closure_failed",
        escalation_provider="gemini",
        escalation_client=escalated,
        triage_primary_pages=True,
    )

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        detailed = pipe.run_detailed(pdf4)

    assert detailed.escalation_report is not None
    assert detailed.escalation_report.selected == "escalated"
    assert isinstance(detailed.closure, ClosureResult)
    assert detailed.closure.closure_passed is True
    assert detailed.audit_context is not None
    assert detailed.audit_context.run_metadata.config["triage_primary_pages"] is True


def test_pipeline_triage_falls_back_on_multitract_two_course_backtrack_boundary_tract(
    tmp_path: Path,
) -> None:
    pdf4, png = _make_pdf_and_png(tmp_path, n_pages=4)
    two_course_backtrack = (
        "BEGINNING at an iron pin; "
        "THENCE North 00 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
        "THENCE South 00 degrees 00 minutes 00 seconds West 100.00 feet to the POINT OF BEGINNING."
    )
    truncated_multitract = f"TRACT 1:\n{_CLOSED_SQUARE}\n\nTRACT 2:\n{two_course_backtrack}"
    full_multitract = f"TRACT 1:\n{_CLOSED_SQUARE}\n\nTRACT 2:\n{_CLOSED_SQUARE}"

    class _MultiTractBacktrackTriageClient(_StubClient):
        def __init__(self) -> None:
            super().__init__(locate_json='{"pages": [2]}')
            self._s2_replies = [truncated_multitract, full_multitract]

        def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
            self.text_calls += 1
            return self._s2_replies.pop(0)

    client = _MultiTractBacktrackTriageClient()
    pipe = Pipeline(
        provider="openrouter",
        cache=False,
        audit=True,
        client=client,
        triage_primary_pages=True,
    )

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        detailed = pipe.run_detailed(pdf4)

    assert client.pdf_calls == 1
    assert len(detailed.legal_description.tracts) == 2
    assert len(detailed.legal_description.tracts[1].calls) == 4
    assert isinstance(detailed.closure, tuple)
    assert all(r.is_fully_verified() for r in detailed.closure)
    assert detailed.audit_context is not None
    assert detailed.audit_context.extraction_record is not None
    assert [s.stage for s in detailed.audit_context.extraction_record.llm_stages] == [
        "locate_legal_pages",
        "triage_extract_text_from_images",
        "triage_extract_legal_description",
        "extract_text_from_pdf",
        "extract_legal_description",
    ]


def test_pipeline_triage_does_not_false_fallback_on_complete_cardinal_or_misclosed_deed(
    tmp_path: Path,
) -> None:
    pdf4, png = _make_pdf_and_png(tmp_path, n_pages=4)
    cardinal_complete = (
        "BEGINNING at an iron pin; "
        "THENCE northeasterly 100.00 feet to an iron pin; "
        "THENCE southeasterly 100.00 feet to an iron pin; "
        "THENCE southwesterly 100.00 feet to an iron pin; "
        "THENCE northwesterly 100.00 feet to the point and place of beginning."
    )
    for legal_text in (cardinal_complete, _BROKEN_SQUARE):
        client = _StubClient(
            legal_text=legal_text,
            norm_text=legal_text,
            locate_json='{"pages": [3]}',
        )
        pipe = Pipeline(
            provider="openrouter",
            cache=False,
            audit=False,
            client=client,
            skip_llm_normalize=True,
            triage_primary_pages=True,
        )
        with patch(
            "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
            side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
        ):
            detailed = pipe.run_detailed(pdf4)
        assert client.pdf_calls == 0
        assert detailed.legal_description.num_calls() == 4


def test_pipeline_triage_falls_back_on_skipped_malformed_course(tmp_path: Path) -> None:
    pdf4, png = _make_pdf_and_png(tmp_path, n_pages=4)
    # Malformed OCR split injects a bogus '; thence' between bearing and distance on course 2
    split_course_deed = (
        "BEGINNING at an iron pin; "
        "THENCE (1) North 00 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
        "THENCE (2) South 90 degrees 00 minutes 00 seconds East along lands of Smith; "
        "THENCE (3) 100.00 feet to an iron pin; "
        "THENCE (3) South 00 degrees 00 minutes 00 seconds West 100.00 feet to an iron pin; "
        "THENCE (4) North 90 degrees 00 minutes 00 seconds West 100.00 feet to the point and place of beginning."
    )

    class _SplitFallbackClient(_StubClient):
        def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
            self.text_calls += 1
            self.seen_prompts.append(prompt)
            return split_course_deed if self.text_calls == 1 else _CLOSED_SQUARE

    client = _SplitFallbackClient(locate_json='{"pages": [3]}')
    pipe = Pipeline(
        provider="openrouter",
        cache=False,
        audit=True,
        client=client,
        skip_llm_normalize=True,
        triage_primary_pages=True,
    )
    with (
        structlog.testing.capture_logs() as cap_logs,
        patch(
            "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
            side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
        ),
    ):
        detailed = pipe.run_detailed(pdf4)
    assert client.pdf_calls == 1
    assert detailed.legal_description.num_calls() == 4
    assert detailed.audit_context is not None
    assert not detailed.audit_context.skipped_courses
    assert isinstance(detailed.closure, ClosureResult)
    assert detailed.closure.is_fully_verified()
    assert any(
        entry.get("log_level") == "warning"
        and "Triaged pages failed strict parsing" in str(entry.get("event", ""))
        for entry in cap_logs
    )


def test_pdf_processor_triage_falls_back_on_skipped_courses_present(tmp_path: Path) -> None:
    from metesparser.pdf_processor import PDFProcessor as MonolithPDFProcessor

    pdf4, png = _make_pdf_and_png(tmp_path, n_pages=4)
    client = _StubClient(legal_text=_CLOSED_SQUARE, locate_json='{"pages": [3]}')
    proc = MonolithPDFProcessor(client=client, cache=False, triage_primary_pages=True)
    real_process_legal_text = proc.process_legal_text
    calls = 0

    def _inject_skipped_course_on_triage(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        out = real_process_legal_text(*args, **kwargs)
        if calls == 1 and isinstance(out, tuple):
            legal_desc, ctx = out
            ctx.skipped_courses.append(
                SkippedCourse(
                    course=2,
                    source_course=2,
                    source_excerpt="THENCE South 90 degrees East along Smith;",
                    error_type="ValueError",
                    error="Malformed course 2",
                )
            )
            return legal_desc, ctx
        return out

    with (
        structlog.testing.capture_logs() as cap_logs,
        patch.object(proc, "process_legal_text", side_effect=_inject_skipped_course_on_triage),
        patch(
            "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
            side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
        ),
    ):
        result = proc.process_deed_pdf(str(pdf4), audit=True)

    assert calls == 2
    assert client.pdf_calls == 1
    assert isinstance(result, tuple)
    legal_desc, ctx = result
    assert legal_desc.num_calls() == 4
    assert not ctx.skipped_courses
    assert any(
        entry.get("log_level") == "warning"
        and "Triaged pages appeared structurally truncated (skipped_courses_present)"
        in str(entry.get("event", ""))
        for entry in cap_logs
    )


@pytest.mark.parametrize("pob_opener", ["BE-\nGINNING", "BEGINNING"])
def test_pipeline_skip_llm_normalize_unwraps_hyphenated_metadata_and_triage_text(
    tmp_path: Path, pob_opener: str
) -> None:
    pdf4, png = _make_pdf_and_png(tmp_path, n_pages=4)
    wrapped_square = (
        f"{pob_opener} at an iron pin; "
        "THENCE North 00 degrees 00 minutes 00 seconds East 100.00 feet "
        "along the Southerly line of Pennbrook Drive to an iron pin; "
        "THENCE South 90 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
        "THENCE South 00 degrees 00 minutes 00 seconds West 100.00 feet to an iron pin; "
        "THENCE North 90 degrees 00 minutes 00 seconds West 100.00 feet to the POINT OF BE-\nGINNING. "
        "CON-\nTAINING 10,000 square feet."
    )
    client = _StubClient(legal_text=wrapped_square, locate_json='{"pages": [3]}')
    pipe = Pipeline(
        provider="openrouter",
        cache=False,
        audit=True,
        client=client,
        triage_primary_pages=True,
    )

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        detailed = pipe.run_detailed(pdf4)

    assert client.pdf_calls == 0
    assert client.text_calls == 1
    assert detailed.legal_description.pob_description == "an iron pin"
    assert detailed.legal_description.stated_area_sq_ft == pytest.approx(10000.0)
    assert detailed.legal_description.num_calls() == 4
    assert detailed.legal_description.calls[0].along == "the Southerly line of Pennbrook Drive"
    assert detailed.audit_context is not None
    assert detailed.audit_context.extraction_record is not None
    assert detailed.audit_context.extraction_record.normalized_text == wrapped_square
    assert isinstance(detailed.closure, ClosureResult)
    assert detailed.closure.closure_passed is True


def test_pipeline_skip_llm_normalize_false_runs_stage3_and_escalation_stage3(
    tmp_path: Path,
) -> None:
    pdf, png = _make_pdf_and_png(tmp_path, n_pages=3)
    primary = _StubClient(
        model="primary-stub",
        legal_text=_BROKEN_SQUARE,
        norm_text=_BROKEN_SQUARE,
    )
    escalated = _StubClient(
        model="esc-stub",
        legal_text=_CLOSED_SQUARE,
        norm_text=_CLOSED_SQUARE,
        locate_json='{"pages": [2]}',
    )
    pipe = Pipeline(
        provider="openrouter",
        cache=False,
        audit=True,
        client=primary,
        escalation_policy="closure_failed",
        escalation_client=escalated,
        skip_llm_normalize=False,
    )

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        detailed = pipe.run_detailed(pdf)

    assert isinstance(detailed.closure, ClosureResult)
    assert detailed.closure.closure_passed is True
    assert primary.text_calls == 2
    assert escalated.text_calls == 2
    assert detailed.audit_context is not None
    assert detailed.audit_context.run_metadata.config["skip_llm_normalize"] is False
    assert detailed.audit_context.extraction_record is not None
    stage_names = [s.stage for s in detailed.audit_context.extraction_record.llm_stages]
    assert "normalize_text" in stage_names
    assert "escalation_normalize_text" in stage_names
