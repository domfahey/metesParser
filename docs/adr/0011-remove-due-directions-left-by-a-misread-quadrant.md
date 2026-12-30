# 0011. Remove a due direction left by a misread quadrant

- Status: Accepted
- Date: 2026-12-30
- Source: replaces the approach of the unmerged PRs #105, #106 and #107

## Context

"thence N 100 feet" is normalized to "due North 100 feet". The same step turned a quadrant bearing it could not read into a due direction: "N 45o E 100 feet" became "due North 45o E 100 feet", was read as due North, and a parcel built on it could verify.

Three pull requests tried to fix this, and bearings borrowed from other lines, by changing how a course is read. Each caused new wrong results. Two later versions left reading alone and searched the course's wording for signs of another bearing. Independent reviews of both found more ordinary wording that they blocked (streets, section lines, neighbours, witness trees) and more misread quadrants that they kept. Searching the whole course did not converge.

## Decision

Reading is unchanged. After a course is read as a due direction, one check (`mp_parse.misread_quadrant`) reads the words directly after that direction, because that is where a misread quadrant leaves its degrees:

- a number there must be a length: it has a unit or a foot mark (a fraction such as "1/2 mile" is a number), or the course ends or goes on to its endpoint after it. "45o E", "35oE", "35 20' 15\"" and "45 1/2 East" are not lengths;
- without a written unit, a number of 90 or less must also be the length that was read: "N 45' F. 100 feet" is 100 feet long, so the 45 is not its length;
- a length must not be closed by a direction across the course: "45' E", "88 feet 30 W";
- a second direction or a worded angle there is not a due direction: "due North East", "due North by East", "due North forty-five degrees".

It also reads the words directly before the first due direction, for "10 degrees east of due North". A direction that is part of a name or a place does not count: "East line of Lot 5", "100' to W. Smith's land".

When a leftover is found, the azimuth is removed and the note `bearing not accounted for: ...` quotes the wording as it was read. A boundary course without its bearing blocks verification until a reviewer supplies the azimuth or the quadrant bearing, and the note survives a CSV round trip. A tie course does not block a single entry, as before: it is not part of the parcel.

The check does not read the rest of the course, and does not judge whose bearing a direction is.

Safeguards:

- The check can only remove an azimuth. It never adds or changes one, and never touches a length, an endpoint, a curve element or the list of courses. If it fails, the course stays in the list without its bearing.
- Tie courses inferred from closure are inferred from the bearings as read. Otherwise a removed bearing would turn boundary courses into ties and let the rest verify.
- Double entry disagrees whenever either entry lost its bearing to the check, even when both say the same: the same doubtful wording may hide two different bearings.
- The check reads at most 120 characters on either side of a due direction.

## Consequences

- No sample deed changes: courses, notes and verification are identical to main for all 89.
- A misread quadrant is blocked, not corrected.
- A tie course with a removed bearing cannot pass double entry until a reviewer supplies the bearing.
- Not covered, and read as on main. These still verify when they are wrong:
  - an angle or a second direction that does not directly follow: "due North on a bearing of 45° E", "due North (45 degrees East)", "due North along the wall, East 100 feet";
  - another line's bearing: "crossing a road running due North 100 feet", "100 feet to a point due North of a stone", "parallel with N 45° E 100 feet";
  - a qualified or superseded direction: "nearly due North", "formerly due North", "due North (now N 10° E)";
  - a curve's tangent stated for its end, or for another line, and used as its starting tangent;
  - courses main drops, and lengths it misreads.
- Known losses, which now need review: "due North 100 feet East" with nothing after "East", "due North 100 feet and West 5 feet of the wall", "North 5 chains West 3 links from an oak", an abutter or street named directly after the direction ("due North, Easterly by land of Smith, 66 feet", "due North, W. 14th Street, 66 feet"), and two numbers of which only the second has a unit ("due North 60, 100 feet"). The list is not complete.
- Deed wording that itself contains "bearing not accounted for: " after a semicolon is split into a separate note, like the other registered notes. It can block a course or a double entry; it cannot verify one.
- Alternatives rejected: changing the reading; judging from the whole course's wording whether a bearing is its own.
