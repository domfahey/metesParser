# Testing guide

This guide describes the current test lanes and the commands that run them. Counts are intentionally omitted because the suite changes as packages and behaviors are added.

## Running tests

```sh
make test              # root tests/ suite, with the configured coverage report
make check             # lint + mutating format + mypy + root tests
make quality           # non-mutating ruff lint + format check across workspace, scripts, and plugins
make type              # strict mypy across src/metesparser, packages/*/src, scripts, and plugins/*/scripts
make test-fast         # fast root tests (-x -m "not slow" --no-cov -n auto)
make test-cov          # root tests (-n auto) and HTML/terminal coverage report (95% floor)
make test-packages-cov # workspace package tests (-n auto) and coverage report (95% aggregate + per-package floor)
make test-plugin       # Claude plugin test suite (plugins/metesparser/tests)
make review-corpus     # reviewed deterministic pipeline fixtures without OCR
make ci                # full local CI lane: check-tools, lockfile-check, install-frozen, quality, type, test-cov, test-packages-cov, test-plugin, review-corpus
```

`make check` runs `lint`, `format` (which can modify files), `type`, and the root test suite. `make quality` uses the non-mutating format check (`ruff check` and `ruff format --check` across `src/metesparser`, `tests`, `packages`, `scripts`, and `plugins`). `make pre-commit` runs `lint-fix`, `format`, and `test`; it does not run `mypy`. `make test-fast` runs `pytest -x -m "not slow" --no-cov -n auto` using `pytest-xdist` to skip `@pytest.mark.slow` cases and fail fast. `make ci` runs `check-tools`, `lockfile-check`, `install-frozen`, `quality`, `type`, `test-cov`, `test-packages-cov`, `test-plugin`, and `review-corpus` (without `clean`).

The root pytest configuration discovers `tests/` and measures `src/metesparser/` with an enforced **95% coverage floor** (`--cov-fail-under=95`, `precision = 2`, `core = "sysmon"`). Use `make test-packages-cov` to measure all 7 workspace packages (`mp-bearing`, `mp-export`, `mp-models`, `mp-ocr`, `mp-parse`, `mp-review`, and `mp-verify` under `packages/*/src/`) with an enforced **95% aggregate and per-package floor** (`PKG_COV_FLOOR ?= 95`, provisioned with the `dev`, `delivery`, `geo`, `web-map`, `gemini`, and `vision` extras; runs with `-n auto` and requires `node` on `PATH` for `mp-export` JS unit/parity checks, which also applies to `make ci`). Disable root coverage (`--no-cov`) for ad-hoc package-only or subset runs that do not override `addopts`.

### Root suite

Pytest defaults to the root `tests/` directory. Workspace packages and the Claude plugin have separate suites and must be named explicitly. Use importlib mode when running package/plugin suites to avoid test-package import collisions.

```sh
# Root unit, integration, regression, and CLI tests
uv run pytest tests/unit/ --no-cov
uv run pytest tests/integration/test_pdf_processing.py --no-cov
uv run pytest tests/regression/ --no-cov
uv run pytest tests/e2e/ --no-cov
```

The default root run also collects `tests/browser/`, where browser tests skip unless enabled by the explicit browser target. Package and plugin test trees are separate lanes:

### Per-package and plugin tests

```sh
# Workspace package suites (run together or select one package)
uv run pytest packages/*/tests/ --no-cov --import-mode=importlib
uv run pytest packages/mp-review/tests/test_source_handoff.py --no-cov --import-mode=importlib

# Node.js unit and Python-to-JS parity tests (require node on PATH)
uv run pytest packages/mp-export/tests/test_structured_editor_js.py \
  packages/mp-export/tests/test_plot_js.py \
  packages/mp-export/tests/test_dashboard_arc_js_parity.py --no-cov --import-mode=importlib

# Plugin runtime/packaging tests
uv run pytest plugins/metesparser/tests/ tests/unit/test_plugin_build.py \
  --no-cov --import-mode=importlib
```

The `mp-export` Node.js tests execute browser assets directly under `node` without Chromium:
- `test_structured_editor_js.py` verifies `structured_editor.js` and `revisions.js` with a lightweight DOM shim and `RevisionDraftStore`.
- `test_plot_js.py` verifies `plot_assets/plot.js` interactive plot selection/DOM behavior.
- `test_dashboard_arc_js_parity.py` verifies complete straight and circular-arc preview math parity (and fail-closed behavior on unsupported geometry) between `dashboard.js` and the canonical Python verifier.

For revision, corridor, derived-source and delivery changes, these focused suites exercise the saved-data boundaries before running the full `mp-review` suite:

```sh
uv run pytest packages/mp-review/tests/test_revision_store.py packages/mp-review/tests/test_revision_corridors.py packages/mp-review/tests/test_delivery_revision_corridors.py --no-cov --import-mode=importlib
uv run pytest packages/mp-review/tests/test_delivery_derived_sources.py packages/mp-review/tests/test_delivery_store.py --no-cov --import-mode=importlib
uv run pytest packages/mp-review/tests/test_corridor_store.py packages/mp-review/tests/test_plss_file.py --no-cov --import-mode=importlib
uv run pytest packages/mp-review/tests/test_raster_picker_file.py packages/mp-review/tests/test_raster_picker_cli.py --no-cov --import-mode=importlib
```

For skill catalog/materialization and packaged navigation changes, run `uv run pytest tests/unit/test_skill_eval_cowork_materialization.py tests/unit/test_packaged_skill_navigation.py --no-cov`. These tests validate repository assets and navigation, not model responses.

For example, this focused node ID is present in the root suite:

```sh
uv run pytest tests/unit/test_bearing_converter.py::TestQuadrantToAzimuth --no-cov
```

Run browser checks separately when their prerequisites are available:

```sh
make test-dashboard-browser
make test-mapbox-browser
```

These targets require the optional browser-test dependencies and a usable Chromium; dashboard checks also require Node. Dashboard preview and picker browser checks exercise offline page behavior, file downloads and local adapter flows; they do not establish native Claude/Cowork behavior, real deed placement, or provider acceptance. Mapbox browser checks additionally require the pinned SDK cache and Chromium WebGL2. `make test-mapbox-live` is a separate provider acceptance check requiring a public Mapbox token and network access. It is not part of `make check`.

## Standalone chat distribution

The standalone chat builder and wrapper tests live in the root suite. Run them explicitly during packaging or setup work, together with the shared launcher checks:

```sh
uv run python -m pytest tests/unit/test_chat_skill_build.py tests/unit/test_chat_runtime.py \
  tests/unit/test_plugin_build.py tests/unit/test_packaged_skill_navigation.py \
  plugins/metesparser/tests/test_launcher.py --no-cov --import-mode=importlib
uv run ruff check scripts/build_claude_skill.py plugins/metesparser-chat/scripts/run-chat.py
uv run mypy scripts/build_claude_skill.py plugins/metesparser-chat/scripts/run-chat.py
make chat-skill-build
```

Check the extracted archive outside the checkout: one root `SKILL.md`, thirteen embedded procedures, closed local navigation, matching runtime hashes and no reliance on a plugin-root variable. For runtime changes, exercise explicit setup with no `uv` on `PATH` and an empty writable cache, warm-cache offline operation, retained unknown readings, output downloads and revision save/reopen after unpacking into a new directory. Cold setup requires network access; keep it separate from ordinary mocked unit tests.

The [chat validation record](implementation/2026-10-29-claude-chat-skill.md) records the tested archive and local results. Uploading it in Claude chat, native document reading, usable downloads and interactive viewing still need their own host acceptance runs. The [packaging guide](CLAUDE_PLUGIN.md#standalone-claude-chat-skill) documents profiles and setup commands.

## PDF pipeline tests

`tests/integration/test_pdf_processing.py` exercises the pipeline with mocked provider calls. Each test writes a minimal stub PDF under pytest's temporary directory and feeds deterministic text fixtures to the mocked client. It does not read PDFs from `sample_deeds/`, call an LLM provider, or require API keys.

```sh
uv run pytest tests/integration/test_pdf_processing.py::test_process_deed_pdf_closure_metrics --no-cov
```

The parametrized cases include a 100-foot square, 18 Pennbrook (7,500 sq ft), and 24 Pennbrook (17,750 sq ft). These are software fixtures, not external deed validation.

### Offline model-evaluation self-check

Run `uv run python scripts/eval_model_vs_gt.py --self-check` to parse the
saved reference text and compare it with expected calls without invoking an
OCR provider. A deed with skipped courses or a strict parsing error is
classified as `incomplete_extraction`, even when every recovered row matches.
Cardinal-only courses retain their direction words for comparison without
assigning numeric bearings.

The model-evaluation CLI reuses a successful result only when the PDF and
ground-truth content hashes, scoring version, model and relevant OCR options
match. Change `SCORING_VERSION` when extraction or comparison changes the
meaning of an exact result. The self-check measures parser and scoring
behavior on reference text. Live OCR accuracy requires a separate run.

### Sample ground-truth checks

`tests/unit/test_ground_truth_consistency.py` checks every `sample_deeds/*.ground_truth.json` against its own `expected_legal_description`. Records store the values the deed prints, never corrected substitutes, so `printed_*` override fields are rejected. Each course's bearing, distance and labelled curve dimensions (radius, arc, chord) must appear in that course's text and in order. Widths, offsets and angles are not counted as course lengths, and an unlabelled length on a curve is read as its arc. The checks also cover quadrant and azimuth agreement, beginning and commencement points, monument classification, and a stored closure recomputed from the courses.

```sh
uv run pytest tests/unit/test_ground_truth_consistency.py --no-cov
```

The [test signal audit](implementation/2026-12-13-test-signal-audit.md) records how these checks were tested against corrupted records. The [bug audit](implementation/2026-12-13-audit-regressions.md) maps each December 2026 finding to its regression tests.

## Fixtures and markers

Root fixtures in `tests/conftest.py` include `deed_call_factory`, `sample_legal_text`, and `isolate_logging_state`. Shared legal-description text lives in `tests/fixtures/sample_deeds.py`. `tests/fixtures/parse_script.py` runs `scripts/parse_pdfs_to_md.sh` against a private home directory and a fake offline parse CLI. Other suites define their own focused fixtures alongside package/plugin tests.

Root markers are `slow`, `integration`, `e2e`, `regression`, `curve`, and `validation`. For example, `uv run pytest -m 'integration' --no-cov` runs marked root integration tests. Package-only commands should use `--no-cov`; use `--import-mode=importlib` when collecting multiple package/plugin test trees.

## Test workflow

For a behavior change, add a focused regression for the expected behavior, run it first, then run the affected suite and the broader check when appropriate. Keep fixtures deterministic and synthetic unless a test explicitly documents a real source; ordinary tests should not make provider calls. Root coverage is measured against `metesparser` (`src/metesparser/`, 95% floor in [pyproject.toml](../pyproject.toml)); workspace package coverage is measured across every package under `packages/*/src/` via `make test-packages-cov` (95% aggregate and per-package floor across all 7 packages).

## CI jobs and security audit

GitHub Actions (`.github/workflows/ci.yml`) runs five parallel jobs on pushes to `main` and pull requests:

1. `quality-and-type` — `uv lock --check`, `make quality`, `make type`
2. `root-tests` — `make test-cov` (95% root floor)
3. `package-tests` — `make test-packages-cov` (95% aggregate and per-package floor, with Node.js)
4. `plugin-and-corpus` — `make test-plugin` and `make review-corpus`
5. `security-audit` — exports locked dependencies and runs `pip-audit` for known vulnerabilities:

```sh
uv export --frozen --no-emit-workspace --no-hashes --all-extras --dev -o /tmp/req.txt
uvx pip-audit -r /tmp/req.txt --no-deps --disable-pip --ignore-vuln GHSA-rr9w-vmjp-9cg9
```

The one ignored advisory, [GHSA-rr9w-vmjp-9cg9](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9) (CVE-2026-137940), affects Pillow's `ImageMath`, which neither this project nor its Pillow-using dependencies call, and had no fixed release when it was added (2026-12-26). Remove the ignore, and raise the `pillow` minimum, once a fixed Pillow is released.

## Skill and provider acceptance

Plugin engine behavior is covered by `plugins/metesparser/tests/` and workspace package tests. Skill-evaluation cases are scenario specifications until run in fresh sessions. Native Claude/Cowork document/client acceptance, paired baseline-versus-skill evaluations, and live Mapbox rendering are separate gates; repository tests do not establish those results. The current [Cowork workflow ledger](implementation/2026-10-28-cowork-workflow-ledger.md) records local implementation complete and native acceptance not run. See the [evaluation protocol](../plugins/metesparser/evals/README.md) for recording model, client, tool availability, transcripts, and outcomes.

For plugin and standalone chat build checks, use the [distribution maintenance guide](CLAUDE_PLUGIN.md). Do not treat passing engine tests or generated evaluation scenarios as native-host acceptance.
