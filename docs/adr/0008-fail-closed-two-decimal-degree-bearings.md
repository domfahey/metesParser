# 0008. Fail closed on two-decimal degree bearings

- Status: Accepted; extended to four or more decimals by [0009](0009-fail-closed-four-decimal-degree-bearings.md)
- Date: 2026-12-14
- Source: PR #92; bug #43 for the packed convention

## Context

Bug #43 made `N 46.1631° E` read as packed DD.MMSS (46°16'31"), not decimal degrees ([bugs.md](../bugs.md#43-packed-dms-bearings-are-never-parsed-from-call-text)). A degree-sign value with a decimal point can therefore be read two ways.

One or three decimals were already left unresolved with the note `incomplete bearing - ambiguous decimal degrees`; beside a meander or tangent note, that note was dropped. Two decimals were read as packed DD.MM, which failed in two ways:

- `N 45.50° E` silently became 45°50' (about 45.83°) when the deed may mean 45.5°. That is a wrong bearing with no warning.
- `N 45.75° E` raised `Invalid packed DMS: minutes=75`. A strict parse stopped the whole description; a non-strict parse skipped the course.

## Decision

A two-decimal packed value other than `.00` is ambiguous and is read neither way. The call gets no azimuth and keeps the ambiguity note, including beside a meander or tangent note. `.00` still parses because both readings agree. A value of 60 or more cannot be packed minutes, but that does not prove decimal degrees (it may be a misprint or an OCR error), so it is not read either. The precision rule is defined in the [feature reference](../DEVELOPER_REFERENCE.md#feature-reference) and follows "Never Fabricate Data" in [AGENTS.md](../../AGENTS.md).

## Consequences

- A two-decimal value can no longer enter a traverse as an unflagged wrong bearing, and one of 60 or more no longer stops a strict parse.
- Loss: a deed that really writes two-decimal DD.MM (`N 45.30° E` for 45°30') used to parse and now needs a reviewer to restate the bearing, for example as a revision in the explicit packed DMS quadrant format ([revisions](../../plugins/metesparser/references/revisions.md)).
- Structured CSV/JSON rows whose quadrant is written this way now block verification, even with a matching azimuth. Restate the quadrant as DMS (`N 45°30' E`). Quadrants written by the parser were always DMS and are unaffected.
- Scope: in call text only the `N 45.50° E` form was ever read as packed, and only it changes. The structured check also covers North/South words, no spaces and `º`. Forms with `deg` words or no degree sign were never read as packed.
- Unchanged: four or more decimals keep the packed reading. `45.5000°` still reads as 45°50', and invalid minutes or seconds there (`45.7500°`) still stop a strict parse. Reading these as decimal degrees would reverse bug #43 and needs its own ADR.
- `ENGINE_VERSION` is not changed here. Saved 3.0.0 reviews containing these forms do not inspect as stale until the next engine bump.
- No deed in the 87-deed corpus uses these forms: `scripts/eval_model_vs_gt.py --self-check` stays at 87/87 deeds and 648/648 courses.
- Alternatives rejected:
  - Assume decimal degrees: a guess, and wrong for genuine DD.MM deeds.
  - Keep assuming packed DD.MM: silently wrong for decimal-degree deeds.
  - Fail closed only for `.01` to `.59` and keep the error for `.60` to `.99`: stopping the whole description is harsher than leaving one call unresolved.
  - A per-deed or per-request bearing-format setting: no input contract carries one and no corpus deed needs it. Adding one would need its own ADR.
