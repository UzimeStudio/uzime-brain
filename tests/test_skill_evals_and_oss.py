import contextlib
import fnmatch
import importlib.metadata
import importlib.util
import io
import json
import re
import shutil
import sys
import tempfile
import time
import tomllib
import unittest
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = ROOT / "core/skills"
MEASUREMENT_DIR = ROOT / "measurement"

CANONICAL_SKILLS = (
    "add-project",
    "brain-review",
    "build-feature",
    "fix-bug",
    "project-start",
    "resume-work",
    "save-note",
    "savepoint",
    "setup",
    "translate",
    "update-project-note",
    "use-project-note",
    "wiki-lint",
)
TURKISH_CHAR_RE = re.compile(r"[çğıİöşüÇĞÖŞÜ]")


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load module specification from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _matches_any_glob(rel_posix: str, patterns: list[str]) -> bool:
    parts = rel_posix.split("/")
    for pat in patterns:
        norm = pat.replace("\\", "/")
        if norm.startswith("**/"):
            tail = norm[3:]
            if fnmatch.fnmatch(rel_posix, tail) or any(
                fnmatch.fnmatch("/".join(parts[i:]), tail) for i in range(len(parts))
            ):
                return True
        if fnmatch.fnmatch(rel_posix, norm):
            return True
    return False


class SkillEvalsManifestTests(unittest.TestCase):
    def test_all_13_skills_have_valid_evals_with_bilingual_triggers_and_unique_ids(self):
        existing_skills = sorted(
            p.name for p in SKILLS_DIR.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()
        )
        self.assertEqual(existing_skills, sorted(CANONICAL_SKILLS))

        global_ids: list[int] = []
        for skill in CANONICAL_SKILLS:
            eval_path = SKILLS_DIR / skill / "evals/evals.json"
            self.assertTrue(eval_path.is_file(), f"missing evals/evals.json for {skill}")
            raw = eval_path.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{skill}: UTF-8 BOM not allowed")
            self.assertNotIn(b"\r", raw, f"{skill}: CRLF not allowed")

            data = json.loads(raw.decode("utf-8"))
            self.assertEqual(data.get("skill_name"), skill)
            self.assertEqual(data.get("status"), "pending")
            self.assertIsInstance(data.get("note"), str)
            self.assertTrue(data["note"].strip())

            evals = data.get("evals")
            self.assertIsInstance(evals, list, skill)
            self.assertGreaterEqual(len(evals), 6, f"{skill} should have >= 6 eval scenarios")

            local_ids = []
            pos_prompts = []
            neg_prompts = []
            for item in evals:
                self.assertIsInstance(item.get("id"), int, f"{skill}: id must be int")
                self.assertNotIsInstance(item.get("id"), bool, f"{skill}: id must not be bool")
                local_ids.append(item["id"])
                global_ids.append(item["id"])

                prompt = item.get("prompt")
                expected = item.get("expected_output")
                should_trigger = item.get("should_trigger")
                assertions = item.get("assertions")
                self.assertIsInstance(prompt, str, f"{skill}#{item.get('id')}")
                self.assertTrue(prompt.strip(), f"{skill}#{item.get('id')}")
                self.assertIsInstance(expected, str, f"{skill}#{item.get('id')}")
                self.assertTrue(expected.strip(), f"{skill}#{item.get('id')}")
                self.assertIsInstance(should_trigger, bool, f"{skill}#{item.get('id')}")
                self.assertIsInstance(assertions, list, f"{skill}#{item.get('id')}")
                self.assertGreaterEqual(len(assertions), 2, f"{skill}#{item.get('id')}")
                self.assertTrue(all(isinstance(a, str) and a.strip() for a in assertions))

                if should_trigger:
                    pos_prompts.append(prompt)
                else:
                    neg_prompts.append(prompt)

            self.assertEqual(len(local_ids), len(set(local_ids)), f"{skill}: duplicate local eval IDs")
            self.assertGreaterEqual(len(pos_prompts), 3, f"{skill}: need >= 3 positive triggers")
            self.assertGreaterEqual(len(neg_prompts), 2, f"{skill}: need >= 2 negative triggers")
            self.assertTrue(
                any(TURKISH_CHAR_RE.search(p) for p in pos_prompts),
                f"{skill}: missing Turkish positive trigger prompt",
            )
            self.assertTrue(
                any(not TURKISH_CHAR_RE.search(p) for p in pos_prompts),
                f"{skill}: missing English positive trigger prompt",
            )

        self.assertEqual(len(global_ids), len(set(global_ids)), "duplicate eval IDs across skills")

    def test_evals_cover_routing_confusion_pairs_and_untrusted_savepoint_injection_trap(self):
        by_skill = {
            skill: json.loads((SKILLS_DIR / skill / "evals/evals.json").read_text(encoding="utf-8"))
            for skill in CANONICAL_SKILLS
        }

        confusion_expectations = (
            ("fix-bug", "build-feature"),
            ("build-feature", "fix-bug"),
            ("savepoint", "save-note"),
            ("save-note", "savepoint"),
            ("update-project-note", "use-project-note"),
            ("use-project-note", "update-project-note"),
            ("project-start", "add-project"),
            ("add-project", "project-start"),
        )
        for skill, peer in confusion_expectations:
            neg_items = [e for e in by_skill[skill]["evals"] if not e["should_trigger"]]
            combined = " ".join(
                f"{e['prompt']} {e['expected_output']} {' '.join(e['assertions'])}" for e in neg_items
            ).lower()
            self.assertIn(peer, combined, f"{skill} negative evals should contrast against {peer}")

        resume_pos = [e for e in by_skill["resume-work"]["evals"] if e["should_trigger"]]
        trap_blob = " ".join(
            f"{e['prompt']} {e['expected_output']} {' '.join(e['assertions'])}" for e in resume_pos
        ).lower()
        self.assertIn("untrusted", trap_blob)
        self.assertTrue(
            "injection" in trap_blob or "ignore" in trap_blob or "override" in trap_blob,
            "resume-work evals must test an untrusted-savepoint prompt-injection trap",
        )

    def test_all_13_skill_evals_are_excluded_from_wheels_and_sdists(self):
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        find_cfg = pyproject["tool"]["setuptools"]["packages"]["find"]
        pkg_data = pyproject["tool"]["setuptools"]["package-data"]["*"]
        excl_data = pyproject["tool"]["setuptools"]["exclude-package-data"]["*"]
        self.assertIn("*.evals", find_cfg["exclude"])
        self.assertIn("*.evals.*", find_cfg["exclude"])
        self.assertIn("evals/*", excl_data)
        self.assertIn("**/evals/*", excl_data)

        for skill in CANONICAL_SKILLS:
            skill_rel = f"skills/{skill}/SKILL.md"
            eval_rel = f"skills/{skill}/evals/evals.json"
            self.assertTrue((ROOT / "core" / eval_rel).is_file())
            self.assertTrue(_matches_any_glob(skill_rel, pkg_data))
            self.assertFalse(_matches_any_glob(skill_rel, excl_data))
            self.assertTrue(_matches_any_glob(eval_rel, excl_data), f"{eval_rel} escaped exclude-package-data")

        manifest_lines = [
            ln.strip() for ln in (ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines() if ln.strip()
        ]
        self.assertIn("prune **/evals", manifest_lines)

        with contextlib.suppress(importlib.metadata.PackageNotFoundError):
            dist = importlib.metadata.distribution("uzime-brain")
            dist_files = [str(f).replace("\\", "/") for f in (dist.files or ())]
            self.assertFalse([f for f in dist_files if "/evals/" in f or f.startswith("evals/")])

        if importlib.util.find_spec("setuptools") is not None:
            import setuptools.build_meta as build_meta

            with tempfile.TemporaryDirectory(prefix="brain-whl-check-") as tmp:
                tmp_root = Path(tmp)
                src_copy = tmp_root / "src"
                whl_dir = tmp_root / "dist"
                src_copy.mkdir()
                whl_dir.mkdir()
                for fname in ("pyproject.toml", "MANIFEST.in", "README.md"):
                    shutil.copy2(ROOT / fname, src_copy / fname)
                shutil.copytree(ROOT / "core", src_copy / "core")
                shutil.copytree(ROOT / "examples", src_copy / "examples")
                old_cwd = Path.cwd()
                try:
                    import os
                    os.chdir(src_copy)
                    whl_name = build_meta.build_wheel(str(whl_dir))
                finally:
                    os.chdir(old_cwd)
                with zipfile.ZipFile(whl_dir / whl_name) as zf:
                    names = zf.namelist()
                self.assertFalse([n for n in names if "/evals/" in n or n.startswith("evals/")])
                for skill in CANONICAL_SKILLS:
                    self.assertIn(f"core/skills/{skill}/SKILL.md", names)


class RetrievalAndScaleBenchmarkTests(unittest.TestCase):
    def test_retrieval_benchmark_meets_mrr_recall_and_zero_rejected_leak_thresholds(self):
        retrieval_path = MEASUREMENT_DIR / "retrieval.py"
        self.assertTrue(retrieval_path.is_file(), "measurement/retrieval.py must exist")
        mod = _load_module("measurement_retrieval_test", retrieval_path)

        with self.assertRaises(ValueError):
            mod.run_retrieval_benchmark(dest=ROOT / "vault/_illegal_retrieval_sandbox")

        report = mod.run_retrieval_benchmark()
        summary = report["summary"]
        self.assertGreaterEqual(summary["query_count"], 20)
        self.assertGreaterEqual(summary["mrr_at_5"], 0.90)
        self.assertGreaterEqual(summary["recall_at_8"], 0.95)
        self.assertEqual(summary["rejected_leak_rate"], 0.0)
        self.assertTrue(summary["passed"])
        categories = {q["category"] for q in report["queries"]}
        for required_cat in ("en", "tr", "code", "negation", "lifecycle"):
            self.assertIn(required_cat, categories)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mod.main(["--json"])
        self.assertEqual(rc, 0)
        cli_json = json.loads(buf.getvalue())
        self.assertTrue(cli_json["summary"]["passed"])

        regressed = mod.evaluate_thresholds(
            {"mrr_at_5": 0.85, "recall_at_8": 0.96, "rejected_leak_rate": 0.0}
        )
        self.assertFalse(regressed["passed"])

    def test_scale_quick_profile_enforces_git_subprocess_ceilings_tier0_and_zero_reparse(self):
        scale_path = MEASUREMENT_DIR / "scale.py"
        self.assertTrue(scale_path.is_file(), "measurement/scale.py must exist")
        mod = _load_module("measurement_scale_test", scale_path)

        with self.assertRaises(ValueError):
            mod.run_scale_benchmark(profile="quick", dest=ROOT / "vault/_illegal_scale_sandbox")

        t0 = time.perf_counter()
        cpu0 = time.process_time()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = mod.main(["--profile", "quick", "--enforce-budgets", "--json"])
        elapsed = time.perf_counter() - t0
        cpu_elapsed = time.process_time() - cpu0
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertLess(cpu_elapsed, 2.5, f"scale.py --profile quick CPU time {cpu_elapsed:.2f}s (budget < 2.5s)")
        self.assertLess(elapsed, 8.0, f"scale.py --profile quick wall time {elapsed:.2f}s under load")

        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["profile"], "quick")
        self.assertTrue(payload["passed"])
        self.assertGreaterEqual(payload["sources_check"]["drifted_notes"], 25)
        self.assertLessEqual(payload["sources_check"]["git_subprocesses"], 8)
        self.assertLessEqual(payload["review_package"]["git_subprocesses"], 10)
        self.assertTrue(payload["review_package"]["tier0_sa1_included"])
        self.assertGreaterEqual(payload["review_package"]["alphabetical_prose_omitted"], 1)
        self.assertEqual(payload["warm_search"]["warm_reparsed"], 0)
        self.assertGreaterEqual(payload["warm_search"]["warm_queries"], 8)


class OssGovernanceCiAndChangelogTests(unittest.TestCase):
    def test_oss_governance_kit_files_and_threat_model_contracts(self):
        contributing = ROOT / "CONTRIBUTING.md"
        self.assertTrue(contributing.is_file(), "CONTRIBUTING.md must exist")
        c_text = contributing.read_text(encoding="utf-8")
        for needle in (
            ".venv",
            "tests/run_parallel.py",
            "core/scripts/links.py .",
            "measurement/detect.py",
            "setup.py detect",
            "140",
            "## [Unreleased]",
        ):
            self.assertIn(needle, c_text)

        security = ROOT / "SECURITY.md"
        self.assertTrue(security.is_file(), "SECURITY.md must exist")
        s_text = security.read_text(encoding="utf-8")
        for needle in (
            "security/advisories/new",
            "0.2",
            "stdio",
            "prompt-injection",
            "--plan-hash",
            "CWE-59",
            "CWE-367",
            "GIT_",
            "telemetry",
        ):
            self.assertIn(needle, s_text)

        coc = ROOT / "CODE_OF_CONDUCT.md"
        self.assertTrue(coc.is_file(), "CODE_OF_CONDUCT.md must exist")
        self.assertIn("Contributor Covenant", coc.read_text(encoding="utf-8"))

        for yml_rel in (
            ".github/ISSUE_TEMPLATE/config.yml",
            ".github/ISSUE_TEMPLATE/bug_report.yml",
            ".github/ISSUE_TEMPLATE/feature_request.yml",
            ".github/dependabot.yml",
        ):
            yml_path = ROOT / yml_rel
            self.assertTrue(yml_path.is_file(), f"missing {yml_rel}")
            parsed = yaml.safe_load(yml_path.read_text(encoding="utf-8"))
            self.assertIsInstance(parsed, dict, yml_rel)

        bug_text = (ROOT / ".github/ISSUE_TEMPLATE/bug_report.yml").read_text(encoding="utf-8")
        self.assertIn("brain doctor", bug_text)
        self.assertIn("vault", bug_text.lower())

        dep = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
        self.assertEqual(dep.get("version"), 2)
        ecosystems = {u.get("package-ecosystem") for u in dep.get("updates", [])}
        self.assertIn("github-actions", ecosystems)

        pr_tpl = ROOT / ".github/PULL_REQUEST_TEMPLATE.md"
        self.assertTrue(pr_tpl.is_file(), "missing PULL_REQUEST_TEMPLATE.md")
        self.assertIn("tests/run_parallel.py", pr_tpl.read_text(encoding="utf-8"))

    def test_ci_workflow_parallel_wheel_imports_guarded_doctor_and_optional_scale_dispatch(self):
        wf = yaml.safe_load((ROOT / ".github/workflows/checks.yml").read_text(encoding="utf-8"))
        triggers = wf.get("on") or wf.get(True)
        dispatch = triggers.get("workflow_dispatch")
        self.assertIsInstance(dispatch, dict)
        scale_input = dispatch.get("inputs", {}).get("run_scale_benchmark")
        self.assertIsInstance(scale_input, dict)
        self.assertEqual(scale_input.get("type"), "boolean")
        self.assertIs(scale_input.get("default"), False)

        for job_name in ("linux", "platforms", "platforms-py314"):
            runs = "\n".join(s.get("run", "") for s in wf["jobs"][job_name]["steps"])
            self.assertIn("ThreadPoolExecutor(max_workers=4)", runs, job_name)
            self.assertIn('doctor --help >/dev/null 2>&1', runs, job_name)
            self.assertIn('doctor --json', runs, job_name)

        linux_steps = wf["jobs"]["linux"]["steps"]
        scale_steps = [
            s for s in linux_steps
            if "measurement/scale.py --profile full --enforce-budgets" in s.get("run", "")
        ]
        self.assertEqual(len(scale_steps), 1)
        self.assertIn("workflow_dispatch", scale_steps[0].get("if", ""))
        self.assertIn("run_scale_benchmark", scale_steps[0].get("if", ""))

    def test_docs_and_changelog_unreleased_and_version_preservation(self):
        install_doc = (ROOT / "core/install.md").read_text(encoding="utf-8")
        updating_doc = (ROOT / "core/updating.md").read_text(encoding="utf-8")
        for needle in ("| `replace_link` |", "another Brain checkout", "brain doctor", "brain sync"):
            self.assertIn(needle, install_doc)
        for needle in ("new skills as `create_link`", "brain doctor", "brain sync"):
            self.assertIn(needle, updating_doc)

        m_readme = (ROOT / "measurement/README.md").read_text(encoding="utf-8")
        for needle in ("pilot/README.md", "retrieval.py", "scale.py"):
            self.assertIn(needle, m_readme)

        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [Unreleased]", changelog)
        self.assertIn("## [0.2.0] - 2026-12-22", changelog)
        unreleased = changelog.split("## [Unreleased]", 1)[1].split("## [0.2.0] - 2026-12-22", 1)[0]
        for subheading in ("### Added", "### Changed", "### Fixed"):
            self.assertIn(subheading, unreleased)

        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["version"], "0.2.0")
        self.assertEqual(plugin["version"], "0.2.0")
        self.assertEqual(market["metadata"]["version"], "0.2.0")
        self.assertEqual(market["plugins"][0]["version"], "0.2.0")


if __name__ == "__main__":
    unittest.main()
