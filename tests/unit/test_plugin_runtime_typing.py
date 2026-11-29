"""Regression tests for package py.typed marker and run-review runtime guards."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_REVIEW_SCRIPT = REPO_ROOT / "plugins" / "metesparser" / "scripts" / "run-review.py"


def _load_run_review() -> Any:
    """Load plugins/metesparser/scripts/run-review.py as a module."""
    spec = importlib.util.spec_from_file_location("run_review_typing_test", RUN_REVIEW_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_metesparser_py_typed_marker_exists() -> None:
    """src/metesparser must ship a PEP 561 py.typed marker file."""
    assert (REPO_ROOT / "src" / "metesparser" / "py.typed").is_file()


def test_run_review_fails_closed_when_fingerprint_is_none(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """run-review must emit a structured error rather than raising TypeError if fingerprint is None."""
    launcher = _load_run_review()
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (runtime / "uv.lock").write_text("version = 1\n", encoding="utf-8")

    monkeypatch.setattr(launcher, "RUNTIME", runtime)
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: "/fake/uv")
    monkeypatch.setattr(launcher, "validate_runtime", lambda _runtime: (None, None))
    monkeypatch.setattr(
        launcher.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("uv must not run when fingerprint is missing"),
    )

    assert launcher.main(["verify", "calls.csv"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "error"
    assert payload["errors"][0]["code"] == "launcher_error"
    assert "fingerprint" in payload["errors"][0]["message"].lower()
