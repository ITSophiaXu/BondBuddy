"""Disk-backed batch receipts and bounded responses for prepared direct workspaces."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json

from .direct_prepare import save
from .direct_worklist import load, status
from .resume_card import plan_info, resume_card


HELP = {
    "read":"read --next-batch [--max-items N] | --item ID | --loc POS | --table ID | --section ID | --material ID",
    "apply":"apply [--plan FILE | --plans FILE ...] [--dry-run] [--post FILE] [--full]",
    "decide":"decide --file FILE | --rest pending --reason REASON",
    "check":"check [--full]",
    "status":"status [--card]",
}


def grouped(rows, limit):
    counts, first = Counter(), defaultdict(list)
    for row in rows:
        code = str(row.get("code", "UNKNOWN"))[:80]
        ids = row.get("ids") or [row.get("id") or row.get("location") or row.get("loc")]
        counts[code] += len(ids)
        first[code].extend(str(i)[:128] for i in ids[:max(0,limit-len(first[code]))] if i is not None)
    return {"counts":dict(counts),"first":dict(first)}


def command_status(work):
    progress = status(work.root,work.items.values(),work.state)
    if not work.read_guard:
        return progress
    clock = load(work.root,"scratch/.clock")
    now = datetime.now(timezone.utc)
    last = datetime.fromisoformat(work.state_doc.get("last_commit_at",clock["t0"]))
    minutes = max(0,(now-last).total_seconds()/60)
    metrics = load(work.root,"scratch/.metrics.json",{})
    observed = metrics.get("updated_at")
    if observed and datetime.fromisoformat(observed) <= last:
        metrics = {}
    reads = {key:int(metrics.get(key,0)) for key in ("raw_reads","bb_reads")}
    batch = load(work.root,"scratch/.batch.json",{})
    progress.update(minutes_since_commit=round(minutes,2),reads_since_commit=reads,
                    batch_open=sum(i not in work.state for i in batch.get("items",())))
    if minutes >= 6 or reads["raw_reads"] >= 8:
        progress["reminder"] = f"已 {minutes:.1f} 分钟没有提交：先完成当前这一批（apply → decide）。"
    return progress


def bounded(value, limit):
    while len(json.dumps(value,ensure_ascii=False,separators=(",",":")).encode()) + 2 > limit:
        lists = [v for v in value.get("first",{}).values() if v]
        lists.extend(value[k] for k in ("locations","accepted") if value.get(k))
        if not lists:
            raise ValueError("OUTPUT_COUNTS_EXCEED_LIMIT")
        max(lists,key=len).pop()
    return value


def execute(work, args):
    from .direct_batch import InvalidPlan
    from .direct_guard import inspect_work
    if args.action == "status" and args.card:
        if not work.resume_enabled:
            raise ValueError("RESUME_CARD_DISABLED")
        return resume_card(work.root)
    if args.action == "status":
        return command_status(work)
    if args.action == "apply":
        plans = args.plans or [args.plan]
        try:
            value = work.apply(plans,args.dry_run,args.post)
        except InvalidPlan as err:
            value = err.report
        except (ValueError, KeyError, OSError) as exc:
            value = {"ok":False,"errors":[{"code":str(exc)[:80]}]}
        if work.resume_enabled and args.dry_run:
            digest, _ = plan_info(work.root,plans,args.post)
            save(work.root/"scratch/.last-dry-run.json",{"at":datetime.now(timezone.utc).isoformat(),"plans":plans,
                 "post":args.post,"plan_sha256":digest,"ok":value.get("ok") is True,"codes":grouped(value.get("errors",()),0)["counts"]})
    elif args.action == "read":
        value = work.read(args)
    elif args.action == "check":
        value = inspect_work(work)
    else:
        value = work.decide(args.file,args.rest,args.reason)
    if work.read_guard and not args.full:
        if args.action == "check":
            value = {"ok":value["ok"],**grouped(value["issues"],20)}
        elif args.action == "apply":
            if errors := value.pop("errors", None):
                # Full receipts preserve the writer's individual hints.
                value.update(grouped(errors,10))
                hints = {row["code"]:row["hint"] for row in errors if row.get("code")=="DELETE_PERIOD_STILL_IN_WINDOW" and row.get("hint")}
                if hints:
                    value["hints"] = hints
            if "locations" in value:
                value["locations_count"] = len(value["locations"])
                value["locations"] = value["locations"][:20]
    value["_status"] = command_status(work)
    limit = {"check":4000,"apply":8000}.get(args.action)
    return bounded(value,limit) if work.read_guard and not args.full and limit else value
