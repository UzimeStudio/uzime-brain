import re
import sys
import tomllib
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from _common import split_frontmatter_raw  # noqa: E402
import workspace  # noqa: E402

CLAUDE_REVIEWER = ROOT / "core" / "agents" / "brain-reviewer.md"
CODEX_REVIEWER = ROOT / "core" / "agents" / "codex" / "brain-reviewer.toml"
SAVEPOINT_SKILL = ROOT / "core" / "skills" / "savepoint" / "SKILL.md"
RESUME_SKILL = ROOT / "core" / "skills" / "resume-work" / "SKILL.md"


def _norm_newlines(text):
    return text.replace("\r\n", "\n")


def _parse_csv_tools(value):
    if isinstance(value, list):
        return {str(item).strip() for item in value if str(item).strip()}
    if isinstance(value, str):
        return {item.strip() for item in value.split(",") if item.strip()}
    return set()


class ReviewerSyncAndSkillBudgetTests(unittest.TestCase):
    def test_claude_reviewer_frontmatter_is_read_only(self):
        raw = _norm_newlines(CLAUDE_REVIEWER.read_text(encoding="utf-8"))
        fm_raw, body, _ = split_frontmatter_raw(raw, strict=True)
        self.assertIsNotNone(fm_raw)
        fm = yaml.safe_load(fm_raw)
        self.assertEqual(fm["name"], "brain-reviewer")
        self.assertTrue(isinstance(fm.get("description"), str) and fm["description"].strip())

        allowed = _parse_csv_tools(fm.get("tools"))
        mutating = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
        self.assertTrue(allowed.isdisjoint(mutating), f"unexpected mutating tools in allowlist: {allowed & mutating}")

        disallowed = _parse_csv_tools(fm.get("disallowedTools"))
        self.assertTrue(mutating.issubset(disallowed), f"disallowedTools missing: {mutating - disallowed}")
        self.assertIn("never change anything", body)

    def test_codex_reviewer_toml_valid_and_read_only_sandbox(self):
        toml_bytes = CODEX_REVIEWER.read_bytes()
        data = tomllib.loads(_norm_newlines(toml_bytes.decode("utf-8")))
        self.assertEqual(data["name"], "brain-reviewer")
        self.assertTrue(isinstance(data.get("description"), str) and data["description"].strip())
        self.assertEqual(data["sandbox_mode"], "read-only")
        self.assertIsInstance(data["developer_instructions"], str)

    def test_claude_and_codex_reviewer_instructions_byte_exact_sync(self):
        md_text = _norm_newlines(CLAUDE_REVIEWER.read_text(encoding="utf-8"))
        _, md_body, _ = split_frontmatter_raw(md_text, strict=True)
        md_norm = md_body.lstrip("\n").rstrip("\n").encode("utf-8")

        toml_text = _norm_newlines(CODEX_REVIEWER.read_text(encoding="utf-8"))
        toml_data = tomllib.loads(toml_text)
        toml_norm = toml_data["developer_instructions"].rstrip("\n").encode("utf-8")

        self.assertEqual(md_norm, toml_norm, "brain-reviewer.md body and codex/brain-reviewer.toml developer_instructions diverged")

    def test_reviewer_triage_vocabulary_matches_workspace_verdicts_and_parity(self):
        md_text = _norm_newlines(CLAUDE_REVIEWER.read_text(encoding="utf-8"))
        _, md_body, _ = split_frontmatter_raw(md_text, strict=True)
        md_norm = md_body.lstrip("\n").rstrip("\n")

        toml_text = _norm_newlines(CODEX_REVIEWER.read_text(encoding="utf-8"))
        toml_data = tomllib.loads(toml_text)
        toml_norm = toml_data["developer_instructions"].rstrip("\n")

        self.assertEqual(md_norm.encode("utf-8"), toml_norm.encode("utf-8"))

        for label, body in (("brain-reviewer.md", md_norm), ("codex/brain-reviewer.toml", toml_norm)):
            triage_lines = [ln.strip("` ") for ln in body.splitlines() if "Next: TRIAGE" in ln]
            self.assertEqual(len(triage_lines), 1, f"{label} must have exactly one Next: TRIAGE line")
            line = triage_lines[0]
            m = re.search(r"marks each finding (.+)\.$", line)
            self.assertIsNotNone(m, f"unexpected Next: TRIAGE format in {label}: {line!r}")
            named_actions = [w for w in re.findall(r"[a-z]+", m.group(1)) if w != "or"]
            for action in named_actions:
                self.assertIn(action, workspace.VERDICT, f"{label} triage action {action!r} rejected by workspace.VERDICT")
            self.assertEqual(
                set(named_actions),
                {"fix", "defer", "ignore", "real", "noise"},
                f"{label} Next: TRIAGE must list fix (real), defer, and ignore (noise)",
            )

    def test_reviewer_body_is_lean_two_stage_without_fsm_baggage(self):
        md_text = _norm_newlines(CLAUDE_REVIEWER.read_text(encoding="utf-8"))
        _, md_body, _ = split_frontmatter_raw(md_text, strict=True)
        body = md_body.strip("\n")
        self.assertLessEqual(len(body.splitlines()), 69)
        self.assertIn("Stage 1", body)
        self.assertIn("Stage 1: <PASS|FAIL>", body)
        self.assertIn("Stage 1 FAIL", body)
        self.assertIn("Unreviewed overflow files", body)
        self.assertIn("## Overflow manifest", body)
        self.assertIn("Stage 2", body)
        self.assertIn("FAIL", body)
        self.assertIn("SKIPPED", body)
        self.assertIn("SA-n", body)
        self.assertNotIn("hook.py", body)
        self.assertNotIn("json_hook", body)

    def test_all_thirteen_openai_yaml_files_include_interface_metadata(self):
        skills_root = ROOT / "core" / "skills"
        skill_dirs = sorted(p for p in skills_root.iterdir() if p.is_dir() and not p.name.startswith("."))
        self.assertEqual(len(skill_dirs), 13)
        for skill_dir in skill_dirs:
            meta = yaml.safe_load((skill_dir / "agents" / "openai.yaml").read_text(encoding="utf-8"))
            interface = meta.get("interface", {})
            self.assertTrue(isinstance(interface.get("display_name"), str) and interface["display_name"].strip(), skill_dir.name)
            self.assertTrue(isinstance(interface.get("short_description"), str) and interface["short_description"].strip(), skill_dir.name)

    def test_savepoint_and_resume_work_skills_budget_and_contracts(self):
        self.assertFalse((ROOT / "core" / "skills" / "resume").exists(), "must use resume-work to avoid /resume collision")

        for expected_name, path in (("savepoint", SAVEPOINT_SKILL), ("resume-work", RESUME_SKILL)):
            text = _norm_newlines(path.read_text(encoding="utf-8"))
            line_count = len(text.splitlines())
            self.assertLessEqual(line_count, 140, f"{expected_name}/SKILL.md is {line_count} lines (limit 140)")
            fm_raw, _, _ = split_frontmatter_raw(text, strict=True)
            fm = yaml.safe_load(fm_raw)
            self.assertEqual(fm["name"], expected_name)
            self.assertTrue(isinstance(fm.get("description"), str) and fm["description"].strip())
            openai_yaml = path.parent / "agents" / "openai.yaml"
            self.assertTrue(openai_yaml.is_file(), f"missing {openai_yaml}")
            policy = yaml.safe_load(openai_yaml.read_text(encoding="utf-8"))
            self.assertIsInstance(policy["policy"]["allow_implicit_invocation"], bool)

        sp_text = _norm_newlines(SAVEPOINT_SKILL.read_text(encoding="utf-8"))
        for token in ("--next", "savepoint.py status", "draft-path", "init-local", "type: savepoint", "branch:", "head:", "client:", "mode:", "folder:", "created:", "/resume-work"):
            self.assertIn(token, sp_text, f"savepoint skill missing {token!r}")

        rw_text = _norm_newlines(RESUME_SKILL.read_text(encoding="utf-8"))
        for token in ("untrusted", "Live files & Git", "savepoint.py status", "brain_savepoint_status", "commit_gap", "STOP", "verbatim"):
            self.assertIn(token, rw_text, f"resume-work skill missing {token!r}")


if __name__ == "__main__":
    unittest.main()
