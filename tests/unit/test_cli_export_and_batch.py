from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from mp_models import DESCRIPTION_ROLES_NOTE, EASEMENT_TRACT_NOTE
from mp_models.plot_request import PlotRequest
from mp_verify.plot import prepare_plot

from metesparser import cli
from metesparser.csv_builder import CSVBuilder
from metesparser.models import DeedCall, LegalDescription

pytestmark = pytest.mark.usefixtures("isolate_logging_state")


def _closed_square_calls() -> list[DeedCall]:
    return [
        DeedCall(
            course=1,
            direction_text="N 0°00'00\" E",
            bearing_quadrant="N 0°00'00\" E",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=2,
            direction_text="S 90°00'00\" E",
            bearing_quadrant="S 90°00'00\" E",
            bearing_azimuth_deg_from_north=90.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=3,
            direction_text="S 0°00'00\" W",
            bearing_quadrant="S 0°00'00\" W",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=4,
            direction_text="N 90°00'00\" W",
            bearing_quadrant="N 90°00'00\" W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=100.0,
        ),
    ]


def _broken_square_calls() -> list[DeedCall]:
    calls = _closed_square_calls()
    calls[-1] = calls[-1].model_copy(update={"distance_ft": 95.0})
    return calls


def _curve_parcel_calls() -> list[DeedCall]:
    # Quarter-circle right of radius 100 ft from N 0 E -> center (100, 0), arc from (0,0) to (100,100)
    # Then S 0 W 100 ft to (100, 0), then N 90 W 100 ft to (0, 0).
    import math

    arc_len = 0.5 * math.pi * 100.0
    chord_len = math.hypot(100.0, 100.0)
    return [
        DeedCall(
            course=1,
            direction_text="N 0°00'00\" E tangent curve right",
            bearing_quadrant="N 0°00'00\" E",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=100.0,
            delta_deg=90.0,
            arc_length_ft=arc_len,
            chord_bearing="N 45°00'00\" E",
            chord_length_ft=chord_len,
            curve_type="simple",
        ),
        DeedCall(
            course=2,
            direction_text="S 0°00'00\" W",
            bearing_quadrant="S 0°00'00\" W",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=3,
            direction_text="N 90°00'00\" W",
            bearing_quadrant="N 90°00'00\" W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=100.0,
        ),
    ]


def _write_calls_csv(path: Path, calls: list[DeedCall]) -> Path:
    CSVBuilder.calls_to_csv(calls, str(path))
    return path


class TestExportCommand:
    def test_export_geojson_verified_square_uses_local_feet_and_unreviewed_status(
        self, tmp_path: Path
    ) -> None:
        csv_path = _write_calls_csv(tmp_path / "square.csv", _closed_square_calls())

        cli.export_command(str(csv_path), format="GeoJSON")

        out_path = tmp_path / "square.geojson"
        assert out_path.exists()
        data = json.loads(out_path.read_text(encoding="utf-8"))
        assert data["type"] == "FeatureCollection"
        assert data["crs"] is None

        meta = data["metadata"]
        assert meta["coordinate_frame"] == "local_feet"
        assert meta["geographic_crs_established"] is False
        assert meta["geometry_verified"] is True
        assert meta["source_review_status"] == "unreviewed"
        assert meta["misclosure_ft"] == pytest.approx(0.0, abs=1e-6)
        assert meta["area_sq_ft"] == pytest.approx(10000.0, rel=1e-6)
        assert meta["perimeter_ft"] == pytest.approx(400.0, rel=1e-6)
        assert meta["warnings"] == []

        assert data["properties"]["coordinate_frame"] == "local_feet"
        assert data["properties"]["geographic_crs_established"] is False
        assert data["properties"]["geometry_verified"] is True
        assert data["properties"]["source_review_status"] == "unreviewed"

        pob_features = [
            f
            for f in data["features"]
            if f["properties"].get("feature_kind") == "point_of_beginning"
        ]
        assert len(pob_features) == 1
        assert pob_features[0]["geometry"] == {"type": "Point", "coordinates": [0.0, 0.0]}

        boundary_features = [
            f for f in data["features"] if f["properties"].get("feature_kind") == "boundary"
        ]
        assert len(boundary_features) == 1
        boundary_geom = boundary_features[0]["geometry"]
        assert boundary_geom["type"] == "Polygon"
        ring = boundary_geom["coordinates"][0]
        assert ring[0] == [0.0, 0.0]
        assert ring[-1] == [0.0, 0.0]
        assert len(ring) == 5
        assert ring[1] == pytest.approx([0.0, 100.0], abs=1e-6)
        assert ring[2] == pytest.approx([100.0, 100.0], abs=1e-6)
        assert ring[3] == pytest.approx([100.0, 0.0], abs=1e-6)

        course_features = [
            f for f in data["features"] if f["properties"].get("feature_kind") == "course"
        ]
        assert len(course_features) == 4
        assert all(f["geometry"]["type"] == "LineString" for f in course_features)

    def test_export_geojson_unverified_and_incomplete_never_promotes_verification(
        self, tmp_path: Path
    ) -> None:
        broken_csv = _write_calls_csv(tmp_path / "broken.csv", _broken_square_calls())
        out_path = tmp_path / "custom.geojson"

        cli.export_command(str(broken_csv), format="geojson", output=str(out_path))

        data = json.loads(out_path.read_text(encoding="utf-8"))
        assert data["metadata"]["geometry_verified"] is False
        assert data["metadata"]["closure_passed"] is False
        assert data["metadata"]["source_review_status"] == "unreviewed"
        assert data["metadata"]["geographic_crs_established"] is False
        assert data["metadata"]["misclosure_ft"] == pytest.approx(5.0, abs=1e-4)

        boundary = [
            f for f in data["features"] if f["properties"].get("feature_kind") == "boundary"
        ]
        assert len(boundary) == 1
        assert boundary[0]["geometry"]["type"] == "LineString"

        # Incomplete cardinal-only call also stays unverified
        incomplete_calls = [
            DeedCall(
                course=1,
                direction_text="Northeasterly",
                bearing_azimuth_deg_from_north=None,
                distance_ft=100.0,
                is_indefinite=True,
                notes="incomplete bearing - cardinal only",
            )
        ]
        inc_csv = _write_calls_csv(tmp_path / "incomplete.csv", incomplete_calls)
        cli.export_command(str(inc_csv), format="geojson")
        inc_data = json.loads((tmp_path / "incomplete.geojson").read_text(encoding="utf-8"))
        assert inc_data["metadata"]["geometry_verified"] is False
        assert inc_data["metadata"]["plot_completeness"] == "unresolved"

    @pytest.mark.parametrize("blocking_note", [DESCRIPTION_ROLES_NOTE, EASEMENT_TRACT_NOTE])
    def test_export_geojson_fails_closed_on_role_review_or_non_boundary_notes(
        self, tmp_path: Path, blocking_note: str
    ) -> None:
        calls = _closed_square_calls()
        calls[0] = calls[0].model_copy(update={"notes": blocking_note})
        csv_path = _write_calls_csv(tmp_path / "blocked.csv", calls)

        cli.export_command(str(csv_path), format="geojson")
        data = json.loads((tmp_path / "blocked.geojson").read_text(encoding="utf-8"))
        assert data["metadata"]["geometry_verified"] is False
        assert data["metadata"]["source_review_status"] == "unreviewed"

    def test_export_geojson_samples_circular_curve_geometry(self, tmp_path: Path) -> None:
        csv_path = _write_calls_csv(tmp_path / "curve.csv", _curve_parcel_calls())

        cli.export_command(str(csv_path), format="geojson")

        data = json.loads((tmp_path / "curve.geojson").read_text(encoding="utf-8"))
        course_features = [
            f for f in data["features"] if f["properties"].get("feature_kind") == "course"
        ]
        assert len(course_features) == 3
        arc_feature = course_features[0]
        assert arc_feature["properties"]["kind"] == "arc"
        coords = arc_feature["geometry"]["coordinates"]
        # Arc must be sampled into multiple points along the circular curve, not just a chord
        assert len(coords) > 8
        assert coords[0] == pytest.approx([0.0, 0.0], abs=1e-6)
        assert coords[-1] == pytest.approx([100.0, 100.0], abs=1e-6)
        # Midpoint of quarter circle centered at (100, 0) with radius 100 lies at (100 - 100/sqrt(2), 100/sqrt(2))
        mid = coords[len(coords) // 2]
        assert mid[0] < 50.0
        assert mid[1] > 50.0

    def test_export_geojson_uses_stated_area_for_verification(self, tmp_path: Path) -> None:
        csv_path = _write_calls_csv(tmp_path / "square_area.csv", _closed_square_calls())

        # Stated area differs wildly from 10,000 sq ft -> fails area check
        cli.export_command(str(csv_path), format="geojson", stated_area=50000.0)
        data = json.loads((tmp_path / "square_area.geojson").read_text(encoding="utf-8"))
        assert data["metadata"]["geometry_verified"] is False

    @pytest.mark.parametrize("fmt", ["review-handoff", "handoff", "Review-Handoff"])
    def test_export_review_handoff_validates_with_plot_request_and_prepare_plot(
        self, tmp_path: Path, fmt: str
    ) -> None:
        csv_path = _write_calls_csv(tmp_path / "parcel.csv", _closed_square_calls())

        cli.export_command(str(csv_path), format=fmt)

        handoff_path = tmp_path / "parcel.review-handoff.json"
        assert handoff_path.exists()
        payload = json.loads(handoff_path.read_text(encoding="utf-8"))
        assert payload["schema_version"] == "1.0"
        assert payload["source_csv"] == str(csv_path)
        assert payload["source_review_status"] == "unreviewed"
        assert payload["geometry_verified"] is True
        assert payload["coordinate_frame"] == "local_feet"
        assert payload["geographic_crs_established"] is False
        assert payload["closure_summary"]["misclosure_ft"] == pytest.approx(0.0, abs=1e-6)

        validated = PlotRequest.model_validate(payload["plot_request"])
        prepared = prepare_plot(validated)
        assert prepared.geometry.completeness == "complete"
        assert len(prepared.geometry.primitives) == 4

    def test_export_command_rejects_missing_empty_invalid_area_and_unsupported_format(
        self, tmp_path: Path
    ) -> None:
        with pytest.raises(SystemExit) as exc:
            cli.export_command(str(tmp_path / "missing.csv"))
        assert exc.value.code == 1

        csv_path = _write_calls_csv(tmp_path / "ok.csv", _closed_square_calls())
        for bad_fmt in ("kml", "shapefile", ""):
            with pytest.raises(SystemExit) as exc:
                cli.export_command(str(csv_path), format=bad_fmt)
            assert exc.value.code == 1

        for bad_area in (-10.0, 0.0, float("nan"), float("inf"), True):
            with pytest.raises(SystemExit) as exc:
                cli.export_command(str(csv_path), stated_area=bad_area)  # type: ignore[arg-type]
            assert exc.value.code == 1

        empty_csv = tmp_path / "empty.csv"
        empty_csv.write_text(",".join(CSVBuilder.FIELDNAMES) + "\n", encoding="utf-8")
        with pytest.raises(SystemExit) as exc:
            cli.export_command(str(empty_csv))
        assert exc.value.code == 1


class TestBatchCommand:
    @staticmethod
    def _mock_pipeline(
        monkeypatch: pytest.MonkeyPatch,
        outcomes: dict[str, LegalDescription | Exception],
    ) -> None:
        class _FakeProcessor:
            def __init__(self, provider: str | None = None, cache: bool = True, **_kw: object):
                self.provider = provider
                self.cache = cache
                self.model_name = "gpt-test"

            def process_deed_pdf(self, pdf_path: str) -> LegalDescription:
                name = Path(pdf_path).name
                outcome = outcomes[name]
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

        monkeypatch.setattr("metesparser.pdf_processor.PDFProcessor", _FakeProcessor)

    def test_batch_processes_verified_and_unverified_and_error_with_continue_on_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        in_dir = tmp_path / "pdfs"
        in_dir.mkdir()
        (in_dir / "good.pdf").write_bytes(b"%PDF-1.4\n")
        (in_dir / "bad_geom.pdf").write_bytes(b"%PDF-1.4\n")
        (in_dir / "crash.pdf").write_bytes(b"%PDF-1.4\n")

        self._mock_pipeline(
            monkeypatch,
            {
                "good.pdf": LegalDescription(calls=_closed_square_calls(), source_doc="good.pdf"),
                "bad_geom.pdf": LegalDescription(
                    calls=_broken_square_calls(), source_doc="bad_geom.pdf"
                ),
                "crash.pdf": RuntimeError("OCR provider timeout"),
            },
        )

        out_dir = tmp_path / "out"
        with pytest.raises(SystemExit) as exc:
            cli.batch_command(
                [str(in_dir)],
                str(out_dir),
                llm_provider="openai",
                no_cache=True,
                continue_on_error=True,
            )
        assert exc.value.code == 1

        # Verified file gets _verified.csv via canonical gate; unverified gets plain .csv
        assert (out_dir / "good_verified.csv").exists()
        assert (out_dir / "bad_geom.csv").exists()
        assert not (out_dir / "bad_geom_verified.csv").exists()

        summary_file = out_dir / "batch-summary.json"
        assert summary_file.exists()
        summary = json.loads(summary_file.read_text(encoding="utf-8"))
        assert summary["counts"] == {"verified": 1, "unverified": 1, "error": 1}
        assert summary["total_discovered"] == 3
        assert summary["total_processed"] == 3
        assert summary["stopped_early"] is False
        assert summary["source_review_status"] == "unreviewed"

        by_name = {Path(item["input_pdf"]).name: item for item in summary["items"]}
        assert by_name["good.pdf"]["status"] == "verified"
        assert by_name["good.pdf"]["call_count"] == 4
        assert by_name["good.pdf"]["misclosure_ft"] == pytest.approx(0.0, abs=1e-6)
        assert by_name["good.pdf"]["output_csv"].endswith("good_verified.csv")

        assert by_name["bad_geom.pdf"]["status"] == "unverified"
        assert by_name["bad_geom.pdf"]["misclosure_ft"] == pytest.approx(5.0, abs=1e-4)
        assert by_name["bad_geom.pdf"]["output_csv"].endswith("bad_geom.csv")

        assert by_name["crash.pdf"]["status"] == "error"
        assert "RuntimeError" in by_name["crash.pdf"]["error"]
        assert by_name["crash.pdf"]["output_csv"] is None

    def test_batch_fail_fast_stops_on_first_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        p1 = tmp_path / "01_crash.pdf"
        p2 = tmp_path / "02_good.pdf"
        p1.write_bytes(b"%PDF-1.4\n")
        p2.write_bytes(b"%PDF-1.4\n")

        self._mock_pipeline(
            monkeypatch,
            {
                "01_crash.pdf": RuntimeError("boom"),
                "02_good.pdf": LegalDescription(calls=_closed_square_calls(), source_doc="02.pdf"),
            },
        )

        out_dir = tmp_path / "out"
        custom_summary = tmp_path / "custom-summary.json"
        with pytest.raises(SystemExit) as exc:
            cli.batch_command(
                [str(p1), str(p2)],
                str(out_dir),
                continue_on_error=False,
                summary_json=str(custom_summary),
            )
        assert exc.value.code == 1
        assert not (out_dir / "02_good_verified.csv").exists()

        summary = json.loads(custom_summary.read_text(encoding="utf-8"))
        assert summary["stopped_early"] is True
        assert summary["total_discovered"] == 2
        assert summary["total_processed"] == 1
        assert summary["counts"] == {"verified": 0, "unverified": 0, "error": 1}

    def test_batch_deduplicates_colliding_basenames_and_exits_zero_without_errors(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        dir_a = tmp_path / "lot_a"
        dir_b = tmp_path / "lot_b"
        nested_a = tmp_path / "x" / "sub"
        nested_b = tmp_path / "y" / "sub"
        for d in (dir_a, dir_b, nested_a, nested_b):
            d.mkdir(parents=True)

        p_a = dir_a / "deed.pdf"
        p_b = dir_b / "deed.pdf"
        p_na = nested_a / "deed.pdf"
        p_nb = nested_b / "deed.pdf"
        p_unique = tmp_path / "unique.pdf"
        for p in (p_a, p_b, p_na, p_nb, p_unique):
            p.write_bytes(b"%PDF-1.4\n")

        calls_seen: list[str] = []

        class _FakeProcessor:
            def __init__(self, **_kw: object):
                self.model_name = "gpt-test"

            def process_deed_pdf(self, pdf_path: str) -> LegalDescription:
                calls_seen.append(pdf_path)
                if Path(pdf_path).name == "unique.pdf":
                    return LegalDescription(calls=_broken_square_calls(), source_doc="unique.pdf")
                return LegalDescription(
                    calls=_closed_square_calls(), source_doc=Path(pdf_path).name
                )

        monkeypatch.setattr("metesparser.pdf_processor.PDFProcessor", _FakeProcessor)

        out_dir = tmp_path / "batch_out"
        cli.batch_command([str(tmp_path)], str(out_dir))

        assert len(calls_seen) == 5
        summary = json.loads((out_dir / "batch-summary.json").read_text(encoding="utf-8"))
        assert summary["counts"] == {"verified": 4, "unverified": 1, "error": 0}
        output_csvs = [item["output_csv"] for item in summary["items"]]
        assert len(set(output_csvs)) == 5
        assert (out_dir / "lot_a_deed_verified.csv").exists()
        assert (out_dir / "lot_b_deed_verified.csv").exists()
        assert (out_dir / "unique.csv").exists()

    def test_batch_rejects_empty_missing_and_invalid_escalation_args(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        empty_dir = tmp_path / "empty"
        empty_dir.mkdir()
        with pytest.raises(SystemExit) as exc:
            cli.batch_command([str(empty_dir)], str(tmp_path / "out"))
        assert exc.value.code == 1

        with pytest.raises(SystemExit) as exc:
            cli.batch_command([str(tmp_path / "nonexistent.pdf")], str(tmp_path / "out"))
        assert exc.value.code == 1

        pdf = tmp_path / "sample.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        with pytest.raises(SystemExit) as exc:
            cli.batch_command(
                [str(pdf)],
                str(tmp_path / "out"),
                escalate_policy="closure_failed",
                escalate_provider="gemini",
            )
        assert exc.value.code == 1

        with pytest.raises(SystemExit) as exc:
            cli.batch_command([str(pdf)], str(tmp_path / "out"), escalate_policy="always")  # type: ignore[arg-type]
        assert exc.value.code == 1

    def test_batch_audit_writes_sidecars(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from metesparser.llm_clients import BaseLLMClient

        class _FakeClient(BaseLLMClient):
            def __init__(self, api_key: str | None = None, **_kw: object) -> None:
                self.model = "gpt-test"

            def generate_text_with_pdf(
                self, prompt: str, pdf_path: str, *, response_mime_type: str | None = None
            ) -> str:
                return (
                    "BEGINNING at a point; "
                    "THENCE N 0°00'00\" E 100.00 feet to a point; "
                    "THENCE S 90°00'00\" E 100.00 feet to a point; "
                    "THENCE S 0°00'00\" W 100.00 feet to a point; "
                    "THENCE N 90°00'00\" W 100.00 feet to the point of beginning."
                )

            def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
                return self.generate_text_with_pdf(prompt, "")

        monkeypatch.setattr("metesparser.pdf_processor.OpenAIClient", _FakeClient)
        pdf = tmp_path / "audited.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        out_dir = tmp_path / "out"

        cli.batch_command(
            [str(pdf)], str(out_dir), llm_provider="openai", no_cache=True, audit=True
        )
        assert (out_dir / "audited_verified.csv").exists()
        assert (out_dir / "audited_verified.audit.json").exists()
        assert (out_dir / "audited_verified.audit.html").exists()


class TestMainDispatchExportAndBatch:
    def test_main_dispatches_export(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        csv = tmp_path / "calls.csv"
        csv.write_text("course,direction_text,distance_ft\n", encoding="utf-8")
        out = tmp_path / "out.json"
        called: list[tuple[tuple[object, ...], dict[str, object]]] = []
        monkeypatch.setattr(
            "metesparser.cli.export_command",
            lambda *args, **kwargs: called.append((args, kwargs)),
        )
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "metesparser",
                "export",
                str(csv),
                "--format",
                "review-handoff",
                "-o",
                str(out),
                "-a",
                "10000",
            ],
        )
        cli.main()
        assert called == [
            ((str(csv),), {"format": "review-handoff", "output": str(out), "stated_area": 10000.0})
        ]

    def test_main_export_rejects_invalid_area(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        csv = tmp_path / "calls.csv"
        csv.write_text("course,direction_text,distance_ft\n", encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["metesparser", "export", str(csv), "-a", "-5"])
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2
        assert "--area must be a finite positive number" in capsys.readouterr().err

    def test_main_dispatches_batch(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        pdf = tmp_path / "a.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        out_dir = tmp_path / "out"
        summary = tmp_path / "sum.json"
        called: list[tuple[tuple[object, ...], dict[str, object]]] = []
        monkeypatch.setattr(
            "metesparser.cli.batch_command",
            lambda *args, **kwargs: called.append((args, kwargs)),
        )
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "metesparser",
                "batch",
                str(pdf),
                "-o",
                str(out_dir),
                "--llm-provider",
                "gemini",
                "--no-cache",
                "--audit",
                "--escalate-policy",
                "closure_failed",
                "--escalate-provider",
                "openai",
                "--escalate-dpi",
                "300",
                "--fail-fast",
                "--summary-json",
                str(summary),
            ],
        )
        cli.main()
        assert called == [
            (
                ([str(pdf)], str(out_dir)),
                {
                    "llm_provider": "gemini",
                    "no_cache": True,
                    "audit": True,
                    "escalate_policy": "closure_failed",
                    "escalate_provider": "openai",
                    "escalate_dpi": 300,
                    "continue_on_error": False,
                    "summary_json": str(summary),
                },
            )
        ]

    def test_main_batch_rejects_invalid_escalation_flags(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        pdf = tmp_path / "a.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "metesparser",
                "batch",
                str(pdf),
                "-o",
                str(tmp_path / "out"),
                "--escalate-dpi",
                "400",
            ],
        )
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2
        assert "require --escalate-policy" in capsys.readouterr().err

    def test_main_extract_and_batch_forward_skip_norm_and_triage_flags(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        pdf = tmp_path / "deed.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        out_csv = tmp_path / "out.csv"
        out_dir = tmp_path / "batch_out"

        seen_processor_kwargs: list[dict[str, object]] = []

        class _FakeProcessor:
            def __init__(
                self,
                provider: str | None = None,
                cache: bool = True,
                skip_llm_normalize: bool = False,
                triage_primary_pages: bool = False,
                **_kw: object,
            ) -> None:
                seen_processor_kwargs.append(
                    {
                        "provider": provider,
                        "cache": cache,
                        "skip_llm_normalize": skip_llm_normalize,
                        "triage_primary_pages": triage_primary_pages,
                    }
                )
                self.model_name = "gpt-test"

            def process_deed_pdf(self, pdf_path: str) -> LegalDescription:
                return LegalDescription(
                    calls=_closed_square_calls(), source_doc=Path(pdf_path).name
                )

        monkeypatch.setattr("metesparser.pdf_processor.PDFProcessor", _FakeProcessor)

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "metesparser",
                "extract",
                str(pdf),
                "-o",
                str(out_csv),
                "--skip-llm-normalize",
                "--triage-primary-pages",
            ],
        )
        cli.main()
        assert len(seen_processor_kwargs) == 1
        assert seen_processor_kwargs[0]["skip_llm_normalize"] is True
        assert seen_processor_kwargs[0]["triage_primary_pages"] is True

        monkeypatch.setattr(
            sys,
            "argv",
            [
                "metesparser",
                "batch",
                str(pdf),
                "-o",
                str(out_dir),
                "--skip-llm-normalize",
                "--triage-primary-pages",
            ],
        )
        cli.main()
        assert len(seen_processor_kwargs) == 2
        assert seen_processor_kwargs[1]["skip_llm_normalize"] is True
        assert seen_processor_kwargs[1]["triage_primary_pages"] is True
