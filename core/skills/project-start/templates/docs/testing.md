# Testing

<!-- Filled by Project Start, step 9. -->

## The verification command

`VERIFY_COMMAND` answers "is this good?" for people, agents and CI alike. It runs every step below
and fails on the first red one. A faster variant for the inner loop may exist; only the full command
counts as proof.

| Step | Command | Fast? |
|---|---|---|

<!-- Greenfield: the steps are planned here and become real in the first spec (the walking
skeleton). Until then the command does not exist; do not claim it passed. -->

## Layers

<!-- Which layer proves what. Use the cheapest test that fails for the right reason: unit, then
integration or component, and end-to-end only for a journey no lower layer can prove. If there
are end-to-end tests, name the journeys they cover and their time budget here. -->

## What must be tested

<!-- At least every business rule (BR-n), every invariant (INV-n) and every forbidden dependency
(FD-n) that a tool can check. -->

## Determinism

<!-- How tests get a fixed clock, locale, time zone and random seed, and a fresh data state for
every run. -->

## Evidence

- Proof for an acceptance criterion is a pointer: the test name and the command that runs it.
- Saved logs, screenshots and coverage dumps are not committed; a run can be repeated instead.
- Nothing is copied or cloned into the working tree to prove something.
- A run of the verification command leaves no process or server running and no data that the next run would see.
