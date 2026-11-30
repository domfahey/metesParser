"""RED/GREEN TDD tests for opt-in skip_llm_normalize and triage_primary_pages in mp_ocr."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import structlog
from mp_ocr.extract import PDFProcessor
from pypdf import PdfWriter

_TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC"
)

_LEGAL_SQUARE = (
    "BEGINNING at an iron pin; "
    "THENCE North 00 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
    "THENCE South 90 degrees 00 minutes 00 seconds East 100.00 feet to an iron pin; "
    "THENCE South 00 degrees 00 minutes 00 seconds West 100.00 feet to an iron pin; "
    "THENCE North 90 degrees 00 minutes 00 seconds West 100.00 feet to the POINT OF BEGINNING."
)

_NORM_SQUARE = (
    "BEGINNING at an iron pin; "
    "THENCE N 00°00'00\" E 100.00 feet to an iron pin; "
    "THENCE S 90°00'00\" E 100.00 feet to an iron pin; "
    "THENCE S 00°00'00\" W 100.00 feet to an iron pin; "
    "THENCE N 90°00'00\" W 100.00 feet to the POINT OF BEGINNING."
)


def _write_blank_pdf(path: Path, n_pages: int) -> Path:
    writer = PdfWriter()
    for _ in range(n_pages):
        writer.add_blank_page(width=612, height=792)
    with path.open("wb") as handle:
        writer.write(handle)
    return path


def _write_tiny_png(path: Path) -> Path:
    path.write_bytes(_TINY_PNG_BYTES)
    return path


class _RecordingStubClient:
    """Deterministic stub client tracking PDF, text, and image LLM calls."""

    def __init__(
        self,
        *,
        pdf_response: str = "RAW PDF TEXT",
        legal_response: str = _LEGAL_SQUARE,
        norm_response: str = _NORM_SQUARE,
        image_text_response: str = "RAW IMAGE TEXT",
        locate_response: str = '{"pages": [4]}',
        model: str = "stub-model",
    ) -> None:
        self.model = model
        self._pdf_response = pdf_response
        self._legal_response = legal_response
        self._norm_response = norm_response
        self._image_text_response = image_text_response
        self._locate_response = locate_response
        self.pdf_calls: list[tuple[str, str]] = []
        self.text_calls: list[str] = []
        self.image_calls: list[tuple[str, list[str], str | None]] = []

    def generate_text_with_pdf(
        self, prompt: str, pdf_path: str, *, response_mime_type: str | None = None
    ) -> str:
        self.pdf_calls.append((prompt, pdf_path))
        return self._pdf_response

    def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
        self.text_calls.append(prompt)
        if "Normalize the legal description text" in prompt:
            return self._norm_response
        return self._legal_response

    def generate_text_with_images(
        self, prompt: str, image_paths: Any, *, response_mime_type: str | None = None
    ) -> str:
        self.image_calls.append((prompt, [str(p) for p in image_paths], response_mime_type))
        if response_mime_type == "application/json":
            return self._locate_response
        return self._image_text_response


def test_pdf_processor_defaults_false() -> None:
    proc = PDFProcessor(client=_RecordingStubClient(), cache=False)
    assert proc.skip_llm_normalize is False
    assert proc.triage_primary_pages is False


def test_skip_llm_normalize_bypasses_stage3_in_normalize_legal_description(
    tmp_path: Path,
) -> None:
    pdf = _write_blank_pdf(tmp_path / "deed.pdf", 1)

    # Default (skip_llm_normalize=False) runs Stage 3.
    default_client = _RecordingStubClient()
    default_proc = PDFProcessor(client=default_client, cache=False)
    s2_default = default_proc.extract_legal_description(str(pdf), audit=True)
    s3_default = default_proc.normalize_legal_description(s2_default, audit=True)
    assert s3_default == _NORM_SQUARE
    assert len(default_client.text_calls) == 2
    default_ctx = default_proc._build_audit_context(
        pdf_path=str(pdf),
        legal_desc_text=s2_default,
        normalized_text=s3_default,
        distance_unit="feet",
    )
    assert [s.stage for s in default_ctx.extraction_record.llm_stages] == [
        "extract_text_from_pdf",
        "extract_legal_description",
        "normalize_text",
    ]
    assert default_ctx.run_metadata.config["skip_llm_normalize"] is False
    assert default_ctx.run_metadata.prompt_hash == default_proc._compute_prompt_hash(
        "normalize_text"
    )

    # Opt-in skip_llm_normalize=True drops Stage 3 generate_text call and preserves raw legal text.
    skip_client = _RecordingStubClient()
    skip_proc = PDFProcessor(client=skip_client, cache=False, skip_llm_normalize=True)
    s2_skip = skip_proc.extract_legal_description(str(pdf), audit=True)
    s3_skip = skip_proc.normalize_legal_description(s2_skip, audit=True)
    assert s3_skip == s2_skip
    assert len(skip_client.text_calls) == 1
    skip_ctx = skip_proc._build_audit_context(
        pdf_path=str(pdf),
        legal_desc_text=s2_skip,
        normalized_text=s3_skip,
        distance_unit="feet",
    )
    assert [s.stage for s in skip_ctx.extraction_record.llm_stages] == [
        "extract_text_from_pdf",
        "extract_legal_description",
    ]
    assert skip_ctx.run_metadata.config["skip_llm_normalize"] is True
    assert skip_ctx.run_metadata.prompt_hash == skip_proc._compute_prompt_hash(
        "extract_legal_description"
    )

    # Standalone normalize_legal_description also bypasses LLM and records no stage.
    standalone_client = _RecordingStubClient()
    standalone_proc = PDFProcessor(client=standalone_client, cache=False, skip_llm_normalize=True)
    assert standalone_proc.normalize_legal_description("RAW LEGAL", audit=True) == "RAW LEGAL"
    assert standalone_client.text_calls == []
    assert standalone_proc.pop_audit_stage_records() == []


def test_skip_llm_normalize_in_extract_legal_description_from_images(tmp_path: Path) -> None:
    pdf = _write_blank_pdf(tmp_path / "deed.pdf", 2)
    png = _write_tiny_png(tmp_path / "p.png")

    # Inherited from self.skip_llm_normalize=True
    skip_client = _RecordingStubClient()
    skip_proc = PDFProcessor(client=skip_client, cache=False, skip_llm_normalize=True)
    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        legal, norm, pages = skip_proc.extract_legal_description_from_images(
            str(pdf), pages=[1], audit=True
        )
    assert pages == [1]
    assert legal == _LEGAL_SQUARE
    assert norm == _LEGAL_SQUARE
    assert len(skip_client.text_calls) == 1
    assert [s.stage for s in skip_proc.pop_audit_stage_records()] == [
        "escalation_extract_text_from_images",
        "escalation_extract_legal_description",
    ]

    # Explicit per-call override skip_llm_normalize=True on default processor
    default_client = _RecordingStubClient()
    default_proc = PDFProcessor(client=default_client, cache=False, skip_llm_normalize=False)
    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        legal2, norm2, _ = default_proc.extract_legal_description_from_images(
            str(pdf), pages=[1], audit=True, skip_llm_normalize=True
        )
    assert legal2 == _LEGAL_SQUARE
    assert norm2 == _LEGAL_SQUARE
    assert len(default_client.text_calls) == 1
    assert [s.stage for s in default_proc.pop_audit_stage_records()] == [
        "escalation_extract_text_from_images",
        "escalation_extract_legal_description",
    ]

    # Explicit per-call override skip_llm_normalize=False re-enables Stage 3
    override_client = _RecordingStubClient()
    override_proc = PDFProcessor(client=override_client, cache=False, skip_llm_normalize=True)
    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        legal3, norm3, _ = override_proc.extract_legal_description_from_images(
            str(pdf), pages=[1], audit=True, skip_llm_normalize=False
        )
    assert legal3 == _LEGAL_SQUARE
    assert norm3 == _NORM_SQUARE
    assert len(override_client.text_calls) == 2


@pytest.mark.parametrize("num_pages", [1, 2])
def test_triage_primary_pages_skips_locator_on_small_pdf(tmp_path: Path, num_pages: int) -> None:
    pdf = _write_blank_pdf(tmp_path / f"small_{num_pages}.pdf", num_pages)
    client = _RecordingStubClient()
    proc = PDFProcessor(client=client, cache=False, triage_primary_pages=True)

    with patch("mp_ocr.extract.preprocess_pdf_pages_for_ocr") as mock_pre:
        legal, norm, pages = proc.extract_primary_legal_text_with_triage(str(pdf), audit=True)

    assert mock_pre.call_count == 0
    assert len(client.pdf_calls) == 1
    assert client.image_calls == []
    assert pages == list(range(1, num_pages + 1))
    assert legal == _LEGAL_SQUARE
    assert norm == _NORM_SQUARE
    assert [s.stage for s in proc.pop_audit_stage_records()] == [
        "extract_text_from_pdf",
        "extract_legal_description",
        "normalize_text",
    ]


def test_triage_primary_pages_retains_page1_and_extracts_subset_only(tmp_path: Path) -> None:
    pdf = _write_blank_pdf(tmp_path / "five.pdf", 5)
    png = _write_tiny_png(tmp_path / "p.png")
    client = _RecordingStubClient(locate_response='{"pages": [4]}')
    proc = PDFProcessor(
        client=client, cache=False, triage_primary_pages=True, skip_llm_normalize=True
    )

    seen_preprocess: list[dict[str, Any]] = []

    def _fake_pre(_pdf: Any, _dir: Path, *, pages: Any = None, **kwargs: Any) -> list[Path]:
        seen_preprocess.append({"pages": list(pages), **kwargs})
        return [png] * len(pages)

    with patch("mp_ocr.extract.preprocess_pdf_pages_for_ocr", side_effect=_fake_pre):
        legal, norm, pages = proc.extract_primary_legal_text_with_triage(str(pdf), audit=True)

    assert pages == [1, 4]
    assert client.pdf_calls == []  # never calls full-PDF generate_text_with_pdf
    assert legal == _LEGAL_SQUARE
    assert norm == _LEGAL_SQUARE  # skip_llm_normalize=True
    assert len(seen_preprocess) == 2
    assert seen_preprocess[0]["pages"] == [1, 2, 3, 4, 5]  # thumbnail locator pass
    assert seen_preprocess[1]["pages"] == [1, 4]  # retained page 1 + located page 4
    assert seen_preprocess[1]["dpi"] == 200
    assert seen_preprocess[1]["strip_watermark"] is False
    assert seen_preprocess[1]["crop_margins"] is False

    stages = proc.pop_audit_stage_records()
    assert [s.stage for s in stages] == [
        "locate_legal_pages",
        "triage_extract_text_from_images",
        "triage_extract_legal_description",
    ]
    ctx = proc._build_audit_context(
        pdf_path=str(pdf),
        legal_desc_text=legal,
        normalized_text=norm,
        distance_unit="feet",
        llm_stages=stages,
    )
    assert ctx.run_metadata.config["triage_primary_pages"] is True
    assert ctx.run_metadata.config["skip_llm_normalize"] is True


@pytest.mark.parametrize(
    "locate_json",
    ['{"pages": [1, 2, 3, 4, 5]}', '{"pages": [2, 3, 4, 5]}'],
)
def test_triage_primary_pages_all_pages_located_uses_full_pdf_without_hi_res_png(
    tmp_path: Path, locate_json: str
) -> None:
    pdf = _write_blank_pdf(tmp_path / "five.pdf", 5)
    png = _write_tiny_png(tmp_path / "p.png")
    client = _RecordingStubClient(locate_response=locate_json)
    proc = PDFProcessor(client=client, cache=False, triage_primary_pages=True)

    seen_preprocess: list[list[int]] = []

    def _fake_pre(_pdf: Any, _dir: Path, *, pages: Any = None, **kwargs: Any) -> list[Path]:
        seen_preprocess.append(list(pages))
        return [png] * len(pages)

    with patch("mp_ocr.extract.preprocess_pdf_pages_for_ocr", side_effect=_fake_pre):
        legal, norm, pages = proc.extract_primary_legal_text_with_triage(str(pdf), audit=True)

    assert seen_preprocess == [[1, 2, 3, 4, 5]]  # thumbnail locator only, no 200-DPI PNG render
    assert len(client.pdf_calls) == 1
    assert pages == [1, 2, 3, 4, 5]
    assert legal == _LEGAL_SQUARE
    assert norm == _NORM_SQUARE
    assert [s.stage for s in proc.pop_audit_stage_records()] == [
        "locate_legal_pages",
        "extract_text_from_pdf",
        "extract_legal_description",
        "normalize_text",
    ]


def test_triage_primary_pages_falls_back_to_full_pdf_when_triaged_text_lacks_signals(
    tmp_path: Path,
) -> None:
    pdf = _write_blank_pdf(tmp_path / "five.pdf", 5)
    png = _write_tiny_png(tmp_path / "p.png")

    class _FallbackClient(_RecordingStubClient):
        def __init__(self) -> None:
            super().__init__(locate_response='{"pages": [4]}')
            self._s2_replies = [
                "Cover page only; no metes and bounds bearings on these pages.",
                _LEGAL_SQUARE,
            ]

        def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
            self.text_calls.append(prompt)
            if "Normalize the legal description text" in prompt:
                return _NORM_SQUARE
            return self._s2_replies.pop(0)

    client = _FallbackClient()
    proc = PDFProcessor(client=client, cache=False, triage_primary_pages=True)

    with (
        patch(
            "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
            side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
        ),
        structlog.testing.capture_logs() as logs,
    ):
        legal, norm, pages = proc.extract_primary_legal_text_with_triage(str(pdf), audit=True)

    assert pages == [1, 2, 3, 4, 5]
    assert legal == _LEGAL_SQUARE
    assert norm == _NORM_SQUARE
    assert len(client.pdf_calls) == 1
    assert any(
        e.get("log_level") == "warning" and "falling back to full-PDF" in str(e.get("event"))
        for e in logs
    )
    assert [s.stage for s in proc.pop_audit_stage_records()] == [
        "locate_legal_pages",
        "triage_extract_text_from_images",
        "triage_extract_legal_description",
        "extract_text_from_pdf",
        "extract_legal_description",
        "normalize_text",
    ]


def test_triage_primary_pages_raises_on_empty_pdf(tmp_path: Path) -> None:
    empty_pdf = _write_blank_pdf(tmp_path / "empty.pdf", 0)
    proc = PDFProcessor(client=_RecordingStubClient(), cache=False, triage_primary_pages=True)
    with pytest.raises(ValueError, match="PDF has no pages"):
        proc.extract_primary_legal_text_with_triage(str(empty_pdf))


def test_normalize_legal_description_skip_override_false_runs_stage3(tmp_path: Path) -> None:
    pdf = _write_blank_pdf(tmp_path / "deed.pdf", 2)
    client = _RecordingStubClient()
    proc = PDFProcessor(
        client=client, cache=False, skip_llm_normalize=True, triage_primary_pages=True
    )

    # Direct normalize_legal_description(..., skip_llm_normalize=False) runs Stage 3
    s2 = proc.extract_legal_description(str(pdf), audit=True)
    s3 = proc.normalize_legal_description(s2, audit=True, skip_llm_normalize=False)
    assert s3 == _NORM_SQUARE
    assert len(client.text_calls) == 2
    assert [s.stage for s in proc.pop_audit_stage_records()] == [
        "extract_text_from_pdf",
        "extract_legal_description",
        "normalize_text",
    ]

    # Triage full-PDF fallback also forwards skip_llm_normalize=False
    client2 = _RecordingStubClient()
    proc2 = PDFProcessor(
        client=client2, cache=False, skip_llm_normalize=True, triage_primary_pages=True
    )
    legal, norm, pages = proc2.extract_primary_legal_text_with_triage(
        str(pdf), audit=True, skip_llm_normalize=False
    )
    assert pages == [1, 2]
    assert legal == _LEGAL_SQUARE
    assert norm == _NORM_SQUARE
    assert len(client2.text_calls) == 2
    assert [s.stage for s in proc2.pop_audit_stage_records()] == [
        "extract_text_from_pdf",
        "extract_legal_description",
        "normalize_text",
    ]


def test_triage_primary_pages_falls_back_when_client_lacks_supports_images(
    tmp_path: Path,
) -> None:
    pdf = _write_blank_pdf(tmp_path / "four.pdf", 4)

    class _PdfOnlyClient:
        model = "pdf-only-model"

        def __init__(self) -> None:
            self.pdf_calls: list[str] = []
            self.text_calls: list[str] = []

        def generate_text_with_pdf(
            self, prompt: str, pdf_path: str, *, response_mime_type: str | None = None
        ) -> str:
            self.pdf_calls.append(pdf_path)
            return "RAW PDF TEXT"

        def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
            self.text_calls.append(prompt)
            if "Normalize the legal description text" in prompt:
                return _NORM_SQUARE
            return _LEGAL_SQUARE

    client = _PdfOnlyClient()
    proc = PDFProcessor(client=client, cache=False, triage_primary_pages=True)
    assert proc.supports_images is False

    with structlog.testing.capture_logs() as logs:
        legal, norm, pages = proc.extract_primary_legal_text_with_triage(str(pdf), audit=True)

    assert pages == [1, 2, 3, 4]
    assert legal == _LEGAL_SQUARE
    assert norm == _NORM_SQUARE
    assert len(client.pdf_calls) == 1
    assert any(
        e.get("log_level") == "warning" and "does not support image inputs" in str(e.get("event"))
        for e in logs
    )
    assert [s.stage for s in proc.pop_audit_stage_records()] == [
        "extract_text_from_pdf",
        "extract_legal_description",
        "normalize_text",
    ]


def test_detect_triage_truncation_reason_structural_checks() -> None:
    from types import SimpleNamespace

    from mp_ocr import detect_triage_truncation_reason

    def _c(
        *,
        is_tie_in: bool = False,
        curve_dir: str | None = None,
        radius_ft: float | None = None,
        along: str | None = None,
    ) -> Any:
        return SimpleNamespace(
            is_tie_in=is_tie_in, curve_dir=curve_dir, radius_ft=radius_ft, along=along
        )

    four_calls = [_c(), _c(), _c(), _c()]

    # Complete cardinal-only deed (no numeric bearings, still has POB closure) -> NOT truncated!
    cardinal_complete = (
        "BEGINNING at a corner; THENCE northeasterly 100 feet; "
        "THENCE southeasterly 100 feet; THENCE southwesterly 100 feet; "
        "THENCE northwesterly 100 feet to the point and place of beginning."
    )
    assert detect_triage_truncation_reason(cardinal_complete, four_calls) is None

    # Complete deed with historical misclosure (still has POB closure) -> NOT truncated!
    assert detect_triage_truncation_reason(_LEGAL_SQUARE, four_calls) is None

    # 0 calls -> truncated
    assert detect_triage_truncation_reason(_LEGAL_SQUARE, []) == "no_calls_parsed"

    # < 3 straight boundary calls without curves -> truncated
    assert detect_triage_truncation_reason(_LEGAL_SQUARE, [_c(), _c()]) == (
        "insufficient_boundary_calls"
    )

    # 2 straight calls + 1 curve -> allowed structurally (curved parcel)
    assert (
        detect_triage_truncation_reason(_LEGAL_SQUARE, [_c(), _c(curve_dir="right", radius_ft=50)])
        is None
    )

    # Cut off after 4 calls BEFORE returning to POB -> truncated!
    truncated_tail = (
        "BEGINNING at a pin; "
        "THENCE N 0° E 100 feet; "
        "THENCE S 90° E 100 feet; "
        "THENCE S 0° W 100 feet; "
        "THENCE N 90° W 50 feet to a stone monument."
    )
    assert detect_triage_truncation_reason(truncated_tail, four_calls) == "missing_pob_closure"

    # Complete 2-call width-and-depth rectangular lot ("in width or breadth" / "in length or depth") -> NOT truncated!
    width_depth_calls = [
        _c(along="the Northwesterly line of Euclid Avenue in width or breadth"),
        _c(along="parallel with Turnley Avenue in length or depth"),
    ]
    width_depth_text = (
        "BEGINNING in the Northwesterly line of Euclid Avenue; "
        "THENCE Southwestwardly 80 feet in width or breadth; "
        "THENCE Northwestwardly between parallel lines 142 feet in length or depth."
    )
    assert detect_triage_truncation_reason(width_depth_text, width_depth_calls) is None

    # Non-empty skipped_courses (top-level or on any tract) -> truncated/malformed!
    assert (
        detect_triage_truncation_reason(
            _LEGAL_SQUARE, four_calls, skipped_courses=[SimpleNamespace(course=2)]
        )
        == "skipped_courses_present"
    )
    tract_with_skip = SimpleNamespace(
        tract_type="main",
        calls=four_calls,
        skipped_courses=[SimpleNamespace(course=3)],
    )
    assert (
        detect_triage_truncation_reason(_LEGAL_SQUARE, four_calls, tracts=[tract_with_skip])
        == "skipped_courses_present"
    )


def test_triage_bridges_single_page_interior_gap_but_not_cover_gap(tmp_path: Path) -> None:
    pdf6 = _write_blank_pdf(tmp_path / "six.pdf", 6)
    png = _write_tiny_png(tmp_path / "p.png")

    seen_pages: list[list[int]] = []

    def _fake_pre(_p: Path, _d: Path, *, pages: Any = None, **kw: Any) -> list[Path]:
        p_list = list(pages or [1])
        seen_pages.append(p_list)
        return [png] * len(p_list)

    client_gap = _RecordingStubClient(locate_response='{"pages": [3, 5]}')
    proc_gap = PDFProcessor(
        client=client_gap, cache=False, skip_llm_normalize=True, triage_primary_pages=True
    )
    with patch("mp_ocr.extract.preprocess_pdf_pages_for_ocr", side_effect=_fake_pre):
        _, _, resolved = proc_gap.extract_primary_legal_text_with_triage(str(pdf6))
    assert resolved == [1, 3, 4, 5]

    client_cover = _RecordingStubClient(locate_response='{"pages": [3]}')
    proc_cover = PDFProcessor(
        client=client_cover, cache=False, skip_llm_normalize=True, triage_primary_pages=True
    )
    with patch("mp_ocr.extract.preprocess_pdf_pages_for_ocr", side_effect=_fake_pre):
        _, _, resolved_cover = proc_cover.extract_primary_legal_text_with_triage(str(pdf6))
    assert resolved_cover == [1, 3]
