"""Unit tests for preflight browser gate scripts and review packet CLI script."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import runpy
import shutil
import sys
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_script(name: str) -> ModuleType:
    path = SCRIPTS_DIR / name
    spec = importlib.util.spec_from_file_location(f"unit_{name.removesuffix('.py')}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_fake_playwright(
    monkeypatch: pytest.MonkeyPatch,
    *,
    launch_error: Exception | None = None,
    webgl2_usable: bool = True,
    close_error: Exception | None = None,
) -> dict[str, Any]:
    state: dict[str, Any] = {
        "launched": 0,
        "closed": 0,
        "evaluated": [],
        "entered": 0,
        "exited": 0,
    }

    class FakePage:
        def evaluate(self, script: str) -> bool:
            state["evaluated"].append(script)
            return webgl2_usable

    class FakeBrowser:
        def new_page(self) -> FakePage:
            return FakePage()

        def close(self) -> None:
            state["closed"] += 1
            if close_error is not None:
                raise close_error

    class FakeChromium:
        def launch(self) -> FakeBrowser:
            state["launched"] += 1
            if launch_error is not None:
                raise launch_error
            return FakeBrowser()

    class FakePlaywright:
        def __init__(self) -> None:
            self.chromium = FakeChromium()

    @contextmanager
    def fake_sync_playwright():
        state["entered"] += 1
        try:
            yield FakePlaywright()
        finally:
            state["exited"] += 1

    playwright_pkg = ModuleType("playwright")
    sync_api_mod = ModuleType("playwright.sync_api")
    sync_api_mod.sync_playwright = fake_sync_playwright  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", playwright_pkg)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api_mod)
    return state


def _valid_ground_truth() -> dict[str, Any]:
    return {
        "deed_info": {
            "address": "100 Elm Street",
            "city": "Haddonfield",
            "state": "NJ",
            "book": "12345",
            "page": "00010",
        },
        "raw_ocr_text": "BEGINNING at a stake; thence N 0 E 100 ft...",
        "expected_legal_description": "BEGINNING at a stake; thence N 0 E 100 ft.",
        "expected_pob": "a stake in the line of Elm Street",
        "expected_calls": [
            {
                "course": 1,
                "direction_text": "N 0°00' E",
                "bearing_quadrant": "N 0°00' E",
                "bearing_azimuth_deg_from_north": 0.0,
                "distance_ft": 100.0,
            },
            {
                "course": 2,
                "direction_text": "N 90°00' E",
                "bearing_quadrant": "N 90°00' E",
                "bearing_azimuth_deg_from_north": 90.0,
                "distance_ft": 100.0,
            },
            {
                "course": 3,
                "direction_text": "S 0°00' E",
                "bearing_quadrant": "S 0°00' E",
                "bearing_azimuth_deg_from_north": 180.0,
                "distance_ft": 100.0,
            },
            {
                "course": 4,
                "direction_text": "S 90°00' W",
                "bearing_quadrant": "S 90°00' W",
                "bearing_azimuth_deg_from_north": 270.0,
                "distance_ft": 100.0,
            },
        ],
        "expected_closure": {
            "misclosure_ft": 0.0,
            "area_sq_ft": 10000.0,
            "area_acres": 0.2296,
            "perimeter_ft": 400.0,
            "closure_passed": True,
        },
    }


class TestCheckDashboardBrowser:
    def test_returns_one_when_node_missing(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("check_dashboard_browser.py")
        monkeypatch.setattr(shutil, "which", lambda _cmd: None)

        rc = mod.main()

        captured = capsys.readouterr()
        assert rc == 1
        assert "Browser gate requires Node.js" in captured.err

    def test_returns_one_when_playwright_unavailable(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("check_dashboard_browser.py")
        monkeypatch.setattr(shutil, "which", lambda _cmd: "/usr/bin/node")
        monkeypatch.setitem(sys.modules, "playwright", None)  # type: ignore[arg-type]
        monkeypatch.setitem(sys.modules, "playwright.sync_api", None)  # type: ignore[arg-type]

        rc = mod.main()

        captured = capsys.readouterr()
        assert rc == 1
        assert "Browser gate unavailable." in captured.err
        assert "playwright install chromium" in captured.err

    def test_returns_one_when_chromium_launch_fails(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("check_dashboard_browser.py")
        monkeypatch.setattr(shutil, "which", lambda _cmd: "/usr/bin/node")
        state = _install_fake_playwright(
            monkeypatch, launch_error=RuntimeError("Executable doesn't exist")
        )

        rc = mod.main()

        captured = capsys.readouterr()
        assert rc == 1
        assert state["launched"] == 1
        assert state["closed"] == 0
        assert "Executable doesn't exist" in captured.err

    def test_returns_zero_and_closes_browser_on_success(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("check_dashboard_browser.py")
        monkeypatch.setattr(shutil, "which", lambda _cmd: "/usr/bin/node")
        state = _install_fake_playwright(monkeypatch)

        rc = mod.main()

        captured = capsys.readouterr()
        assert rc == 0
        assert state["entered"] == 1
        assert state["exited"] == 1
        assert state["launched"] == 1
        assert state["closed"] == 1
        assert captured.err == ""

    def test_cli_entrypoint_exits_with_main_code(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(shutil, "which", lambda _cmd: None)
        with pytest.raises(SystemExit) as exc_info:
            runpy.run_path(str(SCRIPTS_DIR / "check_dashboard_browser.py"), run_name="__main__")
        assert exc_info.value.code == 1


class TestCheckMapboxBrowser:
    def _setup_sdk(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mod: ModuleType) -> Path:
        descriptor_path = tmp_path / "mapbox-sdk.json"
        js_bytes = b"/* mapbox-gl.js */"
        css_bytes = b"/* mapbox-gl.css */"
        descriptor = {
            "version": "3.33.0",
            "files": {
                "mapbox-gl.js": {"sha256": hashlib.sha256(js_bytes).hexdigest()},
                "mapbox-gl.css": {"sha256": hashlib.sha256(css_bytes).hexdigest()},
            },
        }
        descriptor_path.write_text(json.dumps(descriptor), encoding="utf-8")
        cache_dir = tmp_path / ".uv-cache" / "mapbox" / "v3.33.0"
        cache_dir.mkdir(parents=True)
        (cache_dir / "mapbox-gl.js").write_bytes(js_bytes)
        (cache_dir / "mapbox-gl.css").write_bytes(css_bytes)
        monkeypatch.setattr(mod, "ROOT", tmp_path)
        monkeypatch.setattr(mod, "DESCRIPTOR", descriptor_path)
        return cache_dir

    def test_sdk_cache_succeeds_and_rejects_missing_or_corrupt_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mod = _load_script("check_mapbox_browser.py")
        cache_dir = self._setup_sdk(tmp_path, monkeypatch, mod)

        resolved = mod.sdk_cache()
        assert set(resolved.keys()) == {"mapbox-gl.js", "mapbox-gl.css"}
        assert resolved["mapbox-gl.js"] == cache_dir / "mapbox-gl.js"

        # Hash mismatch
        (cache_dir / "mapbox-gl.js").write_bytes(b"tampered")
        with pytest.raises(ValueError, match="Pinned Mapbox SDK cache missing or incorrect"):
            mod.sdk_cache()

        # Missing file
        (cache_dir / "mapbox-gl.js").unlink()
        with pytest.raises(ValueError, match="Pinned Mapbox SDK cache missing or incorrect"):
            mod.sdk_cache()

    def test_main_succeeds_offline_without_token_when_webgl2_available(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("check_mapbox_browser.py")
        self._setup_sdk(tmp_path, monkeypatch, mod)
        monkeypatch.delenv("MAPBOX_PUBLIC_TOKEN", raising=False)
        monkeypatch.delenv("MAPBOX_ACCESS_TOKEN", raising=False)
        monkeypatch.setattr(sys, "argv", ["check_mapbox_browser.py"])
        state = _install_fake_playwright(monkeypatch, webgl2_usable=True)

        rc = mod.main()

        captured = capsys.readouterr()
        assert rc == 0
        assert state["launched"] == 1
        assert state["closed"] == 1
        assert len(state["evaluated"]) == 1
        assert "webgl2" in state["evaluated"][0]
        assert "Pinned Mapbox SDK cache and Chromium WebGL2 prerequisites passed." in captured.out
        assert captured.err == ""

    def test_main_fails_when_webgl2_unavailable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("check_mapbox_browser.py")
        self._setup_sdk(tmp_path, monkeypatch, mod)
        monkeypatch.setattr(sys, "argv", ["check_mapbox_browser.py"])
        state = _install_fake_playwright(monkeypatch, webgl2_usable=False)

        rc = mod.main()

        captured = capsys.readouterr()
        assert rc == 1
        assert state["closed"] == 1
        assert "Chromium WebGL2 is unavailable" in captured.err

    @pytest.mark.parametrize(
        ("pub_token", "access_token", "expected_rc"),
        [
            ("", "", 1),
            ("sk.secret_token", "", 1),
            ("pk.has space", "", 1),
            ("pk.valid_public_token", "", 0),
            ("", "pk.fallback_access_token", 0),
        ],
    )
    def test_main_live_flag_validates_tokens(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        pub_token: str,
        access_token: str,
        expected_rc: int,
    ) -> None:
        mod = _load_script("check_mapbox_browser.py")
        self._setup_sdk(tmp_path, monkeypatch, mod)
        monkeypatch.setenv("MAPBOX_PUBLIC_TOKEN", pub_token)
        monkeypatch.setenv("MAPBOX_ACCESS_TOKEN", access_token)
        monkeypatch.setattr(sys, "argv", ["check_mapbox_browser.py", "--live"])
        _install_fake_playwright(monkeypatch, webgl2_usable=True)

        rc = mod.main()

        captured = capsys.readouterr()
        assert rc == expected_rc
        if expected_rc == 1:
            assert "Live gate requires MAPBOX_PUBLIC_TOKEN or MAPBOX_ACCESS_TOKEN" in captured.err
            if pub_token:
                assert pub_token not in captured.err

    def test_main_redacts_non_value_error_exceptions_from_browser(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("check_mapbox_browser.py")
        self._setup_sdk(tmp_path, monkeypatch, mod)
        monkeypatch.setattr(sys, "argv", ["check_mapbox_browser.py"])
        _install_fake_playwright(monkeypatch, launch_error=RuntimeError("sensitive-internal-error"))

        rc = mod.main()

        captured = capsys.readouterr()
        assert rc == 1
        assert "Mapbox browser preflight failed:" in captured.err
        assert "sensitive-internal-error" not in captured.err

    def test_main_skips_playwright_when_sdk_cache_missing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("check_mapbox_browser.py")
        cache_dir = self._setup_sdk(tmp_path, monkeypatch, mod)
        (cache_dir / "mapbox-gl.css").unlink()
        monkeypatch.setattr(sys, "argv", ["check_mapbox_browser.py"])
        state = _install_fake_playwright(monkeypatch, webgl2_usable=True)

        rc = mod.main()

        captured = capsys.readouterr()
        assert rc == 1
        assert state["launched"] == 0
        assert "Pinned Mapbox SDK cache missing or incorrect" in captured.err


class TestGenerateReviewPacketScript:
    def test_exits_one_when_source_dir_missing_or_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("generate_review_packet.py")
        missing = tmp_path / "does_not_exist"
        monkeypatch.setattr(sys, "argv", ["generate_review_packet.py", "--source", str(missing)])

        with pytest.raises(SystemExit) as exc_info:
            mod.main()
        assert exc_info.value.code == 1
        assert "Error: Source directory not found:" in capsys.readouterr().out

        regular_file = tmp_path / "not_a_dir.txt"
        regular_file.write_text("hi", encoding="utf-8")
        monkeypatch.setattr(
            sys, "argv", ["generate_review_packet.py", "--source", str(regular_file)]
        )
        with pytest.raises(SystemExit) as file_exc:
            mod.main()
        assert file_exc.value.code == 1

    def test_exits_zero_when_no_ground_truth_files_found(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("generate_review_packet.py")
        src = tmp_path / "empty_deeds"
        src.mkdir()
        monkeypatch.setattr(sys, "argv", ["generate_review_packet.py", "--source", str(src)])

        with pytest.raises(SystemExit) as exc_info:
            mod.main()
        assert exc_info.value.code == 0
        assert "No ground truth files found." in capsys.readouterr().out

    def test_generates_html_packets_to_explicit_and_default_output_dirs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        mod = _load_script("generate_review_packet.py")
        src = tmp_path / "deeds"
        src.mkdir()
        gt_path = src / "100_elm.ground_truth.json"
        gt_path.write_text(json.dumps(_valid_ground_truth()), encoding="utf-8")

        explicit_out = tmp_path / "custom_packets"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "generate_review_packet.py",
                "--source",
                str(src),
                "--output",
                str(explicit_out),
            ],
        )

        mod.main()

        out_text = capsys.readouterr().out
        packet_file = explicit_out / "100_elm_review.html"
        assert packet_file.is_file()
        html = packet_file.read_text(encoding="utf-8")
        assert "100 Elm Street" in html
        assert "100_elm.pdf" in html
        assert "N 0°00&#x27; E" in html or "N 0°00" in html
        assert "<svg " in html
        assert "Content-Security-Policy" in html
        assert "Generated 1 review packets:" in out_text
        assert "100_elm_review.html" in out_text

        # Default --output resolves to <source>/review_packets
        monkeypatch.setattr(sys, "argv", ["generate_review_packet.py", "--source", str(src)])
        mod.main()
        assert (src / "review_packets" / "100_elm_review.html").is_file()

    def test_raises_on_invalid_or_incomplete_ground_truth_json(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mod = _load_script("generate_review_packet.py")
        src = tmp_path / "bad_deeds"
        src.mkdir()
        (src / "broken.ground_truth.json").write_text("{not valid json", encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["generate_review_packet.py", "--source", str(src)])

        with pytest.raises(ValueError, match="Invalid JSON"):
            mod.main()

        (src / "broken.ground_truth.json").write_text(
            json.dumps({"deed_info": {}}), encoding="utf-8"
        )
        with pytest.raises(ValueError, match="Missing required keys"):
            mod.main()
