"""Financial checker plan; moved without behavior changes."""
from __future__ import annotations
from .identity import *
from .raw_inventory import register as register_raw_observations
from .fact_identity import identity_key, identity_token
from .identity_plan import finalize_identity_plan
from .period_binding import annotate_plan,date_roles,freeze_period_requirements
from .narrative_types import annotate as annotate_types
from .derived import apply as apply_derived
from .prose_locator import annotate as annotate_locator
from .disclosures import prepare as prepare_disclosures

def requested_periods(data):
    details = data.get("target", {}).get("details") or {}
    ps = details.get("target_reporting_periods") or []
    return sorted({p["end"] for p in ps if isinstance(p, dict) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(p.get("end","")))}, reverse=True)


def build_plan(data, layouts):
    raw_observations=register_raw_observations(data,layouts)
    baseline = next((l for l in layouts if l["file"] == data.get("baseline_path")), None)
    if baseline is None:
        return {"version":VERSION,"input_hash":data.get("input_hash"),"positions":[],"unresolved":["baseline_missing"],"raw_observations":raw_observations}
    baseline_material=next((m for m in data.get("materials",[]) if m.get("path")==data.get("baseline_path")),{})
    if (baseline_material.get("source_information") or {}).get("relation") in {"parent","subsidiary","similar_business"}:
        return {"version":VERSION,"input_hash":data.get("input_hash"),"baseline_sha256":data.get("baseline_sha256"),
                "positions":[],"tables":[],"source_facts":[],"unresolved":["reference_issuer_financial_inventory_unconfirmed"],"raw_observations":raw_observations}
    issuer=compact(data.get("target",{}).get("issuer_name", ""))
    own_aliases={"发行人","公司","本公司",issuer};foreign_aliases=set()
    for block in baseline["blocks"]:
        if block["kind"]!="t" or "释义" not in str(block.get("section","")):continue
        for row in block["rows"]:
            if len(row)<2:continue
            meaning=compact(" ".join(c["text"] for c in row[1:]))
            aliases={compact(a) for a in re.split(r"[、，,/]|或",row[0]["text"]) if 2<=len(compact(a))<=40}
            if issuer and issuer in meaning:own_aliases.update(aliases)
            elif re.search(r"有限公司|有限责任公司|股份公司",meaning):foreign_aliases.update(aliases-own_aliases)
    actor_rx=re.compile("|".join(re.escape(a) for a in sorted((own_aliases|foreign_aliases)-{""},key=len,reverse=True)))
    facts, unresolved = source_facts(layouts, data)
    # A main statement's structurally established revenue total can be represented
    # by the prospectus total-revenue row. This is a schema-bound transformation,
    # never a global alias between ordinary and total operating revenue.
    total_scopes=set()
    for b in baseline["blocks"]:
        if b["kind"]=="t" and b["family"]=="income" and not b["external"] and (
            "发行人" in b["title"] or data.get("target",{}).get("issuer_name","__none__") in b["title"]
            or ("财务" in b.get("section","") and not re.search(r"子公司|参股|担保人|[\u4e00-\u9fff]{2,}有限公司",b["title"]))):
            if any(f.get('identity',{}).get('account')=='营业总收入' and not f.get('row_entity_members') and
                   len(f.get('row_members') or ())==1 for f in fields(b,default_unit=b.get('unit') or '万元')):
                total_scopes.add(b.get("scope") or "consolidated")
    for key,records in list(facts.items()):
        s,p,a=key
        if a=="营业收入" and s in total_scopes and not facts.get((s,p,"营业总收入")) and records and all(r.get("reported_topline") for r in records):
            facts[(s,p,"营业总收入")]=[{**r,"mapping":"explicit_main_statement_revenue_total","original_label":"营业收入"} for r in records]
            # Keep the literal whole-account evidence. Full identity prevents
            # its use for whereof components, and insertion deduplicates roles.
    indexed={l["file"] for l in layouts if l.get("financial")}
    unresolved.extend("financial_source_unindexed:"+m["path"] for m in data.get("materials",[])
                      if m.get("role") in {"audit","financial","interimFinancial","notes"} and m.get("path") not in indexed)
    formula_texts=[b["text"] for b in baseline["blocks"] if b["kind"]=="p"]
    formula_texts.extend(a["text"] for a in baseline.get("auxiliary",[]))
    formula_texts.extend(c["text"] for b in baseline["blocks"] if b["kind"]=="t" for row in b["rows"] for c in row)
    formulas=[]
    for text in formula_texts:
        if not re.search(r"[=＝]",text):continue
        for line in re.split(r"[\n；;]",text):
            if re.search(r"[=＝]",line):
                # Formula notes may live in a merged table cell and start with
                # an ordinal. Keep only the explicitly stated expression.
                line=re.sub(r"^.*?\([0-9]+\)","",compact(line))
                formulas.append(line)
    expense_formulas=[]
    for block in baseline["blocks"]:
        if block["kind"]!="p" or "期间费用" not in block["text"]:continue
        text=block["text"];date_list=periods(text)
        for amount in prose_amounts(text):
            prefix=text[:amount["span"][0]]
            if amount["unit"] not in {"元","万元","亿元"} or not re.search(r"期间费用(?:分别)?(?:为|金额为)[^。；;]*$",prefix):continue
            before_dates=[dt for dt in date_list if dt["span"][1]<=amount["span"][0]]
            if not before_dates:continue
            pe=before_dates[-1]["end"];start=before_dates[-1].get("start") or pe[:4]+"-01-01";sc=block["scope"] or "consolidated"
            combinations=[]
            for names in [("销售费用","管理费用","财务费用"),("销售费用","管理费用","研发费用","财务费用")]:
                records=[unique_fact(facts,(sc,pe,name,start)) for name in names]
                if not all(records):continue
                step=SCALES[amount["unit"]]*Decimal(1).scaleb(amount["value"].as_tuple().exponent)
                total=sum(Decimal(v["value"]) for v in records)
                if (total/step).quantize(Decimal(1),rounding=ROUND_HALF_UP)==(amount["value"]*SCALES[amount["unit"]]/step).quantize(Decimal(1),rounding=ROUND_HALF_UP):combinations.append(names)
            if len(combinations)==1:expense_formulas.append("期间费用="+"+".join(combinations[0]))
    if len(set(expense_formulas))==1:formulas.extend(expense_formulas[:1])
    derived_cache={}
    def resolve_fact(key):
        if key not in derived_cache:derived_cache[key]=formula_fact(facts,key,formulas)
        return derived_cache[key]
    wanted = requested_periods(data)
    target_starts={x["end"]:x.get("start") for x in (data.get("target",{}).get("details") or {}).get("target_reporting_periods",[]) if isinstance(x,dict) and x.get("end")}
    all_source = sorted({k[1] for k in facts}, reverse=True)
    if not wanted:
        cutoff = (data.get("target",{}).get("details") or {}).get("reporting_cutoff")
        wanted = sorted({cutoff, *[p for p in all_source if cutoff and p[:4] < cutoff[:4]]}, reverse=True) if cutoff else all_source
    default_unit = None; positions=[]; table_specs=[]; known_accounts=set(CORE)|PRIMARY_ACCOUNTS|{a for (sc,pe,a),rs in facts.items() if any(x["priority"]==100 for x in rs) and not re.search(r"有限公司|有限责任公司|股份公司",a)}
    _table_positions(baseline, data, facts, known_accounts, positions, resolve_fact, table_specs, target_starts, wanted)
    # Match long labels first. Every original citation survives in the denominator.
    labels=sorted({*(a.split("/")[-1] for a in known_accounts if len(a.split("/")[-1])>=3 and re.search(r"[\u4e00-\u9fff]|EBITDA",a.split("/")[-1])),*ALIASES},key=len,reverse=True)
    label_rx=re.compile("|".join(re.escape(a) for a in labels)) if labels else re.compile(r"(?!x)x")
    qualified_accounts=defaultdict(set);segment_scopes=defaultdict(set)
    segment_names={k[2].split("/")[1] for k in facts if k[2].startswith("segment/")}
    for key in facts:
        if key[2].startswith("segment/"):segment_scopes[(key[1],key[2])].add(key[0])
        if "/" in key[2]:qualified_accounts[key[2].split("/")[-1]].add(key[2])
    declared=sorted({x.get("end") for x in data.get("source_reporting_periods",[]) if x.get("end")})
    baseline_cutoff=max(declared or [pe for t in table_specs for pe in t["baseline_periods"]],default=None)
    baseline_annual=max((pe for pe in {*declared,*(pe for t in table_specs for pe in t["baseline_periods"])} if pe.endswith("-12-31") and (not baseline_cutoff or pe<=baseline_cutoff)),default=None)
    source_starts={x["end"]:x["start"] for x in data.get("source_reporting_periods",[]) if x.get("end") and x.get("start")}
    _prose_positions(actor_rx, baseline, baseline_annual, baseline_cutoff, declared, facts, foreign_aliases, label_rx, positions, qualified_accounts, resolve_fact, segment_names, segment_scopes, source_starts, target_starts, wanted,data.get('target',{}).get('issuer_name'))
    _auxiliary_positions(baseline, label_rx, positions)
    freeze_period_requirements(positions,table_specs,baseline,data.get('target',{}).get('issuer_name'))
    plan=finalize_identity_plan({"version":VERSION,"input_hash":data.get("input_hash"),"baseline_sha256":data.get("baseline_sha256"),
            "positions":positions,"tables":table_specs,"unresolved":unresolved,"raw_observations":raw_observations,
            "source_value_states":[state for layout in layouts for state in layout.get('source_value_states',[])]+[
                {'state':'source_missing','source':m['path'],'reason':'financial_source_unindexed'} for m in data.get('materials',[])
                if m.get('role') in {'audit','financial','interimFinancial','notes'} and m.get('path') not in indexed],
            "source_facts":[{"scope":s,"period":p,"account":a,**r} for (s,p,a),rs in facts.items() for r in rs]},data,baseline)
    prepare_disclosures(plan,baseline,layouts,data)
    return annotate_locator(apply_derived(annotate_types(annotate_plan(plan,baseline,data.get('target',{}).get('issuer_name')))),baseline)


def write_plan(data, layouts, path):
    plan=build_plan(data,layouts)
    Path(path).write_text(json.dumps(plan,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    return plan


def _table_positions(baseline, data, facts, known_accounts, positions, resolve_fact, table_specs, target_starts, wanted):
    default_unit = None
    for t in (b for b in baseline["blocks"] if b["kind"]=="t"):
        t={**t,'_identity_issuer':data.get('target',{}).get('issuer_name')}
        if t["external"] or t["family"] == "proforma":
            continue
        declared_issuer=data.get('target',{}).get('issuer_name','')
        title_semantics=semantic_text(t['title'],(declared_issuer,))
        own=("发行人" in title_semantics or bool(literal_spans(t['title'],(declared_issuer,)))
             or ("财务" in t.get("section","") and not re.search(r"子公司|担保人|参股",title_semantics)))
        if re.search(r"[\u4e00-\u9fff]{2,}(?:有限责任公司|有限公司|股份公司)",t["title"]) and "发行人" not in t["title"] and compact(data.get("target",{}).get("issuer_name","__none__")) not in compact(t["title"]):own=False
        if not own:
            continue
        u=unit(t["context"]) or t.get("unit") or default_unit
        if u:
            default_unit=u
        fs=fields(t, default_scope=t["scope"] or "consolidated", default_unit=u)
        unknown=list(unlocated_financial_cells(t,fs,u));positions.extend(unknown)
        if not fs:
            if not unknown and any(NUM.search(c["text"]) for row in t["rows"][1:] for c in row[1:]):
                positions.append({"id":f"unlocated:{t['block']}","kind":"unlocated","account":t["title"],
                    "scope":t["scope"],"period":None,"expected":None,"action":"uncovered",
                    "reason":"financial_table_period_or_unit_unresolved"})
            continue
        old_periods=sorted({f["period"] for f in fs}, reverse=True)
        active=wanted[:len(old_periods)] if wanted else old_periods
        # Map a table's periods once. Rows and ratio subcolumns share the period.
        spec={"id":len(table_specs),"family":t["family"],"title":t["title"],"baseline_block":t["block"],"baseline_periods":old_periods,
              "periods":active,"starts":target_starts,"unit":u,"scope":t["scope"] or "consolidated", "scope_evidence":t.get("scope_evidence"), "labels":sorted({f["account"] for f in fs})}
        table_specs.append(spec)
        grouped=defaultdict(list);repeats=defaultdict(int)
        for f in fs:
            group=(f["account"],f["unit"],f["scope"],f["row"],identity_key(f.get("identity",{}),False))
            repeat=repeats[(group,f['period'])];repeats[(group,f['period'])]+=1
            grouped[(*group,repeat)].append(f);known_accounts.add(f["account"])
        instances=defaultdict(int)
        for (a,measure,sc,ri,identity_group,repeat), originals in grouped.items():
            occurrence=instances[(a,measure,sc,identity_group)];instances[(a,measure,sc,identity_group)]+=1
            for p in active:
                before=next((f for f in originals if f["period"]==p), None)
                representative=before or originals[0]
                is_flow=a in FLOW or t['family'] in {'income','cash'} or representative.get('identity',{}).get('measure')=='flow'
                default_start=p[:4]+(representative['start'][4:] if representative.get('start') else '-01-01')
                expected_start=(target_starts.get(p) or default_start) if is_flow else None
                fact=resolve_fact((representative["scope"],p,a,expected_start,measure))
                if measure=="%" and a not in RATIOS:
                    fact=None  # A monetary literal is never a composition percentage.
                    denom=account(t["rows"][-1][0]["text"])
                    if t["family"] in {"固定资产","无形资产","存货"}:denom=t["family"]
                    numerator=unique_fact(facts,(representative["scope"],p,a))
                    denominator=unique_fact(facts,(representative["scope"],p,denom))
                    fact=({"value":str(Decimal(numerator["value"])/Decimal(denominator["value"])*100),
                           "source":"composition_ratio","priority":100,"location":t["title"],"inputs":[numerator,denominator]}
                          if numerator and denominator and Decimal(denominator["value"])>0 else None)
                conflict = bool(facts.get((representative["scope"],p,a))) and fact is None
                expected = fact["value"] if fact else before["value"] if before and not conflict else None
                positions.append({"id":f"t:{spec['id']}:{occurrence}:{sc}:{a}:{measure}:{p}","kind":"cell","table":spec["id"],
                    "account":a,"occurrence":occurrence,"label":representative["label"],"scope":representative["scope"],"period":p,"start":expected_start,
                    "unit":measure,"precision":representative["precision"],"expected":expected,
                    "action":"update" if fact else "unresolved" if conflict else "retain" if before else "retain_absence" if representative["value"] is None and all(f["value"] is None for f in originals if f["period"] in active) else "unresolved",
                    "source":fact,"old":before or representative,"identity":representative.get("identity",{})})
        _structure_new_positions(active, facts, fs, positions, spec, t, u)
        _statement_new_positions(active, facts, fs, positions, spec, t, u)
        _noncurrent_positions(active, facts, fs, positions, spec, t, u)

def _prose_positions(actor_rx, baseline, baseline_annual, baseline_cutoff, declared, facts, foreign_aliases, label_rx, positions, qualified_accounts, resolve_fact, segment_names, segment_scopes, source_starts, target_starts, wanted,issuer=None):
    for b in baseline["blocks"]:
        if b["kind"]!="p" or b["external"]:
            continue
        txt=b["text"]; spans=[p["span"] for p in periods(txt)]
        ps=[p for p in date_roles(txt,entities=(issuer,)) if p['role'] in ('data','interval','coverage')]
        occurrences=list(label_rx.finditer(compact(txt)))
        if not occurrences:
            continue
        last_amount=None
        actors=list(actor_rx.finditer(txt))
        candidates=[m for m in prose_amounts(txt) if not within_declared_name(txt,m['span'],(issuer,))]
        grouped=defaultdict(list);amount_groups={}
        for i,m in enumerate(candidates):
            prior=txt[max(0,m["span"][0]-200):m["span"][0]]
            hits=list(label_rx.finditer(compact(prior)))
            if hits:
                # A label occurrence starts a new series, including a repeated
                # historical reference later in the same paragraph.
                all_hits=list(label_rx.finditer(compact(txt[:m["span"][0]])))
                key=(account(hits[-1][0]),all_hits[-1].start(),m["unit"])
                grouped[key].append(i);amount_groups[i]=key
        old_periods=sorted({x["end"] for x in ps})
        for index,m in enumerate(candidates):
            if any(a<=m["span"][0]<z for a,z in spans):
                continue
            prior=txt[max(0,m["span"][0]-200):m["span"][0]]
            hits=list(label_rx.finditer(compact(prior)))
            if not hits or not list(label_rx.finditer(compact(re.split(r"[。；;]",prior)[-1]))):
                lo,hi=clause_span(txt,m["span"][0])
                positions.append({"id":f"unlocated-prose:{b['block']}:{m['span'][0]}","kind":"unlocated",
                    "block":b["block"],"clause_span":[lo,hi],"account":txt[lo:hi],"scope":b["scope"],"period":None,
                    "expected":None,"action":"uncovered","reason":"narrative_financial_identity_unresolved"})
                continue
            a=account(hits[-1][0])
            qualified=set(qualified_accounts.get(a,())) if a not in PRIMARY_ACCOUNTS else set()
            category=next((c for c in {"固定资产","无形资产","存货"} if c in prior),None)
            if category:qualified={x for x in qualified if x.startswith(category+"/")}
            if len(qualified)==1:a=next(iter(qualified))
            prior_ps=[p for p in ps if p["span"][1]<=m["span"][0]]
            op=prior_ps[-1]["end"] if prior_ps else None
            raw_account=account(hits[-1][0])
            group=grouped.get(amount_groups.get(index),[])
            prefix=txt[:candidates[group[0]]["span"][0]] if group else ""
            group_labels=list(label_rx.finditer(prefix))
            contiguous=len(group)>1 and all(re.fullmatch(r"[、，,及和与\s]*",txt[candidates[left]["span"][1]:candidates[right]["span"][0]]) for left,right in zip(group,group[1:]))
            series=contiguous or bool(group_labels and ("分别" in prefix[group_labels[-1].end():] or re.search(r"分别(?:实现|取得|发生)?$",compact(prefix[:group_labels[-1].start()]))))
            implicit=bool(re.search(r"最近[一二三四两0-9]+年|近[一二三四两0-9]+年|报告期|\d{4}[-—–]\d{4}年度",txt))
            declared_group=bool(series and implicit and declared and len(group)==len(declared) and set(old_periods).issubset(set(declared)))
            if series and len(group)>1:
                seq=declared if declared_group else old_periods or declared
                if len(group)==len(seq):
                    offset=group.index(index);op=seq[offset]
                else:
                    op=None
            elif not op and re.search(r"最近一期|最近期末|截至报告期末",txt) and declared:
                op=declared[-1]
            np=wanted[0] if wanted and op and op==baseline_cutoff else op
            if series and len(group)>1 and old_periods and baseline_cutoff in old_periods and (not declared or set(old_periods)==set(declared)) and len(group)==len(old_periods) and len(wanted)==len(old_periods):
                np=sorted(wanted)[group.index(index)]
            if declared_group and len(wanted)==len(declared):np=sorted(wanted)[group.index(index)]
            segment=None
            segment_hits=[(hit.end(),name) for name in segment_names for hit in re.finditer(re.escape(name)+r"(?:板块|业务|收入|成本)",txt[:m["span"][0]])]
            segment_concept={"主营业务收入":"营业收入","主营业务成本":"营业成本","其他业务收入":"营业收入","其他业务成本":"营业成本"}.get(raw_account,raw_account)
            if segment_hits and segment_concept in {"营业收入","营业成本","营业毛利润","营业毛利率"}:
                segment=max(segment_hits)[1];a="segment/"+segment+"/"+segment_concept
            clause_prior=re.split(r"[。；;]",prior)[-1]
            other_entity=bool(re.search(r"担保人|担保方|担保公司|增信主体|全国|全省|全市|全行业",clause_prior))
            lo,_=clause_span(txt,m["span"][0])
            owners=[h for h in actors if lo<=h.start()<m["span"][0]]
            related=bool(owners and owners[-1][0] in foreign_aliases and not segment)
            if related:other_entity=True
            if other_entity:np=op
            financial_suffix=compact(prior)[hits[-1].end():]
            before_account=compact(prior)[:hits[-1].start()]
            constraint=bool(re.search(r"不(?:得)?超过|不低于|不得低于|高于|低于|超过|达到.*条件",financial_suffix))
            ambiguous=bool(re.search(r"增加|减少|增长|下降|上升|变动额|差额|减幅|增幅|投资额|投资|原值|原价|账面净值|累计折旧|累计摊销|减值准备|不含|扣除|剔除",financial_suffix)
                           or re.search(r"(?:[0-9一二三四五六七八九十]+年(?:以上|以下)|前[0-9一二三四五六七八九十]+大|受限|关联方|其他|长期|短期|经营性|投资性)(?:的)?$|对[^。；;，,]{1,40}(?:的)?$",before_account))
            if constraint:np=op
            sc=b["scope"] or "consolidated";value=m["value"]
            if a=="实收资本" and wanted and "风险" in str(b.get("section", "")) and "发行人" in clause_prior and re.search(r"尚未|未缴|未到位|不能及时实缴",txt) and not re.search(r"历史|当年|重组|增幅|增长|比较",clause_prior):
                if op in {baseline_cutoff,baseline_annual}:
                    annual=[pe for pe in wanted if pe.endswith("-12-31")]
                    np=max(annual) if op and op.endswith("-12-31") and annual else wanted[0]
                else:ambiguous=True  # An older historical snapshot is not a proven current-period reference.
            if segment:
                matching=segment_scopes.get((np,a),set())
                if not matching:matching=segment_scopes.get((np,a.rsplit("/",1)[0]+"/营业收入"),set())
                if len(matching)==1:sc=next(iter(matching))
            foreign_reference=not segment and bool(re.search(r"子公司|参股公司|标的公司|标的资产",clause_prior))
            if foreign_reference:other_entity=True;np=op
            expected_start=(target_starts.get(np) or (np[:4]+"-01-01" if np else None)) if a in FLOW or a.startswith(("cash/","income/","segment/")) else None
            fact=resolve_fact((sc,np,a,expected_start,m["unit"])) if np and not other_entity and not constraint and not ambiguous else None
            if fact is None and np and a=="营业收入" and not segment and not other_entity and not ambiguous and not constraint and "发行人" in clause_prior and not re.search(r"其中|主营|部分",clause_prior):
                mapped=unique_fact(facts,(sc,np,"营业总收入",expected_start))
                if mapped and mapped.get("mapping")=="explicit_main_statement_revenue_total":fact=mapped
            if other_entity:ambiguous=False
            if not ambiguous and not constraint and m["unit"]=="%" and last_amount and a=="资产总计" and re.search(r"占|比重|比例",prior):
                denominator=unique_fact(facts,(sc,np,a));numerator=unique_fact(facts,(sc,np,last_amount))
                a=last_amount+"/占资产总计比例"
                fact=({"value":str(Decimal(numerator["value"])/Decimal(denominator["value"])*100),
                           "source":"narrative_ratio","location":txt,"priority":100,'inputs':[numerator,denominator]}
                      if numerator and denominator and Decimal(denominator["value"])>0 else None)
            elif m["unit"]=="%" and raw_account=="营业收入" and re.search(r"占营业收入",clause_prior) and not other_entity:
                clause_accounts=list(label_rx.finditer(compact(txt[lo:m["span"][0]])))
                numerator=next((account(h[0]) for h in reversed(clause_accounts) if account(h[0])!="营业收入"),None)
                if numerator:
                    a=numerator+"/占营业收入比例"
                    n=resolve_fact((sc,np,numerator,expected_start,"元")) if np else None
                    d=unique_fact(facts,(sc,np,"营业收入",expected_start)) if np else None
                    fact=({"value":str(Decimal(n["value"])/Decimal(d["value"])*100),"source":"narrative_ratio","priority":100,"location":txt,'inputs':[n,d]} if n and d and Decimal(d["value"]) else None)
            elif m["unit"] in {"元","万元","亿元"}:
                last_amount=a if fact and not ambiguous and not constraint else None
            elif m["unit"]=="%" and a not in RATIOS and (not fact or fact.get("source") not in {"project_formula","narrative_ratio"}):
                fact=None
            conflict=bool(facts.get((sc,np,a))) and fact is None and not other_entity and not constraint
            positions.append({"id":f"p:{b['block']}:{m['span'][0]}","kind":"prose","block":b["block"],
                "text":txt,"other_entity":other_entity or related,"section":b.get("section"),"clause_span":list(clause_span(txt,m["span"][0])),"account":a,"scope":sc,"period":np,"start":expected_start,"old_period":op,"unit":m["unit"],
                "precision":max(0,-value.as_tuple().exponent) if value is not None else 2,
                "expected":None if related else fact["value"] if fact else str(value*SCALES[m["unit"]]) if value is not None and np==op and not ambiguous and not conflict and (op is not None or constraint) else None,
                "action":"unresolved" if related else "update" if fact else "retain" if np==op and not ambiguous and not conflict and (op is not None or constraint) else "unresolved",
                "reason":"related_entity_source_unresolved" if related else "narrative_delta_or_subset" if ambiguous else "financial_constraint_preserved" if constraint else None,"source":fact,
                "span":m["span"],"old_literal":m["literal"],"unit_suffix":m["unit_suffix"],
                "period_index":group.index(index) if series and len(group)>1 and (declared_group or len(group)==len(old_periods)) else None,
                "period_count":len(group) if series and len(group)>1 and (declared_group or len(group)==len(old_periods)) else None,
                "implicit_periods":declared_group,"group":amount_groups.get(index),
                "source_periods":declared if declared_group else old_periods,"target_periods":sorted(wanted) if declared_group else None,
                "source_starts":{**source_starts,**{dt["end"]:dt["start"] for dt in ps if dt.get("start")}}})


def _auxiliary_positions(baseline, label_rx, positions):
    for auxiliary in baseline.get("auxiliary",[]):
        for amount in prose_amounts(auxiliary["text"]):
            hits=list(label_rx.finditer(compact(auxiliary["text"][:amount["span"][0]])))
            if hits:
                positions.append({"id":f"aux:{auxiliary['part']}:{amount['span'][0]}","kind":"unlocated",
                    "account":account(hits[-1][0]),"scope":scope(auxiliary["text"]),"period":None,
                    "expected":None,"action":"uncovered","reason":"auxiliary_financial_reference_unlocated"})


def _structure_new_positions(active, facts, fs, positions, spec, t, u):
    # New nonzero statement accounts also belong to aggregate asset/liability
    # analysis tables. Do not expand ageing, restricted or business subsets.
    asset_accounts={"货币资金","交易性金融资产","应收票据","应收账款","预付款项","其他应收款","存货","合同资产","其他流动资产","长期股权投资","其他权益工具投资","投资性房地产","固定资产","在建工程","无形资产","长期待摊费用","其他非流动资产","使用权资产","开发支出","商誉"}
    liability_accounts={"短期借款","应付票据","应付账款","预收款项","合同负债","应付职工薪酬","应交税费","其他应付款","一年内到期的非流动负债","其他流动负债","长期借款","应付债券","长期应付款","租赁负债","预计负债","递延收益","递延所得税负债","其他非流动负债"}
    title=compact(t["title"])
    composition=None
    if re.search(r"结构|构成",title) and not re.search(r"有息|期限|受限",title):
        if "资产" in title and not any(a in title for a in asset_accounts):composition=asset_accounts
        elif "负债" in title and not any(a in title for a in liability_accounts):composition=liability_accounts
    if composition is not None and "流动" not in title and any(f["account"] in composition for f in fs):
        existing={f["account"] for f in fs}
        denominator="资产总计" if composition is asset_accounts else "负债合计"
        has_percent=any(f["unit"]=="%" for f in fs)
        for a in sorted(composition-existing):
            for pe in active:
                fact=unique_fact(facts,(spec["scope"],pe,a))
                if not fact or fact.get("family")!="balance" or fact["priority"]!=100:continue
                if Decimal(fact['value'])==0 and not any((peer:=unique_fact(facts,(spec['scope'],other,a))) and Decimal(peer['value'])!=0 for other in active):continue
                measures=[(u,fact["value"])]
                total=unique_fact(facts,(spec["scope"],pe,denominator))
                if has_percent:measures.append(("%",str(Decimal(fact["value"])/Decimal(total["value"])*100) if total and Decimal(total["value"]) else None))
                for measure,value in measures:
                    positions.append({"id":f"new:{spec['id']}:{a}:{measure}:{pe}","kind":"cell","table":spec["id"],"account":a,"label":a,
                        "scope":spec["scope"],"period":pe,"unit":measure,"precision":2,"expected":value,"action":"insert","source":fact,"old":None})


def _statement_new_positions(active, facts, fs, positions, spec, t, u):
    # Source-only accounts must be expected even if the model never inserts a row.
    if t["family"] in {"balance","income","cash"}:
        existing={f["account"] for f in fs}
        for s,p,a in sorted(facts):
            if s!=spec["scope"] or p not in active or a in existing or "/" in a:
                continue
            rule=ROLE_EQUIVALENCE['ordinary_income_topline_total']
            if a==rule['source'] and rule['target'] in existing and any(
                r.get('mapping')=='explicit_main_statement_revenue_total' for r in facts.get((s,p,rule['target']),())):
                continue
            belongs=(t["family"]=="income" and a in FLOW) or (t["family"]=="balance" and a not in FLOW and a not in RATIOS and a!="折旧")
            fact=unique_fact(facts,(s,p,a))
            required=bool(fact and (Decimal(fact['value'])!=0 or any((peer:=unique_fact(facts,(s,other,a))) and Decimal(peer['value'])!=0 for other in active)))
            if required and a in PRIMARY_ACCOUNTS and fact["priority"]==100 and fact.get("family")==t["family"]:
                positions.append({"id":f"new:{spec['id']}:{a}:{p}","kind":"cell","table":spec["id"],
                    "account":a,"label":a,"scope":s,"period":p,"unit":u,"precision":2,
                    "expected":fact["value"],"action":"insert","source":fact,"old":None})


def _noncurrent_positions(active, facts, fs, positions, spec, t, u):
    if t["family"]=="noncurrent_composition":
        existing={f["account"] for f in fs}
        new_accounts={p["account"] for p in positions if p["action"]=="insert" and p["account"] not in existing}
        candidates={"递延所得税负债","递延收益","租赁负债","长期借款","长期应付款","其他非流动负债"}
        for a in sorted(new_accounts & candidates):
            for p in active:
                f=unique_fact(facts,(spec["scope"],p,a))
                d=unique_fact(facts,(spec["scope"],p,"非流动负债合计"))
                if not f:continue
                for measure,value in [(u,f["value"]),("%",str(Decimal(f["value"])/Decimal(d["value"])*100) if d and Decimal(d["value"])>0 else None)]:
                    positions.append({"id":f"new:{spec['id']}:{a}:{measure}:{p}","kind":"cell","table":spec["id"],
                        "account":a,"label":a,"scope":spec["scope"],"period":p,"unit":measure,"precision":2,
                        "expected":value,"action":"insert","source":f,"old":None})
