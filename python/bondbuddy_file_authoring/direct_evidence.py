"""Build original-location evidence, disclosure facts and an ordered worklist."""
from collections import defaultdict
from decimal import Decimal
import json
import re

from . import numfmt
from .finance_labels import compact, normalize_label
from .finance_ledger import column_period, explicit_end


SUBSIDY = re.compile("政府补助|政府补贴|财政补助|财政补贴")
EXCLUDED = re.compile("手续费返还|加计抵减|债务重组|递延收益余额|资本公积|政府购买服务|代建收入")


def amount_notes(table):
    """Keep unknown columns available to the reader without assigning them a period."""
    from datetime import date
    end = date.fromisoformat(table["period"]) if table["period"] else None
    headers = table["rows"][:3]
    for r, row in enumerate(table["rows"]):
        if not row or not compact(row[0]):
            continue
        for c, text in enumerate(row[1:], 1):
            number = numfmt.numeric(text, amount_column=True)
            p = numfmt.parse(text)
            if number is None or p[0] != "DASH" and p[1].pct:
                continue
            names = [h[c] for h in headers[:r] if c < len(h) and h[c].strip() and not numfmt.parse(h[c])]
            periods = {v for h in names if (v := column_period(h, end, "income_statement" if
                       any(k in h for k in ("发生", "本期金额", "上期金额", "累计", "年度", "1-")) else "balance_sheet"))}
            point = next(iter(periods)) if len(periods) == 1 else None
            if table.get("period_conflict") and not any(explicit_end(h) for h in names):
                point = None
            yield {"loc": f"{table['loc']}/{r}/{c}", "source": "docx_table", "material": table["material"],
                   "label": normalize_label(row[0]), "account": table["account"], "column": "/".join(names),
                   "unit": table["unit"], "scope": table["scope"], "period": point[0].isoformat() if point else None,
                   "kind": point[1] if point else None, "issuer_verified": table["issuer_verified"], "value": str(number)}


def obligations(paragraphs, ledger, venue, end):
    public = re.compile(r"(?:发行人|公司).{0,30}(?:系|属于|为).{0,10}(?:地方国有|市属国有|区属国有|县属国有)|"
                        r"(?:发行人|公司)(?:是|系|为)由[^。；]{1,30}[市县区]人民政府[^。；]{0,16}设立的国有(?:控股|独资)公司|"
                        r"(?:实际控制人|控股股东)(?:为|系|是).{1,24}(?:[市县区]人民政府|[市县区]财政局|[市县区]国有资产监督管理委员会)")
    activities=r"(?:市政基础设施建设|土地开发整理|公益性住房建设|基础设施[、及和]市政[^。；]{0,12}工程建设)"
    business = re.compile(r"(?:发行人|公司|主营业务)[^。；]{0,32}(?:从事|业务包括|负责|承担|业务为|业务主要为)[^。；]{0,70}"
                          +activities+r"|(?:发行人|公司)作为[^。；]{0,30}"+activities+r"[^。；]{0,24}(?:承担者|实施主体|建设主体)")
    evidence = [[p["loc"] for p in paragraphs if pattern.search(compact(p["text"])) and
                 not re.search("若|如属|应当|假设", p["text"])] for pattern in (public, business)]
    proven = venue == "SSE" and all(evidence)
    if venue and venue != "SSE":
        applicability = "not_applicable"
    else:
        applicability = "proven" if proven else "unknown"
    facts = []
    for period in sorted({r["period"] for r in ledger["records"] if r["period"] and r["period"] <= (end or "")}):
        rows = [r for r in ledger.get("note_records", []) if r["period"] == period and r["issuer_verified"]
                and r["scope"] == "合并" and r["unit"] and r["kind"] == "flow"]
        totals = [r for r in rows if re.fullmatch("计入当期损益的政府(?:补助|补贴)(?:金额|合计|总额)?", r["label"])]
        if len(totals) == 1:
            parts, source_order = totals, 1
        elif not totals:
            parts = [r for r in rows if (SUBSIDY.search(r["label"]) or "增值税即征即退" in r["label"]) and not EXCLUDED.search(r["label"])
                     and ("其他收益" in r["account"] or "营业外收入" in r["account"] or "冲减成本费用" in r["column"])]
            if not parts or len({(r["account"], r["label"]) for r in parts}) != len(parts):
                continue
            source_order = 2
        else:
            continue
        amount = sum(numfmt.convert(Decimal(r["value"]), r["unit"], "元") for r in parts)
        profits = [r for r in ledger["records"] if r["period"] == period and r["scope"] == "合并"
                   and r["label"] == "净利润" and r["kind"] == "flow" and not r["restated"]]
        profit = Decimal(profits[0]["value_yuan"]) if len(profits) == 1 else None
        facts.append({"period": period, "amount_yuan": str(amount), "share_pct": str(amount / profit * 100)
                      if profit is not None and profit > 0 else None, "source_order": source_order,
                      "sources": [r["loc"] for r in parts + profits], "scope_status": "candidate"})
    return {"applicable": applicability, "applicability_sources": [x[:4] for x in evidence],
            "basis": "上交所第3号指引第三十一条", "facts": facts}


def order_inventory(items, groups):
    lookup = {it["id"]: it for it in items}
    # A paragraph may cite two different tables. Overlapping groups are one transaction.
    merged = []
    for group in groups:
        members = {m["id"]: m for m in group["members"]}
        previous = [g for g in merged if any(m["id"] in members for m in g["members"])]
        for g in previous:
            members.update({m["id"]: m for m in g["members"]})
            merged.remove(g)
        merged.append(dict(group, members=list(members.values())))
    pos = lambda it: int(m[1]) if (m := re.match(r"docx/[pt]/(\d+)", it["loc"])) else -1
    for g in merged:
        entries = [lookup[m["id"]] for m in g["members"]]
        ranks = [it["priority"] for it in entries if it["priority"]]
        g["priority"] = min(ranks, key="HML".index) if ranks else None
        for it in entries:
            it.update(group=g["id"], sort_pos=min(map(pos, entries)))
            if it["priority"]:
                it["priority"] = g["priority"]
    ordered = sorted((i for i in items if i["priority"]), key=lambda it: (
        "HML".index(it["priority"]), it.get("sort_pos", pos(it)), it.get("group", it["id"]), pos(it)))
    return merged, [i["id"] for i in ordered]


class EvidenceIndex:
    def __init__(self, ledger, end):
        self.by_label = defaultdict(list)
        self.notes = ledger["notes"]
        for r in ledger["records"]:
            if r["period"] == end:
                self.by_label[r["label"]].append(r)
        self.labels = sorted((key for key in self.by_label if len(key) > 1), key=len, reverse=True)

    def make(self, it, p, t):
        body = compact(p["text"] if p else it.get("title", ""))
        row_names = [normalize_label(r[0]["text"]) for r in t["rows"] if r] if t else []
        labels = list(dict.fromkeys(row_names or [label for label in self.labels if label in body]))
        names = [compact(v) for v in [it.get("caption", ""), it.get("title", ""), body, *labels] if v]
        notes = []
        for n in self.notes:
            key = normalize_label(n["account"])
            if len(key) > 1 and any(key == v or key in v for v in names):
                notes.append({"material": n["material"], "loc": n["loc"], "account": n["account"],
                              "rows": len(n["rows"]), "columns": (n["rows"] or [[]])[0][:12],
                              "period": n["period"], "unit": n["unit"], "scope": n["scope"]})
        records = [r for key in labels for r in self.by_label.get(key, ())]
        candidates = [{k: r[k] for k in ("loc", "label", "value", "unit", "scope", "period", "kind")} for r in records]
        baseline = {"loc": it["loc"]}
        if p:
            baseline.update(text=p["text"][:1500], sha=p["sha"])
        if t:
            baseline.update(caption=t["caption"], unit=t["unit"], table=t["id"], rows=len(t["rows"]),
                            columns=t["columns"], row_labels=labels[:100])
        doc = {"id": it["id"], "baseline": baseline, "note_tables": notes[:10],
               "candidates": candidates[:max(0, 20-min(10,len(notes)))],
               "match": "account_exact" if candidates else "caption_keyword" if notes else "none"}
        if it.get("obligation"):
            doc["facts"] = it.get("facts", [])
        size = lambda: len(json.dumps(doc, ensure_ascii=False).encode("utf-8"))
        for seq in (doc["candidates"], doc["note_tables"], baseline.get("row_labels", []), baseline.get("columns", [])):
            while seq and size() > 15_800:
                seq.pop()
        return doc
