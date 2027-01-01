# 0013. Read a length stated only in words when it is exactly one number

- Status: Accepted
- Date: 2026-12-31
- Source: extends [0012](0012-read-figures-of-a-worded-length-only-when-the-words-agree.md)

## Context

"One hundred feet" was not read. A course that also named a length in figures ("one hundred feet, along a wall 30 feet") was given that one, and a parcel could verify on it.

## Decision

`mp_parse.worded_lengths` reads the words when they state exactly one number, and normalizes them to figures and the unit. `along`, `to` and the notes keep the deed's wording. Otherwise the wording is left as it is and its course stops for review.

The words are not read when:

- they can state two numbers ("twenty one hundredths feet" is 0.21 or 20 hundredths) or none ("one ten feet");
- a misspelled, unreadable or numeric part of the number comes before them ("one hunderd fifty feet", "100 and fifty hundredths feet"), or a part of a unit follows ("... and twenty-five hundredths of a foot");
- they follow the name of a numbered thing ("Route Twenty five hundred feet").

A further part in words after figures is read the same way: "twenty (20) feet eight inches" is 20 feet 8 inches. 0012 stopped it.

A singular unit before a noun is a width or a name, not a length: "a fifty foot road", "Three Mile Creek".

## Consequences

- There are no figures to check the words against. A scanning error that turns one number word into another gives a wrong length, as it does for figures; closure is then the check.
- A length in words takes part in every rule as figures do: a second length in the course makes it ambiguous, and a width or a tie is not the course length.
- Not covered: "one half of a mile", and a whole number and fraction in figures joined by "and" ("100 and 50/100 feet"), which stops for review.
