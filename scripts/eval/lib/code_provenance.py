"""Identify the scoring sources in the running checkout and check published versions."""
import hashlib
import json
from pathlib import Path
import subprocess

from scripts.eval.scorers.update.config import SCORER_VERSION

ROOT = Path(__file__).resolve().parents[3]
REGISTRY = ROOT / "scripts/eval/scorer-versions.json"
SOURCE_DIRS = ("core", "expect", "lib", "scorers")
EXCLUDED_DIRS = {"tests", "test", "__tests__", "fixtures", "__pycache__", ".pytest_cache", "node_modules"}
SOURCE_SUFFIXES = {".py", ".mjs", ".cjs", ".js", ".ts", ".json", ".yaml", ".yml", ".toml", ".csv"}


def git(root, *args):
    return subprocess.check_output(["git", "--no-optional-locks", "-C", str(root), *args],
                                   stderr=subprocess.DEVNULL)


def code_fingerprint(root=ROOT):
    """Hash tracked rule assets and untracked source files using their actual working bytes."""
    scope = ["scripts/eval/score.mjs", *(f"scripts/eval/{name}" for name in SOURCE_DIRS)]
    entries = git(root, "ls-files", "-t", "-z", "--cached", "--others", "--exclude-standard", "--", *scope)
    sources = set()
    for entry in entries.decode("utf-8").split("\0"):
        if not entry:
            continue
        state, name = entry.split(" ", 1)
        path = root / name
        if (state == "?" and path.suffix.lower() not in SOURCE_SUFFIXES
                or EXCLUDED_DIRS.intersection(Path(name).parts[:-1])
                or path.name.lower().split(".")[0] == "readme"
                or path.name.startswith("test_") or ".test." in path.name or ".spec." in path.name
                or path.suffix in {".pyc", ".pyo"} or not path.is_file()):
            continue
        sources.add(path)
    manifest = hashlib.sha256()
    for path in sorted(sources, key=lambda source: source.relative_to(root).as_posix()):
        data = path.read_bytes()
        if b"\0" not in data:
            data = data.replace(b"\r\n", b"\n")
        digest = hashlib.sha256(data).hexdigest()
        manifest.update(f"{digest}  {path.relative_to(root).as_posix()}\n".encode("utf-8"))
    return manifest.hexdigest()


def code_provenance(root=ROOT):
    """Snapshot the working files as well as HEAD, including unstaged and untracked edits."""
    try:
        top, commit = git(root, "rev-parse", "--show-toplevel", "HEAD").decode("utf-8").splitlines()
        if Path(top).resolve() != root.resolve():
            raise ValueError("unrelated enclosing repository")
        clean = not git(root, "status", "--porcelain=v1", "--untracked-files=normal")
        return {"scorer_version": SCORER_VERSION, "code_fingerprint": code_fingerprint(root),
                "git_commit": commit, "worktree_clean": clean}
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise ValueError("EVAL_CODE_PROVENANCE_UNAVAILABLE") from error


def check_version(version, fingerprint, registry):
    if not version.endswith("-dev") and registry.get(version) != fingerprint:
        raise ValueError("EVAL_SCORER_VERSION_UNREGISTERED")


if __name__ == "__main__":
    identity = code_provenance()
    check_version(identity["scorer_version"], identity["code_fingerprint"],
                  json.loads(REGISTRY.read_text(encoding="utf-8")))
    print(json.dumps(identity, sort_keys=True))
