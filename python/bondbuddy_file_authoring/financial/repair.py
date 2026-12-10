"""Financial checker repair; moved without behavior changes."""
from __future__ import annotations
from .auditing import *
from .period_binding import bound_period_edits,date_roles,caption_pending,known_entities

def replace_text(node, old, new, patcher, author):
    if old==new:return
    if paragraph_text(node)!=old:raise ValueError("financial_target_changed")
    # Patch a detached copy so an unsupported run cannot damage other fixes.
    original=copy.deepcopy(node)
    wrappers=[n for n in original.iter() if n.tag in {q("ins"),q("del"),q("moveFrom"),q("moveTo")}]
    if wrappers:
        if any(n.get(q("author"))!=author for n in wrappers):
            raise ValueError("financial_revision_author_ambiguous")
        from ..check import resolve_revisions
        resolve_revisions(original,False,author)
    patcher.patch(original,paragraph_text(original),new)
    node.getparent().replace(node,original)


def try_replace(node, old, new, patcher, author):
    try:
        replace_text(node,old,new,patcher,author)
        return True
    except (ValueError,IndexError,TypeError):
        return False


def add_sourced_period_band(table,layout,spec,ps,period,patcher,author):
    """Keep the old period intact when only part of a new period is sourced.

    Insert a separate, tracked period band; unsupported new cells stay empty.
    Rejecting revisions restores the original cells, grid and widths. Refuse
    nested/vertically merged tables, conflicting revisions and excessive width.
    """
    from lxml import etree as E
    from ..check import resolve_revisions,signature
    grid=table.find(q("tblGrid"))
    if grid is None or grid.find(q("tblGridChange")) is not None:return False
    if any(n.tag in {q("cellIns"),q("cellDel"),q("cellMerge"),q("tcPrChange")} for n in table.iter()):return False
    if any(n is not table for n in table.iter(q("tbl"))):return False
    cols,head_count=numeric_columns(layout,default_scope=spec["scope"],default_unit=spec["unit"])
    if not cols or period in {c["period"] for c in cols.values()}:return False
    latest=max(c["period"] for c in cols.values());band=sorted(c for c in cols if cols[c]["period"]==latest)
    if band!=list(range(band[0],band[-1]+1)):return False
    template_band=list(band)
    sourced_band=[c for c in band if cols[c].get("unit")!="%" or any(p["period"]==period and p["unit"]=="%" and p["expected"] is not None and p.get("source") for p in ps)]
    if len(sourced_band)==1:band=sourced_band
    grid_cols=grid.findall(q("gridCol"));widths=[int(c.get(q("w"),"0")) for c in grid_cols]
    if not widths or any(w<=0 for w in widths):return False
    candidates=[c for c in sorted(cols) if cols[c]["period"]<period]
    at=candidates[0] if candidates else len(widths)
    if at==0 or any(c["col"]<at<c["col"]+c["span"] for row in layout["rows"] for c in row):return False
    for row in layout["rows"]:
        if sum(c["span"] for c in row)!=len(widths) or any(c["vmerge"] and template_band[0]<=c["col"]<=template_band[-1] for c in row):return False
        proto=[c for c in row if any(c["col"]<=col<c["col"]+c["span"] for col in band)]
        if sum(sum(c["col"]<=col<c["col"]+c["span"] for col in band) for c in proto)!=len(band):return False
    if not any(p["expected"] is not None and p.get("source") for p in ps if p["period"]==period):return False
    weights=widths[:at]+[widths[c] for c in band]+widths[at:]
    scale=Decimal(sum(widths))/Decimal(sum(weights));new_widths=[int(Decimal(w)*scale) for w in weights]
    new_widths[-1]+=sum(widths)-sum(new_widths)
    logical_cols={**cols,**{c+len(band):v for c,v in cols.items() if c>=at}}
    for offset,c in enumerate(band):logical_cols[at+offset]=cols[c]
    minimum=[1400]+[600 if logical_cols.get(c,{}).get("unit")=="%" else 1100 for c in range(1,len(weights))]
    remaining=sum(widths)-sum(minimum)
    if remaining<0:return False
    surplus=[max(0,w-m) for w,m in zip(new_widths,minimum)];total_surplus=sum(surplus)
    if not total_surplus:surplus=weights;total_surplus=sum(surplus)
    new_widths=[m+int(Decimal(remaining)*w/total_surplus) for m,w in zip(minimum,surplus)]
    new_widths[-1]+=sum(widths)-sum(new_widths)
    candidate=copy.deepcopy(table);new_grid=candidate.find(q("tblGrid"));snapshot=copy.deepcopy(new_grid)
    for child in list(new_grid):new_grid.remove(child)
    for w in new_widths:E.SubElement(new_grid,q("gridCol"),{q("w"):str(w)})
    E.SubElement(new_grid,q("tblGridChange"),{q("id"):str(patcher.next_id)}).append(snapshot);patcher.next_id+=1
    fields_by_cell={(f["row"],f["cell"]):f for f in fields(layout,default_scope=spec["scope"],default_unit=spec["unit"])}
    for row_info,row in zip(layout["rows"],candidate.findall(q("tr"))):
        original_cells=list(row.findall(q("tc")));new_cells=[]
        for c in row_info:
            span=sum(c["col"]<=col<c["col"]+c["span"] for col in band)
            if not span:continue
            original=original_cells[c["cell"]];cell=copy.deepcopy(original);props=cell.find(q("tcPr"))
            if props is None:props=E.Element(q("tcPr"));cell.insert(0,props)
            span_node=props.find(q("gridSpan"))
            if span==1 and span_node is not None:props.remove(span_node)
            elif span>1:
                if span_node is None:span_node=E.SubElement(props,q("gridSpan"))
                span_node.set(q("val"),str(span))
            E.SubElement(props,q("cellIns"),{q("author"):author,q("id"):str(patcher.next_id),q("date"):patcher.date});patcher.next_id+=1
            originals=original.findall(q("p"));texts=[paragraph_text(p) for p in originals]
            period_header=account(row_info[0]["text"]) in {"项目","指标","主要财务指标"} and any(periods(x["text"]) for x in row_info[1:])
            if c["row"]>=head_count and not period_header:
                f=fields_by_cell.get((c["row"],c["cell"]))
                matches=[p for p in ps if p["period"]==period and p["expected"] is not None and p.get("source")
                         and f and p["account"]==f["account"] and p["scope"]==f["scope"] and p["unit"]==f["unit"]
                         and (p.get("old") or {}).get("row")==f["row"]]
                texts=[display(matches[0]["expected"],matches[0]["unit"],matches[0]["precision"]) if len(matches)==1 else ""]
            else:
                new_texts=[]
                for text in texts:
                    for dt in reversed(periods(text)):
                        text=text[:dt["span"][0]]+period_text(period,bool(dt["start"] or "年度" in dt["raw"]),spec.get("starts",{}).get(period))+text[dt["span"][1]:]
                    new_texts.append(text)
                texts=new_texts
            for child in list(cell):
                if child.tag!=q("tcPr"):cell.remove(child)
            for index,text in enumerate(texts):
                paragraph=E.SubElement(cell,q("p"));source_p=originals[min(index,len(originals)-1)] if originals else None
                pp=source_p.find(q("pPr")) if source_p is not None else None
                if pp is not None:paragraph.append(copy.deepcopy(pp))
                reference=source_p.find(".//"+q("rPr")) if source_p is not None else None
                if reference is not None:
                    run=E.SubElement(paragraph,q("r"));run.append(copy.deepcopy(reference));E.SubElement(run,q("t")).text=""
                patcher.replace(paragraph,0,0,text)
            new_cells.append(cell)
        insert_index=next((row.index(original_cells[c["cell"]]) for c in row_info if c["col"]>=at),len(row))
        for offset,cell in enumerate(new_cells):row.insert(insert_index+offset,cell)
        logical=0
        for cell in row.findall(q("tc")):
            props=cell.find(q("tcPr"))
            if props is None:props=E.Element(q("tcPr"));cell.insert(0,props)
            span=props.find(q("gridSpan"));span=int(span.get(q("val"))) if span is not None else 1
            old_props=copy.deepcopy(props);tw=props.find(q("tcW"))
            if tw is None:tw=E.SubElement(props,q("tcW"))
            tw.set(q("type"),"dxa");tw.set(q("w"),str(sum(new_widths[logical:logical+span])))
            if props.find(q("cellIns")) is None:
                E.SubElement(props,q("tcPrChange"),{q("author"):author,q("id"):str(patcher.next_id),q("date"):patcher.date}).append(old_props);patcher.next_id+=1
            logical+=span
    try:
        before=signature(resolve_revisions(copy.deepcopy(table),False,author));after=signature(resolve_revisions(copy.deepcopy(candidate),False,author))
        if before!=after:return False
    except ValueError:return False
    table.getparent().replace(table,candidate)
    return True


def roll_complete_caption(body,table,spec,positions,mapping,patcher,author):
    if not positions or any(p.get('expected') is None or not p.get('source') for p in positions):return False
    for index in range(table['block']-1,max(-1,table['block']-8),-1):
        node=body[index]
        if node.tag!=q('p') or paragraph_text(node)!=table['title']:continue
        old=paragraph_text(node);text=old
        for date in reversed(date_roles(text,'caption',known_entities(positions))):
            if date['role']!='coverage' or date['end'] not in mapping:continue
            target=mapping[date['end']]
            if target==date['end']:continue
            lo,hi=date['span']
            text=text[:lo]+period_text(target,bool(date.get('start') or '年度' in date['raw']),spec.get('starts',{}).get(target))+text[hi:]
        return old!=text and try_replace(node,old,text,patcher,author)
    return False


def roll_table_periods(root, plan, patcher, author, blocks=None, selection=None):
    body=root.find(q("body"));blocks=blocks if blocks is not None else layout_document(body);matched,cache=selection or select_tables(plan,blocks)
    corrections=[]
    scope_conflicts=source_scope_conflicts(plan,matched,cache)
    for spec in plan.get("tables",[]):
        if spec.get('period_binding_status')=='unresolved':continue
        t=matched.get(spec["id"])
        if t is None or spec["id"] in scope_conflicts:continue
        fs=cache[spec["id"]];old=sorted({f["period"] for f in fs},reverse=True)
        ps=[p for p in plan["positions"] if p["kind"]=="cell" and p["table"]==spec["id"]]
        if caption_pending(spec,ps):continue  # Also protect restored v2 plans without annotations.
        if old==spec['periods']:
            mapping=dict(zip(spec.get('baseline_periods',old),spec['periods']))
            if roll_complete_caption(body,t,spec,ps,mapping,patcher,author):corrections.append(f"caption:{spec['id']}")
            continue
        if len(old)!=len(spec['periods']):continue
        if any(p["expected"] is None and p["action"] not in {"retain","retain_absence"} for p in ps):
            table=body[t["block"]];latest=max(old)
            for pe in spec["periods"]:
                if pe in old:continue
                current={**t,"rows":t["rows"] if table is body[t["block"]] and pe==next((period for period in spec["periods"] if period not in old),None) else table_layout(table)}
                if add_sourced_period_band(table,current,spec,ps,pe,patcher,author):
                    corrections.append(f"period-band:{spec['id']}:{pe}");table=body[t["block"]]
                    for idx in range(t["block"]-1,max(-1,t["block"]-8),-1):
                        node=body[idx]
                        if node.tag==q("p") and paragraph_text(node)==t["title"]:
                            raw=paragraph_text(node);new=re.sub(r"(?:最近|近)[一二三四两0-9]+年及一期","相关报告期",raw)
                            # A partial band does not authorize rolling a
                            # caption that covers retained old-period values.
                            if new!=raw:try_replace(node,raw,new,patcher,author)
                            break
            continue
        mapping=dict(zip(old,spec["periods"]))
        table=body[t["block"]]
        _,header_count=numeric_columns(t,default_scope=spec["scope"],default_unit=spec["unit"])
        for ri,row in enumerate(table.findall(q("tr"))):
            labels=[paragraph_text(c.find(q("p"))) for c in row.findall(q("tc")) if c.find(q("p")) is not None]
            if ri>=header_count and not (labels and account(labels[0]) in {"项目","主要财务指标","指标"}):continue
            for cell in row.findall(q("tc")):
                for para in cell.findall(q("p")):
                    raw=paragraph_text(para)
                    dates=[d for d in date_roles(raw,'column_header') if d['role']=='coverage']
                    if len(dates)!=1 or dates[0]["end"] not in mapping:continue
                    d=dates[0];new=mapping[d["end"]]
                    if d["end"]==new:continue
                    flow=bool(d["start"] or "年度" in raw or "年1" in raw)
                    replacement=raw[:d["span"][0]]+period_text(new,flow,spec.get("starts",{}).get(new))+raw[d["span"][1]:]
                    if not try_replace(para,raw,replacement,patcher,author):continue
                    corrections.append(f"period:{spec['id']}:{d['end']}:{new}")
        if roll_complete_caption(body,t,spec,ps,mapping,patcher,author):corrections.append(f"caption:{spec['id']}")
    return corrections


def repair_prose_clauses(root,plan,report,patcher,author):
    """Repair an independently sourced sentence, not every fact in its paragraph."""
    body=root.find(q("body"));groups=defaultdict(list);corrected=[]
    for p in report["positions"]:
        if p["kind"]=="prose" and p.get("target") and p["target"].get("span"):
            groups[p["target"]["block"]].append(p)
    unknown=defaultdict(list)
    for p in plan["positions"]:
        if p.get("block") is not None and p.get("clause_span") and p.get("expected") is None:
            unknown[p["block"]].append(p)
    for bi,ps in groups.items():
        target=body[bi];raw=paragraph_text(target);clauses=defaultdict(list);ops=[];ids=[]
        for p in ps:clauses[clause_span(raw,p["target"]["span"][0])].append(p)
        for (lo,hi),group in clauses.items():
            if all(p["verdict"]=="correct" for p in group):continue
            original_spans={tuple(p.get("clause_span",())) for p in group}
            blocked=[u for x in group for u in unknown[x["block"]] if tuple(u["clause_span"]) in original_spans]
            if blocked:
                # Unknown neighbours do not veto a sourced value if the
                # already explicit cutoff stays unchanged for every value.
                from .derived import direction_edits
                if all(p.get('old_period')==p.get('period') for p in group) and all(
                        p.get('period') in {d['end'] for d in periods(raw[lo:hi])} for p in group):
                    safe=[];safe_ids=[]
                    for entry in group:
                        if entry['verdict']=='correct':continue
                        a,z=entry['target']['span'];edits,why=direction_edits(raw,entry,(a,z))
                        if why:continue
                        safe.append((a-lo,z-lo,display(entry['expected'],entry['unit'],entry['precision'])+(entry['unit'] if entry.get('unit_suffix',True) else '')))
                        safe.extend((a-lo,z-lo,value) for a,z,value in edits);safe_ids.append(entry['id'])
                    if safe:
                        clause=raw[lo:hi]
                        for a,z,value in sorted(set(safe),reverse=True):clause=clause[:a]+value+clause[z:]
                        ops.append((lo,hi,clause));ids.extend(safe_ids)
                        continue
                series_groups=defaultdict(list)
                for entry in group:series_groups[tuple(entry.get("group") or ())].append(entry)
                changes=[];local_ids=[]
                # Keep an unknown series' original periods explicit when its
                # neighbour acquires a new period; relative report wording alone
                # would otherwise make its old values look like current values.
                unknown_groups=defaultdict(list)
                for entry in blocked:unknown_groups[tuple(entry.get("group") or ())].append(entry)
                for entries in unknown_groups.values():
                    if not entries or not all(e.get("implicit_periods") and e.get("source_periods") for e in entries):continue
                    first=min(entries,key=lambda e:e["span"][0]);dates=first["source_periods"]
                    known=next((e for e in group if e["block"]==first["block"]),None)
                    if not known:continue
                    original_amounts=prose_amounts(first["text"]);index=next((i for i,m in enumerate(original_amounts) if m["span"][0]==first["span"][0]),None)
                    observed_amounts=prose_amounts(raw)
                    if index is None or index>=len(observed_amounts):continue
                    original=original_amounts[index];actual=observed_amounts[index]
                    if actual["value"]!=original["value"] or actual["unit"]!=original["unit"]:continue
                    old_ends=set(dates)
                    if any(dt["end"] in set(first.get("target_periods") or ())-old_ends for dt in periods(raw[lo:hi])):continue
                    offset=actual["span"][0]
                    label=reference_account(first["account"])
                    aliases=[a for a in {*ALIASES,label} if account(a)==label]
                    labels=list(re.finditer("|".join(re.escape(a) for a in sorted(aliases,key=len,reverse=True)),raw[lo:offset]))
                    if not labels:continue
                    at=lo+labels[-1].end();flow=label in FLOW or label.endswith(("收入","成本"))
                    text="（"+"、".join(period_text(pe,flow,first.get("source_starts",{}).get(pe)) for pe in dates)+"）"
                    changes.append((at-lo,at-lo,text))
                # A known series can have its own explicit dates while an unknown
                # series in the same sentence keeps the original report dates.
                for entries in series_groups.values():
                    if len(entries)<2 or not all(e.get("implicit_periods") and e.get("expected") is not None and e["target"].get("span") for e in entries):continue
                    if any(tuple(u.get("group") or ())==tuple(entries[0].get("group") or ()) for u in blocked):continue
                    first=min(entries,key=lambda e:e["target"]["span"][0]);offset=first["target"]["span"][0]
                    aliases=[a for a in {*ALIASES,reference_account(first["account"])} if account(a)==reference_account(first["account"])]
                    labels=list(re.finditer("|".join(re.escape(a) for a in sorted(aliases,key=len,reverse=True)),raw[lo:offset]))
                    if not labels:continue
                    at=lo+labels[-1].end();dates=first.get("target_periods") or []
                    if not dates:continue
                    text="（"+"、".join(period_text(pe,all(e.get("start") for e in entries),next((e.get("start") for e in entries if e["period"]==pe),None)) for pe in dates)+"）"
                    changes.append((at-lo,at-lo,text))
                    for entry in entries:
                        start,end=entry["target"]["span"]
                        changes.append((start-lo,end-lo,display(entry["expected"],entry["unit"],entry["precision"])+(entry["unit"] if entry.get("unit_suffix",True) else "")))
                    local_ids.extend(e["id"] for e in entries if e["verdict"]!="correct")
                if changes:
                    clause=raw[lo:hi]
                    for start,end,text in sorted(set(changes),reverse=True):clause=clause[:start]+text+clause[end:]
                    ops.append((lo,hi,clause));ids.extend(local_ids)
                continue
            if any(p["expected"] is None or p["target"].get("whole_prose") for p in group):continue
            period_map=defaultdict(set)
            changes=[]
            for p in group:
                if p.get("old_period"):period_map[p["old_period"]].add(p["period"])
                start,end=p["target"]["span"]
                changes.append((start-lo,end-lo,display(p["expected"],p["unit"],p["precision"])+(p["unit"] if p.get("unit_suffix",True) else "")))
            if any(len(v)>1 for v in period_map.values()):continue
            clause=raw[lo:hi];prefix=None
            implicit=[p for p in group if p.get("implicit_periods")]
            if implicit:
                sequences={tuple(p.get("target_periods") or ()) for p in implicit}
                if len(sequences)!=1:continue
                dates=next(iter(sequences));flow=all(p["start"] is not None for p in implicit)
                match=REPORT_RELATIVE.search(clause) or re.search(r"\d{4}[-—–]\d{4}年度(?:及|和|、)\d{4}年\d{1,2}[-—–]\d{1,2}月",clause)
                if match:
                    prefix=(match.start(),match.end(),"、".join(period_text(pe,flow,next((p.get("start") for p in implicit if p["period"]==pe),None)) for pe in dates))
                    changes.append(prefix)
            local_positions=[{**p,'target':{**p['target'],'span':[x-lo for x in p['target']['span']]}} for p in group]
            from .derived import direction_edits
            for entry in local_positions:
                edits,direction_reason=direction_edits(clause,entry,entry['target']['span'])
                if direction_reason:break
                changes.extend(edits)
            else:direction_reason=None
            if direction_reason:continue
            period_edits,reason=bound_period_edits(clause,local_positions,allow_implicit=bool(prefix),skip=prefix)
            if reason:continue
            changes.extend(period_edits)
            changes=sorted(changes,reverse=True)
            if any(changes[i][0]<changes[i+1][1] for i in range(len(changes)-1)):continue
            for start,end,value in changes:clause=clause[:start]+value+clause[end:]
            ops.append((lo,hi,clause));ids.extend(p["id"] for p in group if p["verdict"]!="correct")
        for lo,hi,value in sorted(ops,reverse=True):raw=raw[:lo]+value+raw[hi:]
        if ops and try_replace(target,paragraph_text(target),raw,patcher,author):corrected.extend(ids)
    return corrected


def _repair_candidate(root, plan, author, original=None):
    def audited(blocks, selection=None):
        from .prose_locator import original_paragraphs
        return audit(plan,blocks,selection,original_paragraphs(root,original,author))
    patcher=Patcher(root,True,author)
    body=root.find(q("body"));blocks=layout_document(body);selection=select_tables(plan,blocks)
    row_cache={body[b["block"]]:b["rows"] for b in blocks if b["kind"]=="t"}
    corrected=roll_table_periods(root,plan,patcher,author,blocks,selection)
    if corrected:
        changed={int(item.split(":")[1]) for item in corrected}
        for identity in changed:
            table=selection[0].get(identity)
            if table:row_cache.pop(body[table["block"]],None)
        blocks=layout_document(body,table_rows=row_cache);selection=None
        row_cache={body[b["block"]]:b["rows"] for b in blocks if b["kind"]=="t"}
    result=audited(blocks,selection)
    from .prose_locator import minimal_clause
    restored=[]
    for entry in result['positions']:
        target=entry.get('target') or {}
        if entry['kind']!='prose' or entry.get('location_status')!='deleted' or not target.get('deleted'):continue
        clause=minimal_clause(entry)
        if clause is None:continue
        node=body[target['block']];raw=paragraph_text(node)
        if try_replace(node,raw,raw.rstrip()+('。' if raw and raw[-1] not in '。；;' else '')+clause,patcher,author):restored.append(entry['id'])
    if restored:
        corrected.extend(restored);blocks=layout_document(body,table_rows=row_cache);result=audited(blocks)
    local=repair_prose_clauses(root,plan,result,patcher,author)
    if local:
        corrected.extend(local)
        updated=[{**b,"text":paragraph_text(body[b["block"]])} if b["kind"]=="p" else b for b in blocks]
        refreshed={p["id"]:p for p in audited(updated)["positions"] if p['kind']=='prose'}
        result["positions"]=[refreshed.get(p["id"],p) for p in result["positions"]]
    inserts=defaultdict(list);paragraphs=defaultdict(list)
    for p in result["positions"]:
        if p["kind"]=="prose" and not (p.get('target') or {}).get('deleted'):paragraphs[p["block"]].append(p)
    for group in paragraphs.values():
        targets={p["target"]["block"] for p in group if p["target"]}
        if len(targets)!=1 or any(p["expected"] is None for p in group):continue
        target=body[next(iter(targets))]
        if any(p["verdict"] in {"uncovered","unresolved"} for p in group):
            # Restore only a lost, fully sourced financial clause at its unique
            # original paragraph anchor. Other model prose remains untouched.
            missing=[p for p in group if p["verdict"]=="uncovered"]
            found=[p for p in group if p["verdict"]!="uncovered"]
            if not missing or any(p["action"]!="update" or not p["source"] for p in group):continue
            raw=paragraph_text(target)
            if len(missing)==1 and missing[0]["account"].endswith("/占资产总计比例") and len(found)==1 and found[0]["verdict"]=="correct":
                first,last=found[0],missing[0]
                prefix=last["text"][first["span"][1]:last["span"][0]]
                if not re.fullmatch(r"[，,、\s]*占[^。；;\d]{1,30}",prefix):continue
                value=display(last["expected"],last["unit"],last["precision"])+last["unit"]
                offset=first["target"]["span"][1]
                if not try_replace(target,raw,raw[:offset]+prefix+value+raw[offset:],patcher,author):continue
                corrected.append(last["id"]);continue
            if found:continue
            clause=group[0]["text"][:max(p["span"][1] for p in group)]
            if len(clause)>500 or not periods(clause):continue
            changes=[(*p["span"],display(p["expected"],p["unit"],p["precision"])+(p["unit"] if p.get("unit_suffix",True) else "")) for p in group]
            period_edits,reason=bound_period_edits(clause,[{**p,'target':{'span':p['span']}} for p in group])
            if reason:continue
            changes.extend(period_edits)
            for lo,hi,value in sorted(changes,reverse=True):clause=clause[:lo]+value+clause[hi:]
            clause=re.sub(r"^\s*\d+[、.]","",clause).rstrip("，,")+"。"
            if not try_replace(target,raw,raw+clause,patcher,author):continue
            corrected.extend(p["id"] for p in missing);continue
        if all(p["verdict"]=="correct" for p in group):continue
        source=paragraph_text(target);operations=[]
        if any(p["target"].get("whole_prose") for p in group):continue
        period_map=defaultdict(set)
        for p in group:
            literal=display(p["expected"],p["unit"],p["precision"])+(p["unit"] if p.get("unit_suffix",True) else "")
            operations.append((*p["target"]["span"],literal))
            from .derived import direction_edits
            edits,direction_reason=direction_edits(source,p,p['target']['span'])
            if direction_reason:break
            operations.extend(edits)
            if p["old_period"]:period_map[p["old_period"]].add(p["period"])
        else:direction_reason=None
        if direction_reason:continue
        if any(len(v)>1 for v in period_map.values()):continue
        period_edits,reason=bound_period_edits(source,group)
        if reason:continue
        operations.extend(period_edits)
        for start,end,value in sorted(operations,reverse=True):source=source[:start]+value+source[end:]
        if not try_replace(target,paragraph_text(target),source,patcher,author):continue
        corrected.extend(p["id"] for p in group if p["verdict"]!="correct")
    for p in result["positions"]:
        target=p["target"]
        if p["kind"]!="cell" or p["verdict"] not in {"missing","wrong"} or not target:continue
        if target.get("insert"):inserts[(target["block"],p["account"])].append(p);continue
        table=body[target["block"]];row_cache.pop(table,None);cell=table.findall(q("tr"))[target["row"]].findall(q("tc"))[target["cell"]]
        ps=cell.findall(q("p"))
        if len(ps)!=1:continue
        new=p['expected_literal'] if p.get('required_state') else display(p["expected"],p["unit"],p["precision"]) if p["expected"] is not None else (p.get("old") or {}).get("text","")
        if try_replace(ps[0],target["text"],new,patcher,author):corrected.append(p["id"])
    from lxml import etree as E
    for (bi,a),items in inserts.items():
        table=body[bi];row_cache.pop(table,None);layout=next(t for t in blocks if t["block"]==bi)
        cols,_=numeric_columns(layout,default_scope=items[0]["scope"],default_unit=items[0]["unit"])
        template=next((r for r in reversed(table.findall(q("tr")))
                       if len(r.findall(q("tc")))==len(cols)+1 and r.find(q("trPr")+"/"+q("del")) is None
                       and not re.search(r"合计|总计",paragraph_text(r.find(q("tc")+"/"+q("p")))) ),None)
        if template is None:
            template=next((r for r in reversed(table.findall(q("tr"))) if len(r.findall(q("tc")))==len(cols)+1
                and r.find(q("trPr")+"/"+q("del")) is None and any(decimal(paragraph_text(c.find(q("p")))) is not None for c in r.findall(q("tc"))[1:])),None)
        if template is None:continue
        data=table_layout(template.getparent())
        cells_in_template=next((r for r in data if r and r[0]["row"]==table.findall(q("tr")).index(template)),[])
        if any(c["span"]!=1 or c["vmerge"] for c in cells_in_template):continue
        row=copy.deepcopy(template)
        for cell in row.findall(q("tc")):
            source_p=cell.find(q("p"));props=copy.deepcopy(source_p.find(q("pPr"))) if source_p is not None and source_p.find(q("pPr")) is not None else None
            reference=source_p.find(".//"+q("rPr")) if source_p is not None else None
            for n in list(cell):
                if n.tag!=q("tcPr"):cell.remove(n)
            pp=E.SubElement(cell,q("p"))
            if props is not None:pp.append(props)
            run=E.SubElement(pp,q("r"))
            if reference is not None:run.append(copy.deepcopy(reference))
            E.SubElement(run,q("t")).text=""
        cs=row.findall(q("tc"));patcher.replace(cs[0].find(q("p")),0,0,items[0]["label"])
        for i,col in enumerate(sorted(cols),1):
            match=next((x for x in items if x["period"]==cols[col]["period"] and x["unit"]==(cols[col].get("unit") or items[0]["unit"])),None)
            if match and (match["expected"] is not None or match.get('required_state')):patcher.replace(cs[i].find(q("p")),0,0,match['expected_literal'] if match.get('required_state') else display(match["expected"],match["unit"],match["precision"]))
        props=row.find(q("trPr"))
        if props is None:props=E.Element(q("trPr"));row.insert(0,props)
        for old_marker in list(props):
            if old_marker.tag in {q("ins"),q("del"),q("tblHeader")}:props.remove(old_marker)
        E.SubElement(props,q("ins"),{q("author"):author,q("id"):str(patcher.next_id),q("date"):patcher.date});patcher.next_id+=1
        # Follow the trusted source row order when it has a matching neighbour.
        f=items[0].get("source") or {};next_rows=[]
        row_labels=defaultdict(list)
        for rr in table_layout(table):
            if rr:row_labels[account(rr[0]["text"])].append(rr[0]["row"])
        for fact in plan.get("source_facts",[]):
            if (fact["scope"]==items[0]["scope"] and fact["period"]==items[0]["period"]
                and fact["source"]==f.get("source") and fact.get("table_context")==f.get("table_context")
                and fact.get("order",-1)>f.get("order",10**9)):
                next_rows.extend((fact["order"],ri) for ri in row_labels.get(fact["account"],[]))
        if next_rows:
            _,ri=min(next_rows);table.insert(table.index(table.findall(q("tr"))[ri]),row)
        else:table.append(row)
        corrected.extend(p["id"] for p in items)
    from .disclosures import insert_tables
    inserted,inserted_ids=insert_tables(root,plan,audited(layout_document(body,table_rows=row_cache)),patcher,author)
    corrected.extend(inserted_ids)
    final=audited(layout_document(body,table_rows=row_cache)) if corrected else result;final["corrected"]=corrected
    final['_inserted_disclosures']=inserted
    return final


def repair_document(root,plan,author,review_sources=None):
    """Prepare privately, then commit independently reviewed dependency groups.

    review_sources comes from immutable original input bytes, outside the plan.
    A legacy caller without originals can inspect coverage but cannot write.
    """
    import time
    from ..direct_financial import OriginalReviewer
    from ..direct_financial_transactions import commit_groups,outcome_at
    from .semantic_rules import REVIEW_VERSION
    started=time.perf_counter()
    candidate=copy.deepcopy(root)
    initial=audit(plan,layout_document(root.find(q('body'))))
    if not review_sources:
        for position in initial['positions']:
            if position['verdict'] in ('correct','missing','wrong') and position.get('action') not in ('retain','retain_absence'):
                position.update(verdict='unresolved',reason='independent_original_sources_missing')
        for key in ('correct','missing','wrong','uncovered','unresolved'):
            initial[key]=sum(p['verdict']==key for p in initial['positions'])
        initial['covered']=initial['correct']+initial['missing']+initial['wrong']
        initial['corrected']=[];initial['groups']=[{'status':'unresolved','reason':'independent_original_sources_missing'}]
        initial['unresolved_sources']=list(initial.get('unresolved_sources',[]))+['independent_original_sources_missing']
        from .narrative_types import annotate_audit,reason_counts
        initial['inventory']=annotate_audit(plan,initial['positions']);initial['reason_counts']=reason_counts(initial['positions'])
        return initial
    from ..check import resolve_revisions
    reviewer=OriginalReviewer(review_sources.get('materials',[]),review_sources.get('issuer_name',''),
                              review_sources.get('baseline_periods',()))
    original=resolve_revisions(copy.deepcopy(root),False,author)
    if review_sources.get('baseline'):
        from ..direct_financial_review import read_original
        originals=read_original(review_sources['baseline'])
        if len(originals)!=1:raise ValueError('independent_baseline_format_unconfirmed')
        original=resolve_revisions(originals[0][0],True)
    reviewer.bind_original(original)
    if not review_sources.get('baseline'):reviewer.retention_original=None
    reviewer.errors.extend(review_sources.get('unchecked',[]))
    from .repeated_occurrences import prepare as repeated_proposals,summarize as repeated_summary,model_edited_cells
    model_edits=model_edited_cells(candidate,author)
    proposed=_repair_candidate(candidate,plan,author,original if review_sources.get('baseline') else None)
    additional=repeated_proposals(candidate,plan,author,proposed,model_edits)
    original_blocks=list(root.find(q('body')))
    for item in additional:item['_model_node']=original_blocks[item.pop('_original_block')]
    from ..direct_financial_rows import prepare as preserve_rows
    retained_rows=preserve_rows(root,candidate,reviewer,author)
    from ..direct_financial_preservation import prepare as preserve_original
    retained=retained_rows+preserve_original(root,candidate,reviewer,author)
    warm_started=time.perf_counter()
    transactions,outcomes=commit_groups(root,candidate,reviewer,author,proposed.get('_inserted_disclosures',()))
    from ..direct_financial_surviving import settle as settle_pending_original
    retained,pending_transactions,outcomes=settle_pending_original(root,reviewer,author,retained,outcomes)
    transactions.extend(pending_transactions)
    body=root.find(q('body'))
    from .prose_locator import original_paragraphs
    report=audit(plan,layout_document(body),provenance=original_paragraphs(root,original if review_sources.get('baseline') else None,author))
    report['unresolved_sources']=list(report.get('unresolved_sources',[]))+list(dict.fromkeys(reviewer.errors))
    independent=reviewer.certify(root)
    if additional:
        report['additional_occurrences']=repeated_summary(additional,root,independent,outcomes)
        if report['additional_occurrences']['counts'].get('pending'):report['unresolved_sources'].append('additional_financial_occurrences_pending')
    # A self-audit may not overrule an independent veto, including a poisoned
    # expected that coincidentally equals the model's original output.
    for position in report['positions']:
        target=position.get('target') or {};block=target.get('block',position.get('block'))
        if outcome_at(position,outcomes,root)=='rolled_back':
            position.update(verdict='unresolved',reason='independent_group_rolled_back')
        elif position['verdict']=='correct' and position.get('action') not in ('retain','retain_absence'):
            records=[r for r in independent if r['block']==block and r['kind']==position['kind'] and
                     ((r['kind']=='prose' and r.get('span',())[0:1]==tuple(target.get('span',()))[0:1]) or
                      (r['kind']=='cell' and (r.get('row'),r.get('cell'))==(target.get('row'),target.get('cell'))))]
            if position.get('disclosure_requirement'):records=[r for r in independent if r['block']==block]
            if not records or any(r['review']!='independently_verified' for r in records):
                position.update(verdict='unresolved',reason='independent_final_fact_unconfirmed')
    for key in ('correct','missing','wrong','uncovered','unresolved'):
        report[key]=sum(p['verdict']==key for p in report['positions'])
    report['covered']=report['correct']+report['missing']+report['wrong']
    report['corrected']=[p['id'] for p in report['positions'] if p['verdict']=='correct' and
                         p['id'] in proposed.get('corrected',[]) and outcome_at(p,outcomes,root)=='committed']
    if 'rolled_back' in outcomes.values() or any(g['status']=='rolled_back' for g in pending_transactions):
        report['repair_status']='rolled_back'
        report['unresolved_sources']=list(report.get('unresolved_sources',[]))+['independent_group_rolled_back']
    report['groups']=transactions+[{'status':'unresolved','position_id':p['id'],'reason':p.get('reason','unresolved')}
                                   for p in report['positions'] if p['verdict']=='unresolved' and
                                   outcome_at(p,outcomes,root)!='rolled_back']
    report['original_retention']={'restored':len(retained),'status':'pending_source_confirmation' if retained else 'unchanged','cells':retained}
    if retained:report['unresolved_sources'].append('original_restored_pending_source')
    report['independent_review_version']=REVIEW_VERSION
    report['repair_timing']={'source_cold_seconds':round(reviewer.cold_seconds,6),
                             'review_warm_seconds':round(time.perf_counter()-warm_started,6),
                             'total_seconds':round(time.perf_counter()-started,6)}
    from .narrative_types import annotate_audit,reason_counts
    report['inventory']=annotate_audit(plan,report['positions']);report['reason_counts']=reason_counts(report['positions'])
    return report
