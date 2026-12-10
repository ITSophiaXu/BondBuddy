"""Financial checker parsing; moved without behavior changes."""
from __future__ import annotations
from .primitives import *
from .column_groups import label_header,label_regions,AUX_HEADER
from .fact_identity import make_identity
from .semantic_rules import PERIOD_RULES,MEASURES
from .source_structure import header_members,row_structure,value_state,identifier,consistent_header_periods,header_evidence,point_header_evidence,point_header_axes

def table_layout(node):
    rows = []
    for ri, row in enumerate(node.findall(q("tr"))):
        if row.find(q("trPr") + "/" + q("del")) is not None:
            continue
        before=row.find(q('trPr')+'/'+q('gridBefore'))
        cells = []; logical = int(before.get(q('val'),'0')) if before is not None else 0
        for ci, cell in enumerate(row.findall(q("tc"))):
            span = cell.find(q("tcPr") + "/" + q("gridSpan"))
            width = int(span.get(q("val"), "1")) if span is not None else 1
            merge = cell.find(q("tcPr") + "/" + q("vMerge"))
            indent=cell.find('.//'+q('pPr')+'/'+q('ind'))
            cells.append({"row": ri, "cell": ci, "col": logical, "span": width,
                          "indent":int(indent.get(q('left'),indent.get(q('start'),'0'))) if indent is not None else 0,
                          "vmerge": merge.get(q("val"), "continue") if merge is not None else None,
                          "text": "\n".join(paragraph_text(p) for p in cell.findall(q("p")))})
            logical += width
        rows.append(cells)
    return rows


def heading_rank(node, text):
    """Scope sections outlive table captions, but end at a peer heading."""
    props=node.find(q("pPr"))
    outline=props.find(q("outlineLvl")) if props is not None else None
    if outline is not None:
        value=outline.get(q("val"),"")
        if value.isdigit() and int(value)<9:return int(value)+1
    style=props.find(q("pStyle")) if props is not None else None
    style_name=style.get(q("val"),"") if style is not None else ""
    match=re.fullmatch(r"(?:Heading|标题)([1-9])",style_name,re.I)
    if match:return int(match[1])
    c=compact(text)
    if re.match(r"第[一二三四五六七八九十]+[章节]",c):return 1
    if re.match(r"[一二三四五六七八九十]+[、.]",c):return 2
    if re.match(r"[（(][一二三四五六七八九十]+[）)]",c):return 3
    if re.match(r"[0-9]+[、.]",c):return 4
    return None


def layout_document(body, headers="", issuer="", table_rows=None):
    """Called on the already parsed XML during indexing/acceptance."""
    if not issuer:
        first=next((paragraph_text(n).strip() for n in body if n.tag==q('p') and paragraph_text(n).strip()),'')
        if first not in PERIOD_RULES['entity_role_aliases']['values'] and re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],first):issuer=first
    semantic=lambda value:semantic_text(value,(issuer,))
    blocks = []; preceding = []; current_scope = None; current_unit = None; external = False; section = "front"
    section_scope=None; section_rank=None
    for bi, node in enumerate(body):
        if node.tag == q("p"):
            text = paragraph_text(node)
            evidence=semantic(text)
            if text.strip():
                rank=heading_rank(node,text) if section_scope is not None else None
                if rank is not None and section_scope is not None and section_rank is not None and rank<=section_rank:
                    section_scope=None;section_rank=None;current_scope=None
                if unit(evidence):current_unit=unit(evidence)
                if re.match(r"第[一二三四五六七八九十]+[章节]", compact(text)):
                    current_scope = None;section_scope=None;section_rank=None
                    section = compact(text)
                    external = "增信" in text or "担保人" in text
                if compact(text) in {"重大事项提示", "风险提示及说明", "释义"}:
                    section = compact(text)
                if len(text) < 150 and "。" not in text and scope(evidence):
                    current_scope = scope(evidence)
                    if financial_heading(evidence) and not re.search(r"资产负债表|利润表|现金流量表",evidence):
                        section_scope=current_scope
                        section_rank=rank if rank is not None else heading_rank(node,text)
                elif financial_heading(evidence):
                    current_scope = section_scope
                preceding = (preceding + [text])[-8:]
            blocks.append({"kind": "p", "block": bi, "text": text,
                           "heading_rank":heading_rank(node,text) if text.strip()!=issuer and '。' not in text and not prose_amounts(evidence) else None,
                           "page_break":any(n.tag==q('lastRenderedPageBreak') or n.tag==q('br') and n.get(q('type'))=='page' for n in node.iter()),
                           "scope": current_scope, "external": external, "section": section})
        elif node.tag == q("tbl"):
            title = next((s for s in reversed(preceding) if len(s) < 110 and "。" not in s and
                          (re.search(r"表\d+|^表[:：]|资产负债表|利润表|现金流量|固定资产|在建工程|无形资产|存货|负债结构|财务指标|偿债能力|长期待摊|应收|应付|预付|货币资金|递延|税费|借款|营业收入|营业成本|管理费用|财务费用|投资收益|实收资本|资本公积|盈余公积",semantic(s)) or
                           any(a in semantic(s) for a in PRIMARY_ACCOUNTS))), "")
            rows=table_rows.get(node) if table_rows is not None else None
            if rows is None:rows=table_layout(node)
            leading=semantic(" ".join(c["text"] for row in rows[:5] for c in row))
            if unit(leading):current_unit=unit(leading)
            context = "\n".join(preceding[-5:]) + "\n" + headers
            table_scope=scope(semantic(title)) or section_scope or ("consolidated" if "发行人" in semantic(title) else current_scope)
            blocks.append({"kind": "t", "block": bi, "title": title, "context": context,
                           "family": family(semantic(title)), "unit":current_unit, "scope": table_scope,
                           "external": external, "section":section, "rows": rows,
                           "_identity_issuer":issuer,"scope_evidence":"explicit" if scope(semantic(title)) else "section" if section_scope else "issuer_caption" if "发行人" in semantic(title) else "context"})
            preceding=[]  # A preceding table caption must not identify a later table.
    return blocks


def numeric_columns(table, default_period=None, default_scope=None, default_unit=None):
    cols = {}; header_rows = 0; started = False
    closing_rule=PERIOD_RULES['explicit_prior_closing'];source_period=table.get('_source_report_period')
    for row in table["rows"]:
        if not row:
            continue
        # Only consecutive header rows, not arbitrary later rows containing dates.
        if started and account(row[0]["text"]) not in {"项目", "金额", "比例", "占比", "指标", "科目", "类别", ""} and (any(decimal(c["text"]) is not None for c in row) or account(row[0]["text"]) in PRIMARY_ACCOUNTS or len(row)>1 and all(compact(c["text"]) in {"","-","—","–"} for c in row[1:])):
            break
        if not started and not any(periods(c["text"]) or re.search(r"本期|本年|期末|年初|上期|期初", c["text"]) or
            source_period is not None and re.fullmatch(closing_rule['pattern'],compact(c['text'])) for c in row):
            if header_rows>=12 or any(decimal(c["text"]) is not None for c in row[1:]):break
            header_rows+=1;continue
        started=True
        for cell in row:
            evidence=point_header_evidence(cell['text'],table)
            p = periods(evidence)
            for col in range(cell["col"], cell["col"] + cell["span"]):
                dest = cols.setdefault(col, {})
                if p and len({x["end"] for x in p}) == 1 and len({x["start"] for x in p if x["start"]})<=1:
                    dest["period"] = p[0]["end"]
                    dest["start"] = next((x["start"] for x in p if x["start"]),None)
                elif source_period is not None and re.fullmatch(closing_rule['pattern'],compact(evidence)):
                    from datetime import date
                    try:
                        current=date.fromisoformat(source_period.get('end') or '')
                        if source_period.get('start') and source_period['start']!=current.replace(month=1,day=1).isoformat():raise ValueError('Noncalendar source coverage')
                        closing=date(current.year-1,12,31).isoformat()
                        if dest.get('period') and dest['period']!=closing:raise ValueError('Conflicting column date')
                        dest.update(period=closing,start=None,explicit_prior_closing=True)
                    except (ValueError,TypeError):dest['_prior_closing_unbound']=True
                elif dest.get('period') or default_period:
                    base_period=dest.get('period') or default_period
                    c = re.sub(r"[-—](?:母公司|合并)$","",compact(evidence))
                    relative=re.fullmatch(PERIOD_RULES['source_report_context']['relative'],c)
                    if relative and relative['when'] in ('年初','期初'):
                        # The raw observation label also participates in continuation
                        # signatures before a complete source identity is available.
                        dest['opening_label']=relative['when']
                        if source_period is None:
                            # Preserve legacy target identities and location IDs.
                            dest["period"] = f"{int(base_period[:4])-1}-12-31";dest['start']=None
                        else:
                            from datetime import date,timedelta
                            rule=PERIOD_RULES['calendar_opening_point']
                            try:
                                cutoff=date.fromisoformat(source_period.get('end') or '')
                                calendar_start=cutoff.replace(month=1,day=1)
                                if relative['when'] in rule['terms']:
                                    if source_period.get('start') and source_period['start']!=calendar_start.isoformat():raise ValueError('Noncalendar opening')
                                    opening=calendar_start
                                else:
                                    opening=date.fromisoformat(source_period.get('start') or '')
                                    if opening>cutoff:raise ValueError('Invalid source interval')
                                boundary=(opening-timedelta(days=1)).isoformat()
                                if dest.get('period') and dest['period'] not in (cutoff.isoformat(),boundary):raise ValueError('Conflicting column date')
                                dest.update(period=boundary,start=None,observation_basis=rule['observation_basis'])
                            except (ValueError,TypeError,OverflowError):dest['_opening_unbound']=True
                    elif relative and relative['when'] in ('上期','上年'):
                        dest["period"] = str(int(base_period[:4])-1) + base_period[4:]
                        if dest.get('start'):dest['start']=str(int(dest['start'][:4])-1)+dest['start'][4:]
                    elif relative and relative['when'] in ('本期','本年','期末') or re.fullmatch(r"本期(?:金额|余额|数|发生额)?(?:[:：/](?:收入|成本))?|本年(?:金额|发生额)?|期末(?:余额|账面价值)?", c):
                        dest["period"] = base_period
                concept=re.search(r"(?:本期|本年|上期|上年|期末|期初).*?[:：/](收入|成本)$",compact(evidence))
                if concept:dest["concept"]="营业"+concept[1]
                elif col>0 and compact(evidence) in {"收入","成本","营业收入","营业成本"}:dest["concept"]="营业"+compact(evidence).removeprefix("营业")
                relative_label=re.fullmatch(PERIOD_RULES['source_report_context']['relative'],re.sub(r"[-—](?:母公司|合并)$","",compact(evidence)))
                if relative_label and relative_label['when'] in PERIOD_RULES['calendar_opening_point']['observation_terms']:
                    dest['opening_label']=relative_label['when']
                    if source_period is not None and not dest.get('observation_basis'):dest['_opening_unbound']=True
                s = scope(evidence)
                if compact(cell["text"])=="公司" and any(compact(c["text"])=="合并" for r in table["rows"][:3] for c in r):
                    s="parent"
                if s:
                    dest["scope"] = s
                if re.search(r"占比|比例|比重|%", evidence):
                    dest["unit"] = "%"
                elif compact(cell["text"]) == "金额":
                    dest["unit"] = default_unit
        header_rows += 1
    auxiliary={n for row in table["rows"][:header_rows] for c in row if AUX_HEADER.fullmatch(compact(c["text"])) for n in range(c["col"],c["col"]+c["span"])}
    result={}
    for col,v in cols.items():
        if col in auxiliary:continue
        if v.get('_opening_unbound'):
            # Keep each physical source cell as explicit pending evidence;
            # no guessed effective date may enter the numeric source index.
            v.update(period=None,start=None,observation_basis=PERIOD_RULES['calendar_opening_point']['observation_basis'])
        elif not v.get('period') or v.get('_prior_closing_unbound'):continue
        path=[{'text':h['text'],'row':ri,'col':h['col'],'span':h['span'],'vmerge':h.get('vmerge')}
              for ri,row in enumerate(table['rows'][:header_rows]) for h in row if h['col']<=col<h['col']+h['span']]
        if not consistent_header_periods(path,table.get('_identity_issuer','')):
            table['_unresolved_header_periods']=True;continue
        member_path=[{**h,'text':re.sub(closing_rule['label'],'',h['text'])} for h in path] if v.get('explicit_prior_closing') else path
        result[col]={**v,'scope':v.get('scope') or table.get('scope') or default_scope,
                     'unit':v.get('unit') or default_unit,'header_path':path,
                     'measurement_path':tuple(tuple(name for name,pattern,_,_ in MEASURES if re.search(pattern,point_header_evidence(node['text'],table))) for node in path if any(re.search(pattern,point_header_evidence(node['text'],table)) for _,pattern,_,_ in MEASURES)),
                     'column_members':header_members(member_path,table.get('title',''))}
    return result,header_rows


def transposed_book_fields(table, default_period, default_scope, default_unit):
    if not default_period or not default_unit or table["family"] not in {"固定资产","无形资产","存货"}:
        return []
    header=table["rows"][0] if table["rows"] else []
    result=[]
    for row in table["rows"][1:]:
        if not row:continue
        label=compact(row[0]["text"])
        if "账面价值" not in label or not re.search(r"期末|年初|期初",label):continue
        p=f"{int(default_period[:4])-1}-12-31" if re.search(r"年初|期初",label) else default_period
        for cell in row[1:]:
            h=next((x for x in header if x["col"]==cell["col"]),None)
            if h is None:continue
            name=account(h["text"]);value=decimal(cell["text"])
            if not name or name in {"项目","类别"}:continue
            key=table["family"] if name=="合计" else table["family"]+"/"+name
            result.append({**cell,"period":p,"scope":table.get("scope") or default_scope,
                           "unit":default_unit,"account":key,"label":h["text"],
                           "value":str(value*SCALES[default_unit]) if value is not None else None,
                           "precision":2})
    return result


def fields(table, default_period=None, default_scope=None, default_unit=None, source=False):
    cols, count = numeric_columns(table, default_period, default_scope, default_unit)
    regions = label_regions(table, cols, count)
    if not regions:
        return _region_fields(table, default_period, default_scope, default_unit, source)
    table['_label_regions']=tuple((lo,hi) for lo,hi,_ in regions)
    if len(regions)==1 and regions[0][2] is not False:
        # Preserve established single-region ancestry for downstream format proof.
        row_structure(table,cols,count)
    result = []
    for lo, hi, header in regions:
        label_axis = header["col"] if header else lo
        if header is False:
            issue = {"start_col": lo, "end_col": hi, "reason": "financial_label_group_unresolved"}
            if issue not in table.setdefault("_unresolved_label_groups", []):
                table["_unresolved_label_groups"].append(issue)
            continue
        rows = []; label_origins = {}; merged_label = None
        for row_index, row in enumerate(table["rows"]):
            clipped = []
            for c in row:
                if c["col"] >= hi or c["col"] + c["span"] <= lo:
                    continue
                if row_index >= count and c["col"] < lo:
                    # A data cell crossing a region boundary has no unique owner.
                    continue
                clipped.append({**c, "source_col": c["col"], "source_span": c["span"], "col": max(lo, c["col"]),
                                "span": min(hi, c["col"] + c["span"]) - max(lo, c["col"])})
            label = next((c for c in clipped if c["col"] == label_axis), None)
            if row_index >= count and label:
                if label.get("vmerge") == "continue" and merged_label:
                    label["text"] = merged_label["text"]
                    label_origins[label["row"]] = merged_label
                else:
                    label_origins[label["row"]] = label
                    merged_label = label if label.get("vmerge") == "restart" else None
            rows.append(clipped)
        header_text = " ".join(c["text"] for r in rows[:count] for c in r)
        local_scope = (scope(header["text"]) if header else None) or scope(header_text) or table.get("scope") or default_scope
        local_unit = (unit(header["text"]) if header else None) or unit(header_text) or default_unit
        view = {**table, "rows": rows, "scope": local_scope}
        parsed = _region_fields(view, default_period, local_scope, local_unit, source)
        if view.get("_unresolved_sections"):
            table["_unresolved_sections"] = True
        for value in parsed:
            label = label_origins.get(value["row"])
            if not label:
                continue
            value.update(label_row=label["row"], label_cell=label["cell"], label_col=label_axis,
                         label_region={"start_col": lo, "end_col": hi},
                         header_evidence=[{"row": c["row"], "cell": c["cell"], "col": c.get("source_col", c["col"]),
                                           "span": c.get("source_span", c["span"]), "text": c["text"]}
                                          for r in rows[:count] for c in r])
            result.append(value)
    return result


def _region_fields(table, default_period=None, default_scope=None, default_unit=None, source=False):
    cols, count = numeric_columns(table, default_period, default_scope, default_unit)
    row_structure(table,cols,count)
    values = []
    if source and not cols:
        return transposed_book_fields(table,default_period,default_scope,default_unit)
    section = "";parent_account=None
    aggregate=aggregate_account(table)
    split_payable = any(row and account(row[0]["text"])=="专项应付款" for row in table["rows"])
    for row in table["rows"][count:]:
        if not row:
            continue
        label_cell=next((c for c in row if c['col']==c.get('_row_label_col')),row[0])
        label = label_cell["text"]; a = account(label)
        if a in PRIMARY_ACCOUNTS and not compact(label).startswith("其中"):parent_account=a
        if source:
            if a in {"项目","科目","类别"} and any(periods(c["text"]) or re.search(r"本期|上期|期末|期初",c["text"]) or any(term in c["text"] for term in PERIOD_RULES['calendar_opening_point']['observation_terms']) for c in row[1:]):
                current,used=numeric_columns({**table,"rows":table["rows"][table["rows"].index(row):]},
                                            default_period,default_scope,default_unit)
                signature=lambda columns:{c:tuple(v.get(k) for k in ('period','start','scope','unit','concept','column_members','measurement_path','opening_label','observation_basis')) for c,v in columns.items()}
                if signature(current)!=signature(cols):
                    table["_unresolved_sections"]=True;break
                continue
            joined=" ".join(c["text"] for c in row)
            if (unit(joined) and unit(joined)!=default_unit) or (re.search(r"资产负债表|利润表|现金流量表",joined) and family(joined)!=table["family"]):
                table["_unresolved_sections"]=True;break
        if re.search(r"原价.*合计|原值.*合计|累计.*摊销|摊销.*合计|账面净值|折旧合计|减值准备.*合计|账面价值", label):
            section = ("原价" if re.search(r"原价|原值",label) else "累计摊销" if re.search(r"累计.*摊销|摊销.*合计|折旧合计",label)
                       else "减值准备" if "减值准备" in label else "折旧后净值" if "账面净值" in label else "book")
        cat = table["family"] if table["family"] in {"固定资产", "无形资产", "存货"} else None

        if not a or a in {"项目", "金额", "比例", "占比", "类别"} or decimal(label) is not None or compact(label).endswith((":", "：")):
            continue
        for cell in row:
            if cell is label_cell:continue
            col = cols.get(cell["col"])
            if not col or not col.get("scope") or not col.get("unit"):
                continue
            col=dict(col)
            row_unit=re.search(r"\((亿元|万元|元)\)",compact(label))
            if row_unit:col["unit"]=row_unit[1]
            if "%" in label:col["unit"]="%"
            elif "倍" in label or a in {"流动比率","速动比率","EBITDA利息保障倍数"}:col["unit"]="倍"
            elif a in RATIOS:col["unit"]="%"
            elif "每股" in label:col["unit"]="元/股"
            value = decimal(cell["text"])
            key = (cat + "/" + a) if cat and a!="合计" else cat or (aggregate if a=="合计" and aggregate else a)
            if cat and ("合计" in a or "账面价值" in label):
                key = cat
            if cat in {"固定资产","无形资产"} and section and section!="book":
                key += "/" + section
            if split_payable:
                key = "长期应付款/明细/" + a if a!="合计" else "长期应付款"
            if (source or table["family"] in {"balance","income","cash"}) and key not in PRIMARY_ACCOUNTS and not cat and not split_payable and a not in {"折旧","无形资产摊销","长期待摊费用摊销","利息支出"}:
                key = table["family"] + "/" + a
            if source and (re.search(r"受限原因|受到限制|受限资产",table.get("context","")+" "+" ".join(c["text"] for row in table["rows"][:2] for c in row))):key="restricted/"+key
            if source and table["family"]=="balance" and parent_account in {"存货","固定资产","无形资产"} and a!=parent_account and (compact(label).startswith("其中") or len(label)-len(label.lstrip())>=4):key=parent_account+"/"+a
            if col.get("concept"):
                key="segment/"+segment_name(a)+"/"+col["concept"]
            value_field={**cell, **col, "account": key, "label": label,
                         "label_row":label_cell["row"],"label_cell":label_cell["cell"],"label_col":label_cell["col"],
                         "row_members":label_cell.get('_row_members'),"row_entity_members":label_cell.get('_row_entity_members'),"value_state":value_state(cell['text']),
                         "row_path_plain":label_cell.get('_row_path_plain',False),
                         "value": str(value * SCALES[col["unit"]]) if value is not None else None,
                         "precision": max(0, -value.as_tuple().exponent) if value is not None else 2}
            header=" ".join(point_header_evidence(h['text'],table) for h in col.get('header_path',[]))
            if col.get('explicit_prior_closing'):
                header=re.sub(PERIOD_RULES['explicit_prior_closing']['label'],'',header)
            value_field["identity"]=make_identity({**table,'_target_analysis':not source and '财务' in table.get('section','')},value_field,header)
            values.append(value_field)
    return values


def unlocated_financial_cells(table, located, measure):
    """Keep candidate money/ratio cells in the denominator when their column
    period or basis could not be resolved. Sequence and area columns are not money."""
    used={(f["row"],f["cell"]) for f in located}
    dated,headers=numeric_columns(table,default_scope=table.get("scope"),default_unit=measure)
    headers=max(headers,1)
    for row in table["rows"][headers:]:
        if not row:continue
        a=account(row[0]["text"])
        for c in row[1:]:
            if (c["row"],c["cell"]) in used:continue
            gap = next((g for g in table.get("_unresolved_label_groups", [])
                        if g["start_col"] <= c["col"] < g["end_col"]), None)
            if decimal(c["text"]) is None and not (gap and c["col"] in dated or (
                compact(c["text"]) in {"","-","—","–"} and table["family"] in {"balance","income","cash","metrics","solvency"}
                and a in PRIMARY_ACCOUNTS and not compact(row[0]["text"]).endswith((":", "：")))):continue
            heading=" ".join(h["text"] for r in table["rows"][:headers] for h in r
                             if h["col"]<=c["col"]<h["col"]+h["span"])
            if re.search(r"附注|注释|行次|序号|编号|备注|说明|面积|平方米|㎡|数量",heading):continue
            if not gap and not measure and not re.search(r"金额|余额|账面价值|占比|比例|利率|%",heading) and a not in PRIMARY_ACCOUNTS:continue
            yield {"id":f"unlocated:{table['block']}:{c['row']}:{c['cell']}","kind":"unlocated",
                   "account":(table.get("title") or "未识别科目") if gap else a if a and decimal(a) is None else table["title"],"scope":table.get("scope"),"period":None,"expected":None,
                   "action":"uncovered","reason":"financial_label_group_unresolved" if gap else "financial_column_period_or_basis_unresolved"}
