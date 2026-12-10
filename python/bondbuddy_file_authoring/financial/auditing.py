"""Financial checker auditing; moved without behavior changes."""
from __future__ import annotations
from collections import Counter
from .identity import *
from .fact_identity import compatible, with_entity, identity_key
from .narrative_types import annotate_audit,reason_counts,reason_code

def select_tables(plan, blocks):
    tables=[t for t in blocks if t["kind"]=="t"];matched={};cache={}
    for spec in plan.get("tables",[]):
        scored=[];expected=set(spec.get("labels",[]))
        identifier=re.search(r"表\s*\d+(?:\s*[-—]\s*\d+)+",spec["title"])
        for t in tables:
            candidate_id=re.search(r"表\s*\d+(?:\s*[-—]\s*\d+)+",t["title"])
            same_identity=bool(identifier and candidate_id and compact(identifier[0])==compact(candidate_id[0]))
            compatible=t["family"]==spec["family"] or (same_identity and t["family"].startswith("analysis:") and spec["family"].startswith("analysis:"))
            if not compatible or (t["scope"] or "consolidated")!=spec["scope"] or t["external"]:continue
            key=(spec["scope"],spec["unit"],plan.get('issuer_name'))
            parsed=t.setdefault("_field_cache",{})
            if key not in parsed:parsed[key]=fields({**t,'_identity_issuer':plan.get('issuer_name')},default_scope=spec["scope"],default_unit=spec["unit"])
            fs=parsed[key]
            account_set=t.setdefault("_account_cache",{}).get(key)
            if account_set is None:account_set={f["account"] for f in fs};t["_account_cache"][key]=account_set
            score=len(expected & account_set)/max(1,len(expected))
            scored.append((score,t,fs))
        best=max((n for n,t,fs in scored),default=0)
        chosen=[(t,fs) for n,t,fs in scored if n==best and n>=.9]
        if len(chosen)>1:
            if identifier:
                anchored=[(t,fs) for t,fs in chosen if (candidate_id:=re.search(r"表\s*\d+(?:\s*[-—]\s*\d+)+",t["title"])) and compact(identifier[0])==compact(candidate_id[0])]
                if len(anchored)==1:chosen=anchored
        matched[spec["id"]]=chosen[0][0] if len(chosen)==1 else None
        if len(chosen)==1:cache[spec["id"]]=chosen[0][1]
    assigned=defaultdict(list)
    for identity,t in matched.items():
        if t is not None:assigned[t["block"]].append(identity)
    for identities in assigned.values():
        if len(identities)>1:
            for identity in identities:matched[identity]=None;cache.pop(identity,None)
    return matched,cache


def narrative_references(text, accounts):
    """Literal amount references for a stable paragraph anchor, independently
    of whether the model kept every original amount or rewrote other prose."""
    labels={*ALIASES,*PRIMARY_ACCOUNTS,*(a.split("/")[-1] for a in accounts if "占资产总计比例" not in a)}
    labels={a for a in labels if len(a)>=3 and re.search(r"[\u4e00-\u9fff]|EBITDA",a)}
    rx=re.compile("|".join(re.escape(a) for a in sorted(labels,key=len,reverse=True)))
    result=[];previous=None
    for m in prose_amounts(text):
        prefix=text[max(0,m["span"][0]-200):m["span"][0]]
        hits=list(rx.finditer(compact(prefix)))
        if not hits:continue
        a=account(hits[-1][0]);ps=[d for d in periods(text) if d["span"][1]<=m["span"][0]]
        if m["unit"]=="%" and a=="资产总计" and previous:
            a=previous+"/占资产总计比例"
        elif m["unit"] in {"元","万元","亿元"}:
            previous=a
        result.append({**m,"account":a,"period":ps[-1]["end"] if ps else None})
    return result


def reference_account(key):
    if key.endswith("/占资产总计比例"):
        return key.split("/")[-2]+"/占资产总计比例"
    return key.split("/")[-1]


def source_scope_conflicts(plan, matched, field_cache):
    """Independent source evidence can veto a weak, inherited scope.

    Do not change the frozen expected values to fit the model. Leave conflicting
    positions unresolved, retaining the full denominator and the original Word.
    Explicit captions/sections remain authoritative so genuine errors there
    can still be repaired. Reuse parsed fields and main-statement facts.
    """
    facts=defaultdict(list)
    for item in plan.get("source_facts",[]):
        if item.get("priority")==100 and item.get("family") in {"balance","income","cash"}:
            facts[(item["scope"],item["period"],item["account"])].append(item)
    conflicts=set()
    for spec in plan.get("tables",[]):
        identity=spec["id"];table=matched.get(identity)
        if table is None or spec.get("scope_evidence") in {"explicit","section","issuer_caption"}:
            continue
        for field in field_cache.get(identity,[]):
            if field["account"] not in PRIMARY_ACCOUNTS or field["unit"] not in {"元","万元","亿元"} or field["value"] is None:
                continue
            observed=decimal(field["text"])
            def fact_for(basis):
                key=(basis,field["period"],field["account"])
                return unique_fact(facts,(*key,field["start"])) if field.get("start") else unique_fact(facts,key)
            own=fact_for(spec["scope"])
            if own and observed==decimal(display(own["value"],field["unit"],field["precision"])):
                continue
            other=fact_for("parent" if spec["scope"]=="consolidated" else "consolidated")
            if other and observed==decimal(display(other["value"],field["unit"],field["precision"])):
                conflicts.add(identity);break
    return conflicts


def audit(plan, blocks, selection=None, provenance=None):
    matched,field_cache=selection or select_tables(plan,blocks)
    scope_conflicts=source_scope_conflicts(plan,matched,field_cache)
    field_index={};label_index={}
    for identity,fs in field_cache.items():
        by_key=defaultdict(list);by_label=defaultdict(list)
        for entry in fs:
            by_key[(entry["account"],entry["scope"],entry["period"],entry["unit"])].append(entry)
            by_label[(entry["account"],entry["scope"],entry["unit"])].append(entry)
        field_index[identity]=by_key;label_index[identity]=by_label
    paragraphs=[p for p in blocks if p["kind"]=="p"]
    def shape(txt):
        from .derived import normalize_directions
        txt=normalize_directions(txt)
        marker=re.match(r"^\s*(\d+)[、.]",txt)
        suffix=txt[marker.end():] if marker else txt
        def annotation(match):
            text=match[1]
            for dt in reversed(periods(text)):text=text[:dt["span"][0]]+text[dt["span"][1]:]
            return "" if periods(match[1]) and not re.sub(r"[、，,及和与\s]","",text) else match[0]
        suffix=re.sub(r"[（(]([^）)]+)[）)]",annotation,suffix)
        suffix=REPORT_RELATIVE.sub("@report@",REPORT_SERIES.sub("@report@",suffix))
        return (marker[1]+":" if marker else "")+compact(NUM.sub("#",DATE.sub("@",suffix)))
    prose_index=defaultdict(list);anchor_index=defaultdict(list);amount_cache={};period_cache={};old_amount_cache={};shape_cache={}
    for b in paragraphs:
        prose_index[shape(b["text"])].append(b)
        marker=re.match(r"^\s*(\d+)[、.]",b["text"])
        if marker:anchor_index[(b.get("section"),marker[1])].append(b)
    copies=defaultdict(set)
    for p in plan["positions"]:
        if p["kind"]=="cell":copies[(p["table"],p["account"],p["unit"],p["scope"],identity_key(p.get("identity",{}),False))].add(p.get("occurrence",0))
    grouped_prose=defaultdict(list)
    for p in plan["positions"]:
        if p["kind"]=="prose":grouped_prose[p["block"]].append(p)
    mapped_labels=defaultdict(set)
    for original in plan["positions"]:
        label=(original.get("source") or {}).get("original_label")
        if original["kind"]=="cell" and label:mapped_labels[(original["table"],original["account"])].add(label)
    shape_cache={text:shape(text) for text in {p["text"] for p in plan["positions"] if p["kind"]=="prose"}}
    items=[]
    for p in plan["positions"]:
        result={**p,"verdict":"uncovered","target":None}
        if p.get("table") in scope_conflicts:
            result.update(verdict="unresolved",reason="financial_scope_source_conflict")
            items.append(result);continue
        if p["kind"]=="unlocated":
            if p.get('action')=='unresolved':result['verdict']='unresolved'
            items.append(result);continue
        if p["action"]=="retain_absence" and p["expected"] is None:
            result["verdict"]="unresolved";items.append(result);continue
        absence=p["expected"] is None and p["action"]=="retain"
        if p["expected"] is None and not absence:
            result["verdict"]="unresolved";items.append(result);continue
        if p["kind"]=="cell":
            t=matched.get(p["table"])
            if t:
                fs=field_cache[p["table"]]
                candidates=[f for f in field_index[p["table"]].get((p["account"],p["scope"],p["period"],p["unit"]),[]) if not p.get("start") or (f.get("start") or f["period"][:4]+"-01-01")==p["start"]]
                if p.get("identity"):
                    candidates=[entry for entry in candidates if compatible(p["identity"],with_entity(entry.get("identity",{}),plan.get("issuer_name")))]
                count=len(copies[(p["table"],p["account"],p["unit"],p["scope"],identity_key(p.get("identity",{}),False))])
                if len(candidates)==count and p.get("occurrence",0)<len(candidates):
                    f=sorted(candidates,key=lambda x:x["row"])[p.get("occurrence",0)]
                    result["target"]={"block":t["block"],"row":f["row"],"cell":f["cell"],"text":f["text"]}
                    if absence:
                        result["verdict"]="correct" if compact(f["text"])==compact((p.get("old") or {}).get("text","")) else "wrong"
                    else:
                        wanted=display(p["expected"],p["unit"],p["precision"])
                        result["verdict"]="correct" if decimal(f["text"])==decimal(wanted) else "missing" if f["value"] is None else "wrong"
                elif not candidates:
                    present=label_index[p["table"]].get((p["account"],p["scope"],p["unit"]),[])
                    alternatives=mapped_labels[(p["table"],p["account"])]
                    changed_label=any(f["account"] in alternatives and f["scope"]==p["scope"] and f["unit"]==p["unit"] for f in fs)
                    if not present and changed_label:
                        result["reason"]="financial_concept_label_changed"
                    elif not present and not absence:
                        result["verdict"]="missing";result["target"]={"block":t["block"],"insert":True}
        else:
            candidates=[b for b in prose_index.get(shape_cache[p["text"]],[]) if not b["external"] and b.get("section")==p.get("section")]
            fallback=False
            if not candidates:
                marker=re.match(r"^\s*(\d+)[、.]",p["text"])
                group=grouped_prose[p["block"]]
                if marker and all(x["expected"] is not None for x in group):
                    token=p["account"].split("/")[1] if "/" in p["account"] else p["account"]
                    candidates=[b for b in anchor_index.get((p.get("section"),marker[1]),[]) if token in compact(b["text"]) and not b["external"]]
                    fallback=bool(candidates)
            if len(candidates)==1:
                b=candidates[0]
                if fallback:
                    group=grouped_prose[p["block"]]
                    result["target"]={"block":b["block"],"anchor_only":True}
                    refs=narrative_references(b["text"],[x["account"] for x in group])
                    key=reference_account(p["account"])
                    choices=[x for x in refs if x["account"]==key and x["unit"]==p["unit"]]
                    same=[x for x in group if x["account"]==p["account"] and x["unit"]==p["unit"]]
                    if len(choices)==len(same)==1:
                        m=choices[0]
                        result["target"]={"block":b["block"],"span":m["span"],"text":m["literal"]}
                        correct=m["value"]==decimal(display(p["expected"],p["unit"],p["precision"])) and m["period"]==p["period"]
                        result["verdict"]="correct" if correct else "missing" if p["action"]=="update" and m["period"]==p["old_period"] else "wrong"
                else:
                    if b["block"] not in amount_cache:amount_cache[b["block"]]=prose_amounts(b["text"])
                    if p["block"] not in old_amount_cache:old_amount_cache[p["block"]]=prose_amounts(p["text"])
                    matches=amount_cache[b["block"]];originals=old_amount_cache[p["block"]]
                    index=next((i for i,m in enumerate(originals) if m["span"][0]==p["span"][0]),None)
                    if index is not None and index<len(matches):
                        m=matches[index]
                        if b["block"] not in period_cache:
                            from .period_binding import date_roles
                            period_cache[b["block"]]=[d for d in date_roles(b['text'],entities=(plan.get('reporting_entity_literal') or plan.get('issuer_name'),)) if d['role'] in ('data','interval','coverage')]
                        ps=period_cache[b["block"]]
                        if p.get("period_count"):
                            observed=sorted({x["end"] for x in ps})
                            annotations=list(re.finditer(r"[（(]([^）)]+)[）)]",b["text"][:m["span"][0]]))
                            if annotations:
                                local_periods=sorted({dt["end"] for dt in periods(annotations[-1][1])})
                                if len(local_periods)==p["period_count"]:observed=local_periods
                            period=observed[p["period_index"]] if len(observed)==p["period_count"] else None
                        else:
                            prior=[x for x in ps if x["span"][1]<=m["span"][0]]
                            period=prior[-1]["end"] if prior else None
                        result["target"]={"block":b["block"],"span":m["span"],"text":m["literal"]}
                        correct=m["unit"]==p["unit"] and m["value"]==decimal(display(p["expected"],p["unit"],p["precision"])) and period==p["period"]
                        result["verdict"]="uncovered" if period is None else "correct" if correct else "missing" if p["action"]=="update" and period==p["old_period"] else "wrong"
        if p.get('derivation') and (result.get('target') or {}).get('span') and result['verdict']=='correct':
            from .derived import direction_edits
            edits,reason=direction_edits(b['text'],p,result['target']['span'])
            if edits or reason:result.update(verdict='wrong' if edits else 'unresolved',reason=reason)
        items.append(result)
    from .period_binding import annotate_report
    from .disclosures import audit_disclosures
    audit_disclosures(plan,blocks,items,matched,field_cache)
    from .prose_locator import audit_positions
    audit_positions(plan,blocks,items,provenance)
    annotate_report(items,blocks,plan.get('tables',[]))
    frozen_inventory=annotate_audit(plan,items)
    counts={k:sum(i["verdict"]==k for i in items) for k in ["correct","missing","wrong","uncovered","unresolved"]}
    return {"version":VERSION,"total":len(items),"covered":sum(counts[k] for k in ["correct","missing","wrong"]),
            **counts,"positions":items,"inventory":frozen_inventory,"reason_counts":reason_counts(items),
            "location_counts":dict(Counter(p['location_status'] for p in items if p.get('location_status'))),
            "unresolved_sources":plan.get("unresolved",[])}


def summary(report):
    return {"version":"direct-financial-v1","status":"rolled_back" if report.get("repair_status")=="rolled_back" else "mismatch" if report["missing"]+report["wrong"] else
            "not_checked" if not report["total"] or report["uncovered"]+report["unresolved"] or report["unresolved_sources"] else "passed",
            "compared":report["covered"],"coverage":{k:report[k] for k in ["total","covered","correct","missing","wrong","uncovered","unresolved"]},
            "reason_counts":reason_counts(report['positions']),
            "issues":[{"code":"FINANCIAL_"+p["verdict"].upper(),"position_id":p["id"],"metric":p["account"],"reason_code":reason_code(p),
                       **({"value_type":p['value_type']} if p.get('value_type') else {}),
                       **({"scope":p["scope"]} if p.get("scope") else {}),
                       **({"period":p["period"]} if p.get("period") else {}),
                       **({"reason":p["reason"]} if p.get("reason") else {})}
                      for p in report["positions"] if p["verdict"]!="correct"],
            "unchecked":(["financial_scope_source_conflict"] if any(p.get("reason")=="financial_scope_source_conflict" for p in report["positions"]) else [])+\
                (["financial_occurrences_uncovered"] if report["uncovered"] else [])+\
                (["financial_occurrences_unresolved"] if report["unresolved"] else [])+report.get("unresolved_sources",[]),
            "corrected":len(report.get("corrected",[]))}
