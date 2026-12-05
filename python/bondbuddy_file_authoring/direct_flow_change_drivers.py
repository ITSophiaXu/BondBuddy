"""Reconcile the disclosed components of a change before explaining its direction."""
import re
from .direct_balance_change_coverage import direct_business_cause
from .direct_component_note import AmbiguousNote, cent, cover_refs, require
from .direct_financial_metric_ebitda import OPERATING, note_cells, schedules
from .direct_flow_changes import CASH_SECTIONS, change
from .direct_note_backed_series import note_item_authority
from .direct_note_schedule_rollforward import actual_sources
from .direct_note_table_declarations import attached_note_declarations
from .direct_source_facts import NOTE_CHAPTER, NOTE_ITEM, compact, label_key, periods
from .direct_statement_schedules import note_members


PROFIT_BRIDGES={
    '营业利润':(('营业总收入',1),('营业总成本',-1),('其他收益',1),('投资收益',1),('净敞口套期收益',1),
             ('公允价值变动收益',1),('信用减值损失',1),('资产减值损失',1),('资产处置收益',1)),
    '利润总额':(('营业利润',1),('营业外收入',1),('营业外支出',-1)),
    '净利润':(('利润总额',1),('所得税费用',-1)),
    '综合收益总额':(('净利润',1),('其他综合收益的税后净额',1)),
    '归属于母公司所有者的综合收益总额':(('归属于母公司所有者的净利润',1),('归属于母公司所有者的其他综合收益的税后净额',1)),
    '归属于少数股东的综合收益总额':(('少数股东损益',1),('归属于少数股东的其他综合收益的税后净额',1)),
    '少数股东损益':(('净利润',1),('归属于母公司所有者的净利润',-1)),
    '持续经营净利润':(('净利润',1),('终止经营净利润',-1)),
}
for activity in CASH_SECTIONS:
    PROFIT_BRIDGES[activity+'产生的现金流量净额']=((activity+'现金流入小计',1),(activity+'现金流出小计',-1))
PROFIT_BRIDGES['现金及现金等价物净增加额']=tuple((a+'产生的现金流量净额',1) for a in CASH_SECTIONS)+(
    ('汇率变动对现金及现金等价物的影响',1),)


def describe_components(names,pairs):
    return '、'.join(name+change(pairs[name].now,pairs[name].before) for name in names
                    if pairs[name].now!=pairs[name].before)


def subtotal_bridge(key,pairs):
    target=pairs[key]
    parts=PROFIT_BRIDGES.get(key)
    if not parts and key.endswith(('现金流入小计','现金流出小计')) and target.section in CASH_SECTIONS:
        action='收到' if key.endswith('流入小计') else '支付'
        parts=tuple((name,1) for name,x in pairs.items() if x.section==target.section and
                    (action in name or action=='收到' and '收回的现金' in name) and not name.startswith('其中'))
    if not parts:
        return '',set()
    selected=[(name,sign) for name,sign in parts if name in pairs and pairs[name].source==target.source]
    if not selected:
        return '',set()
    closes=all(sum(sign*getattr(pairs[n],field) for n,sign in selected)==getattr(target,field)
               for field in ('now','before'))
    names=sorted((n for n,_ in selected),key=lambda n:abs(pairs[n].now-pairs[n].before),reverse=True)
    if not closes:
        names=names[:3]
    text=describe_components(names,pairs)
    if not text:
        return '',set()
    prefix='两期报表金额均可勾稽。相关构成中，' if closes else '同表已分别列示两期金额的构成中，'
    return prefix+text+'。',set.union(set(),*(set(pairs[n].refs) for n in names))


def note_explanation(sources,key,end,pair):
    candidates=[]
    for rel,blocks in sources.notes:
        for i,b in enumerate(blocks):
            item=NOTE_ITEM.match(compact(b.get('text')))
            if item and label_key(item[2])==key:
                candidates.append((rel,blocks,i))
    require(len(candidates)==1)
    rel,blocks,i=candidates[0]
    require(cover_refs(blocks,sources.issuer,end))
    current,refs,previous=note_members(sources,key,end,pair.now)
    require(current and refs)
    table_ids={int(r.split('#docx/t/')[1].split('/')[0]) for r in refs if r.startswith(rel+'#docx/t/')}
    require(table_ids)
    for table in (b for b in blocks if b['index'] in table_ids):
        scale,_=note_item_authority(blocks,table['index'],key,sources.issuer,end)
        positions,_=attached_note_declarations(blocks,[table],sources.issuer,end,'flow',scale)
        refs.update(f'{rel}#docx/p/{j}' for j in positions)
    actual_sources(sources,refs)
    entries=[]
    for label,a in current.items():
        b=previous.get(label)
        if a==b:
            continue
        if a is None:
            detail=f'{label}上年同期列示{b:,.2f}元，本期未单列金额'
        elif b is None:
            detail=f'{label}本期列示{a:,.2f}元，上年同期未单列金额'
        else:
            detail=label+change(a,b)
        size=abs((a or 0)-(b or 0))
        entries.append((size,detail))
    # State the largest line movements as composition. An unprinted cell stays unprinted.
    entries.sort(reverse=True)
    components='按两期附注明细，'+'，'.join(v for _,v in entries[:3])+'。' if entries else ''
    if components:
        from .direct_note_period_limits import comparative_caveat
        qualifier,period_refs=comparative_caveat(sources,key,refs,end)
        if qualifier:
            components=components.replace('按两期附注明细','按附注两列金额').replace('上年同期','比较栏')+qualifier
            refs.update(period_refs)
    return components,refs


def documented_reason(sources,key,topic,end,pair):
    from .direct_parent_flow_analysis import withdrawn_reason
    reasons={}
    titles={key} if topic=='income' else {key,'现金流量表补充资料','现金流量表项目'}
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover or not any(k=='flow' and d==end for b in blocks if b['index'] in cover
                                for d,k,_ in periods(b.get('text'))):
            continue
        section=None
        for b in blocks:
            line=compact(b.get('text'))
            if re.match('^(?:附录|示例|附表样本|附件)',line):
                break
            if NOTE_CHAPTER.match(line):
                section=None
            elif title:=NOTE_ITEM.match(line):
                section=label_key(title[2])
            if section not in titles:
                continue
            if withdrawn_reason(line,key):
                return '',set()
            cause=direct_business_cause(line,key,end,sources.issuer,pair.now-pair.before,dated_note=True,flow=True)
            if cause:
                try:
                    _,positions=note_item_authority(blocks,b['index'],section,sources.issuer,end)
                    proof={f'{rel}#docx/p/{j}' for j in (*positions,b['index'])}
                    actual_sources(sources,proof,check_paragraphs=True)
                except AmbiguousNote:
                    continue
                reasons.setdefault(cause,set()).update(proof)
    if len(reasons)==1:
        cause,refs=next(iter(reasons.items()))
        return '附注说明，该项变动的业务原因为'+cause+'。',refs
    return '',set()


def working_capital(sources,end,pairs):
    """Tie both periods of the cash reconciliation to their operating cash and profit totals."""
    found=[]
    keys=('存货减少（减：增加）','经营性应收项目的减少（减：增加）','经营性应付项目的增加（减：减少）')
    columns=('本期金额','上期金额')
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover:
            continue
        try:
            tables,positions=schedules(blocks,sources.issuer,'现金流量表补充资料',end,'现金流量表补充资料')
            refs={f'{rel}#docx/p/{p}' for p in (*cover,*positions)}
            for table,scale,_ in tables:
                pos,_=attached_note_declarations(blocks,[table],sources.issuer,end,'flow',scale)
                refs.update(f'{rel}#docx/p/{j}' for j in pos)
            for key,control in ((OPERATING,pairs[OPERATING]),('净利润',None)):
                if control is None:
                    from .direct_flow_changes import aligned_pair
                    control=aligned_pair(sources,key,'income',end)
                values=note_cells(tables,rel,key,columns,refs)
                require(tuple(map(cent,values))==(control.now,control.before))
                refs.update(control.refs)
            pieces=[]
            for key in keys:
                a,b=note_cells(tables,rel,key,columns,refs)
                if a!=b:
                    pieces.append('“'+key.split('（')[0]+'”调节项'+change(a,b))
            actual_sources(sources,refs)
            require(pieces)
            found.append(('现金流量表补充资料将净利润调节为经营现金流量，其中'+'，'.join(pieces)+'。',refs))
        except AmbiguousNote:
            continue
    require(len(found)==1)
    return found[0]


def explain(sources,key,pairs,topic,end):
    text,refs=subtotal_bridge(key,pairs)
    reason,cause_refs=documented_reason(sources,key,topic,end,pairs[key])
    refs.update(cause_refs)
    if topic=='income':
        try:
            components,note_refs=note_explanation(sources,key,end,pairs[key])
            text+=components
            refs.update(note_refs)
        except AmbiguousNote:
            pass
    elif key==OPERATING:
        try:
            components,note_refs=working_capital(sources,end,pairs)
            text+=components
            refs.update(note_refs)
        except AmbiguousNote:
            pass
    return text,refs,reason
