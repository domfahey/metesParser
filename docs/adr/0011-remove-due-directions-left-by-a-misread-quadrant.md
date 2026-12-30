# 0011. Remove a due direction left by a misread quadrant

- Status: Accepted
- Date: 2026-12-30
- Source: replaces the approach of the unmerged PRs #105, #106 and #107

## Context

"thence N 100 feet" is normalized to "due North 100 feet". The same step turned a quadrant bearing it could not read into a due direction: "N 45o E 100 feet" became "due North 45o E 100 feet", was read as due North, and a parcel built on it could verify.

Three pull requests tried to fix this, and bearings borrowed from other lines, by changing how a course is read. Each caused new wrong results. A fourth approach left reading alone and judged from the wording whether a bearing was the course's own. Two rounds of independent review each found more ordinary wording that it blocked ("due North for 100 feet", "leaving said right-of-way on a bearing of N 45° E") and more wrong bearings that it kept. The list of phrases did not converge.

## Decision

Reading is unchanged. After a course is read as a due direction, one check (`mp_parse.misread_quadrant`) looks beside that direction for what a misread quadrant leaves behind:

- a number closed by a direction across the course: "45o E", "45 and 30 minutes E", "45' E";
- a direction across the course, directly or after "by": "due North East", "due North by East";
- degrees, points or a second leg: "due North (45 degrees East)", "due North along the wall, East 100 feet", "10 degrees east of due North".

A direction that is part of a name or a place does not count: "West Street", "East line of Lot 5", "E. Smith", "20 feet West from the road". Nor does a curve's angle, or a compass variation.

When a leftover is found, the azimuth is removed and the note `bearing not accounted for: ...` quotes the phrase as it was read. A boundary course without its bearing blocks verification until a reviewer supplies the azimuth, and the note survives a CSV round trip. A tie course does not block, as before: it is not part of the parcel.

The check does not judge whose bearing a direction is.

Safeguards:

- The check can only remove an azimuth. It never adds or changes one, and never touches a length, an endpoint, a curve element or the list of courses. If any part of the check fails, the course stays in the list without its bearing.
- Tie courses inferred from closure are inferred from the bearings as read. Otherwise a removed bearing would turn boundary courses into ties and let the rest verify.
- Double entry disagrees when either entry lost its bearing to the check, unless both were read with the same doubtful phrase.
- The check reads at most 120 characters after each due direction, token by token.

## Consequences

- No sample deed changes: courses, notes and verification are identical to main for all 89.
- A misread quadrant is blocked, not corrected.
- Not covered, and read as on main. These still verify when they are wrong:
  - another line's bearing: "crossing a road running due North 100 feet", "100 feet to a point due North of a stone", "parallel with N 45° E 100 feet";
  - a qualified or superseded direction: "nearly due North", "formerly due North", "due North (now N 10° E)";
  - a curve's tangent stated for its end, or for another line, and used as its starting tangent;
  - a few misread quadrants, such as "N 45 (forty-five) feet E 100" and "N 88 feet 30 W 100'";
  - courses main drops, and lengths it misreads.
- Known losses, which now need review: a direction across the course soon after a length in foot marks, because a foot mark may be a minute mark ("N 100' to a stone; bounded East by Smith"), and "due North 100 feet East" with nothing after "East". The list is not complete.
- Alternatives rejected: changing the reading; judging from the wording whether a bearing is the course's own.
