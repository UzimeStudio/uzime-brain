---
title: Shelf - Returns and fees
type: compiled
repo: shelf
source_paths: [shelf/cli.py, shelf/returns.py, shelf/loans.py, shelf/fees.py, shelf/catalog.py, shelf/models.py]
source_commit: null
verified_on: null
---

# Shelf - Returns and fees

`returns.accept_return(member_id, isbn, day)` runs these steps in order:

1. `loans.close_loan` finds the member's active loan of that book and records the return day. If there is none it raises `LendingError`.
2. `fees.late_fee_cents(due_day, day)` computes the fee.
3. `catalog.release` marks the book available again.
4. The result is a dictionary with `isbn` and `fee_cents`.

No fee is charged on or before the due day. After it the fee is the number of days late times the daily rate, capped. At the recorded baseline the rate is 25 cents per day and the cap is 500 cents; both come from `settings.py`, which is outside this note's declared sources.

## Evidence and limits

Only the six listed files were inspected. The checkout flow is described in [Checkout flow](Shelf%20-%20Checkout%20flow.md).
