"""Honor an issuer's stated consolidated/parent MD&A basis using independently dated primary statements."""
from dataclasses import dataclass
from decimal import Decimal
import re
from urllib.parse import unquote
from openpyxl.utils.cell import coordinate_to_tuple

from .direct_balance_change_disclosures import OUTLINE, finance_anchors
from .direct_component_note import AmbiguousNote, cent, cover_refs, require
from .direct_income_formulas import book_proof, cell, numeric, workbook_rows
from .direct_interim_audit_status import current_window, report_period
from .direct_note_schedule_rollforward import actual_sources
from .direct_source_facts import HEADERS, UNIT_SCALE, amount, compact, label_key, periods
from .direct_statement_comparative_axis import comparable_columns

NET='净利润'
OPERATING='经营活动产生的现金流量净额'
FINANCING='筹资活动产生的现金流量净额'
DEBT=('取得借款收到的现金','偿还债务支付的现金')
SCOPES={'consolidated':'合并口径','parent':'母公司单体'}
BASIS=re.compile(r'(?:发行人|本公司)(?:财务分析)?以合并财务报表为主[,，]?(?:并|同时)?结合母公司(?:单体)?财务报表[^。;]{0,20}财务分析[^。;]{0,18}(?:简明)?结论')
CANCELLED=re.compile(r'撤回|撤销|取消|不再(?:适用|采用|结合)|作废')
EXAMPLE=re.compile(r'示例|示范|模拟|备考|模板|假设')


def cancelled(line):
    return any(not re.search(r'(?:未(?:曾|被|予以?)?|没有|并非|不会|不曾)$',line[:m.start()]) for m in CANCELLED.finditer(line))


def withdrawn_reason(line,metric):
    """A correction or a scoped withdrawal supersedes the earlier cause."""
    for sentence in re.split(r'[。;]',line):
        applies=metric in sentence or re.search(r'(?:上述|前述|以上|该项|本项)(?:说明|原因|结论|业务原因|差异说明)',sentence)
        if not applies or not re.search(r'原因|成因|结论|差异说明|[上前]述说明',sentence):
            continue
        if cancelled(sentence) or re.search(r'(?:已(?:经|予以)?|现予)(?:更正|修正|纠正)|(?:无法|不足以|尚不能)确认(?:该项)?原因',sentence):
            return True
    return False


@dataclass(frozen=True)
class Reading:
    current: Decimal
    previous: Decimal | None
    refs: frozenset[str]
    relative: str
    relative_amount: Decimal | None

    def relative_comparison(self,metric):
        if self.relative_amount is None:
            return ''
        shown=(printed_value(metric,self.relative_amount) if metric not in DEBT else f'{self.relative_amount:,.2f}元')
        delta=self.current-self.relative_amount
        qualifier=('较该栏数值'+('增加' if delta>0 else '减少')+f'{abs(delta):,.2f}元' if delta else '与该栏数值持平')
        return f'，原表“{self.relative}”列示{shown}，本期数{qualifier}'


def statement(sources,metric,scope,start,end):
    topic='income' if metric==NET else 'cashflow'
    facts=[f for f in sources.series.formal_current(metric,scope,end,'flow',topic) if '#xlsx/' in f['source']]
    found=[]
    for f in facts:
        refs=book_proof(sources,f,metric,end,'flow',topic)
        actual_sources(sources,refs)
        rel,suffix=f['source'].split('#xlsx/')
        sheet,address=suffix.rsplit('/',1)
        rows=workbook_rows(sources,rel,unquote(sheet))[unquote(sheet)]
        row,col=(n-1 for n in coordinate_to_tuple(address))
        labels=[c for c,v in enumerate(rows[row][:col]) if label_key(v)==metric]
        require(len(labels)==1)
        label=labels[0]
        head=next(i for i in range(row-1,-1,-1) if compact(rows[i][label]) in HEADERS)
        # A partial-month or quarter-only title cannot give "本期金额" a year-to-date basis.
        title_dates=[raw for r in rows[:head] for v in r for _,_,raw in periods(v)]
        require(title_dates and all(report_period(raw,start,end) for raw in title_dates))
        prefix=f['source'].rsplit('/',1)[0]
        stop=next((c for c in range(label+1,len(rows[head])) if compact(rows[head][c]) in HEADERS),len(rows[head]))
        require(label<col<stop)
        previous_day=str(start.year-1)+end[4:]
        previous_start=start.replace(year=start.year-1)
        known,relative=[],[]
        for c in range(label+1,stop):
            token=compact(rows[head][c])
            if token in ('上期金额','上期发生额','上期数','上期'):
                relative.append((c,token))
                refs.add(cell(prefix,head,c))
            if token in ('上年同期','上年同期金额','上年同期数') or report_period(token,previous_start,previous_day):
                known.append(c)
        require(len(known)<=1)
        prior=None
        columns=[col,*known]
        comparable_columns(rows,head,row,label,stop,columns,columns,
                           dict(issuer=sources.issuer,scope=scope,unit=f['unit']),prefix,refs)
        if known:
            c=known[0]
            value=amount(rows[row][c])
            refs.update((cell(prefix,head,c),cell(prefix,row,c)))
            if value is not None:
                prior=cent(value*UNIT_SCALE[f['unit']])
        relative_amount=None
        if len(relative)==1:
            c,token=relative[0]
            local=set()
            try:
                comparable_columns(rows,head,row,label,stop,[col,c],[col,c],
                                   dict(issuer=sources.issuer,scope=scope,unit=f['unit']),prefix,local)
                refs.update(local,{cell(prefix,head,c),cell(prefix,row,c)})
                raw=amount(rows[row][c])
                if raw is not None:
                    relative_amount=cent(raw*UNIT_SCALE[f['unit']])
            except AmbiguousNote:
                pass
        label_text='、'.join(dict.fromkeys(token for _,token in relative))
        found.append(Reading(cent(numeric(f)),prior,frozenset(refs),label_text,relative_amount))
    require(len(found)==1)
    return found[0]


def condition(metric,value):
    if metric==NET:
        return '盈利' if value>0 else '亏损' if value<0 else '盈亏平衡'
    return '净流入' if value>0 else '净流出' if value<0 else '净额为零'


def printed_value(metric,value):
    description=condition(metric,value) if value else '金额为'
    return description+f'{abs(value):,.2f}元'


def documented_cause(sources,metric,start,end):
    results={}
    form=(r'(?P<period>\d{4}年1[-至—–~～]\d{1,2}月),?(?:发行人|本公司)(?:的)?合并口径'
          r'(?:与|及|和)母公司(?:单体|口径)?(?:的)?'+re.escape(metric)+
          r'(?:存在|产生|的)差异[,，]?(?:主要)?(?:业务)?原因(?:系|是|为)(?P<reason>[^。;]{3,110})。?')
    for rel,blocks in sources.notes:
        cover=cover_refs(blocks,sources.issuer,end)
        if not cover or not any(report_period(raw,start,end) for b in blocks if b['index'] in cover
                                for _,_,raw in periods(b.get('text'))):
            continue
        applicable=True
        excluded=None
        for b in blocks:
            line=compact(b.get('text')).replace(sources.issuer,'发行人')
            if re.match(r'^附录|^附件|^示例',line):
                break
            rank=next((i for i,pattern in enumerate(OUTLINE) if re.match(pattern,line)),None)
            if rank is not None and len(line)<80 and not re.search('[。;]',line):
                if excluded is not None and rank<=excluded:excluded=None
                if EXAMPLE.search(line) or re.search('担保人|其他主体|关联方',line):excluded=rank
            owner=re.match(r'^(?:报表主体|编制单位)[:为](.+?)[。]?$',line)
            if owner:
                applicable=owner[1]=='发行人'
            if not applicable or excluded is not None:
                continue
            if withdrawn_reason(line,metric):
                return '',set()
            m=re.fullmatch(form,line)
            if not m or not report_period(m['period'],start,end):
                continue
            reason=m['reason']
            if (re.search(r'预计|可能|假设|待(?:核|确认)|未核实|模拟|或许',reason) or
                    not re.search(r'签订|履行|履约|确认收入|收回|偿还|借款|到期|交付|验收|结算|支付|购置|销售|处置',reason)):
                continue
            refs={f'{rel}#docx/p/{i}' for i in [*cover,b['index']]}
            try:actual_sources(sources,refs,check_paragraphs=True)
            except AmbiguousNote:continue
            results.setdefault(reason,set()).update(refs)
    return next(iter(results.items())) if len(results)==1 else ('',set())


def summary_for(metric,readings,debt,span,cause):
    clauses=[]
    gaps=[]
    refs=set()
    for scope,title in SCOPES.items():
        value=readings[scope]
        if value is None:
            gaps.append(title+metric+'的当期金额和同期比较待核实')
            continue
        refs.update(value.refs)
        statement_text=title+printed_value(metric,value.current)
        if value.previous is not None:
            difference=value.current-value.previous
            movement='较上年同期'+('增加' if difference>0 else '减少')+f'{abs(difference):,.2f}元' if difference else '与上年同期持平'
            statement_text+='，上年同期'+printed_value(metric,value.previous)+'，'+movement
        if value.relative:
            statement_text+=value.relative_comparison(metric)
            gap=title+'报表的“'+value.relative+'”未明确可比期间'
            if value.relative_amount is None:
                gap+='及可核原值'
            gaps.append(gap+('，该栏起止日期待核实' if value.previous is not None else '，上年同期比较待核实'))
        elif value.previous is None:
            gaps.append(title+metric+'的上年同期可比金额待核实')
        clauses.append(statement_text+'。')
        if metric==FINANCING:
            cash=[]
            for name in DEBT:
                component=debt[scope,name]
                if component is None:
                    gaps.append(title+name+'待核实')
                else:
                    cash.append(name+f'{component.current:,.2f}元'+component.relative_comparison(name))
                    if component.relative and component.relative!=value.relative:
                        gaps.append(title+name+'的“'+component.relative+'”可比期间待核实')
                    refs.update(component.refs)
            if cash:
                clauses.append(title+'当期'+'，'.join(cash)+'。')
    compared=all(readings.values())
    if compared:
        left=condition(metric,readings['consolidated'].current)
        right=condition(metric,readings['parent'].current)
        clauses.append(('两种口径均为'+left if left==right else '合并层面'+left+'，母公司单体'+right)+'。')
        if metric==FINANCING and all(debt[s,OPERATING] and debt[s,OPERATING].current<0 and readings[s].current>0 for s in SCOPES):
            clauses.append('合并与母公司单体均表现为经营活动净流出、筹资活动净流入。')
            for scope in SCOPES:
                refs.update(debt[scope,OPERATING].refs)
        if readings['consolidated'].current!=readings['parent'].current:
            explanation,evidence=cause
            if explanation:
                clauses.append('据本期附注，两种口径金额差异的原因是'+explanation+'。')
                refs.update(evidence)
            else:
                gaps.append('上述两种口径金额差异的具体业务原因待核实')
    lead=f'{span}，发行人{metric}按合并和母公司单体口径列示如下。'
    return lead+''.join(clauses)+('。'.join(gaps)+'。' if gaps else ''), (lead+'。'.join(gaps)+'。' if gaps else ''),refs


def bind(builder,blocks):
    window=current_window(builder)
    rules=[r for r in builder.knowledge if '绑定发行主体、合并或母公司、期间' in compact(r['text']) or
           '合并/母公司分开' in compact(r['text']) or '区分计算结果与业务原因' in compact(r['text'])]
    if (not window or not any('合并/母公司分开' in compact(r['text']) for r in rules) or
            not any('绑定发行主体、合并或母公司、期间' in compact(r['text']) for r in rules)
            or any(cancelled(compact(r['text'])) for r in rules)):
        return
    sources=builder.facts.component_shares
    declarations=[]
    for b in blocks:
        if b.get('toc_entry') or (b.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer:
            continue
        line=compact(b.get('text')).replace(sources.issuer,'发行人')
        if cancelled(line) and '母公司' in line and ('财务分析' in line or '结合' in line):
            return
        if BASIS.search(line) and not EXAMPLE.search(line):
            declarations.append(b)
    if len(declarations)!=1:
        return
    choices=finance_anchors(blocks,sources.issuer,set()).get(('管理层讨论',None))
    if not choices:
        return
    intro,heading=choices[0]
    initial=sources.para(intro['index'])
    authority={initial,sources.para(heading),sources.para(declarations[0]['index']),'input.json#target/details/target_reporting_periods'}
    _,end,start,stop=window
    if start.month!=1 or start.day!=1:
        return
    span=f'{start.year}年1-{stop.month}月'
    values={}
    for scope in SCOPES:
        for metric in (NET,OPERATING,FINANCING,*DEBT):
            try:values[scope,metric]=statement(sources,metric,scope,start,end)
            except AmbiguousNote:values[scope,metric]=None
    nearby=[]
    for b in blocks:
        if b['index']<=intro['index']:continue
        if 'rows' in b or b.get('heading_level') is not None or re.match(r'^(?:第.{1,6}[章节]|\([一二三四五六七八九十\d]+\)|[一二三四五六七八九十\d]+[、.])',compact(b.get('text'))):
            break
        nearby.append(b)
    for metric in (NET,OPERATING,FINANCING):
        readings={scope:values[scope,metric] for scope in SCOPES}
        if not any(readings.values()):
            continue
        cause=documented_cause(sources,metric,start,end) if all(readings.values()) else ('',set())
        text,gap,refs=summary_for(metric,readings,values,span,cause)
        matches=[b for b in nearby if compact(b.get('text'))==compact(text)]
        anchor=matches[0] if matches else intro
        refs.update(authority,{sources.para(anchor['index'])})
        builder.add('unchanged' if matches else 'ready','parent_flow_analysis',f'docx/p/{anchor["index"]}',anchor['text'],
            'consolidated_parent_management_conclusion',refs=sorted(refs),rules=rules,new=anchor['text'] if matches else text,op='insert_after',
            extra=dict(row_label=metric+'@'+end,account=metric,period=end,disclosed_gap=bool(gap),gap_summary=gap))
