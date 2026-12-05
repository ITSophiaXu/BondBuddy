"""Reconcile reporting-period scope and related parties without rewriting historical terms."""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
import re

from .direct_component_note import AmbiguousNote, cent, cover_refs, reference, require
from .direct_note_backed_series import note_item_authority
from .direct_note_schedule_rollforward import actual_sources
from .direct_note_table_declarations import attached_note_declarations
from . import direct_related_payable_aging as aging
from .direct_source_facts import DATE, NOTE_ITEM, UNIT_SCALE, amount, compact, periods


PERIMETER=re.compile(r'(?:截至|截止至?)(?P<day>'+DATE.pattern+r')[,，]?(?:本公司|本集团|发行人)将'
    r'(?P<names>.+?)(?:等|共计|共)(?P<count>\d+)家子公司纳入合并范围[。.]?')
ORG=r'[\u3400-\u9fffA-Za-z0-9（）()·-]{2,100}'
LEGAL=re.compile(ORG+r'(?:公司|厂|中心|办公室|委员会|合伙企业(?:\([^()]+\))?)$')
SCOPE_ANCHOR=re.compile(r'^(?:发行人|本公司)(?:纳入合并(?:财务)?报表范围内的|合并范围内的)(?:二级|直接控股的?)子公司')
SUMMARY=re.compile(r'^(?:截至|截止)(?:本募集说明书|本报告)(?:出具|签署)(?:之日|日),'
    r'(?P<share>'+ORG+r')持有(?:本公司|公司|发行人)[\d.]+%股份?,为发行人控股股东,'
    r'(?P<ultimate>'+ORG+r')为发行人实际控制人[。.]')
LINKS={'控股股东':re.compile(r'^发行人的?控股股东为('+ORG+r')[。.]'),
       '实际控制人':re.compile(r'^(?:截至(?:本募集说明书|本报告)(?:签署|出具)(?:之日|日),)?发行人的?实际控制人为('+ORG+r')[。.]')}
PREPAY_RE=re.compile(r'^(?:\d+[、.])?按预付对象归集的期末余额前[五十百\d]+名的预付款(?:项)?情况[:：]?$')
RELATION_RE=re.compile(r'^(?:\d+[、.])?对(合营|联营)企业投资明细(?:情况)?[:：]?$')
RULES={'consolidated_perimeter':r'更新[^。；;]*合并范围|合并范围[^。；;]*全量更新',
       'issuer_control_conflict':r'保留相互冲突的值、版本、时点和来源',
       'related_prepayment':r'按附注和专项台账核对关系、金额、期限及口径'}


def excerpts(builder,reason):
    return [r for r in builder.knowledge if any(re.search(RULES[reason],c) and not re.search('不必|不要|无需|不得|不更新|不保留|不按',c)
            for c in re.split('[。；;]',compact(r['text'])))]


def p_ref(rel,pos):
    return f'{rel}#docx/p/{pos}'


def column(row,pattern):
    hits=[c for c,name in enumerate(row) if re.fullmatch(pattern,compact(name))]
    require(len(hits)==1)
    return hits[0]


def primary(sources,topic,day):
    fact=sources.principal(topic,day)
    require(fact and fact['unit'] in UNIT_SCALE)
    return Decimal(fact['value'])*UNIT_SCALE[fact['unit']],{fact['source'],*fact.get('issuer_statement_evidence',())}


def table_authority(sources,rel,blocks,table,topic,day):
    scale,places=note_item_authority(blocks,table['index'],topic,sources.issuer,day)
    extra,_=attached_note_declarations(blocks,[table],sources.issuer,day,'point',scale)
    return scale,{p_ref(rel,n) for n in [*places,*extra]}


def table_caption(blocks,table,matcher):
    for b in reversed(blocks):
        if b['index']>=table['index']:
            continue
        if 'rows' in b:
            if matcher==RELATION_RE and compact(b['rows'][0][0])=='被投资单位' or matcher==PREPAY_RE and compact(b['rows'][0][0])=='单位名称':
                continue
            break
        line=compact(b.get('text',''))
        if not line or line in ('续表:','续表','(续)'):
            continue
        match=matcher.fullmatch(line)
        return (b['index'],match) if match else (None,None)
    return None,None


def note_perimeters(notes,issuer,day):
    claims=[]
    for rel,blocks,cover in notes:
        for b in blocks:
            m=PERIMETER.fullmatch(compact(b.get('text','')).replace(issuer+'将','发行人将',1))
            if not m or [(d,k) for d,k,_ in periods(m['day'])]!=[(day,'point')]:
                continue
            names=tuple(m['names'].split('、'))
            earlier=[x for x in blocks if x['index']<b['index'] and compact(x.get('text',''))]
            heading=earlier[-1] if earlier else None
            chapter=next((compact(x['text']) for x in reversed(earlier) if re.match(r'^[一二三四五六七八九十]+、',compact(x['text']))),'')
            if (not heading or '合并财务报表范围' not in compact(heading['text'])
                    or not re.fullmatch(r'[一二三四五六七八九十]+、(?:公司|发行人)基本情况',chapter)
                    or not re.fullmatch(r'(?:\([一二三四五六七八九十]+\)|[一二三四五六七八九十]+、)?合并财务报表范围',compact(heading['text']))
                    or len(set(names))!=len(names) or len(names)!=int(m['count']) or not all(LEGAL.fullmatch(n) for n in names)):
                continue
            claims.append((names,{p_ref(rel,n) for n in [*cover,heading['index'],b['index']]}))
    require(claims and len({frozenset(names) for names,_ in claims})==1)
    names=claims[0][0]
    return f'发行人合并财务报表附注列示，{day}纳入合并范围的子公司共{len(names)}家，分别为'+ '、'.join(names)+'。',set.union(*(refs for _,refs in claims))


def paid_capital(sources,notes,day):
    claimed=[]
    for rel,blocks,_ in notes:
        rows=[]
        refs=set()
        totals=[]
        headings=None
        outstanding=None
        previous=None
        for b in blocks:
            data=b.get('rows',[])
            if not data or compact(data[0][0]) not in ('投资者名称','投资人名称','股东名称'):
                continue
            try:
                scale,places=table_authority(sources,rel,blocks,b,'实收资本',day)
            except AmbiguousNote:
                continue
            head=list(map(compact,data[0]))
            if headings is not None:
                require(headings==head)
            headings=head
            opening=column(head,r'(?:年初|期初)余额投资金额')
            end=column(head,r'期末余额投资金额')
            rate=column(head,r'期末余额所占比例\(%\)')
            refs.update(places)
            refs.update(reference(rel,b,0,c,True) for c in (0,opening,end,rate))
            for ri,row in enumerate(data[1:],1):
                name=compact(row[0])
                require(name and len(row)>max(opening,end,rate))
                if outstanding:
                    old_name,values=outstanding
                    require(ri==1 and previous is not None and all('rows' not in q and
                            compact(q.get('text','')) in ('','续表','续表:','(续)') for q in blocks if previous<q['index']<b['index']))
                    require(not any(compact(v) for v in row[1:]) and old_name.count('(')==old_name.count(')')+1
                            and name.count(')')==name.count('(')+1 and LEGAL.fullmatch(old_name+name))
                    rows.append((old_name+name,values))
                    refs.add(reference(rel,b,ri,0))
                    outstanding=None
                    continue
                vals=tuple(amount(row[c]) for c in (opening,end,rate))
                require(None not in vals)
                normalized=(vals[0]*scale,vals[1]*scale,vals[2])
                refs.update(reference(rel,b,ri,c) for c in (0,opening,end,rate))
                if name in ('合计','总计'):
                    totals.append(normalized)
                elif LEGAL.fullmatch(name) and name.count('(')==name.count(')'):
                    rows.append((name,normalized))
                else:
                    require(ri==len(data)-1 and name.count('(')==name.count(')')+1)
                    outstanding=(name,normalized)
            previous=b['index']
        if not rows:
            continue
        require(not outstanding and len(totals)==1 and len({name for name,_ in rows})==len(rows))
        total=totals[0]
        require(total==tuple(sum(v[i] for _,v in rows) for i in range(3)) and total[1]>0 and total[2]==100)
        require(all(v[1]>=0 and cent(v[1]*100/total[1])==v[2] for _,v in rows))
        for expected,when in [(total[1],day),(total[0],str(date.fromisoformat(day).year-1)+'-12-31')]:
            value,proof=primary(sources,'实收资本',when)
            require(value==expected)
            refs.update(proof)
        actual_sources(sources,refs)
        claimed.append((tuple(sorted((n,v[1],v[2]) for n,v in rows)),refs))
    require(claimed and len({v for v,_ in claimed})==1)
    value='、'.join(f'{name}实收{money:,.2f}元、占{rate:.2f}%' for name,money,rate in claimed[0][0])
    return f'截至{day}，发行人财务报表附注列示直接投资人及实收资本，{value}。',set.union(*(refs for _,refs in claimed))


def related_names(sources,rel,blocks,day):
    found=defaultdict(list)
    for b in blocks:
        rows=b.get('rows',[])
        if not rows or compact(rows[0][0])!='被投资单位':
            continue
        pos,match=table_caption(blocks,b,RELATION_RE)
        if not match:
            continue
        try:
            _,refs=table_authority(sources,rel,blocks,b,'长期股权投资',day)
            end=column(rows[0],r'期末余额')
        except AmbiguousNote:
            continue
        for ri,row in enumerate(rows[1:],1):
            name=compact(row[0])
            if LEGAL.fullmatch(name) and len(row)>end and amount(row[end]) is not None:
                found[name].append((match[1],{*refs,p_ref(rel,pos),reference(rel,b,0,0,True),reference(rel,b,0,end,True),
                                              reference(rel,b,ri,0),reference(rel,b,ri,end)}))
    return found


def aged_total(sources,rel,blocks,rank,day):
    current,current_refs=primary(sources,'预付款项',day)
    prior,prior_refs=primary(sources,'预付款项',str(date.fromisoformat(day).year-1)+'-12-31')
    matches=[]
    for b in blocks:
        if b['index']>=rank['index']:
            break
        rows=b.get('rows',[])
        if not rows or compact(rows[0][0])!='账龄':
            continue
        try:
            scale,refs=table_authority(sources,rel,blocks,b,'预付款项',day)
            close=column(rows[0],r'期末余额')
            open_=column(rows[0],r'(?:年初|期初)余额')
            require(compact(rows[-1][0]) in ('合计','总计'))
            last=len(rows)-1
            require(all(amount(rows[last][c]) is not None and amount(rows[last][c])*scale==v for c,v in ((close,current),(open_,prior))))
            refs.update(reference(rel,b,i,c,i==0) for i in (0,last) for c in (0,close,open_))
            matches.append(refs)
        except AmbiguousNote:
            continue
    require(len(matches)==1 and current>0)
    return current,matches[0]|current_refs|prior_refs


def current_prepayments(sources,notes,day,names):
    result=defaultdict(list)
    for rel,blocks,_ in notes:
        relations=related_names(sources,rel,blocks,day)
        for b in blocks:
            rows=b.get('rows',[])
            if not rows or compact(rows[0][0])!='单位名称':
                continue
            pos,match=table_caption(blocks,b,PREPAY_RE)
            if not match:
                continue
            try:
                scale,refs=table_authority(sources,rel,blocks,b,'预付款项',day)
                total,proof=aged_total(sources,rel,blocks,b,day)
                value=column(rows[0],r'(?:预付)?金额|期末余额')
                rate=column(rows[0],r'占预付款项总额的比例\(%\)')
            except AmbiguousNote:
                continue
            for ri,row in enumerate(rows[1:],1):
                name=compact(row[0])
                if name not in names or len(relations[name])!=1 or len(row)<=max(value,rate):
                    continue
                money,percentage=amount(row[value]),amount(row[rate])
                if money is None or money<=0 or percentage is None or not 0<percentage<=100 or cent(money*scale*100/total)!=percentage:
                    continue
                relation,r_refs=relations[name][0]
                local=refs|proof|r_refs|{p_ref(rel,pos)}
                local.update(reference(rel,b,i,c,i==0) for i in (0,ri) for c in (0,value,rate))
                actual_sources(sources,local)
                result[name].append(((relation,money*scale,percentage),local))
    return result


def attached_disclosure(sources,allowed,anchor,text):
    """Only already-authorized sibling insertions at this same paragraph can precede the disclosure."""
    siblings=Counter(allowed)
    index=anchor['index']+1
    while block:=sources.blocks.get(index):
        body=block.get('text')
        if block.get('heading_level') is not None or block.get('toc_entry') or 'rows' in block:
            break
        if body==text:
            return block
        if not body or not siblings[body]:
            break
        siblings[body]-=1
        index+=1


def bind(builder,blocks):
    days=builder.targets.get('consolidated')
    if not days:
        return
    day=max(days)
    sources=builder.facts.component_shares
    notes=[(rel,bb,cover) for rel,bb in sources.notes if (cover:=cover_refs(bb,sources.issuer,day))]
    from .direct_consolidation_changes import bind_period_changes
    bind_period_changes(builder,blocks,notes)
    if not notes:
        return
    pending=[]
    def add(reason,anchor,text,refs,rules,qualify=False,summary=None,row_label=None):
        if not rules:
            return
        pending.append((reason,anchor,text,refs,rules,qualify,summary,row_label or reason))
    titles={}
    previous={}
    section=''
    last=''
    for b in blocks:
        line=compact(b.get('text',''))
        if m:=re.fullmatch(r'第[一二三四五六七八九十]+节([^。\d]{2,45})',line):
            section=m[1]
        titles[b['index']]=section
        previous[b['index']]=last
        if line or 'rows' in b:
            last=line
    lines=[(b,compact(b.get('text',''))) for b in blocks if 'text' in b]
    from . import direct_investee_note_disclosures as investees
    roster_rules=investees.cited_rules(builder,'P00175')
    related_rules=investees.cited_rules(builder,'P00206')
    payable_rules=related_rules+excerpts(builder,'related_prepayment') if related_rules else []
    members=investees.associates(sources,notes,day) if roster_rules or payable_rules else {}
    if roster_rules:
        for anchor,name,text,proof in investees.identity_disclosures(sources,blocks,titles,members,day,builder):
            add('investee_register_identity',anchor,text,proof,roster_rules,True,text,'参股名录:'+name)
    rules=excerpts(builder,'consolidated_perimeter')
    anchors=[b for b,line in lines if SCOPE_ANCHOR.match(line) and titles[b['index']] in
             ('财务会计信息','发行人主要财务情况','发行人财务会计信息') and '财务报表合并范围' in previous[b['index']]]
    if rules and len(anchors)==1:
        try:
            text,refs=note_perimeters(notes,sources.issuer,day)
            add('consolidated_perimeter',anchors[0],text,refs,rules)
        except AmbiguousNote:
            pass
    rules=excerpts(builder,'issuer_control_conflict')
    issuer_lines=[(b,line) for b,line in lines if titles[b['index']]=='发行人基本情况']
    specific=[(b,m) for b,line in issuer_lines if (m:=SUMMARY.match(line))]
    links=defaultdict(list)
    for b,line in issuer_lines:
        if '参见' not in line or '发行人股权结构、实际控制人情况' not in line:
            continue
        for role,pattern in LINKS.items():
            if m:=pattern.match(line):
                links[role].append((b,m[1]))
    if rules and len(specific)==1 and all(len(links[role])==1 for role in LINKS):
        peer,m=specific[0]
        reasons=[]
        refs={sources.para(peer['index'])}
        for role,field in (('控股股东','share'),('实际控制人','ultimate')):
            block,name=links[role][0]
            if name!=m[field]:
                reasons.append(f'{role}在关联方章节列为{name}，其所引用的发行人股权章节列为{m[field]}')
                refs.add(sources.para(block['index']))
        if reasons:
            text='原稿存在交叉引用差异。'+'。'.join(reasons)+'。上述控制关系及签署日有效口径待核实。'
            try:
                evidence,proof=paid_capital(sources,notes,day)
                text+=' '+evidence
                refs.update(proof)
            except AmbiguousNote:
                pass
            add('issuer_control_conflict',links['实际控制人'][0][0],text,refs,rules,True)
    rules=excerpts(builder,'related_prepayment')
    for t in (b for b in blocks if rules and b.get('rows')):
        rows=t['rows']
        header=list(map(compact,rows[0]))
        if (titles[t['index']]!='发行人基本情况' or header[:3]!=['核算科目','公司名称','与发行人间的关系']
                or len(header)<4 or any(day in {d for d,_,_ in periods(h)} for h in header[3:])):
            continue
        previous=[]
        for b in reversed(blocks):
            if b['index']>=t['index']:
                continue
            if 'rows' in b:
                break
            line=compact(b.get('text',''))
            if line:
                previous.append((b,line))
            if re.match(r'^报告期内,发行人与关联方交易活动明细如下',line) or b.get('heading_level') is not None:
                break
        anchors=[b for b,line in previous if re.match(r'^报告期内,发行人与关联方交易活动明细如下',line)]
        if len(anchors)!=1:
            continue
        between=list(reversed(previous[:-1]))
        captions=[i for i,(_,line) in enumerate(between) if re.fullmatch(r'(?:表\d+(?:[-.－]\d+)*)?发行人关联交易明细(?:表)?',line)]
        if len(captions)!=1 or any(not re.fullmatch(r'单位[:：]?(?:人民币)?(?:亿元|万元|千元|元)',line)
                                  for _,line in between[captions[0]+1:]):
            continue
        start=len(pending)
        if payable_rules:
            for name,text,refs in investees.payable_disclosures(sources,notes,day,members):
                proof=refs|{sources.para(anchors[0]['index']),reference(sources.base,t,0,0,True)}
                add('source_related_payable',anchors[0],text,proof,payable_rules,True,text,'应付账款:'+name)
        names={compact(r[1]) for r in rows[1:] if len(r)>=3 and compact(r[0]) in ('预付账款','预付款项') and LEGAL.fullmatch(compact(r[1]))}
        try:
            payments=current_prepayments(sources,notes,day,names)
        except AmbiguousNote:
            payments={}
        messages=[]
        evidence=set()
        from .direct_note_period_limits import source_columns
        columns=source_columns(sources,day) if payments else {}
        uncertain=False
        for name,items in sorted(payments.items()):
            if len({v for v,_ in items})!=1:
                continue
            relation,money,rate=items[0][0]
            messages.append(f'{relation}企业{name}的期末预付款余额为{money:,.2f}元，占合并预付款项总额的{rate:.2f}%')
            local=set.union(*(refs for _,refs in items))
            uncertain=uncertain or any(ref in columns and columns[ref].row==name and columns[ref].axis=='期末'
                                       for ref in local)
            evidence.update(local)
            for ri,row in enumerate(rows[1:],1):
                if len(row)>1 and compact(row[1])==name and compact(row[0]) in ('预付账款','预付款项'):
                    evidence.update(reference(sources.base,t,i,c,i==0) for i in (0,ri) for c in (0,1,2))
        if messages:
            intro='发行人财务报表附注的预付对象明细表列示，' if uncertain else f'截至{day}，发行人财务报表附注显示，'
            text=intro+'。'.join(messages)+'。'
            if uncertain:
                text+=f'上述单户余额及占比的列报时点与截至{day}的目标期末尚待核对。'
            add('related_prepayment',anchors[0],text,evidence,rules,uncertain,text if uncertain else None)
        old_rows=defaultdict(list)
        for r,row in enumerate(rows[1:],1):
            if len(row)>=3 and compact(row[0])==aging.ACCOUNT and LEGAL.fullmatch(compact(row[1])):
                old_rows[compact(row[1])].append(r)
        aged_entries=aging.qualified_entries(sources,notes,day,old_rows) if old_rows else {}
        for name,entries in sorted(aged_entries.items()):
            if len({v for v,_ in entries})!=1 or len(old_rows[name])!=1:
                continue
            (title,value,age,reason,dated),_=entries[0]
            row,=old_rows[name]
            refs={reference(sources.base,t,r,c,r==0) for r in (0,row) for c in (0,1,2)}
            refs.update(set.union(*(w for _,w in entries)))
            basis=f'截至{day}，' if dated else ''
            missing='' if dated else '该笔款项的余额时点及'
            qualification=f'{missing}截至{day}发行人对{name}的其他应付款全户余额待核实。'
            text=(f'发行人财务报表附注《{title}》列示，{basis}原关联往来表所列{name}的一笔余额为{value:,.2f}元，'
                  f'账龄{age}，“未偿还或结转的原因”栏列为“{reason}”。'+qualification)
            add('related_payable_aging',anchors[0],text,refs,rules,True,text,'其他应付款:'+name)
        loc=f'docx/p/{anchors[0]["index"]}'
        allowed=Counter(op['new'] for op in builder.operations if op['location']==loc and op['kind']=='insert_after')
        allowed.update(entry[2] for entry in pending[start:])
        if Counter(b['text'] for b,_ in between[:captions[0]])-allowed:
            del pending[start:]
    conflict_rules=excerpts(builder,'issuer_control_conflict')
    if conflict_rules:
        for anchor,text,refs,summary in aging.retained_schedules(builder,blocks,notes,day,titles):
            add('aged_payable_table_period',anchor,text,refs,conflict_rules,True,summary)
    siblings=defaultdict(Counter)
    for op in builder.operations:
        if op['kind']=='insert_after':
            siblings[op['location']][op['new']]+=1
    for _,anchor,text,*_ in pending:
        siblings[f'docx/p/{anchor["index"]}'][text]+=1
    for reason,anchor,text,refs,rules,qualify,summary,row_label in pending:
        existing=attached_disclosure(sources,siblings[f'docx/p/{anchor["index"]}'],anchor,text)
        at=existing or anchor
        extra=dict(row_label=row_label,disclosed_gap=qualify)
        if summary:
            extra['gap_summary']=summary
        kind='referenced_note_conflict' if reason=='aged_payable_table_period' else 'issuer_relationship_disclosure'
        builder.add('unchanged' if existing else 'ready',kind,f'docx/p/{at["index"]}',at['text'],reason,
                    refs=sorted(refs|{sources.para(at['index']),sources.para(anchor['index'])}),rules=rules,op='insert_after',
                    new=text,extra=extra)
