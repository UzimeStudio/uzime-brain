import argparse
import json
import subprocess
import sys
from pathlib import Path

import yaml

from config import load_config
from links import check_links


class UniqueSafeLoader(yaml.SafeLoader):
    pass


def unique_mapping(loader, node):
    loader.flatten_mapping(node)
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        if not isinstance(key, str) or key in result:
            raise ValueError("frontmatter keys must be unique strings")
        result[key] = loader.construct_object(value_node)
    return result


UniqueSafeLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)


def read_frontmatter(path):
    with path.open(encoding="utf-8-sig") as stream:
        if stream.readline().strip() != "---":
            raise ValueError("missing YAML frontmatter")
        lines = []
        for line in stream:
            if line.strip() == "---":
                break
            lines.append(line)
        else:
            raise ValueError("unclosed YAML frontmatter")
    data = yaml.load("".join(lines), Loader=UniqueSafeLoader)
    if not isinstance(data, dict):
        raise ValueError("frontmatter must be a mapping")
    return data


def read_repo_id(path):
    data = read_frontmatter(path)
    repo = data.get("repo")
    if not isinstance(repo, str) or not repo.strip():
        raise ValueError("repo must be a non-empty string")
    return repo


def check_repository(path):
    if not path.is_dir():
        raise ValueError("mapped repository directory is missing or inaccessible")
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
    )
    if result.returncode != 0:
        raise ValueError("mapped path is not an accessible Git working tree")
    if Path(result.stdout.strip()).resolve() != path:
        raise ValueError("mapped path must be the Git working-tree root, not a subdirectory")


def lint_projects(config_path, projects_path):
    config = load_config(config_path)
    projects = Path(projects_path).resolve()
    if not projects.is_dir():
        raise ValueError("projects directory is missing or inaccessible")
    findings = []
    resolved = []
    checked = {}
    for note in sorted(projects.rglob("*.md")):
        record = {"note": note.relative_to(projects).as_posix()}
        try:
            if note.is_symlink():
                raise ValueError("symlinked notes are not inspected")
            repo = read_repo_id(note)
            if repo not in config["repos"]:
                raise ValueError(f"repo id {repo!r} is not configured")
            path = config["repos"][repo]
            record.update(repo=repo, repository=str(path))
            if repo not in checked:
                try:
                    check_repository(path)
                    checked[repo] = None
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    checked[repo] = str(error)
            if checked[repo] is not None:
                raise ValueError(checked[repo])
            resolved.append(record)
        except (OSError, ValueError, yaml.YAMLError) as error:
            findings.append({**record, "reason": str(error)})
    findings.extend(check_links(projects)["findings"])
    return {"resolved": resolved, "findings": findings}


def main():
    parser = argparse.ArgumentParser(description="Resolve project notes through an explicit local repository map")
    parser.add_argument("config", type=Path)
    parser.add_argument("projects", type=Path, help="Project-note directory; only its Markdown files are inspected")
    args = parser.parse_args()
    try:
        report = lint_projects(args.config, args.projects)
    except (OSError, ValueError) as error:
        print(f"Cannot lint repository mappings: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
