"""Compute source-bound financial candidates; shadow results never edit the Word file."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
import re
from . import numfmt
from .finance_labels import account, compact, normalize_label, rulepack
from .finance_rules import Facts, change_fingerprint, indicator_fingerprint, note_grid, share_fingerprint
from .formula_fp import Column
from .host_actions import mode


def statement_amounts(tables):
    seen=defaultdict(set)
    for t in tables:
        if not t.get("issuer_statement") or not t["unit"] or not t["scope"]: continue
        for row in t["rows"][t["header_rows"]:]:
            if not row or not (acct:=account(row[0]["text"],t["format"])): continue
            for col in t["columns"]:
                v=next((c for c in row if col["sub"]=="amount" and c["gc"]==col["gc"] and c["span"]==1),None)
                if v and (n:=numfmt.numeric(v["text"],amount_column=True)) is not None:
                    seen[t["format"],t["scope"],col["period"],acct[0]].add(numfmt.convert(n,t["unit"],"元"))
    columns=defaultdict(dict)
    for (form,scope,period,acct),values in seen.items():
        if len(values)==1: columns[form,scope,period][acct]=next(iter(values))
    return columns


def previous(period, basis):
    y,m,d=map(int,period.split("-"))
    if "同比" in basis:
        from calendar import monthrange
        return date(y-1,m,monthrange(y-1,m)[1]).isoformat()
    if "上年末" in basis or "年初" in basis:
        return date(y-1,12,31).isoformat()
    return None


def calculation_inputs(columns,form,scope,period):
    values=columns.get((form,scope,period),{}).copy()
    values.update({"OPEN_"+a:v for a,v in columns.get((form,scope,str(int(period[:4])-1)+"-12-31"),{}).items()})
    values["MONTHS"]=Decimal(period[5:7])
    return values


def financial_shadows(tables, ledger, end):
    if not end: return {}
    old=statement_amounts(tables)
    new=defaultdict(dict)
    facts=Facts(ledger)
    for form,scope,acct,kind,period in facts.by_key:
        entry=facts.unique(form,scope,acct,kind,period)
        if entry:
            new[form,scope,period][acct]=Decimal(entry["value_yuan"])
    indicator_names={name for spec in rulepack("indicators").values() if isinstance(spec,dict) for name in spec["names"]}
    results={}
    for t in tables:
        form,scope=t.get("format"),t.get("scope")
        outcomes=[]
        for row in t["rows"][t["header_rows"]:]:
            if not row: continue
            label=normalize_label(row[0]["text"])
            acct=account(label,form)
            for rule,sub in (("F3","ratio"),("F4","amount"),("F5","change")):
                if mode(rule)=="disabled" or rule=="F4" and label not in indicator_names or rule!="F4" and not acct:
                    continue
                cols=[c for c in t["columns"] if c["sub"]==sub]
                if not cols: continue
                history=[]
                basis=""
                for col in cols:
                    cell=next((c for c in row if c["gc"]==col["gc"] and c["span"]==1),None)
                    p=numfmt.parse(cell["text"]) if cell else None
                    if not p or p[0]=="DASH": break
                    period=col["period"]
                    values=calculation_inputs(old,form,scope,period)
                    if rule=="F3":
                        if acct[0] not in values: break
                        values["NUM"]=values[acct[0]]
                    if rule=="F5":
                        basis=col.get("sub_label",col["label"])
                        prior=previous(period,basis)
                        v=old.get((form,scope,prior),{}).get(acct[0])
                        if v is None or acct[0] not in values: break
                        values.update(CUR=values[acct[0]],PREV=v)
                    history.append(Column(cell["loc"],p[0],p[1].places,period[5:7]!="12",values))
                else:
                    target=calculation_inputs(new,form,scope,end)
                    precision=history[0].places
                    if rule=="F4":
                        val,proof=indicator_fingerprint(label,form,history,target,precision,end[5:7]!="12")
                    elif acct[0] not in target:
                        val,proof=None,"FP_INPUT_MISSING"
                    elif rule=="F3":
                        target["NUM"]=target[acct[0]]
                        val,proof=share_fingerprint(history,target,precision)
                    else:
                        prior=previous(end,basis)
                        v=new.get((form,scope,prior),{}).get(acct[0])
                        if v is None: val,proof=None,"FP_INPUT_MISSING"
                        else:
                            target.update(CUR=target[acct[0]],PREV=v)
                            val,proof=change_fingerprint(history,target,precision,"率" in basis or "%" in basis)
                    latest=max(c["period"] for c in cols)
                    dests=[cell["loc"] for c in cols if c["period"]==latest for cell in row if cell["gc"]==c["gc"] and cell["span"]==1]
                    outcomes.append({"rule":rule,"row":row[0]["loc"],"target":dests[0] if len(dests)==1 else None,
                                     "header":next((c["header"] for c in cols if c["period"]==latest),None),
                                     "value":str(val) if val is not None else None,"proof":proof})
                    continue
                outcomes.append({"rule":rule,"row":row[0]["loc"],"value":None,"proof":"HISTORY_OR_MAPPING_UNVERIFIED"})
        if mode("F6")!="disabled":
            for subtype,spec in rulepack("notes").items():
                if not any(n in t["caption"] for n in spec["caption"]): continue
                matches=[n for n in ledger["notes"] if subtype in n["types"] and n["period"]==end and n["issuer_verified"] and not n.get("period_conflict")
                         and n["scope"] and n["scope"]==scope and n["unit"] and t["unit"]]
                if len(matches)!=1:
                    outcomes.append({"rule":"F6","subtype":subtype,"value":None,"proof":"F6_NOTE_NOT_UNIQUE_OR_CONTEXT_MISSING"})
                    continue
                note=matches[0]
                rows=[[c["text"] for c in r] for r in t["rows"]]
                for col,names in spec.get("values",{"balance":["期末余额","期末数"]}).items():
                    dest,why=note_grid(rows,spec["key"],names)
                    src,why_src=note_grid(note["rows"],spec["key"],names)
                    if not dest or not src or dest.keys()!=src.keys():
                        outcomes.append({"rule":"F6","column":col,"value":None,"proof":why or why_src or "F6_ROW_SET_MISMATCH"})
                        continue
                    for key,(n,r,c) in src.items():
                        v=numfmt.convert(n,note["unit"],t["unit"])
                        _,dr,dc=dest[key]
                        outcomes.append({"rule":"F6","column":col,"row":t["rows"][dr][dc]["loc"],"source":f"{note['loc']}/{r}/{c}",
                                         "value":str(v),"unit":t["unit"],"proof":"EXPLICIT_KEYED_AMOUNT","shadow":True})
        if outcomes: results[t["id"]]=outcomes
    return results
