#!/usr/bin/env python3
"""Controlled offline test builder. Never executes caller Dockerfiles or uses host credentials."""
import argparse
import time
import traceback
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import subprocess
import tarfile
import tempfile
import uuid

spec = importlib.util.spec_from_file_location("adapter", Path(__file__).with_name("compose_adapter.py"))
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
g = a.g

spec = importlib.util.spec_from_file_location("ci_candidate", Path(__file__).with_name("ci_candidate.py"))
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)

_diagnostics = None


def event(message):
    if _diagnostics:
        _diagnostics.event(message)


def execute(args, data=None, timeout=180):
    label = a.command_label(args)
    if label == "git fetch" and data:
        label += " source_objects=" + str(len(data.splitlines()))
    event("START " + label + " timeout=" + str(timeout) + "s")
    started = time.monotonic()
    try:
        result = a.execute(args, data, timeout)
    except Exception:
        event("FAILED " + label + " elapsed=" + format(time.monotonic() - started, ".1f") + "s")
        raise
    event("DONE " + label + " elapsed=" + format(time.monotonic() - started, ".1f") + "s")
    return result


class BuildDiagnostics:
    def __init__(self, config, commit):
        self.config, self.commit = config, commit
        self.private = Path(config["private_directory"])
        self.log_path = self.private / "build-logs/latest.log"

    def event(self, message):
        a.diagnostic_append(self.log_path, a.redact_diagnostic(message, self.config))

    def failure(self, error):
        detail = a.error_diagnostic(error, self.config)
        self.event(b"BUILD FAILED: " + detail)
        a.diagnostic_append(self.private / "controller-diagnostics.log",
                            self.commit.encode() + b" BUILD FAILED: " + detail)
        # Full privileged traceback/output stays root-only; the constrained reader
        # gets the phase, timeout/exit code and redacted stderr above.
        private_log = self.private / "private-build-errors.log"
        record = traceback.format_exc().encode()
        for field in ("stdout", "stderr"):
            value = getattr(error, field, None)
            if value:
                value = value.encode() if isinstance(value, str) else value
                record += b"\n" + field.encode() + b":\n" + value[-64000:]
        a.diagnostic_append(private_log, record)


def build(config, commit, services):
    global _diagnostics
    g.require(g.SHA.fullmatch(commit), "Use a full merged test/staging SHA")
    diagnostics = BuildDiagnostics(config, commit)
    previous = _diagnostics
    _diagnostics = diagnostics
    diagnostics.log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    a.atomic_bytes(diagnostics.log_path, ("Merged test build " + commit + "\n").encode())
    diagnostics.event("START build services=" + ",".join(services))
    try:
        result = _build(config, commit, services)
        diagnostics.event("BUILD PASSED")
        return result
    except Exception as error:
        diagnostics.failure(error)
        raise
    finally:
        try:
            a.atomic_bytes(diagnostics.log_path.parent / (commit + ".log"), diagnostics.log_path.read_bytes())
        finally:
            _diagnostics = previous


def source_paths(paths, web_only):
    # Historical screenshots, customer sample PDFs and reference originals are not
    # web build inputs. Keep all application code, styles, fixtures and metadata.
    # Full backend builds do not consume documentation, screenshots or generated
    # evidence either. Keep runtime knowledge assets for backend packaging.
    excluded = ("docs/", "evidence/", "tests/samples/", "apps/web/test-evidence/", "apps/web/ux-evidence/")
    web_excluded = ("knowledge/nafmii/originals/", "knowledge/nafmii/official/", "knowledge/exchange-bonds/verification/")
    result = [p for p in paths if not p.startswith(excluded) and not (web_only and p.startswith(web_excluded))]
    g.require(result and len(result) <= 15000 and "package.json" in result and "package-lock.json" in result,
              "Incomplete or oversized source context")
    return result


def archive_command(repo, commit, web_only, view):
    raw = execute(["git", "-C", repo, "ls-tree", "-r", "-z", commit])
    objects = {}
    for row in raw.rstrip(b"\0").split(b"\0"):
        header, path = row.split(b"\t", 1)
        mode, kind, oid = header.decode().split()
        g.require(kind == "blob" and g.SHA.fullmatch(oid), "Submodules require separate source review")
        objects[path.decode()] = oid
    paths = source_paths(list(objects), web_only)
    ids = sorted({objects[path] for path in paths})
    # Older Git still lazily fetches from promisor packs despite a per-command
    # remote override. A temporary object view has NO remote and shares only the
    # trusted source object store; queries/archive cannot issue network requests.
    view = Path(view)
    g.require(not view.exists(), "Archive object view must be new")
    execute(["git", "init", "--bare", str(view)])
    object_directory = execute(["git", "-C", repo, "rev-parse", "--path-format=absolute", "--git-path", "objects"]).decode().strip()
    (view / "objects" / "info" / "alternates").write_bytes((object_directory + "\n").encode())
    statuses = execute(["git", "--git-dir", str(view), "cat-file", "--batch-check=%(objectname) %(objecttype)"],
                         ("\n".join(ids) + "\n").encode()).decode().splitlines()
    g.require(len(statuses) == len(ids), "Incomplete source-object inventory")
    missing = []
    for oid, row in zip(ids, statuses):
        actual, kind = row.split()
        g.require(actual == oid and kind in ("blob", "missing"), "Unexpected source object")
        if kind == "missing": missing.append(oid)
    if missing:
        execute(["git", "-C", repo, "fetch", "--no-tags", "--no-write-fetch-head", "--filter=blob:none", "origin", "--stdin"],
                  ("\n".join(missing) + "\n").encode(), timeout=300)
    return ["git", "--git-dir", str(view), "archive", "--format=tar", commit, "--",
            *[":(literal)" + path for path in paths]]


def safe_extract(archive, destination, prefixes):
    """A low-privilege build result is untrusted until bounded, data-filtered extraction."""
    with tarfile.open(archive) as tar:
        members, size = [], 0
        for item in tar:
            members.append(item)
            size += item.size
            g.require(len(members) <= 30000 and size <= 1024 ** 3, "Build output exceeds limits")
            path = PurePosixPath(item.name)
            g.require(not path.is_absolute() and ".." not in path.parts and path.parts and
                      any(item.name == p or item.name.startswith(p + "/") for p in prefixes), "Unexpected build output path")
            g.require(item.isfile() or item.isdir() or item.issym(), "Unsupported build output member")
        tar.extractall(destination, members=members, filter="data")


def browser_check(report, minimum):
    stats = report.get("stats", {})
    g.require(type(stats.get("expected")) is int and stats["expected"] >= minimum and
              all(stats.get(k) == 0 for k in ["unexpected", "flaky", "skipped"]), "Browser preservation was incomplete")
    return {"id": "preserved-behaviors", "status": "passed", "tests": stats["expected"], "passed": stats["expected"],
            "failed": 0, "skipped": 0, "cancelled": 0, "todo": 0, "evidence_sha256": g.digest(report)}


def pipe_to_container(command, container, compressed=None):
    # Never leave an unread stderr PIPE: a failed lazy Git fetch can fill it and
    # deadlock the archive/copy pair. Bound both processes, including fetch children.
    event("START " + ("toolchain archive stream" if compressed else "source archive stream") + " timeout=180s")
    with tempfile.TemporaryFile() as errors:
        producer = subprocess.Popen(["gzip", "-dc", str(compressed)] if compressed else command,
                                    stdout=subprocess.PIPE, stderr=errors, start_new_session=True)
        receiver = None
        try:
            receiver = subprocess.Popen(["docker", "cp", "-a", "-", container + ":/app"], stdin=producer.stdout,
                                        stdout=subprocess.DEVNULL, stderr=errors, start_new_session=True)
            producer.stdout.close()
            receiver.wait(timeout=180)
            producer.wait(timeout=10)
            g.require(receiver.returncode == producer.returncode == 0, "Cannot stage isolated build context")
        except Exception as error:
            errors.seek(0)
            error.stderr = errors.read()[-64000:]
            event(b"archive stream stderr: " + error.stderr[-16000:])
            raise
        finally:
            if not producer.stdout.closed: producer.stdout.close()
            for process in [receiver, producer]:
                if process and process.poll() is None:
                    if os.name == 'posix': os.killpg(process.pid, signal.SIGKILL)
                    else: process.kill()
                    process.wait(timeout=10)


def build_step(args, log_path, timeout, label="isolated build/check"):
    event("START " + label + " timeout=" + str(timeout) + "s")
    try:
        result = subprocess.run(args, capture_output=True, timeout=timeout)
        output = result.stdout + result.stderr
        passed = result.returncode == 0
    except subprocess.TimeoutExpired as error:
        output = (error.stdout or b"") + (error.stderr or b"") + b"\nBuild step timed out.\n"
        passed = False
    with log_path.open("ab") as stream:
        stream.write(output)
    g.require(passed, "Build or regression check failed; run bb-test-deploy logs build")
    event("DONE " + label)
    return output


def package_image(adapter, commit, service, context, current):
    web = service == "web"
    base = current["image"]
    base_tag = "bondbuddy-gate-base-" + service + ":" + base[7:19]
    execute(["docker", "tag", base, base_tag])
    existing = json.loads(execute(["docker", "image", "inspect", base]))[0]
    user = existing["Config"].get("User") or "0"
    g.require(re.fullmatch(r"[A-Za-z0-9_:.-]+", user), "Invalid base runtime user")
    if web:
        # Preserve previous hashed assets for already open clients; replace current entries.
        copy = "COPY --chown=101:101 overlay/apps/web/dist/ /usr/share/nginx/html/\n"
    else:
        copy = "RUN rm -rf /app/apps/api /app/apps/worker /app/packages /app/python /app/knowledge /app/db\nCOPY --chown=0:0 overlay/ /app/\n"
    recipe = ("FROM " + base_tag + "\nUSER 0\n" + copy + "LABEL org.opencontainers.image.revision=" + commit +
              "\nENV BB_RELEASE_SHA=" + commit + "\nUSER " + user + "\n")
    (context / "Dockerfile").write_text(recipe)
    tag = "bondbuddy-gated-" + service + ":" + commit[:12]
    execute(["docker", "build", "--network", "none", "--pull=false", "-q", "-t", tag, str(context)], timeout=300)
    target = json.loads(execute(["docker", "image", "inspect", tag]))[0]["Id"]
    probe = "bb-gate-probe-" + uuid.uuid4().hex[:12]
    execute(["docker", "create", "--name", probe, "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--entrypoint", "/bin/sleep", target, "infinity"])
    try:
        execute(["docker", "start", probe])
        if not web:
            execute(["docker", "exec", probe, "node", "--input-type=module", "-e",
                     "import {accessSync,constants} from 'node:fs'; for (const p of ['/app/package.json','/app/package-lock.json','/app/apps/api/dist/server.js','/app/apps/worker/dist/runtime.js']) accessSync(p,constants.R_OK)"])
        runtime_hash = adapter.runtime_hash(probe, adapter.cfg["runtime_paths"][service])
    finally:
        execute(["docker", "rm", "-f", probe])
    return target, runtime_hash


def image_cache_path(config, commit, service):
    g.require(g.SHA.fullmatch(commit) and re.fullmatch(r"[a-z][a-z0-9-]*", service), "Invalid CI image identity")
    return Path(config["private_directory"]) / "ci-images" / commit / (service + ".json")


def cached_image(config, commit, tree, service, base, data):
    path = image_cache_path(config, commit, service)
    if not path.exists():
        return None
    g.trusted_path(path)
    value = g.read_json(path)
    if not (value.get("packaging_version") == 3 and value.get("commit") == commit and value.get("tree") == tree and value.get("service") == service and
            value.get("ci_runtime_sha256") == data["files"]["runtime.tar"] and
            base in (value.get("base_image"), value.get("image")) and
            re.fullmatch(r"sha256:[0-9a-f]{64}", value.get("image", "")) and
            g.DIGEST.fullmatch(value.get("runtime_sha256", ""))):
        return None
    try:
        actual = json.loads(execute(["docker", "image", "inspect", value["image"]]))[0]["Id"]
    except (a.CommandFailure, subprocess.TimeoutExpired):
        return None
    return value if actual == value["image"] else None


def build_ci(config, commit, services, adapter, tree, candidate, prepare=False):
    # data_filter intentionally ignores archived directory modes; use the normal
    # runtime-code mask for implicit parents as well, then restore the caller.
    previous_mask = os.umask(0o022)
    try:
        return _build_ci(config, commit, services, adapter, tree, candidate, prepare)
    finally:
        os.umask(previous_mask)


def _build_ci(config, commit, services, adapter, tree, candidate, prepare=False):
    data = candidate["metadata"]
    event("REUSE CI run_id=" + data["run_id"] + " commit=" + commit + "; local npm/browser rerun omitted")
    current = adapter.images()
    cached = {name: cached_image(config, commit, tree, name, current[name]["image"], data) for name in services}
    missing = [name for name in services if not cached[name]]
    g.require(not missing or prepare or not config.get("ci_require_prepared_images"),
              "CI images are not ready for the current base; wait for or rerun publish-test-candidate in Actions")
    if missing:
        with tempfile.TemporaryDirectory(prefix="ci-build-", dir=config["private_directory"]) as temporary:
            temporary = Path(temporary)
            payload = temporary / "payload"; payload.mkdir()
            safe_extract(candidate["directory"] / "runtime.tar", payload, ci.PREFIXES)
            for required in ["apps/api/dist/server.js", "apps/worker/dist/runtime.js", "apps/web/dist/index.html"]:
                g.require((payload / required).is_file(), "Missing compiled CI runtime")
            g.require(a.sha((payload / "package-lock.json").read_bytes()) == data["package_lock_sha256"],
                      "CI runtime lock does not match CI metadata")
            for service in missing:
                if prepare:
                    print("Preparing immutable test image: " + service, flush=True)
                context = temporary / service
                overlay = context / "overlay"; overlay.mkdir(mode=0o755, parents=True)
                overlay.chmod(0o755)
                selected = ["apps/web/dist"] if service == "web" else [p for p in ci.PREFIXES if p != "apps/web/dist"]
                for name in selected:
                    source, target = payload / name, overlay / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if source.is_dir(): shutil.copytree(source, target, symlinks=True)
                    else: shutil.copy2(source, target)
                image, runtime = package_image(adapter, commit, service, context, current[service])
                value = {"packaging_version": 3, "commit": commit, "tree": tree, "service": service, "base_image": current[service]["image"],
                         "image": image, "runtime_sha256": runtime, "ci_runtime_sha256": data["files"]["runtime.tar"]}
                g.atomic_json(image_cache_path(config, commit, service), value)
                cached[service] = value
    for name in services:
        event("REUSE prepared CI image " + name)
    record = {"integration_commit": commit, "integration_tree": tree,
              "components": {name: cached[name]["image"] for name in services},
              "runtime_sha256": {name: cached[name]["runtime_sha256"] for name in services},
              "checks": candidate["checks"], "build_log_sha256": a.sha(json.dumps(data, sort_keys=True).encode()),
              "ci_provenance": {"commit": commit, "tree": tree, "run_id": data["run_id"],
                                "runtime_sha256": data["files"]["runtime.tar"], "reused_prepared_images": not missing},
              "packaging_network": "none", "model_calls": 0}
    g.atomic_json(Path(config["private_directory"]) / "artifacts" / (commit + ".json"), record)
    return record


def load_ci(config, commit, tree, lock):
    try:
        return ci.load(config, commit, tree, lock)
    except ci.g.Rejected as error:
        raise g.Rejected(str(error)) from error


def warm_ci_images(config, commit):
    global _diagnostics
    g.require(a.self_service(config) and config.get("ci_candidates_required") is True,
              "Image preparation is restricted to merged test CI")
    policy = g.read_json(config["gate_policy"])
    with g.locked(policy["lock_file"]):
        state = g.read_json(policy["state_file"])
        g.require(not Path(policy["state_file"]).with_name("pending-deployment.json").exists(), "Unfinished deployment exists")
        adapter = a.Adapter(config)
        before = adapter.snapshot()
        g.require(before == state["snapshot"], "Runtime drift before CI image preparation")
        remote = g.git(config["repository"], "ls-remote", "--heads", "origin", policy["integration_ref"]).split()
        if not remote or remote[0] != commit:
            return []
        tree = g.git(config["repository"], "rev-parse", commit + "^{tree}")
        # Prime the small release registry while CI is running, rather than lazily
        # fetching it in the interactive update path.
        g.git(config["repository"], "show", commit + ":deploy/shared/staging-prs.json")
        meta = g.read_json(config["toolchain_metadata"])
        candidate = load_ci(config, commit, tree, meta["package_lock_sha256"])
        services = list(config["allowed_services"])
        diagnostics = BuildDiagnostics(config, commit)
        diagnostics.log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        a.atomic_bytes(diagnostics.log_path, ("CI image preparation " + commit + "\n").encode())
        previous = _diagnostics
        _diagnostics = diagnostics
        try:
            build_ci(config, commit, services, adapter, tree, candidate, prepare=True)
        except Exception as error:
            diagnostics.failure(error)
            print(a.error_diagnostic(error, config).decode("utf-8", "replace"), flush=True)
            raise
        finally:
            a.atomic_bytes(diagnostics.log_path.parent / (commit + ".prepare.log"), diagnostics.log_path.read_bytes())
            _diagnostics = previous
        g.require(adapter.snapshot() == before and g.read_json(policy["state_file"]) == state,
                  "Application state changed during CI image preparation")
        return services


def _build(config, commit, services):
    adapter = a.Adapter(config)
    g.require(g.SHA.fullmatch(commit) and services and set(services) <= set(config["allowed_services"]), "Invalid build scope")
    if not a.self_service(config):
        g.require(set(services) <= set(config.get("verified_source_services", [])), "Legacy source reconciliation is not complete for these components")
    repo = config["repository"]
    tree = execute(["git", "-C", repo, "rev-parse", commit + "^{tree}"]).decode().strip()
    meta = g.read_json(config["toolchain_metadata"])
    g.require(meta.get("platform") == "linux" and meta.get("arch") == "x64", "Linux runtime dependencies required")
    candidate = load_ci(config, commit, tree, meta.get("package_lock_sha256"))
    if candidate:
        return build_ci(config, commit, services, adapter, tree, candidate)
    lock = execute(["git", "-C", repo, "show", commit + ":package-lock.json"])
    g.require(meta.get("platform") == "linux" and meta.get("arch") == "x64" and
              meta.get("package_lock_sha256") == a.sha(lock), "Dependency changes require a validated Linux toolchain refresh")
    archive_path = Path(config["toolchain_archive"])
    g.require(a.sha(archive_path.read_bytes()) == config["toolchain_archive_sha256"], "Toolchain artifact digest mismatch")
    image = config["builder_image"]
    g.require(image.startswith("sha256:") and g.DIGEST.fullmatch(image[7:]), "Immutable approved builder required")
    info = json.loads(execute(["docker", "image", "inspect", image]))[0]
    forbidden = re.compile(r"SECRET|TOKEN|PASSWORD|API_KEY|PRIVATE_KEY|SESSION_SALT|ACCESS_KEY", re.I)
    g.require(not any(forbidden.search(v.split("=", 1)[0]) for v in info["Config"].get("Env", [])), "Builder image contains credential environment fields")
    name = "bb-gate-build-" + uuid.uuid4().hex[:12]
    execute(["docker", "create", "--name", name, "--network", "none", "--cap-drop", "ALL", "--cap-add", "CHOWN",
               "--security-opt", "no-new-privileges", "--memory", "3g", "--cpus", "2", "--pids-limit", "512", "--shm-size", "512m",
               "--user", "0", "-e", "NODE_ENV=development", "-e", "CI=1", "-e", "HOME=/tmp/bb-build-home",
               "--entrypoint", "/bin/sleep", image, "infinity"])
    private = Path(config["private_directory"])
    log_dir = private / "build-logs"
    log_dir.mkdir(mode=0o700, exist_ok=True)
    log_path = log_dir / "latest.log"
    with tempfile.TemporaryDirectory(prefix="build-", dir=private) as temporary:
        temporary = Path(temporary)
        try:
            execute(["docker", "start", name])
            execute(["docker", "exec", "--user", "0", name, "/bin/sh", "-c",
                       "find /app -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +"])
            pipe_to_container(archive_command(repo, commit, set(services) == {"web"}, temporary / 'archive.git'), name)
            pipe_to_container(None, name, compressed=archive_path)
            execute(["docker", "exec", "--user", "0", name, "/bin/sh", "-c",
                       "mkdir -p /tmp/bb-build-home /tmp/bb-reports && chown -Rh 65532:65532 /app /tmp/bb-build-home /tmp/bb-reports"])
            # Only the following fixed commands run candidate scripts, as an unprivileged user
            # inside a networkless, secret-free, resource-limited disposable container.
            log = build_step(["docker", "exec", "--user", "65532", name, "/bin/sh", "-c", "cd /app && npm run build"], log_path, timeout=900, label="npm build")
            command = ("cd /app/apps/web && PLAYWRIGHT_JSON_OUTPUT_FILE=/tmp/bb-reports/start.json "
                       "../../node_modules/.bin/playwright test integrity-direct-start.spec.ts project-qa-single-start.spec.ts --reporter=json && "
                       "PLAYWRIGHT_JSON_OUTPUT_FILE=/tmp/bb-reports/authoring.json ../../node_modules/.bin/playwright test project-execution.spec.ts "
                       "--grep 'commercial scope authoring|automatic authoring|double click and editing locks|M2 exact balance|M2 balance refresh|ready input saves' --reporter=json")
            log += build_step(["docker", "exec", "--user", "65532", name, "/bin/sh", "-c", command], log_path, timeout=600, label="browser regressions")
            reports = []
            for report, minimum in [("start", 12), ("authoring", 9)]:
                value = json.loads(execute(["docker", "exec", name, "cat", "/tmp/bb-reports/" + report + ".json"]))
                reports.append(browser_check(value, minimum))
            total = sum(check["tests"] for check in reports)
            checks = [{"id": "preserved-behaviors", "status": "passed", "tests": total, "passed": total, "failed": 0,
                       "skipped": 0, "cancelled": 0, "todo": 0, "evidence_sha256": g.digest(reports)}]
            current = adapter.images()
            components, runtime = {}, {}
            for service in services:
                context = temporary / service
                context.mkdir()
                web = service == "web"
                selected = ["apps/web/dist"] if web else ["package.json", "package-lock.json", "apps/api", "apps/worker", "packages", "python", "knowledge", "db"]
                execute(["docker", "exec", "--user", "65532", name, "tar", "-cf", "/tmp/bb-reports/runtime.tar", "-C", "/app", *selected])
                archive = temporary / (service + ".tar")
                execute(["docker", "cp", name + ":/tmp/bb-reports/runtime.tar", str(archive)])
                overlay = context / "overlay"
                overlay.mkdir()
                safe_extract(archive, overlay, selected)
                components[service], runtime[service] = package_image(adapter, commit, service, context, current[service])
            record = {"integration_commit": commit, "integration_tree": tree, "components": components,
                      "runtime_sha256": runtime, "checks": checks, "build_log_sha256": a.sha(log),
                      "builder_image": image, "network": "none", "build_uid": 65532, "model_calls": 0}
            g.atomic_json(private / "artifacts" / (commit + ".json"), record)
            return record
        finally:
            try:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
            except subprocess.TimeoutExpired:
                event("Cleanup docker rm timed out after 30s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--services", required=True)
    args = parser.parse_args()
    try:
        g.trusted_path(args.config)
        config = g.read_json(args.config)
        print(json.dumps(build(config, args.commit, args.services.split(","))))
    except Exception:
        print("Controlled test build rejected; inspect private build diagnostics", file=__import__('sys').stderr)
        raise SystemExit(1)
