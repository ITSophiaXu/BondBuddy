"""Financial checker identity; moved without behavior changes."""
from __future__ import annotations
from .parsing import *
from urllib.parse import quote
from openpyxl.utils import get_column_letter
from .fact_identity import with_entity, identity_key, declared_entity, UNKNOWN,statement_item_account
from .semantic_rules import VOCABULARY,ROLE_EQUIVALENCE,STRUCTURE_RULES
from .period_binding import date_roles,source_report_dates
from .source_structure import logical_tables,statement_heading,table_unit,value_state,identifier,source_location,caption_key,outline


def _income_intermediate_roles(literal,rule):
    """Classify presentation evidence, never turn an entity into an account."""
    if identifier(literal) or re.search(VOCABULARY['named_entity']['pattern'],literal):return set()
    if re.search(ROLE_EQUIVALENCE['statement_item_namespace']['unconfirmed_label'],literal):return set()
    roles={name for name,role in rule['proposal_roles'].items() if re.search(role['pattern'],literal)}
    if re.search(rule['outside_operating'],literal):roles.add('outside_operating')
    return roles


def _ordinary_income_proposal(table,head):
    """Primary format proposal; raw-source certification remains independent."""
    rule=ROLE_EQUIVALENCE['ordinary_income_topline_total']
    owner=table.get('_identity_issuer','')
    if len(table.get('_label_regions',()))>1:return False
    if table.get('family')!='income' or caption_key(table.get('title',''),owner)!=rule['caption']:return False
    labels=[]
    for row in table['rows'][head:]:
        label=next((c for c in row if c['col']==c.get('_row_label_col')),None)
        if label is None or not label['text'].strip():continue
        raw=entity_literal(label['text']);rank,prefix=outline(raw,owner)
        labels.append((account(raw),rank,compact(raw[prefix:]),
                       max(label.get('indent',0),len(label['text'])-len(label['text'].lstrip())),label))
    sources=[r for r in labels if r[0]==rule['source']]
    if len(sources)!=1 or any(r[0]==rule['target'] for r in labels):return False
    source=sources[0]
    if source[4].get('_row_entity_members') or len(source[4].get('_row_members') or ())!=1:return False
    # A missing word such as 'revenue' does not prove that an unknown item
    # belongs to an ordinary-enterprise format. Require an observed economic
    # role or explicit operation, instead of enumerating financial industries.
    for canonical,rank,literal,indent,field in labels:
        if canonical==rule['source'] or literal.startswith(VOCABULARY['subset_prefix']['value']):continue
        if field.get('_row_entity_members') or not _income_intermediate_roles(literal,rule):return False
    axis=source[4]['col']
    for row in table['rows'][:head]:
        for cell in row:
            if cell['col']<=axis<cell['col']+cell['span']:
                literal=caption_key(cell['text'],owner)
                if literal not in ('',rule['caption']) and not re.fullmatch(STRUCTURE_RULES['label_axis']['pattern'],literal):return False
    if any(r[0]!=rule['source'] and not r[2].startswith(VOCABULARY['subset_prefix']['value']) and
           not re.search(rule['outside_operating'],r[0]) and re.search(rule['revenue_component'],r[0]) for r in labels):return False
    ranks=[r[1] for r in labels if r[1] is not None]
    top=min(ranks) if ranks else None
    closing=[r for r in labels if r[0]==rule['closing']]
    if not closing and len(labels)!=2:return False
    if closing and (len(closing)!=1 or closing[0][2].startswith(VOCABULARY['subset_prefix']['value']) or
                    ranks and closing[0][1]!=top or closing[0][3]!=source[3]):return False
    peers=[r for r in labels if not r[2].startswith(VOCABULARY['subset_prefix']['value']) and
           not re.fullmatch(rule['subtraction'],r[2])]
    # A proposal can retain the legacy incomplete prefix case; the independent
    # reader still requires a complete cost/profit close before any write.
    return bool(peers and (not ranks or source[1]==top) and source[3]==min(r[3] for r in peers) and
                any(re.fullmatch(rule['subtraction'],r[2]) for r in labels))

def _peer_reporting_scope(headers,fallback,composite_allowed=False,owners=()):
    claims=None
    rule=VOCABULARY['composite_scope_header']
    for raw in headers:
        text=entity_literal(semantic_text(raw,owners))
        if re.match(rule['relative_prefix'],text) and any(token in text for token in VOCABULARY['reporting_scope_labels']['values']):
            if not composite_allowed or not re.fullmatch(rule['pattern'],text):return None
            header=text
        else:header=header_evidence(text)
        declared={scope(token) for token in VOCABULARY['reporting_scope_labels']['values'] if token in header}
        if not declared:continue
        if claims is not None and not declared<=claims:return None
        claims=declared
    return (next(iter(claims)) if len(claims)==1 else None) if claims is not None else fallback



def _comparison_excludes_current(headers,table,report_end,issuer):
    if not report_end or table.get('_identity_issuer')!=issuer or not point_header_axes(table):return None
    claims=[];grammar=VOCABULARY['composite_scope_header']
    for raw in headers:
        text=entity_literal(semantic_text(raw,(issuer,)))
        if periods(text):return None
        if re.fullmatch(grammar['pattern'],text):
            claim=re.match(PERIOD_RULES['source_report_context']['relative'].removesuffix('$'),text)
            claims.append(claim['when'])
    return report_end if claims and all(v in VOCABULARY['relative_scoped_point']['comparison_terms'] for v in claims) else None


def source_facts(layouts, data):
    issuer = data.get("target", {}).get("issuer_name", "")
    facts = defaultdict(list); unresolved = []; segment_tables=[]
    incomplete_source_accounts=set()
    for layout in layouts:
        if not layout.get("financial"):
            continue
        extracted=0
        joined = " ".join(b.get("text", "") for b in layout["blocks"] if b["kind"] == "p")
        report_head=layout.get("headers","")+" "+joined[:2000]+" "+" ".join(c["text"] for b in layout["blocks"][:12] if b["kind"]=="t" for row in b["rows"][:5] for c in row)
        if issuer and compact(issuer) not in compact(report_head):
            unresolved.append(layout["file"] + ":issuer_unconfirmed"); continue
        publisher_texts=[layout.get('headers',''),*(b.get('text','') for b in layout['blocks'] if b['kind']=='p')]
        publisher_texts.extend(c['text'] for b in layout['blocks'] if b['kind']=='t' and b['family'] in ('balance','income','cash')
                               for row in b['rows'][:5] for c in row)
        report_owner,_=declared_entity(publisher_texts,issuer)
        # A report heading/header defines its period, not company history dates.
        heading = layout.get("headers", "") + " " + " ".join(b.get("text", "") for b in layout["blocks"][:12]
                  if b["kind"] == "p" and (re.match(r"^(?:截至|截止)?\d{4}年",compact(b.get("text","")))
                  or ("财务" in b.get("text","") and len(b.get("text",""))<80)))
        dp = source_report_dates(layout,report_owner)
        ends = set(p["end"] for p in dp)
        starts={p['start'] for p in dp if p.get('start')}
        report_period_ambiguous=len(ends)>1 or len(starts)>1
        default_period = next(iter(ends)) if len(ends) == 1 and not report_period_ambiguous else None
        default_start = next(iter(starts)) if len(starts)==1 and default_period else None
        semantic=lambda value:semantic_text(value,(issuer,report_owner))
        from .note_context import source_note_contexts
        note_contexts=source_note_contexts(layout,report_owner)
        front=[]
        for block in layout['blocks']:
            if block['kind']=='t':break
            front.append(block.get('text',''))
        default_unit = unit(semantic(' '.join(front)+' '+layout.get('headers','')))
        ds = scope(semantic(heading)) or ("consolidated" if "合并财务报表范围" in semantic(joined[:20000]) else None)
        layout['source_value_states']=[]
        for table in logical_tables(layout,numeric_columns,default_period,ds,default_unit,note_contexts=note_contexts):
            if table.get("external") or table["family"]=="proforma" or re.search(r"子公司|参股公司|担保人",semantic(table["title"])):continue
            if issuer and not literal_spans(table['title'],(issuer,)) and "发行人" not in semantic(table["title"]) and re.search(r"[\u4e00-\u9fff]{2,}(?:有限责任公司|有限公司|股份公司)",table["title"]):continue
            leading=semantic(" ".join(c["text"] for row in table["rows"][:5] for c in row if not identifier(c['text'])))
            table=dict(table)
            table['_source_note_account_context']=note_contexts.get(table['block'])
            local_owner,declared=declared_entity([table.get('context',''),
                *(c['text'] for row in table['rows'][:5] for c in row)])
            table['_identity_issuer']=local_owner if declared else report_owner
            report_title=statement_heading(table['rows'],issuer)
            if report_title:
                table["family"]=family(report_title);table["scope"]=scope(report_title) or table.get("scope")
            u,unit_reason=table_unit(table,default_unit)
            if unit_reason or table.get('_structure_unresolved'):
                unresolved.append(layout['file']+':'+(unit_reason or table['_structure_unresolved']));continue
            local_periods=[d for d in date_roles(table["context"]+" "+leading,'report_heading',(issuer,report_owner)) if d['role']=='coverage']
            local_ends={p["end"] for p in local_periods}
            table_period=None if report_period_ambiguous else default_period or (next(iter(local_ends)) if len(local_ends)==1 else None)
            local_starts={p['start'] for p in local_periods if p.get('end')==table_period and p.get('start')}
            table_start=(next(iter(local_starts)) if len(local_starts)==1 else default_start) if not report_period_ambiguous else None
            table['_source_report_period']={'end':table_period,'start':table_start}
            source_fields=fields(table, table_period, ds, u, True)
            if not table_start:
                def known_flow_start(field):
                    if field.get('identity',{}).get('measure')!='flow':return True
                    path=[point_header_evidence(h['text'],table) for h in field.get('header_path',())]
                    path=[re.sub(r'[-—](?:合并|母公司)$','',compact(h)) for h in path]
                    if any(periods(h) for h in path):return True
                    relative=[re.fullmatch(PERIOD_RULES['source_report_context']['relative'],compact(h)) for h in path]
                    relative=[m for m in relative if m]
                    return not relative or all(m['when']=='本年' for m in relative)
                for f in source_fields:
                    if not known_flow_start(f):
                        f['source_flow_start_unconfirmed']=True
                        f['identity']['start']=None
                        incomplete_source_accounts.add((f['identity'].get('account'),f.get('scope'),None))
            parsed={(f.get('_source_block',table['block']),f['row'],f['cell']) for f in source_fields}
            _,header_count=numeric_columns(table,table_period,ds,u)
            for row in table['rows']:
                if not row:continue
                label=next((c for c in row if c['col']==c.get('_row_label_col')),row[0])
                candidate=account(label['text'])
                literal=statement_item_account(table,{'account':table['family']+'/'+candidate,'label':label['text'],
                    'row_members':label.get('_row_members'),'row_entity_members':label.get('_row_entity_members')})
                if candidate not in PRIMARY_ACCOUNTS and literal!=candidate:continue
                for cell in row:
                    if cell is label:continue
                    if (cell.get('_source_block',table['block']),cell['row'],cell['cell']) in parsed or decimal(cell['text']) is None:continue
                    headers=[h['text'] for rr in table['rows'][:header_count] for h in rr
                             if h['col']<=cell['col']<h['col']+h['span']]
                    header=' '.join(header_evidence(h,table.get('_identity_issuer','')) for h in headers)
                    if re.search(VOCABULARY['structural_column']['pattern'],header):continue
                    head=[h for rr in table['rows'][:header_count] for h in rr]
                    rule=VOCABULARY['composite_scope_header']
                    axes={h['col'] for h in head if re.fullmatch(rule['label_axis'],compact(h['text']))} or point_header_axes(table)
                    allowed=(table['family'] in ROLE_EQUIVALENCE['statement_item_namespace']['families'] and
                        not re.search(ROLE_EQUIVALENCE['statement_item_namespace']['blocked_title'],semantic(table['title'])) and
                        len(axes)==1 and not any(re.search(STRUCTURE_RULES['entity_axis']['pattern'],h['text']) for h in head))
                    peer_scope=_peer_reporting_scope(headers,table.get('scope') or ds,allowed,(issuer,report_owner,table.get('_identity_issuer')))
                    excluded_end=_comparison_excludes_current(headers,table,table_period,issuer)
                    incomplete_source_accounts.add((candidate,peer_scope,excluded_end))
            segment_columns,_=numeric_columns(table,table_period,ds or "unresolved",u)
            if any(c.get("concept") for c in segment_columns.values()):
                segment_fields=fields(table,table_period,ds or "unresolved",u,True)
                segment_tables.append((layout,table,segment_fields,table_start))
                source_fields=[f for f in source_fields if not f["account"].startswith("segment/")]
            if table.get("_unresolved_sections"):
                unresolved.append(layout["file"]+":financial_statement_sections_unresolved")
                incomplete_source_accounts.update((f.get('identity',{}).get('account'),f.get('scope'),None) for f in source_fields)
            for gap in table.get("_unresolved_label_groups",[]):
                unresolved.append(f"{layout['file']}:financial_label_group_unresolved:{table['block']}:{gap['start_col']}-{gap['end_col']}")
            names={f["account"] for f in source_fields}
            ordinary_income_proposal=_ordinary_income_proposal(table,header_count)
            is_main=(table["family"]=="balance" and bool(names & {"资产总计","负债合计"})) or (table["family"]=="income" and "净利润" in names and bool(names & {"营业收入","营业总收入"})) or (table["family"]=="cash" and "经营活动产生的现金流量净额" in names)
            for f in source_fields:
                layout['source_value_states'].append({'state':f.get('value_state',value_state(f.get('text',''))),
                    'table_context':layout.get('sheet',str(table['block'])),
                    'identity':f.get('identity'),'source':layout['file'],
                    'location':source_location(layout,table,f)})
                if f.get('observation_basis'):
                    layout['source_value_states'][-1]['observation_status']='source_opening_period_unconfirmed' if f.get('_opening_unbound') else 'distinct_opening_observation'
                if f.get('_opening_unbound'):
                    # A strictly scoped comparison may exclude the proved
                    # current point without binding any earlier opening date.
                    headers=[h['text'] for h in f.get('header_path',())]
                    excluded_end=_comparison_excludes_current(headers,table,table_period,issuer)
                    incomplete_source_accounts.add((f.get('identity',{}).get('account'),f.get('scope'),excluded_end))
                if f["value"] is None or f["unit"] == "%" or not f.get("scope") or not f.get('period'):
                    continue
                priority = 100 if is_main else 80 if f["account"] in {"折旧","无形资产摊销","长期待摊费用摊销"} and re.search(r"现金流量.*补充|净利润调节",table["title"]+table["context"]) else 50
                key = (f["scope"], f["period"], f["account"])
                location=source_location(layout,table,f)
                is_flow=f['account'] in FLOW or table['family'] in {'income','cash'} or f.get('identity',{}).get('measure')=='flow'
                source_start=None if f.get('source_flow_start_unconfirmed') or f.get('observation_basis') else (f.get('start') or (f['period'][:4]+table_start[4:] if table_start and table_period and
                    f['period'][4:]==table_period[4:] else f['period'][:4]+'-01-01')) if is_flow else None
                extracted+=1
                facts[key].append({"value": f["value"], "priority": priority, "source": layout["file"],
                                   "family": table["family"], "value_state":f.get('value_state','known'),"identity":with_entity(f.get("identity",{}),table['_identity_issuer']),
                                   "reported_topline":ordinary_income_proposal and f["account"]==ROLE_EQUIVALENCE['ordinary_income_topline_total']['source'],
                                   "quantum":str(SCALES[f["unit"]]*Decimal(1).scaleb(-f["precision"])),
                                   "label_location": f"docx/t/{table['block']}/{f.get('label_row', f['row'])}/{f.get('label_cell', 0)}" if not layout.get("sheet") else f"xlsx/{quote(layout['sheet'],safe='')}/{get_column_letter(f.get('label_col',0)+1)}{f.get('label_row',f['row'])+1}",
                                   "label_region": f.get("label_region"), "header_evidence": f.get("header_evidence", []),
                                   "source_sha256": next((m.get("sha256") for m in data.get("materials", []) if m.get("path") == layout["file"]), None),
                                   "start":source_start,"order":f['row'],"table_context":layout.get('sheet',str(table['block'])),"location":location})
        unresolved.extend(layout['file']+':'+reason for reason in dict.fromkeys(layout.get('structure_unresolved',[])))
        if not extracted:unresolved.append(layout["file"]+":financial_facts_unavailable")
    # Attach unscoped business notes only when both reported revenue and cost
    # totals corroborate the same explicitly scoped main statement. Never use
    # an inherited parent heading, or a matching individual amount, as proof.
    for layout,table,fs,start in segment_tables:
        recovered=not fs;resolved_periods=set();added_records=[]
        if not fs:
            # A note's "本期" has no literal date. Corroborate its displayed
            # totals with an explicitly dated main statement in this same file.
            possible=sorted({pe for (sc,pe,a),rs in facts.items() if a in {"营业收入","营业总收入","营业成本"}
                             and any(r.get("family")=="income" and r["source"]==layout["file"] for r in rs)})
            fs=[f for pe in possible for f in fields(table,pe,"unresolved",table.get("unit"),True)]
        periods_in_table=sorted({f["period"] for f in fs})
        for pe in periods_in_table:
            totals={f["account"].rsplit("/",1)[-1]:f for f in fs if f["period"]==pe
                    and f["account"].split("/")[1] in {"合计","总计"} and f["value"] is not None}
            if set(totals)!={"营业收入","营业成本"}:continue
            corroborated=[]
            for sc in ("consolidated","parent"):
                income=[r for a in ("营业收入","营业总收入") for r in facts.get((sc,pe,a),[]) if r.get("family")=="income"]
                costs=[r for r in facts.get((sc,pe,"营业成本"),[]) if r.get("family")=="income"]
                step=SCALES[totals["营业收入"]["unit"]]*Decimal(1).scaleb(-totals["营业收入"]["precision"])
                agrees=lambda rs,f: any((Decimal(r["value"])/step).quantize(Decimal(1),rounding=ROUND_HALF_UP)==(Decimal(f["value"])/step).quantize(Decimal(1),rounding=ROUND_HALF_UP) for r in rs if r["source"]==layout["file"])
                if agrees(income,totals["营业收入"]) and agrees(costs,totals["营业成本"]):corroborated.append(sc)
            if len(corroborated)!=1:
                unresolved.append(layout["file"]+":segment_scope_unresolved");continue
            sc=corroborated[0]
            main_starts={r.get("start") for r in facts.get((sc,pe,"营业收入"),[])+facts.get((sc,pe,"营业总收入"),[]) if r["source"]==layout["file"] and r.get("start")}
            if len(main_starts)!=1:
                unresolved.append(layout["file"]+":segment_start_unresolved");continue
            resolved_periods.add(pe)
            if table.get("scope_evidence")=="explicit" and table.get("scope") not in {None,sc}:
                unresolved.append(layout["file"]+":segment_scope_conflict");continue
            for f in fs:
                if f["period"]!=pe or f["value"] is None or not f["account"].startswith("segment/"):continue
                added_records.append((sc,pe,f["account"]))
                facts[(sc,pe,f["account"])].append({"value":f["value"],"priority":50,"source":layout["file"],
                    "family":"segment","start":start or next(iter(main_starts)),
                    "location":f"docx/t/{table['block']}/{f['row']}/{f['cell']}","scope_evidence":"main_statement_totals"})
        if recovered and len(resolved_periods)>1:
            prefix=f"docx/t/{table['block']}/"
            for key in set(added_records):
                facts[key]=[r for r in facts[key] if not (r["source"]==layout["file"] and r["location"].startswith(prefix))]
                if not facts[key]:facts.pop(key)
            unresolved.append(layout["file"]+":segment_period_ambiguous")
    for records in facts.values():
        for record in records:
            if record.get("identity",{}).get("measure")=="flow":record["identity"]["start"]=record.get("start")
            if any(a==record.get('identity',{}).get('account') and s in (None,record.get('identity',{}).get('scope')) and
                   (excluded is None or excluded!=record.get('identity',{}).get('end')) for a,s,excluded in incomplete_source_accounts):
                record['identity_incomplete_peer']=True
    by_identity=defaultdict(list)
    for records in facts.values():
        for record in records:
            if record.get('identity'):by_identity[identity_key(record['identity'])].append(record)
    conflicts=set()
    for key,records in by_identity.items():
        quantum=max(Decimal(r.get('quantum','.01')) for r in records)
        if len({(Decimal(r['value'])/quantum).quantize(Decimal(1),rounding=ROUND_HALF_UP) for r in records})>1:
            conflicts.add(key)
            for record in records:record['value_state']='conflict'
    for layout in layouts:
        by_location={r['location']:r for records in facts.values() for r in records if r['source']==layout['file']}
        for state in layout.get('source_value_states',[]):
            record=by_location.get(state['location'])
            if record:state['identity']=record['identity']
            if identity_key(state.get('identity',{})) in conflicts:state['raw_state']=state['state'];state['state']='conflict'
    return facts, unresolved


def unique_fact(facts, key):
    # This legacy tuple names an unqualified closing/flow, never an opening.
    # Typed identity lookup below handles explicitly qualified observations.
    opening=PERIOD_RULES['calendar_opening_point']['observation_basis']
    records = [r for r in facts.get(tuple(key[:3]), []) if opening not in r.get('identity',{}).get('limits',())]
    expected_start=key[3] if len(key)>3 else key[1][:4]+"-01-01" if key[2] in FLOW and key[1] else None
    if expected_start:
        records=[r for r in records if r.get("start") in {None,expected_start}]
    if not records:
        return None
    identities={identity_key(r["identity"]) for r in records if r.get("identity")}
    if len(identities)>1:
        return None  # Priorities cannot collapse distinct identities.
    quantum=max(Decimal(r.get("quantum",".01")) for r in records)
    if len({(Decimal(r["value"])/quantum).quantize(Decimal(1),rounding=ROUND_HALF_UP) for r in records}) != 1:
        return None
    records=[r for r in records if r["priority"]==max(x["priority"] for x in records)]
    return records[0]


def formula_fact(facts, key, formulas, seen=None):
    if isinstance(key,dict):
        from .derived import calculate,comparable
        from .fact_identity import complete
        from .semantic_rules import DERIVED_RULES
        requested=key.get('inputs',[]);kind=key.get('kind');inputs=[]
        for item in requested:
            if not complete(item.get('identity',{})):return None
            matches=[r for rows in facts.values() for r in rows if r.get('identity') and
                     identity_key(r['identity'])==identity_key(item['identity'])]
            if not matches or len({Decimal(r['value']) for r in matches})!=1:return None
            inputs.append(matches[0])
        if not comparable(inputs,kind):return None
        if kind in ('delta','rate') and Decimal(inputs[1]['value'])<=0:return None
        if kind=='sum':
            names=[r['identity']['account'] for r in inputs]
            if len(set(names))!=len(names) or not any(set(names)<=set(g) for g in DERIVED_RULES['sum']['disjoint_sets']):return None
        value=calculate(kind,[Decimal(r['value']) for r in inputs])
        return {'value':str(value),'source':'explicit_derived_formula','inputs':inputs} if value is not None else None
    found=unique_fact(facts,key)
    if found:return found
    if facts.get(tuple(key[:3])):return None  # Conflicting literals must never be bypassed by a formula.
    s,p,a=key[:3];seen=set(seen or ())
    if a in seen:return None
    seen.add(a)
    if a.startswith("segment/") and a.rsplit("/",1)[-1] in {"营业毛利润","营业毛利率"}:
        prefix=a.rsplit("/",1)[0]
        revenue=unique_fact(facts,(s,p,prefix+"/营业收入",key[3] if len(key)>3 else p[:4]+"-01-01"))
        cost=unique_fact(facts,(s,p,prefix+"/营业成本",key[3] if len(key)>3 else p[:4]+"-01-01"))
        if not revenue or not cost:return None
        income=Decimal(revenue["value"]);value=income-Decimal(cost["value"])
        if a.endswith("营业毛利率"):
            if not income:return None
            value=value/income*100
        return {"value":str(value),"source":"project_formula","priority":50,
                "location":revenue["location"]+";"+cost["location"],"start":revenue.get("start")}
    expression=None
    for text in formulas:
        normalized=compact(text).replace("＝","=")
        if "=" not in normalized:continue
        lhs,rhs=normalized.split("=",1)
        lhs=lhs.split(",")[0].split("，")[0]
        if account(lhs)==a:
            expression=(text,rhs.rstrip("。；;"));break
    if expression is None and a in DEFAULT_FORMULAS:expression=(a+"="+DEFAULT_FORMULAS[a],DEFAULT_FORMULAS[a])
    if expression is None:return None
    text,rhs=expression
    rhs=rhs.replace("×","*").replace("÷","/").replace("－","-").replace("−","-")
    explicit_percent=bool(re.search(r"\*100%?",rhs))
    rhs=rhs.replace("%","")
    names={};pieces=[];inputs=[]
    for token in re.split(r"([+*/()\-])",rhs):
        if not token:continue
        if token in "+-*/()":pieces.append(token);continue
        if decimal(token) is not None:pieces.append(token);continue
        name=account(token)
        if name=="息税折旧摊销前利润":name="EBITDA"
        # Display aliases for standard total lines, never total-revenue aliases.
        name={"流动资产":"流动资产合计","流动负债":"流动负债合计"}.get(name,name)
        dependency_key=(s,p,name,key[3]) if len(key)>3 and name in FLOW else (s,p,name)
        f=formula_fact(facts,dependency_key,formulas,seen)
        if f is None:return None
        inputs.append(f)
        identifier=f"v{len(names)}";names[identifier]=Decimal(f["value"]);pieces.append(identifier)
    try:
        import ast
        tree=ast.parse("".join(pieces),mode="eval")
        def calc(n):
            if isinstance(n,ast.Expression):return calc(n.body)
            if isinstance(n,ast.Name):return names[n.id]
            if isinstance(n,ast.Constant) and isinstance(n.value,(int,float)):return Decimal(str(n.value))
            if isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.UAdd,ast.USub)):
                return calc(n.operand) if isinstance(n.op,ast.UAdd) else -calc(n.operand)
            if isinstance(n,ast.BinOp):
                left,right=calc(n.left),calc(n.right)
                if isinstance(n.op,ast.Add):return left+right
                if isinstance(n.op,ast.Sub):return left-right
                if isinstance(n.op,ast.Mult):return left*right
                if isinstance(n.op,ast.Div):return left/right
            raise ValueError("unsupported_project_formula")
        value=calc(tree)
        if (a in RATIOS or len(key)>4 and key[4]=="%") and a not in {"流动比率","速动比率","EBITDA利息保障倍数"} and not explicit_percent:value*=100
        return {"value":str(value),"priority":100,"source":"project_formula","location":text,'inputs':inputs}
    except (ValueError,KeyError,SyntaxError,ZeroDivisionError,InvalidOperation):
        return None
