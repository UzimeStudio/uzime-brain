# Conventions

<!-- Filled by Project Start, steps 1, 8 and 10. Only rules that are real: each one is enforced by
a tool (preferred) or checked in review. -->

## Language

- Chat (interviews, sessions, agent messages): CHAT_LANGUAGE
- Documents (docs/, specs, plans, decision records, reports): DOCS_LANGUAGE
- Always English: headings, field names and the values tools read: Status (Draft, Approved, In progress, Shipped), `Approved by / on:`, `Source:`.
- Identifiers in code, names of branches, commit messages: <!-- decided at step 8 -->

## Naming

## Error handling

<!-- The one pattern used everywhere, and what never reaches a user. -->

## Data rules

<!-- e.g. money as integers of the smallest unit, timestamps in UTC, identifiers as UUIDs. -->

## Enforced by tooling

<!-- What the compiler, formatter, linter and type checker already enforce, so review does not
argue about it. Every entry is a step of the verification command. -->

## Known traps

<!-- One line per trap that this stack is known for and that a builder avoids if told early:
"- <trap> — <what to do instead> — <source>". Empty is a valid start; a trap is added when a
reviewed finding shows that a rule known in advance would have prevented it. -->
