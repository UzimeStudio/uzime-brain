# Interview steps

Helper for [Project Start](../SKILL.md). One step per message, in this order. Each step names what it
asks, how to recommend, what may be filled in without asking, and where the answer is written. The
templates the answers go into are in [templates](../templates/AGENTS.md).

## 0. Inspect (no question unless something is found)

- Look at the working folder before asking anything. Only template files or nothing: start from the answers. Application code present: detect the stack, the build and test tools and the conventions the code already follows, and present them for confirmation in the steps that need them instead of asking from scratch.
- An existing project keeps its build flags and habits. Changes to them are proposed, never imposed.
- If `AGENTS.md`, `docs/` or `specs/` already exist, note them and report them right after step 1, in the chat language; nothing existing is overwritten later (see the skill's write gate).

## 1. Language

- **Asks:** the language of this conversation and the language of the project documents, as one decision. Offer the useful combinations, for example "chat=tr · docs=tr", "chat=en · docs=en", "chat=tr · docs=en".
- **Recommend:** chat in the language the developer started with; documents in the same language, unless the team is international or a customer, vendor or regulation needs English.
- **Fill in:** the language of the first message; a reply language the developer configured elsewhere, if it is already known.
- **Writes to:** the `Language:` line in `AGENTS.md` and the Language section of `docs/conventions.md`. From here on, the interview continues in the chat language.

## 2. Product and goal

- **Asks:** what is built, for whom, why, the first release, and the languages its users see.
- **Recommend:** the narrowest reading that delivers a usable first release, with its reason. Offer one or two meaningfully different alternatives (for example one organization versus many), each with what it adds in cost.
- **Languages:** if users see text, the languages and locales of the first release, covering the interface, validation messages, notifications and e-mail, and date, time, money and number formats. Recommend deciding them now, because a language added later touches every message; one language is a valid answer.
- **Fill in:** what the request, the folder name or an existing README already says, including the project name; mark it as read, not as decided.
- **Writes to:** `docs/product.md` (including Languages), and the project name and one-paragraph summary in `AGENTS.md`.

## 3. Domain terms and business rules

- **Asks:** acceptance of one complete draft: the terms (a table with meanings), the business rules numbered BR-1, BR-2, … and the invariants INV-1, … .
- **Recommend:** the draft itself, built from step 2, with the simplest consistent model and a sentence on what it leaves out. Alternatives change one named thing ("half days allowed", "balance reserved at request time") and say which rules change.
- **Rules for the draft:** each business rule is one testable statement in business language, with no technology. Show the whole draft in the message; do not summarize it.
- **Writes to:** `docs/domain.md` (Terms, Business rules, Invariants).

## 4. Sensitive areas

- **Asks:** which parts of the domain are expensive to get wrong: money, access, personal data, legal standing. "None" is a valid answer.
- **Recommend:** the areas the rules and invariants from step 3 point to, and the cost of the choice: work in a sensitive area gets clarifying questions before the spec, a review of every fix round, and every criterion proven by a deliberate break (docs/process.md). Too many sensitive areas make every change slow; say so.
- **Writes to:** the Sensitive areas section of `docs/domain.md`, one `SA-n` line each, or exactly `- none`.

## 5. Stack

- **Asks:** language, framework, data store and user interface technology.
- **Recommend:** from the needs of steps 2–4 and from what this machine already has. Check installed toolchains with read-only version commands first (for example `python3 --version`, `node --version`, `dotnet --version`, `java -version`, `go version`, `docker --version`) and say what you found. Name the trade-off of each option, including cost to install and to run tests.
- **Fill in:** for existing code, what step 0 detected; ask only for confirmation.
- **Writes to:** the Stack and versions table of `docs/architecture.md`, and a decision record with the next free number in `docs/decisions/` plus its row in `docs/decisions/README.md`.

## 6. Versions and environment

- **Asks:** exact versions, the package manager and how dependencies are pinned, and what the build and tests need from a machine.
- **Recommend:** current stable or long-term-support versions, checked at decision time against the official source (say where you checked, or that you could not). For each need, a command that exits 0 when it is present.
- **Watch for:** a tool the tests need but the machine lacks (an old container runtime, a missing database). Raise it now, not at the first build.
- **Writes to:** the versions column and the "What this machine needs" section of `docs/architecture.md`.

## 7. Architecture and boundaries

- **Asks:** the architectural style, the modules with their single responsibility and the data each owns, how modules communicate, and the dependencies that are forbidden.
- **Recommend:** the simplest style that keeps the invariants safe, usually one deployable with clear modules for a first release. Forbidden dependencies are written so a test or a linter can check them (`FD-1 — …`). Name the tool that will check them, if one exists for the stack. Rules for adding outside libraries are decided at step 11.
- **Writes to:** `docs/architecture.md` and, for a significant choice, a decision record with the next free number plus its row in `docs/decisions/README.md`.

## 8. Conventions

- **Asks:** the language of identifiers and of user-facing messages; naming; the one error-handling pattern; data rules (money, time, identifiers, enumerations); the formatter, linter and type checker. If there is a user interface: how every screen shows loading, empty, error and success, which screen sizes it supports, the accessibility target, and when the visual identity (brand, logo, palette, fonts) is decided.
- **Recommend:** what the stack's community uses, enforced by tools rather than by review. For the interface, a named accessibility standard and level, and the visual identity deferred unless it is already known, with shared design tokens until then so a later brand changes values, not components. Commits are decided at step 13, not here.
- **Writes to:** `docs/conventions.md` (Language, Naming, Error handling, Data rules, Enforced by tooling, User interface, or exactly "none — no user interface").

## 9. Testing

- **Asks:** which layer proves what, what must be tested, how tests stay deterministic, and the one verification command with its steps.
- **Recommend:** the cheapest layer that can fail for the right reason: unit, then integration or component; end-to-end only for a journey no lower layer can prove, and then name the journeys and a time budget. Do not ask "which end-to-end tool?" first; that question makes end-to-end sound required. Mark the quick steps that may run in a fast inner loop.
- **Greenfield:** the steps are planned, not run; the walking skeleton turns them into real ones.
- **Writes to:** `docs/testing.md` and the verification command line in `AGENTS.md`.

## 10. Known traps

- **Asks:** whether to record traps this stack is known for, which someone building it should hear about before the first line.
- **Recommend:** at most three well-known traps that apply to the decisions made, each with what to do instead and a source (documentation or widely documented behavior), or an empty section. Do not invent traps to fill the list. Empty is a valid start; later traps come from reviewed findings.
- **Writes to:** the Known traps section of `docs/conventions.md`.

## 11. Security

- **Asks:** how users prove who they are, where authorization is enforced, input validation and output encoding, the dependency policy, and which data is personal or sensitive.
- **Recommend:** deny by default; authorization enforced on the server; validated input at every boundary; new dependencies approved by a person after a license, maintenance and vulnerability check. Tie it to the sensitive areas of step 4.
- **Writes to:** `docs/security.md`. The secrets rules in the template are always kept.

## 12. Operations

- **Asks:** where the software runs (development, test, production), how secrets reach each environment, how a release and a data migration are deployed and undone, what is logged and watched, how data is backed up, restored, kept and deleted, the expected load with its performance targets, and the limits and cost of outside services.
- **Recommend:** the least that keeps the first release recoverable: as few environments as it needs, a way back for every deploy and migration, a restore tried once before real data arrives, and load targets taken from the numbers of step 2, not guessed. Check outside services' limits and prices at decision time and say where. "Runs only on the developer's machine" is a valid answer; name what it leaves out.
- **Fill in:** what steps 5–7 already decided; ask only for confirmation.
- **Writes to:** the Operations section of `docs/architecture.md`.

## 13. Git and small changes

- **Asks:** the commit message rule (its format and language) and the policy for small changes (a typo, a label).
- **Recommend:** for small changes, a pull request with one reviewer and no spec: a cheap safety net. The other options are a direct commit on a `trivial/` branch (fastest, no second pair of eyes) and a mini-spec for everything (strictest). Keep the branch names of the template unless the team has its own. A commit rule the developer already keeps for every project (for example one configured for their agent) is proposed as it stands, not asked again.
- **Writes to:** `docs/git.md` (the commit rule and the small-change policy).

## 14. Working mode

- **Asks:** lite or strict.
- **Recommend:** lite for one person and low risk; strict for a team, a critical system or an audit requirement. Say what each changes, using docs/process.md (Modes): in lite, `/build-feature` chains the stages and stops at the human gates; in strict, each role runs in its own session with `/build-feature` and isolated `/brain-review`.
- **Writes to:** the `Mode:` line in `AGENTS.md`.
