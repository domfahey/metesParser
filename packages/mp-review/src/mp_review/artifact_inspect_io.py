"""Shared constants, safe bounded reading, manifest loading, and node helpers for inspection."""

from __future__ import annotations

import csv
import hashlib
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .json_input import InvalidInputJson, parse_json
from .source_handoff import _json_object

STAGES = (
    "convert",
    "extract",
    "verify",
    "review",
    "plot",
    "dashboard",
    "render-map",
    "compare-descriptions",
)
KNOWN = (
    "source-acquisition.json",
    "description-selection.json",
    "review-manifest.json",
    "audit.json",
    "plot-manifest.json",
    "stage-manifest.json",
    "web-map-manifest.json",
    "composition-manifest.json",
    "diagnostics-manifest.json",
    "comparison-manifest.json",
)
LIMITATIONS = (
    "Artifact usability and identity do not establish source-reading accuracy, legal validity, or canonical verification.",
    "Discovery is limited to known root files and recognized manifests in immediate child directories; unrelated folders and sibling bundles are not adopted.",
    "Declared IDs and hashes establish dependencies; filenames and timestamps do not. Same-byte occurrences may remain ambiguous.",
    "Pure replay does not write outputs, invoke providers, reproject maps, or grant verified-export eligibility.",
)


_STATUS_RANK = {
    "present_valid": 0,
    "unverifiable": 1,
    "missing": 2,
    "stale": 3,
    "blocked": 4,
    "invalid": 5,
}


def _escalate_status(node: dict[str, Any], status: str) -> None:
    if _STATUS_RANK[status] > _STATUS_RANK[node["status"]]:
        node["status"] = status


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class _Issue(Exception):
    def __init__(
        self, code: str, message: str, status: str = "invalid", path: str | None = None
    ) -> None:
        super().__init__(message)
        self.code, self.message, self.status, self.path = code, message, status, path


class _InspectorBase:
    """Bounded read-only path, JSON, hash, and node-issue tracking base."""

    def __init__(self, root: Path, requested: str) -> None:
        self.root, self.requested = root, requested
        self.artifacts: list[dict[str, Any]] = []
        self.contexts: dict[str, Any] = {}

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def reference(self, directory: Path, reference: Any) -> Path:
        if (
            not isinstance(reference, str)
            or not reference
            or "\\" in reference
            or ":" in reference
            or "\x00" in reference
        ):
            raise _Issue(
                "unsafe_path",
                "Declared reference is not a confined relative path.",
                path=str(reference),
            )
        value = Path(reference)
        if value.is_absolute() or any(part in {"", ".", ".."} for part in reference.split("/")):
            raise _Issue(
                "unsafe_path",
                "Absolute, traversal, and ambiguous references are unsupported.",
                path=reference,
            )
        return directory / value

    def read(self, path: Path) -> bytes:
        try:
            parts = path.relative_to(self.root).parts
        except ValueError:
            raise _Issue(
                "unsafe_path", "Reference escapes the explicit bundle root.", path=str(path)
            ) from None
        current = self.root
        for part in parts:
            current /= part
            if part in {".", ".."} or current.is_symlink():
                raise _Issue(
                    "unsafe_path",
                    "Symlink or traversal components below the root are unsupported.",
                    path=self.relative(path),
                )
        try:
            return path.read_bytes()
        except FileNotFoundError:
            raise _Issue(
                "missing_artifact", "Declared artifact is missing.", "missing", self.relative(path)
            ) from None
        except OSError:
            raise _Issue(
                "unreadable_artifact",
                "Declared artifact could not be read.",
                "unverifiable",
                self.relative(path),
            ) from None

    def load(self, path: Path) -> Any:
        try:
            value = parse_json(
                self.read(path).decode("utf-8-sig"),
                object_pairs_hook=_json_object,
                parse_constant=lambda x: (_ for _ in ()).throw(ValueError("Nonfinite JSON")),
            )
            return value
        except (ValueError, UnicodeDecodeError, RecursionError, InvalidInputJson):
            raise _Issue(
                "invalid_json",
                "Artifact must contain strict UTF-8 JSON without duplicate keys.",
                path=self.relative(path),
            ) from None

    def node(self, kind: str, stage: str, path: Path, *, suffix: str = "") -> dict[str, Any]:
        node: dict[str, Any] = {
            "id": f"{kind}:{self.relative(path)}{suffix}",
            "kind": kind,
            "stage": stage,
            "path": self.relative(path),
            "status": "present_valid",
            "local_status": "present_valid",
            "dependency_ids": [],
            "reasons": [],
            "identities": {},
            "recorded_canonical_status": None,
            "limitations": [],
        }
        self.artifacts.append(node)
        return node

    def issue(
        self,
        node: dict[str, Any],
        code: str,
        message: str,
        status: str = "invalid",
        path: str | None = None,
        dependency_id: str | None = None,
    ) -> None:
        node["reasons"].append(
            {"code": code, "message": message, "path": path, "dependency_id": dependency_id}
        )
        if _STATUS_RANK[status] > _STATUS_RANK[node["local_status"]]:
            node["local_status"] = status
        _escalate_status(node, status)

    def run(self, node: dict[str, Any], operation: Callable[[], object]) -> None:
        try:
            operation()
        except _Issue as exc:
            self.issue(node, exc.code, exc.message, exc.status, exc.path)
        except (ValueError, TypeError, KeyError, ArithmeticError, csv.Error):
            self.issue(
                node,
                "invalid_provenance",
                "Schema, deterministic calculation, or provenance validation failed.",
            )

    def manifest(self, path: Path) -> dict[str, Any]:
        value = self.load(path)
        if not isinstance(value, dict):
            raise _Issue(
                "invalid_manifest", "Manifest must be an object.", path=self.relative(path)
            )
        if value.get("schema_version") != "1.0":
            raise _Issue(
                "unknown_schema_version",
                "Manifest schema version is unsupported.",
                path=self.relative(path),
            )
        return value

    def check_hash(
        self,
        node: dict[str, Any],
        path: Path,
        expected: Any,
        *,
        code: str = "artifact_hash_mismatch",
    ) -> bytes:
        raw = self.read(path)
        if expected is None:
            self.issue(
                node,
                "hash_unavailable",
                "Identity was not recorded.",
                "unverifiable",
                self.relative(path),
            )
        elif not isinstance(expected, str) or re.fullmatch(r"[a-f0-9]{64}", expected) is None:
            self.issue(
                node, "invalid_hash", "Declared SHA-256 is malformed.", path=self.relative(path)
            )
        elif _sha(raw) != expected:
            self.issue(
                node,
                code,
                "Retained bytes differ from their declared identity.",
                "stale",
                self.relative(path),
            )
        return raw
