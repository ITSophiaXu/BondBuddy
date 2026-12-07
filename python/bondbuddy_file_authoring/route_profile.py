"""Size a direct worklist from measured route speed and recent completed runs."""
import json
import math
import os
from collections import Counter
from functools import lru_cache
from statistics import median

from .finance_labels import RULEPACK


@lru_cache(maxsize=1)
def registered_routes():
    rows = json.loads((RULEPACK / "routes.yaml").read_text(encoding="utf-8"))
    profiles = {(r["route"], r["reasoning_effort"]): r for r in rows}
    if not rows or len(profiles) != len(rows) or any(
        not math.isfinite(r["step_seconds"]) or r["step_seconds"] <= 0 or not r["coef_source"] for r in rows
    ):
        raise ValueError("ROUTE_PROFILE_INVALID")
    return profiles


def route_profile(route, effort, estimated, high, work=None, priority_work=None, coefficients=None, history=()):
    profiles = registered_routes()
    row = profiles.get((route, effort))
    basis = "measured" if row else "fallback_slowest"
    if row is None:
        row = max(profiles.values(), key=lambda p: p["step_seconds"])

    # Most recent first. A retry or an observation from another effort cannot fill a slot.
    recent = {}
    for run in history:
        if run.get("route") == route and run.get("reasoning_effort") == effort and run.get("run_id"):
            recent.setdefault(run["run_id"], run)
        if len(recent) == 5:
            break
    factors = {}
    if len(recent) == 5:
        for kind, coefficient in (coefficients or {}).items():
            observed = [r["by_type"].get(kind, {}).get("requests_per_resolved_item") for r in recent.values()]
            if coefficient <= 0 or not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in observed):
                continue
            ratio = median(observed) / coefficient
            if ratio < 0.70 or ratio > 1.30:
                factors[kind] = ratio

    # Leave the one-off setup cost intact. Weight the correction for each type by
    # its actual count in this queue, independently for the high-priority subqueue.
    def adjusted(raw, weights):
        return round(raw + sum(weight * (factors.get(kind, 1) - 1) for kind, weight in (weights or {}).items()))

    total, priority = adjusted(estimated, work), adjusted(high, priority_work)
    step = row["step_seconds"]
    for tier, minutes in (("T1", 50), ("T2", 80), ("T3", 120)):
        capacity = minutes * 60 / step
        if total <= round(capacity * 0.84) and priority <= round(capacity * 0.70):
            break
    return {"tier": tier, "minutes": minutes, "tier_basis": basis, "step_seconds": step, "route": route,
            "reasoning_effort": effort, "coef_source": row["coef_source"], "calibration_by_type": factors,
            "calibration_factor": total / estimated if estimated else 1, "raw_est_requests": estimated,
            "raw_est_requests_high": high, "est_requests": total, "est_requests_high": priority}


def profile_queue(items, high, estimated, estimated_high, context=None):
    provider = os.getenv("BB_CODEX_PROVIDER", "deepseek")
    route = ("copilot" if provider == "copilot_enterprise" else provider) + "/" + os.getenv("BB_CODEX_MODEL", "")
    effort = os.getenv("BB_DIRECT_REASONING_EFFORT") or os.getenv("BB_CODEX_REASONING_EFFORT") or ""
    context = context or {"route": route, "reasoning_effort": effort}
    counts = Counter(i["type"] for i in items)
    priority = Counter(i["type"] for i in high)
    item_cost = float(os.getenv("BB_DIRECT_EST_ITEM", "1"))
    table_cost = float(os.getenv("BB_DIRECT_EST_TABLE", "3"))
    coefficients = {kind: item_cost + (table_cost if kind.endswith("table") or kind.startswith("table_") else 0)
                    for kind in counts}
    return route_profile(context["route"], context["reasoning_effort"], estimated, estimated_high,
                         {kind: n * coefficients[kind] for kind, n in counts.items()},
                         {kind: n * coefficients[kind] for kind, n in priority.items()},
                         coefficients, context.get("history", []))
