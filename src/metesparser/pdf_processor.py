"""PDF processing using pluggable LLM providers (``mp_ocr.extract`` facade)."""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Sequence
from importlib import resources
from pathlib import Path
from typing import Any, cast

import mp_models
import structlog
from mp_ocr.extract import PDFProcessor as PackagePDFProcessor
from mp_ocr.extract import compute_llm_confidence
from mp_ocr.preprocessing import count_pdf_pages

from .llm_cache import CachedLLMClient
from .llm_clients import (
    BaseLLMClient,
    GeminiClient,
    LLMClientError,
    OpenAIClient,
    OpenRouterClient,
    _validate_image_paths,
)
from .models import (
    PRIOR_CONVEYANCE_SIGNALS,
    AuditContext,
    ConversionFactors,
    DistanceUnit,
    LegalDescription,
    LLMStageRecord,
    Tract,
    TractType,
    stated_areas_match,
)
from .package_bridge import monolith_audit_context, package_legal_description

logger = structlog.get_logger(__name__)

_PRIOR_CONVEYANCE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(signal, re.IGNORECASE) for signal in PRIOR_CONVEYANCE_SIGNALS
]

__all__ = [
    "BaseLLMClient",
    "CachedLLMClient",
    "GeminiClient",
    "LLMClientError",
    "OpenAIClient",
    "OpenRouterClient",
    "PDFProcessor",
    "_validate_image_paths",
]


def _has_too_few_straight_boundary_calls(calls: Sequence[Any]) -> list[Any] | None:
    """Return non-tie-in calls when fewer than 3 straight calls exist without curves."""
    boundary_calls = [c for c in calls if not c.is_tie_in]
    if len(boundary_calls) < 3 and not any(c.curve_dir or c.radius_ft for c in boundary_calls):
        return boundary_calls
    return None


def _call_with_optional_audit(
    fn: Callable[..., str], arg: str, *, audit: bool, **extra_kwargs: Any
) -> str:
    """Invoke a stage method, passing ``audit`` and supported extra kwargs when accepted."""
    kwargs: dict[str, Any] = dict(extra_kwargs)
    if audit:
        kwargs["audit"] = True
    if not kwargs:
        return fn(arg)
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):  # pragma: no cover - defensive for C callables
        return fn(arg, **kwargs)
    accepts_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    supported = {k: v for k, v in kwargs.items() if accepts_var_kw or k in params}
    return fn(arg, **supported)


class PDFProcessor(PackagePDFProcessor):
    """Process PDF deeds and extract structured legal descriptions (monolith facade)."""

    _compute_llm_confidence = staticmethod(compute_llm_confidence)

    def __init__(
        self,
        api_key: str | None = None,
        *,
        provider: str | None = None,
        client: BaseLLMClient | None = None,
        cache: bool | None = None,
        cache_dir: Path | None = None,
        skip_llm_normalize: bool = False,
        triage_primary_pages: bool = False,
    ) -> None:
        super().__init__(
            api_key=api_key,
            provider=provider,
            client=client,
            cache=cache,
            cache_dir=cache_dir,
            skip_llm_normalize=skip_llm_normalize,
            triage_primary_pages=triage_primary_pages,
        )
        self.prompts_dir = Path(__file__).parent.parent.parent / "prompts"

    def _client_classes(self) -> tuple[Any, Any, Any]:
        """Resolve provider classes from module globals so monkeypatches remain effective."""
        return OpenAIClient, GeminiClient, OpenRouterClient

    def _cached_client_class(self) -> Any:
        """Resolve ``CachedLLMClient`` from module globals so monkeypatches remain effective."""
        return CachedLLMClient

    def _load_prompt(self, prompt_name: str) -> dict[str, Any]:
        """Load a prompt from configured dirs, ``mp_ocr``, or ``metesparser`` package resources."""
        try:
            return super()._load_prompt(prompt_name)
        except FileNotFoundError:
            prompt_file = f"{prompt_name}.yaml"
            prompt_text: str | None = None
            try:
                packaged_prompt = resources.files("metesparser").joinpath("prompts", prompt_file)
                if packaged_prompt.is_file():
                    prompt_text = packaged_prompt.read_text(encoding="utf-8")
            except (ModuleNotFoundError, FileNotFoundError):
                prompt_text = None
            if prompt_text is None:
                raise
            return self._parse_prompt_yaml(prompt_name, prompt_text)

    def process_deed_pdf(
        self,
        pdf_path: str,
        *,
        audit: bool = False,
        skip_llm_normalize: bool | None = None,
        triage_primary_pages: bool | None = None,
    ) -> LegalDescription | tuple[LegalDescription, AuditContext]:
        """Process a deed PDF and return structured LegalDescription.

        Args:
            pdf_path: Path to the deed PDF file.
            audit: When True, return ``(LegalDescription, AuditContext)``
                with full pipeline provenance. Defaults to False.
            skip_llm_normalize: Optional override for bypassing Stage 3 LLM
                normalization (defaults to ``self.skip_llm_normalize``).
            triage_primary_pages: Optional override for multi-page page triage
                (defaults to ``self.triage_primary_pages``).
        """
        processing_logger = logger.bind(pdf_path=pdf_path)
        effective_skip_norm = (
            self.skip_llm_normalize if skip_llm_normalize is None else bool(skip_llm_normalize)
        )
        effective_triage = (
            self.triage_primary_pages
            if triage_primary_pages is None
            else bool(triage_primary_pages)
        )

        def _extract_full_pdf_texts() -> tuple[str, str, list[mp_models.LLMStageRecord] | None]:
            self._audit_stage_records = [] if audit else None
            try:
                processing_logger.info("Extracting legal description from PDF")
                raw_legal = _call_with_optional_audit(
                    self.extract_legal_description, pdf_path, audit=audit
                )
                if effective_skip_norm:
                    norm_legal = raw_legal
                else:
                    processing_logger.info("Normalizing text")
                    norm_legal = _call_with_optional_audit(
                        self.normalize_legal_description,
                        raw_legal,
                        audit=audit,
                        skip_llm_normalize=effective_skip_norm,
                    )
                stages = self.pop_audit_stage_records() if audit else None
            finally:
                self._audit_stage_records = None
            return raw_legal, norm_legal, stages

        def _sync_override_metadata(
            out: LegalDescription | tuple[LegalDescription, AuditContext],
        ) -> LegalDescription | tuple[LegalDescription, AuditContext]:
            if not isinstance(out, tuple):
                return out
            legal_desc, ctx = out
            cfg = dict(ctx.run_metadata.config)
            updates: dict[str, Any] = {}
            if cfg.get("skip_llm_normalize") != effective_skip_norm:
                cfg["skip_llm_normalize"] = effective_skip_norm
                updates["prompt_hash"] = self._compute_prompt_hash(
                    "extract_legal_description" if effective_skip_norm else "normalize_text"
                )
            if effective_triage and not cfg.get("triage_primary_pages"):
                cfg["triage_primary_pages"] = True
            elif not effective_triage and "triage_primary_pages" in cfg:
                cfg.pop("triage_primary_pages", None)
            if cfg != ctx.run_metadata.config or updates:
                updates["config"] = cfg
                ctx.run_metadata = type(ctx.run_metadata).model_validate(
                    {**ctx.run_metadata.model_dump(), **updates}
                )
            return legal_desc, ctx

        if not effective_triage:
            legal_desc_text, normalized_text, llm_stage_records = _extract_full_pdf_texts()
            return _sync_override_metadata(
                self.process_legal_text(
                    pdf_path,
                    legal_desc_text=legal_desc_text,
                    normalized_text=normalized_text,
                    llm_stage_records=llm_stage_records,
                    audit=audit,
                )
            )

        self._audit_stage_records = [] if audit else None
        try:
            processing_logger.info("Extracting legal description from PDF with page triage")
            triage_kwargs: dict[str, Any] = {"audit": audit}
            if skip_llm_normalize is not None:
                triage_kwargs["skip_llm_normalize"] = effective_skip_norm
            legal_desc_text, normalized_text, resolved_pages = (
                self.extract_primary_legal_text_with_triage(pdf_path, **triage_kwargs)
            )
            triage_stage_records = self.pop_audit_stage_records() if audit else None
        finally:
            self._audit_stage_records = None

        is_strict_subset = len(resolved_pages) < count_pdf_pages(pdf_path)
        fallback_reason: str | None = None
        result: LegalDescription | tuple[LegalDescription, AuditContext] | None = None
        try:
            result = self.process_legal_text(
                pdf_path,
                legal_desc_text=legal_desc_text,
                normalized_text=normalized_text,
                llm_stage_records=triage_stage_records,
                audit=audit,
            )
        except ValueError as exc:
            if not is_strict_subset:
                raise
            fallback_reason = (
                f"Triaged pages failed strict parsing ({exc}); falling back to full-PDF extraction"
            )

        if result is not None:
            parsed_desc = result[0] if isinstance(result, tuple) else result
            if is_strict_subset:
                if parsed_desc.num_calls() == 0:
                    fallback_reason = (
                        "Triaged pages parsed to 0 calls; falling back to full-PDF extraction"
                    )
                elif not parsed_desc.tracts:
                    if (
                        few_calls := _has_too_few_straight_boundary_calls(parsed_desc.calls)
                    ) is not None:
                        fallback_reason = (
                            f"Triaged pages yielded only {len(few_calls)} boundary call(s) "
                            "without curves; falling back to full-PDF extraction"
                        )
                else:
                    from mp_models import is_boundary_tract

                    for tract in parsed_desc.tracts:
                        if not is_boundary_tract(tract.tract_type):
                            continue
                        if (
                            few_calls := _has_too_few_straight_boundary_calls(tract.calls)
                        ) is not None:
                            fallback_reason = (
                                f"Triaged pages yielded boundary tract {tract.label!r} with only "
                                f"{len(few_calls)} boundary call(s) without curves; "
                                "falling back to full-PDF extraction"
                            )
                            break
                if fallback_reason is None:
                    from mp_verify import verify_closure

                    pkg_desc = package_legal_description(parsed_desc)
                    if pkg_desc.tracts:
                        stated_area = getattr(pkg_desc, "stated_area_sq_ft", None)
                        if stated_area is not None:
                            verify_res = verify_closure(
                                pkg_desc.all_calls,
                                tracts=pkg_desc.tracts,
                                stated_area_sq_ft=stated_area,
                            )
                        else:
                            verify_res = verify_closure(
                                pkg_desc.all_calls,
                                tracts=pkg_desc.tracts,
                            )
                        closure_passed = all(r.closure_passed for r in verify_res)
                    else:
                        single_res = verify_closure(
                            pkg_desc.calls,
                            stated_area_sq_ft=pkg_desc.stated_area_sq_ft or 0.0,
                        )
                        closure_passed = single_res.closure_passed
                    if not closure_passed:
                        fallback_reason = (
                            "Triaged pages failed closure verification; "
                            "falling back to full-PDF extraction"
                        )
            if fallback_reason is None:
                return _sync_override_metadata(result)

        assert fallback_reason is not None
        processing_logger.warning(fallback_reason, triaged_pages=resolved_pages)
        fb_legal_text, fb_norm_text, fb_stage_records = _extract_full_pdf_texts()
        combined_stages = (
            [*(triage_stage_records or []), *(fb_stage_records or [])] if audit else None
        )
        return _sync_override_metadata(
            self.process_legal_text(
                pdf_path,
                legal_desc_text=fb_legal_text,
                normalized_text=fb_norm_text,
                llm_stage_records=combined_stages,
                audit=audit,
            )
        )

    def process_legal_text(
        self,
        pdf_path: str,
        *,
        legal_desc_text: str,
        normalized_text: str,
        llm_stage_records: Sequence[LLMStageRecord | mp_models.LLMStageRecord] | None = None,
        audit: bool = False,
    ) -> LegalDescription | tuple[LegalDescription, AuditContext]:
        """Parse already-extracted legal description text into structured output."""
        from .call_extractor import CallExtractor
        from .text_parser import TextParser

        processing_logger = logger.bind(pdf_path=pdf_path)

        matched = [p.pattern for p in _PRIOR_CONVEYANCE_PATTERNS if p.search(legal_desc_text)]
        if matched:
            processing_logger.warning(
                "Extracted text may contain prior conveyance language",
                matched_patterns=matched,
            )

        processing_logger.info("Extracting PLSS metadata")
        plss_data = TextParser.extract_plss_metadata(normalized_text)

        processing_logger.info("Extracting Point of Commencement and Point of Beginning")
        poc, pob = TextParser.extract_poc_and_pob(normalized_text)

        processing_logger.info("Extracting area statement")
        stated_area = TextParser.extract_area_statement(normalized_text)

        processing_logger.info("Inferring distance unit")
        inferred_unit = TextParser.infer_distance_unit(normalized_text)
        distance_unit: DistanceUnit = "feet"
        if inferred_unit is not None:
            try:
                ConversionFactors.convert_to_feet(1.0, inferred_unit)
                distance_unit = cast(DistanceUnit, inferred_unit)
            except ValueError:
                processing_logger.warning(
                    "Unsupported inferred distance unit; defaulting to feet",
                    inferred_unit=inferred_unit,
                )
        processing_logger.info("Distance unit resolved", distance_unit=distance_unit)

        ctx: AuditContext | None = None
        if audit:
            ctx = self._build_audit_context(
                pdf_path=pdf_path,
                legal_desc_text=legal_desc_text,
                normalized_text=normalized_text,
                distance_unit=distance_unit,
                llm_stages=llm_stage_records,
            )

        from mp_models import invalid_stated_area_notes, is_boundary_tract

        processing_logger.info("Extracting calls")
        tracts: list[Tract] = []
        calls = CallExtractor.extract_calls(
            normalized_text, distance_unit=distance_unit, audit_context=ctx, tracts=tracts
        )

        processing_logger.info("Marking tie-in calls")
        legal_poc_description: str | None
        if tracts:
            tracts = [
                tract.model_copy(
                    update={"calls": CallExtractor.enrich_calls_with_azimuths(tract.calls)}
                )
                for tract in tracts
            ]
            if (
                len(tracts) == 1
                and tracts[0].poc_description is None
                and poc
                and not tracts[0].skipped_courses
            ):
                marked = CallExtractor.mark_tie_in_calls(tracts[0].calls, poc_description=poc)
                if marked and not all(c.is_tie_in for c in marked):
                    tracts[0] = tracts[0].model_copy(update={"calls": marked})
            non_empty_boundary = [
                tract for tract in tracts if is_boundary_tract(tract.tract_type) and tract.calls
            ]
            if non_empty_boundary:
                active_tracts = [
                    tract for tract in tracts if tract.tract_type != TractType.EASEMENT
                ]
                calls = [call for tract in active_tracts for call in tract.calls]
            else:
                active_tracts = tracts
                calls = [call for tract in tracts for call in tract.calls]
            legal_poc_description = next(
                (tract.poc_description for tract in active_tracts if tract.poc_description),
                None,
            )
            if (
                legal_poc_description is None
                and len(tracts) == 1
                and tracts[0].poc_description is None
            ):
                legal_poc_description = poc or None
        else:
            calls = CallExtractor.enrich_calls_with_azimuths(calls)
            calls = CallExtractor.mark_tie_in_calls(calls, poc_description=poc if poc else None)
            legal_poc_description = poc or None

        area_notes = list(
            dict.fromkeys(
                detail
                for call in (*calls, *(c for tract in tracts for c in tract.calls))
                for detail in invalid_stated_area_notes(call.notes)
            )
        )
        has_invalid_stated_area = bool(area_notes) or (
            not calls
            and not any(tract.calls for tract in tracts)
            and stated_area is not None
            and stated_area["value_sq_ft"] <= 0
        )
        if has_invalid_stated_area:
            processing_logger.warning(
                "Ignoring non-positive stated area",
                stated_area_sq_ft=(
                    stated_area["value_sq_ft"]
                    if stated_area is not None and stated_area["value_sq_ft"] <= 0
                    else area_notes
                ),
            )
            if ctx is not None and ctx.extraction_record is not None:
                ctx.extraction_record = ctx.extraction_record.model_copy(
                    update={
                        "confidence_signals": {
                            **ctx.extraction_record.confidence_signals,
                            "valid_stated_area": False,
                        }
                    }
                )

        processing_logger.info("Extracting deed clauses")
        clauses = TextParser.extract_deed_clauses(normalized_text)

        processing_logger.info("Extracting subdivision reference")
        subdivision_ref = TextParser.extract_subdivision_reference(normalized_text)

        processing_logger.info("Extracting witness trees")
        witness_trees = TextParser.extract_witness_trees(normalized_text)

        processing_logger.info("Extracting coordinate system")
        coordinate_system, fips_code = TextParser.extract_coordinate_system(normalized_text)

        valid_stated_area = stated_area if stated_area and stated_area["value_sq_ft"] > 0 else None
        boundary_tracts = [tract for tract in tracts if is_boundary_tract(tract.tract_type)]
        legal_stated_area_sq_ft: float | None
        if tracts:
            boundary_area = (
                boundary_tracts[0].stated_area_sq_ft
                if len(boundary_tracts) == 1
                and not any(invalid_stated_area_notes(c.notes) for c in boundary_tracts[0].calls)
                else None
            )
            if boundary_area is not None:
                legal_stated_area_sq_ft = boundary_area
                legal_stated_area_approx = (
                    bool(valid_stated_area["approximate"])
                    if valid_stated_area is not None
                    and stated_areas_match(valid_stated_area["value_sq_ft"], boundary_area)
                    else False
                )
            else:
                legal_stated_area_sq_ft = None
                legal_stated_area_approx = False
        else:
            legal_stated_area_sq_ft = (
                valid_stated_area["value_sq_ft"] if valid_stated_area else None
            )
            legal_stated_area_approx = (
                bool(valid_stated_area["approximate"]) if valid_stated_area else False
            )

        legal_desc = LegalDescription(
            poc_description=legal_poc_description,
            pob_description=pob or None,
            calls=calls,
            tracts=tracts,
            source_doc=Path(pdf_path).name,
            exhibit=None,
            page=None,
            survey_date=None,
            basis_of_bearing=TextParser.extract_basis_of_bearing(normalized_text),
            datum=None,
            distance_unit=distance_unit,
            section=plss_data.get("section"),
            township=plss_data.get("township"),
            range=plss_data.get("range"),
            principal_meridian=plss_data.get("principal_meridian"),
            aliquot=plss_data.get("aliquot"),
            surveyor_certification=TextParser.extract_surveyor_certification(normalized_text),
            prior_conveyance=TextParser.extract_prior_conveyance(normalized_text),
            clauses=clauses,
            subdivision_ref=subdivision_ref,
            witness_trees=witness_trees,
            coordinate_system=coordinate_system,
            fips_code=fips_code,
            stated_area_sq_ft=legal_stated_area_sq_ft,
            stated_area_approximate=legal_stated_area_approx,
        )

        processing_logger.info("Extracted calls", count=legal_desc.num_calls())

        if not audit:
            return legal_desc

        assert ctx is not None  # guaranteed when audit=True
        return legal_desc, ctx

    def _build_audit_context(
        self,
        *,
        pdf_path: str,
        legal_desc_text: str,
        normalized_text: str,
        distance_unit: str,
        parser_version: str = "unknown",
        llm_stages: Sequence[LLMStageRecord | mp_models.LLMStageRecord] | None = None,
    ) -> AuditContext:
        """Build a monolith ``AuditContext`` via ``mp_ocr.extract.PDFProcessor``."""
        import metesparser  # noqa: PLW0406 – local import to read __version__

        resolved_version = (
            metesparser.__version__ if parser_version == "unknown" else parser_version
        )
        pkg_stages = (
            None
            if llm_stages is None
            else [
                stage
                if isinstance(stage, mp_models.LLMStageRecord)
                else mp_models.LLMStageRecord.model_validate(stage.model_dump())
                for stage in llm_stages
            ]
        )
        pkg_ctx = super()._build_audit_context(
            pdf_path=pdf_path,
            legal_desc_text=legal_desc_text,
            normalized_text=normalized_text,
            distance_unit=distance_unit,
            parser_version=resolved_version,
            llm_stages=pkg_stages,
        )
        return monolith_audit_context(pkg_ctx)
