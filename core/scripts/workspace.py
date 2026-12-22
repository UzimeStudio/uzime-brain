import argparse, json, os, re, subprocess, sys
from pathlib import Path

sys.path[:0] = [s for s in (str(Path(__file__).resolve().parent),) if s not in sys.path]
from _common import clean_git_env, configure_utf8_stdio, has_symlink_ancestor, is_link, iter_markdown_notes, run_git

REQUIRED = ("AGENTS.md", "CLAUDE.md", "docs/product.md", "docs/domain.md", "docs/architecture.md", "docs/conventions.md",
            "docs/testing.md", "docs/security.md", "docs/git.md", "docs/process.md", "docs/decisions/README.md",
            "specs/README.md", "specs/backlog.md", "specs/active", "specs/done", "specs/plans")
QUICK_FILES, QUICK_DIRS = ("AGENTS.md", "CLAUDE.md", "docs/architecture.md", "specs/backlog.md"), ("specs/active", "specs/done")
FULL_MARKERS, MODES = ("docs/process.md", "specs/plans"), ("auto", "quick", "full")
LOCKFILES = frozenset({"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock", "uv.lock",
                       "poetry.lock", "Pipfile.lock", "Gemfile.lock", "composer.lock", "go.sum"})
PLACEHOLDER = re.compile(r"\b(PROJECT_NAME|PROJECT_SUMMARY|CHAT_LANGUAGE|DOCS_LANGUAGE|VERIFY_COMMAND|COMMIT_RULE|TRIVIAL_POLICY|NEXT_COMMAND)\b")
MODE_PLACEHOLDER, COMMENT = re.compile(r"^Mode:\s*MODE\b", re.MULTILINE), re.compile(r"<!--.*?-->", re.DOTALL)
FULL_MODE_RE = re.compile(r"^Mode:[ \t]*(?:lite|strict)\b", re.MULTILINE)
AGENTS_LINES = {"Mode": re.compile(r"^Mode: (lite|strict)\b", re.MULTILINE),
                "Language": re.compile(r"^Language: chat=\S[^·\n]* · docs=\S", re.MULTILINE),
                "Verification command": re.compile(r"^Verification command: `[^`\n]+`", re.MULTILINE)}
ID_LINE, SPEC_NAME = re.compile(r"^- (BR|INV|SA)-(\d+) — ", re.MULTILINE), re.compile(r"(\d{4})-.+\.md")
SPEC_STATUS, PLAN_STATUS = ("Draft", "Approved", "In progress", "Shipped"), ("Awaiting approval", "Approved", "Superseded")
APPROVER, DECISION_STATUS = re.compile(r".*\S, \d{4}-\d{2}-\d{2}"), re.compile(r"Proposed|Accepted|Superseded by (\d{4})")
SEVERITY, VERDICT = ("Critical", "High", "Medium", "Low", "Info"), frozenset({"real", "fix", "noise", "ignore", "defer", "investigate"})
EMPTY_TREE_SHA1 = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
DEFAULT_MAX_BYTES, SPEC_EXCERPT_BYTES, SUBCOMMANDS = 65_536, 4_000, ("check", "review-package")
DIFF_CONFIG = ("-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false", "-c", "diff.renames=true")
DIFF_FLAGS = ("--no-ext-diff", "--no-textconv", "--color=never")

def read(path): return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
def field(text, name): return m.group(1) if (m := re.search(rf"^{re.escape(name)}: *(.*?) *$", text, re.MULTILINE)) else None
def section(text, heading): return m.group(1) if (m := re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)) else ""
def _git(root, *args, timeout=15, literal_pathspecs=False):
    return run_git(root, "-c", "core.quotePath=false", *args, timeout=timeout, literal_pathspecs=literal_pathspecs, check=False, optional_locks=True)
def _git_diff(root, *args, timeout=15, literal_pathspecs=False):
    return _git(root, *DIFF_CONFIG, "diff", *DIFF_FLAGS, *args, timeout=timeout, literal_pathspecs=literal_pathspecs)
def _unsafe(path, root): return has_symlink_ancestor(path, root) or (os.path.lexists(path) and not path.resolve().is_relative_to(root))
def detect_mode(root):
    if any(os.path.lexists(root / m) for m in FULL_MARKERS): return "full"
    try: return "full" if ((p := root / "AGENTS.md").is_file() and not _unsafe(p, root) and FULL_MODE_RE.search(COMMENT.sub("", read(p)))) else "quick"
    except (OSError, UnicodeDecodeError): return "quick"
def _fence(text): return "`" * max(3, max((len(r) for r in re.findall(r"`+", text)), default=0) + 1)

def _empty_tree(root):
    res = subprocess.run(["git", "-C", str(root), "hash-object", "-t", "tree", "--stdin"], input="",
                         capture_output=True, text=True, encoding="utf-8", errors="replace", env=clean_git_env(), timeout=10)
    if res.returncode != 0 or not res.stdout.strip():
        raise ValueError("cannot compute Git empty tree hash")
    return res.stdout.strip()

def _read_or_add(path, add):
    try:
        return read(path)
    except (OSError, UnicodeDecodeError) as error:
        add(path, f"cannot read file as UTF-8: {error}")
        return None

def _open_root(project):
    raw = Path(project)
    if is_link(raw):
        raise ValueError("project folder must not be a symbolic link")
    root = raw.resolve()
    if not root.is_dir():
        raise ValueError("project folder is missing or inaccessible")
    return root

def _has_link_inside(root, candidate):
    cur = Path(candidate.anchor) if candidate.is_absolute() else root
    matched = (not candidate.is_absolute()) or (not is_link(cur) and cur.resolve() == root)
    for part in (candidate.parts[1:] if candidate.is_absolute() else candidate.parts):
        if part not in ("", "."):
            cur = cur.parent if part == ".." else cur / part
            if not matched:
                try: matched = not is_link(cur) and cur.resolve() == root
                except OSError: pass
            elif part != ".." and is_link(cur):
                return True
    return not matched

def _check_placeholders(root, add):
    files = []
    for name in ("AGENTS.md", "CLAUDE.md"):
        p = root / name
        if os.path.lexists(p):
            add(p, "symlinked or out-of-workspace file is not inspected") if is_link(p) else (files.append(p) if p.is_file() else None)
    for folder in (root / n for n in ("docs", "specs")):
        if os.path.lexists(folder) and is_link(folder):
            add(folder, "symlinked or out-of-workspace folder is not inspected")
        elif folder.is_dir():
            files.extend(p for p in iter_markdown_notes(folder) if not is_link(p) and p.is_file() and p.resolve().is_relative_to(root))
    for path in files:
        if (text := _read_or_add(path, add)) is not None:
            for name in sorted(set(PLACEHOLDER.findall(text)) | ({"MODE"} if MODE_PLACEHOLDER.search(text) else set())):
                add(path, f"placeholder {name} was never replaced")

def _triage_rows(text):
    rows = [[c.strip() for c in ln.strip().strip("|").split("|")]
            for ln in COMMENT.sub("", section(text, "Triage")).splitlines() if ln.startswith("|")]
    return [c for c in rows if c[0] != "Finding" and not set("".join(c)) <= set("-: ")]

def _check_domain(root, add):
    path = root / "docs/domain.md"
    if not path.is_file() or _unsafe(path, root):
        return set()
    text, numbers = COMMENT.sub("", read(path)), {}
    for prefix, num in ID_LINE.findall(text):
        numbers.setdefault(prefix, []).append(int(num))
    for prefix, found in numbers.items():
        if found != list(range(1, len(found) + 1)):
            add(path, f"{prefix} ids must run 1, 2, 3 ... without gaps or repeats; found {found}")
    areas = section(text, "Sensitive areas")
    listed, none = re.findall(r"^- SA-\d+ — ", areas, re.MULTILINE), re.findall(r"^- none\s*$", areas, re.MULTILINE)
    if bool(listed) == bool(none) or len(none) > 1:
        add(path, "Sensitive areas must list SA-n lines or be exactly `- none`, not both and not empty")
    return {f"SA-{n}" for n in numbers.get("SA", [])}

def _check_plan(path, add):
    text = read(path)
    status, approver = field(text, "Status"), field(text, "Approved by / on")
    if status not in PLAN_STATUS:
        add(path, f"plan Status must be one of {', '.join(PLAN_STATUS)}; found {status!r}")
    elif status == "Approved" and not APPROVER.fullmatch(approver or ""):
        add(path, "an Approved plan needs `Approved by / on: <name>, <YYYY-MM-DD>`")
    elif status == "Awaiting approval" and approver != "—":
        add(path, "a plan awaiting approval keeps `Approved by / on: —`")
    for cells in _triage_rows(text):
        if len(cells) != 5:
            add(path, f"triage row needs five cells: {' | '.join(cells)}")
        elif cells[1] not in SEVERITY or (cells[2] and cells[2] not in VERDICT):
            add(path, f"triage row has an unknown severity or verdict: {' | '.join(cells)}")

def _check_specs(root, areas, add, *, full):
    seen = {}
    for folder in ("active", "done"):
        directory = root / "specs" / folder
        if os.path.lexists(directory) and _unsafe(directory, root):
            add(directory, "symlinked or out-of-workspace folder is not inspected")
            continue
        for path in (sorted(directory.glob("*.md")) if directory.is_dir() else ()):
            if path.name == "README.md" or (not full and path.name.startswith("TEMPLATE")):
                continue
            if _unsafe(path, root):
                add(path, "symlinked or out-of-workspace file is not inspected")
            elif not (m := SPEC_NAME.fullmatch(path.name)):
                add(path, "spec file names look like NNNN-short-name.md")
            else:
                if m.group(1) in seen:
                    add(path, f"spec number {m.group(1)} is also used by {seen[m.group(1)]}")
                seen[m.group(1)] = path.relative_to(root).as_posix()
                if not full:
                    continue
                text = read(path)
                status, sc, touched = field(text, "Status"), field(text, "Self-check"), field(text, "Sensitive area") or ""
                if status not in SPEC_STATUS:
                    add(path, f"spec Status must be one of {', '.join(SPEC_STATUS)}; found {status!r}")
                elif (folder == "done") != (status == "Shipped"):
                    add(path, "a spec is Shipped exactly when it is in specs/done/")
                if field(text, "Mode") not in ("lite", "strict"):
                    add(path, "spec Mode must be lite or strict")
                if sc not in ("pending", "done"):
                    add(path, "spec Self-check must be pending or done")
                elif status in SPEC_STATUS[1:] and sc != "done":
                    add(path, "a spec past Draft needs `Self-check: done`")
                if touched != "none" and (not touched or not set(re.split(r",\s*", touched)) <= areas):
                    add(path, f"Sensitive area must be none or SA-n ids listed in docs/domain.md; found {touched!r}")
                if status not in ("In progress", "Shipped"):
                    continue
                ref, plans = Path(field(text, "Plan") or ""), root / "specs/plans"
                plan = root / ref
                if ref.parent != Path("specs/plans") or ref.suffix != ".md" or ref.name == "TEMPLATE.md" or plans.resolve() != plans or _unsafe(plan, root):
                    add(path, "Plan must point to a local Markdown file directly in specs/plans/")
                elif not plan.is_file() or field(read(plan), "Status") != "Approved":
                    add(path, f"a spec that is {status} needs its Plan file with `Status: Approved`")
                elif status == "Shipped":
                    rows = [r for r in _triage_rows(read(plan)) if len(r) == 5]
                    if any(not r[2] or (r[2] in ("real", "fix") and not r[3].strip("—–- ")) for r in rows):
                        add(path, "a Shipped spec's plan has a finding without a verdict, or a real/fix one without Fixed in")
                    if any(r[2] == "investigate" for r in rows):
                        add(path, "a Shipped spec cannot have a finding still marked investigate; record its final verdict")

def _check_decisions(root, add):
    folder = root / "docs/decisions"
    if not folder.is_dir() or _unsafe(folder, root):
        return
    idx = folder / "README.md"
    index = read(idx) if idx.is_file() and not _unsafe(idx, root) else ""
    recs = [p for p in sorted(folder.glob("*.md")) if p.name not in ("README.md", "TEMPLATE.md") and not is_link(p)]
    nums = {p.name[:4] for p in recs}
    for p in recs:
        st = DECISION_STATUS.fullmatch(field(read(p), "Status") or "")
        if not re.fullmatch(r"\d{4}-.+\.md", p.name):
            add(p, "decision file names look like NNNN-short-name.md")
        elif not st:
            add(p, "decision Status must be Proposed, Accepted or Superseded by NNNN")
        elif st.group(1) and st.group(1) not in nums:
            add(p, f"superseding record {st.group(1)} does not exist")
        if not re.search(rf"^\|\s*\[?{re.escape(p.name[:4])}\b", index, re.MULTILINE):
            add(p, "decision has no row in docs/decisions/README.md")

def _check_delivery(root, add):
    rm, pl = root / "docs/roadmap.md", root / "docs/implementation-plan.md"
    if not any(os.path.lexists(p) for p in (rm, pl)):
        return
    if any(_unsafe(p, root) or not p.is_file() for p in (rm, pl)):
        return add(rm if (_unsafe(rm, root) or not rm.is_file()) else pl,
                   "delivery planning needs both local roadmap.md and implementation-plan.md files")
    rm_t, pl_t, bl_p = COMMENT.sub("", read(rm)), COMMENT.sub("", read(pl)), root / "specs/backlog.md"
    bl_t = COMMENT.sub("", read(bl_p)) if bl_p.is_file() and not is_link(bl_p) else ""
    entries = {}
    for num, body in re.findall(r"^- \*\*(B-\d+)\*\* (.+)$", bl_t, re.MULTILINE):
        if num in entries:
            add(bl_p, f"duplicate backlog id {num}")
        entries[num] = body
    def need(num, phase, kind, src):
        b = entries.get(num, "")
        if not re.search(rf"\bPhase: {re.escape(phase)}(?=\s|$)", b) or not re.search(rf"\bKind: {re.escape(kind)}(?=\s*(?:—|$))", b):
            add(src, f"{num} needs a backlog entry with Phase: {phase} and Kind: {kind}")
    phases = re.findall(r"^## (P-[1-9]\d*) — [^\n]+\n(.*?)(?=^## |\Z)", rm_t, re.MULTILINE | re.DOTALL)
    if not phases or phases[0][0] != "P-1":
        add(rm, "roadmap needs phases starting with P-1")
    seen, phase_bl = set(), set()
    for ph, body in phases:
        if ph in seen:
            add(rm, f"duplicate phase id {ph}")
        for k in ("Goal", "Scope", "Deliverable", "Depends on", "Done when", "Out of scope", "Backlog"):
            if not field(body, k):
                add(rm, f"{ph} needs a nonempty {k}: field")
        deps, num = field(body, "Depends on") or "", field(body, "Backlog") or ""
        if deps != "none" and (not deps or not set(re.split(r",\s*", deps)) <= seen):
            add(rm, f"{ph} dependencies must name earlier phases or be none")
        if not re.fullmatch(r"B-[1-9]\d*", num) or num in phase_bl:
            add(rm, f"{ph} needs a unique Backlog: B-n reference")
        else:
            need(num, ph, "phase", rm)
        phase_bl.add(num)
        seen.add(ph)
    for h in ("Approach", "Current phase", "Work packages", "Risks and open questions", "Verification and replanning"):
        if not section(pl_t, h).strip():
            add(pl, f"implementation plan needs a nonempty {h} section")
    cur = field(section(pl_t, "Current phase"), "Phase") or ""
    if cur not in seen:
        add(pl, "implementation plan Current phase must name a roadmap phase")
    pkgs = []
    for line in section(pl_t, "Work packages").splitlines():
        c = [x.strip() for x in line.strip().strip("|").split("|")]
        if not line.startswith("|") or c[0] == "Backlog" or set("".join(c)) <= set("-: "):
            continue
        if len(c) != 3 or not re.fullmatch(r"B-[1-9]\d*", c[0]) or not all(c):
            add(pl, "work package rows need a B-n reference, an outcome and a planned check")
            continue
        if c[0] in pkgs or c[0] in phase_bl:
            add(pl, f"work package {c[0]} must be unique and distinct from phase entries")
        pkgs.append(c[0])
        need(c[0], cur, "work package", pl)
    if not pkgs:
        add(pl, "implementation plan needs at least one current-phase work package")

def check_workspace(project, mode="auto"):
    if mode not in MODES: raise ValueError(f"mode must be one of {', '.join(MODES)}; found {mode!r}")
    root = _open_root(project)
    mode, findings, seen = (detect_mode(root) if mode == "auto" else mode), [], set()
    def add(path, reason):
        if (item := (Path(path).relative_to(root).as_posix(), reason)) not in seen:
            seen.add(item)
            findings.append({"file": item[0], "reason": item[1]})
    if mode == "quick":
        for name in QUICK_FILES:
            p = root / name
            if _unsafe(p, root): add(p, "symlinked or out-of-workspace file is not inspected")
            elif not p.is_file(): add(p, "quick start file must be a nonempty regular file")
            elif (text := _read_or_add(p, add)) is not None:
                if not text.strip(): add(p, "quick start file must be a nonempty regular file")
                elif name == "CLAUDE.md" and not re.search(r"^@AGENTS\.md\s*$", text, re.MULTILINE): add(p, "CLAUDE.md must reference @AGENTS.md")
        for d in (root / n for n in QUICK_DIRS):
            if _unsafe(d, root): add(d, "symlinked or out-of-workspace folder is not inspected")
            elif not d.is_dir(): add(d, "quick start directory is missing")
        _check_placeholders(root, add)
        _check_specs(root, set(), add, full=False)
        return {"mode": "quick", "findings": findings}
    for name in REQUIRED:
        if not (root / name).exists(): add(root / name, "missing; Project Start writes it")
    _check_placeholders(root, add)
    agents = root / "AGENTS.md"
    if agents.is_file() and not _unsafe(agents, root):
        text = _read_or_add(agents, add) or ""
        for name, pat in AGENTS_LINES.items():
            if not pat.search(text): add(agents, f"needs a filled `{name}:` line as written by Project Start")
    areas, plans = _check_domain(root, add), root / "specs/plans"
    if plans.is_dir() and plans.resolve() == plans and not _unsafe(plans, root):
        for p in (p for p in sorted(plans.glob("*.md")) if p.name != "TEMPLATE.md" and not is_link(p) and p.is_file()):
            _check_plan(p, add)
    _check_specs(root, areas, add, full=True)
    _check_decisions(root, add)
    _check_delivery(root, add)
    return {"mode": "full", "findings": findings}

def _repo_state(root):
    st = _git(root, "status", "--porcelain=v2", "--branch", "-uall", "-z", timeout=10)
    if st.returncode != 0: raise ValueError("git status failed")
    head, branch, dirty, untracked, toks, i = None, None, False, [], st.stdout.split("\0"), 0
    while i < len(toks) and toks[i]:
        t = toks[i]
        if t.startswith("# branch.oid "): head = None if t[13:].strip() == "(initial)" else t[13:].strip()
        elif t.startswith("# branch.head "): branch = None if t[14:].strip() == "(detached)" else t[14:].strip()
        elif not t.startswith("# "):
            dirty = True
            if t.startswith("? "): untracked.append(t[2:])
            elif t.startswith("2 "): i += 1
        i += 1
    return head, branch, dirty, sorted(untracked)

def _resolve_diff_base(root, branch, head, base_ref):
    if base_ref is not None:
        if head is None or not base_ref or base_ref.startswith("-"):
            raise ValueError("repository has no commits yet" if head is None else f"invalid base ref {base_ref!r}")
        res = _git(root, "rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}", timeout=10)
        if res.returncode != 0 or not res.stdout.strip():
            raise ValueError(f"cannot resolve base ref {base_ref!r}")
        mb = _git(root, "merge-base", res.stdout.strip(), head, timeout=10)
        if mb.returncode != 0 or not mb.stdout.strip():
            raise ValueError(f"no common ancestor between {base_ref!r} and HEAD")
        return mb.stdout.strip(), base_ref, "explicit-base"
    if head is None:
        return None, None, "unborn"
    sym = _git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD", timeout=10)
    cands = [r for r in (sym.stdout.strip() if sym.returncode == 0 else "", "main", "master") if r and not r.startswith("-")]
    default = next((r for r in cands if _git(root, "rev-parse", "--verify", "--quiet", f"{r}^{{commit}}", timeout=10).returncode == 0), None)
    if default and branch not in (default, default.split("/", 1)[-1]):
        mb = _git(root, "merge-base", default, head, timeout=10)
        if mb.returncode == 0 and mb.stdout.strip() and mb.stdout.strip() != head:
            return mb.stdout.strip(), default, "branch"
    return head, "HEAD", "working-tree"

def _collect_tracked(root, diff_base):
    diff_args = [EMPTY_TREE_SHA1 if diff_base is None else diff_base]
    res = _git_diff(root, "--raw", "--numstat", "-z", *diff_args)
    if res.returncode != 0 and diff_base is None:
        diff_args = [_empty_tree(root)]
        res = _git_diff(root, "--raw", "--numstat", "-z", *diff_args)
    if res.returncode != 0:
        raise ValueError("git diff failed while listing changed files")
    sym_idx = {t.split("\t", 1)[1] for t in _git(root, "ls-files", "-s", "-z", timeout=10).stdout.split("\0") if t.startswith("120000 ") and "\t" in t}
    entries, tokens, i = {}, res.stdout.split("\0"), 0
    while i < len(tokens) and re.match(r"^:[0-7]{6} [0-7]{6} ", tokens[i]):
        meta, i = tokens[i][1:].split(), i + 1
        if len(meta) < 5 or i >= len(tokens):
            break
        old_p, path = (tokens[i], tokens[i + 1]) if (meta[4][0] in ("R", "C") and i + 1 < len(tokens)) else (None, tokens[i])
        i += 2 if old_p is not None else 1
        entries[path] = {"path": path, "old_path": old_p, "status": meta[4], "added": 0, "removed": 0, "binary": False,
                         "lockfile": Path(path).name in LOCKFILES, "included": False,
                         "symlink": "120000" in meta[:2] or path in sym_idx or (old_p in sym_idx) or _unsafe(root / path, root)}
    while i < len(tokens) and tokens[i]:
        cols, i = tokens[i].split("\t", 2), i + 1
        if len(cols) == 3:
            add_s, rem_s, path = cols
            if not path and i + 1 < len(tokens):
                path, i = tokens[i + 1], i + 2
            if path in entries:
                is_bin = add_s == "-" and rem_s == "-"
                entries[path].update(binary=is_bin, added=None if is_bin else int(add_s), removed=None if is_bin else int(rem_s))
    return diff_args, sorted(entries.values(), key=lambda x: (x["binary"], x["lockfile"], x["path"]))

def _resolve_spec(root, spec_path, overflow):
    if spec_path is not None:
        raw = Path(spec_path)
        cand = raw if raw.is_absolute() else (root / raw)
        target = cand.resolve()
        if not target.is_relative_to(root) or _has_link_inside(root, cand):
            raise ValueError("spec path must stay inside the repository without symlinks")
        if not target.is_file():
            raise ValueError(f"spec file not found: {spec_path}")
    else:
        active = root / "specs/active"
        if os.path.lexists(active) and _unsafe(active, root):
            overflow.append({"path": "specs/active", "kind": "spec", "bytes": 0, "reason": "symlink"})
            return None
        cands = [p for p in (sorted(active.glob("*.md")) if active.is_dir() else []) if p.name != "README.md" and not p.name.startswith("TEMPLATE")]
        if len(cands) != 1:
            return None
        target = cands[0]
        if _unsafe(target, root):
            overflow.append({"path": target.relative_to(root).as_posix(), "kind": "spec", "bytes": 0, "reason": "symlink"})
            return None
    text = read(target)
    clipped, heading = len(raw_b := text.encode("utf-8")) > SPEC_EXCERPT_BYTES, re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    return {"path": target.relative_to(root).as_posix(), "title": heading.group(1).strip() if heading else target.stem,
            "status": field(text, "Status"), "sensitive_area": field(text, "Sensitive area"), "truncated": clipped,
            "summary": raw_b[:SPEC_EXCERPT_BYTES].decode("utf-8", errors="ignore") if clipped else text}

def build_review_package(project, *, base_ref=None, max_bytes=DEFAULT_MAX_BYTES, spec_path=None):
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("--max-bytes must be a positive integer")
    top = _git(_open_root(project), "rev-parse", "--show-toplevel", timeout=10)
    if top.returncode != 0 or not top.stdout.strip():
        raise ValueError("review-package requires a Git repository")
    root = Path(top.stdout.strip()).resolve()
    if _has_link_inside(root, Path(project).absolute()):
        raise ValueError("project folder must not traverse a symbolic link")
    head, branch, dirty, untracked_rels = _repo_state(root)
    diff_base, base_label, scope = _resolve_diff_base(root, branch, head, base_ref)
    diff_args, tracked = _collect_tracked(root, diff_base)
    overflow, chunks, used, tracked_paths = [], [], 0, {item["path"] for item in tracked}
    spec = _resolve_spec(root, spec_path, overflow)
    for item in tracked:
        old_p = item.pop("old_path")
        if item["symlink"] or item["binary"]:
            overflow.append({"path": item["path"], "kind": "tracked", "bytes": 0, "reason": "symlink" if item["symlink"] else "binary"})
            continue
        paths = [old_p, item["path"]] if (old_p and old_p not in tracked_paths) else [item["path"]]
        dr = _git_diff(root, "-U10", *diff_args, "--", *paths, timeout=20, literal_pathspecs=True)
        if dr.returncode != 0:
            overflow.append({"path": item["path"], "kind": "tracked", "status": item["status"], "bytes": 0, "reason": "git diff failed"})
        elif used + (size := len(dr.stdout.encode("utf-8"))) > max_bytes:
            overflow.append({"path": item["path"], "kind": "tracked", "status": item["status"], "bytes": size, "reason": "max-bytes budget exceeded"})
        else:
            item["included"], used = True, used + size
            chunks.append(dr.stdout)
    untracked = []
    def omit(rel, size, reason, *, binary=False, symlink=False):
        untracked.append({"path": rel, "bytes": size, "binary": binary, "symlink": symlink, "included": False})
        overflow.append({"path": rel, "kind": "untracked", "bytes": size, "reason": reason})
    for rel in untracked_rels:
        fp = root / rel
        if _unsafe(fp, root):
            omit(rel, 0, "symlink", symlink=True)
        elif fp.is_file():
            size = fp.stat().st_size
            with open(fp, "rb") as stream:
                is_bin = b"\x00" in stream.read(min(size, 8192))
            if is_bin or used + size > max_bytes:
                omit(rel, size, "binary" if is_bin else "max-bytes budget exceeded", binary=is_bin)
            elif used + (enc := len((preview := fp.read_bytes().decode("utf-8", errors="replace")).encode("utf-8"))) > max_bytes:
                omit(rel, enc, "max-bytes budget exceeded")
            else:
                untracked.append({"path": rel, "bytes": enc, "binary": False, "symlink": False, "included": True, "preview": preview})
                used += enc
    return {"project": str(root), "branch": branch, "head": head, "base_ref": base_label, "merge_base": diff_base,
            "scope": scope, "dirty": dirty, "spec": spec, "tracked_files": tracked, "untracked_files": untracked,
            "diff": "".join(chunks), "overflow": overflow,
            "budget": {"max_bytes": max_bytes, "used_bytes": used, "omitted_count": len(overflow), "truncated": bool(overflow)}}

def render_review_markdown(pkg):
    b = pkg["budget"]
    lines = ["# Review package", "",
             f"- Branch: `{pkg['branch'] or 'DETACHED'}` · HEAD: `{(pkg['head'] or 'none')[:12]}`",
             f"- Base: `{pkg['base_ref'] or 'none'}` (`{(pkg['merge_base'] or 'none')[:12]}`) · Scope: `{pkg['scope']}` · Dirty: `{pkg['dirty']}`",
             f"- Budget: {b['used_bytes']} / {b['max_bytes']} bytes · Omitted: {b['omitted_count']}", ""]
    if pkg["spec"]:
        lines += [f"## Spec summary ({pkg['spec']['path']})", "", pkg["spec"]["summary"].rstrip(), ""]
    lines += ["## Changed tracked files", ""]
    if pkg["tracked_files"]:
        lines += ["| Status | +/- | Path | Included |", "|---|---|---|---|"]
        for f in pkg["tracked_files"]:
            stat = "bin" if f["binary"] else f"+{f['added']}/-{f['removed']}"
            lines.append(f"| {f['status']} | {stat} | `{f['path']}` | {'yes' if f['included'] else 'no'} |")
    else:
        lines.append("None.")
    lines += ["", "## Untracked files", ""] + ([f"- `{f['path']}` ({f['bytes']} bytes, {'included' if f['included'] else 'omitted'})" for f in pkg["untracked_files"]] or ["None."])
    lines += ["", "## Overflow manifest", ""] + ([f"- `{o['path']}` ({o['kind']}, {o['bytes']} bytes): {o['reason']}" for o in pkg["overflow"]] or ["None."])
    lines += ["", "## Unified diff (-U10)", ""]
    fn = _fence(pkg["diff"]) if pkg["diff"] else ""
    lines += ([f"{fn}diff", pkg["diff"].rstrip("\n"), fn] if pkg["diff"] else ["No inline tracked diff."])
    for u in (x for x in pkg["untracked_files"] if x.get("included")):
        ufn = _fence(u["preview"])
        lines += ["", f"### Untracked: `{u['path']}`", ufn, u["preview"].rstrip("\n"), ufn]
    return "\n".join(lines) + "\n"

def main(argv=None):
    configure_utf8_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    bare = bool(raw_argv and (raw_argv[0] not in (*SUBCOMMANDS, "-h", "--help")
                              or (raw_argv[0] in SUBCOMMANDS and len(raw_argv) == 1 and Path(raw_argv[0]).is_dir())))
    if bare: raw_argv = ["check", *raw_argv]
    parser = argparse.ArgumentParser(description="Validate a Brain project workspace or build a bounded Git review package")
    cmds = parser.add_subparsers(dest="command", required=True)
    chk = cmds.add_parser("check", help="validate quick or full workspace structure")
    for flag, kw in (("project", {"type": Path}), ("--mode", {"choices": MODES, "default": "auto", "help": "validation mode"})):
        chk.add_argument(flag, **kw)
    rev = cmds.add_parser("review-package", help="build a read-only budgeted Git diff package")
    for flag, kw in (("project", {"type": Path}), ("--base", {"help": "base Git ref"}), ("--max-bytes", {"type": int, "default": DEFAULT_MAX_BYTES}),
                     ("--spec", {"help": "optional inside-repo spec path"}), ("--json", {"action": "store_true", "dest": "as_json"})):
        rev.add_argument(flag, **kw)
    args = parser.parse_args(raw_argv)
    try:
        if args.command == "check":
            report = check_workspace(args.project, mode=args.mode)
            print(json.dumps({"findings": report["findings"]} if (bare and report["mode"] == "full") else report, indent=2, ensure_ascii=bare))
            return 1 if report["findings"] else 0
        pkg = build_review_package(args.project, base_ref=args.base, max_bytes=args.max_bytes, spec_path=args.spec)
        if args.as_json: print(json.dumps(pkg, indent=2, ensure_ascii=False))
        else: sys.stdout.write(render_review_markdown(pkg))
        return 0
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"Cannot check the workspace: {error}", file=sys.stderr)
        return 2

if __name__ == "__main__":
    sys.exit(main())
