"""Reconcile dates in table introductions with the adjacent, independently dated financial tables."""
from collections import defaultdict
import re

from .direct_financial_ratio_schedules import LOCAL_DECLARATION, attached_basis, schedule_context
from .direct_note_schedule_rollforward import PUBLISHED_GAP, header_basis_safe
from .direct_source_facts import DATE, UNIT, amount, compact, periods, scopes

CAPTION=re.compile(r'^表\s*(?:\d+(?:\s*[-.－]\s*\d+)*|[一二三四五六七八九十]+)[\s:：、.．]*')
FILL=re.compile(r'^(?:最近|近)(?:[一二三四五两\d]+年)(?:及|和|又)?(?:一|两|[12])?期(?:末)?')
TAIL=re.compile(r'(?:的)?(?:分类构成|分类|构成|结构|明细|余额|情况|列示|分析)+$')
DIRECT=re.compile(r'^(?:截至|截止至?)\s*(?P<date>[^,，。；;:：]{4,24})\s*[,，]\s*(?P<what>[^:：。；;]{2,62}?)'
                  r'(?:具体)?(?:如下(?:表所示|表)?|见下表|详见下表)\s*[:：。]?\s*$')
BANK_ONLY=re.compile(r'^(?:发行人)?长期借款全部为银行借款[,，](?:具体)?明细(?:情况)?$')
PRIMARY_LEAD=re.compile(r'^(?:发行人)?(?:截至|截止至?)?(?P<point>[\d年月末日、及和与\s-]+)的?资产负债表[,，]'
                        r'(?:以及|及)(?P<flow>[\d年月度、及和与\s-]+)的?(?:利润表|损益表)(?:及|和|与)现金流量表如下[:：。]?$')
PRIMARY_TYPES={'资产负债表':'point','利润表':'flow','损益表':'flow','现金流量表':'flow'}
CHILD=re.compile(r'^\s*\d+[、.．)]')


def caption_subject(text,issuer):
    title=CAPTION.sub('',compact(text))
    title=DATE.sub('',title)
    title=title.replace(issuer,'发行人').replace('截至','').replace('截止','')
    return FILL.sub('',FILL.sub('',title).removeprefix('发行人'))


def topic_of(text,issuer):
    name=TAIL.sub('',caption_subject(text,issuer)).removesuffix('的')
    return '有息债务' if name in ('有息负债','带息负债','带息债务') else name


def source_refs(builder,items):
    allowed={m['path'] for m in builder.data['materials'] if m['path']!=builder.data['baseline_path']}
    return {r for o in items for r in o['evidence'] if r.split('#',1)[0] in allowed and
            ('#xlsx/' in r or '#docx/t/' in r)}


def changed_axis(op,old,end):
    if not op or op['kind'] not in ('period_header','debt_caption','debt_period') or op['status']!='ready':
        return None
    before=[kind for d,kind,_ in periods(op['old']) if d==old]
    after=[kind for d,kind,_ in periods(op.get('expected','')) if d==end]
    return before[0] if len(before)==1 and before==after else None


def column_coverage(table,axes):
    """Every physical amount under a relabelled header needs a dated source, including equal balances."""
    required=set()
    index=table['index']
    columns=[]
    for axis in axes:
        parts=axis['location'].split('/')
        if parts[:2]!=['docx','t']:
            continue
        row,col=map(int,parts[-2:])
        logical=[c for c,v in enumerate(table['coords'][row]) if v==col]
        columns.append((row,logical))
    if axes and not columns:
        # A dated roster caption governs all of its balance columns.
        logical=[c for c,label in enumerate(table['rows'][0]) if re.search('余额|金额|净额|本金',compact(label))]
        columns.append((0,logical))
    for row,logical in columns:
        for r in range(row+1,len(table['rows'])):
            for c in logical:
                if c>=len(table['rows'][r]):
                    continue
                raw=table['rows'][r][c]
                if amount(raw) is None and compact(raw) not in ('-','—','–'):
                    continue
                physical=table.get('source_coords',table['coords'])[r][c]
                required.add(f'docx/t/{index}/{r}/{physical}')
    return required


def table_index(builder,blocks,old,end):
    cells=defaultdict(list)
    byloc=defaultdict(list)
    replacements={op['obligation_id'] for op in builder.operations if op['kind']=='replace'}
    edited_tables={int(op['location'].split('/')[2]) for op in builder.operations if op['location'].startswith('docx/t/')}
    for item in builder.obligations:
        if item['id'] not in replacements and item['status']!='unchanged' and not item.get('disclosed_gap'):
            continue
        parts=item['location'].split('/')
        if parts[:2]==['docx','t'] and len(parts)==5:
            cells[int(parts[2])].append(item)
        else:
            byloc[item['location']].append(item)
    indexed={}
    previous=[]
    issuer=builder.facts.issuer
    baseline=builder.data['baseline_path']
    for table in blocks:
        if 'rows' not in table:
            if table.get('text','').strip():
                previous.append(table)
            continue
        nearby=previous
        previous=[]
        captions=[(i,p) for i,p in enumerate(nearby) if CAPTION.match(compact(p['text']))]
        if not captions:
            continue
        cut,caption=captions[-1]
        title=caption['text']
        if any(not UNIT.match(compact(p['text'])) for p in nearby[cut+1:]):
            continue
        if any(p.get('toc_entry') or (p.get('entity_section') or {}).get('name',issuer)!=issuer for p in [caption,table]):
            continue
        declared=scopes(compact(title))
        scope=next(iter(declared)) if len(declared)==1 else 'consolidated' if not declared else None
        if not scope or not header_basis_safe([[title]],issuer,scope):
            continue
        i=table['index']
        loc=f"docx/p/{caption['index']}"
        caprefs=byloc.get(loc,[])
        axes=[o for o in [*caprefs,*cells[i]] if changed_axis(o,old,end)]
        sources=builder.facts.component_shares
        nearby_basis=[(n,line) for n,line in schedule_context(sources,table) if LOCAL_DECLARATION.match(line)]
        nearby_basis.extend(attached_basis(sources,table))
        if not header_basis_safe([[s] for _,s in nearby_basis]+[[o['old']] for o in axes],issuer,scope):
            continue
        debt=bool(re.search('借款|贷款|有息债务|有息负债',caption_subject(title,issuer)))
        coverage=column_coverage(table,axes) if debt else set()
        changed_cols={int(o['location'].rsplit('/',1)[1]) for o in axes if o['location'].startswith('docx/t/')}
        amount_rows=[o for o in cells[i] if not o.get('disclosed_gap')
                     and amount(o.get('expected')) is not None and source_refs(builder,[o]) and
                     (debt and o['status'] in ('ready','unchanged') and o['location'] in coverage and o.get('period',end)==end or
                      not debt and o['id'] in replacements and o['status']=='ready' and
                      (not changed_cols or int(o['location'].rsplit('/',1)[1]) in changed_cols))]
        gaps=[o for o in cells[i] if o.get('disclosed_gap') and o['location'] in coverage]
        # A note schedule can have a verified target caption even when every
        # closing amount is explicitly retained as an unverified historical figure.
        note_caption=next((o for o in axes if o['location']==loc and o.get('statement_schedule') and o['reason']=='verified_note_schedule_rollforward'
                           and changed_axis(o,old,end)=='point' and source_refs(builder,[o])),None)
        note_gaps=[o for o in cells[i] if o.get('disclosed_gap') and o['reason']=='verified_note_schedule_rollforward'
                   and o.get('statement_schedule')==note_caption.get('statement_schedule')
                   and PUBLISHED_GAP.fullmatch(o.get('expected') or '') and source_refs(builder,[o])] if note_caption and not debt else []
        roster=next((o for o in caprefs if o['reason']=='loan_roster_balance_period_unconfirmed'),None)
        if roster:
            gaps.append(roster)
        uncovered=coverage-{o['location'] for o in amount_rows}
        raw_dates=periods(title)
        refs=source_refs(builder,[*axes,*amount_rows,*gaps,*note_gaps])
        refs.update(ref for gap in gaps for ref in gap['evidence'])
        refs.update(baseline+'#'+where for where in uncovered)
        refs.update(f'{baseline}#docx/p/{n}' for n,_ in nearby_basis)
        latest=next((o['expected'] for o in axes if o['location']==loc),title)
        date=end if axes and amount_rows and not (uncovered or gaps) else None
        if not axes and not gaps and i not in edited_tables and [(v,k) for v,k,_ in raw_dates]==[(old,'point')]:
            date=old
        uncertain=set(uncovered)
        uncertain.update(o['location'] for o in gaps if o['location'].startswith('docx/t/'))
        labels=list(dict.fromkeys(compact(table['rows'][r][0]) for r in sorted({int(x.split('/')[3]) for x in uncertain})
                                  if compact(table['rows'][r][0])))
        confirmed=[]
        unit=next((m[1] for _,line in nearby_basis if (m:=UNIT.match(line))),'')
        for item in amount_rows if debt and (gaps or uncovered) else ():
            r=int(item['location'].split('/')[3])
            value=item['expected'].strip()
            suffix='%' if item.get('ratio') or item['reason']=='share' else unit
            confirmed.append(compact(table['rows'][r][0])+value+(suffix if suffix and not value.endswith(suffix) else ''))
        axis_rows={int(o['location'].split('/')[3]) for o in axes if o['location'].startswith('docx/t/')}
        printed_dates={(day,kind) for r in axis_rows for cell in table['rows'][r] for day,kind,_ in periods(cell)}
        witnesses={loc:latest,**{o['location']:o['expected'] for o in [*axes,*amount_rows,*note_gaps]}}
        indexed[i]=dict(index=i,title=title,caption=caption['index'],subject=caption_subject(title,issuer),
                        lead=nearby[cut-1] if cut else None,scope=scope,date=date,latest=latest,
                        kinds={changed_axis(o,old,end) for o in axes},partial=bool(gaps or uncovered),unconfirmed=labels,
                        confirmed=list(dict.fromkeys(confirmed)),roster=roster,has_note_gaps=bool(note_gaps),
                        witnesses=witnesses,printed_dates=printed_dates,
                        refs=sorted(refs|{baseline+'#'+where for where in witnesses}))
    return indexed


def last_sentence(text):
    start=max(text.rfind(c) for c in ('。','；',';','！','!','？','?'))+1
    return text[start:]


def original_point(date_text,old):
    """Only one unqualified, explicit date can label an actual closing balance."""
    return bool(DATE.fullmatch(compact(date_text)) and [(d,k) for d,k,_ in periods(date_text)]==[(old,'point')])


def local_date(builder,entry,old,end):
    p=entry['lead']
    partial=entry.get('partial') or entry.get('has_note_gaps')
    if (not partial and (entry['date']!=end or entry['kinds']!={'point'}) or
            not p or p.get('heading_level') is not None or p.get('toc_entry')):
        return None
    issuer=builder.facts.issuer
    if (p.get('entity_section') or {}).get('name',issuer)!=issuer:
        return None
    clause=last_sentence(p['text'].rstrip('。'))
    m=DIRECT.fullmatch(clause)
    if not m or not original_point(m['date'],old):
        return None
    what=compact(m['what']).replace(issuer,'发行人')
    if periods(what) or not header_basis_safe([[p['text']]],issuer,entry['scope']):
        return None
    owner=topic_of(what,issuer)
    target=topic_of(entry['title'],issuer)
    refs=set(entry['refs'])
    if BANK_ONLY.fullmatch(what) and target=='长期借款':
        from .direct_bank_type_balances import identity
        from .direct_component_note import AmbiguousNote
        book=getattr(builder,'debt_source_index',{})
        loans=[x for x in book.get('contracts',[]) if x['kind']=='long']
        if (book.get('scope')!=entry['scope'] or book.get('period')!=end or not book.get('verified',{}).get('long')
                or not book.get('complete_contract_inventory',{}).get('long') or not loans):
            return None
        try:
            for loan in loans:
                identity(loan.get('lender'))
        except AmbiguousNote:
            return None
        refs.update(book['inventory_sources']['long'])
    elif not owner or owner!=target or re.search(r'[，,;；:：]',what) or what.startswith(('担保','其他发行人')):
        return None
    return clause,m['date'],refs


def disclose_dates(builder,p,text,refs):
    from .direct_relationship_disclosures import attached_disclosure
    sources=builder.facts.component_shares
    loc=f"docx/p/{p['index']}"
    refs={*refs,f"{builder.data['baseline_path']}#{loc}"}
    siblings=[op['new'] for op in builder.operations if op['location']==loc and op['kind']=='insert_after']
    found=attached_disclosure(sources,siblings,p,text)
    if found:
        loc=f"docx/p/{found['index']}"
        refs.add(f"{builder.data['baseline_path']}#{loc}")
    builder.add('unchanged' if found else 'ready','referenced_note_conflict',loc,found['text'] if found else p['text'],
                'table_introduction_reporting_period_unconfirmed',new=text,op='insert_after',refs=sorted(refs),
                extra=dict(row_label='表列余额所属期',disclosed_gap=True,gap_summary=text))


def store_change(builder,p,replacements,refs,group):
    loc=f"docx/p/{p['index']}"
    at=[o for o in builder.operations if o['location']==loc and o['kind']=='replace']
    if len(at)>1 or at and at[0].get('field_binding'):
        return
    old=p['text']
    before=at[0]['new'] if at else old
    new=before
    for prior,after in replacements:
        if before.count(prior)!=1 or old.count(prior)!=1:
            return
        new=new.replace(prior,after,1)
    if new==before:
        return
    refs.add(f"{builder.data['baseline_path']}#{loc}")
    if at:
        op=at[0]
        item=next(o for o in builder.obligations if o['id']==op['obligation_id'])
        if not item.get('point_disclosure'):
            return
        op['new']=item['expected']=new
        op['evidence']=item['evidence']=sorted(set(item['evidence'])|refs)
        item['table_introduction']=group
    else:
        builder.add('ready','table_introduction',loc,old,'linked_table_reporting_date',new=new,refs=sorted(refs),
                    extra={'table_introduction':group})
    return True


def primary_group(builder,blocks,position,entries,old,end):
    from .direct_obligations import relabel
    p=blocks[position]
    match=PRIMARY_LEAD.fullmatch(p.get('text','').strip())
    if not match or (p.get('entity_section') or {}).get('name',builder.facts.issuer)!=builder.facts.issuer:
        return
    bound={}
    for block in blocks[position+1:]:
        if 'rows' not in block:
            label=compact(block.get('text',''))
            if (not label or UNIT.match(label) or header_basis_safe([[label]],builder.facts.issuer,
                    'parent' if '母公司' in label else 'consolidated') and '报表' in label and len(label)<48 or
                    any(label.endswith(k) for k in PRIMARY_TYPES) and len(label)<58):
                continue
            break
        entry=entries.get(block['index'])
        if not entry:
            return
        name=next((k for k in PRIMARY_TYPES if entry['subject'] in {s+k for s in ('合并','母公司','')}),None)
        if not name or (entry['scope'],name) in bound:
            return
        bound[entry['scope'],name]=entry
    if not bound or {s for s,_ in bound}!={s for (s,b),e in builder.pairs.items() if (b,e)==(old,end)}:
        return
    for scope in {s for s,_ in bound}:
        if {k for s,k in bound if s==scope} not in ({'资产负债表','利润表','现金流量表'},{'资产负债表','损益表','现金流量表'}):
            return
    if any(entry['date']!=end or entry['kinds']!={PRIMARY_TYPES[k]} for (_,k),entry in bound.items()):
        return
    refs={ref for entry in bound.values() for ref in entry['refs']}
    changes=[]
    for kind in ('point','flow'):
        raw=match[kind]
        stamps=periods(raw)
        if not stamps or len({d for d,_,_ in stamps})!=len(stamps) or not any(d==old and k==kind for d,k,_ in stamps):
            return
        if any(k!=kind for _,k,_ in stamps):
            return
        required={(d,k) for d,k,_ in stamps}
        if any(e['printed_dates']!=required for (_,name),e in bound.items() if PRIMARY_TYPES[name]==kind):
            return
        changes.append((raw,relabel(raw,old,end,kind)))
    store_change(builder,p,changes,refs,dict(tables=[entry['index'] for entry in bound.values()],from_period=old,to_period=end,
                 witnesses={loc:v for e in bound.values() for loc,v in e['witnesses'].items()}))


def mixed_group(builder,blocks,pos,entries,old,end):
    from .direct_obligations import relabel
    p=blocks[pos]
    m=DIRECT.fullmatch(p.get('text','').strip())
    if (not m or not re.fullmatch(r'(?:发行人)?有息债务(?:的)?债务类别',compact(m['what'])) or
            not original_point(m['date'],old) or
            (p.get('entity_section') or {}).get('name',builder.facts.issuer)!=builder.facts.issuer):
        return
    linked=[]
    in_child=False
    for b in blocks[pos+1:]:
        if 'rows' in b:
            e=entries.get(b['index'])
            if not in_child or not e or e['scope']!='consolidated' or not (e.get('partial') or e['date'] in (old,end)):
                return
            linked.append(e)
            in_child=False
        elif b.get('heading_level') is not None:
            if not CHILD.match(b.get('text','')):
                break
            if in_child:
                return
            in_child=True
        elif not in_child and b.get('text','').strip():
            return
    if in_child or not linked:
        return
    refs={r for e in linked for r in e['refs']}
    if all(e['date']==end and not e.get('partial') for e in linked):
        store_change(builder,p,[(m['date'],relabel(m['date'],old,end,'point'))],refs,
                     dict(tables=[e['index'] for e in linked],from_period=old,to_period=end,
                          witnesses={loc:v for e in linked for loc,v in e['witnesses'].items()}))
        return
    by_date=defaultdict(list)
    for e in linked:
        number=CAPTION.match(compact(e['title']))
        label=(number[0]+' ' if number else '')+e['subject']
        by_date[None if e.get('partial') else e['date']].append(label)
    if set(by_date)=={old}:
        return
    parts=[]
    for day,labels in by_date.items():
        parts.append('、'.join(labels)+(f'沿用截至{old}的明细' if day==old else
                     f'列示截至{end}的余额' if day==end else f'逐项按资料列示，归属于{end}的完整余额待核实'))
    text=f'原导语中的{old}为历史披露日。'+'；'.join(parts)+'。'
    if None in by_date:
        disclose_dates(builder,p,text,refs)
    else:
        loc=f"docx/p/{p['index']}"
        refs.add(f"{builder.data['baseline_path']}#{loc}")
        builder.add('ready','table_periods_note',loc,p['text'],'subtables_have_different_reporting_dates',
                    refs=sorted(refs),new=text,op='insert_after',
                    extra={'table_introduction':dict(tables=[e['index'] for e in linked],periods=[e['date'] for e in linked],
                                                     witnesses={loc:v for e in linked for loc,v in e['witnesses'].items()})})


def bind(builder,blocks):
    from .direct_obligations import relabel
    windows={(old,end) for (_,old),end in builder.pairs.items() if old!=end}
    if len(windows)!=1:
        return
    old,end=windows.pop()
    entries=table_index(builder,blocks,old,end)
    for entry in entries.values():
        found=local_date(builder,entry,old,end)
        if found:
            clause,when,refs=found
            if entry['partial'] and not entry['has_note_gaps']:
                if not re.search('借款|贷款|有息债务|有息负债',entry['subject']):
                    continue
                subject=entry['subject']
                unresolved='、'.join(entry['unconfirmed'])+'的金额或占比' if entry['unconfirmed'] else '逐笔借款余额'
                known=('截至'+end+'已核对的表列数为'+'、'.join(entry['confirmed'])+'。') if entry['confirmed'] else ''
                if entry['roster']:
                    known='附注明列的借款主体、贷款机构与合同资料可供核对。'
                text=(f'原导语中的{old}为历史披露日。下表{subject}逐项按所引资料列示。'+known+
                      f'{unresolved}归属于{end}的依据仍待核实；表内标有原期日期的金额仅作历史比较。')
                disclose_dates(builder,entry['lead'],text,refs)
            else:
                changed=store_change(builder,entry['lead'],[(clause,clause.replace(when,relabel(when,old,end,'point'),1))],refs,
                                     dict(tables=[entry['index']],from_period=old,to_period=end,witnesses=entry['witnesses']))
                if changed and entry['has_note_gaps']:
                    disclose_dates(builder,entry['lead'],'下表注明原期的金额仅作历史比较，相关分项的本期数待核实。',refs)
    for pos,p in enumerate(blocks):
        text=p.get('text','')
        if not p.get('toc_entry') and p.get('heading_level') is None and ('如下' in text or '下表' in text):
            if '现金流量表' in text:
                primary_group(builder,blocks,pos,entries,old,end)
            elif '债务类别' in text:
                mixed_group(builder,blocks,pos,entries,old,end)


def verifies(item,stored,op,actual,anchor,reader):
    return (op and item.get('table_introduction') and item.get('table_introduction')==stored.get('table_introduction') and
            item['old']==stored['old']==op['old']==anchor and item['location']==op['location'] and
            op['kind']==('insert_after' if item['kind']=='table_periods_note' else 'replace') and
            actual==op['new']==item['expected']==stored['expected'] and
            set(item['evidence'])==set(stored['evidence'])==set(op['evidence']) and
            all(reader.read(loc)==value for loc,value in item['table_introduction']['witnesses'].items()))
