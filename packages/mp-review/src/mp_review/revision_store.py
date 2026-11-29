"""Immutable atomic revision storage, manifest verification, and lineage replay."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mp_models import canonical_json, canonical_sha256
from mp_models.dashboard import DashboardBundle
from mp_models.revisions import DashboardRevision, PreparedRevision, RevisionManifest

from .json_input import parse_json
from .path_safety import read_safe_bytes, require_safe_dir
from .relative import _invalid_number, _unique_object
from .revision_import import _parse_revision_envelope, import_revision


def _write_once(path: Path, content: bytes) -> None:
    """Atomic no-replace link, with exact-content retry and durable directory entries."""
    if path.is_symlink():
        raise ValueError("Symlink revision artifact refused")
    if path.exists():
        if path.read_bytes() != content:
            raise ValueError(f"Immutable revision artifact conflict: {path.name}")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes() != content:
                raise ValueError(f"Immutable revision artifact conflict: {path.name}") from None
        descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)


def _revision_payload(revision: DashboardRevision) -> dict[str, Any]:
    payload = revision.model_dump(mode="json")
    if revision.schema_version in {"1.0", "1.1"}:
        payload.pop("corridors", None)
    return payload


def _prepared_revision_payload(prepared: PreparedRevision) -> dict[str, Any]:
    payload = prepared.model_dump(mode="json")
    if prepared.revision.schema_version in {"1.0", "1.1"}:
        payload.pop("corridor_results", None)
        payload["revision"].pop("corridors", None)
    return payload


def _artifacts(bundle: DashboardBundle, prepared: PreparedRevision) -> dict[str, Any]:
    revision_payload = _revision_payload(prepared.revision)
    artifacts = {
        "pending.json": {
            "revision_id": prepared.revision.id,
            "generation": prepared.revision.generation,
            "revision_hash": canonical_sha256(revision_payload),
            "revision": revision_payload,
        },
        "revision.json": revision_payload,
        "prepared-revision.json": _prepared_revision_payload(prepared),
    }
    if prepared.revision.schema_version == "1.2":
        results = {item.id: item for item in prepared.corridor_results}
        artifacts["corridors.json"] = {
            "revision_id": prepared.revision.id,
            "generation": prepared.revision.generation,
            "corridors": [
                {
                    "id": item.id,
                    "action": item.action,
                    "raw_request_json": item.raw_request_json,
                    "prepared": results[item.id].model_dump(mode="json")
                    if item.id in results
                    else None,
                }
                for item in prepared.revision.corridors
            ],
        }
    for tract in prepared.revision.tracts:
        artifacts[f"tract-{tract.occurrence_id}.json"] = {
            "tract": tract.model_dump(mode="json"),
            "edits": [
                e.model_dump(mode="json")
                for e in prepared.revision.edits
                if e.occurrence_id == tract.occurrence_id
            ],
        }
    if prepared.revision.kind == "source_correction":
        artifacts["correction-evidence.json"] = {
            "schema_version": "1.0",
            "kind": "supplied-correction-excerpts",
            "baseline": prepared.revision.baseline.model_dump(mode="json"),
            "revision_id": prepared.revision.id,
            "source_review_status": "unreviewed",
            "state": prepared.state,
            "changes": [c.model_dump(mode="json") for c in prepared.source_changes],
        }
        revised = []
        for call in prepared.prepared_calls:
            if call.removed:
                continue
            data = (
                dict(call.original_source)
                if call.original_source
                else {
                    "id": call.id,
                    "occurrence_id": call.occurrence_id,
                    "page_id": call.page_id,
                    "quote": call.quote or "",
                    "reading_status": "uncertain",
                    "reading_note": "Supplied transcription correction; source review required",
                }
            )
            data.update(call=call.call.model_dump(mode="json") if call.call else None)
            if call.source_status == "source_correction":
                data.update(
                    quote=call.quote or "",
                    page_id=call.page_id,
                    reading_status="uncertain",
                    reading_note="Supplied transcription correction; source review required",
                )
            revised.append(data)
        artifacts["source-calls.json"] = {
            "revision_id": prepared.revision.id,
            "canonical_verification": "not_requested",
            "state": prepared.state,
            "original_calls": [c.model_dump(mode="json") for c in bundle.calls],
            "revised_calls": revised if prepared.state == "parsed" else None,
            "prepared_calls": [c.model_dump(mode="json") for c in prepared.prepared_calls],
            "source_review_status": "unreviewed",
            "baseline": prepared.revision.baseline.model_dump(mode="json"),
        }
    return artifacts


def publish_revision(
    bundle: DashboardBundle,
    payload: DashboardRevision | dict[str, Any] | str | bytes,
    output_dir: Path | str,
    *,
    expected_revision_id: str | None = None,
    expected_generation: int | None = None,
    _parse_envelope_fn: Callable[..., DashboardRevision] | None = None,
    _import_fn: Callable[..., PreparedRevision] | None = None,
    _load_fn: Callable[..., PreparedRevision] | None = None,
    _write_once_fn: Callable[[Path, bytes], None] | None = None,
) -> dict[str, Any]:
    """Publish an immutable revision; failed/incomplete attempts can retry exact input."""
    parse_envelope = _parse_envelope_fn or _parse_revision_envelope
    import_fn = _import_fn or import_revision
    write_once = _write_once_fn or _write_once
    result: dict[str, Any] = {
        "schema_version": "1.0",
        "operation": "save-revision",
        "status": "error",
        "save_state": "failed",
        "errors": [],
        "artifacts": {},
    }
    try:
        # Validate envelope, root safety, and parent before creating directories or running replay once.
        revision = parse_envelope(
            bundle,
            payload,
            expected_revision_id=expected_revision_id,
            expected_generation=expected_generation,
        )
        result.update(revision_id=revision.id, generation=revision.generation)
        root = Path(output_dir)
        if root.is_symlink():
            raise ValueError("Revision store must not be a symlink")
        if revision.parent_revision_id:
            if _load_fn is not None:
                parent = _load_fn(bundle, root / revision.parent_revision_id)
            else:
                parent = load_revision(
                    bundle, root / revision.parent_revision_id, _import_fn=import_fn
                )
        else:
            parent = None
        prepared = import_fn(
            bundle,
            revision,
            expected_revision_id=expected_revision_id,
            expected_generation=expected_generation,
            last_valid=parent,
        )
        directory = root / revision.id
        if directory.is_symlink():
            raise ValueError("Revision directory must not be a symlink")
        root.mkdir(parents=True, exist_ok=True)
        directory.mkdir(exist_ok=True)
        write_once(
            directory / "pending.json",
            canonical_json(
                {
                    "revision_id": revision.id,
                    "generation": revision.generation,
                    "revision_hash": canonical_sha256(_revision_payload(revision)),
                    "revision": _revision_payload(revision),
                }
            ).encode("utf-8"),
        )
        artifacts = _artifacts(bundle, prepared)
        hashes = {}
        for name, data in artifacts.items():
            content = canonical_json(data).encode("utf-8")
            write_once(directory / name, content)
            hashes[name] = hashlib.sha256(content).hexdigest()
        manifest = {
            "schema_version": "1.0",
            "save_state": "published",
            "revision_id": revision.id,
            "generation": revision.generation,
            "baseline": revision.baseline.model_dump(mode="json"),
            "revision_hash": canonical_sha256(_revision_payload(revision)),
            "artifacts": hashes,
        }
        write_once(directory / "manifest.json", canonical_json(manifest).encode("utf-8"))
        result.update(
            status="needs_review",
            save_state="published",
            state=prepared.state,
            manifest=str(directory / "manifest.json"),
            artifacts={name: str(directory / name) for name in hashes},
            draft_errors=[e.model_dump(mode="json") for e in prepared.errors],
            exportable=False,
            canonical_status_changed=False,
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        result["errors"].append(str(exc))
    return result


def load_revision_with_bytes(
    bundle: DashboardBundle,
    directory: Path | str,
    *,
    _visited: frozenset[str] = frozenset(),
    _import_fn: Callable[..., PreparedRevision] | None = None,
) -> tuple[PreparedRevision, bytes, bytes]:
    """Require a complete manifest, replay from baseline, and return validated raw bytes."""
    import_fn = _import_fn or import_revision
    try:
        path = require_safe_dir(Path(directory), label="Revision directory")
    except ValueError as exc:
        raise ValueError("Revision directory unavailable or unsafe") from exc
    manifest_path = path / "manifest.json"
    if not manifest_path.is_symlink() and not manifest_path.exists():
        raise ValueError("Revision publication incomplete: manifest is missing")
    try:
        manifest_bytes = read_safe_bytes(manifest_path, label="Revision manifest", root=path)
    except ValueError as exc:
        raise ValueError("Unsafe revision manifest") from exc
    manifest_obj = parse_json(
        manifest_bytes, object_pairs_hook=_unique_object, parse_constant=_invalid_number
    )
    try:
        manifest = RevisionManifest.model_validate(manifest_obj).model_dump(mode="json")
    except ValueError as exc:
        raise ValueError("Malformed revision manifest schema") from exc
    if "revision.json" not in manifest["artifacts"]:
        raise ValueError("Revision manifest is missing revision.json")
    raw_artifacts: dict[str, bytes] = {}
    for name, digest in manifest["artifacts"].items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]*\.json", name):
            raise ValueError("Unsafe revision artifact name")
        artifact = path / name
        if not artifact.is_symlink() and not artifact.exists():
            raise ValueError("Revision publication incomplete or unsafe artifact")
        try:
            content = read_safe_bytes(artifact, label="Revision artifact", root=path)
        except ValueError as exc:
            raise ValueError("Revision publication incomplete or unsafe artifact") from exc
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("Revision artifact hash mismatch")
        raw_artifacts[name] = content
    revision = DashboardRevision.model_validate(
        parse_json(
            raw_artifacts["revision.json"],
            object_pairs_hook=_unique_object,
            parse_constant=_invalid_number,
        )
    )
    if (
        revision.id != manifest["revision_id"]
        or revision.generation != manifest["generation"]
        or revision.baseline.model_dump(mode="json") != manifest["baseline"]
        or canonical_sha256(_revision_payload(revision)) != manifest["revision_hash"]
    ):
        raise ValueError("Revision manifest identity/hash mismatch")
    if revision.id in _visited or len(_visited) > 100:
        raise ValueError("Revision parent cycle or excessive chain")
    parent = None
    if revision.parent_revision_id:
        parent = load_revision(
            bundle,
            path.parent / revision.parent_revision_id,
            _visited=_visited | {revision.id},
            _import_fn=import_fn,
        )
    fresh = import_fn(bundle, revision, last_valid=parent)
    expected = _artifacts(bundle, fresh)
    if set(expected) != set(manifest["artifacts"]):
        raise ValueError("Revision manifest artifact inventory mismatch")
    for name, data in expected.items():
        if canonical_json(data).encode("utf-8") != raw_artifacts[name]:
            raise ValueError("Revision artifact differs from fresh deterministic replay")
    return fresh, raw_artifacts["revision.json"], manifest_bytes


def load_revision(
    bundle: DashboardBundle,
    directory: Path | str,
    *,
    _visited: frozenset[str] = frozenset(),
    _import_fn: Callable[..., PreparedRevision] | None = None,
) -> PreparedRevision:
    """Require a complete manifest and replay every artifact from the baseline."""
    fresh, _, _ = load_revision_with_bytes(
        bundle, directory, _visited=_visited, _import_fn=_import_fn
    )
    return fresh
