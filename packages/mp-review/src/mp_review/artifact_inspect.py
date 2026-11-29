"""Bounded, read-only inventory and conditional resume guidance.

No workflow executor lives here. Hashes establish declared lineage; pure engine
replay establishes deterministic usability. Neither establishes source accuracy.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mp_models.artifact_inspection import ArtifactInspection

from .artifact_inspect_bundles import (
    inspect_composition,
    inspect_dashboard,
    inspect_online_map,
)
from .artifact_inspect_io import (
    _STATUS_RANK as _STATUS_RANK,
)
from .artifact_inspect_io import (
    KNOWN as KNOWN,
)
from .artifact_inspect_io import (
    LIMITATIONS as LIMITATIONS,
)
from .artifact_inspect_io import (
    STAGES as STAGES,
)
from .artifact_inspect_io import (
    _escalate_status as _escalate_status,
)
from .artifact_inspect_io import (
    _InspectorBase,
)
from .artifact_inspect_io import (
    _Issue as _Issue,
)
from .artifact_inspect_io import (
    _sha as _sha,
)
from .artifact_inspect_stages import (
    apply_source_findings,
    inspect_comparison,
    inspect_diagnostics,
    inspect_direct_inputs,
    inspect_plot,
    inspect_review,
    inspect_source_records,
)

__all__ = [
    "KNOWN",
    "LIMITATIONS",
    "STAGES",
    "inspect_artifacts",
]


class _Inspector(_InspectorBase):
    """Graph linking, stage summarization, and read-only bundle inspection coordinator."""

    def source_records(self, directories: list[Path]) -> None:
        inspect_source_records(self, directories)

    def source_findings(self, node: dict[str, Any], result: dict[str, Any]) -> None:
        apply_source_findings(self, node, result)

    def review(self, directory: Path) -> None:
        inspect_review(self, directory)

    def plot(self, directory: Path) -> None:
        inspect_plot(self, directory)

    def diagnostics(self, directory: Path) -> None:
        inspect_diagnostics(self, directory)

    def dashboard(self, directory: Path) -> None:
        inspect_dashboard(self, directory)

    def direct_inputs(self) -> None:
        inspect_direct_inputs(self)

    def online_map(self, directory: Path) -> None:
        inspect_online_map(self, directory)

    def composition(self, directory: Path) -> None:
        inspect_composition(self, directory)

    def comparison(self, directory: Path) -> None:
        inspect_comparison(self, directory)

    def link(self) -> None:
        selections = [
            a
            for a in self.artifacts
            if a["kind"] == "selection" and a["identities"].get("selected_sha256") is not None
        ]
        reviews = [a for a in self.artifacts if a["kind"] == "review"]
        acquisitions = [a for a in self.artifacts if a["kind"] == "acquisition"]
        for node in self.artifacts:
            refs = node["identities"].get("source_refs", [])
            for reference in refs:
                source_id = reference.get("source_id")
                source_hash = reference.get("source_sha256")
                if source_hash is None:
                    node["limitations"].append(
                        "An explicit source reference has no byte identity; its full document lineage remains unproven."
                    )
                    continue
                matches = [
                    a
                    for a in acquisitions
                    if a["identities"].get("source_sha256s", {}).get(source_id) == source_hash
                ]
                if len(matches) == 1:
                    parent = matches[0]
                    node["dependency_ids"] = list(
                        dict.fromkeys((*node["dependency_ids"], parent["id"]))
                    )
                    occurrence = reference.get("occurrence_id")
                    occurrences = (
                        [
                            s
                            for s in selections
                            if s["identities"].get("candidate_id") == occurrence
                            and parent["id"] in s["dependency_ids"]
                        ]
                        if occurrence is not None
                        else []
                    )
                    if len(occurrences) == 1:
                        node["dependency_ids"] = list(
                            dict.fromkeys((*node["dependency_ids"], occurrences[0]["id"]))
                        )
                elif len(matches) > 1:
                    _escalate_status(node, "unverifiable")
                    node["reasons"].append(
                        {
                            "code": "ambiguous_source_occurrence",
                            "message": "Source ID/hash matches multiple acquisitions; no occurrence was guessed.",
                            "path": None,
                            "dependency_id": None,
                        }
                    )
                elif acquisitions:
                    _escalate_status(node, "unverifiable")
                    node["reasons"].append(
                        {
                            "code": "unlinked_source_identity",
                            "message": "Explicit source reference has no matching acquisition identity.",
                            "path": None,
                            "dependency_id": None,
                        }
                    )
        for node in self.artifacts:
            if node["kind"] not in {"review", "plot"}:
                continue
            identity = node["identities"].get("input_sha256")
            if identity is None:
                continue
            matches = [a for a in selections if a["identities"]["selected_sha256"] == identity]
            if not matches and node["kind"] == "plot":
                matches = [a for a in reviews if a["identities"].get("calls_sha256") == identity]
            if len(matches) == 1:
                node["dependency_ids"] = [matches[0]["id"]]
            elif len(matches) > 1:
                # Keep local usability intact while refusing an occurrence assignment.
                _escalate_status(node, "unverifiable")
                node["reasons"].append(
                    {
                        "code": "ambiguous_source_occurrence",
                        "message": "Declared byte identity matches multiple occurrences; no source was selected by filename or timestamp.",
                        "path": None,
                        "dependency_id": None,
                    }
                )
            elif selections and node["identities"].get("input_kind") == "text":
                _escalate_status(node, "unverifiable")
                node["reasons"].append(
                    {
                        "code": "unlinked_source_occurrence",
                        "message": "Retained text is individually usable, but no current selection identity establishes its document lineage.",
                        "path": None,
                        "dependency_id": None,
                    }
                )
        plots = [a for a in self.artifacts if a["kind"] == "plot"]
        for node in self.artifacts:
            if node["kind"] == "online_map" and node["identities"].get("input_sha256") is not None:
                compositions = [
                    a
                    for a in self.artifacts
                    if a["kind"] == "composition"
                    and a["identities"].get("output_sha256") == node["identities"]["input_sha256"]
                ]
                if len(compositions) == 1:
                    node["dependency_ids"] = list(
                        dict.fromkeys((*node["dependency_ids"], compositions[0]["id"]))
                    )
                    continue
            for dependency in node["identities"].get("plot_dependencies", []):
                matches = [
                    a
                    for a in plots
                    if all(a["identities"].get(key) == value for key, value in dependency.items())
                ]
                if len(matches) == 1:
                    node["dependency_ids"] = list(
                        dict.fromkeys((*node["dependency_ids"], matches[0]["id"]))
                    )
                elif len(matches) > 1:
                    _escalate_status(node, "unverifiable")
                    node["reasons"].append(
                        {
                            "code": "ambiguous_plot_identity",
                            "message": "More than one retained plot matches the declared geometry/input identity; no occurrence was selected.",
                            "path": None,
                            "dependency_id": None,
                        }
                    )
        by_id = {a["id"]: a for a in self.artifacts}
        for _ in range(len(self.artifacts)):
            changed = False
            for node in self.artifacts:
                for dependency_id in node["dependency_ids"]:
                    dependency = by_id[dependency_id]
                    if dependency["status"] in {"stale", "invalid", "missing", "blocked"} and node[
                        "status"
                    ] in {"present_valid", "unverifiable"}:
                        _escalate_status(node, "blocked")
                        node["reasons"].append(
                            {
                                "code": "upstream_invalid",
                                "message": "A declared dependency is unavailable or changed; local artifact replay does not validate the full chain.",
                                "path": dependency["path"],
                                "dependency_id": dependency_id,
                            }
                        )
                        changed = True
                    elif (
                        dependency["status"] == "unverifiable" and node["status"] == "present_valid"
                    ):
                        _escalate_status(node, "unverifiable")
                        node["reasons"].append(
                            {
                                "code": "upstream_unverifiable",
                                "message": "Local artifact is usable, but a declared dependency has unavailable identity.",
                                "path": dependency["path"],
                                "dependency_id": dependency_id,
                            }
                        )
                        changed = True
            if not changed:
                break

    def finish(self) -> dict[str, Any]:
        self.link()
        destination_kinds = {
            "convert": {"acquisition"},
            "extract": {"selection"},
            "verify": {"review", "dashboard_calculations"},
            "review": {"review", "review_display"},
            "plot": {"plot", "plot_display", "dashboard_plot"},
            "dashboard": {"dashboard"},
            "render-map": {"online_map"},
            "compare-descriptions": {"comparison"},
        }
        seeds = [n for n in self.artifacts if n["kind"] in destination_kinds[self.requested]]
        reachable = {n["id"] for n in seeds}
        by_id = {n["id"]: n for n in self.artifacts}
        frontier = list(reachable)
        while frontier:
            for parent in by_id[frontier.pop()]["dependency_ids"]:
                if parent not in reachable:
                    reachable.add(parent)
                    frontier.append(parent)
        if not seeds and self.requested in {"verify", "review", "plot", "extract"}:
            alternatives = [n for n in self.artifacts if n["kind"] == "selection"] or [
                n for n in self.artifacts if n["kind"] == "acquisition"
            ]
            for node in alternatives:
                reachable.add(node["id"])
                reachable.update(node["dependency_ids"])
        stages: list[dict[str, Any]] = []
        for stage in STAGES:
            members = [
                n
                for n in self.artifacts
                if n["id"] in reachable
                and (
                    n["stage"] == stage
                    or stage == "verify"
                    and self.requested == "verify"
                    and n["kind"] == "review"
                )
            ]
            if not members:
                status = "missing" if stage == self.requested else "not_requested"
            else:
                status = next(
                    (
                        state
                        for state in ("invalid", "stale", "blocked", "unverifiable", "missing")
                        if any(n["status"] == state for n in members)
                    ),
                    "present_valid",
                )
            member_ids = {n["id"] for n in members}
            dependency_ids = list(
                dict.fromkeys(
                    dependency
                    for node in members
                    for dependency in node["dependency_ids"]
                    if dependency not in member_ids
                )
            )
            reasons = []
            seen_reasons = set()
            for node in members:
                for reason in node["reasons"]:
                    if (
                        reason["code"] == "upstream_invalid"
                        and reason["dependency_id"] in member_ids
                    ):
                        continue  # Derived from a producer already summarized in this stage.
                    attributed = {**reason, "artifact_id": node["id"]}
                    identity = json.dumps(attributed, sort_keys=True)
                    if identity not in seen_reasons:
                        reasons.append(attributed)
                        seen_reasons.add(identity)
            if not members and status == "missing":
                reasons.append(
                    {
                        "code": "requested_stage_missing",
                        "message": "No recognized artifact is available for the requested destination.",
                        "path": None,
                        "dependency_id": None,
                        "artifact_id": None,
                    }
                )
            stages.append(
                {
                    "stage": stage,
                    "status": status,
                    "artifact_ids": [n["id"] for n in members],
                    "dependency_ids": dependency_ids,
                    "reasons": reasons,
                }
            )
        relevant_bad = [s for s in stages if s["status"] not in {"present_valid", "not_requested"}]
        # Choose an actual failing prerequisite before its blocked descendants.
        # Enum order is only a stable tie-break between independent root causes.
        bad_artifact_ids = {
            node["id"]
            for node in self.artifacts
            if node["id"] in reachable and node["status"] != "present_valid"
        }
        causal_artifact_ids = {
            node["id"]
            for node in self.artifacts
            if node["id"] in bad_artifact_ids
            and not any(dependency in bad_artifact_ids for dependency in node["dependency_ids"])
        }
        earliest = next(
            (
                stage["stage"]
                for stage in relevant_bad
                if causal_artifact_ids.intersection(stage["artifact_ids"])
            ),
            relevant_bad[0]["stage"] if relevant_bad else None,
        )
        required = []
        recommendations = []
        if earliest is not None:
            command = self.command(earliest)
            descriptions = {
                "convert": "Original source and actual native-reading request, transcript, page declarations, and uncertainties.",
                "extract": "A uniquely identified acquisition/transcript and verbatim selected spans with uncertainty carry-forward.",
                "verify": "Unambiguous structured calls or a replayable review input and its recorded options.",
                "review": "A uniquely identified current isolated description or supplied structured-call input.",
                "plot": "Explicit supported plot input or isolated text, with current source identity.",
                "dashboard": "A validated DashboardBundle with explicit source ledger, calculations, and optional map evidence.",
                "render-map": "Validated standalone map or dashboard geometry, explicit scene/placement, and token-free WebMapRequest.",
                "compare-descriptions": "An explicit identity-bound comparison request for the two intended descriptions.",
            }
            required = [descriptions[earliest]]
            if earliest == "compare-descriptions":
                dashboard_inputs = list(
                    dict.fromkeys(
                        node["identities"]["dashboard_input_path"]
                        for node in self.artifacts
                        if node["id"] in reachable
                        and node["kind"] == "comparison"
                        and node["identities"].get("dashboard_input_path")
                    )
                )
                if dashboard_inputs:
                    required = [
                        f"Retained DashboardBundle {path} with valid source-owned description_comparison_specs; regenerate using the dashboard producer into a new output directory. This integrated stage retains no standalone ComparisonRequest."
                        for path in dashboard_inputs
                    ]
            recommendations.append(
                {
                    "stage": earliest,
                    "reason": "Resume at the earliest unavailable or invalid declared dependency for the requested destination.",
                    "command": command,
                }
            )
        return ArtifactInspection.model_validate(
            {
                "bundle_root": str(self.root),
                "requested_stage": self.requested,
                "artifacts": self.artifacts,
                "stages": stages,
                "earliest_invalid_stage": earliest,
                "required_inputs": required,
                "recommendations": recommendations,
                "limitations": LIMITATIONS,
            }
        ).model_dump(mode="json")

    def command(self, stage: str) -> dict[str, Any] | None:
        if any(
            n["status"] != "present_valid"
            and any(r["code"].startswith("ambiguous_") for r in n["reasons"])
            for n in self.artifacts
            if n["kind"] in {"review", "plot", "comparison", "online_map"}
        ):
            return None
        available = [
            a for a in self.artifacts if a["kind"] == "selection" and a["status"] == "present_valid"
        ]
        if len(available) > 1:
            return None
        inputs = [
            self.root / a["identities"]["selected_text_path"]
            for a in available
            if a["identities"].get("selected_text_path")
        ]
        if not inputs:
            inputs = [
                self.root / a["identities"]["input_path"]
                for a in self.artifacts
                if a["kind"] == "direct_input" and a["status"] == "present_valid"
            ]
        if not inputs:
            inputs = [
                self.root / a["identities"]["input_path"]
                for a in self.artifacts
                if a["kind"] == "review"
                and a["identities"].get("input_path")
                and a["local_status"] in {"present_valid", "stale", "invalid"}
                and Path(a["identities"]["input_path"]).suffix.lower()
                in (
                    {"text": {".txt", ".md"}, "json": {".json"}, "csv": {".csv"}}.get(
                        a["identities"].get("input_kind"), set()
                    )
                )
            ]
        if stage not in {"review", "verify", "plot"} or len(set(inputs)) != 1:
            return None
        source = inputs[0]
        actual_stage = (
            "review"
            if stage == "verify" and source.suffix.lower() not in {".csv", ".json"}
            else stage
        )
        output = self.root / f"{actual_stage}-next"
        suffix = 2
        while output.exists() or output.is_symlink():
            output = self.root / f"{actual_stage}-next-{suffix}"
            suffix += 1
        arguments = [actual_stage, str(source), "--output-dir", str(output)]
        if stage == "plot" and source.suffix.lower() in {".txt", ".md"}:
            arguments.extend(("--input-format", "text"))
        return {"program": "metes-review", "arguments": arguments}


def inspect_artifacts(root: Path, *, requested_stage: str) -> dict[str, Any]:
    """Inspect a bounded explicit bundle without writes, execution, or provider calls."""
    error_base: dict[str, Any] = {
        "schema_version": "1.0",
        "operation": "inspect-artifacts",
        "status": "error",
        "bundle_root": str(root),
        "requested_stage": requested_stage,
        "artifacts": [],
        "stages": [],
        "earliest_invalid_stage": None,
        "required_inputs": [],
        "recommendations": [],
        "limitations": list(LIMITATIONS),
        "errors": [],
    }
    if requested_stage not in STAGES:
        error_base["errors"] = [
            {
                "code": "invalid_requested_stage",
                "message": "Requested stage is unsupported.",
                "path": None,
                "dependency_id": None,
            }
        ]
        return error_base
    try:
        root = Path(root).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Bundle root is not a directory")
        children = sorted(root.iterdir())
    except (OSError, ValueError, RuntimeError):
        error_base["errors"] = [
            {
                "code": "invalid_bundle_root",
                "message": "Bundle root must be an existing readable directory.",
                "path": str(root),
                "dependency_id": None,
            }
        ]
        return error_base
    inspector = _Inspector(root, requested_stage)
    directories = [root]
    for child in children:
        if (
            not child.is_symlink()
            and child.is_dir()
            and any((child / name).exists() or (child / name).is_symlink() for name in KNOWN)
        ):
            directories.append(child)
    inspector.source_records(directories)
    inspector.direct_inputs()
    for directory in directories:

        def present(name: str, directory: Path = directory) -> bool:
            return (directory / name).exists() or (directory / name).is_symlink()

        if present("review-manifest.json") or present("audit.json"):
            inspector.review(directory)
        if present("plot-manifest.json"):
            inspector.plot(directory)
        if present("stage-manifest.json"):
            inspector.dashboard(directory)
        if present("diagnostics-manifest.json"):
            inspector.diagnostics(directory)
        if present("composition-manifest.json"):
            inspector.composition(directory)
        if present("web-map-manifest.json"):
            inspector.online_map(directory)
        if present("comparison-manifest.json"):
            inspector.comparison(directory)
    return inspector.finish()
