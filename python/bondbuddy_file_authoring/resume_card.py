"""Bounded recovery card built from the current worklist and the most recent batch."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import shlex
from pathlib import Path

from .continuation import checked_path, regular_bytes
from .direct_worklist import worklist_progress


def read_state(root, name, default=None):
    try:
        return json.loads(regular_bytes(root, "scratch/" + name, 32 * 1024 * 1024))
    except FileNotFoundError:
        if default is None:
            raise
        return default


def plan_paths(root, plans, post):
    if not isinstance(plans,list) or not plans:
        raise ValueError("BAD_PLAN")
    result = []
    for name in [*plans, *([post] if post else [])]:
        if not isinstance(name,str) or not name or Path(name).is_absolute():
            raise ValueError("BAD_PLAN")
        path = checked_path(root,name)
        relative = path.relative_to(root).as_posix()
        result.append("./"+relative if relative.startswith("-") else relative)
    if post and (not result[-1].startswith("scratch/") or not result[-1].endswith(".py")):
        raise ValueError("POST_SCRIPT_INVALID")
    return (result[:-1],result[-1]) if post else (result,None)


def plan_info(root, plans, post=None):
    """Fingerprint exactly the ordered files supplied to apply, including its post script."""
    parts, ops = [], []
    try:
        plans,post = plan_paths(root,plans,post)
    except (ValueError,OSError):
        return "", []
    for path in [*plans, *([post] if post else [])]:
        try:
            raw = regular_bytes(root, path, 64 * 1024 * 1024)
        except (ValueError, OSError):
            return "", []
        parts.append([path, sha256(raw).hexdigest()])
        if path in plans:
            try:
                operations = json.loads(raw)["operations"]
                ops.extend(o for o in operations if isinstance(o,dict))
            except (ValueError, TypeError, KeyError):
                continue
    digest = parts[0][1] if len(parts) == 1 else sha256(json.dumps(parts).encode()).hexdigest()
    return digest, ops


def resume_card(root, now=None):
    now = now or datetime.now(timezone.utc)
    clock = read_state(root, ".clock")
    state = read_state(root, "worklist-state.json")
    inventory = read_state(root, "update-inventory.json")
    if inventory.get("version") == "direct-inventory-summary-v1":
        inventory = read_state(root, ".inventory-full.json")
    items = {it["id"]:it for it in inventory["items"]}
    progress = worklist_progress(clock, items.values(), state["items"], now)
    elapsed = (now - datetime.fromisoformat(state.get("last_commit_at", clock["t0"]))).total_seconds()/60
    batch = read_state(root, ".batch.json", {})
    ids = [i for i in batch.get("items", []) if i in items]
    pending = [i for i in ids if i not in state["items"]]
    dry = read_state(root, ".last-dry-run.json", {})
    applied = read_state(root, ".last-apply.json", {})
    opened = batch.get("opened_at", "")
    if dry.get("at","") < opened:
        dry = {}
    if applied.get("at","") < opened:
        applied = {}
    latest = dry if dry.get("at","") >= applied.get("at","") else applied
    try:
        plans,post = plan_paths(root,latest.get("plans") or ["scratch/edit-plan.json"],latest.get("post"))
    except (ValueError,OSError):
        plans,post = [],None
    digest, ops = plan_info(root, plans, post)
    updated = {op.get("location") for op in ops}
    not_planned = [i for i in pending if not any(loc==items[i]["loc"] or loc.startswith(items[i]["loc"]+"/")
                   for loc in updated if isinstance(loc,str))]
    current = bool(digest and dry.get("plan_sha256") == digest)
    written = bool(digest and applied.get("plan_sha256") == digest)
    codes = {k:v for k,v in dry.get("codes", {}).items() if re.fullmatch(r"[A-Z_0-9]{1,60}",k)
             and isinstance(v,int) and 0 <= v <= 5000}
    plan = {"file":plans[0] if plans else None,
            "ops":len(ops),"applied":written,"last_dry_run":None if not dry else {"ok":dry.get("ok") is True,"codes":codes}}
    card = {"card":"direct-resume-v1", **{k:progress[k] for k in ("phase","elapsed_min","remaining_min","tier")},
            "progress":progress["by_priority"],"minutes_since_commit":round(max(0,elapsed),2),
            "batch":{"items":ids.copy(),"no_disposition":pending.copy(),"opened_at":opened or None},
            "plan":plan,"commands":["read --next-batch","apply --dry-run","apply","decide --file scratch/decisions.json","check"]}
    if progress["phase"] == "wrapup":
        action = "read --next-batch 取回未完成组 → decide --rest pending --reason 收尾 → apply → check → 写 delivery.md"
    elif not pending:
        action = "read --next-batch"
    elif written:
        action = "decide --file scratch/decisions.json"
    elif not current:
        plan["not_in_plan"] = not_planned
        action = "apply --dry-run"
    elif not dry.get("ok"):
        action = "改计划，然后 apply --dry-run"
    else:
        action = "apply"
    if action.endswith(("apply","apply --dry-run")) and progress["phase"] != "wrapup":
        args = []
        if len(plans)>1:
            args = ["--plans",*plans]
        elif plans and plans != ["scratch/edit-plan.json"]:
            args = ["--plan",plans[0]]
        if post:
            args.extend(["--post",post])
        if not plans:
            action = "校正本批计划和后处理文件的工作区路径，再运行 apply --dry-run"
        elif args:
            options = shlex.join(args)
            if len(json.dumps(options,ensure_ascii=False).encode()) > 800:
                plan["file_count"] = len(plans)
                action = "沿用本批试运行的全部计划及后处理参数执行 " + action + "（路径总长超过卡片限额）"
            else:
                action += " " + options
    card["next"] = action
    while len(json.dumps(card,ensure_ascii=False).encode()) + 2 > 2000:
        lists = [v for v in (plan.get("not_in_plan"), card["batch"]["items"], card["batch"]["no_disposition"]) if v]
        if lists:
            max(lists, key=len).pop()
        elif codes:
            codes.pop(next(reversed(codes)))
        else:
            raise ValueError("RESUME_CARD_TOO_LARGE")
    return card
