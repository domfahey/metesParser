"""Tests for shared path safety helpers, symlink guards, atomic writes, and HTML CSP."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import pytest
from mp_models.dashboard import DashboardBundle
from mp_models.delivery import DeliveryLayer, DeliveryRequest, DeliverySourceBinding
from mp_models.revisions import revision_template
from mp_review import api, compose, relative
from mp_review import delivery_sources as ds
from mp_review.corridor import analyze_corridor_file, replay_corridor
from mp_review.plot import plot_file
from mp_review.plss import prepare_plss_file, replay_plss
from mp_verify.dashboard import _hash

PLUGIN = Path(__file__).resolve().parents[3] / "plugins/metesparser"

SQUARE_TEXT = (
    "BEGINNING at an iron pin; THENCE N 0° E 100 feet; "
    "THENCE N 90° E 100 feet; THENCE S 0° E 100 feet; "
    "THENCE N 90° W 100 feet to the point of beginning."
)

EXPECTED_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; "
    "base-uri 'none'; form-action 'none'; object-src 'none'; script-src 'none'"
)


def _bundle() -> DashboardBundle:
    return DashboardBundle.model_validate_json(
        (PLUGIN / "skills/export-review-package/references/bundle-example.json").read_bytes()
    )


def _plot_dir(tmp_path: Path) -> Path:
    src = tmp_path / "source.txt"
    src.write_text(SQUARE_TEXT, encoding="utf-8")
    out = tmp_path / "plot"
    res = plot_file(src, out, input_format="text")
    assert res["status"] == "needs_review", res
    return out


def _corridor_binding(tmp_path: Path):
    src = tmp_path / "corridor.json"
    cor_data = json.loads((PLUGIN / "skills/plot-corridor/references/example.json").read_text())
    cor_data["error_budget"]["max_error"] = 0.1
    src.write_text(json.dumps(cor_data), encoding="utf-8")
    out = tmp_path / "corridor-out"
    assert analyze_corridor_file(src, out)["status"] == "needs_review"
    result = replay_corridor(out)
    manifest = out / "corridor-manifest.json"
    assert result.boundary is not None
    binding = DeliverySourceBinding(
        id="cor-bind",
        kind="corridor",
        layer_id=result.boundary.request.calculation_id,
        artifact_dir=str(out),
        manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
        input_sha256=result.input_sha256,
        geometry_sha256=result.boundary.geometry.geometry_hash,
    )
    layer = DeliveryLayer(
        id=binding.layer_id, kind="corridor", visible=True, opacity=1.0, required=True
    )
    return out, binding, layer


def _plss_binding(tmp_path: Path):
    src = tmp_path / "plss.json"
    src.write_bytes((PLUGIN / "skills/plot-plss-reference/references/example.json").read_bytes())
    out = tmp_path / "plss-out"
    assert prepare_plss_file(src, out)["status"] == "needs_review"
    result = replay_plss(out)
    manifest = out / "plss-manifest.json"
    binding = DeliverySourceBinding(
        id="plss-bind",
        kind="plss_reference",
        layer_id=result.vector_layers[0].id,
        artifact_dir=str(out),
        manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
        input_sha256=result.input_hash,
        geometry_sha256=_hash(result.vector_layers[0].model_dump(mode="json")),
    )
    layer = DeliveryLayer(
        id=binding.layer_id, kind="plss_reference", visible=True, opacity=1.0, required=True
    )
    return out, binding, layer


def _delivery_request(
    bundle: DashboardBundle,
    binding: DeliverySourceBinding,
    layer: DeliveryLayer,
    **overrides,
) -> DeliveryRequest:
    rev = revision_template(bundle, revision_id="r1")
    data = {
        "id": "pkg",
        "baseline": rev.baseline,
        "revision_id": rev.id,
        "revision_generation": 0,
        "geometry": "scenario",
        "coordinate_mode": "local",
        "units": "international_ft",
        "layers": [layer],
        "source_bindings": [binding],
        "formats": ["svg"],
        **overrides,
    }
    return DeliveryRequest.model_validate(data)


# --- Direct path_safety helper unit tests ---


def test_require_safe_dir_rejects_symlinks_and_non_dirs_while_preserving_ancestor_symlinks(
    tmp_path,
):
    from mp_review.path_safety import require_safe_dir

    ancestor_alias = tmp_path / "os-alias"
    real_parent = tmp_path / "real-parent"
    real_parent.mkdir()
    ancestor_alias.symlink_to(real_parent, target_is_directory=True)
    nested_real = real_parent / "stage"
    nested_real.mkdir()

    # Legitimate ancestor symlink (like macOS /tmp -> /private/tmp) is allowed for nested real dir.
    assert require_safe_dir(ancestor_alias / "stage") == ancestor_alias / "stage"

    # Leaf symlink directory is rejected.
    sym_dir = tmp_path / "sym-dir"
    sym_dir.symlink_to(nested_real, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        require_safe_dir(sym_dir, label="Stage dir")

    # Missing directory or regular file is rejected.
    with pytest.raises(ValueError, match="Stage dir"):
        require_safe_dir(tmp_path / "missing", label="Stage dir")
    f = tmp_path / "file.txt"
    f.write_text("hi")
    with pytest.raises(ValueError, match="Stage dir"):
        require_safe_dir(f, label="Stage dir")


def test_require_safe_file_and_read_safe_bytes_enforce_root_containment_and_nofollow(
    tmp_path, monkeypatch
):
    from mp_review.path_safety import read_safe_bytes, require_safe_file

    root = tmp_path / "root"
    sub = root / "sub"
    sub.mkdir(parents=True)
    target = sub / "data.json"
    target.write_bytes(b'{"ok":true}')

    assert require_safe_file(target, root=root) == target
    assert read_safe_bytes(target, root=root) == b'{"ok":true}'

    # Leaf symlink rejected.
    leaf_sym = root / "leaf.json"
    leaf_sym.symlink_to(target)
    with pytest.raises(ValueError, match="symlink"):
        read_safe_bytes(leaf_sym, root=root)

    # Intermediate symlink component strictly below root rejected (even pointing inside root).
    sym_sub = root / "sym-sub"
    sym_sub.symlink_to(sub, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        require_safe_file(sym_sub / "data.json", root=root)

    # Escape outside root rejected.
    outside = tmp_path / "outside.json"
    outside.write_bytes(b"{}")
    with pytest.raises(ValueError, match="within"):
        require_safe_file(outside, root=root)

    # '..' component below root rejected even if target resolves inside root.
    with pytest.raises(ValueError):
        require_safe_file(root / "sym-sub" / ".." / "sub" / "data.json", root=root)

    # Platform fallback without os.O_NOFOLLOW works cleanly.
    monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
    assert read_safe_bytes(target, root=root) == b'{"ok":true}'
    monkeypatch.undo()

    # ELOOP from os.open TOCTOU race raises ValueError.
    def raise_eloop(*args, **kwargs):
        raise OSError(errno.ELOOP, "Too many levels of symbolic links")

    monkeypatch.setattr(os, "open", raise_eloop)
    with pytest.raises(ValueError, match="symlink"):
        read_safe_bytes(target, root=root)


def test_require_safe_file_and_read_safe_bytes_support_cwd_relative_paths_under_root(
    tmp_path, monkeypatch
):
    from mp_review.path_safety import read_safe_bytes, require_safe_file

    root = (tmp_path / "root").resolve()
    a_dir = root / "a"
    b_dir = a_dir / "b"
    b_dir.mkdir(parents=True)
    data = b_dir / "data.txt"
    data.write_bytes(b"hello")

    leaf_sym = b_dir / "sym.txt"
    leaf_sym.symlink_to(data)

    sym_dir = a_dir / "sym_dir"
    sym_dir.symlink_to(b_dir, target_is_directory=True)

    loop = a_dir / "loop"
    loop.symlink_to(root, target_is_directory=True)

    monkeypatch.chdir(a_dir)

    assert require_safe_file(Path("b/data.txt"), root=root) == Path("b/data.txt")
    assert read_safe_bytes(Path("b/data.txt"), root=root) == b"hello"

    with pytest.raises(ValueError, match="symlink"):
        require_safe_file(Path("b/sym.txt"), root=root)
    with pytest.raises(ValueError, match="symlink"):
        read_safe_bytes(Path("b/sym.txt"), root=root)
    with pytest.raises(ValueError, match="symlink"):
        require_safe_file(Path("sym_dir/data.txt"), root=root)
    with pytest.raises(ValueError, match="symlink"):
        require_safe_file(Path("loop/a/b/data.txt"), root=root)


def test_read_safe_bytes_passes_o_binary_and_normalizes_non_regular_oserrors(tmp_path, monkeypatch):
    from mp_review.path_safety import read_safe_bytes

    root = tmp_path / "root"
    root.mkdir()
    target = root / "data.bin"
    target.write_bytes(b"abc\x1adef")

    had_o_binary = hasattr(os, "O_BINARY")
    binary_flag = getattr(os, "O_BINARY", 0x8000)
    monkeypatch.setattr(os, "O_BINARY", binary_flag, raising=False)
    seen_flags: list[int] = []
    orig_open = os.open

    def spy_open(path, flags, *args, **kwargs):
        seen_flags.append(flags)
        actual_flags = flags if had_o_binary else (flags & ~binary_flag)
        return orig_open(path, actual_flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy_open)
    assert read_safe_bytes(target, root=root) == b"abc\x1adef"
    assert len(seen_flags) == 1
    assert seen_flags[0] & binary_flag == binary_flag
    monkeypatch.undo()

    for err_no in (
        errno.ENXIO,
        errno.EISDIR,
        *([errno.EOPNOTSUPP] if hasattr(errno, "EOPNOTSUPP") else []),
    ):
        monkeypatch.setattr(
            os,
            "open",
            lambda *_a, _e=err_no, **_kw: (_ for _ in ()).throw(OSError(_e, "non-regular")),
        )
        with pytest.raises(ValueError, match="File must be a regular file: data.bin"):
            read_safe_bytes(target, root=root)

    monkeypatch.setattr(
        os,
        "open",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError(errno.EIO, "io failure")),
    )
    with pytest.raises(OSError, match="io failure"):
        read_safe_bytes(target, root=root)


def test_atomic_write_bytes_and_require_safe_output_dir(tmp_path, monkeypatch):
    from mp_review.path_safety import atomic_write_bytes, require_safe_output_dir

    out = require_safe_output_dir(tmp_path / "out")
    assert out.is_dir()

    target = out / "artifact.json"
    atomic_write_bytes(target, b'{"a":1}')
    assert target.read_bytes() == b'{"a":1}'

    # Symlink target refused without modifying target.
    real = tmp_path / "real.json"
    real.write_bytes(b"keep")
    sym_target = out / "sym.json"
    sym_target.symlink_to(real)
    with pytest.raises(ValueError, match="symlink"):
        atomic_write_bytes(sym_target, b"overwrite")
    assert real.read_bytes() == b"keep"

    # Write failure leaves no partial target or lingering temp files.
    monkeypatch.setattr(os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("fsync failed")))
    with pytest.raises(OSError, match="fsync failed"):
        atomic_write_bytes(out / "partial.json", b"partial")
    assert not (out / "partial.json").exists()
    assert sorted(p.name for p in out.iterdir()) == ["artifact.json", "sym.json"]
    monkeypatch.undo()

    # Symlinked output directory refused.
    sym_out = tmp_path / "sym-out"
    sym_out.symlink_to(out, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        require_safe_output_dir(sym_out, exist_ok=True)

    # Non-existing symlinked ancestor (broken symlink) refused.
    broken_ancestor = tmp_path / "broken-ancestor"
    broken_ancestor.symlink_to(tmp_path / "does-not-exist", target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        require_safe_output_dir(broken_ancestor / "child")


# --- Item #9 integration tests ---


def _layer_file(tmp_path: Path) -> Path:
    path = tmp_path / "layer.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "1.1",
                "scenes": [
                    {
                        "id": "grid",
                        "name": "Supplied grid",
                        "kind": "projected",
                        "crs": "EPSG:3857",
                        "units": "m",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_compose_map_rejects_symlinked_plot_dir_and_plot_files(tmp_path):
    plot = _plot_dir(tmp_path)
    layer_file = _layer_file(tmp_path)
    assert (
        compose.compose_map_file(plot, tmp_path / "out-valid", layers=[layer_file])["status"]
        == "needs_review"
    )

    # 1. Symlinked plot directory rejected (at both _plot and compose_map_file).
    sym_plot = tmp_path / "sym-plot"
    sym_plot.symlink_to(plot, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        compose._plot(sym_plot, {})
    res_dir = compose.compose_map_file(sym_plot, tmp_path / "out-sym-dir", layers=[layer_file])
    assert res_dir["status"] == "error"
    assert not (tmp_path / "out-sym-dir").exists()

    # 2. Symlinked source.txt rejected.
    plot_sym_src = tmp_path / "plot-sym-src"
    shutil.copytree(plot, plot_sym_src)
    ext_src = tmp_path / "ext-source.txt"
    ext_src.write_bytes((plot_sym_src / "source.txt").read_bytes())
    (plot_sym_src / "source.txt").unlink()
    (plot_sym_src / "source.txt").symlink_to(ext_src)
    with pytest.raises(ValueError, match="symlink"):
        compose._plot(plot_sym_src, {})
    res_src = compose.compose_map_file(plot_sym_src, tmp_path / "out-sym-src", layers=[layer_file])
    assert res_src["status"] == "error"
    assert not (tmp_path / "out-sym-src").exists()

    # 3. Symlinked plot-manifest.json rejected.
    plot_sym_man = tmp_path / "plot-sym-man"
    shutil.copytree(plot, plot_sym_man)
    ext_man = tmp_path / "ext-manifest.json"
    ext_man.write_bytes((plot_sym_man / "plot-manifest.json").read_bytes())
    (plot_sym_man / "plot-manifest.json").unlink()
    (plot_sym_man / "plot-manifest.json").symlink_to(ext_man)
    with pytest.raises(ValueError, match="symlink"):
        compose._plot(plot_sym_man, {})
    res_man = compose.compose_map_file(plot_sym_man, tmp_path / "out-sym-man", layers=[layer_file])
    assert res_man["status"] == "error"
    assert not (tmp_path / "out-sym-man").exists()


@pytest.mark.parametrize("kind", ["corridor", "plss"])
def test_delivery_sources_rejects_symlink_dir_before_reading_manifest_and_symlink_manifest(
    tmp_path, monkeypatch, kind
):
    bundle = _bundle()
    if kind == "corridor":
        out, binding, layer = _corridor_binding(tmp_path)
        req = _delivery_request(bundle, binding, layer)
        manifest_name = "corridor-manifest.json"
    else:
        pytest.importorskip("pyproj")
        out, binding, layer = _plss_binding(tmp_path)
        scene = replay_plss(out).scenes[0]
        req = _delivery_request(
            bundle,
            binding,
            layer,
            coordinate_mode="placed",
            scene_id=scene.id,
            scenes=[scene],
            units="m",
        )
        manifest_name = "plss-manifest.json"

    # 1. Symlinked artifact_dir must fail BEFORE any manifest read occurs.
    sym_dir = tmp_path / f"sym-{kind}-dir"
    sym_dir.symlink_to(out, target_is_directory=True)
    sym_dir_binding = binding.model_copy(update={"artifact_dir": str(sym_dir)})
    read_attempts: list[Path] = []
    real_read = ds._read

    def spy_read(path: Path) -> bytes:
        read_attempts.append(path)
        return real_read(path)

    monkeypatch.setattr(ds, "_read", spy_read)
    with pytest.raises(ValueError, match="regular, intact"):
        ds.prepare_delivery_source(sym_dir_binding, layer, req, bundle)
    assert read_attempts == []
    monkeypatch.undo()

    # 2. Symlinked manifest file rejected.
    copy_dir = tmp_path / f"copy-{kind}-dir"
    shutil.copytree(out, copy_dir)
    ext_manifest = tmp_path / f"ext-{manifest_name}"
    ext_manifest.write_bytes((copy_dir / manifest_name).read_bytes())
    (copy_dir / manifest_name).unlink()
    (copy_dir / manifest_name).symlink_to(ext_manifest)
    sym_man_binding = binding.model_copy(update={"artifact_dir": str(copy_dir)})
    with pytest.raises(ValueError, match="regular, intact"):
        ds.prepare_delivery_source(sym_man_binding, layer, req, bundle)


def test_api_and_relative_reject_symlink_output_dir_and_leave_no_partial_files_on_failure(
    tmp_path, monkeypatch
):
    # 1. api.py rejects symlinked output directory.
    real_api_out = tmp_path / "real-api-out"
    real_api_out.mkdir()
    sym_api_out = tmp_path / "sym-api-out"
    sym_api_out.symlink_to(real_api_out, target_is_directory=True)
    res_api_sym = api.review_text(SQUARE_TEXT, output_dir=sym_api_out)
    assert res_api_sym["status"] == "error"
    assert res_api_sym["errors"][0]["code"] == "output_error"
    assert list(real_api_out.iterdir()) == []

    # 2. relative.py rejects symlinked output directory.
    rel_src = PLUGIN / "skills/deed-closure-dashboard/references/relative-rectangle.json"
    real_rel_out = tmp_path / "real-rel-out"
    real_rel_out.mkdir()
    sym_rel_out = tmp_path / "sym-rel-out"
    sym_rel_out.symlink_to(real_rel_out, target_is_directory=True)
    res_rel_sym = relative.review_relative_file(rel_src, output_dir=sym_rel_out)
    assert res_rel_sym["status"] == "error"
    assert res_rel_sym["errors"][0]["code"] == "output_error"
    assert list(real_rel_out.iterdir()) == []

    # 3. Atomic write failure in api.py leaves no partial target or lingering temp files.
    api_fail_out = tmp_path / "api-fail-out"
    real_replace = os.replace
    calls = {"n": 0}

    def fail_second_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("replace boom")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_second_replace)
    res_api_fail = api.review_text(SQUARE_TEXT, output_dir=api_fail_out)
    assert res_api_fail["status"] == "error"
    assert any(e["code"] == "artifact_error" for e in res_api_fail["errors"])
    # Only the first file (source.txt) succeeded; calls.json did not appear and no temp file lingered.
    assert [p.name for p in api_fail_out.iterdir()] == ["source.txt"]
    monkeypatch.undo()

    # 4. Atomic write failure in relative.py leaves no partial target or lingering temp files.
    rel_fail_out = tmp_path / "rel-fail-out"
    calls["n"] = 0
    monkeypatch.setattr(os, "replace", fail_second_replace)
    res_rel_fail = relative.review_relative_file(rel_src, output_dir=rel_fail_out)
    assert res_rel_fail["status"] == "error"
    assert any(e["code"] == "artifact_error" for e in res_rel_fail["errors"])
    assert [p.name for p in rel_fail_out.iterdir()] == ["source.json"]
    monkeypatch.undo()


# --- Item #11 mp-review CSP tests ---


def test_api_and_relative_static_html_include_strict_csp_meta_in_head(tmp_path):
    api_out = tmp_path / "api-html"
    res_api = api.review_text(SQUARE_TEXT, output_dir=api_out)
    assert res_api["status"] == "checks_passed"
    api_html = (api_out / "review.html").read_text(encoding="utf-8")
    api_head = re.search(r"<head>(.*?)</head>", api_html, re.DOTALL)
    assert api_head is not None
    assert (
        f'<meta http-equiv="Content-Security-Policy" content="{EXPECTED_CSP}">' in api_head.group(1)
    )

    rel_src = PLUGIN / "skills/deed-closure-dashboard/references/relative-rectangle.json"
    rel_out = tmp_path / "rel-html"
    res_rel = relative.review_relative_file(rel_src, output_dir=rel_out)
    assert res_rel["status"] == "needs_review"
    rel_html = (rel_out / "review.html").read_text(encoding="utf-8")
    rel_head = re.search(r"<head>(.*?)</head>", rel_html, re.DOTALL)
    assert rel_head is not None
    assert (
        f'<meta http-equiv="Content-Security-Policy" content="{EXPECTED_CSP}">' in rel_head.group(1)
    )


def test_path_safety_rejects_loop_symlinks_alias_to_root_traversal_and_existing_symlink_ancestors(
    tmp_path,
):
    from mp_review.path_safety import (
        read_safe_bytes,
        require_safe_dir,
        require_safe_file,
        require_safe_output_dir,
    )

    root = tmp_path / "root"
    sub = root / "sub"
    sub.mkdir(parents=True)
    target = sub / "data.json"
    target.write_bytes(b'{"ok":true}')

    # 1. Self-loop symlink inside root (root/loop -> root) must be rejected.
    loop = root / "loop"
    loop.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        require_safe_file(loop / "sub" / "data.json", root=root)

    # 2. Outside symlink alias pointing to root (outside_alias -> root) must be rejected.
    outside_alias = tmp_path / "outside_alias"
    outside_alias.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        require_safe_file(outside_alias / "sub" / "data.json", root=root)

    # 3. Parent traversal '..' via symlink (sym_dir/sub/..) bypasses lstat unless '..' rejected.
    sym_dir = tmp_path / "sym_dir"
    sym_dir.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError):
        require_safe_dir(sym_dir / "sub" / "..")
    with pytest.raises(ValueError):
        require_safe_output_dir(sym_dir / "sub" / ".." / "new-out")

    # 4. Existing symlink ancestor (./link_to_dir/new_dir) must be rejected by require_safe_output_dir.
    real_parent = tmp_path / "real_parent"
    real_parent.mkdir()
    link_parent = tmp_path / "link_parent"
    link_parent.symlink_to(real_parent, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        require_safe_output_dir(link_parent / "new_out")
    assert not (real_parent / "new_out").exists()

    # 5. macOS /tmp or /var pytest tmp_path (and /var/... alias) still works in require_safe_output_dir.
    valid_out = require_safe_output_dir(tmp_path / "valid_out")
    assert valid_out.is_dir()
    if tmp_path.is_relative_to(Path("/private/var")) and Path("/var").is_symlink():
        var_alias_out = Path("/var") / tmp_path.relative_to(Path("/private/var")) / "var_alias_out"
        assert require_safe_output_dir(var_alias_out).is_dir()

    # 6. FIFO is rejected cleanly without hanging (via O_NONBLOCK + S_ISREG).
    fifo = root / "pipe"
    os.mkfifo(fifo)
    with pytest.raises(ValueError, match="regular, intact file"):
        read_safe_bytes(fifo, root=root)

    # 7. revision_view rejects symlink bundle and symlink output ancestor.
    from mp_review.revision_view import render_revision_file

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text("{}", encoding="utf-8")
    sym_bundle = tmp_path / "sym-bundle.json"
    sym_bundle.symlink_to(bundle_file)
    res_sym_bundle = render_revision_file(sym_bundle, tmp_path / "missing-rev", tmp_path / "v-out")
    assert res_sym_bundle["status"] == "error"
    assert not (tmp_path / "v-out").exists()
