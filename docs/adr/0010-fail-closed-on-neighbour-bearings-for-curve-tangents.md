# 0010. Fail closed when a curve's tangent would come from a tie or adjoining line

- Status: Accepted
- Date: 2026-12-19
- Source: PR #97; extends [ADR 0009](0009-fail-closed-four-decimal-degree-bearings.md)

## Context

The parser removes tie and adjoiner bearing pairs from a call only when the call also states a complete boundary course: a bearing with a length. A curve never does, so in "along a curve ..., to a point on the line of lands bearing N 45°40' E" the adjoining line's bearing became the curve's course azimuth. Verification then compared the chord with a direction the deed never gave the curve. If the two happened to agree, the curve verified on a borrowed bearing; if not, a correct curve was blocked for the wrong reason.

Three attempts to drop such bearings and place the curve by its chord were each found by review to fail open. Wording patterns for "tangent to ...", ties and labels missed phrasings such as "tangent to the line of lands of Smith, which line bears ...", "..., to which line the curve is tangent" and an unlabelled first tangent followed by "radius of 100 feet from the radius point". Each miss dropped a bearing that the deed did give the curve, so a curve that blocked on main verified by its chord alone.

## Decision

Course reading is as on main. If a curve's direction would come from a bearing the parser classifies as a tie or adjoining line, and no unread stated tangent (ADR 0009) applies, the curve gets no azimuth and the note `tie or adjoiner bearing not used as tangent: ...`, quoting that bearing. Verification blocks until an azimuth is supplied, as for the unread tangents of ADR 0009, and the note survives a CSV round trip. It names the bearing as the neighbour's, not as the curve's tangent, so a reviewer is not invited to supply it back.

The test is whether the direction matches the bearing of any tie or adjoiner pair in the call, or is no longer read once those pairs are removed from the course text (`mp_parse.curve_tangents._resolve_curve_tangent`). Matching by value catches a neighbour bearing repeated in a tie the parser does not recognise ("..., on the line of lands bearing N 45° E, said point lying 20 feet N 45° E of a monument"). It reuses the existing pair roles and adds no wording patterns, so a phrasing it misses behaves as on main, and one it catches blocks. It cannot let a curve verify that blocked on main: it only removes an azimuth and adds a blocking note. A direction that is not a complete bearing (ambiguous decimals, a compass word) is handled as on main.

Letting a bearing left over after the ties are removed stand in for the neighbour's was tried and rejected: a compass word, a "due North of a stone" phrase or a monument tie the parser does not recognise ("said point lying 20 feet N 45° E of a monument") then became the curve's tangent, and such curves verified where main blocked.

## Consequences

- A tie or adjoining line's bearing is never stored as a curve's azimuth. A curve's own tangent, stated before the curve wording or labelled ("tangent bearing ...", "the tangent of which bears ..."), is still read and checked against the chord.
- Loss: a curve genuinely tangent to an adjoining line whose bearing is stated only as that line's ("tangent to the line of lands bearing N 45° E") now blocks until a reviewer supplies the azimuth. So does a curve whose own tangent is stated without a length after a neighbour's bearing ("..., on the line of lands bearing N 10° E, the tangent of which bears N 45° E"), and a curve whose own stated tangent has exactly the bearing of a tie or adjoining line in the same call, because the parser cannot tell which of the two it read.
- Straight courses are unchanged. "THENCE 100 feet to a point due North of a stone" is still read as due North, and on a curve "to a point due North of a stone" can still be read as the tangent; the parser does not classify that phrase as a tie. Revisit with its own decision.
- No sample deed changes: courses, notes and verification results are the same for all 87, which contain four curves.
- `ENGINE_VERSION` stays 3.0.1, which is not released yet.
- Alternatives rejected:
  - Drop tie and adjoiner bearings and place the curve by its chord: each wording the patterns missed failed open (see Context).
  - Keep main's behaviour: a borrowed bearing is stored as the curve's azimuth, and can verify when it happens to match.
