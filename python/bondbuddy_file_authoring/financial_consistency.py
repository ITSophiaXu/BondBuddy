"""Independent relationships over actual output values and raw source facts.

This never uses repair-plan expected values as a correctness assertion.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import re

VERSION="financial-consistency-v1"


def agrees(a,b):
    try:
        av,bv=Decimal(str(a["value"])),Decimal(str(b["value"]))
        q=max(Decimal(str(a.get("quantum") or "0.01")),Decimal(str(b.get("quantum") or "0.01")))
        return all(v.is_finite() for v in (av,bv,q)) and q>0 and (av/q).quantize(Decimal(1),rounding=ROUND_HALF_UP)==(bv/q).quantize(Decimal(1),rounding=ROUND_HALF_UP)
    except (InvalidOperation,KeyError,TypeError,ValueError):return False


def key(record):
    return (record.get("scope"),record.get("period"),record.get("start"),record.get("account"))


def conflicts(records, code):
    groups=defaultdict(list)
    for r in records:
        if r.get("value") is not None and r.get("scope") and r.get("period"):groups[key(r)].append(r)
    issues=[]
    for identity,rows in groups.items():
        if len(rows)<2 or all(agrees(a,b) for i,a in enumerate(rows) for b in rows[i+1:]):continue
        values=[Decimal(str(r["value"])) for r in rows]
        issues.append({"code":code,"identity":code+":"+"|".join(str(x) for x in identity),
            "scope":identity[0],"period":identity[1],"start":identity[2],"metric":identity[3],"accounts":[identity[3]],
            "gap":str(max(values)-min(values)),"evidence":[{k:r.get(k) for k in ("source","location","value","quantum")} for r in rows]})
    return issues


def source_conflicts(plan):
    # Note subtotals/gross balances are not proven equivalent to a main total.
    comparable=[f for f in plan.get("source_facts",[]) if
        f.get("priority")==100 and f.get("family") in {"balance","income","cash"}
        or f.get("source_projection")=="equity_closing"]
    return conflicts(comparable,"FINANCIAL_SOURCE_CONFLICT")


def source_ambiguities(plan, confirmed):
    resolved={(i["scope"],i["period"],i.get("start"),i["metric"]) for i in confirmed}
    return [i for i in conflicts(plan.get("source_facts",[]),"FINANCIAL_SOURCE_BASIS_UNRESOLVED")
            if (i["scope"],i["period"],i.get("start"),i["metric"]) not in resolved]


def inspect_output(root, plan):
    from . import financial_occurrences as f
    from .word_patch import q
    blocks=f.layout_document(root.find(q("body")));records=[];balances=[];unchecked=0
    issuer=f.compact((plan.get("retention_policy") or {}).get("issuer_name",""))
    for table in (b for b in blocks if b["kind"]=="t"):
        if table.get("external") or table["family"] not in {"balance","income","cash"}:continue
        if re.search(r"受限|有息|抵押|质押|其中|备考|假设|子公司|参股|担保人",table["title"]):continue
        if re.search(r"[\u4e00-\u9fff]{2,}(?:有限公司|有限责任公司|股份公司)",table["title"]) and (not issuer or issuer not in f.compact(table["title"])):continue
        fs=f.fields(table,default_scope=table.get("scope"),default_unit=table.get("unit"))
        local=[]
        for item in fs:
            if item.get("value") is None or item.get("unit") not in {"元","万元","亿元"} or not item.get("scope") or item["account"] not in f.PRIMARY_ACCOUNTS:continue
            row={"scope":item["scope"],"period":item["period"],"start":item.get("start"),"account":item["account"],
                 "value":item["value"],"quantum":str(f.SCALES[item["unit"]]*Decimal(1).scaleb(-item["precision"])),
                 "location":f"docx/t/{table['block']}/{item['row']}/{item['cell']}"}
            records.append(row);local.append(row)
        grouped=defaultdict(dict)
        for item in local:
            grouped[(item["scope"],item["period"])].setdefault(item["account"],[]).append(item)
        for (sc,period),accounts in grouped.items():
            wanted=("资产总计","负债合计","所有者权益合计")
            if not all(len(accounts.get(a,[]))==1 for a in wanted):continue
            a,l,e=[accounts[k][0] for k in wanted]
            gap=abs(Decimal(a["value"])-Decimal(l["value"])-Decimal(e["value"]))
            tolerance=sum(Decimal(x["quantum"])/2 for x in (a,l,e))
            if gap>tolerance:
                balances.append({"code":"FINANCIAL_BALANCE_MISMATCH","identity":f"balance:{table['block']}:{sc}:{period}",
                    "scope":sc,"period":period,"metric":"资产负债权益平衡","accounts":list(wanted),"gap":str(gap),
                    "evidence":[a,l,e],"tolerance":str(tolerance)})
    for paragraph in (b for b in blocks if b["kind"]=="p" and not b.get("external")):
        text=paragraph["text"]
        if re.search(r"子公司|参股|担保人|分别|增加|减少|增长|较上|受限|有息|扣除",text):continue
        if re.search(r"[\u4e00-\u9fff]{2,}(?:有限公司|有限责任公司|股份公司)",text) and (not issuer or issuer not in f.compact(text)):continue
        sc=f.scope(text) or paragraph.get("scope")
        if not sc:continue
        for ref in f.narrative_references(text,f.PRIMARY_ACCOUNTS):
            if ref["unit"] not in {"元","万元","亿元"} or ref["account"] not in f.PRIMARY_ACCOUNTS or not ref.get("period"):continue
            before=text[max(0,ref["span"][0]-35):ref["span"][0]]
            if not re.search(re.escape(ref["account"])+r"(?:为|是|余额为|金额为)\s*$",f.compact(before)):
                unchecked+=1;continue
            records.append({"scope":sc,"period":ref["period"],"start":ref["period"][:4]+"-01-01" if ref["account"] in f.FLOW else None,
                "account":ref["account"],"value":str(Decimal(str(ref["value"]))*f.SCALES[ref["unit"]]),
                "quantum":str(f.SCALES[ref["unit"]]*Decimal(1).scaleb(Decimal(str(ref["value"])).as_tuple().exponent)),
                "location":f"docx/p/{paragraph['block']}/{ref['span'][0]}"})
    document=conflicts(records,"FINANCIAL_DOCUMENT_CONFLICT")
    sources=source_conflicts(plan)
    ambiguous=source_ambiguities(plan,sources)
    issues=sources+document+balances+ambiguous
    return {"version":VERSION,"compared":len(records),"source_conflicts":len(sources),"document_conflicts":len(document),
            "balance_errors":len(balances),"source_ambiguities":len(ambiguous),"unchecked_prose":unchecked,"issues":issues,
            "status":"mismatch" if sources or document or balances else "not_checked" if ambiguous or not records else "passed"}


def regressions(before,after):
    old={x["identity"]:Decimal(x["gap"]) for x in before["issues"] if not x["code"].startswith("FINANCIAL_SOURCE_")}
    return [x for x in after["issues"] if not x["code"].startswith("FINANCIAL_SOURCE_") and
            (x["identity"] not in old or Decimal(x["gap"])>old[x["identity"]])]


def coupled(position, issue):
    return position.get("scope")==issue.get("scope") and position.get("period")==issue.get("period") and position.get("account") in issue.get("accounts",[])
