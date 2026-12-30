# 0012. A curve's tangent needs positive evidence, and any unplaced bearing blocks

- Status: Accepted
- Date: 2026-12-29
- Source: PR #106, for fail-opens and over-blocks found after PR #95 and PR #97; extends [ADR 0009](0009-fail-closed-four-decimal-degree-bearings.md) and [ADR 0010](0010-fail-closed-on-neighbour-bearings-for-curve-tangents.md)

## Context

A curve can be placed by its chord, so a curve whose tangent the parser does not hold verifies unless something blocks it. ADRs 0009 and 0010 block when a stated tangent is unread or borrowed from a neighbour. Five closed parcels still verified, or stored a bearing that was not the tangent, and two correct ones were blocked:

- A stated tangent with a misread mark and no degree sign (`S 10*30' W`) was treated as not stated. The same bearing written `S 95˚30' W` was already blocked.
- A bearing after "chord distance 49.48 feet," was taken as a second chord bearing and dropped with the chord clause, read or not.
- An unread bearing after the curve wording was ignored when another bearing had been read as the tangent.
- Any bearing after the curve wording became the tangent: `convex to N 45°40' E`, `radius point N 10°00' E`. Only the wordings the parser knew (chord, radial, concave, ties) were set aside.
- Over-block: `N 45.0000° E` before a curve was reported as unread, although all-zero decimals parse (ADR 0009).
- Over-block: `the tangent of which is N 45°40' E` was classified as a tie, because "which is" opens a tie.

The fail-opens share a cause. The parser removed what it recognised and treated the rest as the tangent, or as nothing.

## Decision

A bearing is a curve's tangent only on positive evidence: it is stated before the curve wording, or after it in a clause that says "tangent" and does not say "non-tangent" or "not tangent". Any other bearing in the call that the parser cannot place blocks verification with the note `tangent bearing not read: ...` and leaves the curve without an azimuth. Each rule below only removes an azimuth, except the two listed over-blocks.

- **Unlabelled bearing after the curve wording.** When the curve's direction would be read from such a bearing, it is not used. Chord, radial, tie and adjoiner bearings and concavity wording are set aside first, as before.
- **Unread angle anywhere.** An unread angle blocks whether or not another bearing was read as the tangent. Before the curve wording and under a tangent label every notation counts, now including a cardinal directly followed by a number that is not a length (`S 10*30' W`, `S 1O°30' W`), two marked numbers before an east or west cardinal (`5 10*30' W`), and any token with a degree mark (`S IO°30' W`). After the curve wording an unread angle counts when it has both cardinals, or one cardinal and a degree mark or word (`S 10°30'`, `10°30' W`).
- **Tangent label without a bearing.** A tangent label ("tangent bearing", "the tangent of which is") followed by a number beside a cardinal or degree mark, with no bearing read from it, blocks.
- **Second chord bearing.** A second chord clause whose bearing differs from the first, or is unread, blocks. One that restates the first does not.
- **All-zero decimals** (`N 45.0000° E`, `N 45.00° E`) are read as the tangent and checked against the chord, as on a straight course.
- **Own tangent label.** After curve wording, "tangent of which is", "tangent to which is" and "tangent bearing is/being" introduce the curve's tangent, not a tie.
- `S 10:30 W` joins the misread marks that are not read as due South (the `S 10*30' W` rule), on straight courses too.

## Consequences

- A curve verifies by its chord only when the call states no other bearing the parser cannot place.
- Loss: a tangent stated after the curve wording without the word "tangent" in its clause now blocks until a reviewer supplies the azimuth: "along a curve to the right, N 45°40' E, with a radius of ...", "..., course N 45°40' E", "..., tangent to the last course, which bears N 45°40' E" (the comma ends the clause). On main these were read and checked against the chord.
- Loss: a call that also gives the next curve's chord ("to a point on a curve, the chord of which bears S 10° E") blocks as a second chord bearing.
- Loss: "to a point due North of a stone" after a curve is no longer the tangent (left open by ADR 0010). It blocks.
- Loss: "the tangent being N 45° E" stays classified as a tie and blocks, as since ADR 0010, because "to the point of tangent being N 45° E 20 feet from a stone" is a tie.
- `THENCE S 10:30 W 100 feet` now stops a strict parse as a malformed course instead of becoming due South.
- Known limits, unchanged from main:
  - A bearing read before the curve wording is the tangent even when another readable bearing follows the curve wording unlabelled ("N 45°40' E along a curve ..., convex to N 10° E"). The second is ignored, as a chord wording the parser does not recognise ("the chord of said curve bears ...") must not block a correct curve.
  - A clause that says "tangent" still passes its bearing as the tangent ("tangent to a line bearing N 45°40' E"), and is checked against the chord on a tangent curve.
  - A bare cardinal and number with no mark after the curve wording ("convex to S 10") and "concave to N 45°40' E" are not treated as stated bearings.
  - A non-tangent curve's stated tangent is not checked against its chord.
- No sample deed changes: calls, notes and verification results are identical for all 89 files in `sample_deeds/`.
- `ENGINE_VERSION` stays 3.0.1, which is not released yet.
- Alternatives rejected:
  - Add "convex" and "radius point" to the wordings that are set aside: the next unlisted wording fails open the same way.
  - Block every call with a second readable bearing after the curve wording: blocks correct curves whose chord wording the parser does not recognise.
  - Read "the tangent being ..." as the tangent: reopens ties worded "point of tangent being ...".
