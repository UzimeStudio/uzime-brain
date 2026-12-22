import os, re, subprocess, sys
from pathlib import Path, PurePosixPath

sys.path[:0] = [s for s in (str(Path(__file__).resolve().parent),) if s not in sys.path]
from _common import clean_git_env, has_symlink_ancestor, is_link

LOCKFILES = frozenset({"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "Cargo.lock", "uv.lock",
                       "poetry.lock", "Pipfile.lock", "Gemfile.lock", "composer.lock", "go.sum"})
EMPTY_TREE_SHA1 = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
DEFAULT_MAX_BYTES, SPEC_EXCERPT_BYTES = 65_536, 4_000
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
GENERIC_BRANCH_TOKENS = frozenset({"feat", "feature", "fix", "bugfix", "hotfix", "chore", "docs", "refactor",
                                   "test", "tests", "release", "main", "master", "trunk", "develop", "dev", "spec", "specs"})
TEST_DIRS = frozenset({"test", "tests", "__tests__", "spec", "e2e", "cypress", "playwright"})
TEST_SUFFIXES = ("_test.py", "_tests.py", "_test.go", "_test.rs", ".test.ts", ".test.tsx",
                 ".test.js", ".test.jsx", ".spec.ts", ".spec.tsx", ".spec.js", ".spec.jsx", "_spec.rb")
PROSE_SUFFIXES = (".md", ".mdx", ".rst", ".txt", ".adoc")

def read(path): return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
def field(text, name): return m.group(1) if (m := re.search(rf"^{re.escape(name)}: *(.*?) *$", text, re.MULTILINE)) else None
def section(text, heading): return m.group(1) if (m := re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)) else ""
def _fence(text): return "`" * max(3, max((len(r) for r in re.findall(r"`+", text)), default=0) + 1)
def _unsafe(path, root): return has_symlink_ancestor(path, root) or (os.path.lexists(path) and not path.resolve().is_relative_to(root))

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

def _empty_tree(root):
    res = subprocess.run(["git", "-C", str(root), "hash-object", "-t", "tree", "--stdin"], input="",
                         capture_output=True, text=True, encoding="utf-8", errors="replace", env=clean_git_env(), timeout=10)
    if res.returncode != 0 or not res.stdout.strip():
        raise ValueError("cannot compute Git empty tree hash")
    return res.stdout.strip()

def resolve_diff_base(root, branch, head, base_ref, *, git_fn):
    if base_ref is not None:
        if head is None or not base_ref or base_ref.startswith("-"):
            raise ValueError("repository has no commits yet" if head is None else f"invalid base ref {base_ref!r}")
        res = git_fn(root, "rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}", timeout=10)
        if res.returncode != 0 or not res.stdout.strip():
            raise ValueError(f"cannot resolve base ref {base_ref!r}")
        mb = git_fn(root, "merge-base", res.stdout.strip(), head, timeout=10)
        if mb.returncode != 0 or not mb.stdout.strip():
            raise ValueError(f"no common ancestor between {base_ref!r} and HEAD")
        return mb.stdout.strip(), base_ref, "explicit-base"
    if head is None:
        return None, None, "unborn"
    sym = git_fn(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD", timeout=10)
    cands = [r for r in (sym.stdout.strip() if sym.returncode == 0 else "", "main", "master") if r and not r.startswith("-")]
    default = next((r for r in cands if git_fn(root, "rev-parse", "--verify", "--quiet", f"{r}^{{commit}}", timeout=10).returncode == 0), None)
    if default and branch not in (default, default.split("/", 1)[-1]):
        mb = git_fn(root, "merge-base", default, head, timeout=10)
        if mb.returncode == 0 and mb.stdout.strip() and mb.stdout.strip() != head:
            return mb.stdout.strip(), default, "branch"
    return head, "HEAD", "working-tree"

def _repo_state(root, git_fn, *, scope_subdir=None):
    scope_args = ("--", scope_subdir) if scope_subdir else ()
    st = git_fn(root, "status", "--porcelain=v2", "--branch", "-uall", "-z", *scope_args,
                timeout=10, literal_pathspecs=bool(scope_subdir))
    if st.returncode != 0:
        raise ValueError("git status failed")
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

def _collect_tracked(root, diff_base, *, git_fn, git_diff_fn, empty_tree_sha1=EMPTY_TREE_SHA1, scope_subdir=None):
    scope_args = ("--", scope_subdir) if scope_subdir else ()
    lit = bool(scope_subdir)
    diff_args = [empty_tree_sha1 if diff_base is None else diff_base]
    res = git_diff_fn(root, "--raw", "--numstat", "-z", *diff_args, *scope_args, literal_pathspecs=lit)
    if res.returncode != 0 and diff_base is None:
        diff_args = [_empty_tree(root)]
        res = git_diff_fn(root, "--raw", "--numstat", "-z", *diff_args, *scope_args, literal_pathspecs=lit)
    if res.returncode != 0:
        raise ValueError("git diff failed while listing changed files")
    ls_out = git_fn(root, "ls-files", "-s", "-z", *scope_args, timeout=10, literal_pathspecs=lit).stdout
    sym_idx = {t.split("\t", 1)[1] for t in ls_out.split("\0") if t.startswith("120000 ") and "\t" in t}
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
    return diff_args, list(entries.values())

def _match_spec_by_branch(cands, branch):
    if not branch:
        return None
    b_low = branch.lower()
    b_toks = [t for t in re.split(r"[^a-z0-9]+", b_low) if t]
    b_nums = {int(t) for t in b_toks if t.isdigit()}
    b_words = {t for t in b_toks if not t.isdigit() and t not in GENERIC_BRANCH_TOKENS}
    id_hits = []
    for p in cands:
        stem = p.stem.lower()
        m = re.match(r"^(\d+)-(.+)$", stem)
        if stem in b_low or (m and (m.group(1) in b_toks or int(m.group(1)) in b_nums)):
            id_hits.append(p)
    if len(id_hits) == 1:
        return id_hits[0]
    if len(id_hits) > 1:
        return None
    slug_hits = []
    for p in cands:
        stem = p.stem.lower()
        m = re.match(r"^(\d+)-(.+)$", stem)
        slug = m.group(2) if m else stem
        s_toks = [t for t in re.split(r"[^a-z0-9]+", slug) if len(t) >= 3 and t not in GENERIC_BRANCH_TOKENS]
        if s_toks and any(t in b_words for t in s_toks):
            slug_hits.append(p)
    return slug_hits[0] if len(slug_hits) == 1 else None

def _resolve_spec_with_text(root, spec_path, overflow, *, tracked_paths=(), branch=None, scope_subdir=None):
    if spec_path is not None:
        raw = Path(spec_path)
        if raw.is_absolute():
            cand = raw
        elif scope_subdir and os.path.lexists(root / scope_subdir / raw):
            cand = root / scope_subdir / raw
        else:
            cand = root / raw
        target = cand.resolve()
        if not target.is_relative_to(root) or _has_link_inside(root, cand):
            raise ValueError("spec path must stay inside the repository without symlinks")
        if not target.is_file():
            raise ValueError(f"spec file not found: {spec_path}")
    else:
        active_rel, cands = None, []
        if scope_subdir:
            sub_active = root / scope_subdir / "specs/active"
            if os.path.lexists(sub_active) and _unsafe(sub_active, root):
                overflow.append({"path": f"{scope_subdir}/specs/active", "kind": "spec", "bytes": 0, "reason": "symlink"})
                return None, ""
            sub_cands = [p for p in (sorted(sub_active.glob("*.md")) if sub_active.is_dir() else [])
                         if p.name != "README.md" and not p.name.startswith("TEMPLATE")]
            if sub_cands:
                active_rel, cands = f"{scope_subdir}/specs/active", sub_cands
        if active_rel is None:
            active = root / "specs/active"
            if os.path.lexists(active) and _unsafe(active, root):
                overflow.append({"path": "specs/active", "kind": "spec", "bytes": 0, "reason": "symlink"})
                return None, ""
            active_rel = "specs/active"
            cands = [p for p in (sorted(active.glob("*.md")) if active.is_dir() else [])
                     if p.name != "README.md" and not p.name.startswith("TEMPLATE")]
        if not cands:
            return None, ""
        if len(cands) == 1:
            target = cands[0]
        else:
            tracked_set = set(tracked_paths or ())
            mod = [p for p in cands if p.relative_to(root).as_posix() in tracked_set]
            target = mod[0] if len(mod) == 1 else _match_spec_by_branch(cands, branch)
            if target is None:
                overflow.append({"path": active_rel, "kind": "spec", "bytes": 0, "reason": "ambiguous active specs; pass --spec"})
                return None, ""
        if _unsafe(target, root):
            overflow.append({"path": target.relative_to(root).as_posix(), "kind": "spec", "bytes": 0, "reason": "symlink"})
            return None, ""
    text = read(target)
    clipped, heading = len(raw_b := text.encode("utf-8")) > SPEC_EXCERPT_BYTES, re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    return {"path": target.relative_to(root).as_posix(), "title": heading.group(1).strip() if heading else target.stem,
            "status": field(text, "Status"), "sensitive_area": field(text, "Sensitive area"), "truncated": clipped,
            "summary": raw_b[:SPEC_EXCERPT_BYTES].decode("utf-8", errors="ignore") if clipped else text}, text

def _resolve_spec(root, spec_path, overflow, *, tracked_paths=(), branch=None, scope_subdir=None):
    spec, _ = _resolve_spec_with_text(root, spec_path, overflow, tracked_paths=tracked_paths, branch=branch, scope_subdir=scope_subdir)
    return spec

def _harvest_paths(blob, exact_paths, dir_prefixes):
    for raw_tok in re.findall(r"`([^`\n]+)`", blob):
        tok = raw_tok.strip().strip(".,:;()[]{}").replace("\\", "/").strip("/")
        if tok and not tok.startswith("-") and ("/" in tok or "." in tok):
            exact_paths.add(tok)
            if raw_tok.strip().endswith("/") or ("/" in tok and "." not in PurePosixPath(tok).name):
                dir_prefixes.add(tok)
    for raw_tok in re.findall(r"(?<![A-Za-z0-9_:/.-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+/?)", blob):
        tok = raw_tok.rstrip(".,:;)]}").strip("/")
        if tok and not tok.startswith(("http", "specs/plans")):
            exact_paths.add(tok)
            if raw_tok.endswith("/") or "." not in PurePosixPath(tok).name:
                dir_prefixes.add(tok)

def _extract_tier0_cites(root, spec, spec_text, scope_subdir=None):
    exact_paths, dir_prefixes = set(), set()
    if spec_text:
        _harvest_paths(COMMENT.sub("", spec_text), exact_paths, dir_prefixes)
    sa_raw = (spec or {}).get("sensitive_area") or ""
    wanted_sa = {s for s in re.findall(r"\bSA-\d+\b", sa_raw)} if (sa_raw and sa_raw.strip().lower() != "none") else None
    doc_rels = ["docs/domain.md", "docs/architecture.md"]
    if scope_subdir:
        doc_rels.extend([f"{scope_subdir}/docs/domain.md", f"{scope_subdir}/docs/architecture.md"])
    for rel in doc_rels:
        doc_p = root / rel
        if doc_p.is_file() and not _unsafe(doc_p, root):
            try:
                sa_sec = section(COMMENT.sub("", read(doc_p)), "Sensitive areas")
            except (OSError, UnicodeDecodeError):
                continue
            for sa_id, sa_body in re.findall(r"^- (SA-\d+)\s*[—–-]\s*(.+)$", sa_sec, re.MULTILINE):
                if wanted_sa is None or sa_id in wanted_sa:
                    _harvest_paths(sa_body, exact_paths, dir_prefixes)
    if spec:
        exact_paths.discard(spec["path"])
    return frozenset(exact_paths), frozenset(dir_prefixes)

def _classify_tier(path, exact_paths=frozenset(), dir_prefixes=frozenset(), scope_subdir=None):
    parts = PurePosixPath(path).parts
    name = parts[-1]
    low_name = name.lower()
    if name in LOCKFILES:
        return 4
    cands = (path, path[len(scope_subdir) + 1:]) if (scope_subdir and path.startswith(scope_subdir + "/")) else (path,)
    if any(c in exact_paths or any(c == d or c.startswith(d + "/") for d in dir_prefixes) for c in cands):
        return 0
    if low_name.endswith(PROSE_SUFFIXES) or any(seg.lower() in ("docs", "doc") for seg in parts[:-1]):
        return 3
    if (any(seg.lower() in TEST_DIRS for seg in parts[:-1]) or low_name == "conftest.py"
            or low_name.startswith(("test_", "tests_")) or low_name.endswith(TEST_SUFFIXES)):
        return 2
    return 1

def _git_quote_path(prefix_path):
    if any(ch in prefix_path for ch in ("\\", '"', "\t", "\n")):
        esc = prefix_path.replace("\\", "\\\\").replace('"', '\\"').replace("\t", "\\t").replace("\n", "\\n")
        return f'"{esc}"'
    return prefix_path

def _parse_diff_stream(raw_diff, eligible):
    header_map, eligible_paths = {}, {item["path"] for item in eligible}
    for item in eligible:
        p, old_p = item["path"], item["old_path"] or item["path"]
        header_map[f"diff --git {_git_quote_path('a/' + old_p)} {_git_quote_path('b/' + p)}"] = p
        header_map[f"diff --git {_git_quote_path('a/' + p)} {_git_quote_path('b/' + p)}"] = p
    chunks, cur_path, cur_buf, in_hunk = {}, None, [], False
    def flush():
        if cur_path is not None and cur_buf and cur_path not in chunks:
            chunks[cur_path] = "".join(cur_buf)
    for line in raw_diff.splitlines(keepends=True):
        if line.startswith("diff --git "):
            flush()
            cur_path, cur_buf, in_hunk = header_map.get(line.rstrip("\r\n")), [line], False
            continue
        if not cur_buf:
            continue
        cur_buf.append(line)
        if line.startswith("@@ "):
            in_hunk = True
        elif not in_hunk and cur_path is None:
            for prefix in ("rename to ", "copy to ", "+++ b/"):
                if line.startswith(prefix):
                    cand = line[len(prefix):].rstrip("\r\n")
                    if cand in eligible_paths and cand not in chunks:
                        cur_path = cand
                    break
    flush()
    return chunks

def build_review_package(project, *, base_ref=None, max_bytes=DEFAULT_MAX_BYTES, spec_path=None,
                         git_fn, git_diff_fn, resolve_base_fn, empty_tree_sha1=EMPTY_TREE_SHA1):
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("--max-bytes must be a positive integer")
    project_dir = _open_root(project)
    top = git_fn(project_dir, "rev-parse", "--show-toplevel", timeout=10)
    if top.returncode != 0 or not top.stdout.strip():
        raise ValueError("review-package requires a Git repository")
    root = Path(top.stdout.strip()).resolve()
    if not project_dir.is_relative_to(root) or _has_link_inside(root, Path(project).absolute()) or _unsafe(project_dir, root):
        raise ValueError("project folder must not traverse a symbolic link")
    scope_subdir = project_dir.relative_to(root).as_posix() if project_dir != root else None
    head, branch, dirty, untracked_rels = _repo_state(root, git_fn, scope_subdir=scope_subdir)
    diff_base, base_label, scope = resolve_base_fn(root, branch, head, base_ref)
    diff_args, tracked = _collect_tracked(root, diff_base, git_fn=git_fn, git_diff_fn=git_diff_fn,
                                          empty_tree_sha1=empty_tree_sha1, scope_subdir=scope_subdir)
    overflow, chunks, used = [], [], 0
    tracked_paths = {item["path"] for item in tracked}
    spec, spec_text = _resolve_spec_with_text(root, spec_path, overflow, tracked_paths=tracked_paths,
                                              branch=branch, scope_subdir=scope_subdir)
    exact_cites, dir_cites = _extract_tier0_cites(root, spec, spec_text, scope_subdir=scope_subdir)
    tracked.sort(key=lambda x: (x["symlink"] or x["binary"], _classify_tier(x["path"], exact_cites, dir_cites, scope_subdir), x["path"]))

    pre_skipped_locks, exclude_paths, eligible = {}, set(), []
    for item in tracked:
        if item["symlink"] or item["binary"]:
            exclude_paths.add(item["path"])
            if item["old_path"] and item["old_path"] not in tracked_paths:
                exclude_paths.add(item["old_path"])
            continue
        if item["lockfile"]:
            min_b = 35 + 2 * ((item["added"] or 0) + (item["removed"] or 0))
            if item["status"] == "A" and (root / item["path"]).is_file():
                try: min_b = max(min_b, (root / item["path"]).stat().st_size)
                except OSError: pass
            if min_b > max_bytes:
                pre_skipped_locks[item["path"]] = min_b
                exclude_paths.add(item["path"])
                continue
        eligible.append(item)

    diff_failed, diff_by_path = False, {}
    if eligible:
        if not exclude_paths:
            scope_args = ("--", scope_subdir) if scope_subdir else ()
            dr = git_diff_fn(root, "-U10", *diff_args, *scope_args, timeout=30, literal_pathspecs=bool(scope_subdir))
        else:
            pos = [f":(top,literal){scope_subdir}"] if scope_subdir else [":(top)"]
            exc = [f":(top,exclude,literal){p}" for p in sorted(exclude_paths)[:64]]
            dr = git_diff_fn(root, "-U10", *diff_args, "--", *pos, *exc, timeout=30)
        if dr.returncode != 0:
            diff_failed = True
        else:
            diff_by_path = _parse_diff_stream(dr.stdout, eligible)

    for item in tracked:
        item.pop("old_path", None)
        p = item["path"]
        if item["symlink"] or item["binary"]:
            overflow.append({"path": p, "kind": "tracked", "bytes": 0, "reason": "symlink" if item["symlink"] else "binary"})
        elif p in pre_skipped_locks:
            overflow.append({"path": p, "kind": "tracked", "status": item["status"], "bytes": pre_skipped_locks[p], "reason": "max-bytes budget exceeded"})
        elif diff_failed:
            overflow.append({"path": p, "kind": "tracked", "status": item["status"], "bytes": 0, "reason": "git diff failed"})
        else:
            chunk = diff_by_path.get(p, "")
            size = len(chunk.encode("utf-8"))
            if used + size > max_bytes:
                overflow.append({"path": p, "kind": "tracked", "status": item["status"], "bytes": size, "reason": "max-bytes budget exceeded"})
            else:
                item["included"], used = True, used + size
                if chunk:
                    chunks.append(chunk)

    untracked = []
    def omit(rel, size, reason, *, binary=False, symlink=False):
        untracked.append({"path": rel, "bytes": size, "binary": binary, "symlink": symlink, "included": False})
        overflow.append({"path": rel, "kind": "untracked", "bytes": size, "reason": reason})
    untracked_rels.sort(key=lambda r: (_classify_tier(r, exact_cites, dir_cites, scope_subdir), r))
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
    return {"project": str(root), "scope_subdir": scope_subdir, "branch": branch, "head": head, "base_ref": base_label,
            "merge_base": diff_base, "scope": scope, "dirty": dirty, "spec": spec, "tracked_files": tracked,
            "untracked_files": untracked, "diff": "".join(chunks), "overflow": overflow,
            "budget": {"max_bytes": max_bytes, "used_bytes": used, "omitted_count": len(overflow), "truncated": bool(overflow)}}

def render_review_markdown(pkg):
    b = pkg["budget"]
    sub = f" · Subdir: `{pkg['scope_subdir']}`" if pkg.get("scope_subdir") else ""
    lines = ["# Review package", "",
             f"- Branch: `{pkg['branch'] or 'DETACHED'}` · HEAD: `{(pkg['head'] or 'none')[:12]}`",
             f"- Base: `{pkg['base_ref'] or 'none'}` (`{(pkg['merge_base'] or 'none')[:12]}`) · Scope: `{pkg['scope']}`{sub} · Dirty: `{pkg['dirty']}`",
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
