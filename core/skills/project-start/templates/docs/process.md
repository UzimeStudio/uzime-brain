# Process

How work moves from an idea to a merge in this project. The rules live here once; the commands only
point to them. Mode and languages are set in [AGENTS.md](../AGENTS.md). If a command is not installed,
follow its stage by hand from this file.

## Modes

| | lite | strict |
|---|---|---|
| For | One person, low risk | Teams, critical systems |
| Start new behavior with | `/build-feature` (sizes the change and runs the stages, stopping at each gate) | `/build-feature` with each role in its own session, plus isolated `/brain-review` |
| Clarifying questions before the spec | Folded into the spec draft, except in a sensitive area | Asked and answered first |
| Human gates | Spec approval (a quick yes or no), plan approval, triage, ship | The same four, each with full records |
| Review | Independent: a separate session or the read-only reviewer | Independent, and every role in its own session |

## Roles

| Role | Does | Never |
|---|---|---|
| Analyst | Intent, clarifying questions, spec, change triage | Chooses technology in requirements, plans, fills a gap with a guess |
| Developer | Plan, build, tests, fix rounds | Builds without an approved plan, weakens a test, leaves the plan's file list silently, says done without a green run |
| Reviewer | Reads everything, runs the verification command, reports findings | Writes or changes any file, fixes, invents findings |
| QA | Maps every criterion to its proof, writes failing reproduction tests | Writes production code, softens a criterion, ships |
| Person | Approves the spec and the plan, triages findings, decides to ship | Is skipped at any of these four, in any mode |

A role that changes inside one session says so first ("Switching to Reviewer").

## Delivery planning

[roadmap.md](roadmap.md) owns phases and exit criteria; [implementation-plan.md](implementation-plan.md)
owns the approach and first-phase work packages; [the backlog](../specs/backlog.md) owns task status.
These documents do not approve implementation. At ANALYZE link the work package to its spec and mark
it active; at SHIP mark it done with the shipped spec link. Check phase exit criteria before closing
a phase. Before starting the next phase, propose its work packages and update the plan and backlog
after approval. Revisit affected phases when scope, dependencies or experimental results change.

## The feature loop

Every stage checks its entry condition from files, never from chat, does its work, waits at its gate
and finishes by writing a handoff line `Next: <stage> — <who>`. It never starts the next stage by itself.
ANALYZE creates the work's branch (docs/git.md) as soon as the spec has a number; every stage commits
the files it wrote, by name, on that branch when its gate closes, so the next session finds them.

| Stage | Command | Entry check | Gate | Writes |
|---|---|---|---|---|
| ANALYZE | `/build-feature "<request>"` (ANALYZE) | No open spec for the same work; otherwise resume it | Spec approval | Spec with `Status: Approved` |
| PLAN | `/build-feature <number>` (PLAN) | Spec is `Approved` (or `In progress` when revising) | Plan approval | Plan with `Status: Approved` and `Approved by / on: <name>, <date>` |
| BUILD | `/build-feature <number>` (BUILD) | The plan's approval line names a person and a date | none; a deviation from the plan stops the build | Spec `In progress`, commits, `Build evidence` in the plan |
| REVIEW | `/brain-review` | Commits exist for an `In progress` spec | none; findings go to triage | A findings report; changes nothing |
| TRIAGE | the person | A findings report exists | Each finding: real (or fix), noise (or ignore), defer or investigate | `Triage` table in the plan |
| FIX | `/build-feature <number>` (FIX) | Triage marked at least one finding real (or fix) | none | One commit per finding, tagged `[plan <number>/fix-<round>]`; Build evidence |
| VERIFY | `/brain-review`, never in the session that built or fixed the change | The last required review round is triaged and no real finding is open | none | Proof report; `/build-feature` copies it into the Proven by column of the plan's Criterion ↔ proof map after triage |
| SHIP | the person | Every criterion proven or moved out | Ship decision: the person ticks the proven criteria | Spec moved to `specs/done/` with `Status: Shipped` |

`/build-feature "<request>"` classifies the change (Trivial, Small, or Large / SA-n) and chains these stages in lite mode, stopping at the human gates. In strict mode each role runs in its own session and stops after its stage gate. If no mode is set, it runs adaptively or points to Project Start.

## Gates

- One decision per message. Several open items: ask them in turn, or bundle them as one decision to accept all the listed recommendations, each spelled out.
- If it is unclear which decision an answer belongs to, ask again rather than guess.
- Gates leave a trace in files, not in chat: the Status field of the spec, the approval line of the plan, the triage table.
- Every question comes with a recommendation and its reason.

## Fields

These names and values stay in English in every language, because agents and checks read them.

| File | Field | Values and who sets them |
|---|---|---|
| Spec | `Status:` | `Draft` (Analyst) → `Approved` (person, at spec approval) → `In progress` (Developer, before the first change) → `Shipped` (person, at ship) |
| Spec | `Mode:` | `lite` or `strict`, copied from `AGENTS.md` when the spec is written |
| Spec | `Sensitive area:` | `none` or the `SA-n` names from [domain.md](domain.md) the work touches |
| Spec | `Self-check:` | `pending` → `done`, set by the Analyst after the hostile-reader pass, before spec approval |
| Mini-spec | `Source:`, `Supersedes:` | The request it comes from (required); the shipped `NNNN/AC-x` it replaces (optional) |
| Plan | `Status:` | `Awaiting approval` → `Approved` (person) → `Superseded` (when a new plan replaces it). A revised plan goes back to `Awaiting approval`; a change during the build is an amendment instead |
| Plan | `Approved by / on:` | `—` until the person approves, then `<name>, <YYYY-MM-DD>`; reset to `—` whenever the plan is revised |
| Plan, Triage table | `Severity`, `Verdict`, `Fixed in` | Severity from the review (Critical, High, Medium, Low, Info); verdict from the person (`real` / `fix`, `noise` / `ignore`, `defer`, `investigate`, where `fix` is an alias for `real` and `ignore` for `noise`); the fixing commit for a `real` or `fix` finding |
| Decision record | `Status:` | `Proposed` → `Accepted`, later `Superseded by NNNN` |

## Review, triage and fix rounds

- Review is independent: in Claude Code, Codex and Cursor the read-only `brain-reviewer` agent, which has no editing tools; elsewhere a new session that reads the spec, the plan and the diff, not the builder's conversation.
- The review report goes into the plan's Triage table under a new `Review round <n>` heading, one row per finding with its severity. The person's verdict is written in the same row before any fix; a session that finds a round without verdicts asks for them first.
- Findings are ordered by severity and quoted as they are; "clean" is a valid verdict.
- The person triages: real or fix (fixed in a fix round), noise or ignore (rejected with a written reason), defer (recorded in `specs/backlog.md`), investigate (QA reproduces it first, then the person records a final verdict before ship).
- After a fix round that dealt with a finding rated Medium or above, review again; a round with only Low or Info findings, or that changes documentation only, goes on to VERIFY.
- After three fix rounds, stop changing code and decide with the person whether the code, the plan or the spec is wrong.
- In lite mode, outside sensitive areas, the independent review may also verify on a clean verdict: it adds the criterion ↔ proof table to its report instead of writing it. After the person confirms the verdict at triage, the session running `/build-feature` copies the table into the plan; copying is not verifying. It never saves a gate.
- Verification is independent too: the session that built or fixed the change never verifies it. In a sensitive area VERIFY runs in its own session, because breaking a criterion on purpose needs a writable temporary copy.

## Ship

- Every acceptance criterion is ticked with its proof, or moved out: the line stays struck through with where it went (`specs/backlog.md` or a new spec), who decided, when and why. A criterion in a sensitive area is never moved out.
- In the same pull request the spec gets `Status: Shipped` and moves to `specs/done/`. It is not edited after that.

## Change requests

`/build-feature "<request>"` sorts a change request in this order:

1. Does it describe behavior that differs from what was agreed? It is a defect: `/fix-bug`.
2. Does an acceptance criterion change or appear? It is a change: a mini-spec (`specs/TEMPLATE-mini.md`) through the same stages.
3. Does it touch code shared by other features? It is a change.
4. Otherwise it is a small change, handled by the policy in [git.md](git.md).

## Defects

`/fix-bug "<report>"`: no fix before a test that fails for the reported reason. Then the smallest fix,
the test turning green, an independent review, and the test staying for good. A defect needs no spec
or plan: the report and its reproduction test are its record. Its review runs with
`/brain-review` against the report, the test and the diff; its findings and the
person's verdicts go into the pull request description, and the merge is its ship. A fix that changes
agreed behavior is a change request instead.

## Sensitive areas

Work that touches an area listed in [domain.md](domain.md) states it in the spec (`Sensitive area:`).
There, in every mode: clarifying questions are asked before the spec, every fix round is reviewed
again unless it changes documentation only, each criterion is proven once by breaking it on purpose
in a temporary copy outside the working tree (noted in the plan's map), and no criterion is moved out
at ship.

## Evidence

Proof is a pointer to a test and the command that runs it, never a saved output. Only the full
verification command counts. For a criterion about a screen, the agent captures screenshots of the
states the spec lists, outside the repository, and shows them at the ship gate.

## When things go wrong

| Situation | What to do |
|---|---|
| Build or runtime error | Find the cause, propose one fix, apply it after approval. Never hide the error. |
| A test is red | Rule out the environment first, then decide whether the code, the test or the spec is wrong. A test changes only with approval. |
| A test is flaky | Find the source of nondeterminism and remove it. No retries, sleeps or skips. |
| A fix broke something else | Revert to the last green state first, then fix more narrowly with a test for the regression. |
| The build drifts from the plan | List each deviation; each becomes an approved amendment or is reverted. |
| The spec changes during work | Update the spec, write a delta plan, get it approved, then continue. |
| Something is ambiguous, or docs and code disagree | Stop. Show both sides, the options with their costs and a recommendation. Write the decision where it belongs before any code. |
| The machine cannot run a step | Show the output, the options and a recommendation; the person decides; record it. |
| The session lost track | Write a savepoint handoff note in `.brain-local/savepoints/` (or the project's vault `savepoints/` folder, never inside `specs/plans/`) with what is done (with proof), in progress, next and open. A new session verifies live state and continues from it. |
| Something must be undone | Revert; never rewrite shared history. |

## Numbering

Specs and plans share one sequence across `specs/active/`, `specs/done/` and `specs/plans/`: a new
number is the highest one plus one. There is never a second spec for the same work.
