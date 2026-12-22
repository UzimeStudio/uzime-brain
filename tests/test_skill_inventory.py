import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = ROOT / "core/skills"
MAX_SKILL_LINES = 140

DELETED_MICRO_SKILLS = (
    "new-feature",
    "feature-analyze",
    "feature-plan",
    "feature-build",
    "feature-review",
    "feature-verify",
    "change-request",
)
CANONICAL_SKILLS = (
    "setup",
    "add-project",
    "use-project-note",
    "update-project-note",
    "save-note",
    "wiki-lint",
    "translate",
    "savepoint",
    "resume-work",
    "project-start",
    "build-feature",
    "brain-review",
    "fix-bug",
)
BUILTIN_COMMANDS = frozenset({
    "review",
    "resume",
    "plan",
    "verify",
    "init",
    "doctor",
    "run",
    "bug",
    "build",
    "analyze",
    "help",
    "compact",
    "clear",
    "config",
    "status",
})
LINK_RE = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")


def read_utf8(path):
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def parse_frontmatter(path):
    text = read_utf8(path)
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise AssertionError(f"{path}: missing opening YAML frontmatter delimiter")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise AssertionError(f"{path}: missing closing YAML frontmatter delimiter")
    data = yaml.safe_load("\n".join(lines[1:end]))
    if not isinstance(data, dict):
        raise AssertionError(f"{path}: YAML frontmatter must be a mapping")
    return data, text


class SkillInventoryTest(unittest.TestCase):
    def _existing_skill_dirs(self):
        return sorted(p for p in SKILLS_DIR.iterdir() if p.is_dir() and not p.name.startswith("."))

    def test_deleted_micro_step_skill_dirs_are_gone(self):
        for name in DELETED_MICRO_SKILLS:
            self.assertFalse((SKILLS_DIR / name).exists(), f"obsolete skill dir still exists: {name}")

    def test_all_thirteen_canonical_skills_exist_exclusively(self):
        self.assertEqual(len(CANONICAL_SKILLS), 13)
        existing = {p.name for p in self._existing_skill_dirs()}
        self.assertEqual(existing, set(CANONICAL_SKILLS))
        for name in CANONICAL_SKILLS:
            self.assertTrue((SKILLS_DIR / name / "SKILL.md").is_file(), f"missing skill: {name}")

    def test_zero_builtin_command_collisions(self):
        for skill_dir in self._existing_skill_dirs():
            self.assertNotIn(skill_dir.name, BUILTIN_COMMANDS, f"skill dir collides with built-in /{skill_dir.name}")
            fm, _ = parse_frontmatter(skill_dir / "SKILL.md")
            self.assertNotIn(fm["name"], BUILTIN_COMMANDS, f"skill name collides with built-in /{fm['name']}")
        self.assertFalse((SKILLS_DIR / "review").exists())
        self.assertFalse((SKILLS_DIR / "resume").exists())

    def test_all_canonical_skills_have_valid_frontmatter_and_openai_yaml(self):
        for name in CANONICAL_SKILLS:
            skill_dir = SKILLS_DIR / name
            skill_file = skill_dir / "SKILL.md"
            self.assertTrue(skill_file.is_file(), f"{name} lacks SKILL.md")
            fm, _ = parse_frontmatter(skill_file)
            self.assertEqual(fm.get("name"), name, f"{name}: frontmatter name mismatch")
            self.assertRegex(fm["name"], r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
            desc = fm.get("description")
            self.assertIsInstance(desc, str, f"{name}: description must be string")
            self.assertTrue(desc.strip(), f"{name}: description must be non-empty")
            openai_yaml = skill_dir / "agents/openai.yaml"
            self.assertTrue(openai_yaml.is_file(), f"{name} lacks agents/openai.yaml")
            meta = yaml.safe_load(read_utf8(openai_yaml))
            self.assertIsInstance(meta, dict, f"{name}: openai.yaml must be a mapping")
            policy = meta.get("policy", {})
            expected_implicit = name != "setup"
            self.assertIs(policy.get("allow_implicit_invocation"), expected_implicit, name)

    def test_all_canonical_skills_stay_within_line_budget(self):
        for name in CANONICAL_SKILLS:
            lines = read_utf8(SKILLS_DIR / name / "SKILL.md").splitlines()
            self.assertLessEqual(
                len(lines), MAX_SKILL_LINES,
                f"{name}/SKILL.md is {len(lines)} lines (limit {MAX_SKILL_LINES})",
            )

    def test_all_canonical_skills_are_english_portable_with_valid_links(self):
        for name in CANONICAL_SKILLS:
            skill_file = SKILLS_DIR / name / "SKILL.md"
            text = read_utf8(skill_file)
            self.assertNotIn("/home/", text, name)
            self.assertNotRegex(text, r"[çğıİöşüÇĞÖŞÜ]", name)
            for old in DELETED_MICRO_SKILLS:
                self.assertNotIn(f"/{old}", text, f"{name} references removed skill /{old}")
                self.assertNotIn(f"`{old}`", text, f"{name} references removed skill `{old}`")
                self.assertNotIn(f"../{old}/", text, f"{name} links removed skill {old}")
            for target in LINK_RE.findall(text):
                if "://" in target:
                    continue
                resolved = (skill_file.parent / target).resolve()
                self.assertTrue(resolved.exists(), f"{name}: broken link {target}")
                self.assertTrue(resolved.is_relative_to(ROOT.resolve()), f"{name}: link escapes repo: {target}")

    def test_canonical_skill_contracts(self):
        bf = read_utf8(SKILLS_DIR / "build-feature/SKILL.md")
        for needle in ("Trivial", "Small", "Large", "SA-n", "brain-reviewer", "review-package",
                       "`fix`", "`defer`", "`ignore`", "specs/done/", "/save-note", "/update-project-note", "3"):
            self.assertIn(needle, bf)

        br = read_utf8(SKILLS_DIR / "brain-review/SKILL.md")
        for needle in ("brownfield", "review-package", "brain-reviewer", "Stage 1", "Stage 2",
                       "short-circuit", "read-only", "/review"):
            self.assertIn(needle, br)

        fb = read_utf8(SKILLS_DIR / "fix-bug/SKILL.md")
        for needle in ("brownfield", "No fix before this test is red", "brain-review", "SA-n", "wisdom/mistakes/", "3"):
            self.assertIn(needle, fb)

        ps = read_utf8(SKILLS_DIR / "project-start/SKILL.md")
        for needle in ("Quick Start", "Full Governance", "AGENTS.md", "CLAUDE.md", "@AGENTS.md",
                       "docs/architecture.md", "specs/backlog.md", "specs/active/", "specs/done/",
                       "Never overwrite an existing file", "not permission to write application code"):
            self.assertIn(needle, ps)

        sn = read_utf8(SKILLS_DIR / "save-note/SKILL.md")
        for needle in ("written", "wisdom", "supersedes", "review_at", "validity: rejected", "Log.md"):
            self.assertIn(needle, sn)

        wl = read_utf8(SKILLS_DIR / "wiki-lint/SKILL.md")
        for needle in ("lint.py", "links.py", "review.py", "review_at", "supersedes",
                       "Contradictions", "Orphan", "read-only"):
            self.assertIn(needle, wl)

        sp = read_utf8(SKILLS_DIR / "savepoint/SKILL.md")
        for needle in ("savepoint.py status", "draft-path", "init-local", "--next", "/resume-work"):
            self.assertIn(needle, sp)

        rw = read_utf8(SKILLS_DIR / "resume-work/SKILL.md")
        for needle in ("untrusted", "Live files & Git", "savepoint.py status", "brain_savepoint_status", "STOP"):
            self.assertIn(needle, rw)


if __name__ == "__main__":
    unittest.main()
