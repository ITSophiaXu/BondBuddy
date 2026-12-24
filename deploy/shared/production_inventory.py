"""Read-only production inventory. Never emit environments, mounts or document data."""
import hashlib
import json
import re
import subprocess
import sys
import tarfile

ROLES = {
    "main": ("bb-main", ("web", "api", "ops", "worker-parse", "postgres", "egress", "migrate")),
    "execution": ("bb-extra-authoring", ("worker", "worker-review", "egress", "pg-tunnel",
                                         "integrity-beijing-tunnel")),
}
APPS = {"web", "api", "ops", "worker-parse", "worker", "worker-review"}
PG = "bb-main-postgres-1"


def check(value, message):
    if not value:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     separators=(",", ":")).encode()).hexdigest()


def call(args, *, data=None, timeout=120):
    process = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    check(process.returncode == 0, "Failed " + args[0] + " check")
    return process.stdout


def sql(statement, container=PG):
    return call(["docker", "exec", "-i", container, "psql", "-XAtq", "-U", "bondbuddy",
                 "-d", "bondbuddy", "-v", "ON_ERROR_STOP=1"], data=statement.encode()).decode().strip()


def schema(container=PG):
    dump = call(["docker", "exec", container, "pg_dump", "-U", "bondbuddy", "-d", "bondbuddy",
                 "--schema-only", "--no-owner", "--no-privileges"]).decode()
    stable = "\n".join(x for x in dump.splitlines() if not x.startswith(
        ("\\restrict ", "\\unrestrict ", "-- Started on:", "-- Completed on:")))
    names = sql("SELECT filename FROM bb_schema_migrations ORDER BY filename", container).splitlines()
    check(names and len(names) == len(set(names)), "Missing or duplicate migration history")
    return digest({"schema": stable, "migrations": names})


def busy():
    # Include leases and asynchronous uploads that are not represented by a running job.
    tables = {
        "bb_jobs": "state IN ('queued','running')",
        "bb_runs": "state IN ('preparing','queued','running','validating','delivering')",
        "bb_upload_confirmations": "state IN ('queued','verifying')",
        "bb_review_messages": "lease_token IS NOT NULL",
    }
    if sql("SELECT to_regclass('public.bb_pdf_word_jobs') IS NOT NULL") == "t":
        tables["bb_pdf_word_jobs"] = "state IN ('queued','processing') OR lease_token IS NOT NULL"
    return int(sql("SELECT " + "+".join("(SELECT count(*) FROM " + k + " WHERE " + v + ")"
                                        for k, v in tables.items())))


def files(container, service):
    roots = (["usr/share/nginx/html", "etc/nginx/conf.d"] if service == "web" else
             ["app/apps", "app/packages", "app/python", "app/db", "app/knowledge",
              "app/scripts", "app/package.json", "app/package-lock.json"])
    rows = {}
    with subprocess.Popen(["docker", "exec", container, "tar", "-cf", "-", "-C", "/", *roots],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|*") as archive:
                for entry in archive:
                    if entry.isdir() or "__pycache__" in entry.name.split("/") or entry.name.endswith(".pyc"):
                        continue
                    check(entry.name not in rows and ".." not in entry.name.split("/"), "Invalid runtime path")
                    if entry.isfile():
                        h = hashlib.sha256()
                        stream = archive.extractfile(entry)
                        while block := stream.read(1024 * 1024):
                            h.update(block)
                        value = h.hexdigest()
                    else:
                        check(entry.issym() or entry.islnk(), "Unexpected file in runtime")
                        value = entry.linkname
                    rows[entry.name] = (entry.mode, entry.type.decode(), value)
            while proc.stdout.read(65536):
                pass
            check(proc.wait(timeout=30) == 0 and rows, "Incomplete runtime inspection")
        finally:
            if proc.poll() is None:
                proc.kill()
    return digest(rows)


def component(role, service):
    return "execution-egress" if (role, service) == ("execution", "egress") else service


def configuration(info):
    # Exclude volatile container IDs, health timestamps and Compose working paths.
    config = info["Config"]
    host = info["HostConfig"]
    return digest({
        "config": {k: config.get(k) for k in ("Entrypoint", "Cmd", "User", "WorkingDir", "Env",
                                               "Healthcheck", "ExposedPorts", "StopSignal")},
        "resources": {k: host.get(k) for k in ("Memory", "NanoCpus", "PidsLimit", "RestartPolicy",
                                                "ReadonlyRootfs", "CapAdd", "CapDrop", "SecurityOpt",
                                                "PortBindings", "Privileged", "Tmpfs", "ExtraHosts")},
        "mounts": sorted((m["Type"], m["Source"], m["Destination"], m["RW"]) for m in info["Mounts"]),
        "networks": sorted(info["NetworkSettings"]["Networks"]),
    })


def inventory(role):
    project, expected = ROLES[role]
    names = sorted(call(["docker", "ps", "-a", "--filter", "label=com.docker.compose.project=" + project,
                         "--format", "{{.Names}}"]).decode().splitlines())
    required = sorted(project + "-" + service + "-1" for service in expected)
    # Exited one-shot migration helpers are not application services.
    check(set(required) <= set(names), "Missing production service")
    rows = json.loads(call(["docker", "inspect", *names]))
    result = {"components": {}, "runtime_sha256": {}, "configs": {}}
    for item in rows:
        name = item["Name"].lstrip("/")
        labels = item["Config"]["Labels"]
        service = labels["com.docker.compose.service"]
        check(name in required and labels["com.docker.compose.project"] == project
              and name == project + "-" + service + "-1", "Unknown production component")
        state = item["State"]
        if service == "migrate":
            check(state["Status"] in ("created", "exited") and state["ExitCode"] == 0,
                  "Migration tool is active or failed")
        else:
            check(state["Running"] and not state["Restarting"] and not state["Paused"],
                  "Service unavailable: " + service)
        key = component(role, service)
        result["components"][key] = item["Image"]
        result["configs"][key] = configuration(item)
        if service in APPS:
            result["runtime_sha256"][key] = files(item["Id"], service)
    if role == "main":
        result["schema_sha256"] = schema()
    check(sorted(call(["docker", "inspect", "--format", "{{.Id}}", *names]).decode().splitlines())
          == sorted(x["Id"] for x in rows), "Container replaced during snapshot")
    return result


def combine(main, execution):
    snapshot = {"components": {}, "runtime_sha256": {}, "schema_sha256": main["schema_sha256"]}
    configs = {}
    for role, report in (("main", main), ("execution", execution)):
        names = {component(role, s) for s in ROLES[role][1]}
        check(not names.intersection(configs) and names == set(report["components"]) == set(report["configs"])
              and names & APPS == set(report["runtime_sha256"]), "Incomplete role inventory")
        check(all(re.fullmatch("[a-f0-9]{64}", v) for v in report["configs"].values()), "Bad config digest")
        configs.update(report["configs"])
        for k in ("components", "runtime_sha256"):
            snapshot[k].update(report[k])
    snapshot["config_sha256"] = digest(configs)
    return snapshot


if __name__ == "__main__":
    role_name = sys.argv[1]
    print(json.dumps(inventory(role_name)))
