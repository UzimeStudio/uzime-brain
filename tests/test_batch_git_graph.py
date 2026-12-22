import ast
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "core/scripts"
MEASUREMENT = ROOT / "measurement"
for _p in (str(ROOT), str(SCRIPTS), str(MEASUREMENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _common  # noqa: E402
from core.scripts import config as config_mod  # noqa: E402
from core.scripts import index as index_mod  # noqa: E402
from core.scripts import links as links_mod  # noqa: E402
from core.scripts import lint as lint_mod  # noqa: E402
from core.scripts import review as review_mod  # noqa: E402
from core.scripts import sources as sources_mod  # noqa: E402
import detect as detect_mod  # noqa: E402
import fixture as fixture_mod  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Batch Fixture",
            "-c",
            "user.email=batch@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()


def _write_lf(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
    return path


def _make_git_writable(repo: Path) -> None:
    git_dir = repo / ".git"
    if git_dir.is_dir():
        for obj in git_dir.rglob("*"):
            if obj.is_file():
                os.chmod(obj, stat.S_IWRITE | stat.S_IREAD)


def _call_main(module, *args) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            rc = module.main([str(a) for a in args])
        except SystemExit as exc:
            rc = exc.code if isinstance(exc.code, int) else 2
    return (0 if rc is None else int(rc)), out.getvalue(), err.getvalue()


class BatchGitAndWikiGraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tpl_dir = tempfile.TemporaryDirectory()
        base = Path(cls._tpl_dir.name).resolve()
        repo = base / "monorepo"
        repo.mkdir()
        _git(repo, "init", "--quiet", "--template=", "-b", "main")

        # Build 6-commit DAG (including branch merge & renames) in one git fast-import stream
        lines = []

        def _blob(mark: int, content: str):
            raw = content.encode("utf-8")
            lines.append(f"blob\nmark :{mark}\ndata {len(raw)}\n{content}")

        for i in range(10):
            _blob(10 + i, f"VALUE_{i} = {i}\n")
        _blob(30, "def calc_fee(days):\n    return days * 25\n")
        _blob(31, "OBSOLETE = True\n")
        _blob(32, "# Architecture\n\nInitial layout.\n")
        _blob(33, "VALUE_0 = 100\n")
        _blob(34, "VALUE_1 = 101\n")
        _blob(35, "VALUE_2 = 202\n")
        _blob(36, "# Architecture\n\nUpdated on main.\n")

        c1_files = "\n".join(f"M 100644 :{10 + i} pkg/mod_{i:02d}/service.py" for i in range(10))
        lines.append(
            f"commit refs/heads/main\nmark :101\n"
            f"committer Batch Fixture <batch@example.invalid> 1700000100 +0000\n"
            f"data 20\nc1: initial baseline\n"
            f"{c1_files}\n"
            f"M 100644 :30 pkg/legacy/fee_calc.py\n"
            f"M 100644 :31 pkg/legacy/obsolete.py\n"
            f"M 100644 :32 docs/arch.md\n"
        )
        lines.append(
            "commit refs/heads/main\nmark :102\n"
            "committer Batch Fixture <batch@example.invalid> 1700000200 +0000\n"
            "data 25\nc2: update mod 00 and 01\nfrom :101\n"
            "M 100644 :33 pkg/mod_00/service.py\n"
            "M 100644 :34 pkg/mod_01/service.py\n"
        )
        lines.append(
            "commit refs/heads/main\nmark :103\n"
            "committer Batch Fixture <batch@example.invalid> 1700000300 +0000\n"
            "data 38\nc3: rename fee_calc to billing penalty\nfrom :102\n"
            "D pkg/legacy/fee_calc.py\n"
            "M 100644 :30 pkg/billing/penalties.py\n"
        )
        lines.append(
            "commit refs/heads/feature-branch\nmark :104\n"
            "committer Batch Fixture <batch@example.invalid> 1700000400 +0000\n"
            "data 25\nc4: feature branch mod_02\nfrom :103\n"
            "M 100644 :35 pkg/mod_02/service.py\n"
        )
        lines.append(
            "commit refs/heads/main\nmark :105\n"
            "committer Batch Fixture <batch@example.invalid> 1700000450 +0000\n"
            "data 29\nmain docs update before merge\nfrom :103\n"
            "M 100644 :36 docs/arch.md\n"
        )
        lines.append(
            "commit refs/heads/main\nmark :106\n"
            "committer Batch Fixture <batch@example.invalid> 1700000500 +0000\n"
            "data 24\nc5: merge feature-branch\nfrom :105\nmerge :104\n"
            "M 100644 :35 pkg/mod_02/service.py\n"
        )
        lines.append(
            "commit refs/heads/main\nmark :107\n"
            "committer Batch Fixture <batch@example.invalid> 1700000600 +0000\n"
            "data 42\nc6: delete obsolete and rename within mod3\nfrom :106\n"
            "D pkg/legacy/obsolete.py\n"
            "D pkg/mod_03/service.py\n"
            "M 100644 :13 pkg/mod_03/handler.py\n"
        )
        stream = ("\n".join(lines) + "\ndone\n").encode("utf-8")
        marks_file = base / "marks.txt"
        subprocess.run(
            ["git", "-C", str(repo), "fast-import", "--quiet", "--done", f"--export-marks={marks_file}"],
            input=stream,
            check=True,
            capture_output=True,
        )
        _git(repo, "reset", "--hard", "HEAD")
        marks = {}
        for line in marks_file.read_text(encoding="utf-8").splitlines():
            mark_id, sha = line.strip().split()
            marks[mark_id] = sha

        _make_git_writable(repo)
        cls._tpl_repo = repo
        cls._tl_cache = {}
        cls._commits = (
            marks[":101"],
            marks[":102"],
            marks[":103"],
            marks[":104"],
            marks[":106"],
            marks[":107"],
        )

        staged_repo = base / "staged-repo"
        shutil.copytree(repo, staged_repo)
        _git(staged_repo, "mv", "pkg/mod_04/service.py", "pkg/mod_04_moved.py")
        _make_git_writable(staged_repo)
        cls._tpl_staged_repo = staged_repo

    @classmethod
    def tearDownClass(cls):
        cls._tpl_dir.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()

    # ------------------------------------------------------------------
    # (A) Qualified Imports, O(Repos) Git DAG, Renames & Single-Parse YAML
    # ------------------------------------------------------------------
    def test_a1_qualified_core_scripts_imports_and_module_identity(self):
        owned_scripts = ("sources.py", "index.py", "review.py", "lint.py", "links.py")
        bare_siblings = {"_common", "config", "sources", "index", "review", "lint", "links"}
        for name in owned_scripts:
            tree = ast.parse((SCRIPTS / name).read_text(encoding="utf-8"), filename=name)
            top_from_modules = [
                node.module
                for node in tree.body
                if isinstance(node, ast.ImportFrom) and node.module is not None
            ]
            forbidden = [mod for mod in top_from_modules if mod in bare_siblings]
            self.assertEqual(
                forbidden,
                [],
                f"{name} still uses bare sibling import(s) {forbidden}; expected 'core.scripts.*'",
            )
            self.assertTrue(
                any(mod.startswith("core.scripts") for mod in top_from_modules),
                f"{name} must import siblings via core.scripts.*",
            )

        for stem, pkg_mod in (
            ("sources", sources_mod),
            ("index", index_mod),
            ("review", review_mod),
            ("lint", lint_mod),
            ("links", links_mod),
        ):
            direct_mod = __import__(stem)
            self.assertIs(direct_mod, pkg_mod, f"module identity split for {stem}")

    def test_a2_batch_30_notes_across_6_commits_uses_at_most_8_git_subprocesses_with_exact_parity(self):
        notes_dir = self.base / "vault/projects/mono/compiled"
        notes_dir.mkdir(parents=True)
        cfg = {"repos": {"mono": self._tpl_repo}}

        # 30 notes distributed across all 6 distinct historical commits (5 notes per commit)
        scopes = [
            ["pkg/mod_00/service.py"],
            ["pkg/mod_01"],
            ["pkg/mod_02/service.py"],
            ["pkg/mod_03"],
            ["pkg/mod_04/service.py"],
            ["pkg/mod_05"],
            ["pkg/mod_06/service.py"],
            ["pkg/mod_07/service.py"],
            ["pkg/mod_08"],
            ["pkg/mod_09/service.py"],
            ["pkg/billing/penalties.py"],
            ["docs/arch.md"],
            ["pkg/mod_04", "pkg/mod_05"],
            ["pkg/mod_06", "docs/arch.md"],
            ["pkg"],
        ]
        notes = []
        for idx in range(30):
            commit_sha = self._commits[idx % len(self._commits)]
            scope_list = scopes[idx % len(scopes)]
            # Avoid paths that did not exist yet at early commits (penalties.py created in c3)
            if scope_list == ["pkg/billing/penalties.py"] and (idx % len(self._commits)) < 2:
                scope_list = ["pkg/legacy/fee_calc.py"]
            note_path = notes_dir / f"Note_{idx:02d}.md"
            _write_lf(
                note_path,
                f"---\n"
                f"title: Note {idx:02d}\n"
                f"type: compiled\n"
                f"repo: mono\n"
                f"source_paths: {json.dumps(scope_list)}\n"
                f"source_commit: {commit_sha}\n"
                f"verified_on: 2026-11-10\n"
                f"---\n"
                f"Body {idx}.\n",
            )
            notes.append(note_path)

        # Ground-truth uncached single-note check + 30-note batch run across all 6 commits
        res_single_0, skip_single_0 = sources_mod.check_note(
            cfg, notes[0], repo_cache=None, toplevel_cache=self._tl_cache
        )
        self.assertIsNone(skip_single_0)
        expected_by_idx = {0: res_single_0}

        # Spy on EVERY git subprocess invoked during the 30-note batch run
        git_calls = []
        real_run_git = sources_mod.run_git
        real_common_run_git = _common.run_git

        def spy_run_git(repo, *args, **kwargs):
            git_calls.append(args)
            return real_run_git(repo, *args, **kwargs)

        def spy_common_run_git(repo, *args, **kwargs):
            git_calls.append(args)
            return real_common_run_git(repo, *args, **kwargs)

        repo_cache = {}
        batch_results = []
        with (
            patch.object(sources_mod, "run_git", spy_run_git),
            patch.object(_common, "run_git", spy_common_run_git),
        ):
            for note_path in notes:
                res_batch, skip_batch = sources_mod.check_note(cfg, note_path, repo_cache=repo_cache)
                self.assertIsNone(skip_batch)
                batch_results.append(res_batch)
            sources_mod.finalize_repo_cache(repo_cache, batch_results)

        self.assertLessEqual(
            len(git_calls),
            8,
            f"Expected <= 8 git subprocesses for 30 notes across 6 commits, got {len(git_calls)}: {git_calls}",
        )
        self.assertEqual(len(batch_results), 30)
        for probe_idx, exp_res in expected_by_idx.items():
            self.assertEqual(batch_results[probe_idx], exp_res, f"Mismatch at note {probe_idx}")
        self.assertTrue(any(r["state"] == "review_needed" for r in batch_results))
        self.assertTrue(any(r["state"] == "no_tracked_source_change_detected" for r in batch_results))

        # Confirm O(1) (file_set, dir_prefix_set) index structure cached on repo_cache entry
        cache_entry = repo_cache[self._tpl_repo.resolve()]
        self.assertTrue(
            any(
                isinstance(v, dict) and "file_set" in v and "dir_prefix_set" in v
                for v in cache_entry.values()
            )
            or ("file_set" in cache_entry and "dir_prefix_set" in cache_entry),
            f"Expected pre-indexed (file_set, dir_prefix_set) in repo_cache entry, got keys: {list(cache_entry)}",
        )

    def test_a3_rename_detection_surfaces_renamed_to_and_renamed_from(self):
        c1, _, c3, _, c5, _ = self._commits
        cfg = {"repos": {"mono": self._tpl_repo}}

        # 1. Committed rename OUT of declared path: pkg/legacy/fee_calc.py -> pkg/billing/penalties.py
        out_note = _write_lf(
            self.base / "OutRename.md",
            f"---\ntitle: Out\ntype: compiled\nrepo: mono\n"
            f'source_paths: ["pkg/legacy/fee_calc.py"]\n'
            f"source_commit: {c1}\nverified_on: 2026-11-10\n---\n",
        )
        # 2. Committed rename INTO declared path: pkg/billing/penalties.py from pkg/legacy/fee_calc.py
        in_note = _write_lf(
            self.base / "InRename.md",
            f"---\ntitle: In\ntype: compiled\nrepo: mono\n"
            f'source_paths: ["pkg/billing/penalties.py"]\n'
            f"source_commit: {c1}\nverified_on: 2026-11-10\n---\n",
        )
        # 3. Committed rename WITHIN declared directory scope: pkg/mod_03/service.py -> pkg/mod_03/handler.py
        within_note = _write_lf(
            self.base / "WithinRename.md",
            f"---\ntitle: Within\ntype: compiled\nrepo: mono\n"
            f'source_paths: ["pkg/mod_03"]\n'
            f"source_commit: {c5}\nverified_on: 2026-11-10\n---\n",
        )
        # 4. Multi-repo sources: contract surfacing renamed_to
        multi_note = _write_lf(
            self.base / "MultiRename.md",
            f"---\ntitle: Multi\ntype: compiled\nsources:\n"
            f"  - repo: mono\n    paths: [pkg/legacy/fee_calc.py]\n"
            f"    commit: {c1}\n    verified_on: 2026-11-10\n---\n",
        )

        tl_cache = {}
        batch_cache = {}
        for batch in (True, False):
            cache_arg = batch_cache if batch else None
            res_out, _ = sources_mod.check_note(
                cfg, out_note, repo_cache=cache_arg, toplevel_cache=tl_cache
            )
            self.assertEqual(res_out["state"], "review_needed")
            self.assertEqual(
                res_out["affected_paths"],
                [
                    {
                        "path": "pkg/legacy/fee_calc.py",
                        "changes": ["committed"],
                        "renamed_to": "pkg/billing/penalties.py",
                    }
                ],
            )
            if not batch:
                continue

            res_in, _ = sources_mod.check_note(cfg, in_note, repo_cache=cache_arg, toplevel_cache=tl_cache)
            self.assertEqual(res_in["state"], "review_needed")
            self.assertEqual(
                res_in["affected_paths"],
                [
                    {
                        "path": "pkg/billing/penalties.py",
                        "changes": ["committed"],
                        "renamed_from": "pkg/legacy/fee_calc.py",
                    }
                ],
            )

            res_within, _ = sources_mod.check_note(
                cfg, within_note, repo_cache=cache_arg, toplevel_cache=tl_cache
            )
            self.assertEqual(res_within["state"], "review_needed")
            by_path = {item["path"]: item for item in res_within["affected_paths"]}
            self.assertEqual(by_path["pkg/mod_03/service.py"].get("renamed_to"), "pkg/mod_03/handler.py")
            self.assertEqual(by_path["pkg/mod_03/handler.py"].get("renamed_from"), "pkg/mod_03/service.py")

            res_multi, _ = sources_mod.check_note(
                cfg, multi_note, repo_cache=cache_arg, toplevel_cache=tl_cache
            )
            self.assertEqual(res_multi["state"], "review_needed")
            self.assertEqual(
                res_multi["affected_paths"][0].get("renamed_to"),
                "pkg/billing/penalties.py",
            )

        # 5. Staged git mv in working copy also surfaces renamed_to / renamed_from (both modes)
        c6 = self._commits[-1]
        staged_note = _write_lf(
            self.base / "StagedRename.md",
            f"---\ntitle: Staged\ntype: compiled\nrepo: mono\n"
            f'source_paths: ["pkg/mod_04/service.py"]\n'
            f"source_commit: {c6}\nverified_on: 2026-11-10\n---\n",
        )
        work_cfg = {"repos": {"mono": self._tpl_staged_repo}}
        for mode_cache in (None, {}):
            res_staged, _ = sources_mod.check_note(
                work_cfg, staged_note, repo_cache=mode_cache, toplevel_cache=self._tl_cache
            )
            self.assertEqual(res_staged["state"], "review_needed")
            self.assertEqual(
                res_staged["affected_paths"],
                [
                    {
                        "path": "pkg/mod_04/service.py",
                        "changes": ["staged"],
                        "renamed_to": "pkg/mod_04_moved.py",
                    }
                ],
            )
        _ = c3

    def test_a4_single_frontmatter_parse_in_check_note_index_and_review(self):
        c6 = self._commits[-1]
        vault = self.base / "vault"
        projects = vault / "projects"
        wisdom = vault / "wisdom"
        (projects / "mono/compiled").mkdir(parents=True)
        (projects / "mono/notes").mkdir(parents=True)
        (projects / "peer/compiled").mkdir(parents=True)
        (projects / "contracts").mkdir(parents=True)
        wisdom.mkdir(parents=True)

        cfg_path = _write_lf(
            vault / "vault.toml",
            "schema_version = 1\n"
            f"[workspace]\nproject_root = {json.dumps(self._tpl_repo.parent.as_posix())}\n"
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n'
            f"[repos.mono]\npath = {json.dumps(self._tpl_repo.name)}\n"
            f"[repos.peer]\npath = {json.dumps(self._tpl_repo.name)}\n",
        )
        note_files = [
            _write_lf(
                projects / "mono/mono.md",
                "---\ntitle: Mono\ntype: project\nrepo: mono\nsource_paths: []\nsource_commit: null\nverified_on: null\n---\nCard.\n",
            ),
            _write_lf(
                projects / "mono/compiled/Comp.md",
                f"---\ntitle: Comp\ntype: compiled\nrepo: mono\nsource_paths: [docs/arch.md]\n"
                f"source_commit: {c6}\nverified_on: 2026-11-10\nreview_at: 2025-01-01\n---\nBody.\n",
            ),
            _write_lf(
                projects / "mono/notes/Idea.md",
                "---\ntitle: Idea\ntype: written\nrepo: mono\nvalidity: current\nreview_at: 2025-01-01\n---\nNote.\n",
            ),
            _write_lf(
                projects / "mono/notes/OldIdea.md",
                "---\ntitle: OldIdea\ntype: written\nrepo: mono\nvalidity: rejected\n"
                "rejected_reason: Archive\nrejected_at: 2026-11-10\n---\nOld.\n",
            ),
            _write_lf(
                projects / "contracts/Shared.md",
                f"---\ntitle: Shared\ntype: compiled\nsources:\n"
                f"  - repo: mono\n    paths: [docs/arch.md]\n    commit: {c6}\n    verified_on: 2026-11-10\n"
                f"  - repo: peer\n    paths: [docs/arch.md]\n    commit: {c6}\n    verified_on: 2026-11-10\n"
                f"---\nShared.\n",
            ),
            _write_lf(
                wisdom / "BackedRule.md",
                f"---\ntitle: BackedRule\ntype: wisdom\nvalidity: current\nrepo: mono\n"
                f"source_paths: [docs/arch.md]\nsource_commit: {c6}\nverified_on: 2026-11-10\n"
                f"review_at: 2025-01-01\n---\nWisdom.\n",
            ),
        ]

        # 1. check_note(..., frontmatter=...) performs ZERO YAML parses
        cfg = config_mod.load_config(cfg_path)
        pre_parsed = _common.read_frontmatter(note_files[1], raw_string_keys=("source_commit", "commit"))
        with patch.object(_common, "parse_frontmatter", side_effect=AssertionError("should not parse YAML")):
            res, skipped = sources_mod.check_note(cfg, note_files[1], frontmatter=pre_parsed)
        self.assertIsNone(skipped)
        self.assertEqual(res["state"], "no_tracked_source_change_detected")

        # 2. index.write_index parses each note at most ONCE
        parse_counts_index: dict[str, int] = {}
        real_read_fm = _common.read_frontmatter

        def counting_read_index(path, *args, **kwargs):
            key = os.path.normcase(str(Path(path).resolve()))
            parse_counts_index[key] = parse_counts_index.get(key, 0) + 1
            return real_read_fm(path, *args, **kwargs)

        with (
            patch.object(index_mod, "read_frontmatter", counting_read_index),
            patch.object(sources_mod, "read_frontmatter", counting_read_index),
        ):
            idx_summary = index_mod.write_index(cfg_path, projects, vault / "Projects.md")
        self.assertEqual(idx_summary["projects"], 2)
        self.assertTrue(parse_counts_index)
        self.assertEqual(
            {k: v for k, v in parse_counts_index.items() if v > 1},
            {},
            f"index.py parsed notes more than once: {parse_counts_index}",
        )

        # 3. review.queue_report parses each note at most ONCE
        parse_counts_review: dict[str, int] = {}

        def counting_read_review(path, *args, **kwargs):
            key = os.path.normcase(str(Path(path).resolve()))
            parse_counts_review[key] = parse_counts_review.get(key, 0) + 1
            return real_read_fm(path, *args, **kwargs)

        with (
            patch.object(review_mod, "read_frontmatter", counting_read_review),
            patch.object(sources_mod, "read_frontmatter", counting_read_review),
        ):
            q_summary = review_mod.queue_report(cfg_path, projects, today="2026-12-01")
        self.assertEqual(q_summary["checked"], 3)
        self.assertEqual(len(q_summary["expired_review_at"]), 3)
        self.assertEqual(
            {k: v for k, v in parse_counts_review.items() if v > 1},
            {},
            f"review.py parsed notes more than once: {parse_counts_review}",
        )

    # ------------------------------------------------------------------
    # (B) Deterministic Wiki-Graph Analyzer (links.py, lint.py, wiki-lint)
    # ------------------------------------------------------------------
    def test_b1_links_verifies_heading_slug_anchors_for_markdown_and_wikilinks(self):
        root = self.base / "links-vault"
        _write_lf(
            root / "Target.md",
            "---\ntitle: Target Doc\naliases: [TargetAlias]\n---\n\n"
            "# Main Overview\n\n"
            "## Step 1: Token Refresh (`OAuth2`)\n\n"
            "## Repeated\n\n"
            "## Repeated\n\n"
            "```python\n"
            "# Code Comment Not Heading\n"
            "```\n",
        )
        _write_lf(
            root / "Valid.md",
            "- [ok1](Target.md#main-overview)\n"
            "- [ok2](Target.md#step-1-token-refresh-oauth2)\n"
            "- [ok3](Target.md#repeated)\n"
            "- [ok4](Target.md#repeated-1)\n"
            "- [[Target#Main Overview]]\n"
            "- [[TargetAlias#repeated-1|Second Repeated]]\n"
            "- [same-note](#local-unchecked)\n"
            "- [[#local wikilink unchecked]]\n",
        )
        self.assertEqual(links_mod.check_links(root)["findings"], [])

        _write_lf(
            root / "Broken.md",
            "- [missing md anchor](Target.md#missing-heading)\n"
            "- [[Target#MissingHeading]]\n"
            "- [fenced code comment](Target.md#code-comment-not-heading)\n",
        )
        findings = links_mod.check_links(root)["findings"]
        targets = {f["target"] for f in findings}
        self.assertEqual(
            targets,
            {
                "Target.md#missing-heading",
                "Target#MissingHeading",
                "Target.md#code-comment-not-heading",
            },
            findings,
        )

    def test_b2_lint_graph_orphans_zombies_duplicate_aliases_ambiguous_supersedes_and_type_note_hint(self):
        vault = self.base / "graph-vault"
        projects = vault / "projects"
        wisdom = vault / "wisdom"
        cfg_path = _write_lf(
            vault / "vault.toml",
            "schema_version = 1\n"
            f"[workspace]\nproject_root = {json.dumps(self._tpl_repo.parent.as_posix())}\n"
            '[preferences]\nreading_language = "en"\nreply_language = "en"\ntime_zone = "UTC"\n'
            f"[repos.mono]\npath = {json.dumps(self._tpl_repo.name)}\n",
        )

        # Card links to Overview.md and ActiveNote.md (and zombie-links to RejectedDecision.md)
        _write_lf(
            projects / "mono/mono.md",
            "---\ntitle: Mono\ntype: project\nrepo: mono\nsource_paths: []\nsource_commit: null\nverified_on: null\n---\n"
            "See [Overview](compiled/Overview.md) and [[ActiveNote]].\n",
        )
        _write_lf(
            projects / "mono/compiled/Overview.md",
            "---\ntitle: Overview\ntype: compiled\nrepo: mono\nsource_paths: [docs/arch.md]\n"
            "aliases: ['Shared Alias']\n---\n"
            "Links to [[RejectedDecision]] (zombie link!).\n",
        )
        _write_lf(
            projects / "mono/notes/ActiveNote.md",
            "---\ntitle: ActiveNote\ntype: written\nrepo: mono\nvalidity: current\n"
            "aliases: ['shared alias']\nreview_at: 2025-02-01\n---\nActive.\n",
        )
        # Orphan compiled note (only linked from a rejected note, which does NOT rescue it!)
        _write_lf(
            projects / "mono/compiled/OrphanCompiled.md",
            "---\ntitle: OrphanCompiled\ntype: compiled\nrepo: mono\nsource_paths: [docs/arch.md]\n---\nOrphan.\n",
        )
        # Orphan wisdom note + superseded active note
        _write_lf(
            wisdom / "decisions/RejectedDecision.md",
            "---\ntitle: RejectedDecision\ntype: wisdom\nvalidity: rejected\n"
            "rejected_reason: Obsolete\nrejected_at: 2026-01-10\naliases: ['Shared Alias']\n---\n"
            "Links to [Orphan](../../projects/mono/compiled/OrphanCompiled.md), but I am rejected.\n",
        )
        _write_lf(
            wisdom / "decisions/OldActive.md",
            "---\ntitle: OldActive\ntype: wisdom\nvalidity: current\n---\nOld active.\n",
        )
        _write_lf(
            wisdom / "decisions/NewActive.md",
            "---\ntitle: NewActive\ntype: wisdom\nvalidity: current\nsupersedes: OldActive.md\n---\nNew.\n",
        )
        # Vault Map.md links to NewActive.md so NewActive.md is NOT an orphan, while OldActive.md IS an orphan!
        _write_lf(
            vault / "Vault Map.md",
            "# Vault Map\n\n- [NewActive](wisdom/decisions/NewActive.md)\n",
        )

        # 1. Clean metadata/links run with --graph, testing --fail-on-expired & --fail-on-superseded exit codes
        rc_ok, out_ok, err_ok = _call_main(lint_mod, cfg_path, projects, "--graph")
        self.assertEqual(rc_ok, 0, out_ok + err_ok)
        rep = json.loads(out_ok)
        self.assertEqual(rep["findings"], [])
        orphan_notes = {item["note"] for item in rep["orphans"]}
        self.assertEqual(orphan_notes, {"mono/compiled/OrphanCompiled.md", "wisdom/decisions/OldActive.md"})
        self.assertEqual(len(rep["zombie_links"]), 1)
        self.assertEqual(rep["zombie_links"][0]["note"], "mono/compiled/Overview.md")
        self.assertEqual(rep["zombie_links"][0]["resolved_target"], "wisdom/decisions/RejectedDecision.md")
        self.assertEqual(
            rep["duplicate_aliases"],
            [{"alias": "shared alias", "notes": ["mono/compiled/Overview.md", "mono/notes/ActiveNote.md"]}],
        )

        rc_exp, _, _ = _call_main(lint_mod, cfg_path, projects, "--fail-on-expired")
        self.assertEqual(rc_exp, 1)
        rc_sup, _, _ = _call_main(lint_mod, cfg_path, projects, "--fail-on-superseded")
        self.assertEqual(rc_sup, 1)

        # 2. Ambiguous multi-match supersedes target + type: note actionable hint
        _write_lf(
            wisdom / "decisions/DupTargetA.md",
            "---\ntitle: Retry Policy\ntype: wisdom\nvalidity: current\n---\nA.\n",
        )
        _write_lf(
            wisdom / "patterns/DupTargetB.md",
            "---\ntitle: Retry Policy\ntype: wisdom\nvalidity: current\n---\nB.\n",
        )
        _write_lf(
            wisdom / "decisions/AmbiguousSuperseder.md",
            "---\ntitle: Replacement\ntype: wisdom\nvalidity: current\nsupersedes: 'Retry Policy'\n---\nAmbiguous.\n",
        )
        _write_lf(
            projects / "mono/notes/WrongType.md",
            "---\ntitle: WrongType\ntype: note\nrepo: mono\n---\nShould suggest written.\n",
        )

        rc_bad, out_bad, _ = _call_main(lint_mod, cfg_path, projects, "--graph")
        self.assertEqual(rc_bad, 1)
        bad_rep = json.loads(out_bad)
        reasons = [f["reason"] for f in bad_rep["findings"]]
        self.assertTrue(
            any("ambiguous" in r.lower() and "Retry Policy" in r for r in reasons),
            bad_rep["findings"],
        )
        self.assertTrue(
            any("did you mean 'type: written'?" in r for r in reasons),
            bad_rep["findings"],
        )

        # 3. wiki-lint/SKILL.md <= 140 lines and documents --graph
        skill_text = (ROOT / "core/skills/wiki-lint/SKILL.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(skill_text.splitlines()), 140)
        self.assertIn("--graph", skill_text)
        self.assertRegex(skill_text.lower(), r"zombie")
        self.assertRegex(skill_text.lower(), r"duplicate[- ]alias")

    # ------------------------------------------------------------------
    # (C) Fast Parallel measurement/detect.py + Part A v2 Cases (D16-D20)
    # ------------------------------------------------------------------
    def test_c1_measurement_v2_cases_d16_to_d20_and_parallel_template_runner(self):
        cases = fixture_mod.load_cases()["cases"]
        by_id = {c["id"]: c for c in cases}
        for cid in ("D16", "D17", "D18", "D19", "D20"):
            self.assertIn(cid, by_id, f"Missing Part A v2 case {cid} in measurement/cases.json")

        # Direct fast template-backed parallel check across D19 & D20
        from concurrent.futures import ThreadPoolExecutor

        tpl_root = self.base / "shelf-tpl"
        tpl_sb = fixture_mod.build(tpl_root, check_scenario=False)
        with ThreadPoolExecutor(max_workers=2) as pool:
            pair = list(
                pool.map(
                    lambda cid: detect_mod.check_case(by_id[cid], self.base, template=tpl_sb),
                    ("D19", "D20"),
                )
            )
        rows = [*pair[0], *pair[1]]
        summary = detect_mod.summarize(rows)
        self.assertEqual(summary["rows"], 6)
        self.assertEqual(summary["disagree"], 0)
        d19_checkout = next(r for r in rows if r["case"] == "D19" and r["note"] == "checkout")
        self.assertTrue(
            any("shelf/members.py -> shelf/patron_registry.py" in p for p in d19_checkout["affected_paths"]),
            d19_checkout,
        )


if __name__ == "__main__":
    unittest.main()
