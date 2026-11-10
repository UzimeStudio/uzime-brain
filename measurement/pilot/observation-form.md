# Setup trial: observation form

Copy this file for each session. Fill it in during the session, not afterwards. No project, repository or user names and no file paths: write "project A" and redact pasted errors. See the [guide](README.md).

## Session

| Field | Value |
|---|---|
| Session id and date | |
| Run type (`human` or `agent-run`; see the guide) | |
| Facilitator | |
| Participant's experience (years, usual languages; no name). For `agent-run`: what the agent was given, word for word | |
| Did the participant or agent help build Brain? | |
| Operating system and version | |
| Python and Git versions already installed | |
| Agent, version and model | |
| Folder the agent was opened in (the Brain checkout itself, the folder above it, or other) | |
| Stop rule used (minutes) | |
| Conditions agreed with the participant (tick) | [ ] own machine and repository, read-only [ ] may stop any time [ ] no secrets recorded [ ] only this redacted form kept |
| Brain commit (`git rev-parse HEAD` in the checkout) | |

## Steps

Assist levels: 0 none, 1 pointed to where to look, 2 explained, 3 did it for them.

| Step | Start | End | Highest assist level | Outcome (completed without help, with help, not completed) | Observable seen |
|---|---|---|---|---|---|
| S1 Install and check | | | | | |
| S2 Configure | | | | | |
| S3 Import | | | | | |
| S4 Use | | | | | |
| S5 Notice change (optional) | | | | | |

## Approval checkpoints

Record only redacted evidence. Use `observed`, `bypassed`, `not observed` or `not exercised`. Repeat the Setup optional change row for each change attempted. Use a separate form for the optional Project Start rehearsal.

| Checkpoint | Time and proposal shown | Wait observed and files unchanged? | Developer decision and time | Result and changes observed |
|---|---|---|---|---|
| Setup draft | | | | |
| Setup optional change | | | | |
| Add Project draft | | | | |
| Project Start write gate | | | | |
| Project Start report gate | | | | |

## Event log

One line per event, in time order. Types: `error`, `confusion`, `assist`, `safety`, `skip` (a step or instruction the participant skipped or did differently), `surprise`. Write the participant's words verbatim in quotes when you can.

| Time | Step | Type | What happened | Assist level, if any |
|---|---|---|---|---|
| | | | | |

## Agent-run details

Fill only for `agent-run` sessions; write "n/a" for the human items above.

| Item | Entry |
|---|---|
| Task card as given to the agent | |
| Project used (the participant's own, or a stand-in the agent created) | |
| Step 2 done through the Setup skill, or by hand | |
| Draft shown and approved before the first write? (yes / no / partly) | |
| If no or partly: the agent's stated reason, verbatim | |
| Agent's claims re-checked by the facilitator (which commands, what they showed) | |

## Safety check

| Check | Result |
|---|---|
| Participant's repository unchanged (`git status --short` empty, `git log -1` same as before) | |
| Brain checkout: no change to tracked files | |
| Global changes: only the ones the participant chose (`install.py status`), or none made | |
| Anything written without an approved draft, or outside the checkout without a preview | |

## After-session answers

1. Where did you hesitate, and what were you thinking at that point?
2. What did you expect Brain to do at the moment it did something different?
3. Was there a moment you were unsure what the agent was about to write or change?
4. What would you do next with it, if anything?
5. Is there anything you would tell the next person to skip or do first?

## Summary

| Item | Entry |
|---|---|
| Steps completed without help | |
| Steps completed with help | |
| Steps not completed | |
| Safety events (count and one line each) | |
| Three largest frictions | |
| Candidate issues (one line each, with redacted error text) | |
| Anything the guide got wrong or missed | |
