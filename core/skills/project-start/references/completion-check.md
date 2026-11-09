# Completion check

Use before the report of [Project Start](../SKILL.md), and when an important answer changes later.
Show only the gaps and the points that need a decision; skip what does not apply, with a short reason.

- Are the problem, the users, the first release, what is out of scope and how success shows clear?
- Is every business rule one testable statement, numbered without gaps, and is every invariant stated?
- Are sensitive areas either listed with their reason, or explicitly "none"?
- Does every stack choice have a reason, a version and a decision record where it matters? Is there an imposed technology or an unnecessary layer?
- Does every module have one responsibility and an owner for its data? Are the forbidden dependencies checkable?
- Is there one verification command, with its steps and a fast subset? Is each business rule and invariant something a test can prove?
- Do security rules cover identity, authorization, input, dependencies and the data from the sensitive areas?
- Are the commit rule and the small-change policy written?
- Does the machine have what the build and tests need, or is the gap a decision in the report?
- Are recommendation, assumption and decided fact kept apart in every file?
- Is no placeholder (`PROJECT_NAME`, `MODE`, `VERIFY_COMMAND`, comment-only sections) left where an answer exists?
- Is the first work named, and does the last line give the command for the chosen mode?
