"""Production-only coordinator. Install alongside gate.py, never in an application image."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate as g
import production_inventory as inv

POLICY = Path("/etc/bondbuddy-deploy/production.json")
CONFIG = POLICY.with_name("two-host.json")
D = re.compile("[a-f0-9]{64}")
TX = re.compile("[a-f0-9]{32}")
MAX = 2_000_000
ok = g.require


def private(path):
    path = Path(path)
    g.trusted_path(path)
    ok(path.is_file() and (os.name == "nt" or path.stat().st_mode & 0o077 == 0), "Expected sealed private file")
    return path


def read(path):
    return g.read_json(private(path))


def sha(path):
    with private(path).open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def changed(request):
    new = request["manifest"]["snapshot"]
    old = request["before"]["snapshot"]
    names = {k for k, v in new["components"].items() if v != old["components"][k]}
    ok(names <= inv.APPS, "Infrastructure changes require separate review")
    for k in inv.APPS - names:
        ok(old["runtime_sha256"][k] == new["runtime_sha256"][k], "Unchanged runtime drift")
    return names


def binding(request):
    tx = request["transaction_id"]
    plan = request["manifest"]
    key = request["manifest_sha256"]
    ok(TX.fullmatch(tx) and D.fullmatch(key) and g.digest(plan) == key
       and plan["environment"] == request["before"]["environment"] == "production"
       and plan["expected_state_sha256"] == g.digest(request["before"]), "Wrong production transaction")
    return tx, key


def check_pending(path, action, request):
    pending = read(path)
    tx, _ = binding(request)
    ok(tx == pending["transaction_id"] and request["before"] == pending["before"]
       and request["manifest"] == pending["manifest"], "Pending transaction mismatch")
    stages = {"apply": {"switching"}, "drain": {"prepared"}}
    ok(pending["stage"] in stages.get(action, {"switching", "prepared"}), "Wrong transaction stage")


def validate_pair(before, after, request):
    """Both hosts independently stage the approved old and new role inventories."""
    for side, snap in ((before, request["before"]), (after, request["manifest"])):
        ok(inv.combine(side["main"], side["execution"]) == snap["snapshot"], "Sealed target mismatch")
    names = changed(request)
    for role in inv.ROLES:
        for k in set(before[role]["configs"]) - names:
            ok(before[role]["configs"][k] == after[role]["configs"][k], "Unselected configuration changed")


def run(command, *, payload=None, timeout=240, stdin=None):
    p = subprocess.run(command, input=payload, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       timeout=timeout, check=False)
    ok(p.returncode == 0, "Production operation failed")
    return p.stdout


def wire(req, command, dump=None):
    # No remote shell or paths from a manifest. The destination must use the fixed forced command.
    path = private(CONFIG.with_name("execution.ssh"))
    args = ["ssh", "-T", "-F", str(path), "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
            "-oClearAllForwardings=yes", "-oForwardAgent=no", "-oConnectTimeout=10", "bb-execution"]
    message = json.dumps({"request": req, "command": command}, separators=(",", ":")).encode() + b"\n"
    ok(len(message) <= MAX, "Oversized peer request")
    if dump is None:
        raw = run(args, payload=message, timeout=420)
    else:
        with private(dump).open("rb") as stream, subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as p:
            try:
                p.stdin.write(message)
                shutil.copyfileobj(stream, p.stdin, length=1024 * 1024)
                p.stdin.close()
                ok(p.wait(timeout=600) == 0, "Execution restore failed")
                raw = p.stdout.read(MAX + 1)
            finally:
                if p.poll() is None:
                    p.kill()
    ok(len(raw) <= MAX, "Oversized peer reply")
    reply = json.loads(raw)
    ok(reply["request_digest"] == g.digest([req, command]), "Unbound peer reply")
    return reply["result"]


def receipt(root, request, policy):
    """Verify the original check logs and the separately signed quality receipt."""
    plan = request["manifest"]
    evidence = read(root / "preflight.json")
    g.verify_receipt(evidence, plan)
    for result in evidence["checks"]:
        name = result["id"]
        ok(name in plan["required_checks"], "Unexpected proof")
        path = root / (name + ".json")
        ok(sha(path) == result["evidence_sha256"], "Changed evidence")
        log = read(path)
        ok(log["manifest_sha256"] == g.digest(plan) and log["commit"] == plan["integration_commit"]
           and log["tree"] == plan["integration_tree"] and log["check"] == name, "Unbound result")
        cases = log["cases"]
        ok(isinstance(cases, list) and len(cases) == result["tests"]
           and all(c["status"] == "passed" and c["id"] for c in cases)
           and len({c["id"] for c in cases}) == len(cases), "Incomplete case evidence")
        ok(sha(root / (name + ".log")) == log["raw_sha256"], "Raw log mismatch")
    quality = read(root / "quality.json")
    body = {"receipt": quality, "expected": {"commit": plan["integration_commit"], "tree": plan["integration_tree"]}}
    verifier = Path(policy["quality_verifier"])
    g.trusted_path(verifier)
    response = run(["node", str(verifier)], payload=json.dumps(body).encode())
    ok(json.loads(response)["status"] == "passed", "Unverified quality evidence")
    return evidence


def seal(cfg, request):
    tx, key = binding(request)
    folder = Path(cfg["batches"]) / key
    sealed = read(folder / "batch.json")
    ok(sealed["manifest_sha256"] == key and sealed["commit"] == request["manifest"]["integration_commit"]
       and sealed["tree"] == request["manifest"]["integration_tree"], "Unsealed batch")
    validate_pair(sealed["old"], sealed["new"], request)
    return folder, sealed


def only_role(role, request, sealed, folder, rollback):
    """Compose files are local, private, previously reviewed, and pinned by byte digest."""
    project, _ = inv.ROLES[role]
    side = "old" if rollback else "new"
    ordered = ("worker", "worker-review") if role == "execution" else ("worker-parse", "ops", "api", "web")
    names = [k for k in ordered if k in changed(request)]
    if rollback:
        names.reverse()
    commands = []
    for name in names:
        path = folder / (name + "." + side + ".json")
        ok(sha(path) == sealed["compose"][side][name], "Changed role file")
        doc = read(path)
        service = doc["services"][name]
        image = sealed[side][role]["components"][name]
        ok(service["image"] == image and not (set(service) & {"extends", "build", "env_file", "post_start",
            "pre_stop", "provider"}) and not (set(doc) & {"include", "x-bake"}), "Unpinned service definition")
        ok(run(["docker", "image", "inspect", "--format", "{{.Id}}", image]).decode().strip() == image,
           "Local image unavailable")
        if not rollback:
            build = read(folder / (name + ".build.json"))
            plan = request["manifest"]
            ok(build["commit"] == plan["integration_commit"] and build["tree"] == plan["integration_tree"]
               and build["image"] == image and build["runtime_sha256"] == sealed[side][role]["runtime_sha256"][name]
               and build["manifest_sha256"] == g.digest(plan) and build["component"] == name,
               "Missing image provenance")
            ok(sha(folder / (name + ".build.log")) == build["log_sha256"], "Build log changed")
            if name in {"worker", "api"} and "pdf-word-electronic" in plan["required_checks"]:
                env = service["environment"]
                ok(env.get("BB_PDF_WORD_ENABLED") == "1" and env.get("BB_PDF_WORD_OCR_ENABLED", "0") == "0",
                   "Electronic-only scope required")
        commands.append(["docker", "compose", "--env-file", "/dev/null", "-p", project, "-f", str(path),
                         "up", "-d", "--no-build", "--pull", "never", "--no-deps", "--wait",
                         "--wait-timeout", "120", name])
    return commands


def precheck(role, cfg, req):
    folder, sealed = seal(cfg, req)
    ok(inv.inventory(role) == sealed["old"][role], "Role drift")
    for rollback in (True, False):
        only_role(role, req, sealed, folder, rollback)
    required = sealed["required_free_bytes"][role]
    ok(type(required) == int and required > 0 and shutil.disk_usage(cfg["private"]).free >= required,
       "Insufficient storage")
    return {"status": "passed"}


def switch(role, cfg, req, rollback):
    folder, sealed = seal(cfg, req)
    for command in only_role(role, req, sealed, folder, rollback):
        name = command[-1]
        project = inv.ROLES[role][0]
        container = project + "-" + name + "-1"
        actual = json.loads(run(["docker", "inspect", container]))[0]
        side = "old" if actual["Image"] == sealed["old"][role]["components"][name] else "new"
        expected = sealed[side][role]
        ok(actual["Image"] == expected["components"][name] and inv.configuration(actual) == expected["configs"][name],
           "Unrecognized image or configuration")
        if actual["State"]["Running"]:
            ok(inv.files(actual["Id"], name) == expected["runtime_sha256"][name], "Unexpected runtime change")
        if side != ("old" if rollback else "new") or not actual["State"]["Running"]:
            run(command)
    target = dict(sealed["old" if rollback else "new"][role])
    if role == "main" and rollback:
        target["schema_sha256"] = inv.schema()
    ok(inv.inventory(role) == target, "Wrong switched role")
    return {"status": "passed"}


MIGRATIONS = ("0191_pdf_word_tools.sql", "0192_pdf_word_page_credits.sql")


def migration_sql(folder, sealed, req):
    previous = req["before"]["snapshot"]["schema_sha256"]
    target = req["manifest"]["snapshot"]["schema_sha256"]
    files = sealed.get("migrations", {})
    if not files:
        ok(previous == target, "Unexpected schema change")
        return None
    ok(sorted(files) == list(MIGRATIONS) and previous != target
       and sealed.get("backward_compatible") is True
       and "pdf-word-electronic" in req["manifest"]["required_checks"], "Unreviewed migrations")
    chunks = ["BEGIN;", "SET LOCAL lock_timeout='5s';", "SET LOCAL statement_timeout='60s';",
              "LOCK TABLE bb_schema_migrations IN EXCLUSIVE MODE;"]
    for name in MIGRATIONS:
        path = folder / name
        ok(sha(path) == files[name], "Migration bytes differ")
        chunks.extend([path.read_text(encoding="utf-8"),
                       "INSERT INTO bb_schema_migrations(filename) VALUES ('" + name + "');"])
    return "\n".join(chunks + ["COMMIT;"])


def restore(cfg, request, stream, proof):
    """Restore an authenticated dump in an isolated, unexposed temporary database."""
    folder, sealed = seal(cfg, request)
    tx, _ = binding(request)
    image = cfg["restore_image"]
    ok(shutil.disk_usage(cfg["private"]).free >= sealed["required_free_bytes"]["execution"], "Restore space")
    ok(re.fullmatch("sha256:[a-f0-9]{64}", image), "Unpinned restore image")
    size = proof["bytes"]
    ok(type(size) == int and 0 < size <= sealed["max_dump_bytes"], "Bad dump size")
    name = "bb-restore-" + tx
    raw = Path(cfg["private"]) / (tx + ".dump")
    handle = raw.open("xb")
    try:
        with handle as out:
            h = hashlib.sha256()
            remain = size
            while remain:
                block = stream.read(min(remain, 1024 * 1024))
                ok(block, "Truncated backup")
                h.update(block)
                out.write(block)
                remain -= len(block)
        ok(h.hexdigest() == proof["sha256"], "Backup transfer mismatch")
        cid = run(["docker", "run", "--pull", "never", "--network", "none", "-d", "--name", name,
                   "-e", "POSTGRES_USER=bondbuddy", "-e", "POSTGRES_DB=bondbuddy",
                   "-e", "POSTGRES_HOST_AUTH_METHOD=trust", image]).decode().strip()
        ok(re.fullmatch("[a-f0-9]{64}", cid), "Unknown restore container")
        try:
            for _ in range(60):
                if subprocess.run(["docker", "exec", cid, "pg_isready", "-h", "127.0.0.1", "-U", "bondbuddy"],
                                  capture_output=True, timeout=5).returncode == 0:
                    break
                time.sleep(1)
            else:
                raise g.Rejected("Isolated database unavailable")
            with raw.open("rb") as data:
                run(["docker", "exec", "-i", cid, "pg_restore", "-U", "bondbuddy", "-d", "bondbuddy",
                     "--exit-on-error", "--no-owner", "--no-acl"], stdin=data, timeout=480)
            ok(inv.schema(cid) == request["before"]["snapshot"]["schema_sha256"], "Restore schema mismatch")
            sql = migration_sql(folder, sealed, request)
            if sql:
                inv.sql(sql, cid)
            ok(inv.schema(cid) == request["manifest"]["snapshot"]["schema_sha256"], "Trial migration failed")
            return dict(proof, status="passed")
        finally:
            run(["docker", "rm", "-f", "-v", cid])
    finally:
        raw.unlink(missing_ok=True)


def backup(cfg, req):
    tx, _ = binding(req)
    _, sealed = seal(cfg, req)
    directory = Path(cfg["private"]) / "backups" / tx
    directory.mkdir(mode=0o700, parents=True)
    dump = directory / "db.dump"
    with dump.open("xb") as out:
        rc = subprocess.run(["docker", "exec", inv.PG, "pg_dump", "-U", "bondbuddy", "-d", "bondbuddy",
                             "-Fc", "-Z", "6"], stdout=out, stderr=subprocess.DEVNULL, timeout=420).returncode
        ok(rc == 0, "Database backup failed")
    proof = {"bytes": dump.stat().st_size, "sha256": sha(dump)}
    ok(0 < proof["bytes"] <= sealed["max_dump_bytes"], "Unexpected backup size")
    g.atomic_json(directory / "manifest.json", proof)
    bid = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + tx
    output = run(["docker", "run", "--rm", "--pull", "never", "--user", "0:0", "--network", "bb-main_backend",
                  "--read-only", "--cap-drop", "ALL", "--tmpfs", "/tmp", "--cpus", "0.5", "--memory", "384m",
                  "--env-file", str(private(cfg["backup_env"])), "--mount", "type=bind,src=" + str(directory)
                  + ",dst=/backup,readonly", "--entrypoint", "node", req["before"]["snapshot"]["components"]["api"],
                  "deploy/m1/scripts/backup-offhost.mjs", "upload", "/backup", bid], timeout=360)
    uploaded = json.loads(output.splitlines()[-1])
    ok(uploaded["backup_id"] == bid and uploaded["verified"] == uploaded["uploaded"] == 2, "Readback failed")
    trial = wire(dict(req, proof=proof), "restore", dump)
    ok(trial == dict(proof, status="passed"), "Restore verification failed")
    result = {"status": "passed", "backup_sha256": proof["sha256"], "off_host_verified": True,
              "restore_verified": True, "backup_id": bid, "manifest_sha256": g.digest(req["manifest"])}
    g.atomic_json(directory / "receipt.json", result)
    return result


def admission(cfg, tx, closed):
    path = Path(cfg["marker"])
    g.trusted_path(path)
    if path.exists():
        ok(read(path)["transaction_id"] == tx, "Another operator owns maintenance")
    if closed:
        g.atomic_json(path, {"transaction_id": tx})
    else:
        path.unlink(missing_ok=True)
    # A marker that is not connected to the production ingress must never count as a drain.
    probe = cfg["admission_probe"]
    ok(probe == "https://bondbuddy.gululai.com/__bb_admission", "Wrong production origin")
    request = urllib.request.Request(probe, method="POST", data=b"")
    try:
        response = urllib.request.urlopen(request, timeout=10)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        ok(response.geturl() == probe and response.status == (503 if closed else 204)
           and response.headers.get("X-BB-Admission") == ("closed" if closed else "open"),
           "Ingress did not acknowledge requested state")


def quiet(role):
    project, services = inv.ROLES[role]
    for service in set(services) & (inv.APPS - {"web"}):
        rows = run(["docker", "top", project + "-" + service + "-1", "-eo", "comm"]).decode().splitlines()
        ok(len(rows) > 1 and not any(re.search(r"python|chrom|office|codex|tesseract|pdfto", r, re.I)
                                     for r in rows[1:]), "External work in progress")
    if role == "main":
        ok(inv.busy() == 0, "Outstanding runs, leases or uploads")


def health(role):
    project, services = inv.ROLES[role]
    names = [project + "-" + s + "-1" for s in services if s != "migrate"]
    info = json.loads(run(["docker", "inspect", *names]))
    ok(len(info) == len(names) and all(i["State"]["Running"] and not i["State"]["Restarting"]
       and i["State"].get("Health", {}).get("Status", "healthy") == "healthy" for i in info),
       "Unhealthy production components")
    if role == "main":
        beats = inv.sql("""SELECT count(*) FILTER (WHERE 'parse'=ANY(kinds))>0
                 AND count(*) FILTER (WHERE 'run'=ANY(kinds) AND 'review'=ANY(run_kinds))>0
                 AND count(*) FILTER (WHERE 'run'=ANY(kinds) AND 'generation'=ANY(run_kinds))>0
                 FROM bb_worker_heartbeats WHERE stopped_at IS NULL
                 AND last_seen_at > now()-interval '90 seconds'""")
        ok(beats == "t", "Missing production worker heartbeat")
        with urllib.request.urlopen("http://127.0.0.1:18090/api/v1/ready", timeout=10) as resp:
            ok(resp.status == 200 and json.load(resp)["status"] == "ready", "Production not ready")
        with urllib.request.urlopen("http://127.0.0.1:18090/", timeout=10) as resp:
            ok(resp.status == 200 and b"/assets/" in resp.read(200000), "Application shell failed")
    return {"status": "passed"}


def peer_approval(request):
    policy = read(POLICY)
    ok(policy["environment"] == "production", "Production approval required")
    g.verify_authorization(request["manifest"], policy)


def peer(cfg, action, request, stream):
    """Execution node, reached only via the administrator's constrained SSH command."""
    if action == "snapshot":
        return inv.inventory("execution")
    if action == "health":
        return health("execution")
    tx, key = binding(request)
    folder, sealed = seal(cfg, request)
    peer_state = folder / "session.json"
    # Per-batch replay guard only. The sole version registry lives on the coordinator.
    with g.locked(Path(cfg["private"]) / "peer.lock"):
        if action == "preflight":
            ok(not peer_state.exists(), "Batch already used")
            return precheck("execution", cfg, request)
        if action == "restore":
            peer_approval(request)
            ok(not peer_state.exists(), "Batch already used")
            return restore(cfg, request, stream, request["proof"])
        if action == "drain":
            ok(not peer_state.exists(), "Repeated transaction")
            peer_approval(request)
            quiet("execution")
            ok(inv.inventory("execution") == sealed["old"]["execution"], "Worker drift")
            g.atomic_json(peer_state, {"tx": tx, "digest": key, "stage": "drained"})
        elif action == "rollback" and not peer_state.exists():
            ok(inv.inventory("execution") == sealed["old"]["execution"], "Unregistered worker drift")
            return {"status": "passed"}
        else:
            session = read(peer_state)
            ok(session["tx"] == tx and session["digest"] == key, "Foreign transaction")
            phase = session["stage"]
            if action == "apply":
                ok(phase == "drained", "Invalid worker switch phase")
                peer_approval(request)
                quiet("execution")
                g.atomic_json(peer_state, dict(session, stage="switching"))
                switch("execution", cfg, request, False)
                phase = "applied"
            elif action == "rollback":
                ok(phase in ("drained", "switching", "applied", "rolled-back"), "Closed worker batch")
                if phase != "drained":
                    switch("execution", cfg, request, True)
                phase = "rolled-back"
            elif action == "resume":
                ok(phase in ("applied", "closed"), "Unverified worker switch")
                phase = "closed"
            else:
                raise g.Rejected("Unknown worker action")
            g.atomic_json(peer_state, dict(session, stage=phase))
    return {"status": "passed"}


def coordinator(cfg, action, req):
    def other(name):
        ok(wire(req, name).get("status") == "passed", "Worker check failed")

    if action == "snapshot":
        return inv.combine(inv.inventory("main"), wire({"transaction_id": "status"}, "snapshot"))
    tx, key = binding(req)
    folder, sealed = seal(cfg, req)
    if action == "preflight":
        precheck("main", cfg, req)
        other("preflight")
        migration_sql(folder, sealed, req)
        for name, expected in sealed.get("migrations", {}).items():
            data = run(["git", "-C", read(POLICY)["repository"], "show",
                        req["manifest"]["integration_commit"] + ":db/migrations/" + name])
            ok(hashlib.sha256(data).hexdigest() == expected, "SQL differs from merged commit")
        return receipt(folder, req, cfg)
    if action == "backup":
        return backup(cfg, req)
    policy = read(POLICY)
    pending = Path(policy["state_file"]).with_name("pending-deployment.json")
    check_pending(pending, action, req)
    if action == "drain":
        admission(cfg, tx, True)
        quiet("main")
        other("drain")
        quiet("main")
    elif action == "apply":
        record = read(Path(cfg["private"]) / "backups" / tx / "receipt.json")
        ok(record["manifest_sha256"] == key and record["restore_verified"] and record["off_host_verified"],
           "Missing backup proof")
        admission(cfg, tx, True)
        quiet("main")
        sql = migration_sql(folder, sealed, req)
        if sql:
            inv.sql(sql)
        ok(inv.schema() == req["manifest"]["snapshot"]["schema_sha256"], "Schema drift during release")
        other("apply")
        switch("main", cfg, req, False)
    elif action == "rollback":
        current = inv.schema()
        old = req["before"]["snapshot"]["schema_sha256"]
        # Never restore a customer database. An incompatible or unknown shape retains pending.
        if current != old:
            ok(current == req["manifest"]["snapshot"]["schema_sha256"]
               and migration_sql(folder, sealed, req)
               and inv.sql("SELECT count(*) FROM bb_pdf_word_jobs") == "0", "Manual schema recovery required")
        if read(pending)["stage"] == "switching":
            admission(cfg, tx, True)
            quiet("main")
            switch("main", cfg, req, True)
        other("rollback")
        if current != old:
            return {"status": "passed", "retained_schema_sha256": current, "manifest_sha256": key}
    elif action == "health":
        deadline = time.monotonic() + 100
        while True:
            try:
                other("health")
                return health("main")
            except (g.Rejected, OSError, ValueError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(3)
    elif action == "resume":
        if req.get("operation") != "rollback":
            other("resume")
        admission(cfg, tx, False)
    else:
        raise g.Rejected("Unknown production action")
    return {"status": "passed"}


def main():
    ok(os.name == "posix" and os.geteuid() == 0, "Installed Linux administrator entry only")
    os.umask(0o077)
    cfg = read(CONFIG)
    g.trusted_path(cfg["private"])
    g.trusted_path(cfg["batches"])
    ok(cfg["environment"] == "production" and len(sys.argv) == 2, "Production configuration required")
    if sys.argv[1] == "peer":
        ok(cfg["role"] == "execution", "Wrong execution role")
        header = sys.stdin.buffer.readline(MAX + 1)
        ok(len(header) <= MAX and header.endswith(b"\n"), "Invalid message")
        msg = json.loads(header)
        action, req = msg["command"], msg["request"]
        result = peer(cfg, action, req, sys.stdin.buffer)
        result = {"request_digest": g.digest([req, action]), "result": result}
    else:
        ok(cfg["role"] == "main", "Wrong coordinator role")
        raw = sys.stdin.buffer.read(MAX + 1)
        ok(len(raw) <= MAX, "Invalid request")
        result = coordinator(cfg, sys.argv[1], json.loads(raw))
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("Production adapter rejected the operation")
