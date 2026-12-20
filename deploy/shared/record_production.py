"""Record a verified release from bb-prod-deploy status. No server operations."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

BRANCH = "refs/heads/production"
APPS = {"web", "api", "ops", "worker", "worker-parse", "worker-review"}
VERSION = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
SHA = re.compile("[0-9a-f]{40}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(*args, data=None):
    return subprocess.run(["git", *args], input=data.encode() if data else None,
                          stdout=subprocess.PIPE, check=True).stdout.decode().strip()


def remote():
    output = git("ls-remote", "origin", BRANCH, "refs/heads/main", "refs/heads/test/staging", "refs/tags/v*")
    return {ref: sha for sha, ref in (line.split() for line in output.splitlines())}


def number(tag):
    match = VERSION.fullmatch(tag)
    require(match, "Expected vMAJOR.MINOR.PATCH")
    return tuple(map(int, match.groups()))


def validate(status, commit):
    state = status["state"]
    require(status["environment"] == state["environment"] == "production", "Wrong environment")
    require(status["pending"] is False and status["runtime_matches_registry"] is True
            and status["actual_snapshot"] == state["snapshot"], "Deployment pending or runtime drift")
    raw = json.dumps(state, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    require(hashlib.sha256(raw).hexdigest() == status["state_sha256"], "Invalid state digest")
    require(SHA.fullmatch(commit) and state["integration_commit"] == commit, "Wrong release commit")
    require(git("rev-parse", commit + "^{tree}") == state["integration_tree"], "Wrong release tree")
    sources = state["component_sources"]
    images = state["snapshot"]["components"]
    require(APPS <= set(sources) == set(images), "Incomplete component inventory")
    require(any(sources[name] == commit for name in APPS), "No application running this commit")
    for name in sorted(APPS):
        require(state["component_provenance"][name].get("commit") == sources[name],
                "Unresolved component provenance")
        require(SHA.fullmatch(sources[name]) and re.fullmatch("sha256:[0-9a-f]{64}", images[name]),
                "Invalid application source or image")
        require(git("cat-file", "-t", sources[name]) == "commit", "Missing application source")
    return "\n".join(f"{name} {sources[name]}" for name in sorted(APPS))


def record(previous, version, commit, status, publish=False, hotfix=False):
    require(number(version) > number(previous), "Version must increase")
    inventory = validate(status, commit)
    refs = remote()
    before = refs[BRANCH]
    tag = "refs/tags/" + version
    require(refs.get("refs/tags/" + previous + "^{}") == before, "Stale previous version")
    require(tag not in refs, "Tag already published")
    require(before != commit and git("merge-base", before, commit) == before,
            "New source must descend from production")
    source = refs["refs/heads/test/staging" if hotfix else "refs/heads/main"]
    require(git("merge-base", commit, source) == commit, "Source absent from integration branch")
    if hotfix:
        require(not git("rev-list", "--merges", before + ".." + commit), "Expected isolated hotfix")
    message = f"{version} production\n\nPrevious: {previous}\nSources:\n{inventory}\n"
    print(message, end="")
    print(f"https://github.com/ITSophiaXu/BondBuddy/compare/{previous}...{version}")
    if not publish:
        print("Preview only. No refs updated.")
        return
    # Avoid creating a local tag on rejection. Request an atomic push and check the actual remote even on failure.
    obj = git("mktag", data=f"object {commit}\ntype commit\ntag {version}\n"
              f"tagger {git('var', 'GIT_COMMITTER_IDENT')}\n\n{message}")
    # Compare-and-swap against the verified previous tip, after the ancestry check.
    try:
        git("push", "--atomic", "--no-follow-tags", f"--force-with-lease={BRANCH}:{before}",
            f"--force-with-lease={tag}:", "origin", f"{commit}:{BRANCH}", f"{obj}:{tag}")
    except subprocess.CalledProcessError:
        observed = remote()
        if observed.get(BRANCH) != before or tag in observed:
            raise ValueError("Remote changed during failed push. Stop and reconcile production and tag.") from None
        raise
    after = remote()
    require(after[BRANCH] == after[tag + "^{}"] == commit and after[tag] == obj,
            "Unexpected remote state after publication. Check remote before retrying.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous")
    parser.add_argument("version")
    parser.add_argument("commit")
    parser.add_argument("status", type=Path, help="Fresh private bb-prod-deploy status JSON")
    parser.add_argument("--hotfix", action="store_true", help="Verified, separately approved emergency fix")
    parser.add_argument("--publish", action="store_true", help="Push to origin after live verification")
    args = parser.parse_args()
    try:
        record(args.previous, args.version, args.commit,
               json.loads(args.status.read_text(encoding="utf-8-sig")), args.publish, args.hotfix)
    except (ValueError, KeyError, OSError, TypeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Production publication stopped: {error}")
