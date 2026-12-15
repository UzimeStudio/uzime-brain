import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core/scripts"
sys.path.insert(0, str(SCRIPTS))

import config as config_mod  # noqa: E402
import index as index_mod  # noqa: E402
import links as links_mod  # noqa: E402
import lint as lint_mod  # noqa: E402
import refresh as refresh_mod  # noqa: E402
import review as review_mod  # noqa: E402
import sources as sources_mod  # noqa: E402


def run_script(name, *args, cwd=None):
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPTS / name), *map(str, args)],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def call_main(module, *args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = module.main([*map(str, args)])
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return types.SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())


def git(repo, *args):
    return subprocess.run(
        [
            "git", "-C", str(repo),
            "-c", "user.name=Fixture",
            "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()


def init_repo(path, files):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "--quiet", "--template=", str(path)], check=True)
    for rel, content in files.items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "--quiet", "-m", "baseline")
    return git(path, "rev-parse", "HEAD")


class CrossRepoAndMemoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_temp = tempfile.TemporaryDirectory()
        tpl_base = Path(cls._tpl_temp.name).resolve()
        cls._tpl_repos = tpl_base / "repos"
        cls._tpl_head_a = init_repo(cls._tpl_repos / "alpha", {"src/api.py": "v1\n", "src/extra.py": "e1\n"})
        cls._tpl_head_b = init_repo(cls._tpl_repos / "beta", {"src/client.py": "v1\n", "README.md": "readme\n"})
        cls._tpl_head_g = init_repo(cls._tpl_repos / "gamma", {"lib.py": "v1\n"})
        for obj in cls._tpl_repos.rglob(".git/objects/**/*"):
            if obj.is_file():
                os.chmod(obj, stat.S_IWRITE | stat.S_IREAD)

    @classmethod
    def tearDownClass(cls):
        cls._tpl_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repos = self.base / "repos"
        shutil.copytree(self._tpl_repos, self.repos)
        self.alpha = self.repos / "alpha"
        self.beta = self.repos / "beta"
        self.gamma = self.repos / "gamma"
        self.head_a = self._tpl_head_a
        self.head_b = self._tpl_head_b
        self.head_g = self._tpl_head_g
        self._tl_cache = {}

        self.vault = self.base / "vault"
        self.projects = self.vault / "projects"
        self.wisdom = self.vault / "wisdom"
        (self.projects / "alpha/compiled").mkdir(parents=True)
        (self.projects / "beta/compiled").mkdir(parents=True)
        self.wisdom.mkdir(parents=True)

        self.brain = self.vault / "brain.toml"
        self.brain.write_text(
            """schema_version = 2

[vault]
name = "Cross Repo Vault"
id = "cross-vault"

[preferences]
reading_language = "en"
reply_language = "en"
time_zone = "UTC"

[repos.alpha]
description = "Backend API"

[repos.beta]
description = "Frontend Client"

[repos.gamma]
description = "Shared Library"
""",
            encoding="utf-8",
        )
        self.machines_all = self.base / "machines-all.toml"
        self.machines_all.write_text(
            """schema_version = 1

[workspace]
project_root = "repos"

[repos.alpha]
path = "alpha"

[repos.beta]
path = "beta"

[repos.gamma]
path = "gamma"
""",
            encoding="utf-8",
        )
        self.machines_partial = self.base / "machines-partial.toml"
        self.machines_partial.write_text(
            """schema_version = 1

[workspace]
project_root = "repos"

[repos.alpha]
path = "alpha"
""",
            encoding="utf-8",
        )

    def write_contract(self, path=None, *, commit_a=None, commit_b=None, newline="\n", quote="", kind="compiled", extra=""):
        target = path or (self.projects / "alpha/compiled/Auth Contract.md")
        ca = self.head_a if commit_a is None else commit_a
        cb = self.head_b if commit_b is None else commit_b
        text = (
            f"---\n"
            f"title: Auth Contract\n"
            f"type: {kind}\n"
            f"sources:\n"
            f"  - repo: alpha\n"
            f"    paths:\n"
            f"      - src/api.py\n"
            f"    commit: {quote}{ca}{quote}\n"
            f"    verified_on: {quote}2026-11-01{quote}  \n"
            f"  - repo: beta\n"
            f"    paths: [src/client.py]\n"
            f"    commit: {quote}{cb}{quote}\n"
            f"    verified_on: {quote}2026-11-02{quote}\n"
            f"{extra}"
            f"---\n"
            f"# Auth Contract\n\nShared token schema.\n"
        ).replace("\n", newline)
        target.write_bytes(text.encode("utf-8"))
        return target

    def test_savepoint_and_unbacked_wisdom_skipped_while_backed_wisdom_is_checked(self):
        cfg = config_mod.load_config(self.brain, machines_path=self.machines_all)
        savepoint = self.projects / "alpha/Savepoint.md"
        savepoint.write_text("---\ntitle: Checkpoint\ntype: savepoint\n---\nPaused here.\n", encoding="utf-8")
        res, skipped = sources_mod.check_note(cfg, savepoint)
        self.assertIsNone(res)
        self.assertEqual(skipped["reason"], "savepoint note; no source-expiry rule")

        plain_wisdom = self.wisdom / "Rule.md"
        plain_wisdom.write_text("---\ntitle: Rule\ntype: wisdom\nvalidity: current\n---\nAlways check.\n", encoding="utf-8")
        res, skipped = sources_mod.check_note(cfg, plain_wisdom)
        self.assertIsNone(res)
        self.assertEqual(skipped["reason"], "wisdom note; no source-expiry rule")

        backed_single = self.wisdom / "Single.md"
        backed_single.write_text(
            f"---\ntitle: Single\ntype: wisdom\nrepo: alpha\nsource_paths: [src/api.py]\n"
            f"source_commit: {self.head_a}\nverified_on: 2026-11-01\n---\nBody.\n",
            encoding="utf-8",
        )
        backed_multi = self.write_contract(self.wisdom / "Multi.md", kind="wisdom")
        self.assertEqual(sources_mod.check_note(cfg, backed_single, toplevel_cache=self._tl_cache)[0]["state"], "no_tracked_source_change_detected")
        self.assertEqual(sources_mod.check_note(cfg, backed_multi, toplevel_cache=self._tl_cache)[0]["state"], "no_tracked_source_change_detected")

        (self.alpha / "src/api.py").write_text("v2\n", encoding="utf-8")
        self.assertEqual(sources_mod.check_note(cfg, backed_single, toplevel_cache=self._tl_cache)[0]["state"], "review_needed")
        self.assertEqual(sources_mod.check_note(cfg, backed_multi, toplevel_cache=self._tl_cache)[0]["state"], "review_needed")

    def test_unmapped_repo_never_reports_fresh_single_and_multi_repo(self):
        cfg_partial = config_mod.load_config(self.brain, machines_path=self.machines_partial)

        # Single-repo note referencing unmapped beta
        single_beta = self.projects / "beta/compiled/Client.md"
        single_beta.write_text(
            f"---\ntitle: Client\ntype: compiled\nrepo: beta\nsource_paths: [src/client.py]\n"
            f"source_commit: {self.head_b}\nverified_on: 2026-11-02\n---\nBody.\n",
            encoding="utf-8",
        )
        res_single, _ = sources_mod.check_note(cfg_partial, single_beta)
        self.assertEqual(res_single["state"], "cannot_verify")
        self.assertEqual(
            res_single["reasons"],
            ["repository 'beta' is declared in brain.toml but not mapped/cloned on this machine"],
        )

        # Cross-repo note: alpha clean, beta unmapped -> NEVER fresh!
        contract = self.write_contract()
        res_multi, _ = sources_mod.check_note(cfg_partial, contract)
        self.assertEqual(res_multi["state"], "cannot_verify")
        self.assertEqual(res_multi["repos"], ["alpha", "beta"])
        by_repo = {sub["repo"]: sub for sub in res_multi["sources"]}
        self.assertEqual(by_repo["alpha"]["state"], "no_tracked_source_change_detected")
        self.assertEqual(by_repo["beta"]["state"], "cannot_verify")
        self.assertIn("declared in brain.toml but not mapped/cloned on this machine", by_repo["beta"]["reasons"][0])

        # Cross-repo note: alpha changed, beta unmapped -> review_needed + note about beta
        (self.alpha / "src/api.py").write_text("v2\n", encoding="utf-8")
        res_mixed, _ = sources_mod.check_note(cfg_partial, contract)
        self.assertEqual(res_mixed["state"], "review_needed")
        self.assertEqual(len(res_mixed["reasons"]), 2)
        self.assertIn("beta", res_mixed["reasons"][1])
        self.assertEqual(res_mixed["affected_paths"], [{"repo": "alpha", "path": "src/api.py", "changes": ["unstaged"]}])

    def test_cross_repo_clean_partial_stale_and_validation_errors(self):
        cfg = config_mod.load_config(self.brain, machines_path=self.machines_all)
        contract = self.write_contract()
        clean, _ = sources_mod.check_note(cfg, contract, toplevel_cache=self._tl_cache)
        self.assertEqual(clean["state"], "no_tracked_source_change_detected")
        self.assertEqual(clean["repos"], ["alpha", "beta"])
        self.assertEqual(clean["affected_paths"], [])
        self.assertEqual(len(clean["sources"]), 2)
        self.assertEqual(clean["sources"][0]["head"], self.head_a)
        self.assertEqual(clean["sources"][1]["head"], self.head_b)

        # Partial staleness: commit in alpha, beta stays clean
        (self.alpha / "src/api.py").write_text("v2\n", encoding="utf-8")
        git(self.alpha, "commit", "--quiet", "-am", "update api")
        partial, _ = sources_mod.check_note(cfg, contract, toplevel_cache=self._tl_cache)
        self.assertEqual(partial["state"], "review_needed")
        self.assertEqual(partial["affected_paths"], [{"repo": "alpha", "path": "src/api.py", "changes": ["committed"]}])
        by_repo = {s["repo"]: s for s in partial["sources"]}
        self.assertEqual(by_repo["alpha"]["state"], "review_needed")
        self.assertEqual(by_repo["beta"]["state"], "no_tracked_source_change_detected")

        # Both changed: committed in alpha + unstaged in beta
        (self.beta / "src/client.py").write_text("v2\n", encoding="utf-8")
        both, _ = sources_mod.check_note(cfg, contract, toplevel_cache=self._tl_cache)
        self.assertEqual(
            both["affected_paths"],
            [
                {"repo": "alpha", "path": "src/api.py", "changes": ["committed"]},
                {"repo": "beta", "path": "src/client.py", "changes": ["unstaged"]},
            ],
        )

        # All-digit 40-char commit preserved as string
        digit_sha = "0123456789" * 4
        digit_note = self.write_contract(self.base / "digit.md", commit_a=digit_sha)
        digit_res, _ = sources_mod.check_note(cfg, digit_note)
        self.assertEqual(digit_res["sources"][0]["source_commit"], digit_sha)
        self.assertEqual(digit_res["sources"][0]["reasons"], ["baseline commit is unavailable in the mapped repository"])

        # Ambiguous mixing rejected
        mixed = self.write_contract(self.base / "mixed.md", extra="source_paths: [src/api.py]\n")
        mixed_res, _ = sources_mod.check_note(cfg, mixed)
        self.assertEqual(mixed_res["state"], "cannot_verify")
        self.assertIn("cannot mix", mixed_res["reasons"][0])

        mixed_commit = self.write_contract(self.base / "mixed_commit.md", extra=f"source_commit: {self.head_a}\n")
        self.assertEqual(sources_mod.check_note(cfg, mixed_commit)[0]["state"], "cannot_verify")

        # Duplicate repo rejected
        dup = self.base / "dup.md"
        dup.write_text(
            f"---\ntitle: Dup\ntype: compiled\nsources:\n"
            f"  - repo: alpha\n    paths: [src/api.py]\n    commit: {self.head_a}\n    verified_on: 2026-11-01\n"
            f"  - repo: alpha\n    paths: [src/extra.py]\n    commit: {self.head_a}\n    verified_on: 2026-11-01\n"
            f"---\n",
            encoding="utf-8",
        )
        dup_res, _ = sources_mod.check_note(cfg, dup)
        self.assertEqual(dup_res["state"], "cannot_verify")
        self.assertIn("duplicate repository", dup_res["reasons"][0])

        # Project card with sources rejected
        proj = self.write_contract(self.base / "proj.md", kind="project")
        proj_res, _ = sources_mod.check_note(cfg, proj)
        self.assertEqual(proj_res["state"], "cannot_verify")
        self.assertIn("project cards", proj_res["reasons"][0])

    def test_select_notes_repo_filter_matches_cross_repo_and_unmapped_repos(self):
        contract = self.write_contract()
        gamma_only = self.projects / "beta/compiled/Gamma.md"
        gamma_only.write_text(
            f"---\ntitle: Gamma\ntype: compiled\nsources:\n"
            f"  - repo: gamma\n    paths: [lib.py]\n    commit: {self.head_g}\n    verified_on: 2026-11-01\n---\n",
            encoding="utf-8",
        )
        cfg_all = config_mod.load_config(self.brain, machines_path=self.machines_all)
        for repo_id, expected in (("alpha", {contract.name}), ("beta", {contract.name}), ("gamma", {gamma_only.name})):
            selected = sources_mod._select_notes(cfg_all, [], self.projects, repo_id)
            self.assertEqual({p.name for p in selected}, expected, repo_id)
        in_proc = call_main(sources_mod, self.brain, "--machines", self.machines_all, "--projects", self.projects, "--repo", "alpha")
        self.assertEqual(in_proc.returncode, 0, in_proc.stderr)
        self.assertEqual({Path(r["note"]).name for r in json.loads(in_proc.stdout)["results"]}, {contract.name})

        # Real CLI subprocess smoke check: unmapped declared repo beta is selectable via --repo beta and reports cannot_verify (exit 1)
        unmapped_sel = run_script("sources.py", self.brain, "--machines", self.machines_partial, "--projects", self.projects, "--repo", "beta")
        self.assertEqual(unmapped_sel.returncode, 1, unmapped_sel.stderr)
        results = json.loads(unmapped_sel.stdout)["results"]
        self.assertEqual([Path(r["note"]).name for r in results], [contract.name])
        self.assertEqual(results[0]["state"], "cannot_verify")

        # Source-backed wisdom note under sibling wisdom/ is also scanned by --projects
        backed_w = self.wisdom / "CrossWisdom.md"
        backed_w.write_text(
            f"---\ntitle: CrossWisdom\ntype: wisdom\nrepo: alpha\nsource_paths: [src/api.py]\n"
            f"source_commit: {self.head_a}\nverified_on: 2026-11-01\n---\nBody.\n",
            encoding="utf-8",
        )
        with_w = call_main(sources_mod, self.brain, "--machines", self.machines_all, "--projects", self.projects, "--repo", "alpha")
        self.assertEqual(with_w.returncode, 0, with_w.stderr)
        self.assertEqual({Path(r["note"]).name for r in json.loads(with_w.stdout)["results"]}, {contract.name, "CrossWisdom.md"})
        backed_w.unlink()

    def test_finalize_repo_cache_invalidates_multi_repo_note_on_any_head_drift(self):
        cfg = config_mod.load_config(self.brain, machines_path=self.machines_all)
        contract = self.write_contract()
        alpha_only = self.projects / "alpha/compiled/AlphaOnly.md"
        alpha_only.write_text(
            f"---\ntitle: AlphaOnly\ntype: compiled\nrepo: alpha\nsource_paths: [src/api.py]\n"
            f"source_commit: {self.head_a}\nverified_on: 2026-11-01\n---\n",
            encoding="utf-8",
        )
        # First case: both clean, then beta moves mid-batch
        cache = {}
        res_contract, _ = sources_mod.check_note(cfg, contract, repo_cache=cache)
        res_alpha, _ = sources_mod.check_note(cfg, alpha_only, repo_cache=cache)
        self.assertEqual(res_contract["state"], "no_tracked_source_change_detected")
        (self.beta / "src/client.py").write_text("drifted\n", encoding="utf-8")
        git(self.beta, "commit", "--quiet", "-am", "mid-batch drift")
        sources_mod.finalize_repo_cache(cache, [res_contract, res_alpha])
        self.assertEqual(res_contract["state"], "cannot_verify")
        self.assertIn("HEAD changed during the check", res_contract["reasons"][0])
        self.assertEqual(res_contract["affected_paths"], [])
        beta_sub = next(s for s in res_contract["sources"] if s["repo"] == "beta")
        self.assertEqual(beta_sub["state"], "cannot_verify")
        self.assertNotIn("head", beta_sub)
        self.assertEqual(res_alpha["state"], "no_tracked_source_change_detected")

        # Second case: alpha is review_needed, beta drifts mid-batch -> still invalidated
        (self.alpha / "src/api.py").write_text("changed\n", encoding="utf-8")
        git(self.alpha, "commit", "--quiet", "-am", "alpha change")
        new_beta_head = git(self.beta, "rev-parse", "HEAD")
        contract2 = self.write_contract(self.base / "c2.md", commit_b=new_beta_head)
        cache2 = {}
        res_c2, _ = sources_mod.check_note(cfg, contract2, repo_cache=cache2)
        self.assertEqual(res_c2["state"], "review_needed")
        (self.beta / "README.md").write_text("drift2\n", encoding="utf-8")
        git(self.beta, "commit", "--quiet", "-am", "mid-batch drift 2")
        sources_mod.finalize_repo_cache(cache2, [res_c2])
        self.assertEqual(res_c2["state"], "cannot_verify")
        self.assertEqual(res_c2["affected_paths"], [])

    def test_refresh_multi_repo_one_repo_at_a_time_with_crlf_quotes_and_rollback(self):
        contract = self.write_contract(newline="\r\n", quote='"')
        (self.alpha / "src/api.py").write_text("v2\n", encoding="utf-8")
        git(self.alpha, "commit", "--quiet", "-am", "api v2")
        new_a = git(self.alpha, "rev-parse", "HEAD")

        before = hashlib.sha256(contract.read_bytes()).hexdigest()

        # Omitting --repo refuses cleanly
        no_repo = call_main(refresh_mod, self.brain, contract, "--machines", self.machines_all, "--inspected", "src/api.py", "--apply")
        self.assertEqual(no_repo.returncode, 1)
        self.assertIn("--repo", no_repo.stderr)
        self.assertEqual(hashlib.sha256(contract.read_bytes()).hexdigest(), before)

        # Unknown --repo refuses cleanly
        bad_repo = call_main(refresh_mod, self.brain, contract, "--machines", self.machines_all, "--repo", "gamma", "--inspected", "src/api.py", "--apply")
        self.assertEqual(bad_repo.returncode, 1)
        self.assertIn("not listed", bad_repo.stderr)

        # Clean repo returns nothing_to_refresh
        clean_beta = call_main(refresh_mod, self.brain, contract, "--machines", self.machines_all, "--repo", "beta", "--inspected", "src/client.py", "--apply")
        self.assertEqual(clean_beta.returncode, 0, clean_beta.stderr)
        self.assertEqual(json.loads(clean_beta.stdout)["status"], "nothing_to_refresh")

        # Refreshing --repo alpha succeeds even when beta is UNMAPPED on this machine!
        dry = call_main(refresh_mod, self.brain, contract, "--machines", self.machines_partial, "--repo", "alpha", "--inspected", "src/api.py", "--date", "2026-11-10")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertEqual(json.loads(dry.stdout)["status"], "would_refresh")
        self.assertEqual(hashlib.sha256(contract.read_bytes()).hexdigest(), before)

        # Real CLI subprocess smoke check on --apply
        applied = run_script("refresh.py", self.brain, contract, "--machines", self.machines_partial, "--repo", "alpha", "--inspected", "src/api.py", "--date", "2026-11-10", "--apply")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        payload = json.loads(applied.stdout)
        self.assertEqual((payload["status"], payload["applied"], payload["repo"]), ("refreshed", True, "alpha"))
        raw = contract.read_bytes()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertIn(f'commit: "{new_a}"\r\n'.encode(), raw)
        self.assertIn(b'verified_on: "2026-11-10"  \r\n', raw)
        # beta entry untouched
        self.assertIn(f'commit: "{self.head_b}"\r\n'.encode(), raw)
        self.assertIn(b'verified_on: "2026-11-02"\r\n', raw)

        # Full check confirms both clean now
        check_all = call_main(sources_mod, self.brain, "--machines", self.machines_all, contract)
        self.assertEqual(check_all.returncode, 0, check_all.stderr)

        # Refreshing unmapped beta is refused
        unmapped_ref = call_main(refresh_mod, self.brain, contract, "--machines", self.machines_partial, "--repo", "beta", "--inspected", "src/client.py", "--apply")
        self.assertEqual(unmapped_ref.returncode, 1)
        self.assertIn("cannot establish the comparison", unmapped_ref.stderr)

        # Alternate block layout (commit first, repo second, 0-indent) & rollback on failed confirmation
        (self.beta / "src/client.py").write_text("v2\n", encoding="utf-8")
        git(self.beta, "commit", "--quiet", "-am", "client v2")
        alt = self.base / "alt.md"
        alt.write_text(
            f"---\ntitle: Alt\ntype: compiled\nsources:\n"
            f"- commit: {self.head_b}\n  repo: beta\n  paths: [src/client.py]\n  verified_on: 2026-11-02\n"
            f"---\nBody.\n",
            encoding="utf-8",
        )
        orig_alt = alt.read_bytes()
        real_check = refresh_mod.check_note
        calls = []

        def fake_check(config, note):
            calls.append(1)
            r, s = real_check(config, note)
            if len(calls) > 1:
                r["sources"][0]["state"] = "review_needed"
            return r, s

        with patch.object(refresh_mod, "check_note", fake_check):
            rolled = call_main(
                refresh_mod, self.brain, alt,
                "--machines", self.machines_all, "--repo", "beta", "--inspected", "src/client.py", "--apply",
            )
        self.assertEqual(rolled.returncode, 1)
        self.assertIn("restored", rolled.stderr)
        self.assertEqual(alt.read_bytes(), orig_alt)

        # Flow-style sources entry refused cleanly without writing
        flow = self.base / "flow.md"
        flow.write_text(
            f"---\ntitle: Flow\ntype: compiled\nsources:\n"
            f"  - {{repo: beta, paths: [src/client.py], commit: {self.head_b}, verified_on: 2026-11-02}}\n---\n",
            encoding="utf-8",
        )
        flow_res = call_main(refresh_mod, self.brain, flow, "--machines", self.machines_all, "--repo", "beta", "--inspected", "src/client.py", "--apply")
        self.assertEqual(flow_res.returncode, 1)

    def test_lint_v2_metadata_cross_repo_unmapped_and_wisdom_flag(self):
        self.write_contract(
            extra=(
                "validity: current\n"
                "review_at: 2099-12-31\n"
                "supersedes: [Old Choice.md]\n"
                "aliases: [Token Contract]\n"
                "tags: [auth, api]\n"
            )
        )
        # Project card for unmapped beta with repo-file: deferred cleanly
        (self.projects / "beta/beta.md").write_text(
            "---\ntitle: Beta\ntype: project\nrepo: beta\ntask_source: repo-file:TODO.md\n---\nCard.\n",
            encoding="utf-8",
        )
        # Valid savepoint without repo
        (self.projects / "alpha/Checkpoint.md").write_text(
            "---\ntitle: Checkpoint\ntype: savepoint\n---\nState.\n",
            encoding="utf-8",
        )
        # Valid rejected wisdom note linking across to projects/beta/beta.md
        (self.wisdom / "Old Choice.md").write_text(
            "---\n"
            "title: Old Choice\n"
            "type: wisdom\n"
            "validity: rejected\n"
            "rejected_reason: Replaced by OAuth2 PKCE\n"
            "rejected_at: 2026-11-03\n"
            "tags: [auth]\n"
            "---\n"
            "See [Beta](../projects/beta/beta.md).\n",
            encoding="utf-8",
        )
        # Real CLI subprocess smoke check
        ok = run_script("lint.py", self.brain, self.projects, "--machines", self.machines_partial, "--wisdom", self.wisdom)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        report = json.loads(ok.stdout)
        self.assertEqual(report["findings"], [])
        self.assertNotIn("expired_review_at", report)
        self.assertNotIn("superseded_active", report)
        self.assertEqual({item["repo"] for item in report["unmapped"]}, {"beta"})

        # Bad metadata cases must all produce findings (exit 1)
        bad_cases = [
            ("bad validity", "validity: stale\n", "validity"),
            ("null validity", "validity: null\n", "validity"),
            ("rejected missing reason", "validity: rejected\nrejected_at: 2026-11-01\n", "rejected_reason"),
            ("rejected bad date quoted", "validity: rejected\nrejected_reason: nope\nrejected_at: '2026-02-30'\n", "rejected_at"),
            ("rejected bad date unquoted", "validity: rejected\nrejected_reason: nope\nrejected_at: 2026-02-30\n", "day"),
            ("current with rejected_reason", "validity: current\nrejected_reason: stray\n", "require validity"),
            ("bad review_at quoted", "review_at: '2026-02-30'\n", "review_at"),
            ("bad review_at unquoted", "review_at: 2026-02-30\n", "day"),
            ("bad review_at format", "review_at: '20261101'\n", "review_at"),
            ("datetime review_at", "review_at: 2026-11-01T10:00:00Z\n", "review_at"),
            ("empty supersedes str", "supersedes: '  '\n", "supersedes"),
            ("empty supersedes list", "supersedes: []\n", "supersedes"),
            ("bad supersedes item", "supersedes: ['ok', '']\n", "supersedes"),
            ("tags not a list", "tags: auth\n", "tags"),
            ("aliases empty item", "aliases: ['']\n", "aliases"),
            ("unknown type", "type: bogus\n", "type must be"),
        ]
        probe = self.wisdom / "Probe.md"
        cfg_partial = config_mod.load_config(self.brain, machines_path=self.machines_partial)
        shared_checked = {}
        for idx, (label, front, needle) in enumerate(bad_cases):
            with self.subTest(label=label):
                header = front if "type:" in front else "type: wisdom\n" + front
                probe.write_text(f"---\ntitle: Probe\n{header}---\nBody.\n", encoding="utf-8")
                if idx == 0:
                    bad = call_main(lint_mod, self.brain, self.projects, "--machines", self.machines_partial, "--wisdom", self.wisdom)
                    self.assertEqual(bad.returncode, 1, label)
                    reasons = [f["reason"] for f in json.loads(bad.stdout)["findings"]]
                else:
                    case_findings = []
                    lint_mod._lint_note(probe, "wisdom/Probe.md", cfg_partial, shared_checked, [], case_findings, [], require_repo=False)
                    reasons = [f["reason"] for f in case_findings]
                self.assertTrue(any(needle in r for r in reasons), (label, reasons))
        probe.unlink()

        # Broken link inside wisdom/ is caught
        broken_link = self.wisdom / "Broken.md"
        broken_link.write_text("---\ntitle: Broken\ntype: wisdom\n---\n[Missing](nope.md)\n", encoding="utf-8")
        bl_res = call_main(lint_mod, self.brain, self.projects, "--machines", self.machines_partial, "--wisdom", self.wisdom)
        self.assertEqual(bl_res.returncode, 1)
        self.assertTrue(any(f["note"] == "wisdom/Broken.md" for f in json.loads(bl_res.stdout)["findings"]))
        broken_link.unlink()

        # Missing --wisdom folder returns exit 2
        missing_w = call_main(lint_mod, self.brain, self.projects, "--machines", self.machines_partial, "--wisdom", self.base / "nope")
        self.assertEqual(missing_w.returncode, 2)

        # Checklist on unmapped project card is still caught
        (self.projects / "beta/beta.md").write_text(
            "---\ntitle: Beta\ntype: project\nrepo: beta\ntask_source: repo-file:TODO.md\n---\n- [ ] task\n",
            encoding="utf-8",
        )
        card_res = call_main(lint_mod, self.brain, self.projects, "--machines", self.machines_partial)
        self.assertEqual(card_res.returncode, 1)
        self.assertTrue(any("checklist" in f["reason"] for f in json.loads(card_res.stdout)["findings"]))

    def test_lint_requires_repo_for_source_backed_wisdom_and_checks_symmetric_links_and_junction_traversal(self):
        doc = self.projects / "alpha/compiled/Doc.md"
        doc.write_text(
            f"---\ntitle: Doc\ntype: compiled\nrepo: alpha\nsource_paths: [src/api.py]\n"
            f"source_commit: {self.head_a}\nverified_on: 2026-11-01\n---\n"
            f"See [Decision](../../../wisdom/Decision.md).\n",
            encoding="utf-8",
        )
        dec = self.wisdom / "Decision.md"
        dec.write_text(
            "---\ntitle: Decision\ntype: wisdom\nvalidity: current\n---\n"
            "See [Doc](../projects/alpha/compiled/Doc.md).\n",
            encoding="utf-8",
        )
        # Symmetric projects <-> wisdom cross-links pass BOTH with explicit --wisdom AND auto-discovered sibling wisdom/
        both = call_main(lint_mod, self.brain, self.projects, "--machines", self.machines_all, "--wisdom", self.wisdom)
        self.assertEqual(both.returncode, 0, both.stdout + both.stderr)
        self.assertEqual(json.loads(both.stdout)["findings"], [])

        auto_wisdom = call_main(lint_mod, self.brain, self.projects, "--machines", self.machines_all)
        self.assertEqual(auto_wisdom.returncode, 0, auto_wisdom.stdout + auto_wisdom.stderr)
        self.assertEqual(json.loads(auto_wisdom.stdout)["findings"], [])

        # Link escaping outside both projects/ and sibling wisdom/ is still flagged
        other_dir = self.vault / "other"
        other_dir.mkdir()
        (other_dir / "Outside.md").write_text("# Outside\n", encoding="utf-8")
        escape_note = self.projects / "alpha/compiled/Escape.md"
        escape_note.write_text(
            f"---\ntitle: Escape\ntype: compiled\nrepo: alpha\nsource_paths: [src/api.py]\n"
            f"source_commit: {self.head_a}\nverified_on: 2026-11-01\n---\n"
            f"See [Outside](../../../other/Outside.md).\n",
            encoding="utf-8",
        )
        escaped = call_main(lint_mod, self.brain, self.projects, "--machines", self.machines_all)
        self.assertEqual(escaped.returncode, 1)
        escape_note.unlink()

        # Source-backed wisdom note without repo MUST produce a finding (consistent with sources.py)
        backed_no_repo = self.wisdom / "BackedNoRepo.md"
        backed_no_repo.write_text(
            "---\ntitle: BackedNoRepo\ntype: wisdom\nsource_paths: [src/api.py]\n---\nBody.\n",
            encoding="utf-8",
        )
        bnr = call_main(lint_mod, self.brain, self.projects, "--machines", self.machines_all, "--wisdom", self.wisdom)
        self.assertEqual(bnr.returncode, 1)
        self.assertTrue(any("repo must be a non-empty string" in f["reason"] for f in json.loads(bnr.stdout)["findings"]))
        backed_no_repo.unlink()

        # Intermediate <link>/.. traversal MUST be rejected before collapsing ..
        tricky = self.wisdom / "Tricky.md"
        tricky.write_text(
            "---\ntitle: Tricky\ntype: wisdom\n---\n"
            "See [Doc](../link_mid/../projects/alpha/compiled/Doc.md).\n",
            encoding="utf-8",
        )
        link_mid = self.vault / "link_mid"
        if os.name == "nt":
            outside = self.base / "outside-target"
            outside.mkdir()
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link_mid), str(outside)], check=True, capture_output=True)
            self.addCleanup(lambda: link_mid.rmdir() if link_mid.exists() else None)
            junc_res = lint_mod.lint_projects(self.brain, self.projects, wisdom_path=self.wisdom, machines_path=self.machines_all)
            self.assertTrue(any(f["note"] == "wisdom/Tricky.md" for f in junc_res["findings"]), junc_res)
        else:
            link_mid.mkdir()
            real_is_link = lint_mod.is_link
            fake_is_link = lambda p: True if Path(p) == link_mid else real_is_link(p)
            with patch.object(lint_mod, "is_link", fake_is_link):
                mock_res = lint_mod.lint_projects(self.brain, self.projects, wisdom_path=self.wisdom, machines_path=self.machines_all)
            self.assertTrue(any(f["note"] == "wisdom/Tricky.md" for f in mock_res["findings"]), mock_res)
        tricky.unlink()

    def test_review_formats_cross_repo_notes_with_repo_prefix_and_no_private_paths(self):
        self.write_contract()
        (self.projects / "alpha/Savepoint.md").write_text("---\ntitle: SP\ntype: savepoint\n---\nHi.\n", encoding="utf-8")
        (self.alpha / "src/api.py").write_text("v2\n", encoding="utf-8")
        git(self.alpha, "commit", "--quiet", "-am", "change api")
        output = self.vault / "Pending review.md"
        res = run_script("review.py", self.brain, self.projects, output, "--machines", self.machines_partial)
        self.assertEqual(res.returncode, 0, res.stderr)
        summary = json.loads(res.stdout)
        self.assertEqual((summary["checked"], summary["skipped"], summary["review_needed"]), (1, 1, 1))
        text = output.read_text(encoding="utf-8")
        self.assertIn("`alpha:src/api.py` (committed)", text)
        self.assertIn(f"alpha: 2026-11-01 at `{self.head_a[:12]}`", text)
        self.assertIn(f"beta: 2026-11-02 at `{self.head_b[:12]}`", text)
        self.assertNotIn(str(self.base), text)
        self.assertEqual(links_mod.check_links(self.vault)["findings"], [])

    def test_note_repo_ids_lifecycle_supersedes_expired_review_at_and_index_attribution(self):
        # 1) note_repo_ids unit checks
        self.assertEqual(sources_mod.note_repo_ids({"repo": "alpha"}), {"alpha"})
        self.assertEqual(
            sources_mod.note_repo_ids({"sources": [{"repo": "alpha"}, {"repo": "beta"}]}),
            {"alpha", "beta"},
        )
        self.assertEqual(
            sources_mod.note_repo_ids(None, note_path=self.projects / "alpha/compiled/Broken.md", projects_root=self.projects),
            {"alpha"},
        )
        self.assertEqual(
            sources_mod.note_repo_ids(None, note_path=self.projects / "Loose.md", projects_root=self.projects),
            set(),
        )

        # 2) lint.py supersedes broken target, cycle detection, expired_review_at, and superseded_active
        (self.wisdom / "decisions").mkdir(parents=True, exist_ok=True)
        old_active = self.wisdom / "decisions/Old.md"
        old_active.write_text(
            "---\ntitle: Old Decision\ntype: wisdom\nvalidity: current\nreview_at: 2025-01-15\n---\nOld rule.\n",
            encoding="utf-8",
        )
        new_active = self.wisdom / "decisions/New.md"
        new_active.write_text(
            "---\ntitle: New Decision\ntype: wisdom\nvalidity: current\nreview_at: 2099-01-15\n"
            "supersedes: ['[[Old]]']\n---\nNew rule.\n",
            encoding="utf-8",
        )
        archived = self.wisdom / "decisions/Archived.md"
        archived.write_text(
            "---\ntitle: Archived\ntype: wisdom\nvalidity: rejected\nrejected_reason: Obsolete\n"
            "rejected_at: 2025-02-01\nreview_at: 2020-01-01\n---\nArchived.\n",
            encoding="utf-8",
        )
        clean_lifecycle = lint_mod.lint_projects(
            self.brain, self.projects, machines_path=self.machines_all, today="2026-12-09",
        )
        self.assertEqual(clean_lifecycle["findings"], [])
        self.assertEqual([item["note"] for item in clean_lifecycle["expired_review_at"]], ["wisdom/decisions/Old.md"])
        self.assertEqual(
            clean_lifecycle["superseded_active"],
            [{"note": "wisdom/decisions/Old.md", "superseded_by": ["wisdom/decisions/New.md"]}],
        )

        # Broken supersedes target & cycle produce findings
        dangling = self.wisdom / "decisions/Dangling.md"
        dangling.write_text(
            "---\ntitle: Dangling\ntype: wisdom\nsupersedes: MissingTarget.md\n---\nBody.\n",
            encoding="utf-8",
        )
        cyc_a = self.wisdom / "decisions/CycA.md"
        cyc_b = self.wisdom / "decisions/CycB.md"
        cyc_a.write_text("---\ntitle: CycA\ntype: wisdom\nsupersedes: CycB.md\n---\nA.\n", encoding="utf-8")
        cyc_b.write_text("---\ntitle: CycB\ntype: wisdom\nsupersedes: '[[CycA]]'\n---\nB.\n", encoding="utf-8")
        bad_lifecycle = lint_mod.lint_projects(
            self.brain, self.projects, machines_path=self.machines_all, today="2026-12-09",
        )
        reasons = [f["reason"] for f in bad_lifecycle["findings"]]
        self.assertTrue(any("MissingTarget.md" in r for r in reasons), reasons)
        self.assertTrue(any("supersedes cycle detected" in r for r in reasons), reasons)
        for p in (dangling, cyc_a, cyc_b):
            p.unlink()

        # 3) review.py auto-includes source-backed sibling wisdom + Scheduled review due table
        backed_wisdom = self.wisdom / "Backed.md"
        backed_wisdom.write_text(
            f"---\ntitle: Backed Wisdom\ntype: wisdom\nrepo: alpha\nsource_paths: [src/api.py]\n"
            f"source_commit: {self.head_a}\nverified_on: 2026-11-01\n---\nBacked.\n",
            encoding="utf-8",
        )
        (self.alpha / "src/api.py").write_text("v2\n", encoding="utf-8")
        queue = review_mod.queue_report(
            self.brain, self.projects, machines_path=self.machines_all, today="2026-12-09",
        )
        self.assertEqual(queue["review_needed"], 1)
        self.assertEqual(Path(queue["pending"][0]["note"]).name, "Backed.md")
        self.assertEqual([Path(x["note"]).name for x in queue["expired_review_at"]], ["Old.md"])

        pending_md = self.vault / "Pending review.md"
        rep_summary = review_mod.write_report(
            self.brain, self.projects, pending_md, machines_path=self.machines_all, today="2026-12-09",
        )
        self.assertEqual(rep_summary["expired_review_at"], 1)
        rep_text = pending_md.read_text(encoding="utf-8")
        self.assertIn("Backed", rep_text)
        self.assertIn("## Scheduled review due", rep_text)
        self.assertIn("(wisdom/decisions/Old.md)", rep_text)
        self.assertEqual(links_mod.check_links(self.vault)["findings"], [])

        # 4) index.py recursive scanning, cross-repo sources: attribution (including projects/contracts/), and ## Wisdom
        for rid in ("alpha", "beta", "gamma"):
            (self.projects / rid).mkdir(parents=True, exist_ok=True)
            (self.projects / f"{rid}/{rid}.md").write_text(
                f"---\ntitle: {rid.title()}\ntype: project\nrepo: {rid}\n"
                f"source_paths: []\nsource_commit: null\nverified_on: null\n---\nCard.\n",
                encoding="utf-8",
            )
        (self.projects / "alpha/compiled/sub").mkdir(parents=True, exist_ok=True)
        (self.projects / "alpha/compiled/sub/Nested.md").write_text(
            f"---\ntitle: Nested\ntype: compiled\nrepo: alpha\nsource_paths: [src/extra.py]\n"
            f"source_commit: {self.head_a}\nverified_on: 2026-10-10\n---\nNested.\n",
            encoding="utf-8",
        )
        (self.projects / "alpha/notes/sub").mkdir(parents=True, exist_ok=True)
        (self.projects / "alpha/notes/sub/Idea.md").write_text(
            "---\ntitle: Idea\ntype: written\nrepo: alpha\n---\nIdea.\n",
            encoding="utf-8",
        )
        # Cross-repo contract inside alpha/compiled/ referencing alpha + beta (alpha is dirty!)
        self.write_contract()
        # Cross-repo contract inside shared projects/contracts/ referencing beta + gamma (both clean!)
        (self.projects / "contracts").mkdir(exist_ok=True)
        (self.projects / "contracts/BetaGamma.md").write_text(
            f"---\ntitle: BetaGamma\ntype: compiled\nsources:\n"
            f"  - repo: beta\n    paths: [src/client.py]\n    commit: {self.head_b}\n    verified_on: 2026-09-01\n"
            f"  - repo: gamma\n    paths: [lib.py]\n    commit: {self.head_g}\n    verified_on: 2026-09-05\n"
            f"---\nShared.\n",
            encoding="utf-8",
        )
        projects_md = self.vault / "Projects.md"
        idx_summary = index_mod.write_index(self.brain, self.projects, projects_md, machines_path=self.machines_all)
        self.assertEqual(idx_summary["projects"], 3)
        self.assertEqual(idx_summary["imported"], 3)
        # Auth Contract.md is checked ONCE overall + stale Backed.md in wisdom/ -> 2 unique review_needed notes across vault
        self.assertEqual(idx_summary["review_needed"], 2)
        self.assertEqual(
            idx_summary["wisdom"],
            {"total": 4, "current": 3, "rejected": 1, "expired_review_at": 1, "review_needed": 1, "cannot_verify": 0},
        )
        page = projects_md.read_text(encoding="utf-8")
        # alpha has Nested.md + Auth Contract.md = 2 compiled, 1 written, 1 changed
        self.assertIn("| [alpha](projects/alpha/alpha.md) | 2 | 1 | 2026-10-10 | 1 changed |", page)
        # beta has Auth Contract.md + BetaGamma.md = 2 compiled, 0 written, oldest 2026-09-01, 1 changed
        self.assertIn("| [beta](projects/beta/beta.md) | 2 | 0 | 2026-09-01 | 1 changed |", page)
        # gamma has BetaGamma.md = 1 compiled, 0 written, oldest 2026-09-01, 0 changed
        self.assertIn("| [gamma](projects/gamma/gamma.md) | 1 | 0 | 2026-09-01 | 0 changed |", page)
        self.assertIn("## Wisdom", page)
        self.assertIn("4 total (3 active, 1 archived, 1 due for scheduled review)", page)
        self.assertEqual(links_mod.check_links(self.vault)["findings"], [])


if __name__ == "__main__":
    unittest.main()
