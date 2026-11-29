"""Prepare one immutable review snapshot; publish package manifest last."""

from __future__ import annotations

import hashlib
import importlib.metadata  # noqa: F401
import os
import re
import secrets
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, NamedTuple

from mp_models import canonical_json, canonical_sha256
from mp_models.dashboard import DashboardBundle
from mp_models.delivery import (
    DeliveryManifest,
    DeliveryOmission,
    DeliveryRequest,
    DeliverySnapshot,
)

from .dashboard import _load
from .delivery_geojson import (
    _GEOJSON_COORD_TOL_DEG as _GEOJSON_COORD_TOL_DEG,
)
from .delivery_geojson import (
    _GEOJSON_UNAVAILABLE as _GEOJSON_UNAVAILABLE,
)
from .delivery_geojson import (
    _OUTSIDE_AREA as _OUTSIDE_AREA,
)
from .delivery_geojson import (
    _UNAVAILABLE_CODES as _UNAVAILABLE_CODES,
)
from .delivery_geojson import (
    _check_recorded_geojson as _check_recorded_geojson,
)
from .delivery_geojson import (
    _coords_close as _coords_close,
)
from .delivery_geojson import (
    _geojson as _geojson,
)
from .delivery_geojson import (
    _geojson_area as _geojson_area,
)
from .delivery_geojson import (
    _geojson_context as _geojson_context,
)
from .delivery_geojson import (
    _geojson_matches_within_tolerance as _geojson_matches_within_tolerance,
)
from .delivery_geojson import (
    _geojson_omissions as _geojson_omissions,
)
from .delivery_geojson import (
    _geojson_omitted as _geojson_omitted,
)
from .delivery_geojson import (
    _GeoJSONArea as _GeoJSONArea,
)
from .delivery_geojson import (
    _GeoJSONUnavailable as _GeoJSONUnavailable,
)
from .delivery_geojson import (
    _grids_installed as _grids_installed,
)
from .delivery_geojson import (
    _orient_rfc7946 as _orient_rfc7946,
)
from .delivery_geojson import (
    _recorded_area as _recorded_area,
)
from .delivery_geojson import (
    _recorded_geojson_omissions as _recorded_geojson_omissions,
)
from .delivery_geojson import (
    _required_geojson as _required_geojson,
)
from .delivery_geojson import (
    _ring_area as _ring_area,
)
from .delivery_geojson import (
    _rings_closed as _rings_closed,
)
from .delivery_prepare import (
    _prepare as _prepare_impl,
)
from .delivery_prepare import (
    _recorded_plots as _recorded_plots,
)
from .delivery_prepare import (
    _scale as _scale,
)
from .delivery_prepare import (
    _software_versions as _software_versions,
)
from .json_input import InvalidInputJson, parse_json
from .revisions import _write_once, load_revision

__all__ = [
    "DeliveryReplay",
    "DeliveryReplayIncomplete",
    "load_delivery",
    "prepare_delivery",
    "publish_delivery",
    "replay_delivery",
]


def prepare_delivery(
    bundle: DashboardBundle,
    revision_dir: Path | str,
    request: DeliveryRequest | dict[str, Any],
    *,
    exporter_version: str = "delivery-2",
) -> DeliverySnapshot:
    """Replay published input and freeze selected membership, transforms and omissions.

    Visible=false explicitly excludes geometry from every output while retaining
    its request membership. Opacity=0 retains all CAD/GIS geometry and tables.

    ``exporter_version="delivery-1"`` exists only to replay packages published by
    the earlier exporter; new packages always use the current version.
    """
    return _prepare(bundle, revision_dir, request, exporter_version=exporter_version)[0]


def _prepare(
    bundle: DashboardBundle,
    revision_dir: Path | str,
    request: DeliveryRequest | dict[str, Any],
    *,
    exporter_version: str = "delivery-2",
    recorded_omissions: Sequence[DeliveryOmission] | None = None,
    recorded_software_versions: Sequence[Sequence[str]] | None = None,
) -> tuple[DeliverySnapshot, _GeoJSONArea | None]:
    """``prepare_delivery`` plus the GeoJSON projection/classification it computed."""
    return _prepare_impl(
        bundle,
        revision_dir,
        request,
        exporter_version=exporter_version,
        recorded_omissions=recorded_omissions,
        recorded_software_versions=recorded_software_versions,
        load_revision_fn=load_revision,
        geojson_omissions_fn=_geojson_omissions,
    )


def _components(
    bundle: DashboardBundle,
    snapshot: DeliverySnapshot,
    area: _GeoJSONArea | None = None,
    *,
    render_geojson: bool = True,
) -> dict[str, bytes]:
    from mp_export.delivery import render_delivery_dxf, render_delivery_pdf, render_delivery_svg

    artifacts = {
        "pending.json": canonical_json(
            {
                "request": snapshot.request.model_dump(mode="json"),
                "snapshot_sha256": canonical_sha256(snapshot.model_dump(mode="json")),
            }
        ).encode("utf-8"),
        "snapshot.json": canonical_json(snapshot.model_dump(mode="json")).encode("utf-8"),
        "request.json": canonical_json(snapshot.request.model_dump(mode="json")).encode("utf-8"),
        "revision-calls.json": canonical_json(
            {
                "schema_version": "1.0",
                "purpose": "selected_revision_evidence",
                "drawing_geometry": snapshot.request.geometry,
                "revision_id": snapshot.request.revision_id,
                "generation": snapshot.request.revision_generation,
                "calls": list(snapshot.selected_revision_calls),
            }
        ).encode("utf-8"),
        "metrics.json": canonical_json(
            [m.model_dump(mode="json") for m in snapshot.metrics]
        ).encode("utf-8"),
        "calls.json": canonical_json(
            [
                {
                    "calculation_id": i.selection.id,
                    "calls": [c.model_dump(mode="json") for c in i.plot.request.calls],
                }
                for i in snapshot.items
                if i.plot
            ]
        ).encode("utf-8"),
    }
    for fmt in snapshot.request.formats:
        if fmt == "svg":
            artifacts["drawing.svg"] = render_delivery_svg(snapshot).encode("utf-8")
        elif fmt == "pdf":
            artifacts["drawing.pdf"] = render_delivery_pdf(snapshot)
        elif fmt == "dxf":
            artifacts["drawing.dxf"] = render_delivery_dxf(snapshot)
        elif render_geojson and not _geojson_omitted(snapshot):
            artifacts["drawing.geojson"] = canonical_json(_geojson(bundle, snapshot, area)).encode(
                "utf-8"
            )
    if snapshot.request.include_full_source:
        artifacts["full-source.json"] = canonical_json(bundle.model_dump(mode="json")).encode(
            "utf-8"
        )
    return artifacts


def publish_delivery(
    bundle: DashboardBundle,
    revision_dir: Path | str,
    request: DeliveryRequest | dict[str, Any],
    output_dir: Path | str,
) -> dict[str, Any]:
    """Publish one immutable package under ``output_dir/<request.id>``.

    Every artifact and the manifest are written and fsynced into a private
    sibling directory, which is then renamed into place: a package is visible
    only complete. An existing package id is never replaced, so of concurrent
    publishers of one id exactly one succeeds.
    """
    result: dict[str, Any] = {
        "schema_version": "1.0",
        "operation": "deliver-review",
        "status": "error",
        "save_state": "failed",
        "errors": [],
        "artifacts": {},
    }
    try:
        snapshot, geojson_area = _prepare(bundle, revision_dir, request)
        store = Path(output_dir)
        if store.is_symlink():
            raise ValueError("Unsafe delivery store symlink")
        store.mkdir(parents=True, exist_ok=True)
        directory = store / snapshot.request.id
        _clear_stale_publishes(store, snapshot.request.id)
        if os.path.lexists(directory):
            _clear_legacy_incomplete(directory, snapshot.request.id)
        artifacts = _components(bundle, snapshot, geojson_area)
        manifest = {
            "schema_version": "1.0",
            "save_state": "published",
            "exporter_version": snapshot.exporter_version,
            "request_sha256": snapshot.request_sha256,
            "snapshot_sha256": canonical_sha256(snapshot.model_dump(mode="json")),
            "revision_sha256": snapshot.revision_sha256,
            "artifacts": {n: hashlib.sha256(c).hexdigest() for n, c in artifacts.items()},
            "omissions": [o.model_dump(mode="json") for o in snapshot.omissions],
        }
        staging = _make_staging(store, snapshot.request.id)
        try:
            for name, content in artifacts.items():
                _write_once(staging / name, content)
            # Manifest last, so even the private staging copy never names a missing file.
            _write_once(
                staging / "delivery-manifest.json", canonical_json(manifest).encode("utf-8")
            )
            if os.path.lexists(directory):
                raise ValueError(_already_published(snapshot.request.id))
            try:
                # POSIX rename(2) refuses a non-empty target (always the case for a
                # package); Windows refuses any existing target.
                os.rename(staging, directory)
            except OSError as exc:
                if os.path.lexists(directory):
                    raise ValueError(_already_published(snapshot.request.id)) from exc
                raise
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        _fsync_directory(store)
        result.update(
            status="needs_review",
            save_state="published",
            manifest=str(directory / "delivery-manifest.json"),
            revision_id=snapshot.request.revision_id,
            request_sha256=snapshot.request_sha256,
            omissions=manifest["omissions"],
            artifacts={n: str(directory / n) for n in artifacts},
            canonical_verification="not_requested",
            verified_export_eligible=False,
        )
    except (OSError, ValueError, TypeError, KeyError, ImportError) as exc:
        result["errors"].append(str(exc))
    return result


def _already_published(delivery_id: str) -> str:
    return f"Delivery {delivery_id!r} is already published; published deliveries are immutable"


_STAGING_PREFIX = ".publishing-"

# Everything a pre-staging publisher could leave in a crashed, manifest-less directory.
_LEGACY_NAMES = re.compile(
    r"(?:(?:pending|snapshot|request|metrics|calls|revision-calls|full-source)\.json"
    r"|drawing\.(?:svg|pdf|dxf|geojson)|\.DS_Store|Thumbs\.db|desktop\.ini|\._.*)"
)
# tempfile.NamedTemporaryFile default names ("tmp" + 8 of [a-z0-9_]) were used by the legacy
# atomic writer and may be left behind by a killed publisher. The name cannot prove
# provenance ("tmp20261030", "tmpnotes_01" are plausible user files), so such files are never
# deleted: the publish is refused and the files are listed for manual cleanup.
_TEMP_LOOKALIKE = re.compile(r"tmp[a-z0-9_]{8}")


def _id_tag(delivery_id: str) -> str:
    return hashlib.sha256(delivery_id.encode("utf-8")).hexdigest()[:12]


def _staging_pattern(delivery_id: str) -> re.Pattern[str]:
    return re.compile(rf"{re.escape(_STAGING_PREFIX)}(\d+)-[0-9a-f]{{16}}-{_id_tag(delivery_id)}")


def _make_staging(store: Path, delivery_id: str) -> Path:
    """Private sibling ``.publishing-<pid>-<random>-<id hash>``; short whatever the id."""
    # Plain mkdir (not mkdtemp's 0o700) so the published directory keeps umask modes.
    while True:
        name = f"{_STAGING_PREFIX}{os.getpid()}-{secrets.token_hex(8)}-{_id_tag(delivery_id)}"
        staging = store / name
        try:
            staging.mkdir()
        except FileExistsError:
            continue
        return staging


def _clear_legacy_incomplete(directory: Path, delivery_id: str) -> None:
    """Make way for a publish when ``directory`` is not a published delivery.

    A directory with a manifest is published and immutable (never touched). One
    without is a crashed pre-staging publish only if it holds nothing but plain
    files the old publisher could write (plus OS litter); those are removed.
    Anything else is refused untouched.
    """
    refusal = ValueError(
        f"Delivery directory {delivery_id!r} exists but is not a published delivery "
        "(incomplete or unknown contents); refusing to modify it"
    )
    if directory.is_symlink() or not directory.is_dir():
        raise refusal
    if os.path.lexists(directory / "delivery-manifest.json"):
        raise ValueError(_already_published(delivery_id))
    entries = list(directory.iterdir())
    lookalikes = sorted(
        e.name for e in entries if _TEMP_LOOKALIKE.fullmatch(e.name) and not e.is_symlink()
    )
    if lookalikes:
        raise ValueError(
            f"Delivery directory {delivery_id!r} holds temporary-looking files "
            f"({', '.join(lookalikes)}) that cannot be proven to be publisher residue; "
            "refusing to modify it. Inspect and remove them manually, then retry"
        )
    for entry in entries:
        if _LEGACY_NAMES.fullmatch(entry.name) is None or entry.is_symlink() or not entry.is_file():
            raise refusal
    for entry in entries:
        entry.unlink()
    try:
        directory.rmdir()
    except OSError as exc:
        raise refusal from exc


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":  # directories cannot be opened for fsync on Windows
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _clear_stale_publishes(store: Path, delivery_id: str) -> None:
    """Remove staging directories left by crashed publishes of this id.

    Staging directories never block a publish; one is removed only when its
    owning process is gone (POSIX). Elsewhere, or for a live or unknown owner,
    it is left alone and ignored.
    """
    if os.name == "nt":  # no safe liveness probe: os.kill(pid, 0) would signal it
        return
    pattern = _staging_pattern(delivery_id)
    for entry in store.iterdir():
        match = pattern.fullmatch(entry.name)
        if match is None or entry.is_symlink() or not entry.is_dir():
            continue
        pid = int(match.group(1))
        if pid == os.getpid():
            continue
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            shutil.rmtree(entry, ignore_errors=True)
        except OSError:  # alive under another user, or unknown: leave it
            continue


class DeliveryReplay(NamedTuple):
    """A read-only replay of a published package and how fully it was re-verified.

    ``geojson_coordinates`` is ``"reproduced"`` when GeoJSON was re-rendered with
    the recorded coordinate operation and matched canonically (with exact
    non-coordinate metadata/structure and coordinates within 1e-12 deg to absorb
    cross-host libm/PROJ ULP rounding), ``"not_verified"`` when this host cannot
    instantiate or faithfully execute that operation (a domain/PROJ error, or a
    mismatch while a grid it names is not installed; only identity, operation
    presence and layer binding were checked; see ``findings``), and
    ``"not_applicable"`` when the package has no GeoJSON.
    """

    snapshot: DeliverySnapshot
    geojson_coordinates: Literal["reproduced", "not_verified", "not_applicable"]
    findings: tuple[str, ...]


_COORDINATES_NOT_VERIFIED = (
    "GeoJSON coordinates not re-verified: the recorded coordinate operation cannot be "
    "instantiated on this host (for example a missing grid); only identity, the "
    "recorded operation's presence and layer binding were checked"
)


_COORDINATES_HOST_LIMITED = (
    "GeoJSON coordinates not re-verified: the recorded coordinate operation cannot be "
    "executed faithfully on this host (for example a domain error or a grid it names is "
    "not installed); only identity, the recorded operation's presence and layer binding "
    "were checked"
)


class DeliveryReplayIncomplete(ValueError):
    """Replay succeeded but GeoJSON coordinates could not be re-verified on this host."""


def _load_package_artifact(path: Path) -> Any:
    """Load a package JSON artifact; too-deep nesting is a malformed package naming it."""
    try:
        return _load(path)
    except InvalidInputJson as exc:
        raise ValueError(
            f"Delivery artifact {path.name} is nested too deeply to load (malformed package)"
        ) from exc


def load_delivery(
    bundle: DashboardBundle,
    revision_dir: Path | str,
    directory: Path | str,
    *,
    allow_unverified_geojson: bool = False,
) -> DeliverySnapshot:
    """Replay a published package read-only and return its snapshot.

    Raises ``DeliveryReplayIncomplete`` when GeoJSON coordinates were not re-verified,
    unless ``allow_unverified_geojson`` is set. ``replay_delivery`` reports the depth.
    """
    replay = replay_delivery(bundle, revision_dir, directory)
    if replay.geojson_coordinates == "not_verified" and not allow_unverified_geojson:
        raise DeliveryReplayIncomplete("; ".join(replay.findings) or _COORDINATES_NOT_VERIFIED)
    return replay.snapshot


def replay_delivery(
    bundle: DashboardBundle, revision_dir: Path | str, directory: Path | str
) -> DeliveryReplay:
    """Replay a published package read-only and report how fully it was re-verified.

    A package artifact too deeply nested to load is a malformed package (ValueError), not
    an invocation input error.
    """
    try:
        return _replay_delivery(bundle, revision_dir, directory)
    except InvalidInputJson as exc:
        raise ValueError(
            "Delivery package artifact is nested too deeply to load (malformed package)"
        ) from exc


def _replay_delivery(
    bundle: DashboardBundle, revision_dir: Path | str, directory: Path | str
) -> DeliveryReplay:
    path = Path(directory)
    if path.is_symlink():
        raise ValueError("Unsafe delivery directory")
    manifest_path = path / "delivery-manifest.json"
    if not manifest_path.is_file():
        raise ValueError("Delivery publication incomplete")
    if manifest_path.is_symlink():
        raise ValueError("Unsafe delivery manifest")
    manifest = _load_package_artifact(manifest_path)
    manifest = DeliveryManifest.model_validate(manifest).model_dump(mode="json")
    for name, digest in manifest["artifacts"].items():
        if (
            not re.fullmatch(
                r"(?:(?:pending|snapshot|request|metrics|calls|revision-calls|full-source)\.json|drawing\.(?:svg|pdf|dxf|geojson))",
                name,
            )
            or (path / name).is_symlink()
        ):
            raise ValueError("Unsafe delivery artifact")
        if not (path / name).is_file():
            raise ValueError("Delivery publication incomplete: missing artifact")
        if hashlib.sha256((path / name).read_bytes()).hexdigest() != digest:
            raise ValueError("Delivery artifact hash mismatch")
    if not {
        "pending.json",
        "snapshot.json",
        "request.json",
        "metrics.json",
        "calls.json",
        "revision-calls.json",
    } <= set(manifest["artifacts"]):
        raise ValueError("Delivery manifest artifact inventory incomplete")
    request = DeliveryRequest.model_validate(_load_package_artifact(path / "request.json"))
    recorded = _load_package_artifact(path / "snapshot.json")
    if not isinstance(recorded, dict) or not isinstance(recorded.get("omissions"), list):
        raise ValueError("Delivery snapshot artifact is malformed")
    # Replay with the exporter that published the package (recorded in the manifest),
    # accepting its recorded GeoJSON area-of-use omissions: they depend on the
    # publishing host's PROJ grids/operations and are never recomputed here.
    fresh, _ = _prepare(
        bundle,
        revision_dir,
        request,
        exporter_version=str(manifest["exporter_version"]),
        recorded_omissions=[DeliveryOmission.model_validate(o) for o in recorded["omissions"]],
        recorded_software_versions=recorded.get("software_versions"),
    )
    if canonical_sha256(fresh.model_dump(mode="json")) != manifest.get("snapshot_sha256"):
        raise ValueError("Delivery snapshot identity mismatch")
    if (
        manifest["request_sha256"] != fresh.request_sha256
        or manifest["revision_sha256"] != fresh.revision_sha256
        or manifest["exporter_version"] != fresh.exporter_version
        or manifest["omissions"] != [o.model_dump(mode="json") for o in fresh.omissions]
    ):
        raise ValueError("Delivery manifest identity or omission policy mismatch")
    expected = _components(bundle, fresh, render_geojson=False)
    geojson = "geojson" in fresh.request.formats and not _geojson_omitted(fresh)
    if set(expected) | ({"drawing.geojson"} if geojson else set()) != set(manifest["artifacts"]):
        raise ValueError("Delivery artifact inventory mismatch")
    for name, content in expected.items():
        if (path / name).read_bytes() != content:
            raise ValueError("Delivery artifact differs from fresh replay")
    if not geojson:
        return DeliveryReplay(fresh, "not_applicable", ())
    recorded_geojson = (path / "drawing.geojson").read_bytes()
    recorded_projection = _check_recorded_geojson(recorded_geojson, fresh)
    # Re-render with the operation recorded at publish. It is never re-selected
    # here, so the replay host's grids/area of use cannot change the omissions.
    area = _recorded_area(bundle, fresh, recorded_projection)
    if area is None:
        return DeliveryReplay(fresh, "not_verified", (_COORDINATES_NOT_VERIFIED,))
    from .webmap_projection import WebMapUnavailable, _projection_dependencies

    pyproj, _ = _projection_dependencies()
    try:
        rendered = canonical_json(_geojson(bundle, fresh, area)).encode("utf-8")
    except (WebMapUnavailable, pyproj.exceptions.ProjError):
        # The operation built but cannot run here (domain error, grid failure):
        # a host capability limit, not evidence that the artifact changed.
        return DeliveryReplay(fresh, "not_verified", (_COORDINATES_HOST_LIMITED,))
    if rendered != recorded_geojson and not _geojson_matches_within_tolerance(
        parse_json(rendered), recorded_geojson
    ):
        # A grid the recorded operation names but this host lacks can make PROJ
        # pass points through unchanged (optional ``@grid``), so a mismatch is
        # tampering only when the operation is fully usable here.
        if not _grids_installed(pyproj, recorded_projection["pipeline"]):
            return DeliveryReplay(fresh, "not_verified", (_COORDINATES_HOST_LIMITED,))
        raise ValueError("Delivery artifact differs from fresh replay")
    return DeliveryReplay(fresh, "reproduced", ())
