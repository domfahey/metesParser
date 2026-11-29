"""Metadata extraction from metes and bounds legal descriptions.

Orchestrates and re-exports cohesive metadata extraction submodules:
sentence/bracket boundaries, area statements, PLSS, POC/POB, course lengths,
course clauses, course lists, exception clauses, recitals, and meander/indefinite
detection.
"""

from __future__ import annotations

import re

from .course_clauses import _ADJOINER_LEAD as _ADJOINER_LEAD
from .course_clauses import _CLAUSE_TRAILER as _CLAUSE_TRAILER
from .course_clauses import _COMMA_GAP as _COMMA_GAP
from .course_clauses import _CONTINUING_COURSE as _CONTINUING_COURSE
from .course_clauses import _CONVEYANCING_OBJECT as _CONVEYANCING_OBJECT
from .course_clauses import _COURSE_CLAUSE_END as _COURSE_CLAUSE_END
from .course_clauses import _COURSE_WORDING_PIECE as _COURSE_WORDING_PIECE
from .course_clauses import _LEADING_THENCE as _LEADING_THENCE
from .course_clauses import _LENGTH_LEAD_BEFORE as _LENGTH_LEAD_BEFORE
from .course_clauses import _LENGTH_TAIL_AFTER as _LENGTH_TAIL_AFTER
from .course_clauses import _LINE_OR_LANDS as _LINE_OR_LANDS
from .course_clauses import _OFFSET_LEAD as _OFFSET_LEAD
from .course_clauses import _OFFSET_LEAD_BEFORE as _OFFSET_LEAD_BEFORE
from .course_clauses import _OFFSET_QUALIFIER_LEAD as _OFFSET_QUALIFIER_LEAD
from .course_clauses import _PASSING as _PASSING
from .course_clauses import _PASSING_END as _PASSING_END
from .course_clauses import _QUALIFIER_PHRASE as _QUALIFIER_PHRASE
from .course_clauses import _RELATED_TO_BEFORE as _RELATED_TO_BEFORE
from .course_clauses import _TRAILING_SEPARATOR as _TRAILING_SEPARATOR
from .course_clauses import CLOSING_ALONG_WITH as CLOSING_ALONG_WITH
from .course_clauses import CONVEYANCING_ALONG_WITH as CONVEYANCING_ALONG_WITH
from .course_clauses import PASSING_PIECE as PASSING_PIECE
from .course_clauses import VERBATIM_BEARING as VERBATIM_BEARING
from .course_clauses import CourseClause as CourseClause
from .course_clauses import _course_length_span as _course_length_span
from .course_clauses import _is_destination_to as _is_destination_to
from .course_clauses import _opens_with_course_wording as _opens_with_course_wording
from .course_clauses import _qualifier_wording as _qualifier_wording
from .course_clauses import course_length_phrase_span as course_length_phrase_span
from .course_clauses import extract_along_to_fields as extract_along_to_fields
from .course_clauses import extract_course_clause as extract_course_clause
from .course_lists import _BARE_THENCE as _BARE_THENCE
from .course_lists import _COUNT_WORDS as _COUNT_WORDS
from .course_lists import _COURSE_SEGMENT_SPLIT as _COURSE_SEGMENT_SPLIT
from .course_lists import _ENUMERATOR_STYLES as _ENUMERATOR_STYLES
from .course_lists import _GAP_END as _GAP_END
from .course_lists import _HEADER_CORE as _HEADER_CORE
from .course_lists import _HEADER_END as _HEADER_END
from .course_lists import _HEADER_PREFIX as _HEADER_PREFIX
from .course_lists import _HEADER_QUALIFIER as _HEADER_QUALIFIER
from .course_lists import _HEADER_REST as _HEADER_REST
from .course_lists import _HEADER_REST_ONLY as _HEADER_REST_ONLY
from .course_lists import _HEADER_START as _HEADER_START
from .course_lists import _HEADER_TAIL_WORD as _HEADER_TAIL_WORD
from .course_lists import _HEADER_WIT as _HEADER_WIT
from .course_lists import _LETTER_ENUMERATOR as _LETTER_ENUMERATOR
from .course_lists import _NUMBERED_LINE as _NUMBERED_LINE
from .course_lists import _NUMBERED_SPLIT as _NUMBERED_SPLIT
from .course_lists import _ORDINAL_ENUMERATOR as _ORDINAL_ENUMERATOR
from .course_lists import _ORDINAL_WORDS as _ORDINAL_WORDS
from .course_lists import _PREAMBLE_FRAGMENT as _PREAMBLE_FRAGMENT
from .course_lists import _THENCE as _THENCE
from .course_lists import _TRAILING_THENCE as _TRAILING_THENCE
from .course_lists import COURSE_LIST_MARKER as COURSE_LIST_MARKER
from .course_lists import CallFragment as CallFragment
from .course_lists import CourseList as CourseList
from .course_lists import CourseListAnalysis as CourseListAnalysis
from .course_lists import CourseListHeader as CourseListHeader
from .course_lists import _continues_list as _continues_list
from .course_lists import _count_mismatches as _count_mismatches
from .course_lists import _course_enumerations as _course_enumerations
from .course_lists import _course_list_headers as _course_list_headers
from .course_lists import _courses_after_header as _courses_after_header
from .course_lists import _declared_course_count as _declared_course_count
from .course_lists import _enumerated_parts as _enumerated_parts
from .course_lists import _enumerator_number as _enumerator_number
from .course_lists import _is_inline as _is_inline
from .course_lists import _list_opening as _list_opening
from .course_lists import _split_header_led_parts as _split_header_led_parts
from .course_lists import analyze_course_lists as _analyze_course_lists_impl
from .course_lists import course_list_header_text as course_list_header_text
from .course_lists import split_call_fragments as _split_call_fragments_impl
from .course_lists import unlisted_course_lists as unlisted_course_lists
from .lengths import _ADJECTIVE_WIDTH_AFTER as _ADJECTIVE_WIDTH_AFTER
from .lengths import _ARTICLE_JUST_BEFORE as _ARTICLE_JUST_BEFORE
from .lengths import _AT_DISTANCE_OF_BEFORE as _AT_DISTANCE_OF_BEFORE
from .lengths import _COMPOUND_GAP as _COMPOUND_GAP
from .lengths import _DESCENDING_RATIO as _DESCENDING_RATIO
from .lengths import _DIMENSION_AFTER as _DIMENSION_AFTER
from .lengths import _DIRECTED_TIE_AFTER as _DIRECTED_TIE_AFTER
from .lengths import _DIRECTION_WORD as _DIRECTION_WORD
from .lengths import _ELEMENT_BEFORE as _ELEMENT_BEFORE
from .lengths import _EQUIVALENT_UNITS as _EQUIVALENT_UNITS
from .lengths import _FOOT_INCH as _FOOT_INCH
from .lengths import _FOOT_MARK_LENGTH as _FOOT_MARK_LENGTH
from .lengths import _GRADE_DEPTH_AFTER as _GRADE_DEPTH_AFTER
from .lengths import _IMPLICIT_COMPOUND_PAIRS as _IMPLICIT_COMPOUND_PAIRS
from .lengths import _INCH as _INCH
from .lengths import _INCH_MARK as _INCH_MARK
from .lengths import _INCH_MARK_GAP as _INCH_MARK_GAP
from .lengths import _INCH_MARK_UNIT as _INCH_MARK_UNIT
from .lengths import _INCH_TOKEN as _INCH_TOKEN
from .lengths import _INCH_UNIT as _INCH_UNIT
from .lengths import _INCH_WORD as _INCH_WORD
from .lengths import _LENGTH_JUST_BEFORE as _LENGTH_JUST_BEFORE
from .lengths import _LINE_NOUN_BEFORE as _LINE_NOUN_BEFORE
from .lengths import _MEASURED_FROM_AFTER as _MEASURED_FROM_AFTER
from .lengths import _MEASUREMENT_END as _MEASUREMENT_END
from .lengths import _MEASUREMENT_END_ALT as _MEASUREMENT_END_ALT
from .lengths import _MONUMENT_BEFORE as _MONUMENT_BEFORE
from .lengths import _MONUMENT_DEPTH_AFTER as _MONUMENT_DEPTH_AFTER
from .lengths import _MONUMENT_NOUN as _MONUMENT_NOUN
from .lengths import _MONUMENT_SIZE_AFTER_FOOT as _MONUMENT_SIZE_AFTER_FOOT
from .lengths import _NON_DISTANCE_FEATURE_AFTER_AND as _NON_DISTANCE_FEATURE_AFTER_AND
from .lengths import _NON_DISTANCE_FEATURE_COLOR as _NON_DISTANCE_FEATURE_COLOR
from .lengths import _NON_DISTANCE_FEATURE_FOLLOW as _NON_DISTANCE_FEATURE_FOLLOW
from .lengths import _NON_DISTANCE_FEATURE_MODIFIER as _NON_DISTANCE_FEATURE_MODIFIER
from .lengths import _NON_DISTANCE_FEATURE_NOUN as _NON_DISTANCE_FEATURE_NOUN
from .lengths import _NOT_MONUMENT_SIZE as _NOT_MONUMENT_SIZE
from .lengths import _OFFSET_AFTER as _OFFSET_AFTER
from .lengths import _OFFSET_FROM_AFTER as _OFFSET_FROM_AFTER
from .lengths import _PARALLEL_AND_BEFORE as _PARALLEL_AND_BEFORE
from .lengths import _PARTIAL_AFTER as _PARTIAL_AFTER
from .lengths import _PARTIAL_BEFORE as _PARTIAL_BEFORE
from .lengths import _ROLE_CONTEXT as _ROLE_CONTEXT
from .lengths import _SCI_FOOT_MARK_LENGTH as _SCI_FOOT_MARK_LENGTH
from .lengths import _SCI_NOTATION_PREFIX as _SCI_NOTATION_PREFIX
from .lengths import _SCI_UNIT_LENGTH as _SCI_UNIT_LENGTH
from .lengths import _SPACED_MINUS_LENGTH_BEFORE as _SPACED_MINUS_LENGTH_BEFORE
from .lengths import _STANDALONE_INCH as _STANDALONE_INCH
from .lengths import _STATION_BEFORE as _STATION_BEFORE
from .lengths import _TIE_CLAUSE as _TIE_CLAUSE
from .lengths import _TOTAL_AFTER as _TOTAL_AFTER
from .lengths import _TOTAL_BEFORE as _TOTAL_BEFORE
from .lengths import _UNREAD_INCH_AFTER as _UNREAD_INCH_AFTER
from .lengths import _UNSIGNED_DEGREES_BEFORE as _UNSIGNED_DEGREES_BEFORE
from .lengths import _UNSUPPORTED_AND_PAIR as _UNSUPPORTED_AND_PAIR
from .lengths import _WAY_NOUN as _WAY_NOUN
from .lengths import _WIDTH_AFTER as _WIDTH_AFTER
from .lengths import COURSE_LENGTH_AMBIGUOUS_NOTE as COURSE_LENGTH_AMBIGUOUS_NOTE
from .lengths import LENGTH_RUN as LENGTH_RUN
from .lengths import TIE_AFTER_PATTERN as TIE_AFTER_PATTERN
from .lengths import TIE_BEFORE_PATTERN as TIE_BEFORE_PATTERN
from .lengths import CourseLengthReading as CourseLengthReading
from .lengths import _component_feet as _component_feet
from .lengths import _compound_size as _compound_size
from .lengths import _fail_closed_on_unread_inches as _fail_closed_on_unread_inches
from .lengths import _has_malformed_foot_mark as _has_malformed_foot_mark
from .lengths import _inch_mark_after_word_feet as _inch_mark_after_word_feet
from .lengths import _is_inch as _is_inch
from .lengths import _is_malformed_length_prefix as _is_malformed_length_prefix
from .lengths import _length_role as _length_role
from .lengths import _length_runs as _length_runs
from .lengths import _LengthRun as _LengthRun
from .lengths import _run_value as _run_value
from .lengths import _same_unit_family as _same_unit_family
from .lengths import _select_course_length as _select_course_length
from .lengths import _singular_unit as _singular_unit
from .lengths import _tie_clause_start as _tie_clause_start
from .lengths import _unit_key as _unit_key
from .lengths import _unsupported_and_pair as _unsupported_and_pair
from .lengths import extract_distance as extract_distance
from .lengths import read_course_length as read_course_length
from .lengths import read_standalone_inch_length as read_standalone_inch_length
from .metadata_area import _APPROX_WORD as _APPROX_WORD
from .metadata_area import _AREA_COMPONENT as _AREA_COMPONENT
from .metadata_area import _AREA_COMPONENT_UNIT as _AREA_COMPONENT_UNIT
from .metadata_area import _AREA_CONTEXT_ABBREVS as _AREA_CONTEXT_ABBREVS
from .metadata_area import _AREA_LEAD_UNIT as _AREA_LEAD_UNIT
from .metadata_area import _AREA_PATTERN as _AREA_PATTERN
from .metadata_area import _CONVEYED_PORTION_RECITAL as _CONVEYED_PORTION_RECITAL
from .metadata_area import _PARCEL_AREA_LEAD as _PARCEL_AREA_LEAD
from .metadata_area import _PARENT_AFTER_PATTERN as _PARENT_AFTER_PATTERN
from .metadata_area import _PARENT_PREFIX_PATTERN as _PARENT_PREFIX_PATTERN
from .metadata_area import _SCI_AREA_BODY as _SCI_AREA_BODY
from .metadata_area import _SIGNED_AREA_NEG_BODY as _SIGNED_AREA_NEG_BODY
from .metadata_area import _SIGNED_AREA_NUM_START as _SIGNED_AREA_NUM_START
from .metadata_area import _SIGNED_AREA_VALUE as _SIGNED_AREA_VALUE
from .metadata_area import _SPACED_MINUS_TRIGGER as _SPACED_MINUS_TRIGGER
from .metadata_area import _SQ_FT_SENTENCE_BREAK as _SQ_FT_SENTENCE_BREAK
from .metadata_area import _SQ_FT_UNIT as _SQ_FT_UNIT
from .metadata_area import _SQ_PERCH_FEET as _SQ_PERCH_FEET
from .metadata_area import _STANDALONE_AREA_PATTERN as _STANDALONE_AREA_PATTERN
from .metadata_area import _UNREAD_AREA_COMPONENT as _UNREAD_AREA_COMPONENT
from .metadata_area import _UNSIGNED_AREA_GUARD as _UNSIGNED_AREA_GUARD
from .metadata_area import _area_clause_end_after as _area_clause_end_after
from .metadata_area import _area_clause_start_before as _area_clause_start_before
from .metadata_area import _area_clause_start_in_range as _area_clause_start_in_range
from .metadata_area import _area_sq_ft as _area_sq_ft
from .metadata_area import _AreaStatement as _AreaStatement
from .metadata_area import _has_spaced_minus_before as _has_spaced_minus_before
from .metadata_area import extract_area_statement as extract_area_statement
from .metadata_exceptions import _DIRECTION_ABBREV as _DIRECTION_ABBREV
from .metadata_exceptions import _DIRECTION_GROUP as _DIRECTION_GROUP
from .metadata_exceptions import _METES_INDICATOR as _METES_INDICATOR
from .metadata_exceptions import _PURPOSE_TAIL as _PURPOSE_TAIL
from .metadata_exceptions import _STRIP_END as _STRIP_END
from .metadata_exceptions import _STRIP_LEAD as _STRIP_LEAD
from .metadata_exceptions import _STRIP_OBJECT as _STRIP_OBJECT
from .metadata_exceptions import _STRIP_PATTERNS as _STRIP_PATTERNS
from .metadata_exceptions import _UNIT_GROUP as _UNIT_GROUP
from .metadata_exceptions import _WIDTH_GROUP as _WIDTH_GROUP
from .metadata_exceptions import CONDITIONAL_EXCEPT_AFTER as CONDITIONAL_EXCEPT_AFTER
from .metadata_exceptions import _clean_purpose as _clean_purpose
from .metadata_exceptions import _is_lot_qualifier_except as _is_lot_qualifier_except
from .metadata_exceptions import _normalize_direction as _normalize_direction
from .metadata_exceptions import _StripException as _StripException
from .metadata_exceptions import detect_strip_exceptions as detect_strip_exceptions
from .metadata_exceptions import remove_strip_exceptions as remove_strip_exceptions
from .metadata_exceptions import split_exception_clauses as split_exception_clauses
from .metadata_exceptions import strip_exception_spans as strip_exception_spans
from .metadata_plss import _PLSS_ALIQUOT_PART as _PLSS_ALIQUOT_PART
from .metadata_plss import _PLSS_ALIQUOT_PATTERN as _PLSS_ALIQUOT_PATTERN
from .metadata_plss import _PLSS_ANCHOR_FOLLOW as _PLSS_ANCHOR_FOLLOW
from .metadata_plss import _PLSS_DISQUALIFYING_FOLLOW as _PLSS_DISQUALIFYING_FOLLOW
from .metadata_plss import _PLSS_PM_TIME_PHRASE as _PLSS_PM_TIME_PHRASE
from .metadata_plss import _PLSS_SEC_LENGTH_FOLLOW as _PLSS_SEC_LENGTH_FOLLOW
from .metadata_plss import _PLSS_SEC_NUMERIC_BEFORE as _PLSS_SEC_NUMERIC_BEFORE
from .metadata_plss import _PLSS_SEC_PATTERN as _PLSS_SEC_PATTERN
from .metadata_plss import _PLSS_SEC_SURVEY_REF_BEFORE as _PLSS_SEC_SURVEY_REF_BEFORE
from .metadata_plss import _WITNESS_BEARS as _WITNESS_BEARS
from .metadata_plss import _WITNESS_DISTANCE as _WITNESS_DISTANCE
from .metadata_plss import _WITNESS_TREE_SPECIES as _WITNESS_TREE_SPECIES
from .metadata_plss import extract_coordinate_system as extract_coordinate_system
from .metadata_plss import extract_plss_metadata as extract_plss_metadata
from .metadata_plss import extract_witness_trees as extract_witness_trees
from .metadata_pob import _POB_OPENERS as _POB_OPENERS
from .metadata_pob import _POB_TERMINATOR as _POB_TERMINATOR
from .metadata_pob import extract_basis_of_bearing as extract_basis_of_bearing
from .metadata_pob import extract_pob as extract_pob
from .metadata_pob import extract_poc as extract_poc
from .metadata_pob import extract_poc_and_pob as extract_poc_and_pob
from .metadata_pob import extract_surveyor_certification as extract_surveyor_certification
from .metadata_pob import infer_distance_unit as infer_distance_unit
from .metadata_pob import is_closure_to_pob as is_closure_to_pob
from .metadata_recitals import _PRIOR_BEING_ANCHOR as _PRIOR_BEING_ANCHOR
from .metadata_recitals import _PRIOR_BOOK_ANCHOR as _PRIOR_BOOK_ANCHOR
from .metadata_recitals import _PRIOR_CONVEYANCE_END as _PRIOR_CONVEYANCE_END
from .metadata_recitals import _PRIOR_INSTRUMENT_ANCHOR as _PRIOR_INSTRUMENT_ANCHOR
from .metadata_recitals import _SUBDIVISION_ALL_STOPWORDS as _SUBDIVISION_ALL_STOPWORDS
from .metadata_recitals import (
    _SUBDIVISION_ARTICLE_RECITAL_ANY_WORDS as _SUBDIVISION_ARTICLE_RECITAL_ANY_WORDS,
)
from .metadata_recitals import (
    _SUBDIVISION_ARTICLE_RECITAL_WORDS as _SUBDIVISION_ARTICLE_RECITAL_WORDS,
)
from .metadata_recitals import _SUBDIVISION_EXPLICIT_SUFFIXES as _SUBDIVISION_EXPLICIT_SUFFIXES
from .metadata_recitals import _SUBDIVISION_LEADING_STOPWORDS as _SUBDIVISION_LEADING_STOPWORDS
from .metadata_recitals import extract_deed_clauses as extract_deed_clauses
from .metadata_recitals import extract_prior_conveyance as extract_prior_conveyance
from .metadata_recitals import extract_subdivision_reference as extract_subdivision_reference
from .text_boundaries import _ABBREVIATIONS as _ABBREVIATIONS
from .text_boundaries import _BLANK_REST as _BLANK_REST
from .text_boundaries import _CLAUSE_OPENING_WORD as _CLAUSE_OPENING_WORD
from .text_boundaries import _LABEL_BEFORE as _LABEL_BEFORE
from .text_boundaries import _METADATA_BOUNDARY as _METADATA_BOUNDARY
from .text_boundaries import _SENTENCE_START as _SENTENCE_START
from .text_boundaries import _SPACES as _SPACES
from .text_boundaries import STRUCTURE_BREAK as STRUCTURE_BREAK
from .text_boundaries import _before_clause_delimiter as _before_clause_delimiter
from .text_boundaries import _closed_bracket_spans as _closed_bracket_spans
from .text_boundaries import _in_spans as _in_spans
from .text_boundaries import _periods as _periods
from .text_boundaries import _remove_spans as _remove_spans
from .text_boundaries import _scan_brackets as _scan_brackets
from .text_boundaries import _structure_follows as _structure_follows
from .text_boundaries import _unmatched_close as _unmatched_close
from .text_boundaries import bracket_groups as bracket_groups
from .text_boundaries import breaks_at_period as breaks_at_period
from .text_boundaries import ends_sentence as ends_sentence
from .text_boundaries import is_abbreviation_period as is_abbreviation_period
from .text_boundaries import split_outside_brackets as split_outside_brackets


def analyze_course_lists(text: str) -> CourseListAnalysis:
    """Detect course-list headers and enumerations once for a tract's text."""
    return _analyze_course_lists_impl(text, _enumerations_fn=_course_enumerations)


def break_inline_course_enumerators(text: str) -> str:
    """Put each enumerated course of a course list on its own '(n)' line.

    Only a sequence 1, 2, 3, ... that follows a course-list header or THENCE is
    rewritten; the enumerator is not deed language about the course itself.
    """
    return analyze_course_lists(text).text


def course_list_count_mismatches(text: str) -> list[tuple[int, int]]:
    """Return (declared, found) for each header whose stated count is not satisfied."""
    return list(analyze_course_lists(text).mismatches)


def split_call_fragments(
    text: str, *, course_lists: CourseListAnalysis | None = None
) -> list[CallFragment]:
    """Split text as ``split_into_calls`` does, keeping the preamble fragments it drops.

    Fragments are in source order; a preamble fragment's text is stripped only.
    """
    return _split_call_fragments_impl(
        text, course_lists=course_lists, _analyze_fn=analyze_course_lists
    )


def split_into_calls(text: str, *, course_lists: CourseListAnalysis | None = None) -> list[str]:
    """Split text into individual THENCE calls."""
    return [
        fragment.text
        for fragment in split_call_fragments(text, course_lists=course_lists)
        if not fragment.preamble
    ]


# ----- Compiled patterns for meander and indefinite call detection -----

WATER_BODY_KEYWORDS = re.compile(
    r"\b(?:creek|stream|river|brook|run|branch|kill|pond|lake|"
    r"shore|bank|thalweg|thread)\b",
    re.IGNORECASE,
)

MEANDER_PATTERNS = re.compile(
    r"\b(?:meander(?:ing)?|meander\s+line)\b",
    re.IGNORECASE,
)

WATER_PREPOSITION_PATTERN = re.compile(
    r"\b(?:along|with|up|down)\s+(?:the\s+)?",
    re.IGNORECASE,
)

INDEFINITE_PATTERNS = re.compile(
    r"\b(?:as\s+it\s+now\s+runs|top\s+of\s+the|"
    r"old\s+ford|down\s+the|up\s+the|"
    r"by\s+the\s+road|along\s+the\s+road)\b",
    re.IGNORECASE,
)

CARDINAL_ONLY_PATTERN = re.compile(
    r"^(?:north|south|east|west|northeast|northwest|southeast|southwest|NE|NW|SE|SW)(?:erly|wardly)?$",
    re.IGNORECASE,
)


_WATER_STREET_NAME = re.compile(
    r"\b(?:creek|stream|river|brook|run|branch|kill|pond|lake|bay|shore|bank)\s+"
    r"(?:ave(?:nue)?|st(?:reet)?|rd|road|dr(?:ive)?|ln|lane|blvd|boulevard|"
    r"ct|court|pl(?:ace)?|way|cir(?:cle)?|pkwy|parkway|ter(?:race)?|"
    r"hwy|highway|route|pike|trail|path|alley)\b\.?",
    re.IGNORECASE,
)

_FINANCIAL_BANK_NAME = re.compile(
    r"(?:\b(?:first(?:\s+national)?|second|third|national|federal|savings|trust|"
    r"commercial|citizens?|farmers?|merchants?|peoples?|community|union|city|"
    r"county|state|valley|american|republic|heritage|liberty|mutual|"
    r"chase|citi|wells\s+fargo|pnc|td|hsbc|key|fifth\s+third|u\.?s\.?)\s+bank\b"
    r"|\bbank\s+(?:of\s+america|building|branch|plaza|tower|center|parking)\b)"
    r"(?!\s+of\s+(?:the\s+|said\s+)?(?:creek|stream|river|brook|run|branch|kill|pond|lake|bay|water|channel)\b)",
    re.IGNORECASE,
)


def detect_meander(text: str) -> bool:
    """Detect if call text references a water boundary (meander).

    Args:
        text: Call text to check

    Returns:
        True if text references a water boundary
    """
    if not text:
        return False

    if MEANDER_PATTERNS.search(text):
        return True

    cleaned = _WATER_STREET_NAME.sub(" ", text)
    cleaned = _FINANCIAL_BANK_NAME.sub(" ", cleaned)
    if WATER_PREPOSITION_PATTERN.search(cleaned) and WATER_BODY_KEYWORDS.search(cleaned):
        return True

    return False


def is_indefinite_call(direction_text: str, has_bearing: bool) -> bool:
    """Detect if a call has vague/indefinite direction.

    Args:
        direction_text: The direction text of the call
        has_bearing: Whether a precise quadrant bearing was parsed

    Returns:
        True if the call is indefinite (no precise bearing)
    """
    if not direction_text or has_bearing:
        return False

    if CARDINAL_ONLY_PATTERN.match(direction_text.strip()):
        return True

    if INDEFINITE_PATTERNS.search(direction_text):
        return True

    return False
