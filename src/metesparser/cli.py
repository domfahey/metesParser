"""Command-line interface for metesparser."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog
import structlog.contextvars
from mp_export import write_report
from mp_export.csv_publication import (
    csv_namespace_keys,
    csv_publication,
    is_csv_artifact,
    raw_audit_stem,
)
from mp_ocr import (
    VALID_ESCALATION_POLICIES,
    EscalationPolicy,
    validate_escalation_policy,
    validate_render_dpi,
)

from .logging_config import configure_logging, get_log_format

if TYPE_CHECKING:
    import argparse

    from mp_models import AuditContext as PkgAuditContext
    from mp_models.plot import PlotGeometry, PlotPrimitive
    from mp_models.plot_request import PlotRequest

    from .models import ClosureResult, Tract

logger = structlog.get_logger(__name__)

RUNS_DIR = Path("output/runs")

_PROVIDER_API_KEY_ENV: dict[str, str] = {
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}

_SUPPORTED_EXPORT_FORMATS: frozenset[str] = frozenset({"geojson", "review-handoff", "handoff"})


@dataclass(frozen=True)
class _ExtractOutcome:
    is_verified: bool
    manifest_closure: Any
    tract_results: list[tuple[Tract, ClosureResult]]
    roles_established: bool
    call_count: int
    written_paths: list[str]
    detailed: Any
    effective_provider: str


def _validate_escalation_args(
    escalate_policy: str,
    escalate_provider: str | None,
    escalate_dpi: int | None,
) -> tuple[EscalationPolicy, str | None, int]:
    """Validate and normalize CLI escalation flags."""
    validated_policy = validate_escalation_policy(escalate_policy)
    validated_dpi = (
        validate_render_dpi(escalate_dpi, name="--escalate-dpi")
        if escalate_dpi is not None
        else 300
    )
    normalized_provider: str | None = None
    if escalate_provider is not None:
        normalized_provider = escalate_provider.strip().lower()
        if normalized_provider not in _PROVIDER_API_KEY_ENV:
            raise ValueError(
                f"Invalid --escalate-provider {escalate_provider!r}; "
                f"expected one of: {', '.join(_PROVIDER_API_KEY_ENV)}"
            )
    if validated_policy == "never" and (escalate_provider is not None or escalate_dpi is not None):
        raise ValueError(
            "--escalate-provider and --escalate-dpi require --escalate-policy other than 'never'"
        )
    return validated_policy, normalized_provider, validated_dpi


def _validate_escalation_and_keys(
    escalate_policy: EscalationPolicy,
    escalate_provider: str | None,
    escalate_dpi: int | None,
) -> tuple[EscalationPolicy, str | None, int]:
    """Validate escalation arguments and check required escalation provider API key."""
    try:
        validated_policy, normalized_esc_provider, validated_dpi = _validate_escalation_args(
            escalate_policy, escalate_provider, escalate_dpi
        )
    except ValueError as exc:
        logger.error("Invalid escalation arguments", error=str(exc))
        sys.exit(1)

    if normalized_esc_provider is not None:
        required_env = _PROVIDER_API_KEY_ENV[normalized_esc_provider]
        if not (os.getenv(required_env) or "").strip():
            logger.error(
                "Missing API key for escalation provider",
                escalate_provider=normalized_esc_provider,
                required_env=required_env,
            )
            sys.exit(1)
    return validated_policy, normalized_esc_provider, validated_dpi


def _validate_stated_area(stated_area: float | None) -> None:
    """Validate optional positive finite stated area (rejecting booleans)."""
    if stated_area is not None and (
        isinstance(stated_area, bool) or not math.isfinite(stated_area) or stated_area <= 0
    ):
        logger.error("Stated area must be finite and positive", stated_area=stated_area)
        sys.exit(1)


def _is_macos_system_alias(path: Path) -> bool:
    """Return True for macOS root-level ``/tmp``, ``/var``, ``/etc`` -> ``/private/<name>``."""
    return (
        len(path.parts) == 2
        and path.parts[0] == os.sep
        and path.name in {"tmp", "var", "etc"}
        and path.resolve() == Path("/private") / path.name
    )


def _require_safe_output_path(path: Path, *, is_dir: bool = False) -> Path:
    """Validate that ``path`` and all non-OS-alias ancestors are free of symlinks and ``..``."""
    candidate = Path(path)
    label = "output directory" if is_dir else "output"
    if ".." in candidate.parts:
        raise ValueError(f"Refusing parent traversal in {label} path: {candidate}")
    if candidate.is_symlink():
        raise ValueError(f"Refusing symlink {label}: {candidate}")
    anchored = candidate if candidate.is_absolute() else Path.cwd() / candidate
    current = anchored
    while current != current.parent:
        if current.is_symlink() and not _is_macos_system_alias(current):
            raise ValueError(f"Refusing symlink {label} ancestor: {current}")
        current = current.parent
    return candidate


def _atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text to ``path``, refusing symlink targets or ancestors."""
    target = _require_safe_output_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except BaseException:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise


def _write_unverified_audit(
    audit_ctx: PkgAuditContext,
    output_csv: str,
) -> tuple[Path, Path]:
    """Write unverified audit sidecars at ``<stem>.audit.json`` and ``<stem>.audit.html``."""
    output_file = Path(output_csv)
    stem = raw_audit_stem(output_file)
    audit_json_path = output_file.with_name(f"{stem}.audit.json")
    _atomic_write_text(audit_json_path, audit_ctx.model_dump_json(indent=2))

    audit_html_path = _require_safe_output_path(output_file.with_name(f"{stem}.audit.html"))
    write_report(audit_ctx, audit_html_path)
    return audit_json_path, audit_html_path


def aggregate_tract_closure(tract_results: list[tuple[Any, Any]]) -> Any:
    """Summarize per-tract ClosureResult objects into a single RunResults-compatible ClosureResult."""
    from mp_models import is_boundary_tract, tract_kind

    from .models import CheckResult, ClosureResult

    if not tract_results:
        return ClosureResult(
            misclosure_x_ft=0.0,
            misclosure_y_ft=0.0,
            misclosure_ft=0.0,
            area_sq_ft=0.0,
            area_acres=0.0,
            perimeter_ft=0.0,
            misclosure_available=False,
            area_available=False,
            perimeter_available=False,
            closure_passed=False,
            angle_check_passed=False,
            curve_consistency_passed=False,
            confidence_score=0.0,
            warnings=["No tracts verified"],
        )

    boundary_pairs = [(t, r) for t, r in tract_results if is_boundary_tract(t.tract_type)]
    exception_pairs = [(t, r) for t, r in tract_results if tract_kind(t.tract_type) == "exception"]
    boundary = [r for _, r in boundary_pairs]
    exceptions = [r for _, r in exception_pairs]
    selected = boundary or [r for _, r in tract_results]
    evaluated = [*boundary, *exceptions] if boundary else selected

    all_warnings = [w for _, r in tract_results for w in r.warnings]
    if not boundary:
        all_warnings.append("No boundary tracts (main or addition) present")
    else:
        for tract, res in exception_pairs:
            if not res.closure_passed:
                all_warnings.append(f"{tract.label}: exception tract closure failed")

    propagated_checks = [
        CheckResult(
            name=check.name,
            status=check.status,
            reason=check.reason,
            detail=f"[{tract.label}] {check.detail}",
            inputs=dict(check.inputs),
        )
        for tract, res in tract_results
        for check in getattr(res, "checks", ())
        if check.status in ("failed", "blocked")
    ]

    misclosure_avail = all(r.misclosure_available for r in evaluated)
    area_avail = bool(boundary) and not exceptions and all(r.area_available for r in boundary)
    perimeter_avail = all(r.perimeter_available for r in selected)
    closure_passed = bool(boundary) and all(r.closure_passed for r in evaluated)
    confidences = [r.confidence_score for r in evaluated if r.confidence_score is not None]
    return ClosureResult(
        misclosure_x_ft=(
            evaluated[0].misclosure_x_ft if misclosure_avail and len(evaluated) == 1 else 0.0
        ),
        misclosure_y_ft=(
            evaluated[0].misclosure_y_ft if misclosure_avail and len(evaluated) == 1 else 0.0
        ),
        misclosure_ft=(
            max((r.misclosure_ft for r in evaluated), default=0.0) if misclosure_avail else 0.0
        ),
        area_sq_ft=sum(r.area_sq_ft for r in boundary) if area_avail else 0.0,
        area_acres=sum(r.area_acres for r in boundary) if area_avail else 0.0,
        perimeter_ft=sum(r.perimeter_ft for r in selected) if perimeter_avail else 0.0,
        misclosure_available=misclosure_avail,
        area_available=area_avail,
        perimeter_available=perimeter_avail,
        closure_passed=closure_passed,
        angle_check_passed=all(r.angle_check_passed for r in evaluated),
        curve_consistency_passed=all(r.curve_consistency_passed for r in evaluated),
        confidence_score=min(confidences) if confidences else 0.0,
        warnings=all_warnings,
        checks=propagated_checks,
    )


def _emit_closure_summary(summary: str, command_logger: structlog.stdlib.BoundLogger) -> None:
    command_logger.info("Closure summary", summary=summary)
    if get_log_format() != "json":
        print()
        print(summary)
        print()


def _publish_cli_csv(
    *,
    calls: list[Any],
    closure_result: Any,
    output: str,
    legal_desc: Any,
    exportable: bool,
    command_logger: structlog.stdlib.BoundLogger,
    monolith_audit_ctx: Any | None = None,
    pkg_audit_ctx: PkgAuditContext | None = None,
    tract_results: list[tuple[Any, Any]] | None = None,
) -> tuple[bool, list[str]]:
    """Export verified or unverified CSV (and audit sidecars), preserving exact signatures."""
    from .csv_builder import CSVBuilder

    if exportable:
        command_logger.info("Exporting verified CSV")
        export_kwargs: dict[str, Any] = {}
        if tract_results is not None:
            export_kwargs["tract_results"] = tract_results
        if monolith_audit_ctx is not None:
            export_kwargs["audit_context"] = monolith_audit_ctx
        written = CSVBuilder.export_verified_csv(
            calls, closure_result, output, legal_desc, **export_kwargs
        )
        written_paths = [str(p) for p in written] if written else [output]
        return True, written_paths

    command_logger.warning("Verification did not pass completely; exporting unverified CSV")
    destination = Path(output)
    audit_paths = None
    with csv_publication(destination, verified=False) as target:
        CSVBuilder.legal_description_to_csv(legal_desc, str(target))
        if pkg_audit_ctx is not None:
            audit_paths = _write_unverified_audit(pkg_audit_ctx, str(target))
    if audit_paths:
        audit_json, audit_html = (destination.with_name(path.name) for path in audit_paths)
        command_logger.info("Audit trail written", path=str(audit_json))
        command_logger.info("Audit HTML report written", path=str(audit_html))
    command_logger.info("Exported unverified CSV")
    return False, [output]


def _extract_and_publish(
    pdf_file: Path,
    output: str,
    *,
    llm_provider: str | None,
    no_cache: bool,
    audit: bool,
    validated_policy: EscalationPolicy,
    normalized_esc_provider: str | None,
    validated_dpi: int,
    command_logger: structlog.stdlib.BoundLogger,
    skip_llm_normalize: bool = True,
    triage_primary_pages: bool = False,
) -> _ExtractOutcome:
    """Run ``Pipeline`` on a single PDF and publish verified or unverified CSV output."""
    from mp_models import (
        is_boundary_tract,
        mark_roles_review,
        roles_need_review,
        roles_review_detail,
    )

    from .closure_checker import ClosureChecker
    from .package_bridge import (
        monolith_audit_context,
        monolith_legal_description,
        monolith_result,
    )
    from .pipeline import Pipeline

    effective_provider = (
        llm_provider or (os.getenv("METESPARSER_LLM_PROVIDER") or "").strip() or "openai"
    )
    pipeline_kwargs: dict[str, Any] = {
        "provider": effective_provider,
        "cache": not no_cache,
        "audit": audit,
        "escalation_policy": validated_policy,
        "escalation_provider": normalized_esc_provider,
        "escalation_dpi": validated_dpi,
    }
    if not skip_llm_normalize:
        pipeline_kwargs["skip_llm_normalize"] = False
    if triage_primary_pages:
        pipeline_kwargs["triage_primary_pages"] = True
    pipe = Pipeline(**pipeline_kwargs)
    detailed = pipe.run_detailed(pdf_file)

    esc_report = detailed.escalation_report
    if esc_report is not None and esc_report.triggered:
        command_logger.warning(
            "OCR escalation triggered",
            policy=esc_report.policy,
            selected=esc_report.selected,
            selection_reason=esc_report.selection_reason,
            agrees=esc_report.agrees,
            disagreements=len(esc_report.disagreements),
            legal_pages=list(esc_report.legal_pages),
            primary_model=esc_report.primary_model,
            escalation_model=esc_report.escalation_model,
        )

    legal_desc = monolith_legal_description(detailed.legal_description)
    monolith_audit_ctx = (
        monolith_audit_context(detailed.audit_context)
        if detailed.audit_context is not None
        else None
    )

    # Guessed description roles (several descriptions, a role inferred from
    # wording) are never verified or exported, whatever the flat geometry: the
    # calls carry the role-review mark, so the unverified CSV fails `verify` too.
    role_review = roles_need_review(legal_desc.tracts, legal_desc.calls)
    if role_review:
        command_logger.warning(roles_review_detail(role_review))
        legal_desc = legal_desc.model_copy(
            update={
                "calls": mark_roles_review(legal_desc.calls),
                "tracts": [
                    t.model_copy(update={"calls": mark_roles_review(t.calls)})
                    for t in legal_desc.tracts
                ],
            }
        )

    calls_for_verify = legal_desc.all_calls if legal_desc.tracts else legal_desc.calls
    tract_results: list[tuple[Tract, ClosureResult]] = []

    if isinstance(detailed.closure, tuple):
        closure_list = [monolith_result(r) for r in detailed.closure]
        tract_results = list(zip(legal_desc.tracts, closure_list, strict=True))
        summary = "\n\n".join(
            f"--- {tract.label} ---\n"
            + ClosureChecker.get_closure_summary(tract_res, calls=tract.calls)
            for tract, tract_res in tract_results
        )
        _emit_closure_summary(summary, command_logger)
        boundary_verification = [
            tract_res.is_fully_verified()
            for tract, tract_res in tract_results
            if is_boundary_tract(tract.tract_type)
        ]
        exportable = not role_review and any(boundary_verification)
        published_verified, written_paths = _publish_cli_csv(
            calls=calls_for_verify,
            closure_result=closure_list[0],
            output=output,
            legal_desc=legal_desc,
            exportable=exportable,
            command_logger=command_logger,
            monolith_audit_ctx=monolith_audit_ctx,
            pkg_audit_ctx=detailed.audit_context,
            tract_results=tract_results,
        )
        is_verified = published_verified and all(boundary_verification)
        manifest_closure = aggregate_tract_closure(tract_results)
    else:
        closure_result = monolith_result(detailed.closure)
        summary = ClosureChecker.get_closure_summary(closure_result, calls=calls_for_verify)
        _emit_closure_summary(summary, command_logger)
        exportable = closure_result.is_fully_verified() and not role_review
        is_verified, written_paths = _publish_cli_csv(
            calls=legal_desc.calls,
            closure_result=closure_result,
            output=output,
            legal_desc=legal_desc,
            exportable=exportable,
            command_logger=command_logger,
            monolith_audit_ctx=monolith_audit_ctx,
            pkg_audit_ctx=detailed.audit_context,
        )
        manifest_closure = closure_result

    return _ExtractOutcome(
        is_verified=is_verified,
        manifest_closure=manifest_closure,
        tract_results=tract_results,
        roles_established=not role_review,
        call_count=len(calls_for_verify),
        written_paths=written_paths,
        detailed=detailed,
        effective_provider=effective_provider,
    )


def extract_command(
    pdf_path: str,
    output: str | None = None,
    llm_provider: str | None = None,
    *,
    no_cache: bool = False,
    audit: bool = False,
    escalate_policy: EscalationPolicy = "never",
    escalate_provider: str | None = None,
    escalate_dpi: int | None = None,
    skip_llm_normalize: bool = True,
    triage_primary_pages: bool = False,
) -> None:
    """Extract legal description from PDF and save to CSV.

    Args:
        pdf_path: Path to input PDF file
        output: Output CSV path (default: derived from input filename)
        llm_provider: Optional LLM provider override
        no_cache: Disable LLM response caching
        audit: Record full audit trail and write .audit.json/.audit.html sidecars
        escalate_policy: Blind high-DPI OCR escalation policy
        escalate_provider: Optional LLM provider override for escalation pass
        escalate_dpi: Optional render DPI for escalated OCR images (1-600)
        skip_llm_normalize: Bypass Stage 3 LLM normalization (default: True; pass False to run Stage 3)
        triage_primary_pages: Opt-in to locate legal pages before primary OCR (always retains page 1)
    """
    pdf_file = Path(pdf_path)
    if not pdf_file.exists():
        logger.error("PDF file not found", path=pdf_path)
        sys.exit(1)

    if not output:
        output = str(pdf_file.with_suffix(".csv"))

    validated_policy, normalized_esc_provider, validated_dpi = _validate_escalation_and_keys(
        escalate_policy, escalate_provider, escalate_dpi
    )

    run_id = str(uuid.uuid4())
    ctx = {"command": "extract", "input_pdf": pdf_path, "output_csv": output, "run_id": run_id}
    structlog.contextvars.bind_contextvars(**ctx)
    command_logger = logger.bind(**ctx)
    command_logger.info("Processing deed PDF")

    try:
        destination = Path(output)
        if audit:
            _require_safe_output_path(destination)
        if destination.exists() and not destination.is_file():
            raise ValueError("Extraction output must be a file")
        outcome = _extract_and_publish(
            pdf_file,
            output,
            llm_provider=llm_provider,
            no_cache=no_cache,
            audit=audit,
            validated_policy=validated_policy,
            normalized_esc_provider=normalized_esc_provider,
            validated_dpi=validated_dpi,
            command_logger=command_logger,
            skip_llm_normalize=skip_llm_normalize,
            triage_primary_pages=triage_primary_pages,
        )

        # Write run manifest (never fails the main extract flow)
        if outcome.detailed.prompts_dir is not None:
            try:
                import metesparser

                from .run_registry import (
                    RunManifest,
                    RunResults,
                    get_prompt_versions,
                    write_run_manifest,
                )

                prompt_versions = get_prompt_versions(outcome.detailed.prompts_dir)
                manifest = RunManifest(
                    run_id=run_id,
                    timestamp_utc=datetime.now(UTC),
                    source_pdf=pdf_file.name,
                    llm_provider=outcome.detailed.selected_provider or outcome.effective_provider,
                    llm_model=outcome.detailed.selected_model or "unknown",
                    cache_enabled=not no_cache,
                    prompt_versions=prompt_versions,
                    results=RunResults.from_closure(outcome.manifest_closure, outcome.call_count),
                    parser_version=metesparser.__version__,
                )
                write_run_manifest(manifest, RUNS_DIR)
            except Exception:
                command_logger.warning("Failed to write run manifest", exc_info=True)

    except Exception:
        command_logger.exception("Failed to process PDF")
        sys.exit(1)
    finally:
        structlog.contextvars.clear_contextvars()


def verify_command(csv_path: str, stated_area: float | None = None) -> None:
    """Verify a CSV file of calls.

    Args:
        csv_path: Path to CSV file
        stated_area: Optional stated area in sq ft for comparison
    """
    from .closure_checker import ClosureChecker
    from .csv_builder import CSVBuilder

    csv_file = Path(csv_path)
    if not csv_file.exists():
        logger.error("CSV file not found", path=csv_path)
        sys.exit(1)

    _validate_stated_area(stated_area)

    command_logger = logger.bind(command="verify", input_csv=csv_path)
    command_logger.info("Verifying calls from CSV")

    try:
        calls = CSVBuilder.csv_to_calls(csv_path)
        command_logger.info("Loaded calls", count=len(calls))

        closure_result = ClosureChecker.verify_closure(
            calls,
            stated_area_sq_ft=stated_area or 0.0,
        )

        summary = ClosureChecker.get_closure_summary(closure_result, calls=calls)
        _emit_closure_summary(summary, command_logger)

        if closure_result.is_fully_verified():
            command_logger.info("All verification checks passed")
        else:
            command_logger.warning("Some verification checks did not pass")
            sys.exit(1)

    except Exception:
        command_logger.exception("Failed to verify CSV")
        sys.exit(1)


def _build_plot_request(calls: list[Any], csv_file: Path) -> PlotRequest:
    """Build a canonical ``PlotRequest`` from CSV calls without inventing source references."""
    from mp_models.plot_request import PlotCall, PlotRequest

    from .package_bridge import package_calls

    pkg_calls = package_calls(calls)
    plot_calls = [
        PlotCall(
            id=f"call-{idx}",
            call=call,
            source_reference=f"{csv_file.name}: row {idx}",
            quote=call.direction_text or "",
        ).model_dump(mode="json")
        for idx, call in enumerate(pkg_calls, 1)
    ]
    title = csv_file.stem.strip() or csv_file.name or "deed-plot"
    return PlotRequest.model_validate(
        {
            "title": title,
            "calculation_id": "export",
            "calls": plot_calls,
            "foot_definition": "unknown_ft",
        }
    )


def _primitive_geojson_coords(primitive: PlotPrimitive) -> list[list[float]]:
    """Return local-feet coordinates for a line or sampled circular-arc primitive."""
    from mp_verify.plot import arc_point

    if primitive.kind == "line":
        return [
            [float(primitive.start[0]), float(primitive.start[1])],
            [float(primitive.end[0]), float(primitive.end[1])],
        ]
    assert primitive.sweep_deg is not None
    steps = max(8, min(64, int(math.ceil(primitive.sweep_deg / 5.0))))
    coords: list[list[float]] = [[float(primitive.start[0]), float(primitive.start[1])]]
    for step in range(1, steps):
        px, py = arc_point(primitive, step / steps)
        coords.append([float(px), float(py)])
    coords.append([float(primitive.end[0]), float(primitive.end[1])])
    return coords


def _closure_summary_dict(closure_result: Any) -> dict[str, Any]:
    return {
        "misclosure_ft": (
            closure_result.misclosure_ft if closure_result.misclosure_available else None
        ),
        "misclosure_x_ft": (
            closure_result.misclosure_x_ft if closure_result.misclosure_available else None
        ),
        "misclosure_y_ft": (
            closure_result.misclosure_y_ft if closure_result.misclosure_available else None
        ),
        "misclosure_available": closure_result.misclosure_available,
        "area_sq_ft": closure_result.area_sq_ft if closure_result.area_available else None,
        "area_acres": closure_result.area_acres if closure_result.area_available else None,
        "area_available": closure_result.area_available,
        "perimeter_ft": (
            closure_result.perimeter_ft if closure_result.perimeter_available else None
        ),
        "perimeter_available": closure_result.perimeter_available,
        "closure_passed": closure_result.closure_passed,
        "angle_check_passed": closure_result.angle_check_passed,
        "curve_consistency_passed": closure_result.curve_consistency_passed,
        "warnings": list(closure_result.warnings),
    }


def _build_geojson_payload(
    csv_path: str,
    calls: list[Any],
    closure_result: Any,
    geometry: PlotGeometry,
    *,
    geometry_verified: bool,
) -> dict[str, Any]:
    """Build a local-feet GeoJSON FeatureCollection without fabricating geographic CRS."""
    from mp_models.plot import plot_point_of_beginning

    pob = plot_point_of_beginning(geometry) or (0.0, 0.0)
    calls_by_id = {f"call-{idx}": call for idx, call in enumerate(calls, 1)}

    features: list[dict[str, Any]] = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [float(pob[0]), float(pob[1])]},
            "properties": {
                "feature_kind": "point_of_beginning",
                "coordinate_frame": "local_feet",
                "label": "POB",
            },
        }
    ]

    boundary_coords: list[list[float]] = []
    course_features: list[dict[str, Any]] = []
    for prim in geometry.primitives:
        seg = _primitive_geojson_coords(prim)
        if not boundary_coords:
            boundary_coords.extend(seg)
        elif boundary_coords[-1] == seg[0]:
            boundary_coords.extend(seg[1:])
        else:
            boundary_coords.extend(seg)

        call = calls_by_id.get(prim.call_id)
        course_features.append(
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": seg},
                "properties": {
                    "feature_kind": "course",
                    "call_id": prim.call_id,
                    "kind": prim.kind,
                    "course": call.course if call is not None else None,
                    "direction_text": call.direction_text if call is not None else None,
                    "distance_ft": call.distance_ft if call is not None else None,
                    "length_ft": float(prim.length_ft),
                    "coordinate_frame": "local_feet",
                },
            }
        )

    if len(boundary_coords) >= 2 and len(geometry.chains) <= 1:
        is_closed_polygon = (
            geometry_verified
            and geometry.completeness == "complete"
            and len(geometry.chains) == 1
            and len(boundary_coords) >= 3
        )
        ring: list[list[float]] = []
        if is_closed_polygon:
            dx = boundary_coords[-1][0] - boundary_coords[0][0]
            dy = boundary_coords[-1][1] - boundary_coords[0][1]
            if math.hypot(dx, dy) <= 0.01:
                ring = [*boundary_coords[:-1], list(boundary_coords[0])]
            else:
                ring = [*boundary_coords, list(boundary_coords[0])]
        if len(ring) >= 4:
            # RFC 7946 §3.1.6 requires counter-clockwise exterior ring winding order.
            signed_area_2x = sum(
                x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:], strict=False)
            )
            if signed_area_2x < 0:
                ring = ring[::-1]
            boundary_geom: dict[str, Any] = {"type": "Polygon", "coordinates": [ring]}
        else:
            boundary_geom = {"type": "LineString", "coordinates": boundary_coords}
        features.append(
            {
                "type": "Feature",
                "geometry": boundary_geom,
                "properties": {
                    "feature_kind": "boundary",
                    "coordinate_frame": "local_feet",
                    "geometry_verified": geometry_verified,
                    "source_review_status": "unreviewed",
                },
            }
        )

    features.extend(course_features)

    summary_fields = _closure_summary_dict(closure_result)
    shared_meta = {
        "coordinate_frame": "local_feet",
        "geographic_crs_established": False,
        "geometry_verified": geometry_verified,
        "source_review_status": "unreviewed",
        "misclosure_ft": summary_fields["misclosure_ft"],
        "area_sq_ft": summary_fields["area_sq_ft"],
        "perimeter_ft": summary_fields["perimeter_ft"],
        "warnings": summary_fields["warnings"],
    }
    return {
        "type": "FeatureCollection",
        "crs": None,
        "metadata": {
            "schema_version": "1.0",
            "source_csv": str(csv_path),
            "units": "feet",
            **shared_meta,
            **summary_fields,
            "plot_completeness": geometry.completeness,
            "geometry_hash": geometry.geometry_hash,
            "unresolved": [u.model_dump(mode="json") for u in geometry.unresolved],
        },
        "properties": shared_meta,
        "features": features,
    }


def _build_review_handoff_payload(
    csv_path: str,
    closure_result: Any,
    plot_request: PlotRequest,
    *,
    geometry_verified: bool,
) -> dict[str, Any]:
    """Build a structured JSON handoff consumable by ``mp-review`` / ``metes-review plot``."""
    return {
        "schema_version": "1.0",
        "handoff_kind": "metesparser_to_mp_review",
        "source_csv": str(csv_path),
        "source_review_status": "unreviewed",
        "geometry_verified": geometry_verified,
        "coordinate_frame": "local_feet",
        "geographic_crs_established": False,
        "closure_summary": _closure_summary_dict(closure_result),
        "plot_request": plot_request.model_dump(mode="json"),
    }


def export_command(
    csv_path: str,
    format: str = "geojson",
    output: str | None = None,
    *,
    stated_area: float | None = None,
) -> None:
    """Export calls from CSV to local-feet GeoJSON or an ``mp-review`` handoff artifact.

    Args:
        csv_path: Path to CSV file
        format: Output format (``geojson`` or ``review-handoff`` / ``handoff``, case-insensitive)
        output: Output file path (default: derived from input CSV)
        stated_area: Optional stated area in sq ft for verification check
    """
    from mp_models import non_boundary_marks, roles_need_review
    from mp_verify.plot import prepare_plot

    from .closure_checker import ClosureChecker
    from .csv_builder import CSVBuilder
    from .package_bridge import package_calls

    normalized_fmt = (format or "").strip().lower()
    if normalized_fmt not in _SUPPORTED_EXPORT_FORMATS:
        logger.error(
            "Unsupported export format",
            format=format,
            supported=("geojson", "review-handoff", "handoff"),
        )
        sys.exit(1)

    _validate_stated_area(stated_area)

    csv_file = Path(csv_path)
    if not csv_file.is_file():
        logger.error("CSV file not found", path=csv_path)
        sys.exit(1)

    if output:
        out_file = Path(output)
    elif normalized_fmt == "geojson":
        out_file = csv_file.with_suffix(".geojson")
    else:
        out_file = csv_file.with_name(f"{csv_file.stem}.review-handoff.json")

    try:
        out_file = _require_safe_output_path(out_file)
    except ValueError as exc:
        logger.error("Refusing unsafe output path", path=str(out_file), error=str(exc))
        sys.exit(1)

    command_logger = logger.bind(
        command="export", input_csv=csv_path, format=normalized_fmt, output=str(out_file)
    )
    command_logger.info("Exporting calls from CSV")

    try:
        calls = CSVBuilder.csv_to_calls(csv_path)
        if not calls:
            command_logger.error("No deed calls found in CSV", path=csv_path)
            sys.exit(1)

        closure_result = ClosureChecker.verify_closure(
            calls,
            stated_area_sq_ft=stated_area or 0.0,
        )
        pkg_calls = package_calls(calls)
        role_review = roles_need_review((), pkg_calls)
        non_boundary = non_boundary_marks(pkg_calls)
        geometry_verified = (
            closure_result.is_fully_verified() and not role_review and not non_boundary
        )

        plot_request = _build_plot_request(calls, csv_file)
        prepared = prepare_plot(plot_request)

        if normalized_fmt == "geojson":
            payload = _build_geojson_payload(
                csv_path,
                calls,
                closure_result,
                prepared.geometry,
                geometry_verified=geometry_verified,
            )
        else:
            payload = _build_review_handoff_payload(
                csv_path,
                closure_result,
                prepared.request,
                geometry_verified=geometry_verified,
            )

        _atomic_write_text(out_file, json.dumps(payload, indent=2, allow_nan=False) + "\n")
        command_logger.info(
            "Export written",
            path=str(out_file),
            geometry_verified=geometry_verified,
            source_review_status="unreviewed",
        )
    except SystemExit:
        raise
    except Exception:
        command_logger.exception("Failed to export CSV")
        sys.exit(1)


def _discover_batch_pdfs(inputs: list[str]) -> list[Path]:
    """Resolve and deterministically sort unique PDF files from file/directory inputs."""
    discovered: list[Path] = []
    seen: set[Path] = set()
    for raw in inputs:
        candidate = Path(raw)
        if not candidate.exists():
            logger.error("Batch input path not found", path=raw)
            sys.exit(1)
        if candidate.is_dir():
            items = sorted(
                (p for p in candidate.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf"),
                key=lambda p: str(p),
            )
        else:
            if not candidate.is_file() or candidate.suffix.lower() != ".pdf":
                logger.error("Batch input must be a .pdf file or directory", path=raw)
                sys.exit(1)
            items = [candidate]
        for item in items:
            resolved = item.resolve()
            if resolved not in seen:
                seen.add(resolved)
                discovered.append(item)
    if not discovered:
        logger.error("No PDF files found in batch inputs", inputs=inputs)
        sys.exit(1)
    return discovered


def _assign_batch_csv_names(pdf_files: list[Path]) -> list[tuple[Path, str]]:
    """Assign collision-free CSV filenames under ``output_dir`` for a batch of PDFs."""
    stem_counts: dict[str, int] = {}
    for pdf_file in pdf_files:
        key = pdf_file.stem.casefold()
        stem_counts[key] = stem_counts.get(key, 0) + 1

    used_keys: set[str] = set()
    next_suffix: dict[str, int] = {}
    assigned: list[tuple[Path, str]] = []
    for pdf_file in pdf_files:
        if stem_counts[pdf_file.stem.casefold()] == 1:
            base = pdf_file.stem
        else:
            parent_label = pdf_file.parent.name or "root"
            base = f"{parent_label}_{pdf_file.stem}"
        candidate_stem = base
        exact_key, family_key = csv_namespace_keys(candidate_stem)
        base_key = exact_key
        counter = next_suffix.get(base_key, 2)
        while exact_key in used_keys or family_key in used_keys:
            candidate_stem = f"{base}_{counter}"
            exact_key, family_key = csv_namespace_keys(candidate_stem)
            counter += 1
        next_suffix[base_key] = counter
        used_keys.add(exact_key)
        used_keys.add(family_key)
        assigned.append((pdf_file, f"{candidate_stem}.csv"))
    return assigned


def _batch_verification(outcome: _ExtractOutcome) -> dict[str, Any]:
    """Report the required boundary tracts and preserve non-boundary review details."""
    from mp_models import is_boundary_tract

    closure = outcome.manifest_closure
    tract_reports = []
    boundary_results = []
    for tract, result in outcome.tract_results:
        if is_boundary_tract(tract.tract_type):
            boundary_results.append((tract, result))
            verified = outcome.roles_established and result.is_fully_verified()
            status = "verified" if verified else "unverified"
        else:
            status = "non_boundary"
        tract_reports.append(
            {
                "label": tract.label,
                "type": tract.tract_type.value,
                "status": status,
                "misclosure_ft": result.misclosure_ft if result.misclosure_available else None,
                "call_count": len(tract.calls),
                "warnings": list(result.warnings),
                "failed_checks": [
                    check.model_dump(mode="json")
                    for check in result.checks
                    if check.status in {"failed", "blocked"}
                ],
            }
        )

    if boundary_results and len(boundary_results) < len(outcome.tract_results):
        closure = aggregate_tract_closure(boundary_results)
    warnings = list(closure.warnings)
    warnings.extend(
        f"{check.name} {check.status}: {check.detail}"
        for check in closure.checks
        if check.status in {"failed", "blocked"} and check.detail not in warnings
    )
    return {
        "status": "verified" if outcome.is_verified else "unverified",
        "misclosure_ft": closure.misclosure_ft if closure.misclosure_available else None,
        "warnings": warnings,
        "tracts": tract_reports,
    }


def batch_command(
    inputs: list[str],
    output_dir: str,
    *,
    llm_provider: str | None = None,
    no_cache: bool = False,
    audit: bool = False,
    escalate_policy: EscalationPolicy = "never",
    escalate_provider: str | None = None,
    escalate_dpi: int | None = None,
    continue_on_error: bool = True,
    summary_json: str | None = None,
    skip_llm_normalize: bool = True,
    triage_primary_pages: bool = False,
) -> None:
    """Run extraction and canonical CSV verification across a batch of PDFs.

    Args:
        inputs: List of PDF file paths and/or directories containing PDFs
        output_dir: Directory for output CSVs and batch summary JSON
        llm_provider: Optional LLM provider override
        no_cache: Disable LLM response caching
        audit: Record full audit trail and write audit sidecars
        escalate_policy: Blind high-DPI OCR escalation policy
        escalate_provider: Optional LLM provider override for escalation pass
        escalate_dpi: Optional render DPI for escalated OCR images (1-600)
        continue_on_error: Continue remaining PDFs if one errors (False for fail-fast)
        summary_json: Optional explicit summary JSON path
        skip_llm_normalize: Bypass Stage 3 LLM normalization (default: True; pass False to run Stage 3)
        triage_primary_pages: Opt-in to locate legal pages before primary OCR (always retains page 1)
    """
    validated_policy, normalized_esc_provider, validated_dpi = _validate_escalation_and_keys(
        escalate_policy, escalate_provider, escalate_dpi
    )

    pdf_files = _discover_batch_pdfs(inputs)
    assigned_pairs = _assign_batch_csv_names(pdf_files)

    try:
        out_dir = _require_safe_output_path(Path(output_dir), is_dir=True)
    except ValueError as exc:
        logger.error("Refusing unsafe output directory", path=output_dir, error=str(exc))
        sys.exit(1)
    summary_path = Path(summary_json) if summary_json else out_dir / "batch-summary.json"
    try:
        summary_path = _require_safe_output_path(summary_path)
        # On case-insensitive volumes, resolve() can retain two spellings of one file.
        if summary_path.exists() and any(summary_path.samefile(pdf) for pdf in pdf_files):
            raise ValueError("Batch summary would replace an input PDF")
        out_dir.mkdir(parents=True, exist_ok=True)
        if (
            summary_path.parent.exists()
            and summary_path.parent.samefile(out_dir)
            and any(
                is_csv_artifact(Path(csv_name), summary_path.name) for _, csv_name in assigned_pairs
            )
        ):
            raise ValueError("Batch summary would replace a deed output")
    except (OSError, ValueError) as exc:
        logger.error("Refusing unsafe batch summary path", path=str(summary_path), error=str(exc))
        sys.exit(1)

    entries: list[dict[str, Any]] = []
    stopped_early = False

    for pdf_file, csv_name in assigned_pairs:
        target_csv = str(out_dir / csv_name)
        run_id = str(uuid.uuid4())
        ctx = {
            "command": "batch",
            "input_pdf": str(pdf_file),
            "output_csv": target_csv,
            "run_id": run_id,
        }
        structlog.contextvars.bind_contextvars(**ctx)
        command_logger = logger.bind(**ctx)
        command_logger.info("Processing deed PDF in batch")

        try:
            outcome = _extract_and_publish(
                pdf_file,
                target_csv,
                llm_provider=llm_provider,
                no_cache=no_cache,
                audit=audit,
                validated_policy=validated_policy,
                normalized_esc_provider=normalized_esc_provider,
                validated_dpi=validated_dpi,
                command_logger=command_logger,
                skip_llm_normalize=skip_llm_normalize,
                triage_primary_pages=triage_primary_pages,
            )
            entries.append(
                {
                    "input_pdf": str(pdf_file),
                    **_batch_verification(outcome),
                    "call_count": outcome.call_count,
                    "output_csv": outcome.written_paths[0],
                    "output_files": outcome.written_paths,
                    "source_review_status": "unreviewed",
                }
            )
        except Exception as exc:
            command_logger.exception("Failed to process PDF in batch")
            entries.append(
                {
                    "input_pdf": str(pdf_file),
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                    "misclosure_ft": None,
                    "call_count": 0,
                    "output_csv": None,
                    "output_files": [],
                    "source_review_status": "unreviewed",
                    "warnings": [],
                    "tracts": [],
                }
            )
            if not continue_on_error:
                stopped_early = True
                break
        finally:
            structlog.contextvars.clear_contextvars()

    verified_count = sum(1 for item in entries if item["status"] == "verified")
    unverified_count = sum(1 for item in entries if item["status"] == "unverified")
    error_count = sum(1 for item in entries if item["status"] == "error")

    summary_payload = {
        "schema_version": "1.0",
        "output_dir": str(out_dir),
        "total_discovered": len(pdf_files),
        "total_processed": len(entries),
        "counts": {
            "verified": verified_count,
            "unverified": unverified_count,
            "error": error_count,
        },
        "stopped_early": stopped_early,
        "source_review_status": "unreviewed",
        "items": entries,
    }
    _atomic_write_text(
        summary_path,
        json.dumps(summary_payload, indent=2, allow_nan=False) + "\n",
    )
    logger.info(
        "Batch summary written",
        path=str(summary_path),
        verified=verified_count,
        unverified=unverified_count,
        errors=error_count,
    )

    if error_count > 0 or stopped_early:
        sys.exit(1)


def compare_runs_command(runs_dir: str | None = None, pdf_filter: str | None = None) -> None:
    """Compare extraction runs across prompt versions."""
    from .run_registry import format_comparison_table, load_run_manifests

    resolved_dir = Path(runs_dir) if runs_dir else RUNS_DIR
    command_logger = logger.bind(command="compare-runs", runs_dir=str(resolved_dir))
    command_logger.info("Comparing runs")

    try:
        manifests = load_run_manifests(resolved_dir)
        command_logger.info("Loaded run manifests", count=len(manifests))
        output = format_comparison_table(manifests, pdf_filter=pdf_filter)
        print(output)
    except Exception:
        command_logger.exception("Failed to compare runs")
        sys.exit(1)


def _add_pipeline_options(subparser: argparse.ArgumentParser) -> None:
    """Attach shared LLM, cache, audit, and OCR escalation flags to a parser."""
    import argparse

    subparser.add_argument(
        "--llm-provider",
        choices=["openai", "gemini", "openrouter"],
        help="LLM provider to use (overrides METESPARSER_LLM_PROVIDER env var)",
    )
    subparser.add_argument(
        "--no-cache",
        action="store_true",
        default=False,
        help="Disable LLM response caching (re-query the LLM for every call)",
    )
    subparser.add_argument(
        "--audit",
        action="store_true",
        default=False,
        help="Record full audit trail and write .audit.json and .audit.html sidecars",
    )
    subparser.add_argument(
        "--escalate-policy",
        choices=list(VALID_ESCALATION_POLICIES),
        default="never",
        help="Blind high-DPI OCR escalation policy (default: never)",
    )
    subparser.add_argument(
        "--escalate-provider",
        choices=list(_PROVIDER_API_KEY_ENV),
        default=None,
        help="LLM provider override for escalated OCR pass (requires --escalate-policy != never)",
    )
    subparser.add_argument(
        "--escalate-dpi",
        type=int,
        default=None,
        help="Render DPI for escalated OCR images (1-600; default 300 when escalating)",
    )
    subparser.add_argument(
        "--skip-llm-normalize",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "Bypass Stage 3 LLM normalization and rely on deterministic mp-parse normalizer "
            "(default: enabled; pass --no-skip-llm-normalize to run Stage 3)"
        ),
    )
    subparser.add_argument(
        "--triage-primary-pages",
        action="store_true",
        default=False,
        help="Opt-in: locate legal-description pages before primary OCR (always retains page 1 with full-PDF fallback)",
    )


def main() -> None:
    """Main CLI entry point."""
    import argparse

    from dotenv import load_dotenv

    load_dotenv()

    parser = argparse.ArgumentParser(
        description="Metes & Bounds Deed Parser - Extract and verify legal descriptions"
    )
    parser.add_argument(
        "--log-level",
        default=os.getenv("METESPARSER_LOG_LEVEL", "INFO"),
        help="Log level (DEBUG, INFO, WARNING, ERROR, CRITICAL)",
    )
    parser.add_argument(
        "--log-format",
        choices=["console", "json"],
        default=os.getenv("METESPARSER_LOG_FORMAT", "console"),
        help="Log output format",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug logging with callsite metadata",
    )

    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    extract_parser = subparsers.add_parser("extract", help="Extract legal description from PDF")
    extract_parser.add_argument("pdf", help="Path to PDF file")
    extract_parser.add_argument(
        "-o", "--output", help="Output CSV file path (default: derived from input)"
    )
    _add_pipeline_options(extract_parser)

    verify_parser = subparsers.add_parser("verify", help="Verify a CSV file of calls")
    verify_parser.add_argument("csv", help="Path to CSV file")
    verify_parser.add_argument(
        "-a", "--area", type=float, help="Stated area in square feet (for comparison)"
    )

    export_parser = subparsers.add_parser(
        "export", help="Export CSV calls to local-feet GeoJSON or mp-review handoff"
    )
    export_parser.add_argument("csv", help="Path to CSV file")
    export_parser.add_argument(
        "--format",
        default="geojson",
        metavar="{geojson,review-handoff}",
        help="Output format: geojson or review-handoff (default: geojson)",
    )
    export_parser.add_argument(
        "-o", "--output", help="Output file path (default: derived from input CSV)"
    )
    export_parser.add_argument(
        "-a", "--area", type=float, help="Stated area in square feet (for verification check)"
    )

    batch_parser = subparsers.add_parser("batch", help="Extract and verify multiple PDFs")
    batch_parser.add_argument("inputs", nargs="+", help="PDF files and/or directories of PDFs")
    batch_parser.add_argument(
        "-o",
        "--output-dir",
        required=True,
        help="Directory for extracted CSVs and batch-summary.json",
    )
    _add_pipeline_options(batch_parser)
    batch_parser.add_argument(
        "--fail-fast",
        action="store_true",
        default=False,
        help="Stop processing remaining PDFs after the first error",
    )
    batch_parser.add_argument(
        "--summary-json",
        default=None,
        help="Path for JSON batch summary (default: <output-dir>/batch-summary.json)",
    )

    compare_parser = subparsers.add_parser("compare-runs", help="Compare extraction runs")
    compare_parser.add_argument(
        "--runs-dir", help="Directory containing run manifests (default: output/runs/)"
    )
    compare_parser.add_argument("--pdf", help="Filter by PDF name (substring match)")

    args = parser.parse_args()

    try:
        configured_level = "DEBUG" if args.debug else args.log_level
        configure_logging(
            level=configured_level,
            log_format=args.log_format,
            debug=args.debug,
            take_over_root=True,
        )
        logger.debug(
            "Logging configured",
            level=configured_level,
            format=args.log_format,
            debug=args.debug,
        )
    except ValueError as exc:
        parser.error(str(exc))

    if not args.command:
        parser.print_help()
        sys.exit(0)

    if args.command == "extract":
        try:
            validated_policy, normalized_esc_provider, _ = _validate_escalation_args(
                args.escalate_policy, args.escalate_provider, args.escalate_dpi
            )
        except ValueError as exc:
            parser.error(str(exc))

        extra_kwargs: dict[str, Any] = {}
        if args.audit:
            extra_kwargs["audit"] = True
        if validated_policy != "never":
            extra_kwargs["escalate_policy"] = validated_policy
        if normalized_esc_provider is not None:
            extra_kwargs["escalate_provider"] = normalized_esc_provider
        if args.escalate_dpi is not None:
            extra_kwargs["escalate_dpi"] = args.escalate_dpi
        if not args.skip_llm_normalize:
            extra_kwargs["skip_llm_normalize"] = False
        if args.triage_primary_pages:
            extra_kwargs["triage_primary_pages"] = True

        if extra_kwargs:
            extract_command(
                args.pdf,
                args.output,
                args.llm_provider,
                no_cache=args.no_cache,
                **extra_kwargs,
            )
        else:
            extract_command(args.pdf, args.output, args.llm_provider, no_cache=args.no_cache)
    elif args.command == "verify":
        if args.area is not None and (not math.isfinite(args.area) or args.area <= 0):
            parser.error("--area must be a finite positive number")
        verify_command(args.csv, args.area)
    elif args.command == "export":
        if args.area is not None and (not math.isfinite(args.area) or args.area <= 0):
            parser.error("--area must be a finite positive number")
        export_command(args.csv, format=args.format, output=args.output, stated_area=args.area)
    elif args.command == "batch":
        try:
            validated_policy, normalized_esc_provider, _ = _validate_escalation_args(
                args.escalate_policy, args.escalate_provider, args.escalate_dpi
            )
        except ValueError as exc:
            parser.error(str(exc))
        batch_extra: dict[str, Any] = {}
        if not args.skip_llm_normalize:
            batch_extra["skip_llm_normalize"] = False
        if args.triage_primary_pages:
            batch_extra["triage_primary_pages"] = True
        batch_command(
            args.inputs,
            args.output_dir,
            llm_provider=args.llm_provider,
            no_cache=args.no_cache,
            audit=args.audit,
            escalate_policy=validated_policy,
            escalate_provider=normalized_esc_provider,
            escalate_dpi=args.escalate_dpi,
            continue_on_error=not args.fail_fast,
            summary_json=args.summary_json,
            **batch_extra,
        )
    elif args.command == "compare-runs":
        compare_runs_command(args.runs_dir, args.pdf)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
