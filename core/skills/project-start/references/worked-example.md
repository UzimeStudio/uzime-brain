# Worked example and hand-over

Helper for [Project Start](../SKILL.md). It shows the shape of the messages, not choices to carry into
a real project.

## One interview step

> **Step 4 of 14 — Sensitive areas**
>
> Two of the rules above decide whether people get leave they are not entitled to: approval (BR-5)
> and the balance (INV-1). I recommend making these two sensitive areas. Work that touches them then
> gets clarifying questions before the spec, every fix round reviewed again, and each criterion
> proven by breaking it on purpose; that costs time on exactly these features and nowhere else.
> This is a demo with no real personal data, so personal data is not on the list.
>
> 1. Authorization and balance (Recommended) — the two areas above
> 2. None — faster, mistakes there get only the normal review
> 3. Authorization, balance and personal data — right if real employee data is planned
> 4. Accept this and every remaining recommendation

Then wait. "Yes" after a message like this answers the recommended option; an answer that could
mean two options is asked again.

## Accepting the remaining recommendations

When the developer picks "accept every remaining recommendation", list each remaining step with its
recommendation in one message, then ask the single decision "accept all of these". Nothing is skipped
silently.

## A conflicting requirement

**Request:** records can be changed while offline, but nothing may be stored on the device.

**Shape of the reply:** keeping an offline change until the connection returns needs some storage.
Memory alone loses the change when the app closes; an encrypted, bounded local record changes the
storage rule; deferring offline writes is a third option. Ask which result matters and how far the
storage rule reaches; do not choose for the developer.

## Hand-over

If the interview pauses, show what is decided so far before stopping: language, then one line per
finished step, the next step, and that nothing has been written yet. A new session continues from that
summary and does not ask the finished steps again.
