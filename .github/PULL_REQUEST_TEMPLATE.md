## Summary

<!-- Concise summary of the problem solved and the approach taken. -->

## Verification

- [ ] Zero-dep entrypoints pass (`python -B core/scripts/setup.py detect` and `python -B core/scripts/cli.py --version`)
- [ ] Parallel deterministic test suite passes (`python -B tests/run_parallel.py`)
- [ ] Markdown & wikilink check passes (`python -B core/scripts/links.py .`)
- [ ] Measurement checks pass (`python -B measurement/detect.py`, `python -B measurement/retrieval.py`, `python -B measurement/scale.py --profile quick --enforce-budgets`)

## Safety & Hygiene Checklist

- [ ] Strict LF (`\n`) line endings and zero BOM across all touched files; `core/skills/*/SKILL.md` files stay `<= 140` lines in English
- [ ] Preserves `--plan-hash` previews, strictly read-only MCP boundaries, symlink/traversal refusals, and explicit human draft approvals
- [ ] Contains zero personal `vault/` data or unredacted local paths
- [ ] User-visible changes recorded under `## [Unreleased]` in `CHANGELOG.md`
