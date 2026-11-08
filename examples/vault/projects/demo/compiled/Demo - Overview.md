---
title: Demo - Overview
type: compiled
repo: demo
source_paths: [README.md, app.py]
source_commit: null
verified_on: null
---

# Demo - Overview

This fictional fixture describes the greeting flow in `app.py`: trim the name, reject blank input, and return `Hello, <name>!`. `README.md` documents the command.

## Evidence and limits

The checked-in fixture has a null baseline. The runnable demo copies the fictional sources into an independent Git repository, checks the Ada/blank cases and only then records that repository's commit and the UTC fixture-check date in the generated copy. This scripted fixture verification is not a real project import or model-behavior evaluation.

## Related notes

- [Demo project](../demo.md)
