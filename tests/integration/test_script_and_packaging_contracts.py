from __future__ import annotations

import importlib.util
import tomllib
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from metesparser.models import ClosureResult, DeedCall, LegalDescription

pytestmark = pytest.mark.integration


def _load_script_module(script_name: str):
    repo_root = Path(__file__).resolve().parents[2]
    script_path = repo_root / "scripts" / script_name
    spec = importlib.util.spec_from_file_location(f"test_{script_name}", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sample_closure_result() -> ClosureResult:
    return ClosureResult(
        misclosure_x_ft=0.0,
        misclosure_y_ft=0.0,
        misclosure_ft=0.0,
        area_sq_ft=100.0,
        area_acres=100.0 / 43560.0,
        perimeter_ft=100.0,
        closure_passed=True,
        angle_check_passed=True,
        curve_consistency_passed=True,
        warnings=[],
    )


def test_extract_sample_deeds_script_points_to_repo_sample_deeds() -> None:
    module = _load_script_module("extract_sample_deeds.py")
    expected = Path(module.__file__).resolve().parent.parent / "sample_deeds"
    assert module.SAMPLE_DEEDS_DIR == expected


def test_generate_ground_truth_notes_uses_runtime_timestamp(tmp_path: Path) -> None:
    module = _load_script_module("generate_ground_truth.py")

    class FakeProcessor:
        def extract_text_from_pdf(self, pdf_path: str) -> str:
            return "RAW"

        def extract_legal_description(self, pdf_path: str) -> str:
            return "THENCE N 45° E 100 feet to a point"

        def normalize_legal_description(self, legal_desc_text: str) -> str:
            return legal_desc_text

    pdf_path = tmp_path / "example.pdf"
    pdf_path.write_bytes(b"%PDF")

    result = module.generate_ground_truth(pdf_path, FakeProcessor())
    notes = result["notes"]

    assert notes.startswith("Ground truth generated at ")
    timestamp = notes.removeprefix("Ground truth generated at ")
    datetime.fromisoformat(timestamp.replace("Z", "+00:00"))


def test_extract_sample_deeds_report_shows_zero_azimuth_and_runtime_timestamp(
    tmp_path: Path,
) -> None:
    module = _load_script_module("extract_sample_deeds.py")
    legal_desc = LegalDescription(
        source_doc="example.pdf",
        calls=[
            DeedCall(
                course=1,
                direction_text="N 0° E",
                bearing_quadrant="N 0° E",
                bearing_azimuth_deg_from_north=0.0,
                distance_ft=100.0,
            )
        ],
    )
    output_file = tmp_path / "report.txt"

    module.create_extraction_report(legal_desc, _sample_closure_result(), output_file)
    report = output_file.read_text()
    report_lines = report.splitlines()

    assert "Source PDF: example.pdf" in report_lines
    assert any(line == "Azimuth:         0.00°" for line in report_lines)
    date_lines = [line for line in report.splitlines() if line.startswith("Date Extracted: ")]
    assert len(date_lines) == 1
    date_line = date_lines[0]
    timestamp = date_line.removeprefix("Date Extracted: ").strip()
    datetime.fromisoformat(timestamp.replace("Z", "+00:00"))


def test_31_pennbrook_script_prints_zero_azimuth(monkeypatch, capsys) -> None:
    module = _load_script_module("test_31_pennbrook_text.py")
    fake_call = DeedCall(
        course=1,
        direction_text="N 0° E",
        bearing_quadrant="N 0° E",
        bearing_azimuth_deg_from_north=0.0,
        distance_ft=10.0,
    )

    monkeypatch.setattr(
        module,
        "TextParser",
        SimpleNamespace(
            normalize_legal_description=lambda text: "normalized",
            extract_pob=lambda text: "POB",
            split_into_calls=lambda text: ["N 0° E 10 feet to a point"],
        ),
    )
    monkeypatch.setattr(
        module,
        "CallExtractor",
        SimpleNamespace(extract_calls=lambda text: [fake_call]),
    )
    monkeypatch.setattr(
        module,
        "ClosureChecker",
        SimpleNamespace(verify_closure=lambda calls: _sample_closure_result()),
    )

    module.main()
    output = capsys.readouterr().out
    output_lines = output.splitlines()
    assert "CALL 1:" in output_lines
    assert any(line == "  Azimuth:    0.00°" for line in output_lines)
    assert any(line.startswith("Closure Status: ") for line in output_lines)


def test_wheel_build_ships_packaged_prompts_once() -> None:
    root = Path(__file__).resolve().parents[2]
    pyproject = tomllib.loads((root / "pyproject.toml").read_text())
    wheel = pyproject.get("tool", {}).get("hatch", {}).get("build", {}).get("targets", {})
    force_include = wheel.get("wheel", {}).get("force-include", {})

    # The prompts live inside the packaged source tree, so the wheel already ships them;
    # force-including them again adds duplicate archive entries and aborts the build.
    assert sorted((root / "src/metesparser/prompts").glob("*.yaml"))
    assert "src/metesparser/prompts" not in force_include


def test_root_package_exports_documented_public_classes() -> None:
    import metesparser

    assert hasattr(metesparser, "PDFProcessor")
    assert hasattr(metesparser, "ClosureChecker")
    assert hasattr(metesparser, "CallExtractor")
    assert hasattr(metesparser, "CSVBuilder")
    assert hasattr(metesparser, "TextParser")
    assert hasattr(metesparser, "LegalDescription")


def test_generated_ground_truth_round_trips_course_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generator = _load_script_module("generate_ground_truth.py")
    registry = _load_script_module("backfill_run_registry.py")
    processor = SimpleNamespace(
        extract_text_from_pdf=lambda path: "RAW",
        extract_legal_description=lambda path: "THENCE N 45° E 100 feet",
        normalize_legal_description=lambda text: text,
    )
    calls = [
        DeedCall(
            course=1, direction_text="N 45° E", distance_ft=100, is_tie_in=True, quality="high"
        ),
        DeedCall(course=2, direction_text="along rivière", distance_ft=50, is_meander=True),
    ]
    monkeypatch.setattr(generator.CallExtractor, "extract_calls", lambda text: calls)
    data = generator.generate_ground_truth(Path("sample.pdf"), processor)
    assert registry._build_calls(data["expected_calls"]) == calls


def test_sample_report_preserves_inapplicable_checks(tmp_path: Path) -> None:
    module = _load_script_module("extract_sample_deeds.py")
    calls = [
        DeedCall(course=1, direction_text="north", bearing_azimuth_deg_from_north=0, distance_ft=10)
    ]
    result = module.ClosureChecker.verify_closure(calls)
    output = tmp_path / "report.txt"
    module.create_extraction_report(LegalDescription(calls=calls), result, output)
    report = output.read_text()
    assert "Curve Consistency:  NOT APPLICABLE" in report
    assert "Angle Check:        BLOCKED" in report


def test_sample_report_uses_verified_tract_order_over_flat_calls(tmp_path: Path) -> None:
    from metesparser.models import Tract, TractType

    module = _load_script_module("extract_sample_deeds.py")
    first = DeedCall(course=1, direction_text="north", distance_ft=10)
    second = DeedCall(course=1, direction_text="west", distance_ft=15)
    deed = LegalDescription(
        calls=[first],
        tracts=[
            Tract(label="A", tract_type=TractType.MAIN, calls=[first]),
            Tract(label="B", tract_type=TractType.ADDITION, calls=[second]),
        ],
    )
    output = tmp_path / "report.txt"
    module.create_extraction_report(deed, _sample_closure_result(), output)
    report = output.read_text()
    assert "EXTRACTED CALLS (2 total)" in report
    assert report.index("north") < report.index("west")


def test_ground_truth_records_the_ocr_used_for_extraction() -> None:
    module = _load_script_module("generate_ground_truth.py")
    reads = []
    prompts = []

    def read_pdf(*args, **kwargs):
        reads.append(f"document read {len(reads)}")
        return reads[-1]

    def extract(prompt):
        prompts.append(prompt)
        return "THENCE N 45° E 100 feet to a point"

    client = SimpleNamespace(generate_text_with_pdf=read_pdf, generate_text=extract)
    processor = module.PDFProcessor(client=client, cache=False)
    data = module.generate_ground_truth(Path("sample.pdf"), processor)
    assert data["raw_ocr_text"] in prompts[0]
    assert len(reads) == 1


@pytest.mark.parametrize("concurrent", [True, False])
def test_ground_truth_publication_never_overwrites_or_leaves_partial_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, concurrent: bool
) -> None:
    module = _load_script_module("generate_ground_truth.py")
    monkeypatch.setattr(module, "__file__", str(tmp_path / "scripts" / "generate_ground_truth.py"))
    monkeypatch.setattr(module, "PDFProcessor", lambda **kwargs: object())
    deeds = tmp_path / "sample_deeds"
    deeds.mkdir()
    (deeds / "sample.pdf").touch()
    output = deeds / "sample.ground_truth.json"

    def generate(*args):
        if concurrent:
            output.write_text('{"reviewed":true}')
            return {"reviewed": False}
        return {"bad": object()}

    monkeypatch.setattr(module, "generate_ground_truth", generate)
    module.main()
    if concurrent:
        assert output.read_text() == '{"reviewed":true}'
    else:
        assert not output.exists()


def test_sample_report_does_not_present_aggregate_placeholder_components(tmp_path: Path) -> None:
    from metesparser.models import Tract, TractType

    module = _load_script_module("extract_sample_deeds.py")
    tracts = [Tract(label=name, tract_type=TractType.MAIN) for name in ("A", "B")]
    results = [
        module.ClosureChecker.verify_closure(
            [
                DeedCall(
                    course=1,
                    direction_text="east",
                    bearing_azimuth_deg_from_north=90,
                    distance_ft=d,
                )
            ]
        )
        for d in (10, 20)
    ]
    aggregate = module.aggregate_tract_closure(list(zip(tracts, results, strict=True)))
    output = tmp_path / "report.txt"
    module.create_extraction_report(LegalDescription(tracts=tracts), aggregate, output)
    report = output.read_text()
    assert "Misclosure (X)" not in report
    assert "Misclosure (Y)" not in report
    assert "Maximum Misclosure:    20.0000 ft" in report


def test_sample_report_keeps_main_misclosure_vector_with_easement(tmp_path: Path) -> None:
    from metesparser.models import Tract, TractType

    module = _load_script_module("extract_sample_deeds.py")
    main = Tract(label="Lot", tract_type=TractType.MAIN, role_basis="heading")
    easement = Tract(label="Access", tract_type=TractType.EASEMENT, role_basis="heading")
    result = _sample_closure_result().model_copy(
        update={
            "misclosure_x_ft": 3.0,
            "misclosure_y_ft": -4.0,
            "misclosure_ft": 5.0,
            "closure_passed": False,
        }
    )
    pairs = [(main, result), (easement, _sample_closure_result())]
    output = tmp_path / "report.txt"
    module.create_extraction_report(
        LegalDescription(tracts=[main, easement]),
        module.aggregate_tract_closure(pairs),
        output,
        tract_results=pairs,
    )
    report = " ".join(output.read_text().split())
    assert "Misclosure (X): 3.0000 ft" in report
    assert "Misclosure (Y): -4.0000 ft" in report
    assert "Total Misclosure: 5.0000 ft" in report
    assert "Maximum Misclosure" not in report


def test_sample_report_preserves_each_tract_check_status(tmp_path: Path, monkeypatch) -> None:
    from metesparser.models import Tract, TractType

    module = _load_script_module("extract_sample_deeds.py")
    (tmp_path / "sample.pdf").touch()
    deed = LegalDescription(
        tracts=[
            Tract(
                label=label,
                tract_type=TractType.MAIN,
                role_basis="heading",
                calls=[
                    DeedCall(
                        course=1,
                        direction_text="north",
                        bearing_azimuth_deg_from_north=0,
                        distance_ft=10,
                    )
                ],
            )
            for label in ("Lot A", "Lot B")
        ]
    )
    monkeypatch.setattr(module, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(module, "SAMPLE_DEEDS_DIR", tmp_path)
    monkeypatch.setattr(module, "SAMPLE_PDFS", [("sample.pdf", "sample")])
    monkeypatch.setattr(
        module, "PDFProcessor", lambda: SimpleNamespace(process_deed_pdf=lambda p: deed)
    )
    monkeypatch.setattr(module.CSVBuilder, "legal_description_to_csv", lambda *args: None)
    module.main()
    report = (tmp_path / "sample_extraction_report.txt").read_text()
    for label in ("Lot A", "Lot B"):
        assert f"[{label}] Curve Consistency:  NOT APPLICABLE" in report
        assert f"[{label}] Angle Check:        BLOCKED" in report
