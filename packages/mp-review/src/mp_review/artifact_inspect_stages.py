"""Per-stage read-only artifact validators and replay checkers for artifact inspection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .artifact_inspect_io import _InspectorBase, _Issue, _sha
from .source_handoff import _Validator, validate_source_bundle


def apply_source_findings(
    inspector: _InspectorBase, node: dict[str, Any], result: dict[str, Any]
) -> None:
    changed_identity = any(
        f["category"] == "identity" and f["code"].endswith("mismatch") for f in result["findings"]
    )
    for finding in result["findings"]:
        category = finding["category"]
        if category == "source_uncertainties":
            if finding["code"] == "uncertainty_dropped":
                inspector.issue(node, finding["code"], finding["message"], path=finding.get("path"))
                continue
            node["limitations"].append(finding["message"])
            continue
        code = finding["code"]
        state = (
            "stale"
            if code.endswith("mismatch")
            and code
            not in {
                "selected_bytes_mismatch",
                "opening_words_mismatch",
                "closing_words_mismatch",
                "span_line_mismatch",
                "span_page_mismatch",
            }
            else "unverifiable"
            if category == "identity"
            else "invalid"
        )
        if (
            changed_identity
            and category == "structure"
            and code
            in {
                "selected_bytes_mismatch",
                "opening_words_mismatch",
                "closing_words_mismatch",
                "span_line_mismatch",
                "span_page_mismatch",
                "span_out_of_bounds",
                "span_character_boundary",
                "invalid_utf8",
                "page_lines_out_of_bounds",
            }
        ):
            state = "stale"
        inspector.issue(node, code, finding["message"], state, finding.get("path"))
    if result["structure"]["status"] == "legacy":
        inspector.issue(
            node,
            "legacy_source_schema",
            "Legacy records cannot establish a validated source chain.",
            "unverifiable",
        )
    if result["source_uncertainties"]["status"] == "declared":
        node["limitations"].append(
            "Declared source uncertainties remain unresolved and do not invalidate deterministic identity alone."
        )


def inspect_source_records(inspector: _InspectorBase, directories: list[Path]) -> None:
    acquisitions: list[tuple[dict[str, Any], Any, bytes]] = []
    for directory in directories:
        path = directory / "source-acquisition.json"
        if not path.exists() and not path.is_symlink():
            continue
        node = inspector.node("acquisition", "convert", path)
        validator = _Validator(inspector.root)
        record, raw = validator.record(Path(inspector.relative(path)), "acquisition")
        if record is not None:
            assert raw is not None
            validator.acquisition(record)
            node["identities"].update(
                source_id=record.id,
                acquisition_sha256=_sha(raw),
                source_sha256s={s.id: s.sha256 for s in record.sources},
            )
            acquisitions.append((node, record, raw))
        apply_source_findings(inspector, node, validator.result)
    for directory in directories:
        path = directory / "description-selection.json"
        if not path.exists() and not path.is_symlink():
            continue
        validator = _Validator(inspector.root)
        selection, _ = validator.record(Path(inspector.relative(path)), "selection")
        if selection is None:
            node = inspector.node("selection", "extract", path)
            apply_source_findings(inspector, node, validator.result)
            continue
        matches = [
            (n, r, raw)
            for n, r, raw in acquisitions
            if r.id == selection.acquisition_id
            and (selection.acquisition_sha256 is None or _sha(raw) == selection.acquisition_sha256)
        ]
        # A changed acquisition record is still identified by its declared stable ID;
        # its mismatched recorded hash is surfaced by the source validator.
        if not matches:
            matches = [
                (n, r, raw) for n, r, raw in acquisitions if r.id == selection.acquisition_id
            ]
        for candidate in selection.candidates:
            node = inspector.node("selection", "extract", path, suffix="#" + candidate.id)
            node["identities"].update(
                candidate_id=candidate.id,
                selection_id=selection.id,
                source_id=selection.acquisition_id,
                selected_sha256=candidate.selected_text.sha256,
                selected_text_path=candidate.selected_text.path,
                role=candidate.role,
            )
            if len(matches) == 1:
                parent, _, _ = matches[0]
                node["dependency_ids"] = [parent["id"]]
                result = validate_source_bundle(
                    inspector.root,
                    acquisition=Path(parent["path"]),
                    selection=Path(inspector.relative(path)),
                )
                # Other candidates remain separate; do not apply their failures here.
                result = {
                    **result,
                    "findings": [
                        f
                        for f in result["findings"]
                        if f.get("id") in {candidate.id, selection.id, None}
                        or f.get("path") == inspector.relative(path)
                    ],
                }
                apply_source_findings(inspector, node, result)
            else:
                local = _Validator(inspector.root)
                local.candidate(candidate, None, None)
                apply_source_findings(inspector, node, local.result)
                inspector.issue(
                    node,
                    "ambiguous_acquisition" if matches else "missing_acquisition",
                    "Selection prerequisite identity is ambiguous or unavailable.",
                    "unverifiable",
                )


def inspect_review(inspector: _InspectorBase, directory: Path) -> None:
    from . import api

    path = directory / "review-manifest.json"
    node = inspector.node("review", "review", path)

    def operation() -> None:
        if not path.exists() and not path.is_symlink():
            inspector.issue(
                node,
                "legacy_review_manifest",
                "Saved audit hashes alone do not establish replayable calls or verification; original input kind and parameters are unavailable.",
                "unverifiable",
            )
            return
        manifest = inspector.manifest(path)
        if manifest.get("kind") != "review" or manifest.get("recorded_status") not in {
            "checks_passed",
            "needs_review",
            "error",
        }:
            raise _Issue(
                "invalid_manifest",
                "Review kind and separately recorded canonical status must be valid declared values.",
            )
        node["recorded_canonical_status"] = manifest["recorded_status"]
        declared_artifacts = manifest.get("artifacts")
        display = inspector.node("review_display", "review", directory / "review.html")
        display["dependency_ids"] = [node["id"]]
        inspector.run(
            display,
            lambda: inspector.check_hash(
                display,
                directory / "review.html",
                declared_artifacts.get("review.html")
                if isinstance(declared_artifacts, dict)
                else None,
            ),
        )
        source = manifest.get("input")
        parameters = manifest.get("parameters")
        if (
            not isinstance(source, dict)
            or source.get("kind") not in {"text", "json", "csv"}
            or not isinstance(parameters, dict)
            or "stated_area_sq_ft" not in parameters
            or not manifest.get("replay_version")
        ):
            inspector.issue(
                node,
                "replay_parameters_unavailable",
                "Original input kind, options, and replay version are required; retained source.txt does not establish its kind.",
                "unverifiable",
            )
            return
        replayable = (
            manifest.get("engine_version") == api.ENGINE_VERSION
            and manifest.get("replay_version") == api.REPLAY_VERSION
        )
        if not replayable:
            # Keep going: dependents and the re-run command need the identities below.
            inspector.issue(
                node,
                "algorithm_version_mismatch",
                "Review was produced by an incompatible algorithm version.",
                "stale",
            )
        source_path = inspector.reference(directory, source.get("path"))
        raw = inspector.check_hash(
            node, source_path, source.get("sha256"), code="source_hash_mismatch"
        )
        node["identities"].update(
            input_sha256=source.get("sha256"),
            input_kind=source["kind"],
            input_path=inspector.relative(source_path),
        )
        if not isinstance(declared_artifacts, dict) or not {
            "calls.json",
            "verification.json",
            "audit.json",
            source.get("path"),
        }.issubset(declared_artifacts):
            raise _Issue(
                "missing_review_artifacts",
                "Replay requires declared source, calls, verification, and audit artifacts.",
                "unverifiable",
            )
        for name, expected in declared_artifacts.items():
            if name == "review.html":
                continue
            target = inspector.reference(directory, name)
            inspector.check_hash(node, target, expected)
        node["identities"]["calls_sha256"] = _sha(inspector.read(directory / "calls.json"))
        if not replayable:
            return
        saved_calls = inspector.load(directory / "calls.json")
        saved_verification = inspector.load(directory / "verification.json")
        saved_audit = inspector.load(directory / "audit.json")
        if isinstance(saved_audit, dict) and "skipped_courses" not in saved_audit:
            # Audits written before the key existed recorded no skips; a present
            # but different list still mismatches.
            saved_audit = {**saved_audit, "skipped_courses": []}
        fresh = api.replay_review(
            raw,
            input_kind=source["kind"],
            source_name=source.get("name", "source.txt"),
            stated_area_sq_ft=parameters["stated_area_sq_ft"],
        )
        if fresh["status"] == "error":
            inspector.issue(
                node,
                "replay_input_error",
                "Retained source cannot be replayed with the recorded parameters.",
            )
        if (
            saved_calls != fresh["calls"]
            or saved_verification != fresh["verification"]
            or saved_audit != fresh["audit"]
            or manifest.get("recorded_status") != fresh["status"]
        ):
            inspector.issue(
                node,
                "replay_mismatch",
                "Saved calls, verification, audit, or recorded status differ from deterministic replay.",
            )
        inspector.contexts[node["id"]] = {
            "calls": fresh["calls"],
            "verification": fresh["verification"],
        }

    inspector.run(node, operation)


def inspect_plot(inspector: _InspectorBase, directory: Path) -> None:
    from mp_models.plot_request import PlotRequest, PreparedPlot
    from mp_verify.plot import validate_prepared_plot

    from .plot import _request

    path = directory / "plot-manifest.json"
    node = inspector.node("plot", "plot", path)

    def operation() -> None:
        manifest = inspector.manifest(path)
        request_path = directory / "plot-input.json"
        geometry_path = directory / "plot-geometry.json"
        display = inspector.node("plot_display", "plot", directory / "plot.html")
        display["dependency_ids"] = [node["id"]]
        inspector.run(
            display,
            lambda: inspector.check_hash(
                display, directory / "plot.html", manifest.get("html_sha256")
            ),
        )
        inspector.check_hash(node, request_path, manifest.get("plot_input_sha256"))
        inspector.check_hash(node, geometry_path, manifest.get("plot_geometry_sha256"))
        request = PlotRequest.model_validate(inspector.load(request_path))
        prepared = validate_prepared_plot(
            PreparedPlot.model_validate(
                {
                    "request": request,
                    "geometry": inspector.load(geometry_path),
                    "input_hash": manifest.get("input_hash"),
                }
            )
        )
        if manifest.get("geometry_hash") != prepared.geometry.geometry_hash:
            inspector.issue(
                node,
                "geometry_hash_mismatch",
                "Plot manifest geometry identity is stale.",
                "stale",
            )
        candidates = [
            directory / name
            for name in ("source.txt", "source.json", "source.csv")
            if (directory / name).exists() or (directory / name).is_symlink()
        ]
        if len(candidates) != 1:
            raise _Issue(
                "ambiguous_plot_source",
                "Plot requires exactly one retained source file.",
                "unverifiable",
            )
        raw = inspector.check_hash(
            node, candidates[0], manifest.get("source_sha256"), code="source_hash_mismatch"
        )
        node["identities"].update(
            input_sha256=manifest.get("source_sha256"),
            input_path=inspector.relative(candidates[0]),
            geometry_hash=prepared.geometry.geometry_hash,
            calculation_id=request.calculation_id,
            plot_input_hash=prepared.input_hash,
        )
        inspector.contexts[node["id"]] = prepared
        if (
            not manifest.get("source_name")
            or not manifest.get("input_format")
            or not manifest.get("replay_version")
        ):
            inspector.issue(
                node,
                "plot_replay_parameters_unavailable",
                "Original source name, input format, and replay version are unavailable; geometry is individually valid but derivation from retained bytes is unproven.",
                "unverifiable",
            )
        elif manifest["replay_version"] != "plot-input-replay-1":
            inspector.issue(
                node,
                "algorithm_version_mismatch",
                "Plot input replay version is incompatible.",
                "stale",
            )
        else:
            replayed, kind = _request(raw, manifest["source_name"], manifest["input_format"])
            if kind == "txt":
                node["identities"]["input_kind"] = "text"
            if replayed != request:
                inspector.issue(
                    node,
                    "replay_mismatch",
                    "Plot request differs from deterministic source dispatch.",
                )

    inspector.run(node, operation)


def inspect_diagnostics(inspector: _InspectorBase, directory: Path) -> None:
    from mp_models.diagnostics import ClosureDiagnosticRequest
    from mp_verify.diagnostics import diagnose_closure

    path = directory / "diagnostics-manifest.json"
    node = inspector.node("diagnostics", "verify", path)

    def operation() -> None:
        manifest = inspector.manifest(path)
        source_path = inspector.reference(directory, manifest.get("source_file"))
        result_path = inspector.reference(directory, manifest.get("diagnostics_file"))
        inspector.check_hash(
            node, source_path, manifest.get("source_sha256"), code="source_hash_mismatch"
        )
        inspector.check_hash(node, result_path, manifest.get("diagnostics_sha256"))
        request = ClosureDiagnosticRequest.model_validate(inspector.load(source_path))
        fresh = diagnose_closure(request)
        node["identities"].update(
            input_id=request.input_id,
            input_sha256=request.input_sha256,
            request_sha256=fresh.request_sha256,
            source_refs=[
                r.model_dump(mode="json") for call in request.calls for r in call.source_refs
            ],
        )
        if manifest.get("algorithm_version") != fresh.algorithm_version:
            inspector.issue(
                node,
                "algorithm_version_mismatch",
                "Diagnosis algorithm version is incompatible.",
                "stale",
            )
        elif (
            inspector.load(result_path) != fresh.model_dump(mode="json")
            or manifest.get("request_sha256") != fresh.request_sha256
            or manifest.get("input_sha256") != fresh.input_sha256
        ):
            inspector.issue(node, "replay_mismatch", "Diagnosis differs from deterministic replay.")

    inspector.run(node, operation)


def inspect_direct_inputs(inspector: _InspectorBase) -> None:
    from .api import replay_review

    for name, kind in (
        ("calls.json", "json"),
        ("calls.csv", "csv"),
        ("description.txt", "text"),
    ):
        path = inspector.root / name
        if not path.exists() and not path.is_symlink():
            continue
        if (inspector.root / "review-manifest.json").exists() or (
            inspector.root / "audit.json"
        ).exists():
            continue
        node = inspector.node("direct_input", "verify" if kind != "text" else "review", path)

        def operation(
            path: Path = path,
            kind: str = kind,
            name: str = name,
            node: dict[str, Any] = node,
        ) -> None:
            raw = inspector.read(path)
            result = replay_review(raw, input_kind=kind, source_name=name)
            if result["status"] == "error":
                raise _Issue(
                    "invalid_direct_input",
                    "Supplied direct input does not match its declared structured/text route.",
                )
            node["identities"].update(
                input_sha256=_sha(raw), input_kind=kind, input_path=inspector.relative(path)
            )
            node["limitations"].append(
                "Input is individually usable; this inventory does not produce a saved verification result."
            )

        inspector.run(node, operation)


def inspect_comparison(inspector: _InspectorBase, directory: Path) -> None:
    from mp_models.comparison import ComparisonManifest, ComparisonRequest
    from mp_verify.comparison import COMPARISON_VERSION, compare_descriptions

    path = directory / "comparison-manifest.json"
    node = inspector.node("comparison", "compare-descriptions", path)

    def operation() -> None:
        manifest = inspector.manifest(path)
        if manifest.get("algorithm_version") != COMPARISON_VERSION:
            inspector.issue(
                node,
                "algorithm_version_mismatch",
                "Comparison algorithm version is incompatible.",
                "stale",
            )
            return
        validated = ComparisonManifest.model_validate(manifest)
        request_path = inspector.reference(directory, validated.request_file)
        result_path = inspector.reference(directory, validated.result_file)
        inspector.check_hash(
            node, request_path, validated.request_sha256, code="source_hash_mismatch"
        )
        inspector.check_hash(node, result_path, validated.result_sha256)
        request = ComparisonRequest.model_validate(inspector.load(request_path))
        fresh = compare_descriptions(request)
        if (
            inspector.load(result_path) != fresh.model_dump(mode="json")
            or validated.input_hash != fresh.input_hash
            or (validated.left_id, validated.right_id) != (fresh.left_id, fresh.right_id)
        ):
            inspector.issue(
                node,
                "replay_mismatch",
                "Saved comparison differs from deterministic replay of its retained immutable request.",
            )
        node["identities"].update(
            input_hash=fresh.input_hash,
            left_id=fresh.left_id,
            right_id=fresh.right_id,
            request_path=inspector.relative(request_path),
        )
        from mp_verify.plot import prepare_plot

        node["identities"]["plot_dependencies"] = [
            {
                "calculation_id": p.request.calculation_id,
                "plot_input_hash": p.input_hash,
                "geometry_hash": p.geometry.geometry_hash,
            }
            for p in (prepare_plot(request.left.plot), prepare_plot(request.right.plot))
        ]
        node["limitations"].extend(fresh.limitations)

    inspector.run(node, operation)
