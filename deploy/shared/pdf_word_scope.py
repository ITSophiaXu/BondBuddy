"""Materialize reviewed v2.4.1 + electronic PDF source trees in a private Git index.

No checkout, deployment, tag or branch updates. Run as the isolated build identity.
The actual release commit, both source trees and the two legacy bases must be recorded.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

MAIN = "4d790eb517612ff963ec7917ff92bc0acd4cdbef"
WORKER = "35efa02d1b79cbf0fcdea7a71853698e6aae7405"
FEATURE = "67affa811f0b3b7c3afc9963c29c32aa0f906efd"
CHECKED = {"main": "74a4734ce6a624ea1c7760d968022acb82c79e68",
           "worker": "40d0e0cb9309b27aaff6dbda731a54fe23ac0c60"}
PREVIOUS = {"main": "247cec2d15674500aa39654978d11fa0dfcebf05",
            "worker": "d58b1bb94bc945687b92d6527145fb7c65260b2b"}
EXPECTED = {"main": "54bacfbd8cd893c92479aa66109958315d52a796",
            "worker": "93db20ffa521cf3a5df08c8ffaf24f979ac9b4d6"}
PREVIOUS_COMMIT = "836632fa01f972c2a79028fdca779e028fd3a1ce"
# Each role takes exactly one additional file over the reviewed electronic profile.
UPDATES = {
    "main": ("apps/web/src/upload-error.ts", "5f83ca51dcb30fd478bc04d11eef070cec24cf00",
             "86970b484591064bd16176996f10687af08f03ed"),
    "worker": ("python/bondbuddy_file_authoring/check.py", "f44552f7967d91e59f6f0c04df211ec1adf5e94b",
               "251eb630c67c53840811443b26abe148714482dd"),
}
BOTH = ("apps/api/src/pdf-word.ts", "apps/worker/src/pdf-word.ts", "packages/contracts/src/pdf-word.ts")
WEB = ("apps/web/src/pdf-word.ts", "apps/web/src/pdf-word-upload.ts", "apps/web/src/upload-error.ts")
PROFILE = "packages/contracts/src/pdf-word-profile.ts"
ELECTRONIC = "deploy/shared/pdf-word-electronic.ts"


def require(value, reason):
    if not value:
        raise ValueError(reason)


def git(*args, data=None, index=None):
    env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0")
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    return subprocess.check_output(["git", "-c", "core.autocrlf=false", *args], input=data, env=env)


def oid(ref):
    return git("rev-parse", "--verify", ref).decode().strip()


def put(index, path, content):
    blob = git("hash-object", "-w", "--stdin", data=content).decode().strip()
    git("update-index", "--add", "--cacheinfo", "100644", blob, path, index=index)


def legacy_worker_exports(index):
    # The execution image predates phone registration and telemetry. It needs only
    # the PDF imports, API export, schema and paths, never the main contract index.
    path = "apps/api/package.json"
    original = git("show", WORKER + ":" + path)
    line = next(x for x in git("show", FEATURE + ":" + path).splitlines(keepends=True)
                if x.startswith(b'    "./pdf-word":'))
    marker = b'  "exports": {\n'
    require(original.count(marker) == 1, "Unexpected API package")
    put(index, path, original.replace(marker, marker + line))
    path = "packages/contracts/src/index.ts"
    original = git("show", WORKER + ":" + path)
    lines = git("show", FEATURE + ":" + path).splitlines(keepends=True)
    require(b"import {pdfWordSchemas,pdfWordOpenApiPaths}" in lines[0], "Unexpected contracts")
    for marker, token in ((b"export const schemas = {\n", b"...pdfWordSchemas,"),
                          (b"  const paths: Record<string, Record<string, unknown>> = {\n", b"...pdfWordOpenApiPaths,")):
        line = next(x for x in lines if x.strip() == token)
        require(original.count(marker) == 1, "Unexpected contract surface")
        original = original.replace(marker, marker + line)
    put(index, path, lines[0] + original)


def reviewed_delta(role, commit, index, previous):
    require(previous == PREVIOUS[role], "Previous electronic tree mismatch")
    path, feature, blob = UPDATES[role]
    git("merge-base", "--is-ancestor", feature, commit)
    require(oid(feature + ":" + path) == oid(commit + ":" + path) == blob, "Unreviewed release file")
    put(index, path, git("show", commit + ":" + path))
    tree = git("write-tree", index=index).decode().strip()
    require(tree == EXPECTED[role], "Unexpected release tree")
    delta = git("diff", "--name-only", "--no-renames", previous, tree).decode().splitlines()
    require(delta == [path], "Unexpected release delta")
    return tree


def materialize(role, commit):
    base = {"main": MAIN, "worker": WORKER}[role]
    require(re.fullmatch(r"[0-9a-f]{40}", commit) and oid(commit + "^{commit}") == commit, "Fixed SHA required")
    require(oid("v2.4.1^{commit}") == MAIN and oid("v2.4.1-worker-compat^{commit}") == WORKER,
            "Production baseline mismatch")
    git("merge-base", "--is-ancestor", FEATURE, commit)
    git("merge-base", "--is-ancestor", MAIN, commit)
    git("merge-base", "--is-ancestor", PREVIOUS_COMMIT, commit)
    paths = (["apps", "packages", "python", "db"] if role == "main" else
             ["apps/worker", "python", "apps/api/src/pdf-word*.ts", "packages/contracts/src/pdf-word*.ts"])
    with tempfile.TemporaryDirectory() as temp:
        index = Path(temp) / "scope.index"
        git("read-tree", base, index=index)
        patch = git("diff", "--binary", "--no-ext-diff", "--no-textconv", "--no-renames",
                    FEATURE + "^1", FEATURE, "--", *paths)
        git("apply", "--cached", "--whitespace=nowarn", "-", index=index, data=patch)
        if role == "worker":
            legacy_worker_exports(index)
        checked = git("write-tree", index=index).decode().strip()
        require(checked == CHECKED[role], "Pre-profile tree differs from double-baseline test")
        for path in BOTH + (WEB if role == "main" else ()):
            require(oid(checked + ":" + path) == oid(FEATURE + ":" + path), "Unexpected original module")
            source = PREVIOUS_COMMIT if path == UPDATES["main"][0] else commit
            put(index, path, git("show", source + ":" + path))
        profile = git("show", commit + ":" + ELECTRONIC)
        require(b"PDF_WORD_ELECTRONIC_ONLY: boolean = true;" in profile, "Wrong conversion mode")
        put(index, PROFILE, profile)
        previous = git("write-tree", index=index).decode().strip()
        tree = reviewed_delta(role, commit, index, previous)
        changed = git("diff", "--name-only", "--no-renames", base, tree).decode().splitlines()
        require(len(changed) == (37 if role == "main" else 15), "Unexpected source count")
        return {"commit": commit, "tree": oid(commit + "^{tree}"), "role": role, "base": base,
                "previous_tree": previous, "update_path": UPDATES[role][0], "update_commit": UPDATES[role][1],
                "feature_merge": FEATURE, "checked_tree": checked, "source_tree": tree, "changed": changed}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("commit")
    opts = cli.parse_args()
    print(json.dumps([materialize(k, opts.commit) for k in CHECKED], indent=2))
