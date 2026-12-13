"""An unverified extraction cannot leave a successful older extraction beside it."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from mp_ocr import PDFProcessor

from metesparser import cli

SQUARE = (
    "BEGINNING at a point; THENCE N 0° E 100 feet; THENCE N 90° E 100 feet; "
    "THENCE S 0° E 100 feet; THENCE N 90° W 100 feet to the POINT OF BEGINNING."
)


@pytest.mark.parametrize("multiple", [False, True])
def test_repeated_batch_retains_only_current_deed_outputs(monkeypatch, tmp_path, multiple):
    source = f"TRACT 1: {SQUARE}\nTRACT 2: {SQUARE}" if multiple else SQUARE
    client = SimpleNamespace(
        model="fixture",
        generate_text_with_pdf=lambda *a, **kw: source,
        generate_text=lambda *a, **kw: source,
    )
    monkeypatch.setattr(PDFProcessor, "_create_client", lambda *a: client)
    monkeypatch.setattr("metesparser.pdf_processor.PDFProcessor._create_client", lambda *a: client)
    path = tmp_path / "deed.pdf"
    path.write_bytes(b"%PDF-1.4")
    out = tmp_path / "out"
    cli.batch_command([str(path)], str(out), audit=True, no_cache=True)
    assert list(out.glob("deed_verified*.csv"))
    assert (out / "deed_verified.audit.json").is_file()
    neighbor = out / "deed_verified_tract9.csv"
    neighbor.write_text("unrelated")
    source = source.replace("N 0° E 100", "N 0° E 90")
    cli.batch_command([str(path)], str(out), audit=True, no_cache=True)
    assert (out / "deed.csv").is_file()
    assert (out / "deed.audit.json").is_file()
    assert list(out.glob("deed_verified*")) == [neighbor]
    assert neighbor.read_text() == "unrelated"
    source = source.replace("N 0° E 90", "N 0° E 80")
    cli.batch_command([str(path)], str(out), audit=False, no_cache=True)
    assert not (out / "deed.audit.json").exists()
    assert not (out / "deed.audit.html").exists()
    assert (out / "deed.csv").is_file()
    source = SQUARE
    cli.batch_command([str(path)], str(out), audit=False, no_cache=True)
    assert (out / "deed_verified.csv").exists()
    assert not (out / "deed.csv").exists()
    assert not (out / "deed.metadata.txt").exists()
    assert neighbor.read_text() == "unrelated"


@pytest.mark.parametrize(
    "name",
    [
        "deed.pdf",
        "deed.csv",
        "deed.metadata.txt",
        "deed.audit.json",
        "deed_verified.csv",
        "deed_verified_tract10.csv",
        "DEED_verified.verification.txt",
        "deed_verified.audit.json",
        "deed_verified.audit.html",
    ],
)
def test_batch_summary_cannot_replace_an_input_or_output(monkeypatch, tmp_path, name):
    pdf = tmp_path / "deed.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    summary = tmp_path / name
    if summary != pdf:
        summary.write_text("preserve")
    original = summary.read_bytes()
    extract = Mock(side_effect=RuntimeError("unexpected extraction"))
    monkeypatch.setattr(cli, "_extract_and_publish", extract)
    with pytest.raises(SystemExit) as exc:
        cli.batch_command([str(pdf)], str(tmp_path), audit=True, summary_json=str(summary))
    assert exc.value.code == 1
    assert summary.read_bytes() == original
    extract.assert_not_called()


def test_batch_summary_refuses_an_alias_of_any_input_before_extraction(monkeypatch, tmp_path):
    first = tmp_path / "first.pdf"
    first.write_bytes(b"%PDF-1.4 first")
    pdf = tmp_path / "deed.pdf"
    original = b"%PDF-1.4 second"
    pdf.write_bytes(original)
    alias = tmp_path / "DEED.PDF"
    if not alias.exists():
        # Exercise the same file identity check on case-sensitive filesystems.
        alias.hardlink_to(pdf)
    assert alias.samefile(pdf)
    extract = Mock(side_effect=RuntimeError("unexpected extraction"))
    monkeypatch.setattr(cli, "_extract_and_publish", extract)

    with pytest.raises(SystemExit) as exc:
        cli.batch_command([str(first), str(pdf)], str(tmp_path / "out"), summary_json=str(alias))

    assert exc.value.code == 1
    assert pdf.read_bytes() == alias.read_bytes() == original
    extract.assert_not_called()


def test_batch_summary_refuses_the_mixed_case_raw_audit_path(monkeypatch, tmp_path):
    pdf = tmp_path / "deed_VERIFIED.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    out = tmp_path / "out"
    summary = out / "deed_VERIFIED.audit.json"
    extract = Mock(side_effect=RuntimeError("unexpected extraction"))
    monkeypatch.setattr(cli, "_extract_and_publish", extract)

    with pytest.raises(SystemExit) as exc:
        cli.batch_command([str(pdf)], str(out), audit=True, summary_json=str(summary))

    assert exc.value.code == 1
    assert not summary.exists()
    assert not list(out.iterdir())
    extract.assert_not_called()


def test_batch_summary_checks_the_actual_output_directory(monkeypatch, tmp_path):
    pdf = tmp_path / "deed.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    out = tmp_path / "reports"
    summary = tmp_path / "REPORTS" / "deed_verified.csv"
    extract = Mock(side_effect=RuntimeError("fixture extraction failure"))
    monkeypatch.setattr(cli, "_extract_and_publish", extract)

    with pytest.raises(SystemExit) as exc:
        cli.batch_command([str(pdf)], str(out), summary_json=str(summary))

    assert exc.value.code == 1
    if out.samefile(summary.parent):
        extract.assert_not_called()
        assert not summary.exists()
    else:
        # The two directories really are independent on case-sensitive filesystems.
        extract.assert_called_once()
        assert summary.is_file()


def test_unverified_audit_log_names_published_files(monkeypatch, tmp_path):
    source = SQUARE.replace("N 0° E 100", "N 0° E 90")
    client = SimpleNamespace(
        model="fixture",
        generate_text_with_pdf=lambda *a, **kw: source,
        generate_text=lambda *a, **kw: source,
    )
    monkeypatch.setattr(PDFProcessor, "_create_client", lambda *a: client)
    monkeypatch.setattr("metesparser.pdf_processor.PDFProcessor._create_client", lambda *a: client)
    pdf = tmp_path / "deed.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    logs = Mock()
    monkeypatch.setattr(cli, "logger", logs)
    out = tmp_path / "out"
    summary = out / "deed.results.json"
    cli.batch_command([str(pdf)], str(out), audit=True, no_cache=True, summary_json=str(summary))
    assert summary.is_file()
    audit_paths = {
        Path(call.kwargs["path"])
        for call in logs.bind.return_value.info.call_args_list
        if call.args[0] in {"Audit trail written", "Audit HTML report written"}
    }
    assert audit_paths == {out / "deed.audit.json", out / "deed.audit.html"}
    assert all(path.is_file() for path in audit_paths)
