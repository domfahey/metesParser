# Changelog

All notable changes to the metesParser project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Lone curve with no stated bearing (`mp-verify`):** a parcel whose only unplaced course is a curve with a radius, arc length and side but no bearing can now verify, when the gap left by the other courses equals the curve's chord and both ends of the curve meet the adjoining courses squarely or smoothly. The calculated bearing is reported in the check `curve_placed_by_closure` as not stated in the deed; it is never stored or exported. When only the gap matches, the parcel still needs review and a warning offers the calculated bearing.
- **Drawing a curve placed by closure (`mp-verify`, `mp-export`, `mp-review`):** plots, dashboards, maps and review deliveries now draw such a curve, where the parcel used to appear incomplete. It is labelled as calculated and not stated in the deed, and is dashed on the plot page, the dashboard and the in-chat Mapbox preview. Stored plots of other parcels are unchanged; a stored plot of a parcel with such a curve must be prepared again.
- **Sample deeds (`sample_deeds/`):** 22 recorded New Jersey deeds with ground truth (95 courses), which brings the set to 109. Only the pages needed for the description are included. All 22 verify.

### Fixed

- **Course figures left in `along` (`mp-parse`):** the text naming what a course runs along could end with the course's own bearing when it was printed "31 minutes and 49 seconds", with the words leading into the bearing ("on a course of"), with an "and" left before wording moved to notes, or with a curve's side, radius and arc. These are now left out, because each is already recorded elsewhere. Interior angles, "parallel with" and other wording stay. Bearings, lengths and verification of the sample deeds do not change.
- **Bearings in words (`mp-parse`):** "North thirty-five degrees twelve minutes East" was read as having no bearing, so its course could not be placed. Words that state exactly one bearing are now read; figures in brackets after them must agree. Other wording still stops for review.
- **Courses leading to the beginning point (`mp-parse`):** courses announced as "the following three courses along the side of Gull Cove from a point" were read as part of the boundary, and the first of them, marked "(a)", was dropped without a warning. They are now all read as ties.
- **Foot-mark lengths hidden by a later length (`mp-parse`):** "N 45° E 150' to a pin 10 feet from the road" was read as 10 feet, because the tie in words was taken as the first length stated, and a parcel with that wording on opposite sides could verify at the wrong size. When the length in words may only locate or describe something ("10 feet from the road", "10 feet outside the wall", "10 feet long") and a different foot-mark number comes before it, the course is now ambiguous and must be reviewed. The parser does not choose between the two, because the mark may as well be a width or an elevation ("along Oak Street, width 60', 150 feet from the corner"), so some courses that were read correctly now need review too. The check never changes one length into another. A plain second length ("150' to a pin, 10 feet to a stone") is still read as before. No sample deed changes.
- **Courses with an ambiguous length dropped as other text (`mp-parse`):** a course without a bearing that stood before the first course or after the closing one ("... to the POINT OF BEGINNING. Thence along the creek 150 feet to a stone, 10 feet to an oak.") was taken for text outside the description when its length was ambiguous. It was dropped without a record, and the remaining courses could verify and export. When THENCE introduces such a fragment, or it is worded as a course ("to a stone", "with the meanders of the creek"), strict extraction now raises an error and non-strict extraction records a skipped course. Other text with two lengths, such as a numbered building restriction, is still ignored.
- **Courses without THENCE dropped as other text (`mp-parse`):** a course with neither THENCE nor a bearing was dropped without a record when it followed the closing course ("... to the POINT OF BEGINNING. Running along the creek 150 feet to a stone.") or stood in the BEGINNING clause ("BEGINNING at a pin; along the creek 150 feet to a stone; THENCE ..."), and the remaining courses could verify and export. Strict extraction now raises an error for it, and non-strict extraction records a skipped course. A tie measured from an object, an easement, a title recital or a covenant "running with the land" is still not a course.
- **Courses after "Containing 1 acre." dropped (`mp-parse`):** everything after a sentence starting "Containing", "Being the same", "Subject to", "Surveyed by" or similar was cut without a record, even a course with a bearing ("... to the POINT OF BEGINNING. Containing 1 acre. N 45° E 150 feet to a stone."), and the remaining courses could verify and export. When a later sentence opens as a course, strict extraction now raises an error and non-strict extraction records a skipped course. The course is not extracted. A course in the same sentence as a right over other land ("Subject to an easement ...; running N 45° E ...") is still ignored.
- **Numbers with an unreadable digit (`mp-parse`):** "4[?]6.00 feet", "4?6.00 feet" and "4_6.00 feet" were read as 6.00 feet with no warning, and a parcel could verify on that length. Curve radii, arcs, chords and central angles, and stated areas, were misread the same way. A length or curve element with such a mark touching its digits now stops a strict extraction and is recorded as a skipped course otherwise; no other length in the course is read in its place. An area with one is reported as not stated. A mark that stands for a word ("along [illegible] Street 100 feet") does not block a readable length. No sample deed changes.
- **"Thence running:" before a course list (`mp-parse`):** "and from thence running:" on its own line before "(1) ..." was recorded as a lost course, so a good description could not verify. It now only introduces the courses, as a bare "thence:" already did.
- **Lengths in words and figures (`mp-parse`):** "one hundred (100) feet", "two hundred eight and fifty hundredths (208.50) feet" and "one hundred feet (100')" were not read, so a course stated that way was skipped; if it named another length ("one hundred (150) feet along a wall 30 feet"), that one was read in its place. The figures are now read when the words state the same number. When they differ, or the words cannot be read, the course stops for review.
- **Whole number and fraction joined by "and" (`mp-parse`):** "100 and 50/100 feet" and "one hundred and 50/100 feet" were read as 0.5 feet. The first now stops for review; the second is read as 100.5 feet.
- **"Curve bearing to the right" (`mp-parse`):** the side of a curve worded "a curve bearing to the right" or "curving Northwesterly to the left" was not read, so the course was skipped. "The curve to the right of way line" was read as a turn to the right; it now states no side.
- **Lengths stated only in words (`mp-parse`):** "one hundred feet" was not read, and "one hundred feet, along a wall 30 feet" was read as 30 feet. Words that state exactly one number are now read; others ("one hunderd fifty feet", "along Route Nine one hundred feet") stop the course for review. Names and widths ("Three Mile Creek", "a fifty foot road") are not lengths.
- **Courses with a length but no direction (`mp-parse`):** "Thence 150 feet to a pin" outside the description (after the closing course or before BEGINNING) was dropped without a record, and the remaining courses could verify. It is now recorded as a skipped course, unless it describes a right of way or easement.

## [0.8.1] - 2026-12-30

Versions: `metesparser` 0.8.1; `mp-parse`, `mp-verify`, `mp-export` and `mp-review` 3.0.1; `mp-ocr` 2.0.1; `mp-models` 2.2.0; `mp-bearing` 1.2.1; Claude plugin 3.0.1. The review engine is now 3.0.1, so reviews saved by the 3.0.0 engine inspect as stale and must be re-run. Some deeds that verified in 0.8.0 now need review, because their bearings could not be read safely. The 89 sample deeds read and verify as they did in 0.8.0. Covers PRs #92–#110 (#105, #106 and #107 were closed in favour of #109).

### Changed

- **Documentation drift:** the architecture, API, developer, contributing and plugin guides now match the code: `extract_calls()` returns `(flat_calls, tracts)`, closure diagnosis, description comparison and the browser scenario calculator cover supported circular arcs, `call.quality` is not populated by verification, the `metesparser` CLI lists `export` and `batch`, the unit table includes `us_survey_feet`, and monolith `models.py` is mirrored by hand.
- **CI security audit:** ignores Pillow advisory GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940) until a fixed release exists. It concerns `ImageMath` integer division, which neither this project nor its Pillow-using dependencies call. See [TESTING.md](docs/TESTING.md#ci-jobs-and-security-audit).
- **Review engine 3.0.1 (`mp-review`):** `ENGINE_VERSION` is now 3.0.1 because the bearing fixes below change parse results, so reviews saved by the 3.0.0 engine inspect as stale and must be re-run. Installing `mp-review`, `mp-export` or the root package now brings in the fixed `mp-verify`.

### Fixed

- **Two-decimal degree bearings (`mp-bearing`, `mp-parse`, `mp-verify`):** "N 45.50° E" was read as packed degrees-minutes (45°50′, about 45.83°) instead of failing closed, so a deed using decimal degrees got a wrong bearing with no warning. Two-decimal values now leave the azimuth empty with "incomplete bearing - ambiguous decimal degrees", as one- and three-decimal values already did, and a structured quadrant in that form blocks verification. This includes 60 or more after the point ("N 45.75° E"), which previously stopped the whole description with an invalid-packed-minutes error in strict mode (non-strict skipped the course). The ambiguity note is now kept beside meander and tangent notes. Values ending in `.00` read the same either way and still parse. See [ADR 0008](docs/adr/0008-fail-closed-two-decimal-degree-bearings.md).
- **Four-or-more-decimal degree bearings (`mp-bearing`, `mp-parse`, `mp-verify`):** "N 46.1631° E" was read as packed degrees-minutes-seconds (46°16'31"), so a deed meaning 46.1631° got a wrong bearing with no warning, or stopped a strict parse when the minutes or seconds were 60 or more. These values now leave the azimuth empty with "incomplete bearing - ambiguous decimal degrees", and a structured quadrant in that form blocks verification. All-zero decimals (`45.0000°`) still parse. This withdraws the packed reading added for bug #43; `parse_packed_dms()` and the explicit packed revision formats are unchanged, and `extract_direction(strict=...)` no longer has an effect. See [ADR 0009](docs/adr/0009-fail-closed-four-decimal-degree-bearings.md).
- **Unread curve tangents (`mp-models`, `mp-parse`, `mp-verify`):** a curve with a chord verified, and could be exported as verified, even when the tangent the deed stated could not be read ("S 10.5° W", "S 95°30'00\" W", "S 10°30'", "azimuth 190°30'") and so was never checked against the chord, or when an adjoining line's bearing was read in its place. The wording is now kept in a "tangent bearing not read: ..." note, and verification is blocked until an azimuth is supplied. Curves that state no tangent still verify by their chord. See [ADR 0009](docs/adr/0009-fail-closed-four-decimal-degree-bearings.md).
- **Comparing ambiguous bearings (`mp-verify`, `mp-ocr`):** double entry did not report two different ambiguous decimal bearings, and OCR escalation did not report them on curves, because neither reading has an azimuth. Both now compare the deed's wording.
- **Garbled bearings read as due north or south (`mp-parse`):** the rule that reads "thence S 289.81 feet" as due South also caught quadrant bearings with a misread degree mark ("S 10*30' W", "S 1O°30' W", "S 10,30' W", "S 95˚30' W", "S 10 * 30' W"), so the course got azimuth 180 with no warning. Bearings with these degree-mark misreads are now left alone and fail closed (a strict parse reports a malformed course, a lenient one leaves the azimuth empty with a note); distances such as "1,289.81", "100'", "100-1/2" and "100½" still read as due. The same rule could also stall on a long dot leader after a distance ("thence S 100 ...."), taking time that doubled with each dot; it no longer does.
- **Neighbouring bearings read as a curve's tangent (`mp-models`, `mp-parse`, `mp-verify`):** a curve that states no tangent took the bearing of a tie or adjoining line as its tangent ("to a point on the line of lands bearing N 45°40' E", "in the line of Smith, which line runs S 20° W"), so its verification compared the chord with a direction the deed never gave it, and could pass when the two happened to agree. Such a curve now gets no azimuth and the new note "tie or adjoiner bearing not used as tangent: ..." (`NEIGHBOUR_BEARING_NOT_TANGENT_NOTE_PREFIX`), which blocks verification until an azimuth is supplied. A curve's own stated or labelled tangent is still read. See [ADR 0010](docs/adr/0010-fail-closed-on-neighbour-bearings-for-curve-tangents.md).
- **Misread quadrants are not due directions (`mp-models`, `mp-parse`, `mp-verify`):** "N 45o E 100 feet" was read as due North, and a parcel built on it could verify. A due direction directly followed by the leftovers of a misread quadrant (a number that is not a length, or a second direction) is now removed, with the note "bearing not accounted for: ...", and a boundary course without its bearing blocks verification until a reviewer supplies it. Double entry disagrees whenever an entry lost its bearing this way. The check does not read the rest of the course or judge whose bearing a direction is, so another line's bearing is read as before. No sample deed changes. See [ADR 0011](docs/adr/0011-remove-due-directions-left-by-a-misread-quadrant.md).
- **Stale review lineage (`mp-review`):** `inspect-artifacts` stopped at an engine or replay version mismatch before recording the review's input and calls identities, so a plot drawn from an older engine's `calls.json` inspected as `present_valid` and the review offered no re-run command. The review is still `stale`, and its plots are now `blocked` by it.
- **Areas and shallow curves (`mp-verify`):** the area of a parcel at large grid coordinates, and the area and plotted points of very shallow curves, no longer lose precision to rounding. (#102)
- **Curve consistency (`mp-verify`, dashboard):** a stated tangent and radial bearing are now compared using only the rounding of the bearings. Rounding in the curve angle no longer loosens that check. (#99)
- **Curve wording (`mp-parse`):** a course's direction and radius are no longer taken from another curve named in the same text, and repeated curve clauses no longer slow the parser. (#99)
- **Descriptions, exceptions and recitals (`mp-parse`):** strip exceptions written with hyphens, fractions, run-together OCR words or overflowing widths keep blocking verification; exception clauses are removed only at their own wording; and acreages, basis-of-bearing angles, witness-tree measurements and abbreviated street or lot references are no longer cut short or partly read. Several searches that slowed sharply on long texts were fixed. (#100, #101)
- **Exports (`mp-export`):** CSV files with carriage-return line ends are read without changing quoted text; the publication inventory rejects duplicate file names and excessive nesting, and matches Unicode names consistently; long audit excerpts and tract labels are kept. (#100)
- **Dashboard and images (`mp-export`, `mp-review`):** browser calculations treat a saved indefinite-course note as indefinite and check the stated direction against a radial-derived chord, as verification does. Images are fully decoded before they are embedded in an SVG or the raster picker. (#99)
- **Input checks (`mp-review`):** duplicate JSON keys in comparison requests and parcel-service replies, parcel-service redirects, malformed overlay coordinates and unreadable settings files are reported as errors, and corpus files must stay inside their manifest's folder. (#99, #101)
- **OCR and command line (`mp-ocr`, `metesparser`):** a cached OCR reply stored for a different request is rejected; the experimental call-extraction prompt shows valid JSON, and fenced JSON replies are accepted; `extract` checks its output path before it runs OCR; wheel installations use the packaged prompts; run manifests are written atomically. (#99, #100, #103)

## [0.8.0] - 2026-12-14

Versions: `metesparser` 0.8.0; `mp-parse`, `mp-verify`, `mp-export` and `mp-review` 3.0.0; `mp-ocr` 2.0.0; `mp-models` 2.1.0; `mp-bearing` 1.2.0; Claude plugin 3.0.0. The review engine is now 3.0.0 because verification results changed (#88), so reviews saved by the 2.0.0 engine inspect as stale and must be re-run. Covers PRs #76–#90.

### Added

- **OpenRouter provider (`mp-ocr`, monolith, CLI):** `OpenRouterClient` behind `METESPARSER_LLM_PROVIDER=openrouter` / `--llm-provider openrouter`, using the existing `openai` SDK. Defaults to `anthropic/claude-haiku-5.5` with fallback `anthropic/claude-sonnet-5.5` and `reasoning_effort="low"`; supports inline PDFs, an optional `pdf_engine`, and bounded failover retries. (#77)
- **Blind high-DPI OCR escalation (`mp-ocr`, `Pipeline`, CLI):** opt-in `escalation_policy="never" | "closure_failed" | "unverified"` re-reads located legal pages as images (deterministic PDF-to-PNG preprocessing in `mp_ocr.preprocessing`, `generate_text_with_images()` for all three providers, `locate_legal_pages.yaml` page triage). The escalation pass never sees closure errors; any disagreement attaches a failed `ocr_escalation_agreement` check and keeps verified export closed. CLI: `--escalate-policy`, `--escalate-provider`, `--escalate-dpi`. Needs the `vision` extra. (#84, #85)
- **Stage 3 measurement integrity guard (`mp-ocr`, monolith):** `verify_normalization_integrity()` falls back to Stage 2 text when LLM normalization reorders, drops, duplicates or changes bearings, angles, distances or curve directions, keeping the raw Stage 3 output in `LLMStageRecord`. (#84)
- **`PipelineResult` and `Pipeline.run_detailed()`:** a frozen result carrying stage metadata and the escalation report; `Pipeline.run()` keeps its return shape and neither method writes exports. `metesparser extract --audit` writes `<stem>.audit.json`/`.html`. (#85)
- **`metesparser export` and `metesparser batch`:** export a CSV as local-feet GeoJSON (`geographic_crs_established: false`) or a `metes-review plot`-compatible `review-handoff`, and run extraction over several PDFs into one output directory. Primary-OCR flags `skip_llm_normalize` and `triage_primary_pages`. (#86)
- **Circular-arc advisory preview (`mp-export` dashboard):** arc preview math, SVG arc rendering and `mp_bearing`-aligned quadrant parsing in `dashboard.js`; strictly advisory. (#86)
- **Model evaluation script:** `scripts/eval_model_vs_gt.py` scores one model end-to-end against all 87 sample ground truths, with an offline `--self-check`, checkpoint resume and cost tracking. (#79)
- **Architecture decision records:** [`docs/adr/`](docs/adr/README.md) records seven existing decisions (description-role gate, verbatim ground truths, Stage 3 default, OCR boundary, monolith models, indefinite CSV note, license) and when to write a new one.
- **GitHub Actions CI:** `.github/workflows/ci.yml` runs five parallel jobs (quality and type, root tests, package tests, plugin tests and review corpus, `pip-audit`) with SHA-pinned actions. (#85, #86)

### Changed

- **Primary OCR Stage 3 normalization (`mp-ocr`, `Pipeline`, CLI):** `skip_llm_normalize` now defaults to `True`, relying on `mp-parse`'s deterministic normalizer instead of Stage 3 LLM normalization (backed by an 87-deed live Haiku 5.5 benchmark: 83/87 exact deeds vs 82/87 baseline, 638/648 courses, -33.3% API calls, -15.6% cost, -14.8% wall time). Pass `skip_llm_normalize=False` (or `--no-skip-llm-normalize` on the CLI) to opt back into Stage 3 LLM normalization. (#87)
- **Gemini defaults (`mp-ocr`, monolith):** default model `gemini-3.6-flash` with fallback `gemini-3.8-flash` (replacing the retired `gemini-2.5-flash`), `thinking_level="LOW"`, `v1beta` auto-selected for preview models, and the `gemini` extra now requires `google-genai>=3.0.0`. (#76)
- **OCR prompts:** plain-text output with no Markdown, and a clear split between multi-tract conveyances (keep every tract, exception and easement) and competing descriptions of one parcel (keep the full survey description). (#77)
- **Coverage floors:** 95% for `src/metesparser` and for each of the seven workspace packages, enforced by `make test-cov` and `make test-packages-cov`. (#83)
- **Module structure:** five monolith duplicates are now thin package facades (`models.py` stays separate); large `mp-parse`, `mp-review` and `mp-verify` modules are split with their public and private names re-exported; `mp_models.canonical` is public, and a test forbids cross-package private imports. (#86)
- **Sample ground truths store verbatim printed values:** the 19 records that held geometry-corrected values now record what the deed prints, with misprint context in `notes`; eight misprinted deeds now record their as-printed misclosure and `closure_passed: false`. `printed_*` override fields are no longer allowed. (#78)
- **Verified-export reruns:** a rerun stops if an output was edited, its ownership cannot be established, or a legacy verification summary lacks the SHA-256 inventory; use a new output name in those cases. A partially verified PDF counts as unverified while eligible tract exports are kept. (#88)
- **Tests:** 50 test modules reworked to check ordered course values, source wording and real cache, CSV and publication behaviour instead of counts and existence; ground-truth checks match each course's lengths and curve dimensions to their printed labels. No production code changed. Details: [test signal audit](docs/implementation/2026-12-13-test-signal-audit.md). (#83, #89)

### Fixed

- **Page triage fallback and multi-image indexing (`mp-ocr`, `scripts/eval_model_vs_gt.py`):** replaced closure-based triage fallback with shared structural truncation detection (`detect_triage_truncation_reason`, checking zero calls, malformed `skipped_courses`, insufficient boundary calls with 2-call width-and-depth rectangular lot support, and missing POB closure), added 1-page interior gap bridging (`_bridge_located_page_gaps`), and interleaved explicit `Image N:` ordinal labels on multi-image requests across OpenAI, Gemini, and OpenRouter (87-deed live Haiku 5.5 D1+D4 benchmark: 85/87 exact deeds, 641/648 courses, 72 strict subsets / 1 fallback, -21.3% cost, -20.9% wall time vs baseline). (#87)
- **Deed parsing, verification and export (16 audit findings):** a wrapped `100-1/2 feet` no longer becomes 500.5 ft; original wording and per-course source excerpts are preserved; contradictory bearings and curve measurements require review; perimeters agree between GeoJSON metadata and course sums; tract metadata and independent-entry checks apply throughout verification; indefinite flags survive CSV round trips through the reserved `indefinite course - requires review` note; exports publish complete file sets; missing OCR pages are recovered when the endpoint is offset; responding-model attribution survives cache replay; exact evaluation scores require complete extraction. The CSV keeps its 22 columns. Details: [audit regressions](docs/implementation/2026-12-13-audit-regressions.md). (#88)
- **Gemini retry and failover:** errors from the real `google-genai` SDK expose the HTTP status on `.code`, so retries and failover now trigger in production. (#76)
- **Street names classified as monuments (`mp-parse`):** a road-suffix lookahead stops names such as `Sycamore Street` and `Walnut Street` from being classified as tree, stone or natural-feature monuments. (#82)
- **Geometry (`mp-verify`, `mp-models`, monolith):** `BearingConverter.enrich_call_with_azimuth` keeps blocking and verbatim notes; plotting honours indefinite courses and checks chord-only curve orientation; sub-tolerance closing-junction contacts are exempt from curved-boundary intersection checks; straight-boundary checks evaluate the closing pair and two-course backtracks; artifact inspection keeps the most severe status. Polygon and corridor self-intersection checks use a sweep line (about 2.3 s to 2 ms for 2,000–4,000 segments). (#85, #86)
- **Sample ground-truth corrections:** 89 Haddon Ave course 3 restored to 146.44 ft; 31 Pennbrook block restored to 64.21; name, bearing, hyphenation and precision fixes across 15 E Redman Ave, 1 Walnut St, 1350 Brace Rd, 219 Berlin Rd, 104 and 116 Kings Highway E, and 8 and 17 Kings Highway W; false Sycamore Street tree monuments removed. (#80, #81, #82)

### Security

- **Dependencies:** `pillow` 13.0.0, `pypdf` 7.2.0 and transitive `urllib3` 2.8.0 for published CVEs; the chat Skill bootstrap uses `uv` 0.13.10. `Image.open()` calls pass explicit format allowlists. (#85, #86)
- **Trust boundaries (`mp-review`, `mp-export`):** bounded single-open PDF and image reads, shared `mp_review/path_safety.py` (symlink, ancestor and `..` checks, `O_NOFOLLOW`, atomic writes), hardened revision loading, and `default-src 'none'` CSP tags on every standalone HTML output. (#86)

## [0.7.1] - 2026-11-25

Versions: `metesparser` 0.7.1; `mp-models`, `mp-parse`, `mp-verify`, `mp-export` and `mp-review` 2.0.0; `mp-bearing` 1.1.0; `mp-ocr` 1.0.1; Claude plugin 2.0.1 (review engine stays 2.0.0 so saved 2.0.0 reviews remain compatible).

### Changed

- **License:** MetesParser is now licensed under the GNU Affero General Public License, version 3 only (`AGPL-3.0-only`), replacing MIT, with commercial licenses available from the copyright holder. No version was released publicly under MIT. See [License](README.md#license).

### Removed

- **Third-party sample data:** a sample dataset and the 22 sample deeds taken from it, which were not licensed for distribution. 87 sample ground truths remain. Regression tests keep short excerpts or synthetic equivalents of their wording.

### Fixed

- **Fail-closed parsing and stated-area validation (`mp-parse`):** fail closed on malformed negative, spaced-negative, and scientific-notation lengths, curve elements, angles, and stated areas; preserve conveyed-portion area recitals (`being part of the original lot`) and sentence boundaries; prevent empty dropped tract segments or unaligned gaps from hiding non-positive stated areas; harden `TH` normalizer and PLSS section guards; preserve per-segment POC extraction on `Tract.poc_description`.
- **Linear parsing performance (`mp-parse`):** replace quadratic backtracking and unwindowed alignment in `_uncovered_text_gaps` (anchored k-token alignment + local `_ALIGN_WINDOW`), `extract_area_statement`, `extract_prior_conveyance`, `extract_witness_trees`, `extract_pob`, `_has_malformed_foot_mark`, and `QUADRANT_PATTERN` / `_TH_*` atomic groups.
- **Models and bearing math (`mp-models`, `mp-bearing`, monolith):** reject booleans on all `FiniteFloat` fields across `_Model` and `_Message` via shared `_NoBoolFloatModel` while preserving standard JSON Schema numeric bounds; export shared `coerce_bool_field` and `stated_areas_match`; guard non-finite/boolean inputs in bearing and curve calculators and normalize IEEE-754 `-1e-17 % 360.0` in `azimuth_to_quadrant`; call `LegalDescription.model_rebuild()` on monolith models.
- **Verification and verified export (`mp-verify`, `mp-export`, `Pipeline`):** validate `stated_area_sq_ft` and `closure_tolerance_ft` (rejecting non-finite, boolean, and negative values); align multi-tract deed-level `stated_area_sq_ft` across `verify_closure`, `export_verified_csv`, and `Pipeline` (excluding deeds with `EXCEPTION` tracts); reject unlisted/conflicting supplied tracts in `export_verified_csv`; avoid stamping `EASEMENT_TRACT_NOTE` onto shared boundary legs during single-tract verified export while failing closed on ambiguous equal-call subsets; block `is_fully_verified()` on exception-only `verify_tract(calls, tract=None)` calls and compute main-traverse confidence without positioned exception calls.
- **Review engine, OCR cache, CLI, and tooling (`mp-review`, `mp-ocr`, `scripts/`):** wire `PreparedText.unresolved_commencement` into `mp_review.api`, sync explicit `--area` overrides onto sole boundary tracts, align `[EXCEPTION, EASEMENT]` call retention across text/JSON/PDF paths, and fix `_find_project_root` symlink handling; include `model_name` in OCR cache identity with atomic `0600` temp writes and cycle-guarded client unwrapping; enforce case-insensitive collision checks, `SIGINT`/`SIGTERM`/`SIGHUP` temp-config cleanup, and null `api_key` rejection in `scripts/parse_pdfs_to_md.sh`; enforce exact workspace wheel sets in `scripts/build_claude_plugin.py`; align `WARN` status labels in `scripts/backfill_run_registry.py`.

## [0.7.0] - 2026-11-01

Versions: `metesparser` 0.7.0; `mp-models`, `mp-parse`, `mp-verify`, `mp-export` and `mp-review` 2.0.0; `mp-bearing` 1.1.0 (additions only); `mp-ocr` 1.0.1 (adds its `py.typed` marker); Claude plugin 2.0.0. The review engine is now 2.0.0, so reviews saved by the 1.0.0 engine inspect as stale and must be re-run.

### Added

- The chat Skill ZIP and its checksum are attached to the GitHub release alongside the plugin ZIP.
- Sample-deed ground-truth checks: every one of the 109 ground truths has been checked twice against its recorded PDF, and `tests/unit/test_ground_truth_consistency.py` checks each one's bearings, distances, `along`/`to` wording, course counts and stored closure against its own legal text. Misprinted values record the intended value, with the printed value in `printed_distance_ft` or `printed_bearing_azimuth_deg_from_north`.
- Standalone Claude chat Skill archive: one discoverable entrypoint, thirteen embedded procedures and the existing deterministic engine. `make chat-skill-build` produces the ZIP and checksum. Generated instructions use paths inside the extracted archive.
- Explicit chat runtime setup: host or cached `uv`, or a pinned, hash-checked bootstrap for Linux and macOS (x86_64/ARM64), then locked dependency provisioning. Offline setup and ordinary invocations never download the bootstrap tool. Native chat acceptance is pending.

### Changed

- **Breaking:** Verified CSV adds `curve_type` as the 22nd (last) column. Legacy 21-column CSVs still import. CSV import requires the exact header and row width, reports rejected rows and accepts a UTF-8 byte-order mark.
- **Breaking:** Verified export fails closed on description roles. Each tract records whether its role (parcel, addition, exception, easement) came from an explicit heading, from being the deed's only description, or from wording. If a deed has more than one description and any role is inferred, verification blocks every tract and no verified CSV is written through any path. Blocking notes survive CSV/JSON round trips and re-reviews. Easement and exception tracts are never eligible. Text review refuses deeds with more than one parcel description. An ordinary single-description deed is unaffected; a sole description introduced by grant, exception or reservation wording is blocked too. Rights-only reservations are noted rather than treated as land exceptions. See [description roles](docs/ARCHITECTURE.md#description-roles-and-verified-export).
- Non-strict extraction records unparseable courses as skipped, with their course number reserved. Verification and verified export block on them instead of dropping them silently.
- Closure results expose `area_available`, `perimeter_available` and `misclosure_available`. Unavailable values read "not determined" instead of 0.0.
- **Delivery packages are `delivery-2`.** Existing `delivery-1` packages still replay. Republishing an existing delivery id now fails. A crashed publish no longer blocks its id, because output goes to a staging directory that is renamed into place. Replay reports `not_verified` when the host cannot rebuild the recorded coordinate operation or lacks a grid.
- **Dashboard calculator is `dashboard-1.2.0`.** Dashboards saved by earlier versions show as stale and must be rebuilt.
- Every CLI command reads JSON input through one depth-checked reader. Deeply nested input returns `invalid_input_json` (exit 2).

### Fixed

- Never fabricate deed values: derived tangents, arcs, chords and deltas stay out of stated fields. A course with no length of its own fails closed instead of borrowing an offset, width, record or monument dimension. Record bearings and distances stay verbatim in notes and never become course values.
- Read lengths and bearings correctly: fractional and comma-grouped lengths (`100 1/2 feet` was read as 2 ft), compound feet/inches, leading decimals, tabular curve labels, out-of-range and spelled-out bearings, and stated seconds. Ambiguous decimal degrees are flagged, not converted.
- Stop silently losing courses: courses joined by "and" or stated inside the BEGINNING clause, merged courses in one fragment, passing calls and wording after the closing course are extracted, noted or fail closed.
- Classify ties and strip exceptions and easements: COMMENCING ties are tie-ins, strip exceptions are noted as unapplied with a verification warning, and appurtenant easements become their own tracts instead of boundary courses.
- Keep `along` and `to` verbatim: qualifiers and adjoiners are kept, the course's own length and record wording are removed, and destinations no longer stop at an initial.
- Verification shares one rule per curve question, scales tolerances with the deed's rounding, never treats spirals as circular arcs, and records no placeholder misclosure in audits.
- Extraction time grows linearly again on long descriptions (source alignment had become cubic).
- Delivery replay carries the publishing host's recorded software versions, so upgrading `mp-export` or a renderer no longer makes published packages fail replay. Every artifact must still re-render byte for byte.
- Read more bearing and length forms: bearings mixing words and symbols (`North 34 degrees 02' 00" West`, `26 deg. 00' 41"`), comma-separated word bearings, assessor shorthand (`S0DEG 49M 20S W`, `N 89D 05M 3SEC W`), and decimal commas (`100,50 feet` is 100.50 ft). A note between a number and its unit (`704.61 (surveyed as 704.60) feet`) is moved after the unit.
- Split joined courses: courses joined only by a comma, or by a sentence break ("…to a point. S 18°05'10" W …"), become separate courses; offset preambles do not. Courses numbered before the first "thence" are kept.
- Mark tie courses from the deed's wording: courses from a "Commencing" or "Starting" point to the point of beginning (including "for the point of beginning"), and announced tie series ("being the following two courses", "located at the following …"), are extracted and flagged as ties rather than dropped. When the point of beginning is never stated and the full traverse does not close, the fewest leading courses whose removal lets the rest close within 0.01 ft are flagged as ties, each with a note and audit decision saying so. The closing course is never a tie, and one tract's commencement no longer marks another tract's courses.
- Split descriptions and schedules: "SCHEDULE A-2" headings start a tract, and a second complete description that follows one closing at its point of beginning becomes its own tract (its role is inferred, so the description-role policy applies).
- Exceptions: "EXCLUDING THAT PART" introduces an exception, an exception inside a headed tract keeps its courses flagged `is_exception`, and conditional wording ("except in the case of", "except as otherwise provided", "unless") is not an exception. A lot conveyed by reference ("Lot 48 … excluding that part …") yields no parcel courses in strict mode instead of an error.
- The curve direction in "turning to the left" and non-tangent wording ("non-tangential") are recognized, and an endpoint described as lying on the next curve no longer makes a straight course a curve.
- **Documentation:** corrected Python API examples and chat setup steps; aligned architecture and testing guidance with both Claude distributions.

## [0.6.0] - 2026-10-29

### Added

- Durable review revisions with exact incomplete-input recovery, stable tract/call identities, immutable publication and retry, and separate source-correction evidence. New `revision-template`, `save-revision`, `inspect-revision` and `render-revision` commands preserve original readings and keep current drafts separate from last-valid geometry.
- Structured line/circular-arc entry, insertion, removal and reordering with explicit angle formats, units, course roles and source references. Shared revision rendering supports arcs; unsupported input remains recoverable without invented bearings.
- Revision-specific SVG, PDF, DXF and geographic GeoJSON delivery through `export-review` and `inspect-delivery`. Packages freeze revision, layer, unit, placement and presentation choices; retain source/omission metadata; and publish their manifest only after all required outputs succeed.
- Centerline corridor construction with ordered left/right width intervals, tapers, joins, caps, topology checks and a declared linear error budget. Schema 1.2 revisions retain exact construction inputs through save, reopen, plotting and export.
- Supplied-reference PLSS geometry for the explicitly supported rectangular aliquot subset, preserving unique dataset/reference identities, source corners, CRS and derivation rules. Missing, ambiguous and unsupported references cannot produce nominal section geometry.
- Offline raster control-point picker with named fit controls and checkpoints, native/subpixel coordinates and downloadable registration inputs. Raster registration remains separate from deed placement.
- Added reusable runtime commands for schema 1.1 source validation, read-only artifact freshness inspection with conditional restart guidance, and standalone closure-sensitivity diagnosis. Skills invoke these helpers when appropriate; they preserve advisory `needs_review` status and do not certify source accuracy or closure.
- Added the `compare-descriptions` capability for explicit source-linked `ComparisonRequest` inputs, with advisory component grouping and tentative structural differences. Unknown bearing bases and unsupported alignments remain unresolved rather than inferred.
- Added `plot-corridor`, `plot-plss-reference` and `export-review-package`; the plugin catalog now has 13 entrypoints: ten capabilities, two workflows and the `review-deed` compatibility alias.
- Behavioral evaluation scenarios and materialized synthetic inputs for document intake, multi-tract resume, registration, corridors, PLSS and delivery. The paired-evaluation protocol keeps grading rubrics hidden; local fixture checks do not establish native Claude/Cowork acceptance.
- Standalone `metes-review plot` with strict call/relative JSON and CSV inputs, preserved source bytes, reusable plot inputs, deterministic geometry, and offline HTML; plotting never grants verified-export status.
- Composable plotting and parcel-overlay skills, shared artifact handoff/invalidation guidance, and focused review/dashboard workflows that reuse valid upstream work.
- Source-linked dashboard plots with analytic arcs, honest partial boundaries, closure detail, zoom/pan and frozen advisory scenario placement; version 1.1 preserves v1.0 compatibility.
- Optional projected vector overlays, explicit named-point residuals, GeoJSON reprojection and scanned-map affine calibration with retained source bytes and independent provenance/stage hashes.
- `metes-review import-overlay`, `register-raster` and exact-identifier NJGIN `fetch-parcel`; optional geo runtime, offline plugin/browser verification and focused skill guidance.
- Deterministic relative-angle models and analysis API, legacy facade, and `metes-review analyze-relative` command. Source-linked local geometry stays separate from canonical verification and verified CSV export.
- Validated `mp_models.dashboard` source ledger, deterministic dashboard calculation stages, intact-stage cache reuse, and an offline `metes-review dashboard` renderer with isolated advisory scenarios.
- Claude plugin `deed-closure-dashboard` bundle/playbook documentation and synthetic runnable example. Native reading remains separate; dashboards do not publish or write verified CSV.
- Claude plugin workflow for any source document: native text conversion, explicit metes-and-bounds description selection before closure, and deterministic review of the selected boundary.
- Plugin usage/source-preparation references, per-skill READMEs, and a plugin-specific changelog.
- Project motivation, design pillars, and WIP notice to README (PR #35)
- **Recorded-deed parser fixes** — 10 parser improvements from error analysis of 22 recorded deeds (PR #42):
  - Due cardinal bearing support (`due North` → 0.0° azimuth) in `mp-bearing` and monolith
  - Compressed assessor notation normalizer (DEG/D/M/S/SEC, TH, FT, SLY/NLY/ELY/WLY) in `mp-parse` and monolith
  - Strip exception detection and removal (`except the East 20 feet deeded for roadway`)
  - Multi-parcel deed separation (Parcel A/B, ALSO, TOGETHER WITH markers)
  - Lot-qualifier EXCEPT clause filtering (not treated as structural splits)
  - Configurable closure tolerance with relaxed-tolerance warning
  - Bare cardinal + distance normalization (`thence S 289.81 feet` → `thence due South`)
  - LLM anti-hallucination prompts, dual-notation handling, space-separated DMS support
  - 249 new tests across 8 test files
- 22 recorded sample deeds with ground truth JSON, added separately from the parser fixes.

### Changed

- Reorganize the README around the Claude plugin, deterministic-first design and a concise POC notice; compare Skills, chat, Cowork and Claude Code runtime requirements.
- Document Claude chat functionality gaps and a proposed standalone Skill distribution alongside the existing plugin; both reuse one deterministic engine. The chat archive is not yet implemented.
- Consolidate implementation plans under `docs/plans/` and preserve 32 historical outputs under `docs/archive/extraction-output/`, leaving `output/` for local runtime artifacts.
- Natural document-to-plot routing, source-course accounting and explicit multi-tract outcomes reuse existing acquisition/selection artifacts and resume only affected stages. Workflows stop at the user's requested output.
- Circular-arc closure diagnosis adds independent radius, sweep and orientation sensitivities, and description comparison reports supported arc changes. Conflicting redundant measurements remain explicit errors.
- Packaged runtime dependency resolution includes transitive delivery extras for PDF/DXF support; default and no-geo distributions retain their documented prerequisites.

### Removed

- Plugin/skill-development guides accidentally shipped as product skills; retain metes-and-bounds workflows and project settings support.

### Fixed

- Correct README test-selection examples and Ruff guidance; remove the stale sample-deed count from the agent guide.
- Report missing or changed review/plot HTML separately from replayed geometry during artifact inspection, using the producer-recorded display hashes.
- Preserve per-call delivery provenance so untouched calls remain recorded when another call or tract is edited or source-corrected.
- Keep the raster-control example inside the packaged guide instead of linking to evaluation fixtures omitted from the ZIP.
- Preserve exact drafts, rationale and evidence through delayed imports, rejected/interrupted saves and retries; late completion cannot overwrite newer edits or another document's revision.
- Validate selected scene units, placement hashes, source/call identities and PLSS reference uniqueness before replay or delivery. Unavailable selected values remain unavailable instead of falling back to recorded values.
- Produce reproducible DXF output across fresh processes and Python hash seeds, allowing retained delivery packages to pass deterministic replay.
- Correct nearly parallel corridor miter error bounds and apply shared tolerance-aware sampling to corridor arc GeoJSON exports, with explicit work-limit refusals.
- Check line–arc and arc–arc boundary intersections using finite circular sweeps, including tangencies, overlaps, and unequal radii in either argument order; apply the same guardrails to independent and exception tracts and verified CSV export.
- Count actual BEGINNING clauses rather than closing point/place-of-beginning references, while preserving tracts that open with POINT/PLACE OF BEGINNING.
- Preserve strict parsing, intersection checks, and fresh CSV export verification when integrating multi-tract support; adapt text review to the composable parser's `(calls, tracts)` result.
- Backfill registry handles 0-call deeds, removed stale 7535-933 manifest (PR #34)
- Fixed stale test counts, coverage metrics, and outdated references in docs (PR #36)
- Doctor target now correctly reads `.env` values for API key validation (PR #38)

Local implementation, browser and packaged-runtime results are recorded in the [Cowork workflow evidence ledger](docs/implementation/2026-10-28-cowork-workflow-ledger.md). Native Claude/Cowork acceptance and optional live-provider checks remain unrun; these additions do not grant canonical verification or verified CSV eligibility.

## [0.5.0] - 2026-02-16

### Added
- **Composable Package Architecture** — Refactored monolith into 7 independently installable packages in a uv workspace monorepo (PR #23)
  - `mp-models`: Pydantic schemas, JSONL envelope, units (zero deps)
  - `mp-bearing`: Pure math — azimuth, curves, deltas
  - `mp-ocr`: LLM boundary — PDF → text (OpenAI/Gemini)
  - `mp-parse`: Rule-based parsing — text → calls
  - `mp-verify`: Geometric verification — 8 checks
  - `mp-export`: CSV/JSON/audit HTML output
  - `metesparser`: Pipeline orchestrator + CLI
- `Pipeline` orchestrator class chains mp-ocr → mp-parse → mp-verify → mp-export in a single call
- Cross-package import verification tests (`test_cross_package_imports.py`)
- 24 new sample deeds for 9 properties with ground truth JSON + LlamaParse markdown (PR #30): 1 Walnut St, 101-111 Kings Hwy E, 104 Kings Hwy E, 116 Kings Hwy E, 1350 Brace Rd, 2 Walnut St, 219 Berlin Rd, 36 Kresson Rd, 56 Haddon Ave
- 34 additional sample deeds with ground truth for 4 properties (8 Kings Hwy W, 17 Kings Hwy W, 32/38 Birchall Dr, 26 Chews Landing Rd)
- Total sample deeds: 87 (up from 63) with ground truth JSON + LlamaParse markdown conversions
- Run registry for prompt A/B testing (`run_registry.py`) (PR #14)
- `RunManifest`, `PromptVersion`, `RunResults` Pydantic models for run tracking
- `get_prompt_versions()` — resolves git SHA + content hash per prompt file
- `write_run_manifest()` / `load_run_manifests()` — per-run JSON I/O in `runs/` directory
- `metesparser compare-runs` CLI command — grouped table comparing extraction results across prompt versions
- `--pdf` filter and `--runs-dir` options for compare-runs command
- Run registry backfill script (`scripts/backfill_run_registry.py`) to populate registry from existing ground truth (PR #15)
- Ground truth review packet generator (`review_packet.py`) for professional surveyor audit (PR #16)
- `generate_review_html()` — self-contained HTML with metadata, call table, closure summary, text comparison, and SVG traverse plot
- `generate_all_packets()` — batch generation across a sample_deeds directory
- `scripts/generate_review_packet.py` and `scripts/audit_gt_vs_md.py` utility scripts
- LlamaParse markdown conversions for all sample deeds (GPT-5, max quality settings)
- Unix composable modules design document (`docs/plans/`)

### Changed
- Monolith modules in `src/metesparser/` preserved for backward compatibility alongside new packages
- Updated README, ARCHITECTURE, and CLAUDE.md for composable package architecture (PRs #25, #26, #27, #28)

### Fixed
- Resolve remaining 3 audit failures — 63/63 pass (PR #24)
- Correct ground truth for missing Schedule C and garbled OCR deeds (PR #22)
- Audit script improvements and abbreviated cardinal matching (PR #21)
- Reparsed 4 problem deeds with GPT-5, fixed audit extraction bugs (PR #17)
- Closure semantics for cardinal-only and empty traverses
- Code review findings from composable modules PR (PR #23)

## [0.4.0] - 2026-02-16

### Added

#### Phase 1: Foundation (PR #1)
- 8 new distance units: varas, arpents, toises, furlongs, meters, miles, engineer chains/links
- 6 new monument types: pk_nail, hub_and_tack, monitoring_well, capped_pin, capped_rod, txdot_monument
- `precision_ratio` field on `ClosureResult`; `non_tangent`/`radial_bearing` on `DeedCall`
- Precise US survey foot conversion factor (3937/1200)

#### Phase 2: Enhanced Parsing (PR #2)
- POC vs POB distinction (`extract_poc_and_pob()`)
- Packed DMS parsing (`parse_packed_dms()` — e.g., 46.1631 → 46°16'31")
- Chord bearing extraction from curve descriptions
- Non-tangent curve detection (keywords: "non-tangent", "radial line bears")
- Basis of bearing, surveyor certification, and prior conveyance extraction
- Unit-inference heuristics (advisory: TX → varas, LA → arpents)
- CSV schema expanded from 16 → 18 fields

#### Phase 3: Enhanced Verification (PR #3)
- Area statement extraction ("CONTAINING X sq ft", "X acres more or less")
- Abbreviation expansion (IPF, IPS, IRF, IRS, CIP, R/W, N/F, PK)
- Monument status classification (found/set from deed text)
- Bearing reversal detection (adjacent courses ~180° apart, 5° threshold)
- Distance reasonableness checks (<0.5 ft, >10x median, >90% perimeter)
- CSV schema expanded to 19 fields (`monument_status`)

#### Phase 4: Geometric Completeness (PR #4)
- Missing curve element calculation (any 2 of 5 → all 5: R, Δ, L, C, T)
- Compound/reverse curve detection (PCC/PRC keywords → `curve_type` field)
- Tie-in call separation (POC-to-POB calls filtered from closure)
- Indefinite call flagging (cardinal-only + physical references)
- Meander/water boundary detection (warning-only, not excluded from closure)
- CSV schema expanded to 21 fields (`is_meander`, `is_tie_in`)

#### Phase 5a: Production Completeness (PR #5)
- Natural monument classification (tree, rock, natural_feature)
- Extended curve properties: tangent (T), external distance (E), middle ordinate (M)
- Degree of curvature parsing (D° → R = 5729.578/D°)
- Clause taxonomy: reservation, subject_to, together_with extraction
- 32-point compass system (mariner's notation → azimuth conversion)
- Subdivision lot/block extraction and TPOB/RPOB recognition
- Witness tree extraction
- Spiral curve detection
- State Plane Coordinate System (SPCS) metadata extraction
- File-based LLM response caching (`CachedLLMClient`, enabled by default)

#### Phase 5b: Quality Scoring (PR #6)
- Call quality scoring (`score_call_quality()` — high/medium/low)
- Confidence scoring (`calculate_confidence_score()` — 0.0–1.0 weighted composite)
- Enhanced closure summary with confidence, precision ratio (1:N), per-call quality

#### Phase 6: Audit Sidecar — Transparency by Design (PR #13)
- Audit data models: `AuditContext`, `RunMetadata`, `ExtractionRecord`, `CallAudit`, `Transformation`, `Decision`, `CheckResult`, `VerificationAudit`
- `PDFProcessor.process_deed_pdf(audit=True)` returns `(LegalDescription, AuditContext)` tuple
- LLM extraction confidence scoring with 7 weighted heuristic signals (POB, bearings, closure language, distances, text length, PLSS, garbled chars)
- Source excerpt capture: verbatim call text preserved per course in `CallAudit.source_excerpt`
- Transformation recording: step-by-step extraction log (bearing, azimuth, distance, monument)
- Per-field parse confidence: 0.95 (exact regex), 0.90 (specific monument), 0.60 (generic), 0.40 (cardinal-only)
- Verification audit recording: `CheckResult` per verification check + closure summary
- `.audit.json` sidecar written alongside `_verified.csv` (via `CSVBuilder.export_verified_csv(audit_context=)`)
- `.audit.html` report: self-contained HTML with embedded CSS, collapsible sections, confidence color coding (green/yellow/red), XSS prevention
- `AuditReporter` module for HTML report generation (no external dependencies)

#### Infrastructure
- Gemini LLM provider support with auto-fallback (`GeminiClient`)
- Ground truth JSON files for 24/31 Pennbrook deed validation
- Comprehensive metes and bounds reference document (BLM Manual, Prosser)
- Bug tracking system (`docs/bugs.md`) — all 48 bugs resolved

### Changed
- Version bumped to 0.4.0 (pyproject.toml + __init__.py now in sync)
- Default OpenAI model upgraded from `gpt-4.1` to `gpt-5.2`
- Default Gemini model upgraded to `gemini-3-flash-preview`
- OpenAI calls use `temperature=0` for deterministic extraction
- Removed black formatter — ruff handles all formatting and linting
- Swapped pytest-watch for pytest-watcher (actively maintained)
- Coverage reporting separated from default `make test`
- `make doctor` checks both OpenAI and Gemini providers (active = required, inactive = optional)
- CLI uses `structlog.contextvars` for log context propagation with `run_id` correlation
- Pydantic v2 best practices: `model_copy()`, explicit `default=None`, bool coercion validators (PRs #8, #9, #11)
- Makefile streamlined — removed all black references, improved provider checks
- CLAUDE.md scored 100/100 on quality audit (feature table, approximate stats, debug snippets)

### Fixed
- 48 bugs resolved (#20–#48) across Phases 1–5 with TDD regression tests
- 5 extraction errors found by ground truth comparison (PR #12)
- Reference doc audit fixes (PR #7)
- CLI logging: `_emit_closure_summary` now logs to structlog in all modes, prints only in console mode
- Arc distance curve parsing — match "arc distance", not just "arc length" (Bug #42)
- Curve math edge cases: 180° delta returns infinity, arc/chord validation guards
- CSV guardrails and bearing test stability
- structlog mode transitions and JSON CLI output hardening
- mypy strict mode: explicit `default=None` in Pydantic `Field()` declarations
- Call extractor distance regex repair
- `check_parallelism` input parameter fix

## [0.3.1] - 2025-10-14

### Added
- JSON ground truth artifacts alongside source PDFs for PDF extraction comparison and reproducibility
- Ground truth folder documentation to describe folder-based extraction validation artifacts
- Prompt/ground-truth-oriented workflow updates for PDF validation around extraction and normalization

### Fixed
- Prompt-driven normalization behavior to better preserve numbered-call formatting and line breaks
- Call-splitting so numbered call notation is prioritized over generic `THENCE` splitting, resolving exception-style split regressions
- Numbering-related extraction ordering issues in curve/exception parsing edge cases (Bug #19)

## [0.3.0] - 2025-10-14

### Added
- GPT-4.1 support for all OpenAI API operations
- `extract_text_from_pdf.yaml` prompt file for PDF text extraction
- Comprehensive prompt optimization using GPT-4.1 best practices
- XML-style delimiters in all prompts for better structure
- Self-reflection prompting techniques ("Think carefully", "Think step-by-step")
- Concrete examples in normalization prompts
- `prompts/README.md` documenting all 4 prompts, pipeline, and usage

### Changed
- **BREAKING**: Migrated all OpenAI API calls to Responses API with GPT-4.1 (previously used Chat Completions for text processing)
- All API calls now exclusively use GPT-4.1 with Responses API (PDF extraction, legal description extraction, normalization, AI call extraction)
- System and user prompts are now combined for Responses API compatibility
- Optimized `extract_text_from_pdf.yaml` with structured sections and precision requirements
- Optimized `extract_legal_description.yaml` with identification markers and extraction rules
- Optimized `normalize_text.yaml` with before/after examples and preservation warnings
- Optimized `extract_calls.yaml` with call anatomy breakdown and JSON schema examples
- Enhanced all prompts with explicit constraints and critical warnings
- Moved inline PDF extraction prompt to YAML file for consistency

### Fixed
- **Bug #18**: GPT-4.1 Responses API compatibility - migrated all API calls from Chat Completions to Responses API
- **Bug #17**: DMS seconds notation now properly supported (e.g., "87 degrees 7 minutes 30 seconds")
  - Fixed normalization pattern that created escaped quotes (`\'`) instead of literal quotes
  - Removed redundant spacing normalization pattern that broke bearing extraction
  - Added lambda pattern to handle seconds in bearing text (`text_parser.py:168`)
- Call #2 extraction for 24 Pennbrook CANJ-115553 now correctly extracts "S 87°08' W" (267.12°)
- Text parser now correctly processes bearings with seconds notation

## [0.2.0] - 2025-10-14

### Added
- Monument type classification system with 11 monument types
- PLSS (Public Land Survey System) metadata extraction
- Exception/inclusion clause handling (EXCEPT, LESS AND EXCEPT, ALSO, INCLUDING)
- Area calculation with exception tract subtraction
- Comprehensive test suite with fixtures and parametrization (147→170 tests)
- Session-scoped pytest fixtures for PDF processing to cache expensive API calls
- Extraction output directory with human-readable reports for all sample deeds
- `extraction_output/README.md` summarizing extraction results
- `test_31_pennbrook_text.py` debug script for testing extraction
- Raw text extraction files for 24 Pennbrook

### Changed
- Reorganized test suite with test infrastructure
- Enhanced test coverage from 147 to 170 tests
- Improved closure checker to handle exception tracts separately
- Updated CSV schema to 16 fields (added `monument_type`, `is_exception`)

### Fixed
- Low priority bugs #11, #14, #16 - improved validation and code quality
- Bug #8: Corrected interior angle check algorithm
- Zero-distance validation in call extractor
- Double normalization bug in `CallExtractor.extract_calls()`
- Call splitting to handle THENCE, numbered, and semicolon-separated formats

## [0.1.0] - 2025-10-12

### Added
- Initial project structure following Python best practices
- Core modules: `bearing_converter.py`, `call_extractor.py`, `closure_checker.py`, `csv_builder.py`
- Pydantic models for `DeedCall`, `LegalDescription`, `ClosureResult`
- PDF processing with OpenAI API integration
- Text normalization with DMS symbol handling
- 6 verification guardrails for closure checking
- CLI interface with `metesparser` command
- Sample deed PDFs for testing (18 Pennbrook, 24 Pennbrook, 31 Pennbrook chain of title)
- Comprehensive documentation in `CLAUDE.md`
- Initial prompt files: `extract_legal_description.yaml`, `normalize_text.yaml`, `extract_calls.yaml`
- Test suite with pytest

## [0.0.1] - 2024-10-05

### Added
- Project initialization
- Repository structure
- Basic configuration files

## Migration Guides

### Migrating from 0.6.0 to 0.7.0

**CSV Header**:
Verified CSV now has 22 columns, with `curve_type` last. Legacy 21-column CSVs still import. Update code that reads or validates the verified CSV header to expect 22 columns.

**Multi-Description Deeds**:
Deeds with more than one description and any inferred description role no longer produce verified exports. Add explicit PARCEL/TRACT headings to each description, or review one parcel at a time. Text review refuses deeds with more than one parcel description. See [description roles and verified export](docs/ARCHITECTURE.md#description-roles-and-verified-export).

**Saved Reviews**:
The review engine is 2.0.0. `inspect-artifacts` reports reviews saved by the 1.0.0 engine as stale (`algorithm_version_mismatch`); re-run them.

### Migrating from 0.3.1 to 0.4.0

**CSV Schema**:
CSV output now has 21 fields instead of 16. New fields added across Phases 1–4:
- `is_meander`, `is_tie_in`, `monument_status`, `non_tangent`, `radial_bearing`

**Verification Checks**:
Now 8 checks (up from 6). Added: bearing reversal detection, distance reasonableness.

**Audit Sidecar**:
`PDFProcessor.process_deed_pdf(audit=True)` returns `(LegalDescription, AuditContext)` tuple.
`.audit.json` and `.audit.html` files are written alongside `_verified.csv` when `audit_context` is provided to `CSVBuilder.export_verified_csv()`.

**Quality Scoring**:
New fields on `ClosureResult`: `confidence_score` (0.0–1.0) and per-call `quality` (high/medium/low).

**LLM Provider**:
Gemini is now supported as an alternative provider. Set `METESPARSER_LLM_PROVIDER=gemini` and `GEMINI_API_KEY` in `.env`.

**LLM Caching**:
File-based LLM response caching is enabled by default via `CachedLLMClient`.

**Tooling**:
Black has been removed. Ruff handles all formatting and linting. Update any CI scripts that reference `black`.

### Migrating from 0.2.0 to 0.3.0

**OpenAI API Model Changes**:
All API calls now use GPT-4.1 with Responses API instead of GPT-4o/GPT-4o-mini with Chat Completions. No code changes required unless you have custom API calls.

**Prompt Format Changes**:
If you have customized prompts, update them to use XML-style delimiters for better results:
```yaml
system_prompt: |
  <task>
  Your task description here
  </task>

  <critical_rules>
  - Rule 1
  - Rule 2
  </critical_rules>
```

**DMS Seconds Support**:
Bearings with seconds notation (e.g., "87°7'30\"") are now fully supported. Existing extractions may show improved accuracy.

### Migrating from 0.1.0 to 0.2.0

**CSV Schema**:
CSV output now has 16 fields instead of 14. Added:
- `monument_type`: Classified monument type (iron_rod, stone, concrete, etc.)
- `is_exception`: Boolean flag for exception tract calls

**Code Changes**:
Update any code that reads CSV files to handle the new fields.

**Testing**:
Session-scoped fixtures may affect test timing. Use `pytest --cache-clear` if you encounter caching issues.

## Version history notes

Versions 0.0.1, 0.1.0, 0.3.0, 0.3.1 and 0.4.0 were never tagged, so they have no comparison links. The 0.1.0 and 0.2.0 dates follow the repository's first commits (2025-10-12 and 2025-10-14); the v0.2.0 tag was created later, on 2026-02-15. The 0.0.1 date predates the repository and cannot be checked against it.

[Unreleased]: https://github.com/domfahey/metesParser/compare/v0.8.1...HEAD
[0.8.1]: https://github.com/domfahey/metesParser/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/domfahey/metesParser/compare/v0.7.1...v0.8.0
[0.7.1]: https://github.com/domfahey/metesParser/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/domfahey/metesParser/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/domfahey/metesParser/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/domfahey/metesParser/releases/tag/v0.5.0
[0.2.0]: https://github.com/domfahey/metesParser/releases/tag/v0.2.0
