---
title: Shelf - Checkout flow
type: compiled
repo: shelf
source_paths: [shelf/cli.py, shelf/loans.py, shelf/members.py, shelf/catalog.py, shelf/models.py]
source_commit: null
verified_on: null
---

# Shelf - Checkout flow

`loans.checkout(member_id, isbn, day)` runs these steps in order:

1. `members.require_active` refuses an unknown or inactive member.
2. `catalog.require_available` refuses an unknown book or one already on loan.
3. The member's active loans are counted; a member who already holds the maximum number is refused.
4. `catalog.take` marks the book unavailable.
5. A `Loan` is created with `due_day = day + LOAN_DAYS` and appended to `loans.LOANS`.

Every refusal raises `LendingError` from `models.py`. `cli.scenario` calls this flow and prints the refusal text.

At the recorded baseline the loan length is 14 days and the limit is 2 active loans. Both values come from `settings.py`, which is outside this note's declared sources.

## Evidence and limits

Only the five listed files were inspected. The returns flow is described in [Returns and fees](Shelf%20-%20Returns%20and%20fees.md).
