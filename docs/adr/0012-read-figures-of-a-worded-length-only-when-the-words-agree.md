# 0012. Read the figures of a worded length only when the words agree

- Status: Accepted
- Date: 2026-12-31
- Source: recorded deeds stating "one hundred (100) feet"

## Context

Many recorded deeds state each length twice: "two hundred eight and fifty hundredths (208.50) feet". The unit follows the bracket, so no length was read and the course was skipped. If the course named another length ("one hundred (150) feet along a wall 30 feet"), that one was read in its place.

The words and the figures can differ. In one scanned deed "NINETY FEET" is followed by "(30')". Which of the two controls is a legal question.

## Decision

`mp_parse.worded_lengths` compares the two. When the words state the same number as the figures (within 0.005) and every unit given is the same, the length is normalized to the figures and the unit; `along`, `to` and the notes keep the deed's wording. Otherwise the wording is left as it is and its course stops for review, whatever other lengths it names.

The words must be one complete number. They are not accepted when a misspelled or unreadable part comes before them ("one hunderd fifty (50) feet"), or when a further part follows only in words ("twenty (20) feet eight inches").

## Consequences

- The engine never chooses between words and figures that differ.
- A course stated this way is then treated exactly like one stated in figures, in every rule.
- A mismatched width or offset in a course also stops it.
- Two numbers in a row are not separated: "along Lot One one hundred (100) feet" stops for review.
- Not covered: a length stated only in words is not read, and a course that also names a length in figures ("one hundred feet, along a wall 30 feet") still reads that one.
