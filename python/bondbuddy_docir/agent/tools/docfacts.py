"""Query the host-prepared financial ledger (stdlib only).

  python tools/docfacts.py find <关键词> [--end 2025-06-30] [--scope 合并|母公司] [--statement balance_sheet|income_statement|cash_flow]
  python tools/docfacts.py fmt <fact_id> [--unit 万元] [--decimals 2]
  python tools/docfacts.py calc "<expr with F-ids>" [--percent] [--decimals 2]
  python tools/docfacts.py row "<表格行名>" [--scope 合并] [--statement ...] [--unit 万元] [--decimals 2] [--ends 2025-06-30,2024-12-31]
  python tools/docfacts.py periods

state "nil" = the statement shows "-" / blank for that item and period: write "-" with its citation, e.g. [[-|F0420]].
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from docir_lint import PLACEHOLDER, Sources, TO_YUAN  # noqa: E402

def _data_dir() -> Path:
    """Ledger and notes: where task.json says (shared in BondBuddy), else the workspace's data/."""
    try:
        task = json.loads((HERE.parent / "task.json").read_text(encoding="utf-8"))
        return (HERE.parent / task["data"]["ledger"]).parent
    except (OSError, KeyError, TypeError, ValueError):
        return HERE.parent / "data"


DATA = _data_dir()


def load():
    return json.loads((DATA / "ledger.json").read_text(encoding="utf-8"))


# Row labels in prospectus tables carry numbering / prefixes the ledger items do not have:
# "其中：营业收入", "一、营业总收入", "减：营业成本", "（1）应收账款", "净利润（净亏损以“－”号填列）"
PREFIX_RE = re.compile(r"^(?:[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十\d]+[)）]|\d+[、.．)]|其中[:：]|减[:：]|加[:：]|[:：])+")
SUFFIX_RE = re.compile(r"[（(][^（）()]*(?:填列|损失|亏损)[^（）()]*[)）]$")


def norm_label(s: str) -> str:
    s = re.sub(r"\s", "", s or "")
    s = PREFIX_RE.sub("", s)
    return SUFFIX_RE.sub("", s)


def fmt_value(v: float, decimals: int, percent: bool = False) -> str:
    if percent:
        return f"{v * 100:,.{decimals}f}%"
    return f"{v:,.{decimals}f}"


def main():
    # Windows consoles default to a legacy code page; the agent reads our output as UTF-8.
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find"); f.add_argument("keyword"); f.add_argument("--end"); f.add_argument("--scope")
    f.add_argument("--statement"); f.add_argument("--limit", type=int, default=30)
    g = sub.add_parser("fmt"); g.add_argument("fact_id"); g.add_argument("--unit", default="万元"); g.add_argument("--decimals", type=int, default=2)
    c = sub.add_parser("calc"); c.add_argument("expr"); c.add_argument("--percent", action="store_true"); c.add_argument("--decimals", type=int, default=2)
    c.add_argument("--unit", default=None)
    r = sub.add_parser("row"); r.add_argument("label"); r.add_argument("--scope"); r.add_argument("--statement")
    r.add_argument("--unit", default="万元"); r.add_argument("--decimals", type=int, default=2)
    r.add_argument("--ends", help="comma-separated period ends to keep, e.g. 2025-06-30,2024-12-31")
    sub.add_parser("periods")
    a = ap.parse_args()
    ledger = load()
    if a.cmd == "periods":
        seen = {}
        for x in ledger["facts"]:
            k = (x["period"]["type"], x["period"]["start"], x["period"]["end"])
            seen[k] = seen.get(k, 0) + 1
        for (t, s, e), n in sorted(seen.items(), key=lambda kv: kv[0][2]):
            print(f"{t:8} {s or '':10} {e}  facts={n}")
        return
    if a.cmd == "find":
        out = []
        for x in ledger["facts"]:
            if a.keyword not in "/".join(x["item_path"]):
                continue
            if a.end and x["period"]["end"] != a.end:
                continue
            if a.scope and x["scope"] != a.scope:
                continue
            if a.statement and x["statement"] != a.statement:
                continue
            out.append({"fact_id": x["fact_id"], "item": "/".join(x["item_path"]), "scope": x["scope"],
                        "statement": x["statement"], "period": x["period"], "value": x["value"],
                        "unit": x["unit"], "state": x["value_state"]})
        print(json.dumps(out[: a.limit], ensure_ascii=False, indent=1))
        if len(out) > a.limit:
            print(f"... 共 {len(out)} 条，请加 --end/--scope/--statement 缩小范围")
        return
    src = Sources(ledger, None)
    if a.cmd == "row":
        # One table row -> every period of the matching ledger item(s), already formatted with citations.
        want = norm_label(a.label)
        ends = set(a.ends.split(",")) if a.ends else None
        pick = lambda x: (not a.scope or x["scope"] == a.scope) and (not a.statement or x["statement"] == a.statement) \
            and (ends is None or x["period"]["end"] in ends)
        exact = [x for x in ledger["facts"] if pick(x) and norm_label(x["item_path"][-1]) == want]
        groups = {}
        for x in exact:
            groups.setdefault((x["statement"], x["scope"], "/".join(x["item_path"])), []).append(x)
        out = []
        for (stmt, scope, item), xs in groups.items():
            cells = []
            for x in sorted(xs, key=lambda x: x["period"]["end"], reverse=True):
                v, st = src.fact_yuan(x["fact_id"])
                if st == "nil":
                    disp = "-"
                elif v is None:
                    disp = None                      # conflict / missing: do not use, write 待补 + pending
                else:
                    disp = fmt_value(v / TO_YUAN[a.unit], a.decimals)
                cells.append({"end": x["period"]["end"], "type": x["period"]["type"], "fact_id": x["fact_id"],
                              "state": x["value_state"], "display": disp,
                              "citation": f"[[{disp}|{x['fact_id']}]]" if disp is not None else PLACEHOLDER})
            out.append({"statement": stmt, "scope": scope, "item": item, "unit": a.unit, "periods": cells})
        if not out:
            cand = sorted({"/".join(x["item_path"]) for x in ledger["facts"]
                           if pick(x) and (want in norm_label("/".join(x["item_path"])) or norm_label(x["item_path"][-1]) in want)})
            print(json.dumps({"label": a.label, "matched": [], "candidates": cand[:15],
                              "hint": "没有同名科目；从 candidates 中确认后用 find/fmt，确实没有来源时写“待补”并列入 pending"},
                             ensure_ascii=False, indent=1))
            return
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return
    if a.cmd == "fmt":
        v, st = src.fact_yuan(a.fact_id)
        if st == "nil":
            print(json.dumps({"fact_id": a.fact_id, "state": "nil", "display": "-", "citation": f"[[-|{a.fact_id}]]"},
                             ensure_ascii=False)); return
        if v is None:
            print(json.dumps({"fact_id": a.fact_id, "state": st, "display": None}, ensure_ascii=False)); return
        disp = fmt_value(v / TO_YUAN[a.unit], a.decimals)
        print(json.dumps({"fact_id": a.fact_id, "state": st, "unit": a.unit, "display": disp,
                          "citation": f"[[{disp}|{a.fact_id}]]"}, ensure_ascii=False))
        return
    if a.cmd == "calc":
        v, st, _ = src.resolve("calc:" + a.expr)
        if v is None:
            print(json.dumps({"expr": a.expr, "state": st, "display": None}, ensure_ascii=False)); return
        if a.unit and not a.percent:
            v = v / TO_YUAN[a.unit]
        disp = fmt_value(v, a.decimals, a.percent)
        print(json.dumps({"expr": a.expr, "state": st, "display": disp, "citation": f"[[{disp}|calc:{a.expr}]]"},
                         ensure_ascii=False))


if __name__ == "__main__":
    main()
