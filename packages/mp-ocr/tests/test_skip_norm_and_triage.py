"""Behavioral tests for skip_llm_normalize (default True) and opt-in triage_primary_pages in mp_ocr."""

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


def test_pdf_processor_defaults_skip_norm_true_and_triage_false() -> None:
    proc = PDFProcessor(client=_RecordingStubClient(), cache=False)
    assert proc.skip_llm_normalize is True
    assert proc.triage_primary_pages is False


def test_skip_llm_normalize_bypasses_stage3_in_normalize_legal_description(
    tmp_path: Path,
) -> None:
    pdf = _write_blank_pdf(tmp_path / "deed.pdf", 1)

    # Explicit opt-in (skip_llm_normalize=False) runs Stage 3.
    opt_in_client = _RecordingStubClient()
    opt_in_proc = PDFProcessor(client=opt_in_client, cache=False, skip_llm_normalize=False)
    s2_opt_in = opt_in_proc.extract_legal_description(str(pdf), audit=True)
    s3_opt_in = opt_in_proc.normalize_legal_description(s2_opt_in, audit=True)
    assert s3_opt_in == _NORM_SQUARE
    assert len(opt_in_client.text_calls) == 2
    opt_in_ctx = opt_in_proc._build_audit_context(
        pdf_path=str(pdf),
        legal_desc_text=s2_opt_in,
        normalized_text=s3_opt_in,
        distance_unit="feet",
    )
    assert [s.stage for s in opt_in_ctx.extraction_record.llm_stages] == [
        "extract_text_from_pdf",
        "extract_legal_description",
        "normalize_text",
    ]
    assert opt_in_ctx.run_metadata.config["skip_llm_normalize"] is False
    assert opt_in_ctx.run_metadata.prompt_hash == opt_in_proc._compute_prompt_hash("normalize_text")

    # Default (skip_llm_normalize=True) drops Stage 3 generate_text call and preserves raw legal text.
    skip_client = _RecordingStubClient()
    skip_proc = PDFProcessor(client=skip_client, cache=False)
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

    # Explicit per-call override skip_llm_normalize=True on processor with skip_llm_normalize=False
    opt_in_client = _RecordingStubClient()
    opt_in_proc = PDFProcessor(client=opt_in_client, cache=False, skip_llm_normalize=False)
    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        legal2, norm2, _ = opt_in_proc.extract_legal_description_from_images(
            str(pdf), pages=[1], audit=True, skip_llm_normalize=True
        )
    assert legal2 == _LEGAL_SQUARE
    assert norm2 == _LEGAL_SQUARE
    assert len(opt_in_client.text_calls) == 1
    assert [s.stage for s in opt_in_proc.pop_audit_stage_records()] == [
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
    assert norm == _LEGAL_SQUARE
    assert [s.stage for s in proc.pop_audit_stage_records()] == [
        "extract_text_from_pdf",
        "extract_legal_description",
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
    assert norm == _LEGAL_SQUARE
    assert [s.stage for s in proc.pop_audit_stage_records()] == [
        "locate_legal_pages",
        "extract_text_from_pdf",
        "extract_legal_description",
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
    assert norm == _LEGAL_SQUARE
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
    assert norm == _LEGAL_SQUARE
    assert len(client.pdf_calls) == 1
    assert any(
        e.get("log_level") == "warning" and "does not support image inputs" in str(e.get("event"))
        for e in logs
    )
    assert [s.stage for s in proc.pop_audit_stage_records()] == [
        "extract_text_from_pdf",
        "extract_legal_description",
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

    # 1 straight call + 1 curve -> allowed structurally (curved parcel)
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


def test_width_and_depth_pair_real_mp_parse_and_false_positive_rejection() -> None:
    from mp_ocr.extract import _is_width_and_depth_pair, detect_triage_truncation_reason
    from mp_parse import extract_calls

    # 1. Simple width-and-depth text parsed with REAL mp_parse.extract_calls (along/to are None)
    width_depth_text = (
        "BEGINNING in the Northwesterly line of Euclid Avenue; "
        "THENCE Southwestwardly 80 feet in width or breadth; "
        "THENCE Northwestwardly between parallel lines 142 feet in length or depth."
    )
    wd_calls, wd_tracts = extract_calls(width_depth_text, "feet", strict=False)
    assert len(wd_calls) == 2
    assert all(c.along is None and c.to is None for c in wd_calls)
    assert detect_triage_truncation_reason(width_depth_text, wd_calls, wd_tracts) is None

    # 2. Real 15 E Euclid Ave (7433 - 466) excerpt where call 2 has along=None ("parallelwith")
    euclid_excerpt = (
        "TRACT #1: BEGINNING in the Northwesterly line of Euclid Avenue 80 feet Southwestwardly "
        "from the Westerly corner of Euclid and Turnley Avenues; thence Southwestwardly along the "
        "Northwesterly line of Euclid Avenue 80 feet in width or breadth; thence Northwestwardly "
        "between parallel lines, parallelwith Turnley Avenue 142 feet in length or depth.\n\n"
        "TRACT #2: BEGINNING at a point on the Northerly line of Euclid Avenue; and extends thence "
        "(1) Westwardly along said Northerly line of Euclid Avenue the distance of 10 feet to a point; "
        "and extends thence (2) Northwardly parallel with the Westerly line of Turnley Avenue "
        "the distance of 142 feet to a point; and extends thence (3) Eastwardly parallel with the "
        "first course the distance of 10 feet to a point; and extends thence (4) Southwardly "
        "parallel with the second course the distance of 142 feet to the point of beginning."
    )
    euclid_calls, euclid_tracts = extract_calls(euclid_excerpt, "feet", strict=False)
    assert len(euclid_tracts) == 2
    assert euclid_tracts[0].calls[1].along is None
    assert (
        detect_triage_truncation_reason(
            euclid_excerpt,
            [c for t in euclid_tracts for c in t.calls],
            euclid_tracts,
        )
        is None
    )

    # Variant with "in length of depth" (15 E Euclid Ave 11792 - 01193)
    euclid_of_depth = euclid_excerpt.replace("in length or depth", "in length of depth")
    of_calls, of_tracts = extract_calls(euclid_of_depth, "feet", strict=False)
    assert (
        detect_triage_truncation_reason(
            euclid_of_depth,
            [c for t in of_tracts for c in t.calls],
            of_tracts,
        )
        is None
    )

    # 3. Truncated 2-call snippet mentioning incidental "front line" / "width street" / "depth"
    incidental_truncated = (
        "BEGINNING at a corner; "
        "THENCE North 00 degrees 00 minutes East 100.00 feet along the front line of a "
        "50-foot width street to a pin; "
        "THENCE South 90 degrees 00 minutes East 50.00 feet to a depth marker."
    )
    inc_calls, inc_tracts = extract_calls(incidental_truncated, "feet", strict=False)
    assert len(inc_calls) == 2
    assert _is_width_and_depth_pair(inc_calls, incidental_truncated) is False
    assert (
        detect_triage_truncation_reason(incidental_truncated, inc_calls, inc_tracts)
        == "insufficient_boundary_calls"
    )

    # 4. Curved 2-call lot must NOT pass _is_width_and_depth_pair (must still require POB closure)
    from types import SimpleNamespace

    curved_two = [
        SimpleNamespace(
            is_tie_in=False,
            curve_dir=None,
            radius_ft=None,
            along="Euclid Ave 80 feet in width or breadth",
            to=None,
            notes=None,
        ),
        SimpleNamespace(
            is_tie_in=False,
            curve_dir="right",
            radius_ft=50.0,
            along="between parallel lines 142 feet in length or depth",
            to="a stone monument",
            notes=None,
        ),
    ]
    assert _is_width_and_depth_pair(curved_two, width_depth_text) is False
    assert detect_triage_truncation_reason(width_depth_text, curved_two) == "missing_pob_closure"

    # 5. Multi-tract: Tract 1 width/depth phrasing must NOT leak into a truncated 2-call Tract 2
    tr1_wd_tr2_trunc = (
        "TRACT #1: BEGINNING in the Northwesterly line of Euclid Avenue; "
        "thence Southwestwardly along Euclid Avenue 80 feet in width or breadth; "
        "thence Northwestwardly between parallel lines 142 feet in length or depth.\n\n"
        "TRACT #2: BEGINNING at an iron pin; "
        "THENCE North 00 degrees 00 minutes East 100.00 feet to a pin; "
        "THENCE South 90 degrees 00 minutes East 50.00 feet to a pin."
    )
    leak_calls, leak_tracts = extract_calls(tr1_wd_tr2_trunc, "feet", strict=False)
    assert len(leak_tracts) == 2
    assert (
        detect_triage_truncation_reason(
            tr1_wd_tr2_trunc,
            [c for t in leak_tracts for c in t.calls],
            leak_tracts,
        )
        == "insufficient_boundary_calls"
    )


def test_triage_truncation_hyphenated_linebreaks_and_closure_grammar() -> None:
    from types import SimpleNamespace

    from mp_ocr import detect_triage_truncation_reason

    def _c(*, is_tie_in: bool = False, to: str | None = None) -> Any:
        return SimpleNamespace(
            is_tie_in=is_tie_in, curve_dir=None, radius_ft=None, along=None, to=to, notes=None
        )

    four_no_to = [_c(), _c(), _c(), _c()]

    # Hyphenated line break inside closing BE-\nGINNING. must not trigger false positive
    hyphenated_close = (
        "BEGINNING at an iron pin; "
        "THENCE N 0° E 100 feet; "
        "THENCE S 90° E 100 feet; "
        "THENCE S 0° W 100 feet; "
        "THENCE N 90° W 100 feet CO the point and place of BE-\nGINNING."
    )
    assert detect_triage_truncation_reason(hyphenated_close, four_no_to) is None

    # Hyphenated line break inside opening BE-\nGINNING must still detect missing closure
    hyphenated_open_truncated = (
        "BE-\nGINNING at an iron pin; "
        "THENCE N 0° E 100 feet; "
        "THENCE S 90° E 100 feet; "
        "THENCE S 0° W 100 feet; "
        "THENCE N 90° W 50 feet to a monument."
    )
    assert (
        detect_triage_truncation_reason(hyphenated_open_truncated, four_no_to)
        == "missing_pob_closure"
    )

    # STARTING opener with missing POB closure is detected
    starting_truncated = (
        "STARTING at an iron pin; "
        "THENCE N 0° E 100 feet; "
        "THENCE S 90° E 100 feet; "
        "THENCE S 0° W 100 feet; "
        "THENCE N 90° W 50 feet to a monument."
    )
    assert detect_triage_truncation_reason(starting_truncated, four_no_to) == "missing_pob_closure"

    # Supported POB closure variants must all pass
    for ending in (
        "to the point or place of beginning.",
        "back to the first mentioned beginning.",
        "to the true beginning.",
        "to the said remote beginning.",
        "returning to the said point of commencement.",
        "back to the point of commencement.",
        "to the T.P.O.B.",
        "to the R.P.O.B.",
        "to POB.",
    ):
        text = (
            "BEGINNING at a pin; THENCE N 0° E 100 ft; THENCE S 90° E 100 ft; "
            f"THENCE S 0° W 100 ft; THENCE N 90° W 100 ft {ending}"
        )
        assert detect_triage_truncation_reason(text, four_no_to) is None, ending

    # Bare unanchored "point of commencement" must NOT satisfy closure
    unanchored_poc = (
        "COMMENCING at a monument; THENCE N 0° E 100 ft; THENCE S 90° E 100 ft; "
        "THENCE S 0° W 100 ft; THENCE N 90° W 50 ft to a pin 20 feet east of the point of commencement."
    )
    assert detect_triage_truncation_reason(unanchored_poc, four_no_to) == "missing_pob_closure"


@pytest.mark.parametrize("use_parsed_destination", [False, True])
@pytest.mark.parametrize(
    ("destination", "expected"),
    [
        ("a pin 100 feet from the point of beginning", "missing_pob_closure"),
        ("a stone 12 feet north of the P.O.B.", "missing_pob_closure"),
        ("a monument from which the point of beginning bears N 30° E", "missing_pob_closure"),
        ("a pin between the oak and the point of beginning", "missing_pob_closure"),
        ("a pin 100 feet from a stone at the point of beginning", "missing_pob_closure"),
        ("a pin 100 feet from a line extending to the point of beginning", "missing_pob_closure"),
        (
            "a monument on the line from said monument to the point of beginning",
            "missing_pob_closure",
        ),
        ("a pin on a line extending to the point of beginning", "missing_pob_closure"),
        ("a point at the beginning of a curve", "missing_pob_closure"),
        ("the point of beginning of a curve", "missing_pob_closure"),
        ("the point of beginning of the curve", "missing_pob_closure"),
        ("the point of beginning of a circular curve", "missing_pob_closure"),
        ("the point of beginning of a non-tangent curve", "missing_pob_closure"),
        ("the point of beginning of a spiral curve", "missing_pob_closure"),
        ("the point and place of beginning of the next circular arc", "missing_pob_closure"),
        ("the point of beginning of the next course", "missing_pob_closure"),
        ("the P.O.B. of the curve", "missing_pob_closure"),
        ("the beginning of the next course", "missing_pob_closure"),
        ("a post at the beginning of the easement", "missing_pob_closure"),
        ("a stone at the beginning of Lot 9", "missing_pob_closure"),
        ("a pin at the beginning\npoint of a curve", "missing_pob_closure"),
        ("a pin at the beginning corner of Lot 2", "missing_pob_closure"),
        ("a stone 200 feet west of a pin at the P.O.B.", "missing_pob_closure"),
        ("a pin 100 feet easterly of a monument at the point of beginning", "missing_pob_closure"),
        ("the point of beginning", None),
        ("the point of beginning of Parcel 1", None),
        ("the point of beginning of this tract", None),
        ("the P.O.B. of Parcel 1", None),
        ("a pin at the beginning", None),
        ("a pin at the beginning point", None),
        ("a pin at the beginning corner of this tract", None),
        ("a stone at the point and place of beginning", None),
        ("a pin which marks the point of beginning", None),
        ("a pin, returning to the point of beginning", None),
        ("a point corner to Smith, which last mentioned point is the place of beginning", None),
        ("a point in the southerly line of Main Street and place of beginning", None),
    ],
)
def test_triage_distinguishes_return_destination_from_offset_reference(
    use_parsed_destination: bool, destination: str, expected: str | None
) -> None:
    from types import SimpleNamespace

    from mp_ocr import detect_triage_truncation_reason

    calls = [SimpleNamespace(to=None) for _ in range(4)]
    if use_parsed_destination:
        calls[-1].to = destination
        ending = "to a monument"
    else:
        ending = f"to {destination}"

    # The recorded last leg falls one foot short, even when it states a return.
    text = (
        "BEGINNING at a pin; THENCE N 0° E 100 ft; THENCE S 90° E 100 ft; "
        f"THENCE S 0° W 100 ft; THENCE N 90° W 99 ft {ending}."
    )
    assert detect_triage_truncation_reason(text, calls) == expected


@pytest.mark.parametrize(
    "qualifier", ["parallel to Main Street", "along a line east of Main Street"]
)
def test_triage_recognizes_return_after_a_course_qualifier(qualifier: str) -> None:
    from types import SimpleNamespace

    from mp_ocr import detect_triage_truncation_reason

    text = (
        "BEGINNING at a pin; THENCE N 0° E 100 ft; THENCE N 90° E 100 ft; "
        f"THENCE S 0° E 100 ft; THENCE N 90° W {qualifier} 99 ft "
        "to a pin at the point of beginning."
    )
    assert detect_triage_truncation_reason(text, [SimpleNamespace(to=None)] * 4) is None


def test_triage_truncation_per_tract_numbered_courses_and_trailing_clauses() -> None:
    from types import SimpleNamespace

    from mp_ocr import detect_triage_truncation_reason

    def _c(*, is_tie_in: bool = False, to: str | None = None) -> Any:
        return SimpleNamespace(
            is_tie_in=is_tie_in, curve_dir=None, radius_ft=None, along=None, to=to, notes=None
        )

    four_open = [_c(), _c(), _c(), _c(to="a monument")]
    four_closed = [_c(), _c(), _c(), _c(to="the point of beginning")]
    four_no_to = [_c(), _c(), _c(), _c()]

    # Multi-tract: Tract 1 truncated, Tract 2 closed -> Tract 2 must NOT mask Tract 1
    tr1_trunc_text = (
        "TRACT #1: BEGINNING at pin A; THENCE N 0° E 100 ft; THENCE S 90° E 100 ft; "
        "THENCE S 0° W 100 ft; THENCE N 90° W 50 ft to a monument.\n\n"
        "TRACT #2: BEGINNING at pin B; THENCE N 0° E 50 ft; THENCE S 90° E 50 ft; "
        "THENCE S 0° W 50 ft; THENCE N 90° W 50 ft to the point of beginning."
    )
    tracts_tr1_trunc = [
        SimpleNamespace(label="Tract 1", tract_type="main", calls=four_open, skipped_courses=[]),
        SimpleNamespace(label="Tract 2", tract_type="main", calls=four_closed, skipped_courses=[]),
    ]
    assert (
        detect_triage_truncation_reason(
            tr1_trunc_text, [*four_open, *four_closed], tracts=tracts_tr1_trunc
        )
        == "missing_pob_closure"
    )

    # Multi-tract: Tract 1 closes (OCR typo -> to=None) + trailing EASEMENT with "thence" -> NO false positive
    tr1_ok_easement_text = (
        "BEGINNING at pin A; THENCE N 0° E 100 ft; THENCE S 90° E 100 ft; "
        "THENCE S 0° W 100 ft; THENCE N 90° W 100 ft CO THE POINT AND PLACE OF BEGINNING.\n\n"
        "TOGETHER WITH a 20-foot easement running thence easterly 40 feet to Main St."
    )
    tracts_with_easement = [
        SimpleNamespace(label="Tract 1", tract_type="main", calls=four_no_to, skipped_courses=[]),
        SimpleNamespace(
            label="Easement 1", tract_type="easement", calls=[_c()], skipped_courses=[]
        ),
    ]
    assert (
        detect_triage_truncation_reason(
            tr1_ok_easement_text, [*four_no_to, _c()], tracts=tracts_with_easement
        )
        is None
    )

    # Multi-tract: unheaded tracts split by BEGINNING openers also catch Tract 1 truncation
    unheaded_tr1_trunc = (
        "BEGINNING at pin A; THENCE N 0° E 100 ft; THENCE S 90° E 100 ft; "
        "THENCE S 0° W 100 ft; THENCE N 90° W 50 ft to a monument.\n\n"
        "ALSO BEGINNING at pin B; THENCE N 0° E 50 ft; THENCE S 90° E 50 ft; "
        "THENCE S 0° W 50 ft; THENCE N 90° W 50 ft to the point of beginning."
    )
    assert (
        detect_triage_truncation_reason(
            unheaded_tr1_trunc, [*four_open, *four_closed], tracts=tracts_tr1_trunc
        )
        == "missing_pob_closure"
    )

    # Multi-tract: EXCEPTION tract with 4 calls is NOT subject to boundary-only POB check
    tracts_open_exc = [
        SimpleNamespace(label="Tract 1", tract_type="main", calls=four_closed, skipped_courses=[]),
        SimpleNamespace(
            label="Exception 1", tract_type="exception", calls=four_open, skipped_courses=[]
        ),
    ]
    assert (
        detect_triage_truncation_reason(
            _LEGAL_SQUARE, [*four_closed, *four_open], tracts=tracts_open_exc
        )
        is None
    )

    # Single-element tracts list closes cleanly when POB is present via call.to
    single_tract = [
        SimpleNamespace(label="Tract 1", tract_type="main", calls=four_closed, skipped_courses=[])
    ]
    assert detect_triage_truncation_reason(_LEGAL_SQUARE, four_closed, tracts=single_tract) is None

    # Multi-tract: EXCEPTION tract with < 3 straight calls IS flagged as insufficient_boundary_calls
    tracts_short_exc = [
        SimpleNamespace(label="Tract 1", tract_type="main", calls=four_closed, skipped_courses=[]),
        SimpleNamespace(
            label="Exception 1", tract_type="exception", calls=[_c(), _c()], skipped_courses=[]
        ),
    ]
    assert (
        detect_triage_truncation_reason(
            _LEGAL_SQUARE, [*four_closed, _c(), _c()], tracts=tracts_short_exc
        )
        == "insufficient_boundary_calls"
    )

    # Single-tract numbered courses WITHOUT THENCE, truncated before POB -> detected!
    numbered_truncated = (
        "BEGINNING at an iron pin;\n"
        "(1) N 0° E 100 feet to a pin;\n"
        "(2) S 90° E 100 feet to a pin;\n"
        "(3) S 0° W 100 feet to a pin;\n"
        "(4) N 90° W 50 feet to a stone monument."
    )
    assert detect_triage_truncation_reason(numbered_truncated, four_open) == "missing_pob_closure"

    # Single-tract with commencement tie-in POB followed by truncated boundary courses -> detected!
    tie_in_truncated = (
        "COMMENCING at a stone monument; "
        "THENCE N 0° E 50 feet to the POINT OF BEGINNING; "
        "THENCE N 90° E 100 feet to a pin; "
        "THENCE S 0° E 100 feet to a pin; "
        "THENCE S 90° W 100 feet to a pin."
    )
    tie_in_calls = [_c(is_tie_in=True, to="the POINT OF BEGINNING"), _c(), _c(), _c(to="a pin")]
    assert detect_triage_truncation_reason(tie_in_truncated, tie_in_calls) == "missing_pob_closure"

    # Single-tract with trailing TOGETHER WITH ... thence after OCR-typo closure -> NOT truncated!
    single_trailing_recital = (
        "BEGINNING at a pin; THENCE N 0° E 100 ft; THENCE S 90° E 100 ft; "
        "THENCE S 0° W 100 ft; THENCE N 90° W 100 ft CO the point and place of beginning.\n"
        "TOGETHER WITH a driveway easement running thence easterly 30 feet to the highway."
    )
    assert detect_triage_truncation_reason(single_trailing_recital, four_no_to) is None

    # Single-tract truncated before BEING THE SAME recital mentioning point of beginning -> detected!
    single_trunc_recital = (
        "BEGINNING at a pin; THENCE N 0° E 100 ft; THENCE S 90° E 100 ft; "
        "THENCE S 0° W 100 ft; THENCE N 90° W 50 ft to a stone.\n"
        "BEING THE SAME premises commencing at the point of beginning of Lot 9."
    )
    assert detect_triage_truncation_reason(single_trunc_recital, four_open) == "missing_pob_closure"


def test_locate_legal_description_pages_forwards_label_images_only_when_supported(
    tmp_path: Path,
) -> None:
    pdf = _write_blank_pdf(tmp_path / "four.pdf", 4)
    png = _write_tiny_png(tmp_path / "p.png")

    class _LabelAwareClient:
        model = "label-aware"

        def __init__(self) -> None:
            self.seen_label_flags: list[bool] = []

        def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
            return _LEGAL_SQUARE

        def generate_text_with_pdf(
            self, prompt: str, pdf_path: str, *, response_mime_type: str | None = None
        ) -> str:
            return "RAW"

        def generate_text_with_images(
            self,
            prompt: str,
            image_paths: Any,
            *,
            response_mime_type: str | None = None,
            label_images: bool = False,
        ) -> str:
            self.seen_label_flags.append(label_images)
            return '{"pages": [2]}' if response_mime_type == "application/json" else "RAW IMG"

    client = _LabelAwareClient()
    proc = PDFProcessor(client=client, cache=False)
    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        assert proc.locate_legal_description_pages(str(pdf)) == [2]
        assert proc.extract_text_from_images([png, png]) == "RAW IMG"
    # Locator passes label_images=True; OCR extract_text_from_images keeps default False.
    assert client.seen_label_flags == [True, False]

    # Client accepting **kwargs also receives label_images=True during locator calls.
    seen_kwargs: list[dict[str, Any]] = []

    class _VarKwClient:
        model = "varkw"

        def generate_text(self, prompt: str, **kwargs: Any) -> str:
            return _LEGAL_SQUARE

        def generate_text_with_pdf(self, prompt: str, pdf_path: str, **kwargs: Any) -> str:
            return "RAW"

        def generate_text_with_images(self, prompt: str, image_paths: Any, **kwargs: Any) -> str:
            seen_kwargs.append(dict(kwargs))
            return (
                '{"pages": [3]}'
                if kwargs.get("response_mime_type") == "application/json"
                else "IMG"
            )

    v_proc = PDFProcessor(client=_VarKwClient(), cache=False)
    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        assert v_proc.locate_legal_description_pages(str(pdf)) == [3]
        assert v_proc.extract_text_from_images([png, png]) == "IMG"
    assert seen_kwargs[0].get("label_images") is True
    assert "label_images" not in seen_kwargs[1]


def test_bridge_located_page_gaps_and_escalation_bridging(tmp_path: Path) -> None:
    from mp_ocr.extract import _bridge_located_page_gaps

    assert _bridge_located_page_gaps([1, 3]) == [1, 3]
    assert _bridge_located_page_gaps([3, 5]) == [3, 4, 5]
    assert _bridge_located_page_gaps([2, 4]) == [2, 3, 4]
    assert _bridge_located_page_gaps([2, 5]) == [2, 5]
    assert _bridge_located_page_gaps([0, -2, 1, 3, 5]) == [1, 3, 4, 5]

    pdf6 = _write_blank_pdf(tmp_path / "six_esc.pdf", 6)
    png = _write_tiny_png(tmp_path / "p_esc.png")

    # Escalation locator path bridges [3, 5] -> [3, 4, 5]
    gap_proc = PDFProcessor(
        client=_RecordingStubClient(locate_response='{"pages": [3, 5]}'), cache=False
    )
    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        _, _, esc_pages = gap_proc.extract_legal_description_from_images(str(pdf6))
    assert esc_pages == [3, 4, 5]

    # Escalation locator path does NOT bridge cover-page gap [1, 3]
    cover_proc = PDFProcessor(
        client=_RecordingStubClient(locate_response='{"pages": [1, 3]}'), cache=False
    )
    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, pages=None, **kw: [png] * len(pages or [1]),
    ):
        _, _, esc_cover_pages = cover_proc.extract_legal_description_from_images(str(pdf6))
    assert esc_cover_pages == [1, 3]
