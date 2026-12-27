"""Dashboard, online map, and composition stage replay checkers for artifact inspection."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .artifact_inspect_io import _InspectorBase, _Issue, _sha
from .artifact_inspect_stages import inspect_plot


def inspect_dashboard(inspector: _InspectorBase, directory: Path) -> None:
    from mp_export.dashboard_html import renderer_fingerprint
    from mp_models import canonical_sha256
    from mp_models.dashboard import (
        DashboardBundle,
        DashboardDescriptionComparisonSpec,
        DashboardManifest,
    )
    from mp_verify.dashboard import calculate_dashboard_with_token, map_stage, source_data

    path = directory / "stage-manifest.json"
    calculation = inspector.node("dashboard_calculations", "verify", path)
    plot = inspector.node("dashboard_plot", "plot", directory / "plot-geometry.json")
    maps = inspector.node("prepared_map", "render-map", directory / "map-layers.json")
    placement = inspector.node("placement", "render-map", directory / "placements.json")
    display = inspector.node("dashboard", "dashboard", directory / "render-manifest.json")
    plot["dependency_ids"] = [calculation["id"]]
    placement["dependency_ids"] = [plot["id"], maps["id"]]
    display["dependency_ids"] = [calculation["id"], plot["id"], maps["id"], placement["id"]]
    state: dict[str, Any] = {}

    def operation() -> None:
        raw = inspector.load(directory / "source.json")
        saved = DashboardManifest.model_validate(inspector.manifest(path))
        # Existing calculation hashes explicitly exclude optional maps and
        # presentation. Reuse that pure producer with those independent
        # inputs absent, so malformed maps cannot invalidate saved math.
        core = DashboardBundle.model_validate(
            {
                **raw,
                "scenes": [],
                "map_sources": [],
                "vector_layers": [],
                "raster_layers": [],
                "placements": [],
                "comparison_specs": [],
                "description_comparison_specs": [],
                "presentation": {},
                "scenarios": [],
                "plot_view": None,
            }
        )
        fresh, core_token = calculate_dashboard_with_token(core)
        state.update(raw=raw, saved=saved, core=fresh, core_token=core_token)
        calculation["identities"].update(
            calculation_input_hash=saved.calculation_input_hash,
            calculation_output_hash=saved.calculation_output_hash,
            source_review_hash=saved.source_review_hash,
            source_refs=[
                {"source_id": doc.id, "source_sha256": doc.sha256} for doc in core.documents
            ],
        )
        if saved.calculator_version != fresh.manifest.calculator_version:
            inspector.issue(
                calculation,
                "algorithm_version_mismatch",
                "Dashboard calculator version is incompatible.",
                "stale",
            )
        if saved.source_review_hash != fresh.manifest.source_review_hash or inspector.load(
            directory / "source-review.json"
        ) != source_data(core):
            inspector.issue(
                calculation,
                "source_review_mismatch",
                "Source ledger changed from its saved calculation dependency.",
                "stale",
            )
        if saved.calculation_input_hash != fresh.manifest.calculation_input_hash:
            inspector.issue(
                calculation,
                "calculation_input_mismatch",
                "Calculation input identity changed.",
                "stale",
            )
        outputs = inspector.load(directory / "calculations.json")
        if isinstance(outputs, list) and all(
            isinstance(item, dict) and isinstance(item.get("engine_status"), str)
            for item in outputs
        ):
            calculation["recorded_canonical_status"] = ",".join(
                item["engine_status"] for item in outputs
            )
        if (
            outputs != [c.model_dump(mode="json") for c in fresh.calculations]
            or canonical_sha256(outputs) != saved.calculation_output_hash
        ):
            inspector.issue(
                calculation,
                "replay_mismatch",
                "Dashboard calculations differ from deterministic replay.",
            )
        if saved.diagnostics_output_hash is not None:
            saved_diagnostics = inspector.load(directory / "diagnostics.json")
            if (
                saved_diagnostics != [d.model_dump(mode="json") for d in fresh.diagnostics]
                or canonical_sha256(saved_diagnostics) != saved.diagnostics_output_hash
            ):
                inspector.issue(
                    calculation,
                    "diagnostics_replay_mismatch",
                    "Saved dashboard diagnoses differ from deterministic replay.",
                )

    inspector.run(calculation, operation)
    if not state:
        for node in (plot, maps, placement, display):
            inspector.issue(
                node,
                "dashboard_prerequisite_unavailable",
                "Valid source bundle and manifest are required.",
                "unverifiable",
            )
        return
    saved = state["saved"]
    core = state["core"]

    def plot_operation() -> None:
        expected = [g.model_dump(mode="json") for g in core.plots.geometries]
        if (
            inspector.load(directory / "plot-geometry.json") != expected
            or saved.plot_output_hash != core.manifest.plot_output_hash
        ):
            inspector.issue(
                plot, "geometry_hash_mismatch", "Dashboard plot geometry is stale.", "stale"
            )

    inspector.run(plot, plot_operation)

    def map_operation() -> None:
        from mp_verify.scene import validate_scene

        bundle = DashboardBundle.model_validate(state["raw"])
        for scene in bundle.scenes:
            validate_scene(scene)
        if bundle.raster_layers:
            from .raster_registration import validate_raster_layer

            scenes = {scene.id: scene for scene in bundle.scenes}
            for raster in bundle.raster_layers:
                # Same rule as dashboard rendering: a legacy rotated raster is
                # disclosed as omitted, not an invalid map stage.
                validate_raster_layer(
                    raster, scenes[raster.scene_id], allow_legacy_orientation=True
                )
        state["bundle"] = bundle
        expected = map_stage(bundle)
        if inspector.load(
            directory / "map-layers.json"
        ) != expected or saved.map_input_hash != canonical_sha256(expected):
            inspector.issue(
                maps,
                "map_input_mismatch",
                "Map bytes, CRS, controls, or prepared map evidence changed.",
                "stale",
            )

    inspector.run(maps, map_operation)

    def placement_operation() -> None:
        if "bundle" not in state:
            raise _Issue(
                "map_prerequisite_unavailable",
                "Valid map inputs are required to validate placement.",
                "unverifiable",
            )
        if state["bundle"] == core.bundle:
            fresh, fresh_token = core, state["core_token"]
        else:
            fresh, fresh_token = calculate_dashboard_with_token(state["bundle"])
        inspector.contexts[str(directory)] = fresh
        inspector.contexts[f"dashboard-token:{directory}"] = fresh_token
        expected = {
            "placements": [p.model_dump(mode="json") for p in fresh.plots.placements],
            "comparisons": [c.model_dump(mode="json") for c in fresh.plots.comparisons],
        }
        if (
            inspector.load(directory / "placements.json") != expected
            or saved.placement_input_hash != fresh.manifest.placement_input_hash
        ):
            inspector.issue(
                placement,
                "placement_input_mismatch",
                "Placement or its geometry/map dependency changed.",
                "stale",
            )

    inspector.run(placement, placement_operation)

    # Description comparisons are a distinct advisory stage. Vector-only
    # comparisons depend on source calculations, not optional map evidence.
    raw_specs = state["raw"].get("description_comparison_specs", [])
    if raw_specs or saved.description_comparisons_output_hash not in {
        None,
        canonical_sha256([]),
    }:
        comparison_node = inspector.node(
            "comparison", "compare-descriptions", directory / "description-comparisons.json"
        )
        comparison_node["dependency_ids"] = [calculation["id"]]
        comparison_node["identities"]["dashboard_input_path"] = inspector.relative(
            directory / "source.json"
        )
        display["dependency_ids"].append(comparison_node["id"])

        def comparison_operation() -> None:
            specs = tuple(
                DashboardDescriptionComparisonSpec.model_validate(spec) for spec in raw_specs
            )
            scene_ids = {spec.scene_id for spec in specs} - {None}
            placement_ids = {
                identifier
                for spec in specs
                for identifier in (spec.left_placement_id, spec.right_placement_id)
            } - {None}
            if placement_ids:
                comparison_node["dependency_ids"].extend((plot["id"], maps["id"], placement["id"]))
            # Keep only explicitly used positioning inputs. Unrelated map
            # layers or their unavailable files cannot invalidate vectors.
            comparison_bundle = DashboardBundle.model_validate(
                {
                    **state["raw"],
                    "scenes": [
                        scene
                        for scene in state["raw"].get("scenes", [])
                        if isinstance(scene, dict) and scene.get("id") in scene_ids
                    ]
                    if scene_ids
                    else [],
                    "placements": [
                        item
                        for item in state["raw"].get("placements", [])
                        if isinstance(item, dict) and item.get("id") in placement_ids
                    ]
                    if placement_ids
                    else [],
                    "map_sources": [],
                    "vector_layers": [],
                    "raster_layers": [],
                    "comparison_specs": [],
                    "presentation": {},
                    "scenarios": [],
                    "plot_view": None,
                }
            )
            if (
                str(directory) in inspector.contexts
                and comparison_bundle == inspector.contexts[str(directory)].bundle
            ):
                compared = inspector.contexts[str(directory)]
            elif comparison_bundle == core.bundle:
                compared = core
            else:
                compared, _ = calculate_dashboard_with_token(comparison_bundle)
            comparison_node["identities"].update(
                calculation_input_hash=saved.calculation_input_hash,
                comparison_input_hash=saved.description_comparisons_input_hash,
                comparison_output_hash=saved.description_comparisons_output_hash,
            )
            if (
                saved.description_comparisons_input_hash is None
                or saved.description_comparisons_output_hash is None
            ):
                inspector.issue(
                    comparison_node,
                    "comparison_identity_unavailable",
                    "Dashboard comparison input/output identities are unavailable.",
                    "unverifiable",
                )
                return
            if (
                saved.description_comparisons_input_hash
                != compared.manifest.description_comparisons_input_hash
            ):
                inspector.issue(
                    comparison_node,
                    "comparison_input_mismatch",
                    "Description comparison source, criteria or positioning inputs changed.",
                    "stale",
                )
                return
            saved_comparisons = inspector.load(directory / "description-comparisons.json")
            if canonical_sha256(saved_comparisons) != saved.description_comparisons_output_hash:
                inspector.issue(
                    comparison_node,
                    "comparison_output_hash_mismatch",
                    "Saved dashboard comparison differs from its recorded output identity.",
                    "stale",
                )
            elif (
                saved_comparisons
                != [item.model_dump(mode="json") for item in compared.description_comparisons]
                or saved.description_comparisons_output_hash
                != compared.manifest.description_comparisons_output_hash
            ):
                inspector.issue(
                    comparison_node,
                    "comparison_replay_mismatch",
                    "Saved dashboard comparisons differ from deterministic replay of source-owned calls and explicit comparison specifications.",
                )

        inspector.run(comparison_node, comparison_operation)

    def display_operation() -> None:
        if str(directory) not in inspector.contexts:
            raise _Issue(
                "placement_prerequisite_unavailable",
                "Current placements and map inputs are required for dashboard rendering.",
                "unverifiable",
            )
        fresh = inspector.contexts[str(directory)]
        render = inspector.load(directory / "render-manifest.json")
        if not isinstance(render, dict):
            raise _Issue(
                "invalid_manifest",
                "Dashboard render manifest must be an object.",
                path=inspector.relative(directory / "render-manifest.json"),
            )
        if (
            render.get("presentation_hash") != fresh.manifest.presentation_hash
            or render.get("renderer_sha256") != renderer_fingerprint()
        ):
            inspector.issue(
                display,
                "presentation_changed",
                "Presentation inputs or renderer changed; source and geometry remain separately assessed.",
                "stale",
            )
        inspector.check_hash(display, directory / "dashboard.html", render.get("html_sha256"))

    inspector.run(display, display_operation)


def inspect_online_map(inspector: _InspectorBase, directory: Path) -> None:
    from mp_export.online_map_html import (
        online_renderer_fingerprint,
    )
    from mp_models import canonical_sha256
    from mp_models.dashboard import PreparedDashboard
    from mp_models.webmap import StandaloneWebMapInput, WebMapArtifact, WebMapRequest
    from mp_verify.webmap import normalize_web_map_context, validate_web_map_artifact

    path = directory / "web-map-manifest.json"
    node = inspector.node("online_map", "render-map", path)

    def operation() -> None:
        manifest = inspector.manifest(path)
        request_data = inspector.load(directory / "web-map-request.json")
        artifact_data = inspector.load(directory / "web-map.json")
        request = WebMapRequest.model_validate(request_data)
        artifact = WebMapArtifact.model_validate(artifact_data)
        kind = manifest.get("source_kind", "dashboard")
        token = None
        if kind == "standalone":
            source_path = directory / "source-map.json"
            inspector.check_hash(
                node, source_path, manifest.get("source_sha256"), code="source_hash_mismatch"
            )
            prepared = StandaloneWebMapInput.model_validate(inspector.load(source_path))
        elif kind == "dashboard" and str(directory) in inspector.contexts:
            prepared = inspector.contexts[str(directory)]
            token = inspector.contexts.get(f"dashboard-token:{directory}")
            node["dependency_ids"] = [
                n["id"]
                for n in inspector.artifacts
                if n["kind"] in {"dashboard_plot", "prepared_map", "placement"}
                and Path(n["path"]).parent == Path(inspector.relative(directory))
            ]
        else:
            raise _Issue(
                "map_source_unavailable",
                "Online map source kind or validated dashboard prerequisite is unavailable.",
                "unverifiable",
            )
        context = normalize_web_map_context(
            prepared,
            validated=token if isinstance(prepared, PreparedDashboard) else None,
        )
        validate_web_map_artifact(prepared, artifact, context=context)
        if isinstance(prepared, StandaloneWebMapInput):
            node["identities"]["plot_dependencies"] = [
                {
                    "calculation_id": p.request.calculation_id,
                    "plot_input_hash": p.input_hash,
                    "geometry_hash": p.geometry.geometry_hash,
                }
                for p in prepared.plots
            ]
        if dict(context.input_hashes) != manifest.get("input_hashes") or dict(
            artifact.input_hashes
        ) != dict(context.input_hashes):
            inspector.issue(
                node, "map_input_mismatch", "Online map input dependencies changed.", "stale"
            )
        if (
            manifest.get("request_sha256") != canonical_sha256(request_data)
            or manifest.get("artifact_sha256") != canonical_sha256(artifact_data)
            or request.scene_id != artifact.scene_id
            or request.display != artifact.options
        ):
            inspector.issue(
                node,
                "map_stage_mismatch",
                "Online map request or geographic artifact changed.",
                "stale",
            )
        if manifest.get("renderer_sha256") != online_renderer_fingerprint():
            inspector.issue(
                node,
                "presentation_changed",
                "Online renderer changed; source and geometry remain separately assessed.",
                "stale",
            )
        files = manifest.get("files")
        if not isinstance(files, dict):
            raise _Issue(
                "missing_display_files",
                "Display-file identity manifest is unavailable.",
                "unverifiable",
            )
        expected_files = {
            "online-map.html",
            "map-evidence.html" if kind == "standalone" else "dashboard.html",
            *(raster.path for raster in artifact.rasters),
        }
        if set(files) != expected_files:
            inspector.issue(
                node,
                "display_file_inventory_mismatch",
                "Display-file inventory differs from the promised local views and raster assets.",
            )
        for name, expected in files.items():
            inspector.check_hash(node, inspector.reference(directory, name), expected)
        for raster in artifact.rasters:
            inspector.check_hash(node, inspector.reference(directory, raster.path), raster.sha256)
        node["identities"].update(
            input_hashes=dict(context.input_hashes),
            input_sha256=manifest.get("source_sha256"),
            source_kind=kind,
            source_input_path=inspector.relative(
                directory / ("source-map.json" if kind == "standalone" else "source.json")
            ),
            request_path=inspector.relative(directory / "web-map-request.json"),
        )
        node["limitations"].append(
            "Geographic coordinates are reused under existing pure provenance validation; no reprojection, raster warp, or live-provider acceptance was performed."
        )

    inspector.run(node, operation)


def inspect_composition(inspector: _InspectorBase, directory: Path) -> None:
    from mp_models.dashboard import DashboardBundle
    from mp_models.webmap import StandaloneWebMapInput
    from mp_verify.dashboard import calculate_dashboard
    from mp_verify.webmap import normalize_web_map_context

    path = directory / "composition-manifest.json"
    node = inspector.node("composition", "render-map", path)

    def operation() -> None:
        manifest = inspector.manifest(path)
        inputs = manifest.get("inputs")
        if not isinstance(inputs, dict):
            raise _Issue(
                "missing_composition_inputs",
                "Composition requires retained declared input identities.",
                "unverifiable",
            )
        for name, expected in inputs.items():
            inspector.check_hash(node, inspector.reference(directory, name), expected)
        source: StandaloneWebMapInput | DashboardBundle
        if manifest.get("kind") == "standalone-map":
            source = StandaloneWebMapInput.model_validate(
                inspector.load(directory / "map-input.json")
            )
            context = normalize_web_map_context(source)
            geometries = context.geometries
            required_plot_files = {
                "inputs/plot/plot-manifest.json",
                "inputs/plot/plot-input.json",
                "inputs/plot/plot-geometry.json",
            }
            retained_sources = [
                name
                for name in (
                    "inputs/plot/source.json",
                    "inputs/plot/source.csv",
                    "inputs/plot/source.txt",
                )
                if name in inputs
            ]
            if not required_plot_files.issubset(inputs) or len(retained_sources) != 1:
                raise _Issue(
                    "missing_composition_inputs",
                    "Standalone composition requires its declared retained plot and exactly one source.",
                    "unverifiable",
                )
            retained_directory = directory / "inputs/plot"
            inspect_plot(inspector, retained_directory)
            retained_id = "plot:" + inspector.relative(retained_directory / "plot-manifest.json")
            node["dependency_ids"] = [retained_id]
            retained = inspector.contexts.get(retained_id)
            if retained is None:
                raise _Issue(
                    "plot_prerequisite_unavailable",
                    "Composition retained plot failed deterministic validation.",
                    "unverifiable",
                )
            expected = {
                "schema_version": "1.0",
                "title": retained.request.title,
                "plots": [retained.model_dump(mode="json")],
            }
        elif manifest.get("kind") == "dashboard":
            source = DashboardBundle.model_validate(inspector.load(directory / "bundle.json"))
            geometries = calculate_dashboard(source).plots.geometries
            if "inputs/base-bundle.json" not in inputs:
                raise _Issue(
                    "missing_composition_inputs",
                    "Dashboard composition requires its retained base bundle.",
                    "unverifiable",
                )
            expected = inspector.load(directory / "inputs/base-bundle.json")
            DashboardBundle.model_validate(expected)
            expected["schema_version"] = "1.1"
        else:
            raise _Issue("unknown_composition_kind", "Composition source kind is unsupported.")
        layers = sorted(
            (name for name in inputs if re.fullmatch(r"inputs/layer-[1-9][0-9]*\.json", name)),
            key=lambda name: int(name.removeprefix("inputs/layer-").removesuffix(".json")),
        )
        for name in layers:
            layer = inspector.load(inspector.reference(directory, name))
            if not isinstance(layer, dict):
                raise _Issue("invalid_composition_layer", "Retained map layer must be an object.")
            for field in ("scenes", "map_sources", "vector_layers", "raster_layers"):
                additions = layer.get(field, [])
                if not isinstance(additions, list):
                    raise _Issue("invalid_composition_layer", "Retained map arrays must be lists.")
                expected[field] = expected.get(field, []) + additions
        replayed = (
            StandaloneWebMapInput.model_validate(expected)
            if manifest["kind"] == "standalone-map"
            else DashboardBundle.model_validate(expected)
        )
        if source != replayed:
            inspector.issue(
                node,
                "composition_replay_mismatch",
                "Composed output differs from its declared retained inputs.",
            )
        if {g.calculation_id: g.geometry_hash for g in geometries} != manifest.get(
            "geometry_hashes"
        ):
            inspector.issue(
                node,
                "geometry_hash_mismatch",
                "Composition geometry identity is stale.",
                "stale",
            )
        node["identities"].update(
            input_path=inspector.relative(
                directory
                / ("map-input.json" if manifest["kind"] == "standalone-map" else "bundle.json")
            ),
            composition_kind=manifest["kind"],
            output_sha256=_sha(
                inspector.read(
                    directory
                    / ("map-input.json" if manifest["kind"] == "standalone-map" else "bundle.json")
                )
            ),
        )
        node["limitations"].append(
            "Validated component identities do not establish source-reading or map-placement accuracy."
        )

    inspector.run(node, operation)
