"""Exercise PDF caching through extraction and the public CLI, without network calls."""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

from metesparser import cli
from metesparser.llm_cache import CachedLLMClient
from metesparser.pdf_processor import PDFProcessor


class RecordingClient:
    """Make a fresh response distinguishable from a replay at either stage."""

    def __init__(self, *, stable_pdf_response: bool = False) -> None:
        self.stable_pdf_response = stable_pdf_response
        self.pdf_requests: list[bytes] = []
        self.text_requests: list[str] = []

    def generate_text_with_pdf(
        self, prompt: str, pdf_path: str, *, response_mime_type: str | None = None
    ) -> str:
        self.pdf_requests.append(Path(pdf_path).read_bytes())
        if self.stable_pdf_response:
            return "Stable deed OCR text"
        return f"Document version {len(self.pdf_requests)}"

    def generate_text(self, prompt: str, *, response_mime_type: str | None = None) -> str:
        self.text_requests.append(prompt)
        side = 100 * len(self.text_requests)
        return (
            f"BEGINNING at a pin; THENCE N 0° E {side} feet; THENCE N 90° E {side} feet; "
            f"THENCE S 0° E {side} feet; THENCE N 90° W {side} feet to the point of beginning."
        )


@pytest.fixture
def deed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("METESPARSER_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("METESPARSER_LLM_CACHE", raising=False)
    pdf = tmp_path / "deed.pdf"
    pdf.write_bytes(b"%PDF-1.4\nfirst")
    return pdf


def test_cache_replays_identical_pdf_bytes_and_invalidates_replaced_file(deed: Path) -> None:
    client = RecordingClient()
    assert PDFProcessor(client=client).extract_text_from_pdf(str(deed)) == "Document version 1"
    copy = deed.with_name("copy.pdf")
    copy.write_bytes(deed.read_bytes())
    fresh = PDFProcessor(client=client)
    assert fresh.extract_text_from_pdf(str(copy)) == "Document version 1"
    deed.write_bytes(b"%PDF-1.4\nrevision")
    assert fresh.extract_text_from_pdf(str(deed)) == "Document version 2"
    assert client.pdf_requests == [copy.read_bytes(), deed.read_bytes()]


@pytest.mark.parametrize("via_env", [True, False], ids=["env", "constructor"])
def test_disabled_cache_bypasses_reads_and_writes(
    deed: Path, monkeypatch: pytest.MonkeyPatch, via_env: bool
) -> None:
    client = RecordingClient()
    enabled = PDFProcessor(client=client)
    assert enabled.extract_text_from_pdf(str(deed)) == "Document version 1"
    if via_env:
        monkeypatch.setenv("METESPARSER_LLM_CACHE", "false")
    disabled = PDFProcessor(client=client, cache=None if via_env else False)
    assert disabled.extract_text_from_pdf(str(deed)) == "Document version 2"
    assert disabled.extract_text_from_pdf(str(deed)) == "Document version 3"
    assert enabled.extract_text_from_pdf(str(deed)) == "Document version 1"
    assert client.pdf_requests == [deed.read_bytes()] * 3


def test_explicit_cache_is_independent_of_environment_and_wrapped_client(deed: Path) -> None:
    client = RecordingClient()
    env_dir = deed.parent / "cache"
    custom_dir = deed.parent / "custom"
    assert PDFProcessor(client=client).extract_text_from_pdf(str(deed)) == "Document version 1"
    # The injected wrapper already contains a hit. A nested cache would replay it.
    wrapped = CachedLLMClient(client, cache_dir=env_dir)
    custom = PDFProcessor(client=wrapped, cache_dir=custom_dir)
    assert custom.extract_text_from_pdf(str(deed)) == "Document version 2"
    for directory, version in [(env_dir, 1), (custom_dir, 2)]:
        reader = PDFProcessor(client=client, cache_dir=directory)
        assert reader.extract_text_from_pdf(str(deed)) == f"Document version {version}"
    assert client.pdf_requests == [deed.read_bytes()] * 2


@pytest.mark.parametrize("command", ["extract", "batch"])
def test_cli_no_cache_refreshes_both_stages_without_replacing_saved_result(
    deed: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    # Keep OCR stable so an incorrect stage-two cache sees the same prompt on
    # bypass and can be detected by its stale result.
    client = RecordingClient(stable_pdf_response=True)
    monkeypatch.setattr(PDFProcessor, "_create_client", lambda self, provider: client)
    monkeypatch.setattr(cli, "configure_logging", lambda **kwargs: None)
    monkeypatch.setattr(cli, "RUNS_DIR", deed.parent / "runs")
    monkeypatch.setattr("dotenv.load_dotenv", lambda: False)

    def run(name: str, *flags: str) -> list[float]:
        directory = deed.parent / name
        directory.mkdir()
        output = directory / "deed.csv" if command == "extract" else directory
        monkeypatch.setattr(
            sys, "argv", ["metesparser", command, str(deed), "-o", str(output), *flags]
        )
        cli.main()
        with (directory / "deed_verified.csv").open(encoding="utf-8") as stream:
            return [float(row["distance_ft"]) for row in csv.DictReader(stream)]

    assert run("first") == [100] * 4
    assert run("cached") == [100] * 4

    cache_dir = deed.parent / "cache"

    def cache_snapshot() -> dict[Path, bytes]:
        return {
            path.relative_to(cache_dir): path.read_bytes()
            for path in cache_dir.rglob("*")
            if path.is_file()
        }

    saved_cache = cache_snapshot()
    assert saved_cache
    assert run("bypass", "--no-cache") == [200] * 4
    assert cache_snapshot() == saved_cache
    # A different OCR response also has to reach the text stage on bypass.
    client.stable_pdf_response = False
    assert run("changed", "--no-cache") == [300] * 4
    assert cache_snapshot() == saved_cache
    assert run("replay") == [100] * 4
    assert client.pdf_requests == [deed.read_bytes()] * 3
    first, second, changed = client.text_requests
    assert first == second
    assert "Stable deed OCR text" in first
    assert "Document version 3" in changed
