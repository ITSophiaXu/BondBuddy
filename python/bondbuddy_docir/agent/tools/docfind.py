"""Search host-prepared note tables (stdlib only).

  python tools/docfind.py <关键词> [<关键词> ...]      # tables whose title/heading/cells contain all keywords
  python tools/docfind.py --table T23                  # print one table with R/C coordinates
  python tools/docfind.py --cell "1年以内" --end 2024-12-31 [--title 账龄] [--unit 万元]
        # one row label + one period across ALL note tables (both years' notes) -> ready-to-paste citations
Coordinates: R = row index (R0 is the header row), C = column index. Cite as note:T23R5C2.
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from docir_lint import TO_YUAN, Sources  # noqa: E402

def _data_dir() -> Path:
    """Ledger and notes: where task.json says (shared in BondBuddy), else the workspace's data/."""
    try:
        task = json.loads((HERE.parent / "task.json").read_text(encoding="utf-8"))
        return (HERE.parent / task["data"]["ledger"]).parent
    except (OSError, KeyError, TypeError, ValueError):
        return HERE.parent / "data"


DATA = _data_dir()
PREFIX_RE = re.compile(r"^(?:[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十\d]+[)）]|\d+[、.．)]|其中[:：]|减[:：]|加[:：])+")


def norm(s: str) -> str:
    return PREFIX_RE.sub("", re.sub(r"\s", "", s or ""))
MAX_ROWS = 40


KIND = {"columns": "", "inferred": "期间为推断", "row_labels": "期间在行名中", "descriptive": "说明性表格", "unresolved": "期间未知"}


def show(t, rows=None):
    inferred = "period_inferred" in t["flags"]
    cols = " | ".join(f"C{c['index']}:{c['label']}"
                      + (f"[{c['period']['type']} {c['period']['end']}{' 推断' if inferred else ''}]" if c.get("period") else "")
                      + (f"[{c['unit']}]" if c.get("unit") else "")
                      for c in t["columns"])
    extra = [x for x in [KIND.get(t.get("period_kind"), "")] + t["flags"] if x and x != "period_inferred"]
    print(f"## {t['table_id']}  {t['title']}  （单位：{t['unit']}；章节：{' / '.join(t['heading_path'])}；{'，'.join(extra)}）")
    print(f"   列：{cols}")
    for i, r in enumerate(t["rows"]):
        if rows is not None and i not in rows:
            continue
        print(f"   R{i}: " + " | ".join(r))


def main():
    # Windows consoles default to a legacy code page; the agent reads our output as UTF-8.
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("keywords", nargs="*")
    ap.add_argument("--table")
    ap.add_argument("--cell", help="row label, e.g. 1年以内 / 其他 / 合计")
    ap.add_argument("--end", help="period end of the column, e.g. 2024-12-31")
    ap.add_argument("--title", help="only tables whose title / heading contains this text")
    ap.add_argument("--unit", default="万元"); ap.add_argument("--decimals", type=int, default=2)
    a = ap.parse_args()
    notes = json.loads((DATA / "notes.json").read_text(encoding="utf-8"))
    tables = notes["tables"]
    if a.cell:
        # Search every note table (both years' notes): rows whose label matches, columns whose period matches.
        src, want, hits = Sources(None, notes), norm(a.cell), []
        for t in tables:
            if a.title and a.title not in " ".join([t["title"], *t["heading_path"]]):
                continue
            for i, r in enumerate(t["rows"][1:], 1):
                if not r or norm(r[0]) != want:
                    continue
                for c in t["columns"]:
                    if not c.get("period") or (a.end and c["period"]["end"] != a.end) or c["index"] >= len(r):
                        continue
                    v, st = src.note_yuan(t["table_id"], i, c["index"])
                    ref = f"note:{t['table_id']}R{i}C{c['index']}"
                    disp = "-" if st == "nil" else (f"{v / TO_YUAN[a.unit]:,.{a.decimals}f}" if v is not None else None)
                    hits.append({"table": t["table_id"], "file": t["source_file_id"], "title": t["title"],
                                 "heading": " / ".join(t["heading_path"]), "column": c["label"],
                                 "period": c["period"]["end"] + (" 推断" if "period_inferred" in t["flags"] else ""),
                                 "raw": r[c["index"]], "display": disp,
                                 "citation": f"[[{disp}|{ref}]]" if disp is not None else None})
        print(json.dumps(hits[:30], ensure_ascii=False, indent=1) if hits else
              "no match（行名或期间不一致；可先用关键词检索确认表格，再用 --table 查看坐标）")
        if len(hits) > 30:
            print(f"... 共 {len(hits)} 条，请加 --title 缩小范围")
        return
    if a.table:
        t = next((t for t in tables if t["table_id"] == a.table), None)
        if t is None:
            print("not found"); return
        show(t); return
    hits = 0
    for t in tables:
        hay = " ".join([t["title"], *t["heading_path"], *[c for r in t["rows"] for c in r]])
        if not all(k in hay for k in a.keywords):
            continue
        hits += 1
        matched = {0} | {i for i, r in enumerate(t["rows"]) if any(k in " ".join(r) for k in a.keywords)}
        show(t, matched if len(t["rows"]) > MAX_ROWS else None)
        if hits >= 8:
            print("... 结果较多，请增加关键词"); break
    if not hits:
        print("no match")


if __name__ == "__main__":
    main()
