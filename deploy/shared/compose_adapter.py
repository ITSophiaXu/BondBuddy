#!/usr/bin/env python3
"""Root-installed adapter for the isolated JSON-Compose test environment only."""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import urllib.request
import urllib.error
import time
import uuid

spec = importlib.util.spec_from_file_location("gate", Path(__file__).with_name("gate.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


def sha(data):
    return hashlib.sha256(data).hexdigest()


class CommandFailure(g.Rejected):
    def __init__(self, args, result):
        super().__init__("Test adapter command failed: " + Path(args[0]).name)
        self.cmd, self.returncode = args, result.returncode
        self.stdout, self.stderr = result.stdout, result.stderr


def command_label(args):
    # Never print command arguments: they can contain SQL, credentials or URLs.
    program = Path(args[0]).name
    if program == "git":
        verbs = {"fetch", "ls-tree", "init", "rev-parse", "cat-file", "archive", "show"}
        return "git " + next((v for v in args[1:] if v in verbs), "command")
    if program == "docker":
        return "docker " + (args[1] if len(args) > 1 and args[1] in
                            {"create", "start", "exec", "cp", "tag", "image", "build", "rm", "compose"} else "command")
    return program if program in {"python3", "gzip", "tar"} else "command"


def redact_diagnostic(value, config=None):
    text = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
    # Exact environment/config secrets also cover unlabelled values in a traceback.
    secret_key = re.compile(r"SECRET|TOKEN|PASSWORD|API.?KEY|PRIVATE.?KEY|SESSION.?SALT|ACCESS.?KEY|DATABASE.?URL|CONNECTION", re.I)
    def secrets(obj):
        if isinstance(obj, dict):
            for key, item in obj.items():
                if secret_key.search(key) and isinstance(item, str) and len(item) >= 4:
                    yield item
                yield from secrets(item)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, str) and "=" in item:
                    key, value = item.split("=", 1)
                    if secret_key.search(key) and len(value) >= 4:
                        yield value
                yield from secrets(item)
    settings = [config or {}]
    if config and config.get("compose_file"):
        settings.append(g.read_json(config["compose_file"]))
    for item in sorted(set(secrets(settings)), key=len, reverse=True):
        text = text.replace(item, "[REDACTED]")
    text = re.sub(r"-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?-----END [^-]*PRIVATE KEY-----", "[REDACTED KEY]", text)
    text = re.sub(r"(?i)\b(?:https?|postgres(?:ql)?|redis)://[^\s'\"<>]+", "[REDACTED URL]", text)
    text = re.sub(r"(?i)\bBearer\s+\S+", "Bearer [REDACTED]", text)
    text = re.sub(r"""(?ix)(\b (?:[A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|API_KEY|PRIVATE_KEY|ACCESS_KEY)[A-Z0-9_]*) ["']? \s*[:=]\s*) (["'])(.*?)\2""",
                  lambda m: m[1] + m[2] + "[REDACTED]" + m[2], text)
    text = re.sub(r"(?i)(\b[A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|API_KEY|ACCESS_KEY)[A-Z0-9_]*\s*[:=]\s*)[^\s,;]+", r"\1[REDACTED]", text)
    text = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|sk-[A-Za-z0-9_-]+)\b", "[REDACTED]", text)
    return text.encode("utf-8")


def diagnostic_append(path, value):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "ab") as stream:
        os.chmod(path, 0o600)
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        stream.write(("[" + stamp + "] ").encode() + value.rstrip(b"\n") + b"\n")


def error_diagnostic(error, config=None):
    if isinstance(error, (CommandFailure, subprocess.TimeoutExpired)):
        label = command_label(error.cmd)
        message = (label + " timed out after " + str(error.timeout) + "s" if isinstance(error, subprocess.TimeoutExpired)
                   else label + " exited " + str(error.returncode))
        stderr = error.stderr or b""
        stderr = stderr.encode() if isinstance(stderr, str) else stderr
        stderr = stderr[-16000:]
        return redact_diagnostic(message.encode() + (b"\nstderr:\n" + stderr if stderr else b""), config)
    if isinstance(error, g.Rejected):
        return redact_diagnostic(str(error), config)
    # Unknown exception strings can contain an entire private configuration object.
    return (type(error).__name__ + "; see administrator traceback").encode()


def execute(args, data=None, timeout=180):
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    if result.returncode != 0:
        raise CommandFailure(args, result)
    return result.stdout


def config_bytes(config):
    return (json.dumps(config, sort_keys=True, indent=2) + "\n").encode()


def atomic_bytes(path, data):
    path = Path(path)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists(): temp.unlink()


def self_service(config):
    mode = config.get("deployment_mode", "verified-release")
    g.require(mode in ("verified-release", "merged-test"), "Unknown deployment mode")
    if mode == "merged-test":
        g.require(config.get("environment") == "test", "Self-service mode is test-only")
    return mode == "merged-test"


class Adapter:
    def __init__(self, config):
        self.cfg = config
        g.require(config["environment"] == "test", "This adapter is never a production entry point")
        self_service(config)
        self.compose_path = Path(config["compose_file"])
        self.private = Path(config["private_directory"])
        self.private.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.repo = config["repository"]
        self.prefix = config["container_prefix"]
        g.require(re.fullmatch(r"bb-test-[a-z0-9-]*", self.prefix), "Test container binding required")
        self.compose = ["docker", "compose", "-p", config["project"], "-f", str(self.compose_path)]
        app = self.compose_config()["services"]["api"]["environment"]
        g.require(app["BB_ALLOWED_ORIGIN"] == config["origin"], "Compose is not bound to the approved test origin")

    def compose_config(self):
        return g.read_json(self.compose_path)

    def sql(self, text, container=None):
        return execute(["docker", "exec", container or self.prefix + "postgres-1", "psql", "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1",
                        "-U", "bondbuddy", "-d", "bondbuddy", "-c", text]).decode().strip()

    def images(self):
        ids = execute([*self.compose, "ps", "--all", "-q"]).decode().split()
        g.require(ids, "No test containers")
        result = {}
        for item in json.loads(execute(["docker", "inspect", *ids])):
            name = item["Config"].get("Labels", {}).get("com.docker.compose.service")
            g.require(name and name not in result, "Ambiguous component inventory")
            result[name] = {"image": item["Image"], "container": item["Id"], "state": item["State"]}
        g.require(set(result) == set(self.compose_config()["services"]), "Compose/container inventory differs")
        return result

    def runtime_hash(self, container, paths):
        # Inspect actual mounted code too; image labels cannot detect a docker-cp/hotfix overlay.
        command = ["docker", "exec", container, "tar", "-cf", "-", *paths]
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        rows = []
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|*") as archive:
                for entry in archive:
                    if "__pycache__" in entry.name.split("/") or entry.name.endswith((".pyc", ".log")):
                        continue
                    if entry.isfile():
                        h = hashlib.sha256()
                        stream = archive.extractfile(entry)
                        while block := stream.read(1024 * 1024):
                            h.update(block)
                        rows.append([entry.name, entry.mode, h.hexdigest()])
                    elif entry.issym() or entry.islnk():
                        rows.append([entry.name, entry.mode, "link:" + entry.linkname])
            proc.wait(timeout=90)
            g.require(proc.returncode == 0, "Cannot fingerprint runtime files")
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.stdout.close()
            proc.stderr.close()
        g.require(rows, "Empty runtime code fingerprint")
        return g.digest(sorted(rows))

    def schema_hash(self, container=None):
        dump = execute(["docker", "exec", container or self.prefix + "postgres-1", "pg_dump", "-U", "bondbuddy", "-d", "bondbuddy",
                        "--schema-only", "--no-owner", "--no-privileges"]).decode()
        stable = "\n".join(line for line in dump.splitlines() if not line.startswith(("\\restrict ", "\\unrestrict ", "-- Started on:", "-- Completed on:")))
        return g.digest({"schema": stable, "migrations": self.sql("SELECT filename FROM bb_schema_migrations ORDER BY filename", container=container).splitlines()})

    def snapshot(self):
        rows = self.images()
        return {"components": {name: item["image"] for name, item in rows.items()}, "config_sha256": sha(self.compose_path.read_bytes()),
                "schema_sha256": self.schema_hash(),
                "runtime_sha256": {name: self.runtime_hash(rows[name]["container"], paths) for name, paths in self.cfg["runtime_paths"].items()}}

    def changed(self, request):
        return [name for name, image in request["manifest"]["snapshot"]["components"].items()
                if request["before"]["snapshot"]["components"][name] != image]

    def override_environment(self, target, selected):
        overrides = self.cfg.get('environment_overrides', {})
        g.require(isinstance(overrides, dict) and set(overrides) <= set(self.cfg['allowed_services']), 'Unapproved environment override service')
        for name, values in overrides.items():
            g.require(isinstance(values, dict) and set(values) <= {'BB_PDF_WORD_ENABLED'} and all(v in ('0','1') for v in values.values()), 'Unapproved environment override')
            if name in selected:
                target['services'][name].setdefault('environment', {}).update(values)
        vision = self.cfg.get('captcha_vision')
        if vision is not None:
            # Root-owned test configuration; reuse the existing worker credential.
            # No secret or provider URL is accepted from a deployment manifest.
            g.require(isinstance(vision, dict) and set(vision) == {'api_url', 'model'} and
                      vision['api_url'] == 'https://api.deepseek.com/v1/chat/completions' and
                      vision['model'] == 'deepseek-flash', 'Unapproved CAPTCHA vision configuration')
            source = target['services'].get('worker', {}).get('environment', {})
            key = source.get('DEEPSEEK_API_KEY') if isinstance(source, dict) else None
            g.require(isinstance(key, str) and bool(key.strip()) and
                      not any(c in key for c in '\r\n'), 'Existing test worker credential is unavailable')
            for name in set(selected) & {'api', 'worker'}:
                target['services'][name].setdefault('environment', {}).update({
                    'BB_CAPTCHA_VISION_API_URL': vision['api_url'],
                    'BB_CAPTCHA_VISION_API_KEY': key,
                    'BB_CAPTCHA_VISION_MODEL': vision['model']})
        return target

    def ready(self):
        # A healthy container may register its worker heartbeat just after startup.
        # Keep admission closed while waiting; an unready service never passes.
        deadline = time.monotonic() + 90
        while True:
            remaining = deadline - time.monotonic()
            g.require(remaining > 0, 'Test readiness did not become ready within 90 seconds')
            try:
                with urllib.request.urlopen(self.cfg["origin"] + "/api/v1/ready", timeout=min(20, remaining)) as response:
                    if response.status == 200 and json.load(response).get("status") == "ready":
                        return
            except urllib.error.HTTPError as error:
                if error.code not in (502, 503, 504):
                    raise
            except (urllib.error.URLError, TimeoutError):
                pass
            remaining = deadline - time.monotonic()
            g.require(remaining > 0, 'Test readiness did not become ready within 90 seconds')
            time.sleep(min(2, remaining))

    def preflight(self, request):
        plan = request["manifest"]
        registered = g.read_json(self.private / "plans" / (g.digest(plan) + ".json"))
        g.require(registered == plan, "Candidate was not prepared by the controlled builder")
        self.changed(request)  # Core has already checked complete inventory.
        log = execute(self.cfg["self_test_command"], timeout=180).decode()
        # unittest writes to stderr; installed runner converts its full output to stdout.
        count = re.search(r"Ran (\d+) tests", log)
        g.require(count and int(count[1]) >= self.cfg["minimum_gate_tests"] and re.search(r"^OK\s*$", log, re.M)
                  and not re.search(r"\b(skipped|FAILED|expected failures)\b", log), "Gate self-tests were incomplete")
        checks = [{"id": "gate-regressions", "status": "passed", "tests": int(count[1]), "passed": int(count[1]),
                   "failed": 0, "skipped": 0, "cancelled": 0, "todo": 0, "evidence_sha256": sha(log.encode())}]
        if self.changed(request):
            record = g.read_json(self.private / "plan-artifacts" / (g.digest(plan) + ".json"))
            g.require(record["integration_tree"] == plan["integration_tree"] and all(
                record["components"][name] == plan["snapshot"]["components"][name] for name in self.changed(request)), "Unverified build artifacts")
            checks.extend(record["checks"])
            if self_service(self.cfg):
                # This is permission to test merged code, not a real-model quality attestation.
                quality_scope = "merged-test-build-and-automatic-regressions; user-acceptance-pending"
            else:
                receipt = g.read_json(Path(self.cfg["quality_receipts"]) / (plan["integration_commit"] + ".json"))
                body = {"receipt": receipt, "expected": {"commit": plan["integration_commit"], "tree": plan["integration_tree"]}}
                execute(self.cfg["quality_verify_command"], json.dumps(body).encode())
                quality_scope = "exact-commit-existing-quality-receipt"
        else:
            # This is an infrastructure/state transaction, NOT a new application release or a
            # substitute passing real-model receipt. Every runtime artifact/config/schema stays exact.
            g.require(plan["snapshot"] == request["before"]["snapshot"], "No-artifact transaction attempted to change configuration/schema/code")
            checks.append(self.check("preserved-behaviors", {"scope": "immutable-existing-runtime", "snapshot": plan["snapshot"]}))
            quality_scope = "no-new-application-artifact"
        checks.append(self.check("source-and-artifacts", {"commit": plan["integration_commit"], "tree": plan["integration_tree"], "snapshot": plan["snapshot"]}))
        checks.append(self.check("release-quality-policy", {"scope": quality_scope}))
        return {"status": "passed", "integration_commit": plan["integration_commit"], "integration_tree": plan["integration_tree"],
                "manifest_sha256": g.digest(plan), "checks": checks}

    @staticmethod
    def check(name, evidence):
        return {"id": name, "status": "passed", "tests": 1, "passed": 1, "failed": 0, "skipped": 0,
                "cancelled": 0, "todo": 0, "evidence_sha256": g.digest(evidence)}

    def backup(self, request):
        result = json.loads(execute([self.cfg["backup_command"], "--verify-restore"], timeout=600))
        g.require(result["cos_readback_verified"] and result["isolated_database_restore_verified"], "Backup was not restored/read back")
        g.atomic_json(self.private / "backup-records" / (request["transaction_id"] + ".json"), result)
        return {"status": "passed", "backup_sha256": result["sha256"], "off_host_verified": True, "restore_verified": True}

    def drain(self, request):
        if not self.changed(request) and request.get("operation") != "reviewed-test-migration":
            return {"status": "passed", "scope": "no-runtime-change"}
        marker = Path(self.cfg["admission_marker"])
        marker.write_text(request["transaction_id"])
        marker.chmod(0o644)
        # New public mutation requests are already closed by the installed Nginx snippet.
        count = int(self.sql("SELECT count(*) FROM bb_jobs WHERE state IN ('queued','running')"))
        leased = int(self.sql("SELECT count(*) FROM bb_review_messages WHERE lease_token IS NOT NULL"))
        pdf = 0
        if self.sql("SELECT to_regclass('public.bb_pdf_word_jobs') IS NOT NULL") == 't':
            pdf = int(self.sql("SELECT count(*) FROM bb_pdf_word_jobs WHERE state IN ('queued','processing')"))
        g.require(count == 0 and leased == 0 and pdf == 0, "Test tasks/leases are not drained; no component switched")
        return {"status": "passed"}

    def switch(self, request, rollback=False):
        changed = self.changed(request)
        if not changed:
            return {"status": "passed", "scope": "no-runtime-change"}
        desired = request["before"]["snapshot"] if rollback else request["manifest"]["snapshot"]
        g.require(self.schema_hash() == desired["schema_sha256"], "Schema compatibility requires a separate reviewed migration batch")
        before_path = self.private / "transactions" / (request["transaction_id"] + ".compose.json")
        if not rollback:
            g.require(sha(self.compose_path.read_bytes()) == request["before"]["snapshot"]["config_sha256"], "Compose changed outside transaction")
            before_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomic_bytes(before_path, self.compose_path.read_bytes())
            target = self.compose_config()
            for name in changed:
                target["services"][name]["image"] = desired["components"][name]
                env = target["services"][name].get("environment", {})
                if "BB_RELEASE_SHA" in env:
                    env["BB_RELEASE_SHA"] = request["manifest"]["integration_commit"]
            self.override_environment(target, changed)
        else:
            if not before_path.exists():
                g.require(self.snapshot() == desired, "Unswitched runtime changed; do not overwrite it")
                return {"status": "passed", "scope": "no-switch-occurred"}
            target = g.read_json(before_path)
        data = before_path.read_bytes() if rollback else config_bytes(target)
        g.require(sha(data) == desired["config_sha256"], "Unplanned configuration change")
        atomic_bytes(self.compose_path, data)
        main = [name for name in changed if name != "web"]
        if main:
            execute([*self.compose, "up", "-d", "--no-deps", "--wait", *main], timeout=180)
        if "web" in changed or "api" in changed:
            execute([*self.compose, "up", "-d", "--no-deps", "--force-recreate", "--wait", "web"], timeout=180)
        return {"status": "passed"}

    def health(self, request):
        self.ready()
        for name, item in self.images().items():
            if name == "migrate":
                continue
            g.require(item["state"]["Running"] and item["state"].get("Health", {}).get("Status", "healthy") == "healthy", "Test component unhealthy: " + name)
        return {"status": "passed"}

    def resume(self, request):
        self.ready()
        marker = Path(self.cfg["admission_marker"])
        if marker.exists():
            g.require(marker.read_text() == request["transaction_id"], "Admission marker belongs to another operation")
            marker.unlink()
        return {"status": "passed"}

    def prepare(self, commit, services):
        g.require(g.SHA.fullmatch(commit), "Use a full merged test/staging SHA")
        gate_policy = g.read_json(self.cfg["gate_policy"])
        with g.locked(gate_policy["lock_file"]):
            g.require(not Path(gate_policy["state_file"]).with_name("pending-deployment.json").exists(), "Unfinished deployment exists")
            state = g.read_json(gate_policy["state_file"])
            g.require(self.snapshot() == state["snapshot"], "Runtime drift before candidate preparation")
            g.git(self.repo, "fetch", "--no-tags", "origin", gate_policy["integration_ref"])
            g.require(commit == g.git(self.repo, "rev-parse", "FETCH_HEAD^{commit}"), "Merge into latest test/staging before preparing")
            tree = g.git(self.repo, "rev-parse", commit + "^{tree}")
            included = json.loads(g.git(self.repo, "show", commit + ":deploy/shared/staging-prs.json"))
            selected = [] if services == "none" else services.split(",")
            g.require(len(selected) == len(set(selected)) and set(selected) <= set(self.cfg["allowed_services"]), "Unknown/unapproved component")
            plan = {"schema_version": g.VERSION, "environment": "test", "integration_ref": gate_policy["integration_ref"],
                    "integration_commit": commit, "integration_tree": tree, "expected_generation": state["generation"],
                    "expected_state_sha256": g.digest(state), "snapshot": json.loads(json.dumps(state["snapshot"])),
                    "component_sources": dict(state["component_sources"]), "included_prs": included,
                    "required_checks": sorted(set(state["required_checks"]) | set(gate_policy["required_checks"]))}
            if selected:
                if not self_service(self.cfg):
                    g.require(set(selected) <= set(self.cfg.get("verified_source_services", [])), "These legacy component sources must be reconciled before release")
                    receipt = g.read_json(Path(self.cfg["quality_receipts"]) / (commit + ".json"))
                    execute(self.cfg["quality_verify_command"], json.dumps({"receipt": receipt, "expected": {"commit": commit, "tree": tree}}).encode())
                try:
                    execute(["/usr/bin/python3", str(Path(__file__).with_name("build_candidate.py")), "--config", self.cfg["config_path"],
                             "--commit", commit, "--services", services], timeout=1200)
                except (CommandFailure, subprocess.TimeoutExpired) as error:
                    raise g.Rejected("Candidate build failed; run bb-test-deploy logs build or logs controller") from error
                record = g.read_json(self.private / "artifacts" / (commit + ".json"))
                target = self.compose_config()
                for name in selected:
                    plan["snapshot"]["components"][name] = record["components"][name]
                    plan["snapshot"]["runtime_sha256"][name] = record["runtime_sha256"][name]
                    plan["component_sources"][name] = commit
                    target["services"][name]["image"] = record["components"][name]
                    env = target["services"][name].get("environment", {})
                    if "BB_RELEASE_SHA" in env:
                        env["BB_RELEASE_SHA"] = commit
                self.override_environment(target, selected)
                plan["snapshot"]["config_sha256"] = sha(config_bytes(target))
            g.validate_manifest(plan, state, gate_policy)
            g.verify_source(plan, state, gate_policy)
            path = self.private / "plans" / (g.digest(plan) + ".json")
            g.atomic_json(path, plan)
            if selected:
                g.atomic_json(self.private / "plan-artifacts" / (g.digest(plan) + ".json"), record)
            return {"status": "prepared", "manifest": str(path), "manifest_sha256": g.digest(plan),
                    "commit": commit, "generation": state["generation"], "services": selected}

    def update(self, services="all"):
        g.require(self_service(self.cfg), "Self-service update is not enabled for this environment")
        policy = g.read_json(self.cfg["gate_policy"])
        g.git(self.repo, "fetch", "--no-tags", "origin", policy["integration_ref"])
        commit = g.git(self.repo, "rev-parse", "FETCH_HEAD^{commit}")
        selected = ",".join(self.cfg["allowed_services"]) if services == "all" else services
        prepared = self.prepare(commit, selected)
        # prepare releases its lock; deploy takes the same lock and rechecks the tip/generation.
        output = execute(["/usr/bin/python3", "-I", str(Path(__file__).with_name("gate.py")), "deploy",
                          "--policy", self.cfg["gate_policy"], "--manifest", prepared["manifest"]], timeout=1800)
        return {"commit": commit, "prepared": prepared, "deployment": json.loads(output)}

    def diagnostic_log(self, service):
        g.require(service in ("build", "deploy", "controller"), "Unknown deployment log")
        path = self.private / {"build": "build-logs/latest.log", "deploy": "last-error.json",
                               "controller": "controller-diagnostics.log"}[service]
        if not path.exists():
            return b"No deployment diagnostic has been recorded.\n"
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 128000))
            return redact_diagnostic(stream.read(128000), self.cfg)[-128000:]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["hook", "prepare", "update", "logs"])
    parser.add_argument("--config", required=True)
    parser.add_argument("--commit")
    parser.add_argument("--services", default="none")
    parser.add_argument("--service")
    parser.add_argument("--lines", type=int, default=100)
    args = parser.parse_args()
    g.trusted_path(args.config)
    config = g.read_json(args.config)
    config["config_path"] = str(Path(args.config).absolute())
    adapter = Adapter(config)
    if args.action == "prepare":
        result = adapter.prepare(args.commit, args.services)
    elif args.action == "update":
        result = adapter.update(args.services)
    elif args.action == "logs":
        if args.service in ("build", "deploy", "controller"):
            sys.stdout.buffer.write(adapter.diagnostic_log(args.service))
            return
        g.require(args.service in config["allowed_services"] and 1 <= args.lines <= 500, "Invalid log scope")
        out = execute([*adapter.compose, "logs", "--no-color", "--tail", str(args.lines), args.service])
        sys.stdout.buffer.write(redact_diagnostic(out, config))
        return
    else:
        request = json.load(sys.stdin)
        name = os.environ.get("BB_SHARED_DEPLOY_HOOK")
        g.require(name in {"snapshot", "preflight", "backup", "drain", "apply", "rollback", "health", "resume"}, "Invalid installed hook")
        if name == "snapshot": result = adapter.snapshot()
        elif name == "apply": result = adapter.switch(request)
        elif name == "rollback": result = adapter.switch(request, rollback=True)
        else: result = getattr(adapter, name)(request)
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        import traceback
        if os.name == 'posix' and os.geteuid() == 0:
            path = Path('/var/log/bondbuddy-deploy')
            path.mkdir(mode=0o700, exist_ok=True)
            with (path / 'test-adapter.log').open('a') as log:
                os.chmod(log.name, 0o600)
                traceback.print_exc(file=log)
                for field in ("stdout", "stderr"):
                    value = getattr(error, field, None)
                    if value:
                        value = value.decode("utf-8", "replace") if isinstance(value, bytes) else value
                        log.write("\n" + field + ":\n" + value[-64000:] + "\n")
            # Only fixed policy messages are public. Private subprocess output remains private.
            try:
                if '--config' in sys.argv:
                    cfg = g.read_json(sys.argv[sys.argv.index('--config') + 1])
                    if cfg.get('environment') == 'test':
                        public = error_diagnostic(error, cfg).decode("utf-8", "replace")
                        g.atomic_json(Path(cfg['private_directory']) / 'last-error.json', {'error': public, 'type': type(error).__name__})
                        diagnostic_append(Path(cfg['private_directory']) / 'controller-diagnostics.log', b"adapter failed: " + public.encode())
            except Exception:
                pass
        # Do not expose private command/config output to a deployment account.
        print("Test deployment stopped; use bb-test-deploy logs deploy or logs build", file=sys.stderr)
        raise SystemExit(1)
