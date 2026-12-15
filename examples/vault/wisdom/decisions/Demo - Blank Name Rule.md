---
title: "Demo - Blank Name Rule"
type: wisdom
validity: current
tags:
  - cli
  - input-validation
aliases: []
review_at: 2027-06-01
supersedes: null
---

# Demo - Blank Name Rule

## Context

Fictional CLI tools in the sample studio accept user-supplied display names on the command line, where accidental whitespace-only arguments (`"   "`) can slip past naive truthiness checks before trimming.

## Decision

Trim leading and trailing whitespace first and reject blank names immediately with exit status `2` and a short message on standard error (`name must not be blank`), rather than printing an empty greeting or falling back to a guessed placeholder.

## Alternatives considered

- Falling back to `"world"` on blank input hides caller bugs in scripts that expected to pass an explicit name.
- Exiting with status `0` and no output makes empty-argument failures silent in shell pipelines.

## Consequences

Callers must pass a non-blank string; surrounding whitespace such as `" Ada "` normalizes cleanly to `"Ada"`. Revisit on or before `review_at` if a future fictional CLI introduces an explicit anonymous flag.

## Related notes

- [Demo project](../../projects/demo/demo.md)
- [Demo - Overview](../../projects/demo/compiled/Demo%20-%20Overview.md)
