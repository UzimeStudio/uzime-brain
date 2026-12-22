import contextlib
import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

import _common  # noqa: E402
import savepoint  # noqa: E402
from _common import run_git  # noqa: E402
from _platform import skip_without_symlinks  # noqa: E402


def git(repo, *args):
    res = run_git(repo, *args, strip_all_git=True, check=True)
    return res.stdout.strip()


def init_repo(path, *, initial_commit=True):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-b", "main")
    git(path, "config", "user.name", "Test User")
    git(path, "config", "user.email", "test@example.com")
    if initial_commit:
        (path / "app.py").write_text("x = 1\n", encoding="utf-8")
        git(path, "add", "app.py")
        git(path, "commit", "-m", "init")
        return git(path, "rev-parse", "HEAD")
    return None


def commit_file(repo, rel, content, message):
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(repo, "add", rel)
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def write_vault_toml(vault_dir, project_root, repos):
    vault_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        "schema_version = 1",
        "",
        "[workspace]",
        f"project_root = {json.dumps(str(project_root))}",
        "",
        "[preferences]",
        'reading_language = "en"',
        'reply_language = "en"',
        'time_zone = "UTC"',
        "",
    ]
    for repo_id, repo_path in repos.items():
        lines.extend([f"[repos.{repo_id}]", f"path = {json.dumps(str(repo_path))}", ""])
    cfg = vault_dir / "vault.toml"
    cfg.write_text("\n".join(lines), encoding="utf-8")
    return cfg


def write_savepoint(path, fields, body="# Notes\n\nNext step here.\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    fm_lines = ["---", *(f"{key}: {value}" for key, value in fields.items()), "---"]
    path.write_text("\n".join(fm_lines) + "\n\n" + body, encoding="utf-8")


class SavepointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tpl_tmp.cleanup)
        tpl_base = Path(cls._tpl_tmp.name).resolve()

        cls._tpl_single = tpl_base / "single"
        cls._tpl_head = init_repo(cls._tpl_single, initial_commit=True)

        cls._tpl_unborn = tpl_base / "unborn"
        init_repo(cls._tpl_unborn, initial_commit=False)

        cls._tpl_chain = tpl_base / "chain"
        c0 = init_repo(cls._tpl_chain, initial_commit=True)
        commits = [c0]
        for i in range(1, 6):
            commits.append(commit_file(cls._tpl_chain, "app.py", f"x = {i + 1}\n", f"step {i}"))
        cls._tpl_chain_commits = tuple(commits)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()

    def tearDown(self):
        self.tmp.cleanup()

    def _clone_single(self, dst: Path) -> str:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self._tpl_single, dst)
        return self._tpl_head

    def _clone_chain(self, dst: Path) -> tuple[str, ...]:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(self._tpl_chain, dst)
        return self._tpl_chain_commits

    def test_vault_mode_exact_match_and_subdir_and_brief(self):
        repo = self.base / "repos" / "alpha"
        commits = self._clone_chain(repo)
        head = commits[-1]
        sub = repo / "pkg"
        sub.mkdir()
        vault = self.base / "vault"
        cfg = write_vault_toml(vault, self.base / "repos", {"alpha": repo})
        sp_dir = vault / "projects" / "alpha" / "savepoints"
        write_savepoint(
            sp_dir / "2026-12-06-earlier.md",
            {"type": "savepoint", "title": '"Earlier"', "repo": "alpha", "branch": "main", "head": head, "mode": "pause", "created": "2026-12-06T09:00:00Z"},
        )
        write_savepoint(
            sp_dir / "2026-12-07-later.md",
            {
                "type": "savepoint",
                "title": '"Later handoff"',
                "repo": "alpha",
                "branch": "main",
                "head": head,
                "folder": json.dumps(str(repo)),
                "client": "codex",
                "mode": "next",
                "created": "2026-12-07T08:00:00Z",
                "updated": "2026-12-07T11:30:00Z",
                "next_goal": '"Implement retry budget"',
            },
        )
        status = savepoint.get_savepoint_status(sub, config_path=cfg)
        self.assertEqual(status["storage_mode"], "vault")
        self.assertEqual(status["repo_id"], "alpha")
        self.assertEqual(status["repo_match"], "exact")
        self.assertEqual(Path(status["storage_dir"]), sp_dir)
        self.assertFalse(status["git"]["is_worktree"])
        self.assertEqual(len(status["git"]["recent_commits"]), 5)
        self.assertEqual(status["savepoint_count"], 2)
        self.assertEqual(status["latest_savepoint"]["filename"], "2026-12-07-later.md")
        self.assertEqual(status["latest_savepoint"]["title"], "Later handoff")
        self.assertEqual(status["latest_savepoint"]["client"], "codex")
        self.assertEqual(status["latest_savepoint"]["mode"], "next")
        self.assertEqual(status["latest_savepoint"]["next_goal"], "Implement retry budget")
        self.assertEqual(status["commit_gap"], 0)
        self.assertEqual(status["ancestry"], "same")
        self.assertFalse(status["folder_mismatch"])
        self.assertFalse(status["branch_mismatch"])
        self.assertFalse(status["head_mismatch"])
        self.assertEqual(status["mismatches"], [])

        brief = savepoint.get_savepoint_status(repo, vault_path=vault, brief=True)
        self.assertEqual(len(brief["git"]["recent_commits"]), 3)

    def test_linked_git_worktree_matches_vault_repo_and_flags_folder_mismatch(self):
        repo = self.base / "repos" / "main-repo"
        head = self._clone_single(repo)
        wt = self.base / "worktrees" / "wt-auth"
        git(repo, "worktree", "add", "-b", "feat/auth", str(wt), "HEAD")
        vault = self.base / "vault"
        cfg = write_vault_toml(vault, self.base / "repos", {"service": repo})
        sp_dir = vault / "projects" / "service" / "savepoints"
        write_savepoint(
            sp_dir / "2026-12-07-pause.md",
            {
                "type": "savepoint",
                "repo": "service",
                "branch": "main",
                "head": head,
                "folder": json.dumps(str(repo)),
                "mode": "pause",
                "created": "2026-12-07T10:00:00Z",
            },
        )
        status = savepoint.get_savepoint_status(wt, config_path=cfg)
        self.assertEqual(status["storage_mode"], "vault")
        self.assertEqual(status["repo_id"], "service")
        self.assertEqual(status["repo_match"], "worktree")
        self.assertTrue(status["git"]["is_worktree"])
        self.assertEqual(Path(status["storage_dir"]), sp_dir)
        self.assertTrue(status["folder_mismatch"])
        self.assertTrue(status["branch_mismatch"])
        self.assertFalse(status["head_mismatch"])
        self.assertEqual(status["commit_gap"], 0)
        self.assertEqual(len(status["mismatches"]), 2)
        git(repo, "worktree", "remove", "--force", str(wt))

    def test_git_path_fallback_for_older_git(self):
        repo = self.base / "legacy"
        self._clone_single(repo)
        real_run_git = savepoint.run_git

        def fake_run_git(repo_dir, *args, **kwargs):
            if "--path-format=absolute" in args:
                return subprocess.CompletedProcess(["git"], 129, stdout="", stderr="unknown option")
            return real_run_git(repo_dir, *args, **kwargs)

        with mock.patch.object(savepoint, "run_git", side_effect=fake_run_git):
            common = savepoint._git_path(repo, "--git-common-dir")
        self.assertEqual(common, (repo / ".git").resolve())

    def test_future_load_config_machines_path_compat_and_brain_toml_priority(self):
        repo = self.base / "app"
        self._clone_single(repo)
        vault = self.base / "vault"
        write_vault_toml(vault, self.base, {"old": self.base / "missing"})
        brain_toml = vault / "brain.toml"
        brain_toml.write_text("schema_version = 2\n", encoding="utf-8")
        machines = self.base / "machines.toml"
        machines.write_text("schema_version = 1\n", encoding="utf-8")
        seen = {}

        def fake_load_config(path, *, machines_path=None):
            seen["path"] = path
            seen["machines_path"] = machines_path
            return {"vault_root": vault, "repos": {"app": repo}, "preferences": {}, "project_root": None}

        with mock.patch.object(savepoint.brain_config, "load_config", fake_load_config):
            status = savepoint.get_savepoint_status(repo, vault_path=vault, machines_path=machines)
        self.assertEqual(seen["path"], brain_toml.resolve())
        self.assertEqual(seen["machines_path"], machines)
        self.assertEqual(status["storage_mode"], "vault")
        self.assertEqual(status["repo_id"], "app")

    def test_zero_flag_savepoint_auto_discovers_vault_via_machines_toml(self):
        repo = self.base / "repos" / "alpha"
        head = self._clone_single(repo)
        vault = self.base / "independent-vault"
        vault.mkdir(parents=True)
        (vault / "brain.toml").write_text(
            'schema_version = 2\n\n[vault]\nname = "Ind"\nid = "ind"\n\n'
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n\n'
            '[repos.alpha]\ndescription = "Alpha"\n',
            encoding="utf-8",
        )
        machines = self.base / "home" / ".config" / "uzime-brain" / "machines.toml"
        machines.parent.mkdir(parents=True)
        machines.write_text(
            f'schema_version = 1\ndefault_vault = {json.dumps(vault.as_posix())}\n\n'
            f'[repos.alpha]\npath = {json.dumps(repo.as_posix())}\n',
            encoding="utf-8",
        )
        write_savepoint(
            vault / "projects" / "alpha" / "savepoints" / "2026-12-07-auto.md",
            {"type": "savepoint", "title": '"Auto"', "repo": "alpha", "branch": "main", "head": head},
        )
        with mock.patch.dict(os.environ, {"UZIME_BRAIN_MACHINES": str(machines)}, clear=False):
            status = savepoint.get_savepoint_status(repo)
        self.assertEqual(status["storage_mode"], "vault")
        self.assertEqual(status["repo_id"], "alpha")
        self.assertEqual(status["latest_savepoint"]["filename"], "2026-12-07-auto.md")

    def test_standalone_mode_and_init_local_preview_vs_apply(self):
        repo = self.base / "solo"
        self._clone_single(repo)
        status = savepoint.get_savepoint_status(repo)
        self.assertEqual(status["storage_mode"], "standalone")
        self.assertIsNone(status["repo_id"])
        self.assertEqual(Path(status["storage_dir"]), repo / ".brain-local" / "savepoints")
        self.assertIsNone(status["latest_savepoint"])
        self.assertEqual(status["stale_notes"]["state"], "not_applicable")

        preview = savepoint.init_local(repo, apply=False)
        self.assertEqual(preview["status"], "preview")
        self.assertFalse(preview["applied"])
        self.assertFalse((repo / ".brain-local").exists())
        self.assertEqual(len(preview["actions"]), 2)

        applied = savepoint.init_local(repo, apply=True)
        self.assertEqual(applied["status"], "applied")
        self.assertTrue(applied["applied"])
        self.assertTrue((repo / ".brain-local" / "savepoints").is_dir())
        self.assertEqual((repo / ".brain-local" / ".gitignore").read_bytes(), b"*\n")

        again = savepoint.init_local(repo, apply=True)
        self.assertEqual(again["actions"], [])

        write_savepoint(repo / ".brain-local" / "savepoints" / "2026-12-07-note.md", {"type": "savepoint", "mode": "pause"})
        after = savepoint.get_savepoint_status(repo)
        self.assertEqual(after["git"]["untracked"], 0)
        self.assertEqual(after["latest_savepoint"]["filename"], "2026-12-07-note.md")

    def test_dirty_counts_detached_head_and_unborn_repo(self):
        unborn = self.base / "unborn"
        shutil.copytree(self._tpl_unborn, unborn)
        u_status = savepoint.get_savepoint_status(unborn)
        self.assertIsNone(u_status["git"]["head"])
        self.assertEqual(u_status["git"]["recent_commits"], [])
        self.assertEqual(u_status["git"]["branch"], "main")

        repo = self.base / "dirty"
        head = self._clone_single(repo)
        commit_file(repo, "old.txt", "rename me\n", "add old")
        git(repo, "mv", "old.txt", "new.txt")
        (repo / "app.py").write_text("x = 99\n", encoding="utf-8")
        (repo / "extra.txt").write_text("hi\n", encoding="utf-8")
        status = savepoint.get_savepoint_status(repo)
        self.assertEqual(status["git"]["dirty_staged"], 1)
        self.assertEqual(status["git"]["dirty_unstaged"], 1)
        self.assertEqual(status["git"]["untracked"], 1)

        git(repo, "checkout", "--detach", head)
        det = savepoint.get_savepoint_status(repo)
        self.assertEqual(det["git"]["branch"], "HEAD")

    def test_commit_gap_ahead_behind_diverged_and_unknown_commit(self):
        repo = self.base / "drift"
        commits = self._clone_chain(repo)
        c0, c1, c2, c3 = commits[0], commits[1], commits[2], commits[3]
        git(repo, "checkout", "-q", "-B", "main", c3)
        sp_file = repo / ".brain-local" / "savepoints" / "2026-12-07-check.md"

        write_savepoint(sp_file, {"type": "savepoint", "branch": "main", "head": c3[:7], "mode": "pause"})
        s_same = savepoint.get_savepoint_status(repo)
        self.assertEqual(s_same["ancestry"], "same")
        self.assertEqual(s_same["commit_gap"], 0)
        self.assertFalse(s_same["head_mismatch"])

        write_savepoint(sp_file, {"type": "savepoint", "branch": "main", "head": c0, "mode": "pause"})
        s_ahead = savepoint.get_savepoint_status(repo)
        self.assertEqual(s_ahead["ancestry"], "ahead")
        self.assertEqual(s_ahead["commit_gap"], 3)
        self.assertTrue(s_ahead["head_mismatch"])
        self.assertTrue(any("3 commit(s) ahead" in m for m in s_ahead["mismatches"]))

        git(repo, "checkout", "-q", c1)
        write_savepoint(sp_file, {"type": "savepoint", "branch": "HEAD", "head": c3, "mode": "pause"})
        s_behind = savepoint.get_savepoint_status(repo)
        self.assertEqual(s_behind["ancestry"], "behind")
        self.assertIsNone(s_behind["commit_gap"])
        self.assertTrue(s_behind["head_mismatch"])
        self.assertTrue(any("2 commit(s) behind" in m for m in s_behind["mismatches"]))

        git(repo, "checkout", "-q", "-b", "side", c1)
        commit_file(repo, "side.txt", "s\n", "side commit")
        write_savepoint(sp_file, {"type": "savepoint", "branch": "side", "head": c2, "mode": "pause"})
        s_div = savepoint.get_savepoint_status(repo)
        self.assertEqual(s_div["ancestry"], "diverged")
        self.assertIsNone(s_div["commit_gap"])
        self.assertTrue(s_div["head_mismatch"])

        for bad_head in ("deadbeef" * 5, "--all"):
            write_savepoint(sp_file, {"type": "savepoint", "branch": "side", "head": bad_head, "mode": "pause"})
            s_unk = savepoint.get_savepoint_status(repo)
            self.assertEqual(s_unk["ancestry"], "unknown_commit")
            self.assertIsNone(s_unk["commit_gap"])
            self.assertTrue(s_unk["head_mismatch"])

    def test_folder_mismatch_windows_normalization(self):
        repo = self.base / "norm"
        head = self._clone_single(repo)
        sp_file = repo / ".brain-local" / "savepoints" / "2026-12-07-win.md"
        write_savepoint(sp_file, {"type": "savepoint", "branch": "main", "head": head, "folder": json.dumps(repo.as_posix())})
        same = savepoint.get_savepoint_status(repo)
        self.assertFalse(same["folder_mismatch"])

        write_savepoint(sp_file, {"type": "savepoint", "branch": "main", "head": head, "folder": '"/other/machine/repo"'})
        diff = savepoint.get_savepoint_status(repo)
        self.assertTrue(diff["folder_mismatch"])
        self.assertTrue(any("folder mismatch" in m for m in diff["mismatches"]))

    @skip_without_symlinks
    def test_symlink_savepoint_and_storage_dir_rejected(self):
        repo = self.base / "sym"
        head = self._clone_single(repo)
        outside = self.base / "outside.md"
        write_savepoint(outside, {"type": "savepoint", "title": '"Escape"', "branch": "main", "head": head})
        sp_dir = repo / ".brain-local" / "savepoints"
        sp_dir.mkdir(parents=True)
        real_sp = sp_dir / "2026-12-06-real.md"
        write_savepoint(real_sp, {"type": "savepoint", "title": '"Real"', "branch": "main", "head": head})
        link_sp = sp_dir / "2026-12-07-link.md"
        link_sp.symlink_to(outside)

        status = savepoint.get_savepoint_status(repo)
        self.assertEqual(status["latest_savepoint"]["title"], "Real")
        self.assertEqual(len(status["rejected_symlinks"]), 1)
        self.assertTrue(any("rejected symlink" in m for m in status["mismatches"]))

        repo2 = self.base / "sym2"
        self._clone_single(repo2)
        ext_dir = self.base / "ext-local"
        ext_dir.mkdir()
        (repo2 / ".brain-local").symlink_to(ext_dir, target_is_directory=True)
        with self.assertRaises(ValueError):
            savepoint.draft_path(repo2, "demo")
        with self.assertRaises(ValueError):
            savepoint.init_local(repo2, apply=False)
        with self.assertRaises(ValueError):
            savepoint.init_local(repo2, apply=True)

    def test_symlink_rejection_logic_without_os_privilege(self):
        repo = self.base / "sym-mock"
        head = self._clone_single(repo)
        sp_dir = repo / ".brain-local" / "savepoints"
        sp_dir.mkdir(parents=True)
        good = sp_dir / "2026-12-06-good.md"
        evil = sp_dir / "2026-12-07-evil.md"
        write_savepoint(good, {"type": "savepoint", "title": '"Good"', "branch": "main", "head": head})
        write_savepoint(evil, {"type": "savepoint", "title": '"Evil"', "branch": "main", "head": head})

        with mock.patch.object(savepoint, "is_link", side_effect=lambda p: Path(p) == evil):
            status = savepoint.get_savepoint_status(repo)
        self.assertEqual(status["latest_savepoint"]["title"], "Good")
        self.assertEqual(status["rejected_symlinks"], [str(evil)])

        with mock.patch.object(savepoint, "is_link", side_effect=lambda p: Path(p) == repo / ".brain-local"), \
             mock.patch.object(_common, "is_link", side_effect=lambda p: Path(p) == repo / ".brain-local"):
            st_anc = savepoint.get_savepoint_status(repo)
            self.assertIsNone(st_anc["latest_savepoint"])
            self.assertEqual(st_anc["rejected_symlinks"], [str(repo / ".brain-local")])
            with self.assertRaises(ValueError):
                savepoint.init_local(repo, apply=False)
            with self.assertRaises(ValueError):
                savepoint.draft_path(repo, "task")

    @unittest.skipUnless(os.name == "nt", "NTFS directory junctions are Windows-specific")
    def test_windows_junction_storage_dir_rejected(self):
        repo = self.base / "junc"
        head = self._clone_single(repo)
        outside = self.base / "outside-local"
        write_savepoint(outside / "savepoints" / "2026-12-07-escape.md", {"type": "savepoint", "title": '"Escape"', "branch": "main", "head": head})
        link = repo / ".brain-local"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True, text=True, check=True)
        try:
            status = savepoint.get_savepoint_status(repo)
            self.assertIsNone(status["latest_savepoint"])
            self.assertEqual(len(status["rejected_symlinks"]), 1)
            self.assertTrue(any("rejected symlink" in m for m in status["mismatches"]))
            with self.assertRaises(ValueError):
                savepoint.draft_path(repo, "demo")
            with self.assertRaises(ValueError):
                savepoint.init_local(repo, apply=False)
            with self.assertRaises(ValueError):
                savepoint.init_local(repo, apply=True)
        finally:
            subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True, text=True, check=False)

        repo_empty = self.base / "junc-empty"
        self._clone_single(repo_empty)
        outside_empty = self.base / "outside-empty"
        outside_empty.mkdir()
        link_empty = repo_empty / ".brain-local"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link_empty), str(outside_empty)], capture_output=True, text=True, check=True)
        try:
            st_empty = savepoint.get_savepoint_status(repo_empty)
            self.assertIsNone(st_empty["latest_savepoint"])
            self.assertEqual(st_empty["rejected_symlinks"], [str(link_empty)])
            self.assertTrue(any("rejected symlink" in m for m in st_empty["mismatches"]))
        finally:
            subprocess.run(["cmd", "/c", "rmdir", str(link_empty)], capture_output=True, text=True, check=False)

    def test_quoted_scalars_with_trailing_comments_no_false_drift(self):
        repo = self.base / "comments"
        head = self._clone_single(repo)
        sp_file = repo / ".brain-local" / "savepoints" / "2026-12-07-quoted.md"
        write_savepoint(
            sp_file,
            {
                "type": "savepoint",
                "title": '"Fix #42 bug"  # trailing note',
                "repo": "'comments' # single quoted",
                "branch": '"main" # default',
                "head": f'"{head}" # tip',
                "folder": f"{json.dumps(str(repo))} # local",
                "client": "'claude-code''s' # escaped quote + comment",
                "mode": '"next" # handoff',
                "created": '"2026-12-07T10:00:00Z" # utc',
                "next_goal": '"finish tests" # required when mode is next',
            },
        )
        status = savepoint.get_savepoint_status(repo)
        sp = status["latest_savepoint"]
        self.assertEqual(sp["title"], "Fix #42 bug")
        self.assertEqual(sp["repo"], "comments")
        self.assertEqual(sp["branch"], "main")
        self.assertEqual(sp["head"], head)
        self.assertEqual(sp["folder"], str(repo))
        self.assertEqual(sp["client"], "claude-code's")
        self.assertEqual(sp["mode"], "next")
        self.assertEqual(sp["next_goal"], "finish tests")
        self.assertEqual(status["ancestry"], "same")
        self.assertEqual(status["commit_gap"], 0)
        self.assertFalse(status["folder_mismatch"])
        self.assertFalse(status["branch_mismatch"])
        self.assertFalse(status["head_mismatch"])
        self.assertEqual(status["mismatches"], [])

    def test_mixed_timezone_and_non_iso_savepoint_sorting(self):
        repo = self.base / "tz"
        head = self._clone_single(repo)
        sp_dir = repo / ".brain-local" / "savepoints"
        write_savepoint(
            sp_dir / "2026-12-07-older-istanbul.md",
            {"type": "savepoint", "title": '"Istanbul 08:00Z"', "branch": "main", "head": head, "created": "2026-12-07T11:00:00+03:00"},
        )
        write_savepoint(
            sp_dir / "2026-12-07-newer-utc.md",
            {"type": "savepoint", "title": '"UTC 09:30Z"', "branch": "main", "head": head, "created": "2026-12-07T09:30:00Z"},
        )
        write_savepoint(
            sp_dir / "undated-note.md",
            {"type": "savepoint", "title": '"Non-ISO"', "branch": "main", "head": head, "created": "yesterday"},
        )
        status = savepoint.get_savepoint_status(repo)
        self.assertEqual(status["latest_savepoint"]["filename"], "2026-12-07-newer-utc.md")
        self.assertEqual(status["latest_savepoint"]["title"], "UTC 09:30Z")

    def test_stale_notes_detects_duplicate_keys_unclosed_yaml_project_cards_and_wisdom(self):
        repo = self.base / "dup"
        commits = self._clone_chain(repo)
        c0, c1 = commits[0], commits[1]
        git(repo, "checkout", "-q", "-B", "main", c1)
        vault = self.base / "vault"
        cfg = write_vault_toml(vault, self.base, {"dup": repo})
        proj = vault / "projects" / "dup"
        (proj / "compiled").mkdir(parents=True)
        (vault / "wisdom").mkdir(parents=True)

        # 1. Duplicate YAML key -> cannot_verify
        (proj / "compiled" / "dup-type.md").write_text(
            f"---\ntype: compiled\ntype: written\nrepo: dup\nsource_paths: [app.py]\nsource_commit: {c1}\nverified_on: 2026-12-07\n---\n\nBody.\n",
            encoding="utf-8",
        )
        # 2. Unclosed YAML frontmatter (#256 #10a) -> cannot_verify
        (proj / "compiled" / "unclosed.md").write_text(
            "---\ntitle: Broken\ntype: compiled\nrepo: dup\n",
            encoding="utf-8",
        )
        # 3. Source-backed project card (#256 #10b) -> review_needed
        (proj / "dup.md").write_text(
            f"---\ntitle: Dup Card\ntype: project\nrepo: dup\nsource_paths: [app.py]\nsource_commit: {c0}\nverified_on: 2026-12-06\n---\n\n# Dup\n",
            encoding="utf-8",
        )
        # 4. Source-backed wisdom note (#256 #9) -> review_needed
        (vault / "wisdom" / "rule.md").write_text(
            f"---\ntitle: Wisdom Rule\ntype: wisdom\nrepo: dup\nsource_paths: [app.py]\nsource_commit: {c0}\nverified_on: 2026-12-06\n---\n\nRule.\n",
            encoding="utf-8",
        )
        # 5. Unbacked wisdom note -> ignored
        (vault / "wisdom" / "unbacked.md").write_text(
            "---\ntitle: General\ntype: wisdom\n---\n\nGeneral.\n",
            encoding="utf-8",
        )

        status = savepoint.get_savepoint_status(repo, config_path=cfg)
        stale = status["stale_notes"]
        self.assertEqual(stale["state"], "checked")
        self.assertEqual(stale["count"], 4)
        self.assertEqual(stale["review_needed"], 2)
        self.assertEqual(stale["cannot_verify"], 2)
        paths = {item["path"]: item["state"] for item in stale["notes"]}
        self.assertEqual(paths["projects/dup/compiled/dup-type.md"], "cannot_verify")
        self.assertEqual(paths["projects/dup/compiled/unclosed.md"], "cannot_verify")
        self.assertEqual(paths["projects/dup/dup.md"], "review_needed")
        self.assertEqual(paths["wisdom/rule.md"], "review_needed")

    def test_pyyaml_free_operation_in_subprocess(self):
        repo = self.base / "noyaml"
        head = self._clone_single(repo)
        vault = self.base / "vault"
        cfg = write_vault_toml(vault, self.base, {"noyaml": repo})
        sp_file = vault / "projects" / "noyaml" / "savepoints" / "2026-12-07-pure.md"
        write_savepoint(
            sp_file,
            {
                "type": "savepoint",
                "title": "'Single ''quoted'' # title'",
                "repo": "noyaml  # inline comment",
                "branch": "main",
                "head": "1234567890123456789012345678901234567890",
                "folder": str(repo),
                "client": "pi",
                "mode": "pause",
                "created": "2026-12-07T14:22:10Z",
                "next_goal": "null",
            },
        )
        code = "\n".join([
            "import builtins, json, sys",
            "real_import = builtins.__import__",
            "def blocked(name, *a, **k):",
            "    if name == 'yaml' or name.startswith('yaml.'):",
            "        raise ImportError('blocked')",
            "    return real_import(name, *a, **k)",
            "builtins.__import__ = blocked",
            f"sys.path.insert(0, {str(SCRIPTS)!r})",
            "import savepoint",
            f"print(json.dumps(savepoint.get_savepoint_status({str(repo)!r}, config_path={str(cfg)!r})))",
        ])
        proc = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, check=True)
        data = json.loads(proc.stdout)
        self.assertEqual(data["stale_notes"]["state"], "unavailable_without_pyyaml")
        self.assertEqual(data["latest_savepoint"]["title"], "Single 'quoted' # title")
        self.assertEqual(data["latest_savepoint"]["repo"], "noyaml")
        self.assertEqual(data["latest_savepoint"]["head"], "1234567890123456789012345678901234567890")
        self.assertEqual(data["latest_savepoint"]["created"], "2026-12-07T14:22:10Z")
        self.assertIsNone(data["latest_savepoint"]["next_goal"])
        self.assertFalse(data["folder_mismatch"])
        self.assertEqual(data["ancestry"], "unknown_commit")
        self.assertEqual(data["git"]["head"], head)

    def test_vault_stale_compiled_notes_summary_and_cap(self):
        repo = self.base / "web"
        commits = self._clone_chain(repo)
        c0, c1 = commits[0], commits[1]
        git(repo, "checkout", "-q", "-B", "main", c1)
        vault = self.base / "vault"
        cfg = write_vault_toml(vault, self.base, {"web": repo})
        proj = vault / "projects" / "web"
        write_savepoint(proj / "savepoints" / "2026-12-07-sp.md", {"type": "savepoint", "repo": "web", "branch": "main", "head": c1})
        write_savepoint(proj / "idea.md", {"type": "written", "title": '"Idea"'})
        write_savepoint(proj / "fresh.md", {"type": "compiled", "repo": "web", "source_paths": "[app.py]", "source_commit": c1, "verified_on": "2026-12-07"})
        for i in range(5):
            write_savepoint(proj / f"stale-{i}.md", {"type": "compiled", "repo": "web", "source_paths": "[app.py]", "source_commit": c0, "verified_on": "2026-12-06"})
        write_savepoint(proj / "broken.md", {"type": "compiled", "repo": "web", "source_paths": "[app.py]", "source_commit": "0" * 40, "verified_on": "2026-12-06"})

        status = savepoint.get_savepoint_status(repo, config_path=cfg, brief=True)
        stale = status["stale_notes"]
        self.assertEqual(stale["state"], "checked")
        self.assertEqual(stale["count"], 6)
        self.assertEqual(stale["review_needed"], 5)
        self.assertEqual(stale["cannot_verify"], 1)
        self.assertEqual(len(stale["notes"]), 5)
        self.assertTrue(stale["truncated"])
        self.assertTrue(all("savepoints/" not in n["path"] for n in stale["notes"]))

    def test_draft_path_sanitization_cli_and_cp1252_stdout_safety(self):
        repo = self.base / "cli-repo"
        head = self._clone_single(repo)
        p = savepoint.draft_path(repo, "../../İade Şifre / Fix #42!", today=datetime.date(2026, 12, 7))
        self.assertEqual(p.name, "2026-12-07-iade-sifre-fix-42.md")
        self.assertEqual(p.parent, repo / ".brain-local" / "savepoints")
        self.assertFalse((repo / ".brain-local").exists())

        long_p = savepoint.draft_path(repo, "a" * 100, today="2026-12-07")
        self.assertEqual(long_p.name, f"2026-12-07-{'a' * 64}.md")

        with self.assertRaises(ValueError):
            savepoint.draft_path(repo, "///---!!!")

        def run_inproc(*argv):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = savepoint.main(list(argv))
            return rc, out.getvalue(), err.getvalue()

        rc, out, _ = run_inproc("draft-path", str(repo), "--slug", "Auth Flow")
        self.assertEqual(rc, 0)
        self.assertTrue(out.strip().endswith("-auth-flow.md"))

        rc, out, _ = run_inproc("init-local", str(repo), "--json")
        self.assertEqual(rc, 0)
        self.assertFalse(json.loads(out)["applied"])
        self.assertFalse((repo / ".brain-local").exists())

        rc, out, _ = run_inproc("init-local", str(repo), "--apply", "--json")
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["applied"])
        self.assertTrue((repo / ".brain-local" / ".gitignore").is_file())

        # Subprocess smoke test under PYTHONIOENCODING=cp1252 with Turkish next_goal (#256 #15)
        write_savepoint(
            repo / ".brain-local" / "savepoints" / "2026-12-07-tr.md",
            {
                "type": "savepoint",
                "title": '"Şahin İade"',
                "branch": "main",
                "head": head,
                "mode": "next",
                "next_goal": '"Ödeme şifre ve iade akışını doğrula"',
            },
        )
        cp_env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
        res_human = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "savepoint.py"), "status", str(repo)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=cp_env,
            check=True,
        )
        self.assertIn("Mode: standalone", res_human.stdout)
        self.assertIn("Ödeme şifre ve iade", res_human.stdout)

        non_git = self.base / "not-a-repo"
        non_git.mkdir()
        rc, _, err = run_inproc("status", str(non_git))
        self.assertEqual(rc, 1)
        self.assertIn("not inside a Git working tree", err)

    def test_draft_path_uses_utc_date_and_main_catches_timeout_and_empty_vault(self):
        repo = self.base / "utc-repo"
        self._clone_single(repo)

        class FakeDateTime(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                if tz is datetime.timezone.utc:
                    return datetime.datetime(2026, 12, 31, 23, 30, tzinfo=datetime.timezone.utc)
                return datetime.datetime(2027, 1, 1, 2, 30)

        with mock.patch.object(savepoint.datetime, "datetime", FakeDateTime):
            p = savepoint.draft_path(repo, "utc-boundary")
        self.assertEqual(p.name, "2026-12-31-utc-boundary.md")

        err_buf = io.StringIO()
        with mock.patch.object(savepoint, "get_savepoint_status", side_effect=subprocess.TimeoutExpired(["git"], 10)):
            with contextlib.redirect_stderr(err_buf):
                rc_timeout = savepoint.main(["status", str(repo)])
        self.assertEqual(rc_timeout, 1)
        self.assertIn("timed out", err_buf.getvalue())

        err_empty = io.StringIO()
        with contextlib.redirect_stderr(err_empty):
            rc_empty = savepoint.main(["status", str(repo), "--vault", ""])
        self.assertEqual(rc_empty, 1)
        self.assertIn("non-empty path", err_empty.getvalue())

    def test_folder_mismatch_formats_windows_backslash_paths_without_double_escaping(self):
        repo = self.base / "win-fmt"
        head = self._clone_single(repo)
        recorded_win = r"C:\Users\alice\repos\win-fmt"
        live_win = r"C:\Users\bob\repos\win-fmt"

        _, _, folder_mm, _, _, drift_msgs = savepoint._compute_drift(
            repo,
            {"repo_root": live_win, "branch": "main", "head": None},
            {"folder": recorded_win},
            [],
        )
        self.assertTrue(folder_mm)
        self.assertEqual(
            drift_msgs,
            [f"folder mismatch: savepoint recorded '{recorded_win}', live repo root is '{live_win}'"],
        )
        self.assertNotIn(r"\\", drift_msgs[0])

        sp_file = repo / ".brain-local" / "savepoints" / "2026-12-08-win.md"
        write_savepoint(
            sp_file,
            {"type": "savepoint", "branch": "main", "head": head, "folder": json.dumps(recorded_win)},
        )
        fake_home = self.base / "isolated-home"
        fake_home.mkdir(parents=True, exist_ok=True)
        isolated_env = {
            "HOME": str(fake_home),
            "USERPROFILE": str(fake_home),
            "UZIME_BRAIN_VAULT": "",
            "UZIME_BRAIN_CONFIG": "",
            "UZIME_BRAIN_MACHINES": "",
        }
        out_buf = io.StringIO()
        with mock.patch.dict(os.environ, isolated_env, clear=False), contextlib.redirect_stdout(out_buf):
            status = savepoint.get_savepoint_status(repo)
            rc = savepoint.main(["status", str(repo), "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(status["folder_mismatch"])
        self.assertIn(f"'{recorded_win}'", status["mismatches"][0])
        self.assertIn(f"'{repo}'", status["mismatches"][0])
        self.assertNotIn(r"\\", status["mismatches"][0])
        self.assertNotIn(r"\\\\", out_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
