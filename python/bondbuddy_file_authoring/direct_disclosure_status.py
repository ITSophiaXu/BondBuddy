"""Use a printed disclosure state or a closed residual for an otherwise unresolved table cell."""
import re
from decimal import Decimal

from .direct_closed_statement_details import exact_money
from .direct_component_note import AmbiguousNote,reference,require
from .direct_debt_perimeter import POLICY
from .direct_financial_ratio_schedules import attached_basis,schedule_context
from .direct_note_backed_series import note_item_authority
from .direct_note_schedule_rollforward import actual_sources,header_basis_safe
from .direct_note_table_declarations import attached_note_declarations,qualified
from .direct_receivable_concentration import compatible_rounded_sum
from .direct_source_facts import NOTE_CHAPTER,NOTE_ITEM,UNIT,UNIT_SCALE,amount,compact,label_key,periods
from .direct_statement_schedules import first_tables

AP='其他应付款'
DUE='一年内到期的非流动负债'
COST='财务费用'
INVEST='投资收益'
GROSS='营业毛利润及毛利率'
NOT_STATED='本期附注未单列金额'
NO_MARGIN='不适用（本期营业收入为零）'
DASH={'-','—','–','－'}
FINANCE={'利息支出':1,'减:利息收入':-1,'手续费支出':1}
BASE_DUE={s:1 for s in ('一年内到期的长期借款','一年内到期的应付债券','一年内到期的长期应付款-应付融资租赁款','应付利息')}
OTHER_DUE='一年内到期的其他长期负债'
LOCAL_TERMS=re.compile(r'(?:本表|上表|下表|表内|表中|上述表格|其他(?:财务费用|长期负债|费用|项)?[”’"]?(?:是指|系指|专指|仅|只含|不含))')


def local_declarations(sources,table):
    near=schedule_context(sources,table)
    title=next((n for n,s in reversed(near) if re.match(r'^表\d+',s)),None)
    require(title is not None)
    lines=dict((i,s) for i,s in near if i>=title or POLICY.match(s))
    lines.update(attached_basis(sources,table,through_section=True))
    for step in (-1,1):
        i=table['index']+step
        while i in sources.blocks:
            block=sources.blocks[i]
            line=compact(block.get('text'))
            if ('rows' in block or block.get('heading_level') is not None or
                    re.match(r'^表\d+|第.{1,12}[章节]|^[一二三四五六七八九十]+[、.]',line) and i!=title):
                break
            if len(line)<=150 and LOCAL_TERMS.search(line) and qualified(line):
                raise AmbiguousNote()
            i+=step
    require(not any(qualified(s) for s in lines.values()) and header_basis_safe(
            [[s.rstrip('。；;.')] for s in lines.values()],sources.issuer,'consolidated'))
    return near,lines


def historical_closed(labels,core,residual,cols):
    if set(labels)!=set(core)|{residual,'合计'}:
        return False
    for c in cols:
        values=[]
        for label in [*core,residual]:
            raw=compact(labels[label][c])
            value=amount(raw)
            if label in core and value is None:
                return False
            if value is None and raw not in DASH|{''}:
                return False
            if value is not None:
                values.append(value*core.get(label,1))
        total=amount(labels['合计'][c])
        if total is None or not values or not compatible_rounded_sum(values,total):
            return False
    return bool(cols)


def residual_amount(labels,core,residual,cols,published,total,scale):
    """The target row is the complement of exactly these siblings in a controlled full table."""
    require(historical_closed(labels,core,residual,cols))
    require(core.keys()<=published.keys() and exact_money(abs(total),scale))
    operands={k:amount(published[k]) for k in core}
    require(all(v is not None and exact_money(abs(v),scale) for v in operands.values()))
    if core==FINANCE:
        require(amount(published.get('合计'))==total)
        signed=Decimal(0)
        for label,raw in published.items():
            if label=='合计':continue
            number=amount(raw)
            if number is None:
                require(compact(raw) in DASH|{''})
            else:
                require(exact_money(abs(number),scale))
                signed+=-number if label.startswith('减:') else number
        require(signed==total)
    return (total-sum(core[k]*v for k,v in operands.items()))*scale


def finance_residual(originals,cols,published,scale,meanings,cells,claim):
    remaining=[name for name in published if name not in {*FINANCE,'其他','合计'}]
    split='其他' not in published or any(amount(published[k])!=0 and meanings.get(k)!='zero' for k in remaining)
    operands=['合计',*FINANCE]
    refs=[cells[k] for k in operands]
    net=None
    if not split or historical_closed(originals,FINANCE,'其他',cols):
        net=residual_amount(originals,FINANCE,'其他',cols,published,amount(published['合计']),scale)
    if claim is None:
        return None if split else net
    if net is not None:
        values=[amount(published[k])*scale for k in operands]
        formula=f'{values[0]:,.2f} − {values[1]:,.2f} ＋ {values[2]:,.2f} − {values[3]:,.2f}'
        if not split:
            text=(f'财务费用附注本期金额列中，按合计减利息支出、加利息收入、减手续费支出，'
                  f'“其他”的净额暂算为{net:,.2f}元（{formula}，单位为元）。')
            claim.update(cells=refs,text=text)
            return net
        text=(f'财务费用附注本期金额列中，按原稿分类从合计扣除利息支出、加回利息收入、扣除手续费支出，'
              f'其余项目合计净额为{net:,.2f}元（{formula}，单位为元）。')
    else:
        text='原稿比较列的分类和合计未能逐列核实，本表“其他”的归并范围及本期金额待核实。'
    if remaining:
        text+='附注另列'+'、'.join('“'+k+'”' for k in remaining)+'。'
    if '其他' not in published:
        text+='附注未单列“其他”。'
    else:
        raw=published['其他'].strip()
        printed=amount(raw)
        if printed is not None:
            text+=f'附注“其他”本期栏单列{printed*scale:,.2f}元。'
            refs.append(cells['其他'])
        else:
            text+='附注“其他”本期栏'+(f'列示“{raw}”。' if raw else '为空白。')
            text+='不能据此确定附注“其他”单项金额。'
    claim.update(unallocated=True,residual_proved=net is not None,cells=refs,text=text)
    return None


def note_rows(sources,topic,day,refs,*,source_cells=None):
    matches=[]
    for rel,blocks in sources.notes:
        for pos,b in enumerate(blocks):
            heading=NOTE_ITEM.match(compact(b.get('text')))
            if not heading or label_key(heading[2])!=topic:
                continue
            tables=list(first_tables(blocks,pos))
            if not tables or not any(ref.startswith(f'{rel}#docx/t/{tables[0]["index"]}/') for ref in refs):
                continue
            candidates={}
            meanings={}
            cells={}
            evidence=set()
            scale=None
            for table in tables:
                unit,positions=note_item_authority(blocks,table['index'],topic,sources.issuer,day)
                require(scale in (None,unit))
                scale=unit
                head=[compact(v) for v in table['rows'][0]]
                close='期末余额' if topic in (AP,DUE) else '本期金额'
                require(len(head)==3 and head[0] in ('项目','产生'+topic+'的来源') and head.count(close)==1)
                c=head.index(close)
                kind='point' if topic in (AP,DUE) else 'flow'
                attached,legend=attached_note_declarations(blocks,[table],sources.issuer,day,kind,scale)
                positions=[*positions,*attached]
                evidence.update(f'{rel}#docx/p/{i}' for i in positions)
                colref=reference(rel,table,0,c,True)
                require(colref in refs)
                evidence.add(colref)
                for r,row in enumerate(table['rows'][1:],1):
                    name=compact(row[0])
                    src={reference(rel,table,r,j) for j in (0,c)}
                    require(len(row)==3 and name and name not in candidates and src<=refs)
                    candidates[name]=row[c]
                    cells[name]=reference(rel,table,r,c)
                    printed=compact(row[c])
                    marker='blank' if not printed else 'dash' if printed in DASH else None
                    if marker in legend:
                        meanings[name]=legend[marker]
                    evidence.update(src)
            require(list(candidates)[-1]=='合计')
            matches.append((candidates,scale,evidence,meanings,cells))
    require(len(matches)==1)
    candidates,scale,evidence,meanings,cells=matches[0]
    if source_cells is not None:
        source_cells.update(cells)
    return candidates,scale,evidence,meanings


def replacement(sources,table,r,c,topic,day,old_day,refs,*,allow_undated_due=False,period_claim=None):
    rows=table['rows']
    label=compact(rows[r][0])
    require((topic!=COST or label=='其他') and (topic!=DUE or label==OTHER_DUE)
            and (topic!=AP or label in ('应付利息','应付股利')))
    near,visible=local_declarations(sources,table)
    refs.update(sources.para(i) for i in visible)
    if topic==GROSS:
        from .direct_segment_note import verified_rows
        require(r>1 and compact(rows[1][c])=='毛利率')
        linked,proof=verified_rows(sources,day,[row[0] for row in rows[2:-1]])
        member=linked[r-2][0]
        require(member and member[0]==0 and proof and proof<=refs)
        return NO_MARGIN
    cells={}
    published,scale,evidence,meanings=note_rows(sources,topic,day,refs,source_cells=cells)
    actual_sources(sources,evidence|{ref for ref in refs if '#xlsx/' in ref})
    refs.update(evidence)
    if topic==INVEST and compact(published.get(label)) in DASH and period_claim is not None:
        legend={'zero':'图例说明该符号表示零','not_applicable':'图例说明该符号表示不适用',
                'not_disclosed':'图例说明该符号表示未单独列示'}.get(meanings.get(label),'缺少可确定其金额含义的图例')
        period_claim.update(cells=[cells[label]],text=f'{topic}附注中，“{label}”本期金额原列“{published[label].strip()}”，{legend}。')
    if label in meanings and topic in (AP,INVEST):
        require(meanings[label]!='unknown')
        require(topic!=AP or compact(published[label])=='')
        require(topic!=INVEST or compact(published[label]) in DASH)
        if meanings[label]=='zero':
            from .direct_obligations import shown
            return shown(dict(value=0,unit='元'),'元',rows[r][c])
        return '不适用' if meanings[label]=='not_applicable' else NOT_STATED
    if topic==AP:
        require(label in published and compact(published[label])=='')
        return NOT_STATED
    if topic==INVEST:
        require(label in published and compact(published[label]) in DASH)
        return published[label].strip()
    originals={compact(row[0]):row for row in rows[1:]}
    require(all(s=='zero' for s in meanings.values()))
    require(len(originals)==len(rows)-1 and len([n for n,s in near if UNIT.search(s)])==1)
    unit=next(UNIT.search(s)[1] for _,s in near if UNIT.search(s))
    require(amount(published['合计']) is not None)
    if topic==COST:
        require(label=='其他' and set(FINANCE)<=published.keys())
        cols=[j for j,h in enumerate(rows[0]) if periods(h)]
        net=finance_residual(originals,cols,published,scale,meanings,cells,period_claim)
    else:
        from .direct_liability_notes import hierarchy
        require(topic==DUE and label==OTHER_DUE)
        parents,_=hierarchy(originals)
        actual,_=hierarchy(published)
        require(set(actual)==set(BASE_DUE) and set(parents)==set(BASE_DUE)|{label})
        require([(v,k) for v,k,_ in periods(rows[0][c])]==[(old_day,'point')])
        net=residual_amount({k:originals[k] for k in [*parents,'合计']},BASE_DUE,label,[c],published,amount(published['合计']),scale)
        require(net==0)
        if not allow_undated_due:
            from .direct_note_period_limits import source_columns
            columns=source_columns(sources,day)
            require(not any((f:=columns.get(src)) and f.topic==DUE and (f.row in BASE_DUE or f.row=='合计')
                            for src in evidence))
    for rr in range(1,len(rows)):
        refs.update(sources.cell(table,rr,j) for j in range(len(rows[rr])))
    if net is None:
        return None
    from .direct_obligations import shown
    return shown(dict(value=net,unit='元'),unit,rows[r][c])


def bind(builder):
    sources=builder.facts.component_shares
    by_id={o['id']:o for o in builder.obligations}
    resolved=set()
    for op in list(builder.operations):
        bound=op.get('field_binding',{})
        item=by_id[op['obligation_id']]
        topic=item.get('statement_schedule')
        if bound.get('kind')!='historical_gap' or topic not in (AP,INVEST,COST,DUE,GROSS):
            continue
        old_day=bound['period']
        day=builder.pairs.get(('consolidated',old_day))
        if not day:
            continue
        _,kind,index,row,col=op['location'].split('/')
        if kind!='t':continue
        table=sources.blocks[int(index)]
        r=int(row)
        logical=[c for c,physical in enumerate(table['coords'][r]) if physical==int(col)]
        if len(logical)!=1:continue
        refs=set(item['evidence'])
        period_claim={}
        try:
            new=replacement(sources,table,r,logical[0],topic,day,old_day,refs,period_claim=period_claim)
        except AmbiguousNote:
            new=None
        if period_claim:
            from .direct_asset_note_disclosures import disclose_source_period
            from .direct_note_period_limits import caption_anchor,independent_source,source_columns
            markers=topic==INVEST
            columns=source_columns(sources,day,markers_only=markers)
            affected=[ref for ref in period_claim['cells'] if ref in columns]
            subject='上述附注数据'
            if not markers:
                unresolved=[]
                for ref in affected:
                    witness=independent_source(builder.facts,columns[ref],day)
                    if witness:
                        refs.add(witness)
                    else:
                        unresolved.append(ref)
                affected=unresolved
                residual='其余项目合计净额' if period_claim.get('unallocated') else '其他净额'
                subject='、'.join(columns[ref].row for ref in affected)
                if period_claim.get('residual_proved',True):
                    subject+='及据此暂算的'+residual
            if affected:
                anchor,_=caption_anchor(sources,table)
                if anchor and None not in refs:
                    disclose_source_period(builder,anchor,day,affected,period_claim['text'],refs,
                                           compact(table['rows'][r][0]),statement_can_date_fields=False,
                                           markers_only=markers,reason='income_disclosure_period_unverified',pending_subject=subject)
                continue
            if period_claim.get('unallocated'):
                from .direct_financing_terms import publish
                anchor,_=caption_anchor(sources,table)
                if anchor and None not in refs:
                    publish(builder,sources,anchor,compact(table['rows'][r][0]),'finance_residual_component_scope',
                            day,period_claim['text'],refs)
                continue
        if new is None:
            continue
        if None in refs:continue
        evidence=sorted(refs)
        item.update(expected=new,evidence=evidence,reason='verified_current_disclosure_state',disclosed_gap=False)
        if new==op['old']:
            item['status']='unchanged'
            builder.operations.remove(op)
        else:
            op.update(new=new,evidence=evidence,field_binding=dict(kind='verified_disclosure_state',old=op['old'],new=new))
        resolved.add(item['id'])
    builder.limits[:]=[v for v in builder.limits if v.get('obligation_id') not in resolved]
