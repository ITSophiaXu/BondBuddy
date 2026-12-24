#!/usr/bin/env python3
"""Shared, fail-closed deployment transaction. No model or cloud SDK dependencies."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import uuid

VERSION = "bondbuddy-shared-deploy-v1"
ORIGINS = {"https://github.com/ITSophiaXu/BondBuddy.git", "git@github.com:ITSophiaXu/BondBuddy.git"}
REFS = {"test": "refs/heads/test/staging", "production": "refs/heads/main"}
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")


class Rejected(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise Rejected(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def read_json(path):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "JSON input must be a regular file")
        data = stream.read(2_000_001)
    require(len(data) <= 2_000_000, "JSON input is too large")
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "Duplicate JSON key")
            result[key] = value
        return result
    result = json.loads(data, object_pairs_hook=unique)
    require(isinstance(result, dict), "Expected a JSON object")
    return result


def trusted_path(path):
    """Reject replaceable policies, hooks, repositories, approvals and state parents."""
    path = Path(path)
    require(path.is_absolute(), "Administrator paths must be absolute")
    for current in [path, *path.parents]:
        require(not current.is_symlink(), "Administrator path cannot contain symlinks")
        if not current.exists():
            continue
        if os.name == "posix":
            info = current.stat()
            require(info.st_uid in (0, os.geteuid()), "Administrator path has an untrusted owner")
            sticky_root = stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and info.st_mode & stat.S_ISVTX
            require(info.st_mode & 0o022 == 0 or sticky_root, "Administrator path is writable by other users")


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        if os.name == "posix":
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if temp.exists():
            temp.unlink()


@contextlib.contextmanager
def locked(path):
    """Use the SAME inode/flock as existing Linux deployment and rollback tools."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0, 2)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise Rejected("Another deployment owns the shared lock") from error
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise Rejected("Another deployment owns the shared lock") from error
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                            encoding="utf-8", timeout=120)
    require(result.returncode == 0, "Git source verification failed: " + args[0])
    return result.stdout.strip()


def ancestor(repo, before, after):
    require(SHA.fullmatch(before or "") and SHA.fullmatch(after or ""), "Full commit SHA required")
    result = subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", before, after],
                            capture_output=True, timeout=30)
    require(result.returncode in (0, 1), "Cannot verify Git ancestry")
    return result.returncode == 0


def validate_snapshot(snapshot):
    required = {"components", "config_sha256", "schema_sha256"}
    require(isinstance(snapshot, dict) and required <= set(snapshot) <= required | {"runtime_sha256"},
            "Snapshot must include components, config and database schema fingerprints")
    require(isinstance(snapshot["components"], dict) and snapshot["components"], "Empty component snapshot")
    for name, image in snapshot["components"].items():
        require(re.fullmatch(r"[a-z][a-z0-9-]{0,63}", name) and
                isinstance(image, str) and image.startswith("sha256:") and DIGEST.fullmatch(image[7:]),
                "Component must identify an immutable image ID: " + str(name))
    require(all(DIGEST.fullmatch(snapshot.get(k, "")) for k in ["config_sha256", "schema_sha256"]),
            "Invalid config/schema fingerprint")
    if "runtime_sha256" in snapshot:
        require(isinstance(snapshot["runtime_sha256"], dict) and snapshot["runtime_sha256"] and
                set(snapshot["runtime_sha256"]) <= set(snapshot["components"]) and
                all(DIGEST.fullmatch(v) for v in snapshot["runtime_sha256"].values()), "Invalid runtime file fingerprints")


def validate_manifest(plan, state, policy):
    require(set(plan) == {"schema_version", "environment", "integration_ref", "integration_commit", "integration_tree",
                          "expected_generation", "expected_state_sha256", "snapshot", "component_sources", "included_prs", "required_checks"},
            "Unknown/missing manifest field; runtime bypass flags and commands are not accepted")
    require(plan.get("schema_version") == VERSION == state.get("schema_version"), "Unsupported deployment state/manifest")
    env = policy["environment"]
    require(plan.get("environment") == env == state.get("environment"), "Environment mismatch")
    require(type(plan.get("expected_generation")) is int and plan["expected_generation"] == state.get("generation"),
            "Stale candidate: generation changed; integrate and validate again")
    require(plan.get("expected_state_sha256") == digest(state), "Stale or changed live-state record")
    require(SHA.fullmatch(plan.get("integration_commit", "")) and SHA.fullmatch(plan.get("integration_tree", "")),
            "Exact integration commit/tree required")
    require(plan.get("integration_ref") == policy.get("integration_ref") and allowed_ref(env, policy["integration_ref"]), "Wrong protected integration branch")
    validate_snapshot(state["snapshot"])
    validate_snapshot(plan["snapshot"])
    require(set(plan["snapshot"]["components"]) == set(state["snapshot"]["components"]),
            "Deployment must preserve the complete component inventory")
    require(set(plan["snapshot"].get("runtime_sha256", {})) == set(state["snapshot"].get("runtime_sha256", {})),
            "Runtime file protection inventory cannot be removed")
    prs = plan.get("included_prs")
    require(isinstance(prs, dict) and prs and all(re.fullmatch(r"[1-9][0-9]*", k) and SHA.fullmatch(v or "") for k, v in prs.items()),
            "Exact merged PR heads required")
    require(set(state.get("included_prs", {})) <= set(prs), "A previously deployed PR was omitted")
    require(isinstance(plan.get("required_checks"), list), "Required check inventory missing")
    checks = plan["required_checks"]
    require(len(checks) == len(set(checks)) and all(isinstance(x, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,80}", x) for x in checks),
            "Invalid check inventory")
    require(set(policy["required_checks"]) | set(state.get("required_checks", [])) <= set(checks),
            "Previously required functional regression checks cannot be removed")
    sources = plan.get("component_sources", {})
    require(set(sources) == set(plan["snapshot"]["components"]), "Per-component provenance required")
    for name, image in plan["snapshot"]["components"].items():
        require(SHA.fullmatch(sources.get(name, "")), "Missing component source commit")
        if image == state["snapshot"]["components"][name]:
            require(sources[name] == state["component_sources"][name], "Unchanged image cannot be relabelled with another source")
        else:
            require(sources[name] == plan["integration_commit"], "Changed components must be built from the merged candidate")


def allowed_ref(env, ref):
    # Only a separately installed administrator policy may pin an emergency branch.
    return ref == REFS[env] or (env == "production" and isinstance(ref, str) and
           bool(re.fullmatch(r"refs/heads/hotfix/[A-Za-z0-9][A-Za-z0-9_-]{0,99}", ref)))


def verify_source(plan, state, policy):
    repo = policy["repository"]
    require(git(repo, "remote", "get-url", "origin") in ORIGINS, "Origin is not the trusted BondBuddy repository")
    # Fetch the exact public integration ref under the global deployment lock.
    git(repo, "fetch", "--no-tags", "origin", policy["integration_ref"])
    tip = git(repo, "rev-parse", "--verify", "FETCH_HEAD^{commit}")
    target = plan["integration_commit"]
    require(target == tip, "Candidate is not the fetched integration tip; merge before deploying")
    require(git(repo, "rev-parse", target + "^{tree}") == plan["integration_tree"], "Candidate tree mismatch")
    require(ancestor(repo, state["integration_commit"], target), "Candidate does not contain the current live integration")
    if policy.get("environment") == "production":
        git(repo, "fetch", "--no-tags", "origin", "refs/heads/production")
        live = git(repo, "rev-parse", "--verify", "FETCH_HEAD^{commit}")
        require(live == state["integration_commit"], "Reconcile production with the verified live state first")
        if policy["integration_ref"].startswith("refs/heads/hotfix/"):
            require(not git(repo, "rev-list", "--merges", live + ".." + target),
                    "Emergency fix must be isolated from other branches")
            git(repo, "fetch", "--no-tags", "origin", REFS["test"])
            staged = git(repo, "rev-parse", "--verify", "FETCH_HEAD^{commit}")
            require(ancestor(repo, target, staged), "Emergency fix must be integrated in staging")
    # Check old heads too: rebasing a PR must not erase the integrated version silently.
    for head in [*state.get("included_prs", {}).values(), *plan["included_prs"].values()]:
        require(ancestor(repo, head, target), "A declared/current PR has not been merged into the candidate")


def verify_receipt(receipt, plan):
    require(receipt.get("status") == "passed" and receipt.get("integration_commit") == plan["integration_commit"] and
            receipt.get("integration_tree") == plan["integration_tree"] and receipt.get("manifest_sha256") == digest(plan),
            "Preflight evidence must bind this exact source and artifact manifest")
    checks = receipt.get("checks")
    require(isinstance(checks, list), "Functional check results missing")
    require(len({x.get("id") for x in checks}) == len(checks), "Duplicate functional check result")
    by_id = {x.get("id"): x for x in checks}
    for name in plan["required_checks"]:
        check = by_id.get(name, {})
        require(check.get("status") == "passed" and type(check.get("tests")) is int and check["tests"] > 0 and
                type(check.get("passed")) is int and check.get("passed") == check["tests"] and
                all(type(check.get(k)) is int and check[k] == 0 for k in ["failed", "skipped", "cancelled", "todo"])
                and DIGEST.fullmatch(check.get("evidence_sha256", "")), "Missing/failed/skipped check: " + name)


def verify_authorization(plan, policy, now=None):
    if policy["environment"] != "production":
        return
    # This directory belongs to the administrator, not the uploaded candidate or its author.
    approval_path = Path(policy["approvals_directory"]) / (digest(plan) + ".json")
    trusted_path(approval_path)
    record = read_json(approval_path)
    require(record.get("status") == "approved" and record.get("environment") == "production" and
            record.get("manifest_sha256") == digest(plan) and record.get("integration_commit") == plan["integration_commit"] and
            bool(record.get("user_authorization_reference")), "This production batch has no explicit user approval")
    try:
        expiry = dt.datetime.fromisoformat(record["expires_at"].replace("Z", "+00:00"))
        require(expiry.tzinfo is not None and expiry > (now or dt.datetime.now(dt.timezone.utc)), "Production approval expired")
    except (KeyError, ValueError, TypeError) as error:
        raise Rejected("Invalid production approval expiration") from error


def hook(policy, name, request):
    command = policy["hooks"].get(name)
    require(isinstance(command, list) and command and all(isinstance(x, str) for x in command) and Path(command[0]).is_absolute(),
            "Missing administrator-installed hook: " + name)
    try:
        result = subprocess.run(command, input=json.dumps(request), capture_output=True, text=True, encoding="utf-8",
                                timeout=policy.get("hook_timeout_seconds", 900), cwd=policy["repository"],
                                env={**{k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP") if k in os.environ},
                                     "PATH": os.defpath, "LANG": "C.UTF-8", "HOME": policy.get("home_directory", "/root"),
                                     "BB_SHARED_DEPLOY_HOOK": name,
                                     "BB_SHARED_DEPLOY_TRANSACTION": request["transaction_id"]})
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Rejected("Hook unavailable/timed out: " + name) from error
    # Hook output can contain private configuration. Do not copy it to a caller's console.
    require(result.returncode == 0, "Deployment hook failed: " + name)
    try:
        value = json.loads(result.stdout)
    except (ValueError, TypeError) as error:
        raise Rejected("Invalid JSON from hook: " + name) from error
    require(isinstance(value, dict), "Invalid hook result: " + name)
    return value


class Gate:
    def __init__(self, policy, run_hook=hook, source_check=verify_source):
        self.policy, self.run_hook, self.source_check = policy, run_hook, source_check
        require(policy.get("environment") in REFS, "Unknown deployment environment")
        require(allowed_ref(policy["environment"], policy.get("integration_ref")), "Integration ref is fixed by environment")
        require(policy.get("required_checks"), "Functional regression policy cannot be empty")
        self.state_path = Path(policy["state_file"])
        self.pending_path = self.state_path.with_name("pending-deployment.json")
        self.journal = Path(policy["journal_directory"])

    def request(self, txid, plan, before):
        return {"transaction_id": txid, "manifest_sha256": digest(plan), "manifest": plan, "before": before}

    def call(self, name, request):
        return self.run_hook(self.policy, name, request)

    def passed(self, name, request):
        value = self.call(name, request)
        require(value.get("status") == "passed", "Hook did not pass: " + name)
        return value

    def deploy(self, plan):
        with locked(self.policy["lock_file"]):
            require(not self.pending_path.exists(), "Unfinished deployment exists; administrator recovery required")
            state = read_json(self.state_path)  # No automatic adoption of labels, old tags or missing state.
            validate_manifest(plan, state, self.policy)
            self.source_check(plan, state, self.policy)
            verify_authorization(plan, self.policy)
            txid = uuid.uuid4().hex
            request = self.request(txid, plan, state)
            observed = self.call("snapshot", request)
            require(observed == state["snapshot"], "Runtime drift: actual components/config/schema differ from recorded live state")
            verify_receipt(self.call("preflight", request), plan)
            backup = self.passed("backup", request)
            require(DIGEST.fullmatch(backup.get("backup_sha256", "")) and backup.get("off_host_verified") is True
                    and backup.get("restore_verified") is True, "Verified backup/readback/isolated restore evidence is required")
            # The drain hook closes admission AND checks relevant leases, parsers and external calls.
            # A count captured earlier in a build is not sufficient.
            pending = {"transaction_id": txid, "manifest": plan, "before": state, "stage": "prepared"}
            atomic_json(self.pending_path, pending)
            runtime_drift = False
            try:
                self.passed("drain", request)
                runtime_drift = self.call("snapshot", request) != observed
                if runtime_drift:
                    atomic_json(self.pending_path, {**pending, "stage": "external-drift"})
                require(not runtime_drift, "Runtime changed before switch")
                verify_authorization(plan, self.policy)
                atomic_json(self.pending_path, {**pending, "stage": "switching"})
                self.passed("apply", request)
                self.passed("health", request)
                require(self.call("snapshot", request) == plan["snapshot"], "Runtime does not match the approved artifact manifest")
                self.passed("resume", request)
            except Exception as error:
                if runtime_drift:
                    # We did not switch anything. Reverting here could overwrite another
                    # operator's out-of-band change. Keep the evidence and admission closed.
                    raise Rejected("Runtime changed outside the shared lock; pending state retained for reconciliation") from error
                # Preserve the pending record before any attempt to recover. Never restore a DB here.
                self._recover(request, str(error))
                raise Rejected("Deployment failed; the previous compatible runtime was restored") from error
            # Persistence errors leave pending state for explicit recovery. A state already
            # committed before a crash MUST NOT be reverted merely because unlink/fsync failed.
            next_state = {"schema_version": VERSION, "environment": plan["environment"], "generation": state["generation"] + 1,
                          "integration_commit": plan["integration_commit"], "integration_tree": plan["integration_tree"],
                          "component_sources": plan["component_sources"], "included_prs": plan["included_prs"],
                          "required_checks": plan["required_checks"], "snapshot": plan["snapshot"], "transaction_id": txid}
            # Legacy adoption may have an exact immutable image plus only a base SHA and
            # recorded overlays. Do not silently relabel unchanged mixed components.
            next_state["component_provenance"] = {
                name: state.get("component_provenance", {}).get(name, {"mode": "recorded-source", "commit": plan["component_sources"][name]})
                if image == state["snapshot"]["components"][name] else
                {"mode": "integrated-build", "commit": plan["integration_commit"], "tree": plan["integration_tree"], "manifest_sha256": digest(plan)}
                for name, image in plan["snapshot"]["components"].items()}
            atomic_json(self.journal / (txid + ".json"), {"status": "passed", "manifest_sha256": digest(plan), "before": state, "after": next_state})
            atomic_json(self.state_path, next_state)
            self.pending_path.unlink()
            return {"status": "passed", "transaction_id": txid, "generation": next_state["generation"]}

    def _recover(self, request, reason):
        try:
            request = {**request, "operation": "rollback"}
            result = self.passed("rollback", request)
            expected = dict(request["before"]["snapshot"])
            if "retained_schema_sha256" in result:
                # The only permitted drift is the exact reviewed additive migration.
                # Never mark an unchanged application image as a new release.
                retained = result["retained_schema_sha256"]
                require(self.policy["environment"] == "production" and
                        self.policy.get("reviewed_additive_recovery") is True and
                        result.get("manifest_sha256") == digest(request["manifest"]) and
                        retained == request["manifest"]["snapshot"]["schema_sha256"] and
                        DIGEST.fullmatch(retained), "Unapproved retained schema")
                expected["schema_sha256"] = retained
            self.passed("health", request)
            require(self.call("snapshot", request) == expected, "Rollback runtime/config/schema mismatch")
            self.passed("resume", request)
            state = {**request["before"], "snapshot": expected,
                     "generation": request["before"]["generation"] + 1,
                     "transaction_id": request["transaction_id"]}
            atomic_json(self.journal / (request["transaction_id"] + ".json"),
                        {"status": "rolled_back", "failure": reason, "before": request["before"], "after": state})
            atomic_json(self.state_path, state)
            self.pending_path.unlink()
        except Exception as error:
            raise Rejected("Recovery did not verify; admission must stay closed and pending state is retained") from error

    def recover(self):
        with locked(self.policy["lock_file"]):
            pending = read_json(self.pending_path)
            before = pending["before"]
            state = read_json(self.state_path)
            if state.get("transaction_id") == pending["transaction_id"]:
                # The durable state committed before the crash; verify, then clear, without reverting it.
                request = self.request(pending["transaction_id"], pending["manifest"], before)
                request["operation"] = "deploy" if state["snapshot"] == pending["manifest"]["snapshot"] else "rollback"
                require(self.call("snapshot", request) == state["snapshot"], "Committed transaction runtime drift")
                self.passed("health", request)
                self.passed("resume", request)
                self.pending_path.unlink()
                return {"status": "committed_transaction_verified"}
            require(digest(state) == digest(before), "Live registry changed after pending transaction; manual reconciliation required")
            request = self.request(pending["transaction_id"], pending["manifest"], before)
            require(pending.get("stage") != "external-drift", "Out-of-band runtime change requires manual reconciliation")
            if pending.get("stage") == "prepared":
                require(self.call("snapshot", request) == before["snapshot"], "Unswitched transaction runtime drift; manual reconciliation required")
            self._recover(request, "administrator resumed interrupted transaction")
            return {"status": "rolled_back"}


def verify_entry(policy, commit):
    """Legacy adapters may only run inside the installed gate's pending transaction."""
    gate = Gate(policy)
    pending = read_json(gate.pending_path)
    require(os.environ.get("BB_SHARED_DEPLOY_TRANSACTION") == pending["transaction_id"], "Use the shared deployment entry point")
    phase = os.environ.get("BB_SHARED_DEPLOY_HOOK")
    require(phase in ("apply", "rollback"), "Legacy mutation is only permitted in the switch/recovery phase")
    allowed = {pending["manifest"]["integration_commit"]} if phase == "apply" else {
        pending["before"]["integration_commit"], *pending["before"]["component_sources"].values()}
    require(commit in allowed, "Legacy adapter target differs from the sealed transaction")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["deploy", "recover", "status", "verify-entry"])
    parser.add_argument("--policy", required=True, help="Administrator-installed policy; launcher must pin this path")
    parser.add_argument("--manifest")
    parser.add_argument("--commit")
    args = parser.parse_args(argv)
    policy_path = Path(args.policy).absolute()
    trusted_path(policy_path)
    if os.name == "posix":
        require(policy_path.stat().st_uid == os.geteuid() and policy_path.stat().st_mode & 0o022 == 0,
                "Policy must belong to the executing administrator and not be group/world writable")
    policy = read_json(policy_path)
    for name in ("repository", "state_file", "lock_file", "journal_directory", "approvals_directory"):
        if name in policy:
            trusted_path(policy[name])
    for command in policy.get("hooks", {}).values():
        require(isinstance(command, list) and command, "Invalid administrator hook")
        # Executable symlinks such as /usr/bin/python3 are resolved only here;
        # policies/state repositories themselves must never be replaceable links.
        trusted_path(Path(command[0]).resolve())
        for arg in command[1:]:
            if Path(arg).is_absolute() and Path(arg).exists():
                trusted_path(arg)
    gate = Gate(policy)
    if args.command == "deploy":
        require(args.manifest, "A fixed release manifest is required")
        result = gate.deploy(read_json(args.manifest))
    elif args.command == "recover":
        result = gate.recover()
    elif args.command == "verify-entry":
        verify_entry(policy, args.commit)
        result = {"status": "passed"}
    else:
        state = read_json(gate.state_path)
        actual = gate.call("snapshot", {"transaction_id": "status"})
        result = {"environment": policy["environment"], "state_sha256": digest(state), "state": state,
                  "pending": gate.pending_path.exists(), "runtime_matches_registry": actual == state["snapshot"],
                  "actual_snapshot": actual}
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except (Rejected, OSError, ValueError, KeyError, TypeError) as error:
        print("Shared deployment gate rejected: " + str(error), file=sys.stderr)
        raise SystemExit(1)
