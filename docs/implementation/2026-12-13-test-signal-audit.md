# Test signal audit, December 13, 2026

The audit screened 4,780 Python test functions in 438 root, package and plugin
test files at `a4a76a5`. A syntax scan flagged count checks, empty loops,
type checks, file existence checks and repeated test bodies for review.
Useful absence checks, public API contracts, performance counters and tests
with assertions in helpers or JavaScript stayed in place.

Across 50 test files, 105 functions changed under the same name. The changes
removed 90 other names and added 55. The suite now has 4,745 test
functions. Parameterized pytest case counts vary by environment and test lane.

## What the replacements check

| A result the old checks could accept | What the tests now require |
| --- | --- |
| The right number of calls in the wrong order | [Parcel boundaries](../../packages/mp-parse/tests/test_parcels.py#L207) preserve the original text. [Five sample deeds](../../tests/unit/test_sample_verification_parity.py#L122) preserve ordered bearings and distances. |
| An empty verification result or a closed deed with uncertain roles | [Two unheaded descriptions](../../tests/unit/test_sample_verification_parity.py#L72) each close below 0.01 ft and remain blocked for role review. |
| A repeated length, street width or angle mistaken for a course length | [Ground-truth checks](../../tests/unit/test_ground_truth_consistency.py#L340) require every course and each printed radius, arc and chord. [Bearings](../../tests/unit/test_ground_truth_consistency.py#L245) must occur in their own course. [Source points](../../tests/unit/test_ground_truth_consistency.py#L297) are checked even on deeds with zero courses. |
| An ignored cache option or stale Markdown | [Extract and batch](../../tests/unit/test_pdf_processor_cache.py#L95) replay a 100 ft square, bypass both cache stages with identical and changed OCR, then replay the original. [The shell test](../../tests/unit/test_scripts.py#L791) observes the cache when parsing starts. |
| A valid filename with empty or wrong contents | [CSV replay](../../packages/mp-export/tests/test_csv_writer.py#L286) verifies 5,625 sq ft and a 300 ft perimeter independently of source review. [Audit files](../../packages/mp-export/tests/test_csv_writer.py#L310) match their data and published hashes. |
| An empty map passing the ID uniqueness check | [The map](../../packages/mp-review/tests/test_webmap.py#L465) retains both placements and every course. [Delivery and map bounds](../../packages/mp-review/tests/test_delivery_context_area.py#L96) include the arc and exclude unrelated context. |
| Losing one Python-specific dependency pin | [Runtime markers](../../tests/unit/test_plugin_build.py#L69) select one external version on each side of the Python version boundaries. [Preview](../../tests/unit/test_webmap_distribution.py#L19) starts through real offline uv and denies access to private source data. |

## Fault checks

Temporary pytest fixtures changed returned values or artifacts. The shell
experiment moved cache cleanup past the provider call in a temporary script
copy. Production code and sample baselines stayed unchanged.

| Selected cases | Original passed with faults | Replacement failed with faults | Replacement passed without faults |
| --- | ---: | ---: | ---: |
| Parsing, cache, verification, export, placement and runtime | 116 of 116 | 82 of 105 | 105 of 105 |
| Late cache cleanup, both flag positions | 1 of 1 | 2 of 2 | 2 of 2 |
| Reordered courses, duplicate rows, missing map features and corrupted run records | 20 of 20 | 18 of 18 | 18 of 18 |

The groups include parameterizations and unaffected controls. These counts
measure selected test outcomes. They do not estimate a repository-wide mutation
score or a count of production defects. The temporary fixtures ran only during
the experiments.

### Ground-truth review

At `8df82ef`, the consistency suite accepted ten altered records. Seven had
invented beginning points on zero-course deeds. The other three substituted
a 66 ft street width for a 141.73 ft course, read 89°43′30″ as 45.5 ft, or
interchanged a 4,173.79 ft radius and a 182.19 ft arc. The revised checks
rejected all ten for the intended reasons. The original 87 records passed
unchanged.

After review, all 87 unchanged records passed and the checks rejected all
1,471 in-memory changes. Each trial started from an unchanged record.

| Change | Rejected |
| --- | ---: |
| Substitute another course's direction and bearing fields from the same deed | 648 |
| Substitute another distance from the same deed on a straight course | 644 |
| Swap radius and arc, setting course distance to the new arc | 4 |
| Omit the printed radius or arc, one field at a time | 8 |
| Append a 25 ft course to the description | 87 |
| Drop the last recorded course from a nonempty record | 80 |

In a separate trial, inserting a hyphen-minus or Unicode minus followed by a
space before each of 644 straight distances, four radii and four arc lengths
produced 1,304 failures at the intended course. These checks compare the
records with their transcribed descriptions. The PDFs were not rechecked.

### Review regressions

At `42e166f`, nine of twelve review probes failed. All twelve now pass. They
cover numbered courses, lot references, locating bearings, trailing courses,
missing curve dimensions, spaced negatives and a text cache left enabled
during `--no-cache`.

Each CLI test sends the same text prompt on the first run and the first
bypass. The exported squares must measure 100 ft and 200 ft per side,
respectively. A second bypass changes the OCR text and must export a 300 ft
square. Neither bypass may change the cache paths or file contents. The
tests detected separate read-only and write-only cache faults for both
commands.

## Validation

The 50 changed test modules plus `tests/unit/test_cross_package_imports.py`
passed together in 3,458 cases with `--no-cov --import-mode=importlib -n 4`.

`OFFLINE=1 make ci` passed on Python 3.12. The root suite passed 9,151
cases at 98.92% coverage. The seven packages passed 8,976 cases at 98.96%
aggregate coverage and each exceeded 95%. All 20 plugin tests and five
deterministic review corpus cases passed.

Of 51 browser and provider cases skipped by default, 50 passed separately
with `make test-dashboard-browser test-mapbox-browser` and the two Chromium
revision-view cases. The live Mapbox check was not run. Provider-backed OCR
and native Claude or Cowork acceptance also remain untested here.

Newly installed native tools stalled at startup on the test Mac. The run
used an existing environment with the same lockfile, installed versions and
native libraries. The application modules loaded from the worktree under test.
