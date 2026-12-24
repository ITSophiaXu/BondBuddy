#!/usr/bin/env python3
"""CI builds, constrained upload and commit-bound runtime bundles for the test site."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile

spec = importlib.util.spec_from_file_location("gate", Path(__file__).with_name("gate.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)
FILES = {"candidate.json", "runtime.tar", "direct.json", "authoring.json"}
PREFIXES = ["package.json", "package-lock.json", "apps/api", "apps/worker", "apps/web/dist",
            "packages", "python", "knowledge", "db"]
MAX_BUNDLE = 256 * 1024 ** 2


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block := stream.read(1024 ** 2):
            digest.update(block)
    return digest.hexdigest()


def browser_checks(directory):
    reports = []
    for name, minimum in [("direct.json", 12), ("authoring.json", 9)]:
        raw = (Path(directory) / name).read_bytes()
        g.require(len(raw) < 8 * 1024 ** 2, "CI browser report exceeds limit")
        stats = json.loads(raw).get("stats", {})
        g.require(type(stats.get("expected")) is int and stats["expected"] >= minimum and
                  all(type(stats.get(key)) is int and stats[key] == 0 for key in ["unexpected", "flaky", "skipped"]),
                  "CI browser regressions were incomplete")
        reports.append({"tests": stats["expected"], "sha256": hashlib.sha256(raw).hexdigest()})
    count = sum(report["tests"] for report in reports)
    return [{"id": "preserved-behaviors", "status": "passed", "tests": count, "passed": count,
             "failed": 0, "skipped": 0, "cancelled": 0, "todo": 0, "evidence_sha256": g.digest(reports)}]


def validate(directory):
    directory = Path(directory)
    g.require((directory / "candidate.json").stat().st_size <= 64000, "CI manifest exceeds limit")
    data = g.read_json(directory / "candidate.json")
    g.require(data.get("schema_version") == "bondbuddy-test-ci-v2" and data.get("environment") == "test" and
              data.get("ref") == "refs/heads/test/staging" and
              g.SHA.fullmatch(data.get("commit", "")) and g.SHA.fullmatch(data.get("tree", "")) and
              data.get("platform") == "linux" and data.get("arch") == "x64" and
              isinstance(data.get("node_major"), int) and data["node_major"] == 22 and
              re.fullmatch(r"[1-9][0-9]{0,20}", data.get("run_id", "")) and
              g.DIGEST.fullmatch(data.get("package_lock_sha256", "")),
              "Invalid CI candidate identity")
    g.require(set(data.get("files", {})) == FILES - {"candidate.json"}, "Incomplete CI candidate")
    for name, expected in data["files"].items():
        path = directory / name
        g.require(g.DIGEST.fullmatch(expected) and path.is_file() and not path.is_symlink() and
                  path.stat().st_size <= MAX_BUNDLE and sha(path) == expected, "CI artifact digest mismatch")
    return data, browser_checks(directory)


def runtime_archive(output, root=Path(".")):
    # Stable raw tar enables block deltas even when input timestamps differ.
    def keep(item):
        if any(part in {"node_modules", "__pycache__", ".git"} for part in Path(item.name).parts):
            return None
        item.uid = item.gid = item.mtime = 0
        item.uname = item.gname = ""
        item.mode = 0o755 if item.isdir() or item.mode & 0o111 else 0o644
        item.pax_headers = {}
        return item
    with tarfile.open(output, "w") as archive:
        for name in PREFIXES:
            archive.add(Path(root) / name, arcname=name, filter=keep)


STAGING = Path("/var/lib/bondbuddy-ci-upload/incoming")


def ingest_staged(config):
    g.require(os.name == "posix" and config.get("environment") == "test" and
              config.get("deployment_mode") == "merged-test" and config.get("ci_candidates_required") is True,
              "Staged CI import is restricted to the Linux test receiver")
    # Snapshot fixed regular files before validation; the upload user cannot race
    # a symlink into a privileged read or mutate the sealed private candidate.
    directory = os.open(STAGING, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with tempfile.TemporaryFile() as bundle:
            total = 0
            with tarfile.open(fileobj=bundle, mode="w") as archive:
                for name in sorted(FILES):
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
                    with os.fdopen(fd, "rb") as source:
                        info = os.fstat(source.fileno())
                        total += info.st_size
                        g.require(stat.S_ISREG(info.st_mode) and info.st_size >= 0 and total <= MAX_BUNDLE,
                                  "Invalid staged CI file")
                        item = tarfile.TarInfo(name)
                        item.size = info.st_size
                        archive.addfile(item, source)
            bundle.seek(0)
            return ingest(config, bundle)
    finally:
        os.close(directory)


def pack(output, direct, authoring):
    g.require(sys.platform == "linux" and os.environ.get("GITHUB_REF") == "refs/heads/test/staging" and
              os.environ.get("GITHUB_EVENT_NAME") == "push", "Only merged Linux test CI produces candidates")
    node_version = subprocess.check_output(["node", "--version"], text=True).strip()
    g.require(re.fullmatch(r"v22\.[0-9]+\.[0-9]+", node_version), "Node 22 is required")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    for name in ["apps/api/dist/server.js", "apps/worker/dist/runtime.js", "apps/web/dist/index.html"]:
        g.require(Path(name).is_file(), "Missing compiled CI output: " + name)
    shutil.copyfile(direct, output / "direct.json")
    shutil.copyfile(authoring, output / "authoring.json")
    browser_checks(output)
    runtime_archive(output / "runtime.tar")
    data = {"schema_version": "bondbuddy-test-ci-v2", "environment": "test", "ref": "refs/heads/test/staging",
            "commit": g.git(".", "rev-parse", "HEAD"), "tree": g.git(".", "rev-parse", "HEAD^{tree}"),
            "package_lock_sha256": sha("package-lock.json"), "platform": "linux", "arch": "x64",
            "node_major": 22, "node_version": node_version, "run_id": os.environ["GITHUB_RUN_ID"],
            "files": {name: sha(output / name) for name in FILES - {"candidate.json"}}}
    g.atomic_json(output / "candidate.json", data)
    validate(output)


def ingest(config, stream):
    # This function is reachable only through a dedicated forced SSH command.
    # It stores data; it never extracts candidate runtime code or executes it.
    g.require(config.get("environment") == "test" and config.get("deployment_mode") == "merged-test" and
              config.get("ci_candidates_required") is True, "CI import is restricted to merged test deployments")
    base = Path(config["private_directory"]) / "ci-candidates"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="incoming-", dir=base) as temporary:
        temporary = Path(temporary)
        bundle = temporary / "upload.tar"
        total = 0
        with bundle.open("wb") as target:
            while block := stream.read(1024 ** 2):
                total += len(block)
                g.require(total <= MAX_BUNDLE, "CI upload exceeds limit")
                target.write(block)
        payload = temporary / "payload"
        payload.mkdir(mode=0o700)
        with tarfile.open(bundle, "r:") as archive:
            members = archive.getmembers()
            g.require(len(members) == len(FILES) and {m.name for m in members} == FILES and
                      all(m.isfile() and m.size >= 0 for m in members) and
                      sum(m.size for m in members) <= MAX_BUNDLE, "Invalid CI upload members")
            for member in members:
                with archive.extractfile(member) as source, (payload / member.name).open("wb") as target:
                    shutil.copyfileobj(source, target)
        data, checks = validate(payload)
        repo = config["repository"]
        policy = g.read_json(config["gate_policy"])
        remote = g.git(repo, "ls-remote", "--heads", "origin", policy["integration_ref"]).split()
        g.require(len(remote) == 2 and g.SHA.fullmatch(remote[0]) and remote[1] == policy["integration_ref"],
                  "Cannot resolve shared test branch")
        tip = remote[0]
        g.git(repo, "fetch", "--no-tags", "--no-write-fetch-head", "origin", tip)
        g.require(g.ancestor(repo, data["commit"], tip) and
                  g.git(repo, "rev-parse", data["commit"] + "^{tree}") == data["tree"],
                  "CI candidate is not an ancestor of merged test/staging")
        artifact = sha(bundle)
        destination = base / data["commit"] / artifact
        destination.parent.mkdir(mode=0o700, exist_ok=True)
        if not destination.exists():
            os.rename(payload, destination)
        g.atomic_json(destination.parent / "ready.json",
                      {"bundle_sha256": artifact, "commit": data["commit"], "tree": data["tree"], "run_id": data["run_id"]})
        return {"status": "ci-candidate-ready", "commit": data["commit"], "run_id": data["run_id"],
                "browser_tests": checks[0]["tests"]}


def load(config, commit, tree, package_lock_sha256):
    if not config.get("ci_candidates_required"):
        return None
    g.require(config.get("environment") == "test" and config.get("deployment_mode") == "merged-test",
              "CI artifacts cannot change strict release policy")
    base = Path(config["private_directory"]) / "ci-candidates" / commit
    index = base / "ready.json"
    g.require(index.exists(), "Merged test CI package is not ready; wait for Shared deployment safeguards in GitHub Actions, then retry update")
    g.trusted_path(index)
    ready = g.read_json(index)
    artifact = ready.get("bundle_sha256", "")
    g.require(g.DIGEST.fullmatch(artifact) and ready.get("commit") == commit and ready.get("tree") == tree,
              "CI index does not match the candidate")
    directory = base / artifact
    g.trusted_path(directory)
    data, checks = validate(directory)
    g.require(data["commit"] == commit and data["tree"] == tree and
              data["package_lock_sha256"] == package_lock_sha256, "CI commit/tree/dependencies do not match")
    return {"directory": directory, "metadata": data, "checks": checks}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["pack", "import", "import-staged"])
    parser.add_argument("--output")
    parser.add_argument("--direct")
    parser.add_argument("--authoring")
    parser.add_argument("--config")
    args = parser.parse_args()
    if args.action == "pack":
        pack(args.output, args.direct, args.authoring)
    else:
        g.trusted_path(args.config)
        if os.name == "posix":
            signal.alarm(180)
        config = g.read_json(args.config)
        result = ingest_staged(config) if args.action == "import-staged" else ingest(config, sys.stdin.buffer)
        if config.get("ci_prepare_images"):
            signal.alarm(600)
            spec = importlib.util.spec_from_file_location("ci_image_builder", Path(__file__).with_name("build_candidate.py"))
            builder = importlib.util.module_from_spec(spec); spec.loader.exec_module(builder)
            try:
                result["prepared_services"] = builder.warm_ci_images(config, result["commit"])
            except builder.g.Rejected as error:
                raise g.Rejected(str(error)) from error
        print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("Test CI candidate stopped: " + (str(error) if isinstance(error, g.Rejected) else type(error).__name__), file=sys.stderr)
        raise SystemExit(1)
