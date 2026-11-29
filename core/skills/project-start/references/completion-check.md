# Completion check

Use before the write gate of [Project Start](../SKILL.md), and when an important answer changes later.
Show only the gaps and the points that need a decision; skip what does not apply, with a short reason.

- Are the problem, the users, the first release, what is out of scope and how success shows clear?
- Is every business rule one testable statement, numbered without gaps, and is every invariant stated?
- Are sensitive areas either listed with their reason, or explicitly "none"?
- Does every stack choice have a reason, a version and a decision record where it matters? Is there an imposed technology or an unnecessary layer?
- Does every module have one responsibility and an owner for its data? Are the forbidden dependencies checkable?
- Is there one verification command, with its steps and a fast subset? Is each business rule and invariant something a test can prove?
- Do security rules cover identity, authorization, input, dependencies and the data from the sensitive areas?
- If users see text, are the product's languages and locales decided? If there is a user interface, are its screen states, screen sizes, accessibility target and the timing of the visual identity written?
- Are environments, secrets per environment, deploy and migration with their way back, logging and monitoring, backup and restore, data retention and deletion, load targets and outside services' limits and cost covered as far as the first release needs?
- Are the commit rule and the small-change policy written?
- Does every need of the build and tests have a check command?
- Are recommendation, assumption and decided fact kept apart in every file?
- Is the first work clear enough to name in the report, and do all phases have a goal, scope, deliverable, dependencies, observable completion criteria, exclusions and a unique backlog entry?
- Does the implementation plan explain the approach, first-phase work packages and their planned checks, risks, open questions and when to replan? Do backlog references agree, without claiming future work is already specified or proven?
