# 0014. Place a lone curve with no stated bearing by closure when both ends fit

- Status: Accepted
- Date: 2027-01-01
- Source: PR #118

## Context

Lot deeds often give a curve's radius, arc length and side but no bearing ("Southeastwardly following a curve to the left ..."). Verification could not position the curve, so the parcel needed review however good the rest of the description was.

When it is the only unplaced course, the gap the others leave is its chord, so the gap's direction is the chord bearing. Accepting that on the gap's length alone fails open: closure normally checks two quantities, and choosing the bearing uses up one. An error square to the chord then disappears into the calculated bearing. Of 1,959 single-digit misreadings of the straight courses in six recorded deeds, 185 that moved a corner 0.01 ft or more still matched the gap, by up to 5 ft.

On five of those six deeds the calculated curve also meets both neighbouring courses squarely (a side line on the radius) or smoothly (a tangent), within 0.01 degrees. The deeds do not state this, but it does not follow from the gap either, so it is independent evidence.

## Decision

Verification places a curve by closure only when all of these hold (`mp_verify.closing_curve`):

- it is the only boundary course that cannot be positioned, and no course was skipped;
- it is a circular curve with a radius, side and sweep under 180 degrees, and its only note is that its bearing is incomplete: no other direction, unread bearing, non-tangent wording or meander;
- the gap equals its chord within 0.01 ft, whatever closure tolerance the caller chose;
- the deed's compass word, if any, agrees with the calculated direction;
- both ends meet the adjoining courses within 0.01 degrees of square or smooth; where two curves meet, only smooth counts.

Every other check then runs as usual. The result carries the passed check `curve_placed_by_closure`, which gives the calculated bearing and says the deed does not state it. The bearing is never stored on the call or exported: the CSV row keeps its blank bearing and its note.

When the gap matches but the ends do not fit, the curve stays unplaced and a warning offers the calculated bearing to the reviewer.

## Consequences

- This loosens the verified-export gate: a course with no stated bearing can be part of a verified parcel.
- Of 64 recorded deeds in clean transcription, 36 pass instead of 31.
- Of 2,109 single-digit misreadings of any course in the five deeds that now pass, none that still verifies moves a corner more than 0.0112 ft. A misread radius can pass on a flat curve (753 for 750 ft), because it barely moves the boundary.
- The misclosure reported for such a parcel is the difference between the gap and the chord, not an independent two-way closure.
- Plots and dashboards do not use the calculated bearing, so they still show the curve as unresolved.
- Alternatives rejected:
  - Accept on the gap alone: fails open (see Context).
  - Only suggest the bearing: safe, but leaves for review parcels that have stronger evidence than the gate normally asks for at the curve.
  - Take the tangent from one neighbouring course: assumes what the deed does not say, and most of these curves are square to their neighbours, not tangent.
