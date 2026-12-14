"""No sample deed that verified on main stops verifying.

``tests/fixtures/sample_verification_baseline_main.json`` records, for every sample
deed text (markdown, ground-truth legal description and normalized text), whether
non-strict package extraction plus ``verify_closure`` fully verified it on main.
Losing one is a regression unless allowlisted below with a justification against
ground truth (a deed whose verification on main was itself wrong).
"""

from __future__ import annotations

import json
from functools import cache

import pytest
from mp_parse.calls import extract_calls
from mp_verify.closure import verify_closure

from tests.fixtures.parser_corpus import ROOT, keyed_sample_texts

pytestmark = pytest.mark.slow

BASELINE = ROOT / "tests" / "fixtures" / "sample_verification_baseline_main.json"

_UNHEADED = "8 Kings Highway W - Deed Image (7535 - 929).md"

# key -> one-line justification against ground truth. Keep empty unless main's
# verification of that deed was itself wrong.
ALLOWED_LOSSES: dict[str, str] = {
    # Round 56 fail-closed role policy (user decision): two BEGINNING descriptions with
    # no TRACT/PARCEL heading, so both MAIN roles are inferred from position and the
    # deed is blocked for role review even though each description closes.
    _UNHEADED: "two unheaded descriptions with inferred roles",
}


def is_fully_verified(text: str) -> bool:
    """Non-strict package extraction with a skip list, then closure verification."""
    skips: list = []
    calls, tracts = extract_calls(text, strict=False, skipped_courses=skips)
    if not calls:
        return False
    if tracts:
        results = verify_closure(calls, tracts=tracts, skipped_courses=skips)
        assert len(results) == len(tracts)
        return all(result.is_fully_verified() for result in results)
    return verify_closure(calls, skipped_courses=skips).is_fully_verified()


@cache
def _results() -> tuple[dict[str, bool], dict[str, bool]]:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))["verified"]
    current = {key: is_fully_verified(text) for key, text in keyed_sample_texts()}
    return baseline, current


def test_baseline_covers_every_sample_text():
    baseline, current = _results()
    assert set(baseline) == set(current)


def test_only_documented_losses_since_main(capsys: pytest.CaptureFixture[str]):
    baseline, current = _results()
    lost = {key for key, verified in baseline.items() if verified and not current.get(key)}
    # Additional gains are welcome. Report them for independent review.
    gained = sorted(key for key, verified in current.items() if verified and not baseline[key])
    with capsys.disabled():
        print(f"\nverify now but not on main ({len(gained)}): {gained}")
    assert lost == set(ALLOWED_LOSSES)


def test_unheaded_deed_closes_but_is_blocked_only_by_role_review():
    text = (ROOT / "sample_deeds" / _UNHEADED).read_text(encoding="utf-8")
    calls, tracts = extract_calls(text, strict=True)
    assert [(t.role_basis, len(t.calls)) for t in tracts] == [("inferred", 4)] * 2
    results = verify_closure(calls, tracts=tracts)
    for result, _tract in zip(results, tracts, strict=True):
        assert result.misclosure_available and result.misclosure_ft < 0.01
        assert [(c.name, c.status) for c in result.checks if c.status in {"failed", "blocked"}] == [
            ("description_roles_inferred", "blocked")
        ]
        assert not result.is_fully_verified()


# Courses from the numbered deed descriptions. Opposite courses alone can close
# even if a parser rotates every bearing or uses street widths as distances.
_REDMAN = [
    ("S 44°49'50\" E", 140),
    ("S 45°00' W", 100),
    ("N 44°49'50\" W", 140),
    ("N 45°00' E", 100),
]


@pytest.mark.parametrize(
    ("key", "courses"),
    [
        ("20 E Redman Ave - Deed Image (8214 - 294).md", _REDMAN),
        ("20 E Redman Ave - Deed Image (12427 - 01665).md", _REDMAN),
        ("20 E Redman Ave - Deed Image (5172 - 581).md", _REDMAN),
        (
            "17 Kings Highway W - Deed Image (10394 - 9).md",
            [
                ("N 32°06'30\" W", 135),
                ("N 57°53'30\" E", 80.72),
                ("S 33°09' E", 135.02),
                ("S 57°53'30\" W", 83.17),
            ],
        ),
        (
            "26 Chews Landing Rd - Deed Image (5056 - 813).md",
            [
                ("S 64°22'25\" W", 299.89),
                ("S 25°37'35\" E", 120.68),
                ("S 68°39'05\" E", 171.43),
                ("N 21°20'55\" E", 279.48),
                ("N 46°46'25\" W", 59.30),
            ],
        ),
    ],
)
def test_description_bounds_recover_ordered_boundary_and_verify(key, courses):
    text = (ROOT / "sample_deeds" / key).read_text(encoding="utf-8")
    calls, tracts = extract_calls(text, strict=True)
    assert tracts == []
    assert [(c.bearing_quadrant, c.distance_ft) for c in calls] == courses
    assert verify_closure(calls).is_fully_verified()
    _baseline, current = _results()
    assert current[key]
