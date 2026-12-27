"""Structural and behavioral tests for mp_parse god-module decomposition.

Verifies that:
1. Cohesive submodules extracted from calls.py, metadata.py, and tracts.py exist
   and import cleanly with an acyclic intra-package dependency DAG.
2. calls.py, metadata.py, and tracts.py stay compact orchestrators (and every
   extracted submodule remains compact).
3. Original module public/private compatibility symbols remain importable from
   mp_parse.calls, mp_parse.metadata, and mp_parse.tracts.
4. Extracted submodule entrypoints produce identical results to the original
   module re-exports.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parents[1] / "src" / "mp_parse"

EXTRACTED_SUBMODULES = (
    # From metadata.py
    "text_boundaries",
    "metadata_area",
    "metadata_plss",
    "metadata_pob",
    "metadata_exceptions",
    "metadata_recitals",
    "lengths",
    "course_clauses",
    "course_lists",
    # From tracts.py
    "tract_markers",
    "tract_grammar",
    "tract_index",
    "easement_spans",
    "role_basis",
    # From calls.py
    "dms_forms",
    "curve_angles",
    "curve_clauses",
    "curve_extract",
    "record_calls",
    "tie_ins",
    "source_alignment",
    "call_audit",
    "curve_tangents",
)


def _line_count(module_name: str) -> int:
    path = SRC_DIR / f"{module_name}.py"
    assert path.is_file(), f"Expected module file {path} to exist"
    return len(path.read_text(encoding="utf-8").splitlines())


class TestModuleDecompositionStructure:
    """Verify module existence, size bounds, and acyclic import DAG."""

    @pytest.mark.parametrize("module_name", EXTRACTED_SUBMODULES)
    def test_extracted_submodule_importable(self, module_name: str) -> None:
        mod = importlib.import_module(f"mp_parse.{module_name}")
        assert mod.__name__ == f"mp_parse.{module_name}"

    @pytest.mark.parametrize(
        ("module_name", "max_lines"),
        [
            ("calls", 1200),
            ("metadata", 500),
            ("tracts", 900),
        ],
    )
    def test_orchestrator_modules_are_decomposed(self, module_name: str, max_lines: int) -> None:
        lines = _line_count(module_name)
        assert lines <= max_lines, f"{module_name}.py has {lines} LOC (limit {max_lines})"

    @pytest.mark.parametrize("module_name", EXTRACTED_SUBMODULES)
    def test_extracted_submodules_stay_compact(self, module_name: str) -> None:
        lines = _line_count(module_name)
        assert lines <= 1000, f"{module_name}.py has {lines} LOC (limit 1000)"

    def test_intra_package_import_graph_is_acyclic(self) -> None:
        """All relative/mp_parse imports across mp_parse/*.py must form a strict DAG."""
        modules = {p.stem: p for p in sorted(SRC_DIR.glob("*.py")) if p.stem != "__init__"}
        edges: dict[str, set[str]] = {name: set() for name in modules}

        for name, path in modules.items():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    target: str | None = None
                    if node.level == 1 and node.module:
                        target = node.module.split(".", 1)[0]
                    elif node.level == 0 and node.module and node.module.startswith("mp_parse."):
                        target = node.module.split(".", 2)[1]
                    if target and target in modules and target != name:
                        edges[name].add(target)

        # Standard DFS 3-color cycle check (0=unvisited, 1=visiting, 2=done).
        color: dict[str, int] = dict.fromkeys(modules, 0)
        cycles: list[list[str]] = []

        def dfs(u: str, stack: list[str]) -> None:
            color[u] = 1
            for v in sorted(edges[u]):
                if color[v] == 1:
                    idx = stack.index(v)
                    cycles.append([*stack[idx:], v])
                elif color[v] == 0:
                    dfs(v, [*stack, v])
            color[u] = 2

        for mod in sorted(modules):
            if color[mod] == 0:
                dfs(mod, [mod])

        assert not cycles, f"Circular intra-package imports detected: {cycles}"


class TestBackwardCompatibilityExports:
    """Verify calls, metadata, and tracts re-export all public and compatibility symbols."""

    def test_metadata_reexports_all_public_symbols(self) -> None:
        import mp_parse.metadata as metadata

        expected = (
            "CARDINAL_ONLY_PATTERN",
            "COURSE_LENGTH_AMBIGUOUS_NOTE",
            "COURSE_LIST_MARKER",
            "CallFragment",
            "CourseClause",
            "CourseLengthReading",
            "CourseList",
            "CourseListAnalysis",
            "CourseListHeader",
            "INDEFINITE_PATTERNS",
            "MEANDER_PATTERNS",
            "PASSING_PIECE",
            "STRUCTURE_BREAK",
            "WATER_BODY_KEYWORDS",
            "WATER_PREPOSITION_PATTERN",
            "_AreaStatement",
            "_course_enumerations",
            "analyze_course_lists",
            "bracket_groups",
            "break_inline_course_enumerators",
            "breaks_at_period",
            "course_list_count_mismatches",
            "detect_meander",
            "detect_strip_exceptions",
            "ends_sentence",
            "extract_along_to_fields",
            "extract_area_statement",
            "extract_basis_of_bearing",
            "extract_coordinate_system",
            "extract_course_clause",
            "extract_deed_clauses",
            "extract_distance",
            "extract_plss_metadata",
            "extract_pob",
            "extract_poc",
            "extract_poc_and_pob",
            "extract_prior_conveyance",
            "extract_subdivision_reference",
            "extract_surveyor_certification",
            "extract_witness_trees",
            "infer_distance_unit",
            "is_abbreviation_period",
            "is_closure_to_pob",
            "is_indefinite_call",
            "read_course_length",
            "read_standalone_inch_length",
            "remove_strip_exceptions",
            "split_call_fragments",
            "split_exception_clauses",
            "split_into_calls",
            "split_outside_brackets",
            "strip_exception_spans",
        )
        missing = [name for name in expected if not hasattr(metadata, name)]
        assert not missing, f"mp_parse.metadata missing symbols: {missing}"

    def test_tracts_reexports_all_public_symbols(self) -> None:
        import mp_parse.tracts as tracts

        expected = (
            "BasedSegment",
            "EASEMENT_LABEL",
            "UNLABELLED_TRACT_LABEL",
            "_LAND_NOUN",
            "_RIGHTS_RECITAL",
            "_index",
            "_is_title_recital",
            "closing_tail_end",
            "easement_clause_spans",
            "easement_description_spans",
            "find_beginning_blocks",
            "find_tract_markers",
            "label_beginning_blocks",
            "sole_description_basis",
            "split_boundary_clauses",
            "split_complete_descriptions",
            "split_into_tracts",
            "split_into_tracts_with_basis",
            "split_on_markers",
            "stated_clause_end",
            "stated_exception_spans",
        )
        missing = [name for name in expected if not hasattr(tracts, name)]
        assert not missing, f"mp_parse.tracts missing symbols: {missing}"

    def test_calls_reexports_all_public_symbols(self) -> None:
        import mp_parse.calls as calls

        expected = (
            "AMBIGUOUS_DECIMAL_DEGREES_NOTE",
            "ARC_COMPUTED_NOTE",
            "ARC_COMPUTED_RULE",
            "CURVE_KEYWORD_PATTERN",
            "CURVE_LENGTH_AMBIGUOUS_NOTE",
            "CURVE_PATTERN",
            "CURVE_WORD",
            "LENGTH_NOT_DETERMINED_NOTE",
            "LENGTH_NOT_DETERMINED_RULE",
            "MULTIPLE_COURSES_ERROR",
            "MultipleCoursesError",
            "PACKED_DMS_PATTERN",
            "RADIUS_CONFLICT_NOTE",
            "TANGENT_NOT_STATED_NOTE",
            "_CARDINAL_ONLY_PATTERN",
            "_SourceMap",
            "_extract_call",
            "_extract_calls_from_text",
            "_is_curve_segment",
            "_is_initial_course_prefix",
            "_normalize_bearing_forms",
            "_normalize_bearing_segments",
            "_record_skipped_course",
            "_scan_record_calls",
            "_states_complete_course",
            "_uncovered_text_gaps",
            "enrich_calls_with_azimuths",
            "extract_calls",
            "extract_curve_info",
            "extract_direction",
            "extract_distance_alternate",
            "extract_single_call",
            "mark_tie_in_calls",
        )
        missing = [name for name in expected if not hasattr(calls, name)]
        assert not missing, f"mp_parse.calls missing symbols: {missing}"


class TestSubmoduleBehavioralParity:
    """Verify direct submodule entrypoints match the facade modules identically."""

    def test_metadata_submodules_match_facade(self) -> None:
        import mp_parse.course_clauses as course_clauses
        import mp_parse.course_lists as course_lists
        import mp_parse.lengths as lengths
        import mp_parse.metadata as metadata
        import mp_parse.metadata_area as metadata_area
        import mp_parse.metadata_exceptions as metadata_exceptions
        import mp_parse.metadata_plss as metadata_plss
        import mp_parse.metadata_pob as metadata_pob
        import mp_parse.metadata_recitals as metadata_recitals
        import mp_parse.text_boundaries as text_boundaries

        plss_text = (
            "the NW 1/4 of Section 12, Township 3 North, Range 2 West of the Willamette Meridian"
        )
        assert metadata_plss.extract_plss_metadata(plss_text) == metadata.extract_plss_metadata(
            plss_text
        )

        area_text = "CONTAINING 2.5 acres more or less."
        assert metadata_area.extract_area_statement(area_text) == metadata.extract_area_statement(
            area_text
        )

        pob_text = (
            "COMMENCING at an iron pin; thence N 0° E 50 feet to the POINT OF BEGINNING; "
            "THENCE N 90° E 100 feet to the point of beginning."
        )
        assert metadata_pob.extract_poc_and_pob(pob_text) == metadata.extract_poc_and_pob(pob_text)
        assert metadata_pob.is_closure_to_pob(pob_text) == metadata.is_closure_to_pob(pob_text)

        strip_text = "BEGINNING at a point; THENCE N 0° E 100 feet. LESS AND EXCEPT the east 10 feet thereof."
        assert metadata_exceptions.detect_strip_exceptions(
            strip_text
        ) == metadata.detect_strip_exceptions(strip_text)

        recital_text = "SUBJECT TO easements of record. Lot 5, Block 3 of Oak Hills subdivision."
        assert metadata_recitals.extract_subdivision_reference(
            recital_text
        ) == metadata.extract_subdivision_reference(recital_text)

        course_text = "THENCE N 45°30' E 125.50 feet along Oak Street to an iron pin"
        assert lengths.extract_distance(course_text) == metadata.extract_distance(course_text)
        assert lengths.read_course_length(course_text) == metadata.read_course_length(course_text)
        assert course_clauses.extract_along_to_fields(
            course_text
        ) == metadata.extract_along_to_fields(course_text)
        assert course_lists.split_into_calls(pob_text) == metadata.split_into_calls(pob_text)
        assert text_boundaries.bracket_groups("N 45 E (record N 44 E) 100 ft") == (
            metadata.bracket_groups("N 45 E (record N 44 E) 100 ft")
        )

    def test_tracts_submodules_match_facade(self) -> None:
        import mp_parse.easement_spans as easement_spans
        import mp_parse.role_basis as role_basis
        import mp_parse.tract_grammar as tract_grammar
        import mp_parse.tract_index as tract_index
        import mp_parse.tract_markers as tract_markers
        import mp_parse.tracts as tracts

        deed = (
            "TRACT 1: BEGINNING at an iron pin; THENCE N 0° E 100 feet; "
            "THENCE N 90° E 100 feet; THENCE S 0° W 100 feet; "
            "THENCE S 90° W 100 feet to the point of beginning. "
            "TOGETHER WITH a 20 foot easement described as follows: "
            "BEGINNING at said pin; THENCE N 0° E 20 feet; THENCE N 90° E 20 feet; "
            "THENCE S 0° W 20 feet; THENCE S 90° W 20 feet to the point of beginning."
        )
        assert tract_markers.find_tract_markers(deed) == tracts.find_tract_markers(deed)
        rights_sample = "EXCEPTING the mineral rights."
        assert tract_grammar._rights_recital(
            rights_sample, 0, 9, len(rights_sample)
        ) == tracts._rights_recital(rights_sample, 0, 9, len(rights_sample))
        assert easement_spans.easement_description_spans(deed) == tracts.easement_description_spans(
            deed
        )
        assert tract_index._index(deed).easements == tracts._index(deed).easements
        single = (
            "BEGINNING at a point; THENCE N 0° E 100 feet; THENCE N 90° E 100 feet; "
            "THENCE S 0° W 100 feet; THENCE S 90° W 100 feet to the point of beginning."
        )
        assert role_basis.sole_description_basis(
            single, "inferred"
        ) == tracts.sole_description_basis(single, "inferred")

    def test_calls_submodules_match_facade(self) -> None:
        import mp_parse.call_audit as call_audit
        import mp_parse.calls as calls
        import mp_parse.curve_extract as curve_extract
        import mp_parse.dms_forms as dms_forms
        import mp_parse.record_calls as record_calls
        import mp_parse.source_alignment as source_alignment
        import mp_parse.tie_ins as tie_ins

        bearing_text = "N 56-40-30 W 125.00 feet"
        assert dms_forms._normalize_bearing_forms(bearing_text) == calls._normalize_bearing_forms(
            bearing_text
        )
        assert dms_forms.extract_direction("S 56°40'30\" W 100 feet") == calls.extract_direction(
            "S 56°40'30\" W 100 feet"
        )

        curve_text = (
            "THENCE along a curve to the right having a radius of 200.00 feet, "
            "a central angle of 30°00'00\", and an arc length of 104.72 feet"
        )
        assert curve_extract.extract_curve_info(curve_text) == calls.extract_curve_info(curve_text)

        rec_text = "THENCE N 45°00' E (record N 44°55' E) 100.00 feet to an iron pin"
        assert record_calls._scan_record_calls(rec_text) == calls._scan_record_calls(rec_text)

        assert tie_ins._states_complete_course(
            "THENCE N 45°00' E 100.00 feet"
        ) == calls._states_complete_course("THENCE N 45°00' E 100.00 feet")

        smap_sub = source_alignment._SourceMap("N 45° 10' E 100 ft", "N 45°10' E 100 feet")
        smap_fac = calls._SourceMap("N 45° 10' E 100 ft", "N 45°10' E 100 feet")
        assert smap_sub.source_wording(0, 10) == smap_fac.source_wording(0, 10)

        call = calls.extract_single_call("THENCE N 45°00' E 100.00 feet to an iron pin", 1)
        assert call is not None
        assert call_audit._tangent_not_stated(call) == calls._tangent_not_stated(call)
