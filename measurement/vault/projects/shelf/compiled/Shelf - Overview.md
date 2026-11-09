---
title: Shelf - Overview
type: compiled
repo: shelf
source_paths: [README.md, shelf]
source_commit: null
verified_on: null
---

# Shelf - Overview

Shelf is a small in-memory lending service. The `shelf/` package has seven modules:

- `models.py`: `Book`, `Member`, `Loan` and the `LendingError` exception.
- `catalog.py`: the books and their availability.
- `members.py`: the members and the active-member check.
- `loans.py`: checkout and closing a loan.
- `fees.py`: the late fee calculation.
- `returns.py`: accepting a returned book.
- `cli.py`: a scripted scenario that runs one checkout, one late return and one refused checkout.

Nothing is stored between runs. `python -m shelf.cli` from the repository root runs the scenario.

## Evidence and limits

The lending rules (loan length, loan limit, fee rate and cap) are read from `settings.py` in the repository root. That file is not part of this note's declared sources, so a change to a rule does not make this note's source check fail.

## Related notes

- [Checkout flow](Shelf%20-%20Checkout%20flow.md)
- [Returns and fees](Shelf%20-%20Returns%20and%20fees.md)
