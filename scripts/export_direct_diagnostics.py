"""Export de-identified preparation conditions and command windows from direct execution records."""
import argparse
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from bondbuddy_file_authoring.direct_table_diagnostics import CONDITIONS, LEGACY_REASONS, rule_types
from bondbuddy_file_authoring.period_terms import RELATIVE_TERMS


CATEGORIES = {"bb_read:" + s for s in ("next_batch","item","table","section","loc","material","unknown")} | {
    "bb_apply","bb_dry_run","bb_decide","bb_check","bb_status","bb_help","bb_search","bb_index","raw_read","other"}
REASONS = set(CONDITIONS) | {"F1_TYPE_NOT_APPLICABLE:" + t for t in (*rule_types(),"other")} | {"FINAL"}


def export_tables(report):
    tables = []
    for t in report.get("tables", []):
        if not re.fullmatch(r"t[0-9]+",t["table"]):
            raise ValueError("invalid table coordinate")
        if report.get("version") != "host-plan-report-v2" and t["reason"] in LEGACY_REASONS:
            tables.append({"table":t["table"],"legacy_reason":t["reason"],"possible_reasons":LEGACY_REASONS[t["reason"]]})
            continue
        if t["reason"] not in REASONS:
            raise ValueError("invalid table diagnostic")
        counts = t.get("reason_counts", {})
        if any(k not in REASONS or type(n) is not int or n < 0 for k,n in counts.items()):
            raise ValueError("invalid table reason counts")
        conditions = Counter()
        for code, count in counts.items():
            conditions[CONDITIONS.get(code,"type")] += count
        tables.append({"table":t["table"],"reason":t["reason"],"reason_counts":counts,"conditions":dict(conditions)})
    version = "host-plan-report-v2" if report.get("version") == "host-plan-report-v2" else "host-plan-report-v1"
    return {"version":version,"tables":tables}


def integer(data, key):
    value = data[key]
    if type(value) is not int or value < 0:
        raise ValueError("invalid command metric")
    return value


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z","+00:00")).isoformat()


def export_periods(report):
    """Keep the host's B4 counts and I7 coordinates after its scratch workspace is removed."""
    diagnostics = {}
    refused = {"REVISED_ROW", "NESTED_TABLE", "VMERGE_CONTINUATION", "MULTI_PARAGRAPH",
               "PROTECTED_CONTENT", "HOST_EDIT_STALE", "NON_TEXT_RUN", "HIDDEN_TEXT", "MIXED_FORMAT",
               "HOST_ACTION_NOT_WRITABLE", "OLD_MISMATCH", "HAS_TRACKED_CHANGES", "CROSS_PARAGRAPH", "NEWLINE_ADDED"}
    excluded = {"GLOSSARY", "PROTECTED_SECTION", "HOST_RULES_UNVERIFIED", "RELATIVE_TERM_SLOT"}
    if "b4" in report:
        b4 = report["b4"]
        counts = b4["states"]
        states = {k:integer(counts,k) for k in ("model_changed","explicitized","unprocessed")}
        for key, allowed in (("refused",refused),("excluded",excluded)):
            if not counts[key].keys() <= allowed:
                raise ValueError("invalid B4 reason code")
            states[key] = {k:integer(counts[key],k) for k in counts[key]}
        diagnostics["b4"] = {"candidates":integer(b4,"candidates"),"states":states}
    checks = report.get("guard_invariants",report.get("invariants",{}))
    i7 = checks.get("I7",{})
    if "hits" in i7:
        hits = []
        if type(i7["ok"]) is not bool:
            raise ValueError("invalid I7 outcome")
        for hit in i7["hits"]:
            if (not re.fullmatch(r"docx/(?:p/\d+|t/\d+/\d+/\d+)",hit["loc"])
                    or not RELATIVE_TERMS.fullmatch(hit["term"])
                    or hit["state"] not in {"unprocessed","refused","explicitized"}
                    or hit["why"] not in refused | excluded | {"NOT_IN_INVENTORY","NOT_SELECTED"}):
                raise ValueError("invalid I7 diagnostic")
            hits.append({k:hit[k] for k in ("loc","term","state","why")})
        diagnostics["invariants"] = {"I7":{"ok":i7["ok"],"hits":hits}}
    return diagnostics


def export_windows(budget):
    if "windows" not in budget:
        return {}
    windows = []
    for w in budget["windows"]:
        public = {key:integer(w,key) for key in ("index","compaction_ms","successful_commits","recovery_commands","recovery_bytes")}
        public.update(started_at=timestamp(w["started_at"]),ended_at=timestamp(w["ended_at"]))
        for field in ("counts","output_bytes"):
            if not set(w[field]) <= CATEGORIES:
                raise ValueError("invalid command category")
            public[field] = {k:integer(w[field],k) for k in w[field]}
        public["commands"] = []
        for c in w.get("commands", []):
            if c["category"] not in CATEGORIES or (c["exit_code"] is not None and type(c["exit_code"]) is not int):
                raise ValueError("invalid command record")
            public["commands"].append({"at":timestamp(c["at"]),"category":c["category"],"exit_code":c["exit_code"],
                                       "output_bytes":integer(c,"output_bytes"),"window":integer(c,"window")})
        windows.append(public)
    return {"windows":windows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    exporters = {"tables":export_tables,"windows":export_windows,"periods":export_periods}
    parser.add_argument("kind",choices=exporters)
    parser.add_argument("source",type=Path)
    args = parser.parse_args()
    print(json.dumps(exporters[args.kind](json.loads(args.source.read_bytes()))))
