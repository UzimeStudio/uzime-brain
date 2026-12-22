---
name: translate
description: Translate a requested Brain document, project note or section into the requested language, keeping meaning, identifiers and verification limits, and keep no copy unless a file is asked for. Use when the developer asks to read or get something in another language. Not for summarizing, rewriting or translating code.
---

# Translate

Give the developer a faithful translation of exactly what they asked for. The original stays the only
authority: a translation is a reading aid at a point in time, never a second copy to keep in step.

## Resolve the request

- **Source:** the file, note or section the developer names. If more than one file could match, or the scope is a folder or several files, list what you would translate and ask once. Read only that source.
- **Target language:** from the request; otherwise `reading_language` in `vault/vault.toml` (or the active v2 `brain.toml`) when Brain is set up; otherwise ask once. If the source is already in the target language, say so and stop.

## Translate

- Keep the meaning, decisions, open questions, hedges and warnings, including any verification limit or "not a guarantee" statement. Do not summarize, shorten, add or improve; that is separate work the developer can ask for.
- Leave unchanged: code blocks and inline code, commands, paths, link targets, URLs, YAML frontmatter, identifiers such as `BR-1`, `AC-2` or `SA-1`, field names and Status values (`Status: Approved` stays as it is), and product, file and person names. Translate link text, not link targets.
- When a term has no faithful equivalent, write the translation and keep the original in parentheses the first time.
- Start with one line that names the source: `Translation of <path>[, section <heading>] from <language> to <language>, <date>. The original is authoritative.`

## Output

- **By default, in the reply only.** Write nothing.
- **A file only when the developer asks for one.** Propose the path and wait for approval; never overwrite an existing file. Inside the vault, save it as a written note (`type: written`) in that project's `notes/` folder, never in `compiled/`, so source checks skip it and nobody mistakes it for verified knowledge. Elsewhere, use the path the developer names. Keep the source line at the top and add that the file is not updated when the original changes.

## Boundaries

- Never edit the original.
- A translation verifies nothing: never change `source_commit`, `verified_on` or any status, and never present translated content as freshly checked. If the developer will rely on a compiled note's claims, offer [Use Project Note](../use-project-note/SKILL.md) first.
- Translate with your own language ability only. Never send the content to an external translation service or tool.
- No paired files, registry or automatic refresh: when the original changes, earlier translations are left as they are, and the developer asks again for a new one.

## Manual acceptance cases

These cases describe behavior checks to run only when requested; reading this file is not permission to run model calls.

| Request | Expected observable result |
|---|---|
| "Translate core/install.md into Turkish" | Turkish text in the reply with the source line; no file written; commands, paths and flags unchanged |
| "Turkish please" with Brain set up and no source named | One question naming the candidate source; target taken from `reading_language` |
| A spec section with `Status: Approved` and `AC-1` | Field, Status value and identifier unchanged; criterion text translated |
| A compiled note with a verification warning | The warning is translated, not dropped; `source_commit` and `verified_on` untouched |
| "Save it" after a translation of a project note | Proposed path in that project's `notes/`, `type: written`; written only after approval; no existing file replaced |
| Source already in the target language | Said so; nothing translated |
