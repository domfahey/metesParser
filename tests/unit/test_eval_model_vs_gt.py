"""Unit tests for scripts/eval_model_vs_gt.py (offline, mocked LLM clients)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mp_models import DeedCall

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "eval_model_vs_gt.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("eval_model_vs_gt", SCRIPT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_self_check_matches_all_sample_ground_truths() -> None:
    mod = _load_module()
    assert mod.main(["--self-check"]) == 0


def test_sanitize_slug() -> None:
    mod = _load_module()
    assert mod.sanitize_slug("anthropic/claude-haiku-5.5") == "anthropic_claude-haiku-5.5"
    assert mod.sanitize_slug("  ///  ") == "model"


def test_discover_deeds_supports_single_and_multiple_filters(tmp_path: Path) -> None:
    mod = _load_module()
    for name in ("Alpha (1 - 1)", "Beta (2 - 2)", "Gamma (3 - 3)"):
        (tmp_path / f"{name}.ground_truth.json").write_text("{}", encoding="utf-8")
    assert len(mod.discover_deeds(tmp_path, name_filter="beta")) == 1
    matched = mod.discover_deeds(tmp_path, name_filter=["1 - 1", "gamma"])
    assert [p.name for p in matched] == [
        "Alpha (1 - 1).ground_truth.json",
        "Gamma (3 - 3).ground_truth.json",
    ]


def test_compare_calls_exact_and_edge_cases() -> None:
    mod = _load_module()
    ext = [
        DeedCall(
            course=1,
            direction_text="N 45°00'00\" E",
            bearing_azimuth_deg_from_north=45.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=2,
            direction_text="southeasterly",
            bearing_azimuth_deg_from_north=None,
            distance_ft=50.0,
        ),
    ]
    exp = [
        {"course": 1, "bearing_azimuth_deg_from_north": 45.01, "distance_ft": 100.02},
        {"course": 2, "bearing_azimuth_deg_from_north": None, "distance_ft": 50.0},
    ]
    ok = mod.compare_calls(ext, exp)
    assert ok["exact"] is True
    assert ok["matched"] == 2

    # Fabricated bearing on a cardinal-only course must fail
    fabricated = [
        ext[0],
        DeedCall(
            course=2,
            direction_text="S 45° E",
            bearing_azimuth_deg_from_north=135.0,
            distance_ft=50.0,
        ),
    ]
    bad = mod.compare_calls(fabricated, exp)
    assert bad["exact"] is False
    assert bad["matched"] == 1
    assert "cardinal-only" in bad["mismatches"][0]["issues"][0]

    # Zero-call deed handling
    assert mod.compare_calls([], [])["exact"] is True
    spurious = mod.compare_calls([ext[0]], [])
    assert spurious["exact"] is False
    assert spurious["mismatches"][0]["type"] == "spurious_calls_on_zero_call_deed"


def test_classify_result_buckets() -> None:
    mod = _load_module()
    assert mod.classify_result({"status": "error"}) == "api_error"
    assert (
        mod.classify_result(
            {
                "status": "ok",
                "norm": {"exact": True, "n_exp": 4, "n_ext": 4},
                "legal": {"exact": True},
            }
        )
        == "exact"
    )
    assert (
        mod.classify_result(
            {
                "status": "ok",
                "norm": {"exact": False, "n_exp": 4, "n_ext": 3},
                "legal": {"exact": True},
            }
        )
        == "normalization_regression"
    )
    assert (
        mod.classify_result(
            {
                "status": "ok",
                "norm": {"exact": False, "n_exp": 0, "n_ext": 2},
                "legal": {"exact": False},
            }
        )
        == "zero_call_false_positive"
    )
    assert (
        mod.classify_result(
            {
                "status": "ok",
                "norm": {"exact": False, "n_exp": 4, "n_ext": 3},
                "legal": {"exact": False},
            }
        )
        == "call_count_mismatch"
    )
    assert (
        mod.classify_result(
            {
                "status": "ok",
                "norm": {"exact": False, "n_exp": 4, "n_ext": 4},
                "legal": {"exact": False},
            }
        )
        == "value_mismatch"
    )


def test_build_client_disables_fallback_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_module()
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-test-key")
    client, resolved = mod.build_client(provider="openrouter", model="anthropic/claude-haiku-5.5")
    assert resolved == "anthropic/claude-haiku-5.5"
    assert client.fallback_model is None
    assert client.reasoning_effort == "low"

    client_off, _ = mod.build_client(
        provider="openrouter",
        model="anthropic/claude-haiku-5.5",
        reasoning_effort="off",
        pdf_engine="mistral-ocr",
    )
    assert client_off.reasoning_effort is None
    assert client_off.pdf_engine == "mistral-ocr"

    with pytest.raises(ValueError, match="Unsupported provider"):
        mod.build_client(provider="unknown")


def test_evaluate_deed_end_to_end_and_resume(tmp_path: Path) -> None:
    mod = _load_module()
    legal_text = (
        "BEGINNING at a pin; "
        "THENCE North 00 degrees 00 minutes 00 seconds East, 100.00 feet to a pin; "
        "THENCE South 90 degrees 00 minutes 00 seconds East, 100.00 feet to a pin; "
        "THENCE South 00 degrees 00 minutes 00 seconds West, 100.00 feet to a pin; "
        "THENCE North 90 degrees 00 minutes 00 seconds West, 100.00 feet to the point of beginning."
    )
    gt = {
        "expected_legal_description": legal_text,
        "expected_calls": [
            {"course": 1, "bearing_azimuth_deg_from_north": 0.0, "distance_ft": 100.0},
            {"course": 2, "bearing_azimuth_deg_from_north": 90.0, "distance_ft": 100.0},
            {"course": 3, "bearing_azimuth_deg_from_north": 180.0, "distance_ft": 100.0},
            {"course": 4, "bearing_azimuth_deg_from_north": 270.0, "distance_ft": 100.0},
        ],
    }
    stem = "Test Square - Deed Image (1 - 1)"
    (tmp_path / f"{stem}.pdf").write_bytes(b"%PDF-1.4\nfake\n")
    gt_path = tmp_path / f"{stem}.ground_truth.json"
    gt_path.write_text(json.dumps(gt), encoding="utf-8")

    calls_seen = {"pdf": 0, "text": 0}

    class FakeClient:
        model = "fake/model"

        def generate_text_with_pdf(
            self, prompt: str, pdf_path: str, *, response_mime_type: str | None = None
        ) -> str:
            calls_seen["pdf"] += 1
            return f"HEADER\n\n{legal_text}\n\nFOOTER"

        def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
            calls_seen["text"] += 1
            return legal_text

    results_dir = tmp_path / "results"
    rec = mod.evaluate_deed(
        gt_path,
        client_factory=lambda: (FakeClient(), "fake/model"),
        results_dir=results_dir,
        cache_dir=None,
        use_cache=False,
        skip_llm_normalize=False,
    )
    assert rec["status"] == "ok"
    assert rec["classification"] == "exact"
    assert rec["norm"]["exact"] is True
    assert rec["norm"]["matched"] == 4
    assert calls_seen == {"pdf": 1, "text": 2}

    # Second run resumes from checkpoint without calling client again
    rec2 = mod.evaluate_deed(
        gt_path,
        client_factory=lambda: (_ for _ in ()).throw(AssertionError("should resume")),
        results_dir=results_dir,
        cache_dir=None,
        use_cache=False,
        skip_llm_normalize=False,
    )
    assert rec2["deed"] == stem

    summary = mod.summarize_results([rec], provider="openrouter", model="fake/model", wall_s=1.2)
    assert summary["exact_deeds_norm"] == 1
    assert summary["matched_courses_norm"] == 4
    assert summary["api_calls"] == 0
    md = mod.render_markdown_report(summary, [rec])
    assert "fake/model" in md
    assert "| API calls | 0 |" in md
    assert "None (100% exact" in md

    rec_with_calls = {**rec, "usage": {**rec["usage"], "api_calls": 3}}
    summary_calls = mod.summarize_results(
        [rec_with_calls], provider="openrouter", model="fake/model", wall_s=1.2
    )
    assert summary_calls["api_calls"] == 3
    md_calls = mod.render_markdown_report(summary_calls, [rec_with_calls])
    assert "| API calls | 3 |" in md_calls


def test_instrument_usage_tracks_openrouter_tokens_and_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_module()
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-secret-never-logged")
    client, _ = mod.build_client(provider="openrouter", model="anthropic/claude-haiku-5.5")

    fake_resp = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=1200, completion_tokens=300, cost=0.00027)
    )
    client._client.chat.completions.create = lambda *a, **kw: fake_resp
    totals = {"prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "api_calls": 0}
    mod._instrument_usage(client, totals)
    client._client.chat.completions.create(model="anthropic/claude-haiku-5.5", messages=[])
    assert totals == {
        "prompt_tokens": 1200,
        "completion_tokens": 300,
        "cost_usd": pytest.approx(0.00027),
        "api_calls": 1,
    }
    assert "or-secret-never-logged" not in json.dumps(totals)


def test_escalation_slug_checkpoint_isolation_raw_text_and_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import patch

    from pypdf import PdfWriter

    mod = _load_module()
    monkeypatch.setattr(mod, "load_dotenv", lambda *a, **kw: False)
    assert (
        mod._default_output_slug(
            provider="openrouter",
            model="anthropic/claude-haiku-5.5",
            escalation_policy="never",
            skip_llm_normalize=False,
        )
        == "openrouter_anthropic_claude-haiku-5.5"
    )
    esc_slug = mod._default_output_slug(
        provider="openrouter",
        model="anthropic/claude-haiku-5.5",
        escalation_policy="unverified",
        escalation_model="anthropic/claude-sonnet-5.5",
        escalation_dpi=300,
        skip_llm_normalize=False,
    )
    assert esc_slug == (
        "openrouter_anthropic_claude-haiku-5.5__esc_unverified_anthropic_claude-sonnet-5.5_dpi300"
    )

    # Invalid --escalate-dpi exits cleanly with code 2
    assert mod.main(["--escalate-policy", "unverified", "--escalate-dpi", "0"]) == 2
    assert mod.main(["--escalate-policy", "unverified", "--escalate-dpi", "601"]) == 2

    broken_text = (
        "BEGINNING at a pin; "
        "THENCE N 0°00'00\" E, 100.00 feet; "
        "THENCE S 90°00'00\" E, 100.00 feet; "
        "THENCE S 0°00'00\" W, 100.00 feet; "
        "THENCE N 90°00'00\" W, 99.00 feet to the point of beginning."
    )
    fixed_text = broken_text.replace("99.00", "100.00")
    gt = {
        "expected_legal_description": fixed_text,
        "expected_calls": [
            {"course": 1, "bearing_azimuth_deg_from_north": 0.0, "distance_ft": 100.0},
            {"course": 2, "bearing_azimuth_deg_from_north": 90.0, "distance_ft": 100.0},
            {"course": 3, "bearing_azimuth_deg_from_north": 180.0, "distance_ft": 100.0},
            {"course": 4, "bearing_azimuth_deg_from_north": 270.0, "distance_ft": 100.0},
        ],
    }
    stem = "Test Esc - Deed Image (2 - 2)"
    pdf_path = tmp_path / f"{stem}.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    with pdf_path.open("wb") as handle:
        writer.write(handle)
    gt_path = tmp_path / f"{stem}.ground_truth.json"
    gt_path.write_text(json.dumps(gt), encoding="utf-8")
    fake_png = tmp_path / "p1.png"
    fake_png.write_bytes(b"\x89PNG\r\n\x1a\n")

    class _PriClient:
        model = "fake/haiku"

        def generate_text_with_pdf(self, prompt: str, pdf_path: str, **kwargs):
            return "**MARKDOWN RAW**\n" + broken_text

        def generate_text(self, prompt: str, **kwargs):
            return broken_text

        def generate_text_with_images(self, prompt: str, image_paths, **kwargs):
            return '{"pages": [1]}'

    class _EscClient:
        model = "fake/sonnet"

        def generate_text_with_pdf(self, prompt: str, pdf_path: str, **kwargs):
            return fixed_text

        def generate_text(self, prompt: str, **kwargs):
            return fixed_text

        def generate_text_with_images(self, prompt: str, image_paths, **kwargs):
            return "CLEAN ESCALATED RAW\n" + fixed_text

    results_dir = tmp_path / "results"
    # First run without escalation saves a policy="never" checkpoint
    rec_never = mod.evaluate_deed(
        gt_path,
        client_factory=lambda: (_PriClient(), "fake/haiku"),
        results_dir=results_dir,
        cache_dir=None,
        use_cache=False,
        escalation_policy="never",
    )
    assert rec_never["norm"]["exact"] is False
    assert rec_never["markdown"]["raw"] is True

    # Running with escalation_policy="closure_failed" must NOT reuse the stale policy="never" checkpoint
    with patch("mp_ocr.extract.preprocess_pdf_pages_for_ocr", return_value=[fake_png]):
        rec_esc = mod.evaluate_deed(
            gt_path,
            client_factory=lambda: (_PriClient(), "fake/haiku"),
            results_dir=results_dir,
            cache_dir=None,
            use_cache=False,
            escalation_policy="closure_failed",
            escalation_client_factory=lambda: (_EscClient(), "fake/sonnet"),
            escalation_model="fake/sonnet",
            escalation_dpi=300,
        )
    assert rec_esc["norm"]["exact"] is True
    assert rec_esc["escalation"]["triggered"] is True
    assert rec_esc["escalation"]["selected"] == "escalated"
    # Selected escalated raw_text replaced primary raw_text (no stale markdown leak!)
    assert rec_esc["markdown"]["raw"] is False
    assert rec_esc["raw_len"] == len("CLEAN ESCALATED RAW\n" + fixed_text)

    # Matching escalation config DOES resume from checkpoint without invoking clients
    rec_resumed = mod.evaluate_deed(
        gt_path,
        client_factory=lambda: (_ for _ in ()).throw(AssertionError("should resume")),
        results_dir=results_dir,
        cache_dir=None,
        use_cache=False,
        escalation_policy="closure_failed",
        escalation_model="fake/sonnet",
        escalation_dpi=300,
    )
    assert rec_resumed["escalation"]["selected"] == "escalated"

    # Changed escalation_dpi, primary model, or escalation_model=None vs stale model invalidate checkpoint
    assert (
        mod._checkpoint_matches_escalation(
            rec_esc,
            escalation_policy="closure_failed",
            escalation_model="fake/sonnet",
            escalation_dpi=400,
        )
        is False
    )
    assert (
        mod._checkpoint_matches_escalation(
            rec_esc,
            escalation_policy="closure_failed",
            escalation_model=None,
            escalation_dpi=300,
            primary_model="fake/haiku",
        )
        is False
    )
    assert (
        mod._checkpoint_matches_escalation(
            rec_esc,
            escalation_policy="closure_failed",
            escalation_model="fake/sonnet",
            escalation_dpi=300,
            primary_model="other/model",
        )
        is False
    )

    summary = mod.summarize_results(
        [rec_esc], provider="openrouter", model="fake/haiku", wall_s=1.0
    )
    assert summary["escalation_triggered"] == 1
    assert summary["escalation_agreed"] == 0
    assert summary["escalation_disagreed"] == 1
    assert summary["escalation_selected_escalated"] == 1
    md = mod.render_markdown_report(summary, [rec_esc])
    assert "Escalations (triggered / agreed / selected) | 1 / 0 / 1 |" in md


def test_eval_deed_truncation_fallback_corrupt_checkpoint_and_primary_preserved(
    tmp_path: Path,
) -> None:
    from unittest.mock import patch

    from pypdf import PdfWriter

    mod = _load_module()
    assert (
        mod._checkpoint_matches_escalation(
            {"status": "ok", "model": "m"},
            escalation_policy="never",
            escalation_model=None,
            escalation_dpi=300,
            primary_model="m",
            skip_llm_normalize=False,
        )
        is True
    )
    assert (
        mod._checkpoint_matches_escalation(
            {"status": "ok", "model": "m"},
            escalation_policy="closure_failed",
            escalation_model="m",
            escalation_dpi=300,
            primary_model="m",
            skip_llm_normalize=False,
        )
        is False
    )

    broken = (
        "BEGINNING at a pin; "
        "THENCE N 0°00'00\" E, 100.00 feet; "
        "THENCE S 90°00'00\" E, 100.00 feet; "
        "THENCE S 0°00'00\" W, 100.00 feet; "
        "THENCE N 90°00'00\" W, 99.00 feet to the point of beginning."
    )
    trunc = "BEGINNING at a pin; THENCE N 0°00'00\" E, 100.00 feet."
    fixed = broken.replace("99.00", "100.00")
    stem = "Fallback Test (1 - 1)"
    pdf_path = tmp_path / f"{stem}.pdf"
    w = PdfWriter()
    for _ in range(3):
        w.add_blank_page(width=612, height=792)
    with pdf_path.open("wb") as h:
        w.write(h)
    gt_path = tmp_path / f"{stem}.ground_truth.json"
    gt_path.write_text(
        json.dumps(
            {
                "expected_legal_description": fixed,
                "expected_calls": [
                    {"course": 1, "bearing_azimuth_deg_from_north": 0.0, "distance_ft": 100.0},
                    {"course": 2, "bearing_azimuth_deg_from_north": 90.0, "distance_ft": 100.0},
                    {"course": 3, "bearing_azimuth_deg_from_north": 180.0, "distance_ft": 100.0},
                    {"course": 4, "bearing_azimuth_deg_from_north": 270.0, "distance_ft": 100.0},
                ],
            }
        ),
        encoding="utf-8",
    )
    png = tmp_path / "p.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")

    # Pre-seed a corrupt checkpoint JSON; evaluate_deed must ignore it instead of crashing
    results_dir = tmp_path / "res"
    results_dir.mkdir()
    (results_dir / f"{stem}.json").write_text("{corrupt json", encoding="utf-8")

    seen_pages: list[list[int] | None] = []
    text_replies = [broken, broken, trunc, trunc, fixed, fixed]
    img_replies = ['{"pages": [2]}', "**SUBSET_RAW**", "FINAL_FALLBACK_RAW"]
    client = SimpleNamespace(
        model="fake/same",
        generate_text_with_pdf=lambda *a, **k: broken,
        generate_text=lambda *a, **k: text_replies.pop(0),
        generate_text_with_images=lambda *a, **k: img_replies.pop(0),
    )

    def _track_pre(_p: Path, _d: Path, *, pages: Any = None, **kw: Any) -> list[Path]:
        seen_pages.append(list(pages) if pages is not None else None)
        return [png] * len(pages or [1])

    with patch("mp_ocr.extract.preprocess_pdf_pages_for_ocr", side_effect=_track_pre):
        rec = mod.evaluate_deed(
            gt_path,
            client_factory=lambda: (client, "fake/same"),
            results_dir=results_dir,
            cache_dir=None,
            use_cache=False,
            escalation_policy="closure_failed",
            skip_llm_normalize=False,
        )
    assert rec["escalation"]["legal_pages"] == [1, 2, 3]
    assert rec["escalation"]["selected"] == "escalated"
    assert rec["raw_len"] == len("FINAL_FALLBACK_RAW")
    assert rec["markdown"]["raw"] is False
    # Render cache reused page 2 across truncation fallback!
    assert seen_pages == [[1, 2, 3], [2], [1, 3]]


def test_evaluate_deed_multitract_under_escalation_does_not_crash_on_none_area(
    tmp_path: Path,
) -> None:
    from unittest.mock import patch

    from pypdf import PdfWriter

    mod = _load_module()
    two_tract_broken = (
        "TRACT 1:\n"
        "BEGINNING at a pin; "
        "THENCE N 0°00'00\" E, 100.00 feet; "
        "THENCE N 90°00'00\" E, 100.00 feet; "
        "THENCE S 0°00'00\" W, 100.00 feet; "
        "THENCE N 90°00'00\" W, 100.00 feet to the point of beginning.\n"
        "TRACT 2:\n"
        "BEGINNING at an iron pipe; "
        "THENCE N 0°00'00\" E, 50.00 feet; "
        "THENCE N 90°00'00\" E, 50.00 feet; "
        "THENCE S 0°00'00\" W, 50.00 feet; "
        "THENCE N 90°00'00\" W, 45.00 feet to the point of beginning."
    )
    two_tract_fixed = two_tract_broken.replace("45.00", "50.00")

    stem = "MultiTract Test (1 - 2)"
    pdf_path = tmp_path / f"{stem}.pdf"
    w = PdfWriter()
    w.add_blank_page(width=612, height=792)
    with pdf_path.open("wb") as h:
        w.write(h)
    gt_path = tmp_path / f"{stem}.ground_truth.json"
    gt_path.write_text(
        json.dumps({"expected_legal_description": two_tract_fixed, "expected_calls": []}),
        encoding="utf-8",
    )
    png = tmp_path / "p.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")

    replies = [two_tract_broken, two_tract_broken, two_tract_fixed, two_tract_fixed]
    client = SimpleNamespace(
        model="fake/mt",
        generate_text_with_pdf=lambda *a, **k: two_tract_broken,
        generate_text=lambda *a, **k: replies.pop(0),
        generate_text_with_images=lambda *a, **k: two_tract_fixed,
    )
    with patch("mp_ocr.extract.preprocess_pdf_pages_for_ocr", return_value=[png]):
        rec = mod.evaluate_deed(
            gt_path,
            client_factory=lambda: (client, "fake/mt"),
            results_dir=tmp_path / "res",
            cache_dir=None,
            use_cache=False,
            escalation_policy="closure_failed",
            skip_llm_normalize=False,
        )
    assert rec["status"] == "ok", rec
    assert rec["escalation"]["triggered"] is True
    assert rec["escalation"]["selected"] == "escalated"

    # Prefer single-tract stated area over conflicting whole-text recital
    t_sole = SimpleNamespace(stated_area_sq_ft=12345.0)
    assert mod._extract_positive_stated_area_sq_ft("containing 5.0 acres", [t_sole]) == 12345.0
    assert mod._extract_positive_stated_area_sq_ft("containing 5.0 acres", [t_sole, t_sole]) is None


def test_skip_llm_normalize_and_triage_slug_and_checkpoint_matching() -> None:
    mod = _load_module()
    base = mod._default_output_slug(
        provider="openrouter",
        model="anthropic/claude-haiku-5.5",
        skip_llm_normalize=False,
    )
    default_slug = mod._default_output_slug(
        provider="openrouter",
        model="anthropic/claude-haiku-5.5",
    )
    skip_slug = mod._default_output_slug(
        provider="openrouter",
        model="anthropic/claude-haiku-5.5",
        skip_llm_normalize=True,
    )
    triage_slug = mod._default_output_slug(
        provider="openrouter",
        model="anthropic/claude-haiku-5.5",
        skip_llm_normalize=False,
        triage_primary_pages=True,
    )
    both_slug = mod._default_output_slug(
        provider="openrouter",
        model="anthropic/claude-haiku-5.5",
        skip_llm_normalize=True,
        triage_primary_pages=True,
    )
    assert default_slug == skip_slug
    assert len({base, skip_slug, triage_slug, both_slug}) == 4
    assert "__skip_norm" not in base
    assert "__skip_norm" in skip_slug
    assert "__triage" in triage_slug
    assert "__skip_norm" in both_slug and "__triage" in both_slug

    cached_baseline = {"model": "m", "escalation": {"policy": "never"}}
    assert mod._checkpoint_matches_escalation(
        cached_baseline,
        escalation_policy="never",
        escalation_model=None,
        escalation_dpi=300,
        primary_model="m",
        skip_llm_normalize=False,
        triage_primary_pages=False,
    )
    assert not mod._checkpoint_matches_escalation(
        cached_baseline,
        escalation_policy="never",
        escalation_model=None,
        escalation_dpi=300,
        primary_model="m",
        triage_primary_pages=False,
    )
    assert not mod._checkpoint_matches_escalation(
        cached_baseline,
        escalation_policy="never",
        escalation_model=None,
        escalation_dpi=300,
        primary_model="m",
        skip_llm_normalize=False,
        triage_primary_pages=True,
    )

    parser = mod.build_arg_parser()
    defaults = parser.parse_args([])
    assert defaults.skip_llm_normalize is True
    assert defaults.triage_primary_pages is False
    disabled = parser.parse_args(["--no-skip-llm-normalize"])
    assert disabled.skip_llm_normalize is False
    enabled = parser.parse_args(["--skip-llm-normalize", "--triage-primary-pages"])
    assert enabled.skip_llm_normalize is True
    assert enabled.triage_primary_pages is True


def test_evaluate_deed_skip_llm_normalize_bypasses_stage3(tmp_path: Path) -> None:
    mod = _load_module()
    legal_text = (
        "BEGINNING at a pin; "
        "THENCE North 00 degrees 00 minutes 00 seconds East, 100.00 feet to a pin; "
        "THENCE South 90 degrees 00 minutes 00 seconds East, 100.00 feet to a pin; "
        "THENCE South 00 degrees 00 minutes 00 seconds West, 100.00 feet to a pin; "
        "THENCE North 90 degrees 00 minutes 00 seconds West, 100.00 feet to the point of beginning."
    )
    gt = {
        "expected_legal_description": legal_text,
        "expected_calls": [
            {"course": 1, "bearing_azimuth_deg_from_north": 0.0, "distance_ft": 100.0},
            {"course": 2, "bearing_azimuth_deg_from_north": 90.0, "distance_ft": 100.0},
            {"course": 3, "bearing_azimuth_deg_from_north": 180.0, "distance_ft": 100.0},
            {"course": 4, "bearing_azimuth_deg_from_north": 270.0, "distance_ft": 100.0},
        ],
    }
    stem = "SkipNorm Square (1 - 1)"
    (tmp_path / f"{stem}.pdf").write_bytes(b"%PDF-1.4\nfake\n")
    gt_path = tmp_path / f"{stem}.ground_truth.json"
    gt_path.write_text(json.dumps(gt), encoding="utf-8")

    calls_seen = {"pdf": 0, "text": 0}

    class FakeClient:
        model = "fake/skip"

        def generate_text_with_pdf(
            self, prompt: str, pdf_path: str, *, response_mime_type: str | None = None
        ) -> str:
            calls_seen["pdf"] += 1
            return legal_text

        def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
            calls_seen["text"] += 1
            return legal_text

    rec = mod.evaluate_deed(
        gt_path,
        client_factory=lambda: (FakeClient(), "fake/skip"),
        results_dir=tmp_path / "results",
        cache_dir=None,
        use_cache=False,
        skip_llm_normalize=True,
    )
    assert rec["status"] == "ok"
    assert rec["skip_llm_normalize"] is True
    assert rec["triage_primary_pages"] is False
    assert rec["norm"]["exact"] is True
    assert calls_seen == {"pdf": 1, "text": 1}


def test_evaluate_deed_triage_subset_and_truncation_fallback(tmp_path: Path) -> None:
    from unittest.mock import patch

    from pypdf import PdfWriter

    mod = _load_module()
    full_square = (
        "BEGINNING at a pin; "
        "THENCE N 0°00'00\" E, 100.00 feet; "
        "THENCE N 90°00'00\" E, 100.00 feet; "
        "THENCE S 0°00'00\" W, 100.00 feet; "
        "THENCE N 90°00'00\" W, 100.00 feet to the point of beginning."
    )
    truncated_two = (
        "BEGINNING at a pin; THENCE N 0°00'00\" E, 100.00 feet; THENCE N 90°00'00\" E, 100.00 feet."
    )
    gt = {
        "expected_legal_description": full_square,
        "expected_calls": [
            {"course": 1, "bearing_azimuth_deg_from_north": 0.0, "distance_ft": 100.0},
            {"course": 2, "bearing_azimuth_deg_from_north": 90.0, "distance_ft": 100.0},
            {"course": 3, "bearing_azimuth_deg_from_north": 180.0, "distance_ft": 100.0},
            {"course": 4, "bearing_azimuth_deg_from_north": 270.0, "distance_ft": 100.0},
        ],
    }

    def _make_4page_pdf(stem: str) -> Path:
        pdf_path = tmp_path / f"{stem}.pdf"
        w = PdfWriter()
        for _ in range(4):
            w.add_blank_page(width=612, height=792)
        with pdf_path.open("wb") as h:
            w.write(h)
        gt_path = tmp_path / f"{stem}.ground_truth.json"
        gt_path.write_text(json.dumps(gt), encoding="utf-8")
        return gt_path

    png = tmp_path / "p.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")

    # Case 1: Triaged strict subset [1, 3] closes cleanly -> 0 full-PDF calls
    gt_ok = _make_4page_pdf("Triage OK (1 - 1)")
    seen_ok = {"pdf": 0, "images": 0, "text": 0}

    class TriageOkClient:
        model = "fake/triage"

        def generate_text_with_pdf(self, *a: Any, **k: Any) -> str:
            seen_ok["pdf"] += 1
            raise AssertionError("full PDF should not be called when triaged subset closes")

        def generate_text_with_images(self, prompt: str, imgs: Any, **k: Any) -> str:
            seen_ok["images"] += 1
            if seen_ok["images"] == 1:
                return json.dumps({"pages": [3]})
            return full_square

        def generate_text(self, *a: Any, **k: Any) -> str:
            seen_ok["text"] += 1
            return full_square

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, *, pages=None, **kw: [png] * len(pages or [1]),
    ):
        rec_ok = mod.evaluate_deed(
            gt_ok,
            client_factory=lambda: (TriageOkClient(), "fake/triage"),
            results_dir=tmp_path / "res_ok",
            cache_dir=None,
            use_cache=False,
            skip_llm_normalize=True,
            triage_primary_pages=True,
        )
    assert rec_ok["status"] == "ok"
    assert rec_ok["norm"]["exact"] is True
    assert rec_ok["triage"]["selected_pages"] == [1, 3]
    assert rec_ok["triage"]["strict_subset"] is True
    assert rec_ok["triage"]["fallback_triggered"] is False
    assert seen_ok == {"pdf": 0, "images": 2, "text": 1}

    # Case 2: Triaged strict subset [1, 3] is truncated (2 calls) -> falls back to full PDF
    gt_fb = _make_4page_pdf("Triage Fallback (1 - 2)")
    seen_fb = {"pdf": 0, "images": 0, "text": 0}

    class TriageFallbackClient:
        model = "fake/triage"

        def generate_text_with_pdf(self, *a: Any, **k: Any) -> str:
            seen_fb["pdf"] += 1
            return full_square

        def generate_text_with_images(self, prompt: str, imgs: Any, **k: Any) -> str:
            seen_fb["images"] += 1
            if seen_fb["images"] == 1:
                return json.dumps({"pages": [3]})
            return truncated_two

        def generate_text(self, *a: Any, **k: Any) -> str:
            seen_fb["text"] += 1
            return truncated_two if seen_fb["text"] == 1 else full_square

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, *, pages=None, **kw: [png] * len(pages or [1]),
    ):
        rec_fb = mod.evaluate_deed(
            gt_fb,
            client_factory=lambda: (TriageFallbackClient(), "fake/triage"),
            results_dir=tmp_path / "res_fb",
            cache_dir=None,
            use_cache=False,
            skip_llm_normalize=True,
            triage_primary_pages=True,
        )
    assert rec_fb["status"] == "ok"
    assert rec_fb["norm"]["exact"] is True
    assert rec_fb["triage"]["fallback_triggered"] is True
    assert seen_fb["pdf"] == 1

    # Case 3: Triaged strict subset [1, 3] has 4 courses + skipped malformed course -> falls back
    gt_skip = _make_4page_pdf("Triage Skip Fallback (1 - 3)")
    split_square = (
        "BEGINNING at a pin; "
        "THENCE North 00°00'00\" East 100.00 feet to a pin; "
        "THENCE North 90°00'00\" East along Smith; "
        "THENCE 100.00 feet to a pin; "
        "THENCE South 00°00'00\" West 100.00 feet to a pin; "
        "THENCE North 90°00'00\" West 100.00 feet to the point of beginning."
    )
    seen_skip = {"pdf": 0, "images": 0, "text": 0}

    class TriageSkipFallbackClient:
        model = "fake/triage"

        def generate_text_with_pdf(self, *a: Any, **k: Any) -> str:
            seen_skip["pdf"] += 1
            return full_square

        def generate_text_with_images(self, prompt: str, imgs: Any, **k: Any) -> str:
            seen_skip["images"] += 1
            if seen_skip["images"] == 1:
                return json.dumps({"pages": [3]})
            return split_square

        def generate_text(self, *a: Any, **k: Any) -> str:
            seen_skip["text"] += 1
            return split_square if seen_skip["text"] == 1 else full_square

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, *, pages=None, **kw: [png] * len(pages or [1]),
    ):
        rec_skip = mod.evaluate_deed(
            gt_skip,
            client_factory=lambda: (TriageSkipFallbackClient(), "fake/triage"),
            results_dir=tmp_path / "res_skip",
            cache_dir=None,
            use_cache=False,
            skip_llm_normalize=True,
            triage_primary_pages=True,
        )
    assert rec_skip["status"] == "ok"
    assert rec_skip["norm"]["exact"] is True
    assert rec_skip["triage"]["fallback_triggered"] is True
    assert rec_skip["triage"]["fallback_reason"] == "skipped_courses_present"
    assert seen_skip["pdf"] == 1

    summary = mod.summarize_results(
        [rec_ok, rec_fb], provider="openrouter", model="fake/triage", wall_s=1.0
    )
    assert summary["triage_subset_deeds"] == 2
    assert summary["triage_fallback_deeds"] == 1
    md = mod.render_markdown_report(summary, [rec_ok, rec_fb])
    assert "Triage" in md


def test_evaluate_deed_triage_internal_signalless_fallback_telemetry(tmp_path: Path) -> None:
    from unittest.mock import patch

    from pypdf import PdfWriter

    mod = _load_module()
    full_square = (
        "BEGINNING at a pin; "
        "THENCE N 0°00'00\" E, 100.00 feet; "
        "THENCE N 90°00'00\" E, 100.00 feet; "
        "THENCE S 0°00'00\" W, 100.00 feet; "
        "THENCE N 90°00'00\" W, 100.00 feet to the point of beginning."
    )
    stem = "Triage Signalless Fallback (1 - 4)"
    pdf_path = tmp_path / f"{stem}.pdf"
    writer = PdfWriter()
    for _ in range(4):
        writer.add_blank_page(width=612, height=792)
    with pdf_path.open("wb") as handle:
        writer.write(handle)
    gt_path = tmp_path / f"{stem}.ground_truth.json"
    gt_path.write_text(
        json.dumps(
            {
                "expected_legal_description": full_square,
                "expected_calls": [
                    {"course": 1, "bearing_azimuth_deg_from_north": 0.0, "distance_ft": 100.0},
                    {"course": 2, "bearing_azimuth_deg_from_north": 90.0, "distance_ft": 100.0},
                    {"course": 3, "bearing_azimuth_deg_from_north": 180.0, "distance_ft": 100.0},
                    {"course": 4, "bearing_azimuth_deg_from_north": 270.0, "distance_ft": 100.0},
                ],
            }
        ),
        encoding="utf-8",
    )
    png = tmp_path / "p.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n")

    seen = {"pdf": 0, "images": 0, "text": 0}
    signalless = "THIS INDENTURE made this 1st day of May, 2020 between Grantor and Grantee."

    class SignallessClient:
        model = "fake/triage-signalless"

        def generate_text_with_pdf(self, *a: Any, **k: Any) -> str:
            seen["pdf"] += 1
            return full_square

        def generate_text_with_images(self, prompt: str, imgs: Any, **k: Any) -> str:
            seen["images"] += 1
            if seen["images"] == 1:
                return json.dumps({"pages": [3]})
            return signalless

        def generate_text(self, *a: Any, **k: Any) -> str:
            seen["text"] += 1
            return signalless if seen["text"] == 1 else full_square

    with patch(
        "mp_ocr.extract.preprocess_pdf_pages_for_ocr",
        side_effect=lambda _p, _d, *, pages=None, **kw: [png] * len(pages or [1]),
    ):
        rec = mod.evaluate_deed(
            gt_path,
            client_factory=lambda: (SignallessClient(), "fake/triage-signalless"),
            results_dir=tmp_path / "res_signalless",
            cache_dir=None,
            use_cache=False,
            triage_primary_pages=True,
        )

    assert rec["status"] == "ok"
    assert rec["skip_llm_normalize"] is True
    assert rec["norm"]["exact"] is True
    assert rec["triage"]["selected_pages"] == [1, 2, 3, 4]
    assert rec["triage"]["strict_subset"] is False
    assert rec["triage"]["fallback_triggered"] is True
    assert rec["triage"]["fallback_reason"] == "no_legal_measurement_signals"
    assert seen == {"pdf": 1, "images": 2, "text": 2}

    summary = mod.summarize_results(
        [rec], provider="openrouter", model="fake/triage-signalless", wall_s=1.0
    )
    assert summary["triage_subset_deeds"] == 0
    assert summary["triage_fallback_deeds"] == 1
    md = mod.render_markdown_report(summary, [rec])
    assert "| Triage (strict subset / full-PDF fallback) | 0 / 1 |" in md
