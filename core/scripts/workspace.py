import argparse, fnmatch, json, os, re, subprocess, sys
from pathlib import Path

sys.path[:0] = [s for s in (str(Path(__file__).resolve().parent),) if s not in sys.path]
from _common import configure_utf8_stdio, is_link, iter_markdown_notes, run_git
import _review_package
from _review_package import (COMMENT, DEFAULT_MAX_BYTES, EMPTY_TREE_SHA1, LOCKFILES, SPEC_EXCERPT_BYTES,
                             _has_link_inside, _open_root, _resolve_spec, _unsafe, field, read, render_review_markdown, section)

REQUIRED = ("AGENTS.md", "CLAUDE.md", "docs/product.md", "docs/domain.md", "docs/architecture.md", "docs/conventions.md",
            "docs/testing.md", "docs/security.md", "docs/git.md", "docs/process.md", "docs/decisions/README.md",
            "specs/README.md", "specs/backlog.md", "specs/active", "specs/done", "specs/plans")
QUICK_FILES, QUICK_DIRS = ("AGENTS.md", "CLAUDE.md", "docs/architecture.md", "specs/backlog.md"), ("specs/active", "specs/done")
FULL_MARKERS, MODES, SUBCOMMANDS = ("docs/process.md", "specs/plans"), ("auto", "quick", "full"), ("check", "review-package")
NESTED_SKIP = frozenset({"docs", "specs", "node_modules", "__pycache__", "venv", "dist", "build", "target", "out", "coverage"})
PLACEHOLDER = re.compile(r"\b(PROJECT_NAME|PROJECT_SUMMARY|CHAT_LANGUAGE|DOCS_LANGUAGE|VERIFY_COMMAND|COMMIT_RULE|TRIVIAL_POLICY|NEXT_COMMAND)\b")
MODE_PLACEHOLDER = re.compile(r"(?:^Mode:\s*(?:\{\{\s*|<)?MODE(?:\s*\}\}|>)?\b|\{\{\s*MODE\s*\}\}|<MODE>)", re.MULTILINE)
FULL_MODE_RE = re.compile(r"^Mode:[ \t]*(?:lite|strict)\b", re.MULTILINE)
AGENTS_LINES = {"Mode": re.compile(r"^Mode: (lite|strict)\b", re.MULTILINE),
                "Language": re.compile(r"^Language: chat=\S[^·\n]* · docs=\S", re.MULTILINE),
                "Verification command": re.compile(r"^Verification command: `[^`\n]+`", re.MULTILINE)}
ID_LINE, SPEC_NAME, DECISION_NAME = re.compile(r"^- (BR|INV|SA)-(\d+) — ", re.MULTILINE), re.compile(r"(\d{4})-.+\.md"), re.compile(r"(\d{3,4})-.+\.md")
SPEC_STATUS, PLAN_STATUS = ("Draft", "Approved", "In progress", "Shipped"), ("Awaiting approval", "Approved", "Superseded")
APPROVER, DECISION_STATUS = re.compile(r".*\S, \d{4}-\d{2}-\d{2}"), re.compile(r"Proposed|Accepted|Superseded by (\d{3,4})")
SEVERITY, VERDICT = ("Critical", "High", "Medium", "Low", "Info"), frozenset({"real", "fix", "noise", "ignore", "defer", "investigate"})
DIFF_CONFIG = ("-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false", "-c", "diff.renames=true")
DIFF_FLAGS = ("--no-ext-diff", "--no-textconv", "--color=never")

def _git(root, *args, timeout=15, literal_pathspecs=False):
    return run_git(root, "-c", "core.quotePath=false", *args, timeout=timeout, literal_pathspecs=literal_pathspecs, check=False, optional_locks=True)
def _git_diff(root, *args, timeout=15, literal_pathspecs=False):
    return _git(root, *DIFF_CONFIG, "diff", *DIFF_FLAGS, *args, timeout=timeout, literal_pathspecs=literal_pathspecs)

def detect_mode(root):
    if any(os.path.lexists(root / m) for m in FULL_MARKERS): return "full"
    try: return "full" if ((p := root / "AGENTS.md").is_file() and not _unsafe(p, root) and FULL_MODE_RE.search(COMMENT.sub("", read(p)))) else "quick"
    except (OSError, UnicodeDecodeError): return "quick"

def _read_or_add(path, add):
    try: return read(path)
    except (OSError, UnicodeDecodeError) as error:
        add(path, f"cannot read file as UTF-8: {error}")
        return None

def _iter_safe_subdirs(parent):
    try: entries = sorted(parent.iterdir())
    except OSError: return ()
    return [d for d in entries if not d.name.startswith(".") and d.name not in NESTED_SKIP and not is_link(d) and d.is_dir()]

def _nested_monorepo_agents(root):
    dirs = [d for d1 in _iter_safe_subdirs(root) for d in (d1, *_iter_safe_subdirs(d1))]
    cands = [a for d in dirs if os.path.lexists(a := d / "AGENTS.md") and not is_link(a) and a.is_file() and not _unsafe(a, root)]
    if not cands: return []
    rels = [c.relative_to(root).as_posix() for c in cands]
    ci = _git(root, "check-ignore", "-z", "--", *rels, timeout=5, literal_pathspecs=True)
    if ci.returncode in (0, 1):
        ignored = {p for p in ci.stdout.split("\0") if p}
    else:
        gi = root / ".gitignore"
        pats = [ln.strip().strip("/") for ln in (read(gi).splitlines() if gi.is_file() and not _unsafe(gi, root) else [])
                if ln.strip() and not ln.lstrip().startswith(("#", "!"))]
        ignored = {r for r in rels if any(fnmatch.fnmatch(r, p) or any(fnmatch.fnmatch(s, p) for s in r.split("/")[:-1]) for p in pats)}
    return [c for c, r in zip(cands, rels) if r not in ignored]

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
    for path in [*files, *_nested_monorepo_agents(root)]:
        if (text := _read_or_add(path, add)) is not None:
            for name in sorted(set(PLACEHOLDER.findall(text)) | ({"MODE"} if MODE_PLACEHOLDER.search(text) else set())):
                add(path, f"placeholder {name} was never replaced")

def _triage_rows(text):
    rows = [[c.strip() for c in ln.strip().strip("|").split("|")]
            for ln in COMMENT.sub("", section(text, "Triage")).splitlines() if ln.startswith("|")]
    return [c for c in rows if c[0] != "Finding" and not set("".join(c)) <= set("-: ")]

def _check_domain(root, add, *, allow_id_gaps=False):
    path = root / "docs/domain.md"
    if not path.is_file() or _unsafe(path, root): return set()
    text, numbers = COMMENT.sub("", read(path)), {}
    for prefix, num in ID_LINE.findall(text):
        numbers.setdefault(prefix, []).append(int(num))
    for prefix, found in numbers.items():
        if allow_id_gaps:
            if any(n < 1 for n in found) or any(a >= b for a, b in zip(found, found[1:])):
                add(path, f"{prefix} ids must increase monotonically without repeats; found {found}")
        elif found != list(range(1, len(found) + 1)):
            add(path, f"{prefix} ids must run 1, 2, 3 ... without gaps or repeats; found {found}")
    areas = section(text, "Sensitive areas")
    listed, none = re.findall(r"^- SA-\d+ — ", areas, re.MULTILINE), re.findall(r"^- none\s*$", areas, re.MULTILINE)
    if bool(listed) == bool(none) or len(none) > 1:
        add(path, "Sensitive areas must list SA-n lines or be exactly `- none`, not both and not empty")
    return {f"SA-{n}" for n in numbers.get("SA", [])}

def _check_backlog(root, add):
    bl_p = root / "specs/backlog.md"
    if not bl_p.is_file() or _unsafe(bl_p, root) or (raw := _read_or_add(bl_p, add)) is None: return {}
    bl_t, entries, nums = COMMENT.sub("", raw), {}, []
    for bid, digits, body in re.findall(r"^- \*\*(B-(\d+))\*\* (.+)$", bl_t, re.MULTILINE):
        add(bl_p, f"duplicate backlog id {bid}") if bid in entries else entries.setdefault(bid, body)
        nums.append(int(digits))
    if any(n < 1 for n in nums) or any(a > b for a, b in zip(nums, nums[1:])):
        add(bl_p, f"backlog ids must increase monotonically from B-1; found {[f'B-{n}' for n in nums]}")
    return entries

def _check_plan(path, add):
    text = read(path)
    status, approver = field(text, "Status"), field(text, "Approved by / on")
    if status not in PLAN_STATUS: add(path, f"plan Status must be one of {', '.join(PLAN_STATUS)}; found {status!r}")
    elif status == "Approved" and not APPROVER.fullmatch(approver or ""): add(path, "an Approved plan needs `Approved by / on: <name>, <YYYY-MM-DD>`")
    elif status == "Awaiting approval" and approver != "—": add(path, "a plan awaiting approval keeps `Approved by / on: —`")
    for cells in _triage_rows(text):
        if len(cells) != 5: add(path, f"triage row needs five cells: {' | '.join(cells)}")
        elif cells[1] not in SEVERITY or (cells[2] and cells[2] not in VERDICT): add(path, f"triage row has an unknown severity or verdict: {' | '.join(cells)}")

def _check_specs(root, areas, add, *, full):
    seen = {}
    for folder in ("active", "done"):
        directory = root / "specs" / folder
        if os.path.lexists(directory) and _unsafe(directory, root):
            add(directory, "symlinked or out-of-workspace folder is not inspected")
            continue
        for path in (sorted(directory.glob("*.md")) if directory.is_dir() else ()):
            if path.name == "README.md" or (not full and path.name.startswith("TEMPLATE")): continue
            if _unsafe(path, root): add(path, "symlinked or out-of-workspace file is not inspected")
            elif not (m := SPEC_NAME.fullmatch(path.name)): add(path, "spec file names look like NNNN-short-name.md")
            else:
                if m.group(1) in seen: add(path, f"spec number {m.group(1)} is also used by {seen[m.group(1)]}")
                seen[m.group(1)] = path.relative_to(root).as_posix()
                if not full: continue
                text = read(path)
                status, sc, touched = field(text, "Status"), field(text, "Self-check"), field(text, "Sensitive area") or ""
                if status not in SPEC_STATUS: add(path, f"spec Status must be one of {', '.join(SPEC_STATUS)}; found {status!r}")
                elif (folder == "done") != (status == "Shipped"): add(path, "a spec is Shipped exactly when it is in specs/done/")
                if field(text, "Mode") not in ("lite", "strict"): add(path, "spec Mode must be lite or strict")
                if sc not in ("pending", "done"): add(path, "spec Self-check must be pending or done")
                elif status in SPEC_STATUS[1:] and sc != "done": add(path, "a spec past Draft needs `Self-check: done`")
                if touched != "none" and (not touched or not set(re.split(r",\s*", touched)) <= areas):
                    add(path, f"Sensitive area must be none or SA-n ids listed in docs/domain.md; found {touched!r}")
                if status not in ("In progress", "Shipped"): continue
                ref, plans = Path(field(text, "Plan") or ""), root / "specs/plans"
                plan, valid_names = root / ref, (f"{m.group(1)}-plan.md", f"{path.stem}-plan.md")
                if ref.parent != Path("specs/plans") or ref.suffix != ".md" or ref.name in ("TEMPLATE.md", "README.md") or plans.resolve() != plans or _unsafe(plan, root):
                    add(path, "Plan must point to a local Markdown file directly in specs/plans/")
                elif ref.name not in valid_names:
                    add(path, f"Plan filename must be {valid_names[0]} or {valid_names[1]}; found {ref.name!r}")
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
    if not folder.is_dir() or _unsafe(folder, root): return
    idx = folder / "README.md"
    index = read(idx) if idx.is_file() and not _unsafe(idx, root) else ""
    recs = [p for p in sorted(folder.glob("*.md")) if p.name not in ("README.md", "TEMPLATE.md") and not is_link(p)]
    nums = {m.group(1) for p in recs if (m := DECISION_NAME.fullmatch(p.name))}
    for p in recs:
        if not (m := DECISION_NAME.fullmatch(p.name)):
            add(p, "decision file names look like NNN-short-name.md or NNNN-short-name.md")
            continue
        num, st = m.group(1), DECISION_STATUS.fullmatch(field(read(p), "Status") or "")
        if not st: add(p, "decision Status must be Proposed, Accepted or Superseded by NNNN")
        elif st.group(1) and st.group(1) not in nums: add(p, f"superseding record {st.group(1)} does not exist")
        if not re.search(rf"^\|\s*\[?(?:ADR-)?{re.escape(num)}\b", index, re.MULTILINE):
            add(p, "decision has no row in docs/decisions/README.md")

def _check_delivery(root, add, entries):
    rm, pl = root / "docs/roadmap.md", root / "docs/implementation-plan.md"
    if not any(os.path.lexists(p) for p in (rm, pl)): return
    if any(_unsafe(p, root) or not p.is_file() for p in (rm, pl)):
        return add(rm if (_unsafe(rm, root) or not rm.is_file()) else pl, "delivery planning needs both local roadmap.md and implementation-plan.md files")
    rm_t, pl_t = COMMENT.sub("", read(rm)), COMMENT.sub("", read(pl))
    def need(num, phase, kind, src):
        b = entries.get(num, "")
        if not re.search(rf"\bPhase: {re.escape(phase)}(?=\s|$)", b) or not re.search(rf"\bKind: {re.escape(kind)}(?=\s*(?:—|$))", b):
            add(src, f"{num} needs a backlog entry with Phase: {phase} and Kind: {kind}")
    phases = re.findall(r"^## (P-[1-9]\d*) — [^\n]+\n(.*?)(?=^## |\Z)", rm_t, re.MULTILINE | re.DOTALL)
    if not phases or phases[0][0] != "P-1": add(rm, "roadmap needs phases starting with P-1")
    seen, phase_bl = set(), set()
    for ph, body in phases:
        if ph in seen: add(rm, f"duplicate phase id {ph}")
        for k in ("Goal", "Scope", "Deliverable", "Depends on", "Done when", "Out of scope", "Backlog"):
            if not field(body, k): add(rm, f"{ph} needs a nonempty {k}: field")
        deps, num = field(body, "Depends on") or "", field(body, "Backlog") or ""
        if deps != "none" and (not deps or not set(re.split(r",\s*", deps)) <= seen): add(rm, f"{ph} dependencies must name earlier phases or be none")
        if not re.fullmatch(r"B-[1-9]\d*", num) or num in phase_bl: add(rm, f"{ph} needs a unique Backlog: B-n reference")
        else: need(num, ph, "phase", rm)
        phase_bl.add(num)
        seen.add(ph)
    for h in ("Approach", "Current phase", "Work packages", "Risks and open questions", "Verification and replanning"):
        if not section(pl_t, h).strip(): add(pl, f"implementation plan needs a nonempty {h} section")
    cur = field(section(pl_t, "Current phase"), "Phase") or ""
    if cur not in seen: add(pl, "implementation plan Current phase must name a roadmap phase")
    pkgs = []
    for line in section(pl_t, "Work packages").splitlines():
        c = [x.strip() for x in line.strip().strip("|").split("|")]
        if not line.startswith("|") or c[0] == "Backlog" or set("".join(c)) <= set("-: "): continue
        if len(c) != 3 or not re.fullmatch(r"B-[1-9]\d*", c[0]) or not all(c):
            add(pl, "work package rows need a B-n reference, an outcome and a planned check")
            continue
        if c[0] in pkgs or c[0] in phase_bl: add(pl, f"work package {c[0]} must be unique and distinct from phase entries")
        pkgs.append(c[0])
        need(c[0], cur, "work package", pl)
    if not pkgs: add(pl, "implementation plan needs at least one current-phase work package")

def check_workspace(project, mode="auto", *, allow_id_gaps=False):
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
        _check_backlog(root, add)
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
    areas, entries, plans = _check_domain(root, add, allow_id_gaps=allow_id_gaps), _check_backlog(root, add), root / "specs/plans"
    if plans.is_dir() and plans.resolve() == plans and not _unsafe(plans, root):
        for p in (p for p in sorted(plans.glob("*.md")) if p.name not in ("TEMPLATE.md", "README.md") and not is_link(p) and p.is_file()):
            _check_plan(p, add)
    _check_specs(root, areas, add, full=True)
    _check_decisions(root, add)
    _check_delivery(root, add, entries)
    return {"mode": "full", "findings": findings}

def _resolve_diff_base(root, branch, head, base_ref):
    return _review_package.resolve_diff_base(root, branch, head, base_ref, git_fn=_git)

def build_review_package(project, *, base_ref=None, max_bytes=DEFAULT_MAX_BYTES, spec_path=None):
    return _review_package.build_review_package(
        project, base_ref=base_ref, max_bytes=max_bytes, spec_path=spec_path,
        git_fn=_git, git_diff_fn=_git_diff, resolve_base_fn=_resolve_diff_base, empty_tree_sha1=EMPTY_TREE_SHA1,
    )

def main(argv=None):
    configure_utf8_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    bare = bool(raw_argv and (raw_argv[0] not in (*SUBCOMMANDS, "-h", "--help")
                              or (raw_argv[0] in SUBCOMMANDS and len(raw_argv) == 1 and Path(raw_argv[0]).is_dir())))
    if bare: raw_argv = ["check", *raw_argv]
    parser = argparse.ArgumentParser(description="Validate a Brain project workspace or build a bounded Git review package")
    cmds = parser.add_subparsers(dest="command", required=True)
    chk = cmds.add_parser("check", help="validate quick or full workspace structure")
    chk.add_argument("project", type=Path)
    chk.add_argument("--mode", choices=MODES, default="auto", help="validation mode")
    chk.add_argument("--allow-id-gaps", action="store_true", help="allow monotonic domain ID gaps from retired items")
    rev = cmds.add_parser("review-package", help="build a read-only budgeted Git diff package")
    for flag, kw in (("project", {"type": Path}), ("--base", {"help": "base Git ref"}), ("--max-bytes", {"type": int, "default": DEFAULT_MAX_BYTES}),
                     ("--spec", {"help": "optional inside-repo spec path"}), ("--json", {"action": "store_true", "dest": "as_json"})):
        rev.add_argument(flag, **kw)
    args = parser.parse_args(raw_argv)
    try:
        if args.command == "check":
            report = check_workspace(args.project, mode=args.mode, allow_id_gaps=args.allow_id_gaps)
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
