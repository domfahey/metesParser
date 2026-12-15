"""Assert ADR 0004: among the composable packages only mp-ocr touches an LLM."""

from __future__ import annotations

import ast
import importlib.util
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[2]
PACKAGES_DIR = ROOT / "packages"
LLM_PACKAGE = "mp-ocr"


def _requirement_names(requirements: list[str]) -> set[str]:
    names: set[str] = set()
    for requirement in requirements:
        try:
            names.add(canonicalize_name(Requirement(requirement).name))
        except InvalidRequirement:  # pragma: no cover - malformed pins fail loudly elsewhere
            names.add(canonicalize_name(requirement))
    return names


def _pyproject(package: str) -> dict:
    return tomllib.loads((PACKAGES_DIR / package / "pyproject.toml").read_text(encoding="utf-8"))


def _declared(package: str) -> set[str]:
    project = _pyproject(package)["project"]
    requirements = list(project.get("dependencies", []))
    for extra in project.get("optional-dependencies", {}).values():
        requirements.extend(extra)
    return _requirement_names(requirements)


# Everything mp-ocr pulls in to reach a provider: derived from its own pyproject, plus the
# alternative SDK names the provider clients can use.
_OCR_SDKS = {"openai", "google-genai", "google-generativeai", "anthropic"}
_OCR_EXTERNAL = {
    name
    for name in _declared(LLM_PACKAGE)
    if name in _OCR_SDKS or name.startswith(("openai", "google-gen", "anthropic"))
}
FORBIDDEN_DISTRIBUTIONS = _OCR_SDKS | _OCR_EXTERNAL | {LLM_PACKAGE}
FORBIDDEN_MODULES = {"mp_ocr", "openai", "anthropic", "google.genai", "google.generativeai"}

NON_LLM_PACKAGES = sorted(
    path.name
    for path in PACKAGES_DIR.iterdir()
    if (path / "pyproject.toml").is_file() and path.name != LLM_PACKAGE
)


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def _is_forbidden_module(module: str) -> bool:
    return any(module == bad or module.startswith(f"{bad}.") for bad in FORBIDDEN_MODULES)


def test_boundary_covers_every_non_ocr_package():
    assert {
        "mp-models",
        "mp-bearing",
        "mp-parse",
        "mp-verify",
        "mp-export",
        "mp-review",
    } <= set(NON_LLM_PACKAGES)
    assert {"openai", "google-genai"} <= FORBIDDEN_DISTRIBUTIONS


@pytest.mark.parametrize("package", NON_LLM_PACKAGES)
def test_non_ocr_package_declares_no_llm_dependency(package):
    offending = _declared(package) & FORBIDDEN_DISTRIBUTIONS
    assert not offending, f"{package} must not depend on {sorted(offending)} (ADR 0004)"


@pytest.mark.parametrize("package", NON_LLM_PACKAGES)
def test_non_ocr_package_source_imports_no_llm_module(package):
    violations = []
    for path in sorted((PACKAGES_DIR / package / "src").rglob("*.py")):
        for module in sorted(_imported_modules(path)):
            if _is_forbidden_module(module):
                violations.append(f"{path.relative_to(ROOT)}: {module}")
    assert not violations, f"LLM imports outside mp-ocr (ADR 0004): {violations}"


def _load_builder():
    path = ROOT / "scripts/build_claude_plugin.py"
    spec = importlib.util.spec_from_file_location("llm_boundary_plugin_builder", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_plugin_and_chat_runtime_wheel_set_excludes_mp_ocr():
    # build_claude_skill.py reuses this builder, so one list covers plugin and chat runtimes.
    builder = _load_builder()
    assert LLM_PACKAGE not in builder.PACKAGES
    assert not {canonicalize_name(name) for name in builder.PACKAGES} & FORBIDDEN_DISTRIBUTIONS


def test_runtime_dependency_closure_pins_no_llm_distribution():
    builder = _load_builder()
    runtime = builder.runtime_project([], geo=True, web_map=True)
    pinned = _requirement_names(tomllib.loads(runtime)["project"]["dependencies"]) | set(
        tomllib.loads(runtime).get("tool", {}).get("uv", {}).get("sources", {})
    )
    assert not {canonicalize_name(name) for name in pinned} & FORBIDDEN_DISTRIBUTIONS
