# 0009. Fail closed on four-or-more-decimal degree bearings

- Status: Accepted
- Date: 2026-12-15
- Source: follow-up to [ADR 0008](0008-fail-closed-two-decimal-degree-bearings.md); bug #43 for the packed convention

## Context

After ADR 0008, a degree-sign value with four or more decimals was the only nonzero decimal still read as packed DD.MMSS: `N 46.1631° E` became 46°16'31" ([bug #43](../bugs.md#43-packed-dms-bearings-are-never-parsed-from-call-text)). A deed that means 46.1631° was misread.

- No sample deed supports the packed reading. None of the 87 deeds or their ground truths has a bearing in this form.
- The convention came from an audit ticket, not a deed. The reference guide in this repository shows `46.1631` as a data-entry value in a table, not as deed text ([reference](../METES_AND_BOUNDS_REFERENCE.md)).
- 36% of four-decimal values (minutes and seconds both under 60) read as valid packed DMS, so a decimal-degree bearing became a wrong azimuth with no warning, by a median of 0.20° and up to 0.40°. The other 64% raised `Invalid packed DMS` and stopped a strict parse.

## Decision

A degree-sign value with four or more decimals is ambiguous and is read neither way, as ADR 0008 decided for two. The call gets no azimuth and keeps the note `incomplete bearing - ambiguous decimal degrees`. Values whose decimals are all zero (`N 45.0000° E`) still parse, because both readings agree.

A curve can be placed by its chord without a tangent azimuth, so leaving the tangent unresolved is not enough there: the stated tangent would go unchecked and a contradictory deed could reach verified export. A curve therefore blocks verification, until an azimuth is supplied, when the parser finds a stated angle it could not read:

- any angle before the curve wording, whatever its notation (`S 95°30'00" W`, `S 10°30'`, `azimuth 190°30'`), except the curve's own delta or degree of curve and parcel, lot or section labels;
- an angle labelled as the tangent, anywhere in the call;
- another quadrant-shaped bearing after the curve wording, unless it describes a tie or an adjoining line.

In the first two cases a bearing read elsewhere in the call is not used as the tangent, because it belongs to something else. An angle turned from another line counts only when no bearing is read before the curve. A curve with none of these still verifies by its chord.

This depends on recognizing that an angle is stated. A direction with no degree mark or word, no "azimuth" and no quadrant shape is still missed.

The precision rule is defined in the [feature reference](../DEVELOPER_REFERENCE.md#feature-reference) and follows "Never Fabricate Data" in [AGENTS.md](../../AGENTS.md).

## Consequences

- No nonzero degree-sign decimal is converted to an azimuth, and the `N 46.1631° E` form no longer stops a strict parse. A non-strict parse keeps the call, unresolved, instead of skipping it.
- Loss: a deed that really prints packed DD.MMSS now needs a reviewer to restate the bearing (`N 46°16'31" E`), for example as a revision in the explicit packed DMS quadrant format ([revisions](../../plugins/metesparser/references/revisions.md)). This withdraws bug #43's reading of deed text.
- Structured CSV/JSON rows whose quadrant is written this way now block verification, even with a matching azimuth. Quadrants written by the parser were always DMS and are unaffected.
- The verified-export gate is tighter for curves. This also closes the gap for one- to three-decimal, out-of-range and otherwise unread tangents, which verified by the chord alone. The unread wording is kept in the note `tangent bearing not read: ...`, so it also blocks after a CSV round trip.
- Double entry and OCR escalation compare the deed's wording when both readings are ambiguous, since neither has an azimuth to compare.
- No sample deed changes: courses, notes and verification results are the same for all 87, but they contain only four curves.
- Unchanged: `parse_packed_dms()` and the revision formats that name packed DMS explicitly, where the reader has stated the convention.
- `extract_direction(strict=...)` is kept for callers but no longer has an effect.
- `ENGINE_VERSION` stays 3.0.1. That version is not released yet and already marks 3.0.0 reviews stale.
- Revisit if a real deed or import format uses packed values; a declared per-deed convention would need its own ADR.
- Alternatives rejected:
  - Keep the packed reading: silently wrong for decimal-degree deeds, and no deed supports it.
  - Read as decimal degrees: a guess, and wrong for genuine packed DMS.
  - Read as decimal only when the packed reading is invalid: a misprint or OCR error also produces invalid minutes or seconds.
  - Fail closed only when the source shows other decimal-degree bearings: a deed without that signal would still be misread.
