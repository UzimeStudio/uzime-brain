# Worked example and hand-over

Helper for [Project Start](../SKILL.md). Use the relevant section when it is unclear how to make the output concrete or when the work will continue in another session. The example shows a format; do not carry its choices into a real project. [Decision and document patterns](decision-and-document-patterns.md) are the basis.

## Short example

**Request:** A small team should track equipment loans and returns. Let us prepare a plan for now; no technology is chosen.

- **Problem and benefit:** It is unclear who holds which equipment; the responsible person should see the current state.
- **First release:** Equipment list, lend, return, view open loans. Purchasing and maintenance tracking are out of scope.
- **Acceptance criteria:** The same equipment cannot be lent to two people at once; returned equipment can be lent again; an unauthorized user cannot change a loan record.
- **Technical decision status:** Frontend, backend and database are not chosen yet. A reasoned choice is made once the usage platform, the offline need and the existing infrastructure are clear; technology is not assumed.
- **Boundaries:** The equipment catalog and the loan and return records have separate responsibilities; the folder structure follows the choices. The scope of multiple languages and the languages are settled; brand is left for later.
- **First working flow:** Pick the equipment, lend it to an authorized user, block lending it again, accept the return, show it as available. The first phase is verified with this flow's acceptance criteria.
- **Open items:** User roles, platform, behavior when the connection drops, and the retention need for records. Do not settle the whole architecture before they are answered.

This is a first draft, not the whole project plan. Complete the remaining quality and operations topics with the [completion check](completion-check.md) at the right stage. Do not create files, a prototype or an installation without an implementation instruction.

## Conflicting requirement

**Request:** Let us be able to change records while offline, but no data may be stored on the device.

**Essence of the reply:** Keeping an offline change until the connection returns needs some form of storage. Holding it only in memory risks loss when the app closes; an encrypted and bounded local record changes the retention rule. Deferring offline writes is also an option. Clarify the wanted result and the scope of the no-storage rule; do not make the choice on your own.

## Hand-over summary

When a long piece of work pauses, use the status section of the existing plan; do not open a second task list. For a short piece of work a chat summary is enough, and writing it to a file depends on the authority given.

**Goal / Settled decisions and their sources / Open question or assumption and its effect / Next decision or task / Authority limit.**

When continuing, read this summary and the relevant decision sources first; do not reopen choices that have not changed. In the example: "First release is lend and return; technical choice is open; platform and offline behavior come next; only planning authority was given."
