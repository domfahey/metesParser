"""Extract individual deed calls from legal descriptions.

Parses normalized text to create structured DeedCall objects.
Rule-based extraction -- no AI/LLM involved.
"""

from __future__ import annotations

import logging
import re

import structlog
from mp_bearing import (
    bearing_to_azimuth,
    due_cardinal_to_azimuth,
    parse_quadrant_bearing,
    quadrant_to_azimuth,
)
from mp_models import (
    AuditContext,
    CallAudit,
    ConversionFactors,
    CurveDirection,
    CurveType,
    DeedCall,
    SkippedCourse,
    Tract,
    mark_non_boundary,
    mark_roles_review,
    roles_need_review,
)
from pydantic import ValidationError

from .call_audit import _assemble_call_notes
from .call_audit import _audit_single_call as _audit_single_call
from .call_audit import _call_hash as _call_hash
from .call_audit import _call_preview as _call_preview
from .call_audit import _clean_validation_error as _clean_validation_error
from .call_audit import _distance_audit_source as _distance_audit_source
from .call_audit import _tangent_not_stated as _tangent_not_stated
from .curve_extract import _ALONG_RADIAL_PATTERN as _ALONG_RADIAL_PATTERN
from .curve_extract import _BEARING_AHEAD as _BEARING_AHEAD
from .curve_extract import _BEARING_DEGREE_PREFIX as _BEARING_DEGREE_PREFIX
from .curve_extract import _CENTER_ELEMENT as _CENTER_ELEMENT
from .curve_extract import _CHORD_BEARING_LEAD as _CHORD_BEARING_LEAD
from .curve_extract import _CHORD_LENGTH_AFTER_BEARING as _CHORD_LENGTH_AFTER_BEARING
from .curve_extract import _CHORD_LENGTH_IN_CLAUSE as _CHORD_LENGTH_IN_CLAUSE
from .curve_extract import _CHORD_PREFIX_PATTERN as _CHORD_PREFIX_PATTERN
from .curve_extract import _CHORD_SUBJECT as _CHORD_SUBJECT
from .curve_extract import _CLAUSE_END as _CLAUSE_END
from .curve_extract import _CLAUSE_LINK as _CLAUSE_LINK
from .curve_extract import _CLAUSE_VERB as _CLAUSE_VERB
from .curve_extract import _COMPOUND_JOINER as _COMPOUND_JOINER
from .curve_extract import _CURVE_GEOMETRY_KEYS as _CURVE_GEOMETRY_KEYS
from .curve_extract import _DEGREE_OF_CURVE_PREFIX as _DEGREE_OF_CURVE_PREFIX
from .curve_extract import _ENDPOINT_ON_CURVE as _ENDPOINT_ON_CURVE
from .curve_extract import _LABEL_WINDOW as _LABEL_WINDOW
from .curve_extract import _LENGTH_LABELS as _LENGTH_LABELS
from .curve_extract import _LENGTH_TOKEN as _LENGTH_TOKEN
from .curve_extract import _MALFORMED_CURVE_ANGLE as _MALFORMED_CURVE_ANGLE
from .curve_extract import _MALFORMED_CURVE_NUMBER as _MALFORMED_CURVE_NUMBER
from .curve_extract import _MALFORMED_LABELLED_CURVE_LENGTH as _MALFORMED_LABELLED_CURVE_LENGTH
from .curve_extract import _RADIAL_ELEMENT_PATTERN as _RADIAL_ELEMENT_PATTERN
from .curve_extract import _RADIAL_PREFIX_PATTERN as _RADIAL_PREFIX_PATTERN
from .curve_extract import _RADIAL_RADIUS_AFTER_BEARING as _RADIAL_RADIUS_AFTER_BEARING
from .curve_extract import _RADIAL_SUBJECT as _RADIAL_SUBJECT
from .curve_extract import _SCI_DEGREE_ANGLE as _SCI_DEGREE_ANGLE
from .curve_extract import _TANGENT_STATEMENT_PATTERN as _TANGENT_STATEMENT_PATTERN
from .curve_extract import _UNITLESS_LABELLED_LENGTH as _UNITLESS_LABELLED_LENGTH
from .curve_extract import _UNREAD_CLAUSE as _UNREAD_CLAUSE
from .curve_extract import _UNREAD_QUADRANT as _UNREAD_QUADRANT
from .curve_extract import ARC_COMPUTED_NOTE as ARC_COMPUTED_NOTE
from .curve_extract import ARC_COMPUTED_RULE as ARC_COMPUTED_RULE
from .curve_extract import CURVE_KEYWORD_PATTERN as CURVE_KEYWORD_PATTERN
from .curve_extract import CURVE_LENGTH_AMBIGUOUS_NOTE as CURVE_LENGTH_AMBIGUOUS_NOTE
from .curve_extract import CURVE_PATTERN as CURVE_PATTERN
from .curve_extract import CURVE_WORD as CURVE_WORD
from .curve_extract import LENGTH_NOT_DETERMINED_NOTE as LENGTH_NOT_DETERMINED_NOTE
from .curve_extract import LENGTH_NOT_DETERMINED_RULE as LENGTH_NOT_DETERMINED_RULE
from .curve_extract import RADIUS_CONFLICT_NOTE as RADIUS_CONFLICT_NOTE
from .curve_extract import TANGENT_NOT_STATED_NOTE as TANGENT_NOT_STATED_NOTE
from .curve_extract import _ambiguous_course_lengths as _ambiguous_course_lengths
from .curve_extract import _apply_radial_length as _apply_radial_length
from .curve_extract import _boundary_course_text as _boundary_course_text
from .curve_extract import _clause_roles as _clause_roles
from .curve_extract import _course_distance_text as _course_distance_text
from .curve_extract import _course_length_groups as _course_length_groups
from .curve_extract import _curve_bearing_spans as _curve_bearing_spans
from .curve_extract import _curve_lengths as _curve_lengths
from .curve_extract import _CurveLength as _CurveLength
from .curve_extract import _describes_curve as _describes_curve
from .curve_extract import _is_bearing_degree as _is_bearing_degree
from .curve_extract import _is_degree_of_curve as _is_degree_of_curve
from .curve_extract import _malformed_curve_element_error as _malformed_curve_element_error
from .curve_extract import _reference_bearing as _reference_bearing
from .curve_extract import _resolve_curve_distance, _resolve_curve_positioning
from .curve_extract import _runs_along_radial as _runs_along_radial
from .curve_extract import _stated_unread_bearing as _stated_unread_bearing
from .curve_extract import _without_reference_bearings as _without_reference_bearings
from .curve_extract import extract_curve_info as extract_curve_info
from .curve_tangents import _resolve_curve_tangent
from .dms_forms import _BEARING_PART as _BEARING_PART
from .dms_forms import _CARDINAL_ONLY_PATTERN as _CARDINAL_ONLY_PATTERN
from .dms_forms import _COMMA_WORD_DMS as _COMMA_WORD_DMS
from .dms_forms import _COMPACT_DMS_BEARING as _COMPACT_DMS_BEARING
from .dms_forms import _CURVE_LABEL_PATTERNS as _CURVE_LABEL_PATTERNS
from .dms_forms import _CURVE_LABELS as _CURVE_LABELS
from .dms_forms import _DASHED_LABEL_BEFORE as _DASHED_LABEL_BEFORE
from .dms_forms import _DEG_MARK as _DEG_MARK
from .dms_forms import _DUE_COURSE_BEARING as _DUE_COURSE_BEARING
from .dms_forms import _EW as _EW
from .dms_forms import _HYPHEN_MARKED_DMS_BEARING as _HYPHEN_MARKED_DMS_BEARING
from .dms_forms import _IDENTIFIER_BEFORE as _IDENTIFIER_BEFORE
from .dms_forms import _IDENTIFIER_WORDS as _IDENTIFIER_WORDS
from .dms_forms import _INCOMPLETE_BEARING_NOTES as _INCOMPLETE_BEARING_NOTES
from .dms_forms import _MARK_END as _MARK_END
from .dms_forms import _MARKED_DMS_BEARING as _MARKED_DMS_BEARING
from .dms_forms import _MIN_MARK as _MIN_MARK
from .dms_forms import _N as _N
from .dms_forms import _OUT_OF_RANGE_BEARING as _OUT_OF_RANGE_BEARING
from .dms_forms import _SEC_MARK as _SEC_MARK
from .dms_forms import _SEGMENT_BREAK as _SEGMENT_BREAK
from .dms_forms import _TAIL_WORD_WINDOW as _TAIL_WORD_WINDOW
from .dms_forms import AMBIGUOUS_DECIMAL_DEGREES_NOTE as AMBIGUOUS_DECIMAL_DEGREES_NOTE
from .dms_forms import PACKED_DMS_PATTERN as PACKED_DMS_PATTERN
from .dms_forms import _course_bearing_spans as _course_bearing_spans
from .dms_forms import _ends_with as _ends_with
from .dms_forms import _expand_comma_word_dms as _expand_comma_word_dms
from .dms_forms import _expand_compact_dms as _expand_compact_dms
from .dms_forms import _expand_curve_labels as _expand_curve_labels
from .dms_forms import _expand_hyphen_marked_dms as _expand_hyphen_marked_dms
from .dms_forms import _expand_marked_dms as _expand_marked_dms
from .dms_forms import _format_quadrant as _format_quadrant
from .dms_forms import _has_out_of_range_bearing as _has_out_of_range_bearing
from .dms_forms import _is_ambiguous_decimal_bearing as _is_ambiguous_decimal_bearing
from .dms_forms import _normalize_bearing_forms as _normalize_bearing_forms
from .dms_forms import _normalize_bearing_segments as __normalize_bearing_segments_impl
from .dms_forms import _without_incomplete_bearing_note as _without_incomplete_bearing_note
from .dms_forms import enrich_calls_with_azimuths as enrich_calls_with_azimuths
from .dms_forms import extract_direction as extract_direction
from .dms_forms import extract_distance_alternate as extract_distance_alternate
from .lengths import AmbiguousCourseLengthError
from .metadata import (
    COURSE_LENGTH_AMBIGUOUS_NOTE,
    analyze_course_lists,
    detect_meander,
    extract_area_statement,
    extract_course_clause,
    extract_pob,
    extract_poc,
    is_indefinite_call,
    read_course_length,
    read_standalone_inch_length,
    split_call_fragments,
)
from .metadata import PASSING_PIECE as PASSING_PIECE
from .metadata import bracket_groups as bracket_groups
from .misread_quadrant import _block_misread_quadrant
from .monuments import classify_monument, classify_monument_status
from .normalizer import (
    AMBIGUOUS_DECIMAL_WRAP_ERROR,
    _has_unresolved_decimal_wrap,
    _join_decimal_wraps,
)
from .normalizer import normalize_legal_description as normalize_legal_description
from .record_calls import _ADJOINER_BEFORE as _ADJOINER_BEFORE
from .record_calls import _CONCAVITY_CLAUSE as _CONCAVITY_CLAUSE
from .record_calls import _CONCAVITY_DIRECTION as _CONCAVITY_DIRECTION
from .record_calls import _COURSE_DIRECTION_WORD as _COURSE_DIRECTION_WORD
from .record_calls import _GROUP_MEASURED_LABEL as _GROUP_MEASURED_LABEL
from .record_calls import _GROUP_RECORD_LABEL as _GROUP_RECORD_LABEL
from .record_calls import _GROUP_RECORD_WORD as _GROUP_RECORD_WORD
from .record_calls import _GROUP_SEE as _GROUP_SEE
from .record_calls import _GROUP_SOURCE_LABEL as _GROUP_SOURCE_LABEL
from .record_calls import _GROUP_WIDTH as _GROUP_WIDTH
from .record_calls import _JUXTAPOSED_COURSE_BOUNDARY as _JUXTAPOSED_COURSE_BOUNDARY
from .record_calls import _LATER_BEGINNING as _LATER_BEGINNING
from .record_calls import _LEADING_ENUMERATOR as _LEADING_ENUMERATOR
from .record_calls import _LENGTH_RUN as _LENGTH_RUN
from .record_calls import _MEASURED_AFTER as _MEASURED_AFTER
from .record_calls import _RECORD_AFTER as _RECORD_AFTER
from .record_calls import _RECORD_BEFORE as _RECORD_BEFORE
from .record_calls import _RECORD_MARK_AFTER as _RECORD_MARK_AFTER
from .record_calls import _ROLE_WINDOW as _ROLE_WINDOW
from .record_calls import _THENCE_SEPARATOR as _THENCE_SEPARATOR
from .record_calls import _TIE_AFTER as _TIE_AFTER
from .record_calls import _TIE_BEFORE as _TIE_BEFORE
from .record_calls import MULTIPLE_COURSES_ERROR as MULTIPLE_COURSES_ERROR
from .record_calls import MultipleCoursesError as MultipleCoursesError
from .record_calls import _adjoiner_wording as _adjoiner_wording
from .record_calls import _bearing_pairs as _bearing_pairs
from .record_calls import _BearingPair as _BearingPair
from .record_calls import _blank as _blank
from .record_calls import _boundary_course_reading as _boundary_course_reading
from .record_calls import _complete_courses as _complete_courses
from .record_calls import _course_bearing as _course_bearing
from .record_calls import _course_segments as _course_segments
from .record_calls import _CourseBearing as _CourseBearing
from .record_calls import _group_role as _group_role
from .record_calls import _has_second_course as _has_second_course
from .record_calls import _in_parentheses as _in_parentheses
from .record_calls import _is_curve_segment as _is_curve_segment
from .record_calls import _is_tie_or_adjoiner as _is_tie_or_adjoiner
from .record_calls import _length_count as _length_count
from .record_calls import _lengths_outside_bearings as _lengths_outside_bearings
from .record_calls import _measured_labels as _measured_labels
from .record_calls import _noted_record_calls as _noted_record_calls
from .record_calls import _parenthetical_notes as _parenthetical_notes
from .record_calls import _prepare_course_text as _prepare_course_text
from .record_calls import _PreparedCourse as _PreparedCourse
from .record_calls import _record_label_after as _record_label_after
from .record_calls import _record_spans as _record_spans
from .record_calls import _record_statements as _record_statements
from .record_calls import _RecordScan as _RecordScan
from .record_calls import _RecordStatement as _RecordStatement
from .record_calls import _reference_openers as _reference_openers
from .record_calls import _scan_record_calls as _scan_record_calls
from .record_calls import _segment_course_count as _segment_course_count
from .record_calls import _split_juxtaposed_courses as _split_juxtaposed_courses
from .record_calls import _split_multi_course_fragment as _split_multi_course_fragment
from .record_calls import _states_course_bearing as _states_course_bearing
from .record_calls import _states_own_direction as _states_own_direction
from .record_calls import _verbatim_bearing_matches as _verbatim_bearing_matches
from .record_calls import _verbatim_candidates as _verbatim_candidates
from .record_calls import _verbatim_course_direction as _verbatim_course_direction
from .record_calls import _without_pairs as _without_pairs
from .source_alignment import _ALIGN_ANCHOR_K as _ALIGN_ANCHOR_K
from .source_alignment import _ALIGN_WINDOW as _ALIGN_WINDOW
from .source_alignment import _GAP_BOUNDARY_BEFORE as _GAP_BOUNDARY_BEFORE
from .source_alignment import _GAP_BOUNDARY_END as _GAP_BOUNDARY_END
from .source_alignment import _GAP_LEADING_PUNCT as _GAP_LEADING_PUNCT
from .source_alignment import _MAX_ALIGNED_TOKENS as _MAX_ALIGNED_TOKENS
from .source_alignment import _WORD_TOKEN as _WORD_TOKEN
from .source_alignment import _align_segment_tokens as _align_segment_tokens
from .source_alignment import _align_tokens as _align_tokens
from .source_alignment import _attach_invalid_stated_area_note as _attach_invalid_stated_area_note
from .source_alignment import _audit_restored_records as _audit_restored_records
from .source_alignment import _blank_keeping_lines as _blank_keeping_lines
from .source_alignment import _build_token_index as _build_token_index
from .source_alignment import _gap_boundary_score as _gap_boundary_score
from .source_alignment import _local_sequence_blocks as _local_sequence_blocks
from .source_alignment import _match_blocks as _match_blocks
from .source_alignment import _notes_by_segment as _notes_by_segment
from .source_alignment import _restore_verbatim_records as _restore_verbatim_records
from .source_alignment import _set_aside_non_boundary_text as _set_aside_non_boundary_text
from .source_alignment import _set_aside_notes as _set_aside_notes
from .source_alignment import _set_aside_stop as _set_aside_stop
from .source_alignment import _SourceMap as _SourceMap
from .source_alignment import _uncovered_text_gaps as _uncovered_text_gaps
from .source_alignment import _verbatim_note as _verbatim_note
from .source_alignment import _with_boundary_notes as _with_boundary_notes
from .source_text import _source_excerpt, _SourceText, _verbatim_wording
from .tie_ins import _AND_JOINED as _AND_JOINED
from .tie_ins import _BEGINNING_BLOCK as _BEGINNING_BLOCK
from .tie_ins import _BLOCK_LEAD as _BLOCK_LEAD
from .tie_ins import _CHAINED_CLAUSE as _CHAINED_CLAUSE
from .tie_ins import _CLAUSE_SEPARATOR as _CLAUSE_SEPARATOR
from .tie_ins import _CLOSES_TO_POB_PATTERN as _CLOSES_TO_POB_PATTERN
from .tie_ins import _CLOSING_PHRASE as _CLOSING_PHRASE
from .tie_ins import _COMMENCEMENT_PATTERN as _COMMENCEMENT_PATTERN
from .tie_ins import _COUNT_WORDS as _COUNT_WORDS
from .tie_ins import _COURSE_DISTANCE as _COURSE_DISTANCE
from .tie_ins import _COURSE_EVIDENCE as _COURSE_EVIDENCE
from .tie_ins import _COURSE_INTRO_PATTERN as _COURSE_INTRO_PATTERN
from .tie_ins import _INFERRED_TIE_REASON as _INFERRED_TIE_REASON
from .tie_ins import _INFERRED_TIE_TOLERANCE_FT as _INFERRED_TIE_TOLERANCE_FT
from .tie_ins import _INITIAL_CURVE_PREFIX as _INITIAL_CURVE_PREFIX
from .tie_ins import _LOCATING_BEFORE as _LOCATING_BEFORE
from .tie_ins import _LOOSE_COMMENCEMENT_PATTERN as _LOOSE_COMMENCEMENT_PATTERN
from .tie_ins import _NUMBERED_COURSE_MARKER as _NUMBERED_COURSE_MARKER
from .tie_ins import _PREAMBLE_OPENER as _PREAMBLE_OPENER
from .tie_ins import _PREAMBLE_TIE_COURSES_PATTERN as _PREAMBLE_TIE_COURSES_PATTERN
from .tie_ins import _PREAMBLE_WORD as _PREAMBLE_WORD
from .tie_ins import _RESTATED_POB_PATTERN as _RESTATED_POB_PATTERN
from .tie_ins import _RUNNING_SEPARATOR as _RUNNING_SEPARATOR
from .tie_ins import _SENTENCE_END as _SENTENCE_END
from .tie_ins import _STANDALONE_THENCE as _STANDALONE_THENCE
from .tie_ins import _TRAILING_LEAD as _TRAILING_LEAD
from .tie_ins import COURSE_IN_PREAMBLE_ERROR as COURSE_IN_PREAMBLE_ERROR
from .tie_ins import _course_fragments as _course_fragments
from .tie_ins import _course_region as _course_region
from .tie_ins import _cut_closing_sentence as _cut_closing_sentence
from .tie_ins import _describes_no_courses as _describes_no_courses
from .tie_ins import _inferred_tie_course_count as _inferred_tie_course_count
from .tie_ins import _is_initial_course_prefix as _is_initial_course_prefix
from .tie_ins import _is_outside_region as _is_outside_region
from .tie_ins import _locates_point as _locates_point
from .tie_ins import _mark_commencement_tie_ins as _mark_commencement_tie_ins
from .tie_ins import _mark_inferred_tie_courses as _mark_inferred_tie_courses
from .tie_ins import _mark_preamble_tie_courses as _mark_preamble_tie_courses
from .tie_ins import _mark_restated_pob_tie_lines as _mark_restated_pob_tie_lines
from .tie_ins import _mark_tie_courses_from_wording as _mark_tie_courses_from_wording
from .tie_ins import _preamble_courses as _preamble_courses
from .tie_ins import _preamble_tie_course_count as _preamble_tie_course_count
from .tie_ins import _states_boundary_course as _states_boundary_course
from .tie_ins import _states_complete_course as _states_complete_course
from .tie_ins import _straight_misclosure_ft as _straight_misclosure_ft
from .tie_ins import _trailing_course as _trailing_course
from .tie_ins import _UnextractedCourse as _UnextractedCourse
from .tie_ins import _worded_as_course as _worded_as_course
from .tie_ins import mark_tie_in_calls as mark_tie_in_calls
from .units import LENGTH_NUMBER
from .unreadable_digits import require_readable_measures
from .worded_bearings import read_worded_bearings
from .worded_lengths import read_worded_lengths

logger = structlog.get_logger(__name__)


def _normalize_bearing_segments(segments: list[str]) -> list[str]:
    """Normalize several texts in one pass; each result equals normalizing it alone."""
    return __normalize_bearing_segments_impl(segments, _normalizer=_normalize_bearing_forms)


def _is_debug_logging_enabled() -> bool:
    return logging.getLogger(__name__).isEnabledFor(logging.DEBUG)


def _record_skipped_course(
    call_text: str,
    *,
    source: str,
    course: int,
    source_course: int,
    error_type: str,
    error: str,
    exc: BaseException | None,
    tract_label: str | None,
    audit_context: AuditContext | None,
    skipped_courses: list[SkippedCourse] | None,
) -> None:
    """Record a course non-strict extraction could not parse; never drop it silently.

    With nowhere to record the skip, verification could not learn of it, so the
    course is rejected exactly as in strict mode.
    """
    if audit_context is None and skipped_courses is None:
        raise ValueError(
            f"Malformed course {source_course}: {call_text.strip()!r}: {error}; "
            "skipped course not recorded (pass audit_context or skipped_courses)"
        ) from exc
    skip = SkippedCourse(
        course=course,
        source_course=source_course,
        source_excerpt=_source_excerpt(call_text, fallback=source),
        error_type=error_type,
        error=error,
        tract_label=tract_label,
    )
    payload = {
        "course": course,
        "call_preview": _call_preview(call_text),
        "call_hash": _call_hash(call_text),
        "error": error,
        "error_type": error_type,
    }
    if _is_debug_logging_enabled():
        logger.warning("Skipping malformed call", **payload, call_text=call_text, exc_info=exc)
    else:
        logger.warning("Skipping malformed call", **payload)
    if audit_context is not None:
        audit_context.skipped_courses.append(skip)
    if skipped_courses is not None:
        skipped_courses.append(skip)


def _extract_calls_from_text(
    text: str,
    distance_unit: str = "feet",
    *,
    audit_context: AuditContext | None = None,
    strict: bool = True,
    course_start: int = 1,
    skipped_courses: list[SkippedCourse] | None = None,
    tract_label: str | None = None,
    normalize: bool = True,
    source_text: str | _SourceMap | None = None,
    split_easements: bool = True,
    boundary_notes: tuple[str, ...] = (),
) -> list[DeedCall]:
    """Extract all calls from normalized legal description text.

    Handles exception clauses (EXCEPT, LESS AND EXCEPT, ALSO, INCLUDING)
    and marks calls accordingly. Strip exceptions ("EXCEPTING the westerly 10
    feet thereof") and easements described by their own courses are set aside
    before courses are read (``_set_aside_non_boundary_text``): they never
    become boundary courses, and their verbatim wording is noted on the
    boundary's closing course.

    Args:
        text: Normalized legal description text (should already be normalized)
        distance_unit: Primary distance unit (feet, poles, etc.)
        audit_context: Optional audit context for recording parsing decisions
        strict: Raise with course context when a geometric course is malformed.
            Otherwise the course is recorded as a ``SkippedCourse`` (in
            ``audit_context`` and/or ``skipped_courses``) with its course number
            reserved; with neither supplied it raises as in strict mode.
        skipped_courses: Optional list receiving non-strict skipped courses.
        tract_label: Tract label recorded on skipped courses.
        normalize: Normalize ``text`` first; callers passing already-normalized
            text set False so normalization runs exactly once.
        source_text: The text before normalization (or its ``_SourceMap`` when
            ``text`` is one tract of it); record-call notes are restored to its
            verbatim wording (``_restore_verbatim_records``). Defaults to ``text``
            when ``normalize`` is True.
        split_easements: Set aside easement descriptions; callers that already
            split them into easement tracts pass False.
        boundary_notes: Notes (already verbatim) for the closing course, recorded
            by a caller that set text aside before splitting tracts.

    Returns:
        List of DeedCall objects
    """
    normalized = normalize_legal_description(_SourceText(text)) if normalize else text
    source = (
        normalized.source
        if isinstance(normalized, _SourceText)
        else source_text.source
        if isinstance(source_text, _SourceMap)
        else source_text or text
    )
    if source_text is None and normalize:
        source_text = text
    unblanked = normalized
    normalized, set_aside = _set_aside_non_boundary_text(normalized, easements=split_easements)
    source_map = (
        source_text
        if isinstance(source_text, _SourceMap)
        else _SourceMap(source_text, normalized)
        if source_text
        else None
    )
    if isinstance(source_text, _SourceMap):
        # ``text`` is one tract of the mapped description: search its source wording.
        notes_found = [
            (start, _verbatim_note(prefix + unblanked[start:end].strip(), source_text.source))
            for start, end, prefix in set_aside
        ]
    else:
        notes_found = _set_aside_notes(set_aside, unblanked, source_text)
    notes = [*boundary_notes, *(note for _, note in notes_found)]

    from .tracts import split_boundary_clauses

    # A preamble EXCEPT before any closed boundary never makes the parcel an exception.
    tracts = split_boundary_clauses(normalized)

    calls: list[DeedCall] = []
    # Index in ``audit_context.call_audits`` of each call's audit, by call index.
    audit_index: dict[int, int] = {}
    course_num = course_start

    for tract_text, is_exception_tract in tracts:
        # "BEING Lot 1.01, Block 21 on the tax map ...": a lot reference states no course.
        if _describes_no_courses(tract_text):
            continue
        clause_text = tract_text
        clause_first_call = len(calls)
        # Each extracted course's text, for the tie rules read from the courses' wording.
        clause_texts: list[tuple[str, float | None]] = []
        clause_first_course = course_num
        # Remove a recognized commencement/POB preamble. A description may
        # legitimately begin with its first course and introduce THENCE later.
        thence_match = re.search(r"\bTHENCE\b", tract_text, re.IGNORECASE)
        has_thence_marker = thence_match is not None
        prefix = tract_text[: thence_match.start()] if thence_match else ""
        has_beginning_preamble = re.match(
            r"\s*(?:BEGINNING|COMMENCING|POINT\s+OF\s+BEGINNING|POB|TPOB|RPOB)\b",
            prefix,
            re.IGNORECASE,
        )
        has_initial_course = bool(thence_match and _is_initial_course_prefix(prefix))
        preamble = ""
        if thence_match and (has_beginning_preamble or not has_initial_course):
            opener = _PREAMBLE_OPENER.search(prefix)
            preamble = prefix[opener.start() :] if opener else ""
            tract_text = tract_text[thence_match.start() :]

        # Course-list headers and enumerations are detected once per tract.
        course_lists = analyze_course_lists(tract_text)
        count_mismatches = list(
            zip(course_lists.mismatches, course_lists.mismatch_headers, strict=True)
        )
        if strict and count_mismatches:
            (declared, found), header_text = count_mismatches[0]
            raise ValueError(
                f"Course-list header {header_text!r} states {declared} courses "
                f"but {found} were found"
            )
        has_numbered_course_markers = course_lists.has_numbered_markers
        # Text dropped as preamble is read too: a course there is never lost.
        call_texts = _course_fragments(
            preamble, tract_text, course_lists, split_fragments_fn=split_call_fragments
        )
        starts_with_course = bool(has_beginning_preamble) or has_initial_course
        region = _course_region(call_texts, starts_with_course=starts_with_course)

        source_course = 0
        while source_course < len(call_texts):
            call_text = call_texts[source_course]
            source_course += 1
            if isinstance(call_text, _UnextractedCourse):
                if strict:
                    raise ValueError(f"{call_text.error}: {call_text!s}")
                _record_skipped_course(
                    call_text.text,
                    source=source,
                    course=course_num,
                    source_course=source_course,
                    error_type=call_text.error_type,
                    error=call_text.error,
                    exc=None,
                    tract_label=tract_label,
                    audit_context=audit_context,
                    skipped_courses=skipped_courses,
                )
                course_num += 1
                continue
            try:
                call, raw_direction, azimuth_read = _extract_call(
                    call_text, course=course_num, distance_unit=distance_unit
                )
            except (ValidationError, ValueError, TypeError) as exc:
                if isinstance(exc, ValidationError):
                    # Never leak a raw pydantic dump: keep the validator messages only.
                    exc = _clean_validation_error(exc)
                if isinstance(exc, MultipleCoursesError):
                    pieces = _split_multi_course_fragment(
                        call_text,
                        curve_info_fn=extract_curve_info,
                        normalize_segments=_normalize_bearing_segments,
                    )
                    if len(pieces) > 1:
                        # Each piece is one complete course; extract them in turn.
                        call_texts[source_course - 1 : source_course] = pieces
                        region = _course_region(call_texts, starts_with_course=starts_with_course)
                        source_course -= 1
                        continue
                if _is_outside_region(region, source_course - 1, call_text, exc, tract_text):
                    continue
                if strict:
                    raise ValueError(
                        f"Malformed course {source_course}: {call_text.strip()!r}: {exc}"
                    ) from exc
                _record_skipped_course(
                    call_text,
                    source=source,
                    course=course_num,
                    source_course=source_course,
                    error_type=type(exc).__name__,
                    error=str(exc),
                    exc=exc,
                    tract_label=tract_label,
                    audit_context=audit_context,
                    skipped_courses=skipped_courses,
                )
                # Reserve the course number so the gap stays visible downstream.
                course_num += 1
                continue

            if call is None:
                # Text before the first or after the closing course (cover sheets,
                # exception lists, form text) is not course material, unless it
                # states a complete course.
                if _is_outside_region(region, source_course - 1, call_text, None, tract_text):
                    continue
                # "thence from the beginning point;" or "..., the following two courses and
                # distances;" only introduces the courses after it.
                standalone_thence = re.fullmatch(
                    _STANDALONE_THENCE, call_text, re.I
                ) or _COURSE_INTRO_PATTERN.search(call_text)
                explicit_course = not standalone_thence and (
                    has_thence_marker or has_numbered_course_markers
                )
                if (
                    explicit_course
                    or extract_direction(call_text, strict=False)
                    or re.search(r"\b(?:[NSEW])\s+\d", call_text, re.I)
                    or CURVE_KEYWORD_PATTERN.search(call_text)
                ):
                    if strict:
                        raise ValueError(f"Malformed course {source_course}: {call_text.strip()!r}")
                    _record_skipped_course(
                        call_text,
                        source=source,
                        course=course_num,
                        source_course=source_course,
                        error_type="UnparsedCourse",
                        error="no computable course could be parsed",
                        exc=None,
                        tract_label=tract_label,
                        audit_context=audit_context,
                        skipped_courses=skipped_courses,
                    )
                    course_num += 1
                continue

            if is_exception_tract:
                call = call.model_copy(update={"is_exception": True})
            calls.append(call)
            clause_texts.append((call_text, azimuth_read))

            if audit_context is not None:
                transformations, decisions, flags = _audit_single_call(
                    call_text, call, raw_direction
                )
                audit_index[len(calls) - 1] = len(audit_context.call_audits)
                audit_context.call_audits.append(
                    CallAudit(
                        course=course_num,
                        source_excerpt=_source_excerpt(call_text, fallback=source),
                        transformations=transformations,
                        decisions=decisions,
                        flags=flags,
                    )
                )

            course_num += 1

        calls[clause_first_call:] = _mark_commencement_tie_ins(
            calls[clause_first_call:], clause_text, clause_first_course
        )
        calls[clause_first_call:] = _mark_tie_courses_from_wording(
            calls[clause_first_call:],
            clause_texts,
            prefix,
            [audit_index.get(i) for i in range(clause_first_call, len(calls))],
            audit_context,
        )

        for (declared, found), header_text in count_mismatches:
            # Not silently accepted: a missing or extra course is recorded and
            # blocks closure, exactly as an unparsed course does. The record names
            # the header (its excerpt), not a course; its number is reserved after
            # the tract's courses.
            _record_skipped_course(
                header_text,
                source=source,
                course=course_num,
                source_course=len(call_texts) + 1,
                error_type="CourseCountMismatch",
                error=(
                    f"course-list header {header_text!r} states {declared} courses "
                    f"but {found} were found"
                ),
                exc=None,
                tract_label=tract_label,
                audit_context=audit_context,
                skipped_courses=skipped_courses,
            )
            course_num += 1

    calls = _restore_verbatim_records(calls, normalized, source_map)
    if audit_context is not None:
        _audit_restored_records(audit_context, audit_index, calls)
    return _with_boundary_notes(calls, notes)


def extract_calls(
    text: str,
    distance_unit: str = "feet",
    *,
    audit_context: AuditContext | None = None,
    strict: bool = True,
    skipped_courses: list[SkippedCourse] | None = None,
) -> tuple[list[DeedCall], list[Tract]]:
    """Extract all calls from normalized legal description text.

    Handles multi-tract deeds (TRACT markers, multiple BEGINNINGs,
    EXCEPT/ALSO clauses) and marks calls accordingly.

    Args:
        text: Normalized legal description text (should already be normalized)
        distance_unit: Primary distance unit (feet, poles, etc.)
        audit_context: Optional audit context for recording parsing decisions
        strict: Raise with course context when a geometric course is malformed.
            Otherwise each unparsed course is recorded as a ``SkippedCourse`` in
            ``audit_context`` and/or ``skipped_courses`` (and on its ``Tract``),
            keeps its course number, and blocks verification given that record.
            With neither supplied, an unparsed course raises as in strict mode.
        skipped_courses: Optional list receiving non-strict skipped courses.

    Returns:
        Tuple of (flat_calls, tracts).
        - For single-tract deeds: flat_calls populated, tracts is empty list, when
          the one description is the parcel ("single": ``sole_description_basis``).
          A sole description whose role is not established (r59: easement,
          exception or reservation wording introduces, titles or follows it) is one
          tract with an "inferred" basis instead, its calls marked as below.
        - For multi-tract deeds: flat_calls is the merged list, tracts has
          per-tract Tract objects with independent call lists. Each tract records
          its ``role_basis`` ("heading", "inferred", or "single" for a sole MAIN tract);
          verification and verified export block the whole deed when any tract's
          role is inferred (``mp_models.roles_need_review``), and
          every call then carries the role-review mark
          (``mp_models.mark_roles_review``), the flat calls and each tract's own,
          so no subset of them verifies on its own. Every call of an easement or
          exception tract carries its kind's non-boundary note
          (``mp_models.mark_non_boundary``), so it never verifies as a parcel
          boundary, with or without its tract.
    """
    from mp_models import Tract, TractType

    from .tracts import sole_description_basis, split_into_tracts_with_basis

    normalized = normalize_legal_description(_SourceText(text))
    # Strip exceptions are set aside first: their EXCEPT never splits a tract.
    working, strips = _set_aside_non_boundary_text(normalized, easements=False)
    # The wording around each description is read before anything was set aside.
    based = split_into_tracts_with_basis(working, unblanked=normalized)
    segments = [segment[:3] for segment in based]

    # Single-tract fast path: preserve backward-compatible behavior for the parcel. A sole
    # description whose role is not established (r59: easement or exception wording
    # introduces, titles or follows it) takes the tract path below: one "inferred" tract.
    sole_basis = (
        sole_description_basis(working, based[0][3], normalized)
        if len(segments) == 1 and segments[0][2] == TractType.MAIN
        else None
    )
    if sole_basis == "single":
        flat_calls = _extract_calls_from_text(
            normalized,
            distance_unit,
            audit_context=audit_context,
            course_start=1,
            strict=strict,
            skipped_courses=skipped_courses,
            normalize=False,
            source_text=text,
        )
        area_info = extract_area_statement(normalized)
        if area_info is not None and area_info["value_sq_ft"] <= 0:
            flat_calls = _attach_invalid_stated_area_note(
                flat_calls, area_info["value_sq_ft"], area_info["unit"]
            )
        return flat_calls, []

    source_map = _SourceMap(text, working)
    segment_notes = _notes_by_segment(working, segments, strips, normalized, text)
    deed_invalid_areas: list[tuple[float, str]] = []
    for gap in _uncovered_text_gaps(working, segments):
        gap_area = extract_area_statement(gap)
        if gap_area is not None and gap_area["value_sq_ft"] <= 0:
            deed_invalid_areas.append((gap_area["value_sq_ft"], gap_area["unit"]))

    # Multi-tract path
    all_calls: list[DeedCall] = []
    tract_objects: list[Tract] = []

    for (segment_text, label, tract_type, role_basis), boundary_notes in zip(
        based, segment_notes, strict=True
    ):
        recordable = audit_context is not None or skipped_courses is not None
        tract_skips: list[SkippedCourse] = []
        tract_calls = _extract_calls_from_text(
            segment_text,
            distance_unit,
            audit_context=audit_context,
            course_start=1,
            strict=strict,
            skipped_courses=tract_skips if recordable else None,
            tract_label=label,
            normalize=False,
            source_text=source_map,
            split_easements=False,
            boundary_notes=boundary_notes,
        )
        if skipped_courses is not None:
            skipped_courses.extend(tract_skips)

        # A lot reference whose only described land is excepted from it ("LOT 48 EXCLUDING
        # THAT PART ...") has no courses to compute; beside an easement or another parcel
        # it still fails closed.
        only_exceptions_described = all(
            other_type == TractType.EXCEPTION
            for _, other_label, other_type, _ in based
            if other_label != label
        )
        if (
            not tract_calls
            and strict
            and not (only_exceptions_described and _describes_no_courses(segment_text))
        ):
            raise ValueError(f"Tract {label!r} has no computable calls")
        # A tract whose every course was skipped is kept so its skips block it.
        if not tract_calls and not tract_skips:
            dropped_area = extract_area_statement(segment_text)
            if dropped_area is not None and dropped_area["value_sq_ft"] <= 0:
                deed_invalid_areas.append((dropped_area["value_sq_ft"], dropped_area["unit"]))
            logger.warning(
                "Empty tract after extraction — segment dropped",
                tract_label=label,
                tract_type=tract_type.value,
                segment_length=len(segment_text),
                segment_preview=segment_text[:120],
            )
            continue

        if tract_type == TractType.EXCEPTION:
            tract_calls = [c.model_copy(update={"is_exception": True}) for c in tract_calls]
        # An easement's or exception's calls are never a parcel boundary, wherever
        # they are taken: the note travels with them (with or without this tract).
        tract_calls = mark_non_boundary(tract_calls, tract_type)

        pob_description = extract_pob(segment_text) or None
        poc_description = extract_poc(segment_text) or None
        area_info = extract_area_statement(segment_text)
        stated_area_sq_ft = (
            area_info["value_sq_ft"] if area_info and area_info["value_sq_ft"] > 0 else None
        )
        if area_info is not None and area_info["value_sq_ft"] <= 0:
            tract_calls = _attach_invalid_stated_area_note(
                tract_calls, area_info["value_sq_ft"], area_info["unit"]
            )
        tract = Tract(
            label=label,
            tract_type=tract_type,
            calls=tract_calls,
            skipped_courses=tract_skips,
            poc_description=poc_description,
            pob_description=pob_description,
            stated_area_sq_ft=stated_area_sq_ft,
            role_basis=role_basis,
        )
        tract_objects.append(tract)
        # An easement's legs are never part of a boundary: they stay on its tract.
        if tract_type != TractType.EASEMENT:
            all_calls.extend(tract_calls)

    if deed_invalid_areas and tract_objects:
        for idx, tract in enumerate(tract_objects):
            updated_calls = tract.calls
            for invalid_val, invalid_unit in deed_invalid_areas:
                updated_calls = _attach_invalid_stated_area_note(
                    updated_calls, invalid_val, invalid_unit
                )
            if updated_calls != tract.calls:
                tract_objects[idx] = tract.model_copy(update={"calls": updated_calls})
        all_calls = [
            call
            for tract in tract_objects
            if tract.tract_type != TractType.EASEMENT
            for call in tract.calls
        ]

    # The deed's one described tract is "single" only as the parcel (MAIN by position)
    # whose wording establishes it (r59: ``sole_description_basis``, an allow-list). An
    # EXCEPTION, EASEMENT or ADDITION left alone keeps its "inferred" basis: its type
    # came from the lead or grant introducing it (an easement deed's grant, "EXCEPTING
    # THEREFROM the following described parcel:"), so its parcel is described by
    # reference only and its role still depends on wording (fail closed).
    if len(tract_objects) == 1 and tract_objects[0].tract_type == TractType.MAIN:
        sole = tract_objects[0]
        basis = sole_basis or sole_description_basis(
            working, sole.role_basis or "inferred", normalized
        )
        tract_objects[0] = sole.model_copy(update={"role_basis": basis})

    if roles_need_review(tract_objects):
        # Roles were guessed: every call is marked, each tract's and so the flat list
        # merged from them, so no subset is ever verified or exported on its own, nor
        # once written and re-imported.
        tract_objects = [
            tract.model_copy(update={"calls": mark_roles_review(tract.calls)})
            for tract in tract_objects
        ]
        all_calls = [
            call
            for tract in tract_objects
            if tract.tract_type != TractType.EASEMENT
            for call in tract.calls
        ]
    return all_calls, tract_objects


_BEGINNING_CLAUSE = re.compile(r"^\s*(BEGINNING|COMMENCING|POB)\b", re.IGNORECASE)


def extract_single_call(
    call_text: str,
    course: int,
    distance_unit: str = "feet",
) -> DeedCall | None:
    """Extract a single call from text.

    Args:
        call_text: Text for one call
        course: Course number
        distance_unit: Primary distance unit

    Returns:
        The parsed DeedCall, or None only for a BEGINNING/COMMENCING/POB clause (no course).

    Raises:
        MultipleCoursesError: The text states more than one complete course.
        ValueError: No usable course is present (e.g. no readable bearing or direction,
            a zero or unread length, ambiguous length or an unsupported compound
            distance component); a dropped course is never reported as None.
    """
    try:
        call = _extract_call(
            read_worded_lengths(read_worded_bearings(_join_decimal_wraps(_SourceText(call_text)))),
            course,
            distance_unit,
        )[0]
    except ValidationError as exc:
        raise _clean_validation_error(exc) from exc
    if call is None and not _BEGINNING_CLAUSE.match(call_text):
        raise ValueError(
            "No usable course could be parsed (no readable direction, or a zero or "
            f"unread length): {call_text.strip()!r}"
        )
    return call


def _inch_course_length(course_text: str, direction: str) -> float | None:
    """Feet of a straight course stated wholly in inches directly after its bearing."""
    position = course_text.find(direction) if direction else -1
    if position < 0:
        return None
    return read_standalone_inch_length(course_text[position + len(direction) :])


def _extract_call(
    call_text: str, course: int, distance_unit: str = "feet"
) -> tuple[DeedCall | None, str, float | None]:
    """Return ``extract_single_call``'s result, the course direction and the azimuth as read.

    BEGINNING/POB clauses return before any curve or bearing work. Record calls are
    identified first (``_scan_record_calls``): every bearing, length and curve
    element is read from ``reading``, the text with them blanked, while along/to
    and the record wording come from the verbatim ``call_text``. Curve info is
    extracted once and shared with the course-bearing extraction.
    """
    if _BEGINNING_CLAUSE.match(call_text):
        return None, "", None

    # Text after the closing sentence is not part of this course (recitals, ties),
    # but a complete course there must fail closed rather than be dropped.
    cut = _cut_closing_sentence(call_text)
    if cut:
        head, tail = cut
        if (
            tail
            and _states_complete_course(tail)
            and not _BLOCK_LEAD.match(tail)
            and not _TRAILING_LEAD.match(tail)
        ):
            raise MultipleCoursesError(MULTIPLE_COURSES_ERROR)
        call_text = head

    record_scan = _scan_record_calls(call_text)
    reading = record_scan.reading
    if _has_unresolved_decimal_wrap(reading):
        raise ValueError(AMBIGUOUS_DECIMAL_WRAP_ERROR)
    require_readable_measures(reading)
    curve_info = extract_curve_info(reading, distance_unit)
    malformed_curve_error = curve_info.get("malformed_element_error")
    if isinstance(malformed_curve_error, str):
        raise ValueError(malformed_curve_error)
    if _describes_curve(curve_info) and _has_second_course(
        reading,
        curve_info_fn=extract_curve_info,
        normalize_segments=_normalize_bearing_segments,
    ):
        raise MultipleCoursesError(MULTIPLE_COURSES_ERROR)
    course_bearing = _course_bearing(
        reading, curve_info, normalize_segments=_normalize_bearing_segments
    )
    if course_bearing.complete_courses >= 2:
        # Never keep only the first of several courses.
        raise MultipleCoursesError(MULTIPLE_COURSES_ERROR)
    raw_direction = course_bearing.direction
    unread_tangent = None
    if _describes_curve(curve_info):
        raw_direction, unread_tangent = _resolve_curve_tangent(
            raw_direction, course_bearing.distance_text, course_bearing.tie_directions
        )
    # direction_text keeps the deed's wording; the normalized form is for parsing only.
    direction_text = course_bearing.text if raw_direction else call_text.strip()

    bearing_quadrant = None
    azimuth = None
    is_due_cardinal = False
    parsed_bearing = parse_quadrant_bearing(raw_direction) if raw_direction else None
    if parsed_bearing:
        cardinal1, degrees, cardinal2 = parsed_bearing
        bearing_quadrant = _format_quadrant(cardinal1, degrees, cardinal2)
        azimuth = quadrant_to_azimuth(cardinal1, degrees, cardinal2)
    else:
        due_az = due_cardinal_to_azimuth(raw_direction) if raw_direction else None
        if due_az is not None:
            azimuth = due_az
            is_due_cardinal = True

    is_curve = _describes_curve(curve_info)
    course_text = (
        _course_distance_text(reading, is_curve=True) if is_curve else course_bearing.distance_text
    )
    length = read_course_length(course_text)
    if length.ambiguous:
        raise AmbiguousCourseLengthError(
            COURSE_LENGTH_AMBIGUOUS_NOTE.format(values=", ".join(length.ambiguous))
        )
    distance, unit = length.value, length.unit
    if distance == 0:
        if re.search(
            rf"{LENGTH_NUMBER}\s+[A-Za-z]+(?:\s+[A-Za-z]+)?\s+and\s+{LENGTH_NUMBER}\s+[A-Za-z]+",
            course_text,
            re.IGNORECASE,
        ):
            raise ValueError("Unsupported component in compound course distance")
        inches = None if is_curve else _inch_course_length(course_text, raw_direction)
        if inches is not None:
            distance, unit = inches, "feet"

    distance_ft: float | None = ConversionFactors.convert_to_feet(distance, unit)
    pos = _resolve_curve_positioning(
        curve_info,
        distance_ft=distance_ft,
        raw_direction=raw_direction,
        parsed_bearing=parsed_bearing,
        is_due_cardinal=is_due_cardinal,
        azimuth=azimuth,
        bearing_to_azimuth_fn=bearing_to_azimuth,
    )

    has_curve_geometry = any(
        curve_info.get(key) is not None
        for key in ("radius_ft", "delta_deg", "arc_length_ft", "chord_length_ft")
    )
    if (
        not raw_direction
        and not _has_out_of_range_bearing(reading)
        and not has_curve_geometry
        and not _worded_as_course(call_text)
    ):
        return None, raw_direction, None

    distance_ft, arc_computed, length_not_determined = _resolve_curve_distance(curve_info, pos)

    clause = extract_course_clause(
        call_text, record_scan.drop_spans, trim_course_length=not is_curve
    )
    if clause.unattached:
        raise ValueError(f"course wording after ';' not attached: {clause.unattached[0]!r}")
    along, to = clause.along, clause.to
    if is_curve:
        along = clause.along_without_curve_figures(curve_info)
    elif along:
        along = _adjoiner_wording(along, raw_direction and direction_text, record_scan.records)

    monument_type = classify_monument(to) if to else None
    monument_status = classify_monument_status(to or call_text)
    is_meander = detect_meander(call_text[: clause.course_end])

    notes = _assemble_call_notes(
        call_text=call_text,
        clause=clause,
        is_curve=is_curve,
        is_meander=is_meander,
        raw_direction=raw_direction,
        unread_tangent=unread_tangent,
        parsed_bearing=parsed_bearing,
        is_due_cardinal=is_due_cardinal,
        curve_info=curve_info,
        pos=pos,
        arc_computed=arc_computed,
        length_not_determined=length_not_determined,
        record_scan=record_scan,
        along=along,
        to=to,
    )

    if distance_ft is not None and distance_ft <= 0.0:
        return None, raw_direction, None

    has_curve = bool(
        curve_info.get("direction")
        or curve_info.get("radius_ft")
        or (curve_info.get("delta_deg") is not None and curve_info.get("arc_length_ft") is not None)
    )
    has_direction_intent = bool(
        raw_direction
        or parsed_bearing
        or has_curve
        or along
        or is_meander
        or re.search(r"\b[NS]\s+\d+\u00b0", reading)
        or _has_out_of_range_bearing(reading)
    )
    if not has_direction_intent:
        payload = {
            "course": course,
            "distance_ft": distance_ft,
            "call_preview": _call_preview(call_text),
            "call_hash": _call_hash(call_text),
        }
        if _is_debug_logging_enabled():
            logger.warning("Rejecting bearingless non-curve call", **payload, call_text=call_text)
        else:
            logger.warning("Rejecting bearingless non-curve call", **payload)
        return None, raw_direction, None

    curve_dir = curve_info.get("direction")
    curve_direction: CurveDirection | None
    if curve_dir == "left":
        curve_direction = "left"
    elif curve_dir == "right":
        curve_direction = "right"
    else:
        curve_direction = None

    radius_value = curve_info.get("radius_ft")
    radius_ft = radius_value if isinstance(radius_value, float) else None
    delta_value = curve_info.get("delta_deg")
    delta_deg = delta_value if isinstance(delta_value, float) else None
    arc_length_value = curve_info.get("arc_length_ft")
    arc_length_ft = arc_length_value if isinstance(arc_length_value, float) else None
    chord_bearing_value = curve_info.get("chord_bearing")
    chord_bearing = chord_bearing_value if isinstance(chord_bearing_value, str) else None
    chord_length_value = curve_info.get("chord_length_ft")
    chord_length_ft = chord_length_value if isinstance(chord_length_value, float) else None
    radial_bearing_value = curve_info.get("radial_bearing")

    has_stated_tangent = parsed_bearing is not None or is_due_cardinal
    chord_states_direction = (
        pos.positioned_by_chord
        and not pos.chord_exceeds_diameter
        and pos.chord_azimuth is not None
        and not pos.direction_conflicts_chord
    )
    chord_only_unresolved = (
        pos.chord_only and not pos.chord_positioned and not chord_states_direction
    )
    is_indefinite = chord_only_unresolved or is_indefinite_call(
        direction_text,
        has_bearing=has_stated_tangent or pos.chord_positioned or chord_states_direction,
    )

    curve_type_value = curve_info.get("curve_type")
    curve_type: CurveType | None = None
    if isinstance(curve_type_value, str):
        normalized_curve_type = curve_type_value.strip().lower()
        if normalized_curve_type == "simple":
            curve_type = "simple"
        elif normalized_curve_type == "compound":
            curve_type = "compound"
        elif normalized_curve_type == "reverse":
            curve_type = "reverse"
        elif normalized_curve_type == "spiral":
            curve_type = "spiral"
    if curve_direction is not None and curve_type is None:
        curve_type = "simple"

    if curve_direction is None and curve_type != "spiral":
        stated = [
            name
            for name, value in (
                ("radius", radius_ft),
                ("delta", delta_deg),
                ("arc length", arc_length_ft),
                ("chord", chord_length_ft),
            )
            if value is not None
        ]
        if stated:
            raise ValueError(
                "curve direction (left/right) not stated; it cannot be inferred from "
                f"concavity (course states {', '.join(stated)})"
            )

    call = DeedCall(
        course=course,
        direction_text=direction_text,
        bearing_quadrant=bearing_quadrant,
        bearing_azimuth_deg_from_north=azimuth,
        distance_ft=distance_ft,
        curve_dir=curve_direction,
        radius_ft=radius_ft,
        delta_deg=delta_deg,
        arc_length_ft=arc_length_ft,
        chord_bearing=chord_bearing,
        chord_length_ft=chord_length_ft,
        along=_verbatim_wording(along) or None,
        to=_verbatim_wording(to) or None,
        monument_type=monument_type,
        monument_status=monument_status,
        is_exception=False,
        non_tangent=bool(curve_info.get("non_tangent", False)),
        radial_bearing=(radial_bearing_value if isinstance(radial_bearing_value, str) else None),
        is_meander=is_meander,
        is_tie_in=False,
        is_indefinite=is_indefinite,
        curve_type=curve_type,
        notes=notes if notes else None,
    )

    return _block_misread_quadrant(call, reading), raw_direction, azimuth
