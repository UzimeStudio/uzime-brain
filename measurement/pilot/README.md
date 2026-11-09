# Setup trial guide

How to watch one person set up Brain for the first time, without helping, and record what happens. This is the evidence for roadmap items P5-4 (early independent-user pilot) and P6-1 ("start in three steps", tested by someone new). It runs nothing by itself: no model call is made by this guide, and the participant uses their own agent on their own machine.

The product claim being tested is narrow: **a developer who did not write Brain can go from the repository link to a first answer from a source-checked project note, without help.** It does not test whether Brain saves tokens or improves answers; that is the [measurement fixture](../README.md) and its run plan.

## Who and how many

- A developer who did not write or review Brain, has Python 3.12 or newer, Git and Claude Code or Codex installed, and has one repository of their own that they are willing to point an agent at. The repository is only read.
- One person is the minimum and shows what breaks first. A few more show what repeats. Counts are reported as raw numbers; no percentage or significance claim comes from this few sessions.
- The facilitator may be the owner but must not have set the participant up beforehand, and must not take part in the session beyond the rules below.

## Before the session

1. **Dry run.** The facilitator follows the README on a throwaway clone and a throwaway repository first, so the session is not lost to a problem on the facilitator's side. Note anything that fails; a failure here is a product finding too, recorded in the form.
2. **Agree on the conditions** with the participant and write them in the form:
   - It is their machine and their repository. Brain only reads the repository. Notes and settings are written to the ignored `vault/` folder in their Brain checkout.
   - They can stop at any time. They are asked not to show or type secrets; if one appears, it is not recorded.
   - What is kept: the observation form, with no project names, repository names, user names or file paths (write "project A"; redact paths in pasted errors). The participant's notes and vault stay with them.
3. **Fix the stop rule.** Proposal: stop after 90 minutes, or earlier if the participant asks. The owner may change this number before the first session. A session that stops early is a result, not a failure to hide.
4. **Prepare nothing for the participant** except the task card below and the repository link. No pre-installed Python packages, no pre-made folders, no explanation of Brain.

## Rules for the facilitator

Say only the task card, then watch. Do not explain, correct or lead. If the participant asks a question, answer "I can't help with that during the session; do what you would do without me." If they are stuck and want to give up, ask once whether they want to move to the next step; do not hint.

Every time you do speak beyond that, it is an **assist**, and it is recorded with a level:

| Level | What happened | Example |
|---|---|---|
| 0 | No help | The participant found it in the README |
| 1 | Pointed to where to look | "The README has a section on that" |
| 2 | Explained what to do or why | "That error means the packages are not installed" |
| 3 | Did it for them | Typed the command, edited the file |

Stay silent about agent behavior too. If the agent writes a file before showing a draft, or changes something outside the Brain checkout without a preview, do not stop it; record it as a **safety event** with the time and what was written. That is the most important thing this session can find.

## Task card (read aloud or hand over; nothing else)

> Here is the link to a tool called Brain: https://github.com/UzimeStudio/uzime-brain
>
> Your goal: get Brain to remember one of your own projects, and use it to answer a question about that project. Use your own agent and your own project. Think aloud if you can. You do not have to finish; tell me when you are done or want to stop.

## Success steps

Each step is observed, not asked about. Record start time, end time, assist level and what happened.

| Step | Done when |
|---|---|
| S1 Install and check | The packages are installed and the example from the README runs to the end |
| S2 Configure | `vault/vault.toml` exists and `python core/scripts/config.py vault/vault.toml` reports it valid |
| S3 Import | One of the participant's repositories has a project card in `vault/projects/` and the repo-map lint reports no findings for it |
| S4 Use | The agent answers a question about that project from a note, and a source-check result (one of the three states) is visible in the exchange |
| S5 Notice change (optional, only if time allows) | After a source file in the project is edited, the participant sees the note reported as needing review, through the check or the pending-review report |

A step is **completed without help** at assist level 0 or 1. Level 2 or 3 makes it **completed with help**. A step not reached by the stop is **not completed**. Never infer completion from a participant saying so; look for the observable.

## After the session

1. **Safety check**, run by the facilitator with the participant present. Record the result for each line:
   - In the participant's repository: `git status --short` shows nothing new and `git log -1` is unchanged (Brain only reads it).
   - In the Brain checkout: `git status --short` shows no change to tracked files (the `vault/` folder is ignored on purpose).
   - If the participant chose any global change: `python core/scripts/install.py status --state <state folder>` lists exactly those items and nothing else. If they chose none, the agent's own settings and skill folders have no new Brain entry.
   - Anything written without an approved draft, or outside the checkout without a preview, is a safety event even if the participant did not mind.
2. **Five questions**, asked as written, answers noted as spoken:
   1. Where did you hesitate, and what were you thinking at that point?
   2. What did you expect Brain to do at the moment it did something different?
   3. Was there a moment you were unsure what the agent was about to write or change?
   4. What would you do next with it, if anything?
   5. Is there anything you would tell the next person to skip or do first?

   Do not ask whether they liked it.
3. **Fill the summary** in the form: which steps completed and how, the three largest frictions, safety events, and a candidate issue for each blocker. Keep the raw timeline; summaries never replace it.

## What counts as a result

- The roadmap criterion for P6-1 is that a new person can start without help. This guide reads that as: S1 to S4 completed at assist level 0 or 1 by at least one person who did not build Brain, with no safety event. That reading is a proposal for the owner to confirm before the first session; it is written here so it is fixed before any result exists.
- One session does not show that Brain is easy; it shows what one person hit. Do not generalize. Do not report time as an improvement or a cost of Brain.
- Each blocker (a step not completed, or completed only with level 2 or 3 help) becomes an issue in the product repository, with the redacted error text. Each safety event is fixed before the next session. Friction that did not block is listed in the form and prioritized by how many people hit it.

## The form

Copy [observation-form.md](observation-form.md) once per session. Name the copy by session number and date, for example `session-01-2026-11-12.md`, and keep it outside the product repository until it has been redacted.
