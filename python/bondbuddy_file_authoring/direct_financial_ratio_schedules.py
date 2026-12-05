"""Reconcile printed operating and solvency metrics to the issuer's dated statements."""
import calendar
import re
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from .direct_component_note import AmbiguousNote, SUBJECT as NAMED_SUBJECT, require
from . import direct_income_formulas as profit
from .direct_income_formulas import book_proof, historic_proof
from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY, agrees
from .direct_narrative_subjects import issuer_named
from .direct_obligations_narrative import CONDITIONAL, SCOPE, TARGET, THIRD_PARTY, dated, numeric
from .direct_source_facts import FOREIGN, UNIT, UNIT_SCALE, amount, compact, periods, scopes

TURNOVER = {'应收账款周转率':('应收账款',('营业总收入','营业收入')),
            '存货周转率':('存货',('营业成本',)),'总资产周转率':('资产总计',('营业总收入','营业收入'))}
SOLVENCY = {'流动比率':('流动资产/流动负债',('流动资产合计','流动负债合计')),
            '速动比率':('(流动资产-存货)/流动负债',('流动资产合计','存货','流动负债合计')),
            '资产负债率':('负债总额/资产总额×100%',('负债合计','资产总计'))}
BALANCE = {'应收账款','存货','流动资产合计','流动负债合计','负债合计','资产总计','所有者权益合计',
           '短期借款','一年内到期的非流动负债','长期借款','应付债券'}
CASH = {a+'活动产生的现金流量净额' for a in ('经营','投资','筹资')}
ALIASES = {'总资产':'资产总计','总负债':'负债合计','所有者权益':'所有者权益合计'}
AMOUNTS = BALANCE|CASH|ALIASES.keys()|{'营业收入','营业总收入','营业成本','营业利润','利润总额','净利润','营业毛利润','全部债务'}
FAMILY = re.compile(r'(?:营运|运营|偿债)能力(?:分析)?指标(?:情况)?表?$')
SAMPLE = r'[-−]?\d+(?:\.\d+)?(?:%|倍|次)?'
SERIES = re.compile(r'('+'|'.join((*TURNOVER,*SOLVENCY))+r')(?:的)?(?:分别为|分别是)'
                    r'('+SAMPLE+r'(?:[、,和及与]+'+SAMPLE+r'){1,})(?![.\d年月日])')
EMPTY = {'','-','—','–','－'}
LOCAL_DECLARATION = re.compile(r'^(?:注[:：]?)?(?:本表|下表|(?:报表|数据)?口径|编制(?:单位|主体)|编报单位|'
                               r'(?:核算|报表|报告)主体|公司名称|金额单位|单位|币种)')
UNRESOLVED_BASIS = re.compile(r'外币|多币种|(?:不|未|非)(?:采用|使用|含|包括|列入|列示|适用|属于)?(?:发行人)?(?:合并|母公司|单体)')


def schedule_context(sources,table):
    """Keep local table declarations even when the editor gave them sentence punctuation."""
    near=[]
    for pos in range(table['index']-1,-1,-1):
        block=sources.blocks.get(pos,{})
        if 'text' not in block:
            break
        text=compact(block['text'])
        if not text:
            continue
        if not LOCAL_DECLARATION.match(text) and (len(text)>110 or re.search('[。；！？]',text)):
            break
        near.append((pos,text))
    return list(reversed(near))


def account(sources,label,scope,period,day,current,refs):
    kind,topic=('point','balance') if label in BALANCE else ('flow','cashflow' if label in CASH else 'income')
    if current:
        cells=[f for f in sources.series.formal_current(label,scope,period,kind,topic) if '#xlsx/' in f['source']]
    else:
        cells=[f for f in sources.series.original.get(label,()) if f['topic']==topic and
               sources.series.index.bound(f,scope,period,kind)]
    require(len(cells)==1)
    cell=cells[0]
    refs.update(book_proof(sources,cell,label,day,kind,topic=topic) if current else historic_proof(sources,cell,label,kind))
    if current and period!=day:
        # Reconcile the workbook's opening column with the corresponding signed year-end.
        original=[f for f in sources.series.original.get(label,()) if f['topic']==topic and
                  sources.series.index.bound(f,scope,period,kind)]
        require(len(original)==1)
        prior=original[0]
        require(agrees(numeric(cell)/UNIT_SCALE[prior['unit']],prior['value']))
        refs.update(historic_proof(sources,prior,label,kind))
    return numeric(cell)


def evaluate(sources,label,rhs,scope,day,current):
    refs=set()
    def value(key,period=day):
        return account(sources,key,scope,period,day,current,refs)
    if label in ('全部债务','债务资本比率'):
        debt=getattr(sources,'_metric_total_debt',{}).get((scope,day))
        require(debt)
        if label=='全部债务':
            return debt
        require(rhs.removesuffix('×100%')=='全部债务/(全部债务+所有者权益)')
        equity,er=evaluate(sources,'所有者权益','',scope,day,current)
        require(debt[0]+equity>0)
        return 100*debt[0]/(debt[0]+equity),debt[1]|er
    if label=='营业毛利润':
        require(rhs==profit.FORMULAS['营业毛利率'])
        return value('营业收入')-value('营业成本'),refs
    if label in profit.FORMULAS:
        require(rhs==profit.FORMULAS[label])
        res=profit.evaluate(sources,label,scope,day,current=current)
        require(res)
        return res
    if label=='所有者权益' and current:
        opening=day[:4]
        pair=profit.equity_pair(sources,scope,str(int(opening)-1)+'-12-31',day,True,refs)
        return pair[-1],refs
    if label in AMOUNTS:
        return value(ALIASES.get(label,label)),refs
    if label in TURNOVER:
        base,numerators=TURNOVER[label]
        denom='总资产' if base=='资产总计' else base
        matched=[key for key in numerators if rhs==key+'/'+denom+'平均余额']
        require(len(matched)==1)
        opening=str(int(day[:4])-1)+'-12-31'
        mean=(value(base,opening)+value(base))/2
        require(mean>0)
        return value(matched[0])/mean,refs
    require(label in SOLVENCY)
    definition,keys=SOLVENCY[label]
    if label=='资产负债率':
        rhs=rhs.replace('负债总计','负债总额').replace('资产总计','资产总额')
    require(rhs==definition)
    parts=[value(k) for k in keys]
    require(parts[-1]>0)
    top=parts[0]-parts[1] if label=='速动比率' else parts[0]
    return top/parts[-1]*(100 if label=='资产负债率' else 1),refs


def row_label(raw):
    text=compact(raw)
    m=re.fullmatch(r'(.+?)(?:\((元|千元|万元|亿元|%|倍|次)\))?',text)
    return (m[1],m[2]) if m else ('',None)


def printed_formulas(sources,table,labels):
    attached={}
    for pos in range(table['index']+1,max(sources.blocks)+1):
        block=sources.blocks.get(pos,{})
        if 'rows' in block:
            break
        text=compact(block.get('text',''))
        if not text or re.fullmatch(r'(?:注|说明)(?::.*计算公式(?:如下)?)?[:。]?',text) or text=='注:':
            continue
        m=re.fullmatch(r'(?:\d+[、.:])?([^=]{2,30})=(.+?)[。;]?',text)
        if not m:
            break
        label='EBITDA' if m[1] in ('EBITDA,即息税折旧摊销前利润','息税折旧摊销前利润(EBITDA)') else m[1]
        if label in labels:
            attached.setdefault(label,[]).append((m[2].replace('*100%','×100%'),sources.para(pos)))
    return attached


def owner(sources,table,summary,family=FAMILY):
    section=table.get('entity_section')
    if section and section['name']!=sources.issuer:
        return None
    context=schedule_context(sources,table)
    titles=[(p,s) for p,s in context if family.search(s) or summary and '合并报表口径主要财务指标' in s]
    if not titles:
        return None
    p,title=titles[-1]
    name=title.replace(sources.issuer,'发行人')
    explicit=set()
    refs={sources.para(p)}
    if section:
        refs.add(sources.para(section['index']))
    for pos,text in context:
        line=text.replace(sources.issuer,'发行人')
        if any(pat.search(line) for pat in (NON_STATUTORY,OTHER_COMPANY,THIRD_PARTY,FOREIGN,UNRESOLVED_BASIS)):
            return None
        if any(subject not in ('发行人','本集团','本公司') for subject in NAMED_SUBJECT.findall(line)):
            return None
        nearby_scope=scopes(line)
        if pos==p or LOCAL_DECLARATION.match(line) or nearby_scope:
            explicit.update(nearby_scope)
            refs.add(sources.para(pos))
    if len(explicit)>1:
        return None
    scope=next(iter(explicit),None)
    if not issuer_named(name,sources.issuer):
        if not (summary and sources.scope_refs and explicit=={'consolidated'}):
            return None
        # A summary can inherit a named issuer from its introductory paragraph.
        # Reconcile its two dated balance-sheet totals below before using that scope.
        for before in range(p-1,-1,-1):
            b=sources.blocks.get(before,{})
            if 'rows' in b or b.get('entity_section',{}).get('name',sources.issuer)!=sources.issuer:
                return None
            text=compact(b.get('text','')).replace(sources.issuer,'发行人')
            if not text:
                continue
            if any(pat.search(text) for pat in (NON_STATUTORY,OTHER_COMPANY,THIRD_PARTY)):
                return None
            if issuer_named(text,sources.issuer) and re.search(r'合并(?:财务)?(?:报表|范围)',text):
                refs.update([sources.para(before),*sources.scope_refs])
                break
        else:
            return None
    if not explicit and sources.scope_refs:
        scope='consolidated'
        refs.update(sources.scope_refs)
    return (scope,refs) if scope else None


PROFITABILITY = re.compile(r'盈利能力(?:分析)?指标(?:情况)?表?$')
PAIRED_HEADER = re.compile(
    r'\s*(?P<year>\d{4})\s*年\s*[0０]?[1１]\s*月?\s*[-至—–~～－]\s*(?P<month>\d{1,2})\s*月'
    r'\s*(?:[/／、及和与]|以及)\s*(?P<closing>\d{1,2})\s*月\s*(?:末|(?P<day>\d{1,2})\s*日)'
    r'(?P<annotations>[\s\S]*)')
# Count additional dates independently of the grammar we can safely rewrite. Even an unknown
# connective or a third local date must prevent generic replacement of only the first date.
HEADER_MONTH = r'(?:\d{1,2}|[一二三四五六七八九十]{1,3})'
HEADER_PERIOD = re.compile(
    rf'(?:\d{{4}}年)?(?:{HEADER_MONTH}月?[-至—–~])?{HEADER_MONTH}月(?:\d{{1,2}}日|[末底初])?'
    r'|\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{4}年[度末初底]?|\d{1,2}日'
    r'|(?:上|下|本|当|同|期|月|季|年)(?:期末|期初|半年|季度|年末|月末|末|底|初|同期)'
    r'|(?<=[/、及和与])末')
HEADER_SCOPE = re.compile(r'(?:合并(?:报表)?|母公司|单体|公司本部)(?:口径)?')
HEADER_UNIT = re.compile(r'(?:(?:金额)?单位(?:为|是|:)?)?(?:人民币)?(亿元|万元|千元|元)')


def paired_period_header(text,before,day,*,scope=None,unit=None):
    """Return a certified replacement, the whole original compound header, or None for a single period."""
    m=PAIRED_HEADER.fullmatch(text)
    if not m:
        normalized=compact(text)
        first=HEADER_PERIOD.search(normalized)
        if first:
            tail=normalized[first.end():]
            if HEADER_PERIOD.search(tail) or re.match(r'(?:[/、及和与或]|以及|对[比照])\S',tail):
                return text
        return None
    old,end=date.fromisoformat(before),date.fromisoformat(day)
    if (int(m['year'])!=old.year or int(m['month'])!=old.month or int(m['closing'])!=old.month
            or m['day'] and int(m['day'])!=old.day
            or any(d.day!=calendar.monthrange(d.year,d.month)[1] for d in (old,end))):
        return text
    annotations=compact(m['annotations'])
    if annotations:
        groups=(re.findall(r'\(([^()]+)\)',annotations) if re.fullmatch(r'(?:\([^()]+\))+',annotations)
                else [annotations])
        for group in groups:
            for label in re.split(r'[,;、]',group):
                if HEADER_SCOPE.fullmatch(label) and scopes(label)=={scope}:
                    continue
                declared=HEADER_UNIT.fullmatch(label)
                if not declared or declared[1]!=unit:
                    return text
    fields={'year':end.year,'month':end.month,'closing':end.month,'day':end.day}
    for name,value in reversed(fields.items()):
        raw=m[name]
        if raw is None:
            continue
        digits=str(value).zfill(len(raw) if raw[0] in '0０' else 1)
        if '０'<=raw[0]<='９':
            digits=digits.translate(str.maketrans('0123456789','０１２３４５６７８９'))
        text=text[:m.start(name)]+digits+text[m.end(name):]
    return text


def attached_basis(sources,table,through_section=False):
    """Read declarations attached to this table, before and after the printed formulas."""
    for pos in range(table['index']+1,max(sources.blocks)+1):
        block=sources.blocks.get(pos,{})
        if 'rows' in block or block.get('heading_level') is not None:
            break
        line=compact(block.get('text',''))
        if not line or '=' in line:
            continue
        if re.match(r'^(?:注(?:\d+)?|说明|口径说明)[:.]|^(?:本表|上表|上述|以上|前述)',line):
            yield pos,line
        elif (not through_section or re.match(r'^(?:表\s*\d|第.{1,12}[章节]|[一二三四五六七八九十\d]+[、.]|[(][一二三四五六七八九十\d]+[)])',line)
              or re.search(r'(?:资产负债表|现金流量表|利润表|所有者权益变动表)$',line)):
            break


def profitability_cells(sources,table,first,columns,col,scope,before,day):
    """Return proved percentages, or None when this profitability column must retain its old basis."""
    rows=table['rows']
    if not table.get('simple') or first!=1 or columns.get(col)!=(before,'flow') or not day:
        return {}
    labels=[row_label(row[0]) for row in rows[first:]]
    if not any(label in profit.FORMULAS and unit=='%' for label,unit in labels):
        return {}
    context=schedule_context(sources,table)
    if not any(PROFITABILITY.search(text) for _,text in context):
        return {}
    from .direct_note_schedule_rollforward import header_basis_safe
    subject=owner(sources,table,False,PROFITABILITY)
    notes=list(attached_basis(sources,table))
    field_notes={}
    declarations=[[text] for _,text in context]
    for pos,text in notes:
        named=[label for label in profit.FORMULAS if label in text]
        if named and not re.search('本表|全表|全部|其余|其他指标|所有指标',text):
            for label in named:
                field_notes.setdefault(label,[]).append((pos,text))
        else:
            declarations.append([text])
    if (not subject or subject[0]!=scope or any(CONDITIONAL.search(s) for _,s in context)
            or not header_basis_safe([*declarations,[rows[0][0],rows[0][col]]],sources.issuer,scope)):
        return None
    if len(set(columns.values()))!=len(columns) or (day,'flow') in columns.values():
        return None
    definitions=printed_formulas(sources,table,profit.FORMULAS)
    names=[label for label,_ in labels]
    result={}
    for r,(label,unit) in enumerate(labels,first):
        matches=definitions.get(label,[])
        relevant=field_notes.get(label,[])
        if (unit!='%' or names.count(label)!=1 or len(matches)!=1 or
                not header_basis_safe([[text] for _,text in relevant],sources.issuer,scope)):
            continue
        expr,formula_ref=matches[0]
        if expr.removesuffix('×100%')!=profit.FORMULAS.get(label):
            continue
        old=rows[r][col]
        parsed=re.fullmatch(r'(\s*)([-−]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?)(\s*[%％]?\s*)',old)
        if not parsed:
            continue
        sample=amount(parsed[2])
        prior=profit.evaluate(sources,label,scope,before,current=False)
        if sample is None or not prior or not agrees(prior[0],parsed[2]):
            continue
        current=profit.evaluate(sources,label,scope,day,current=True)
        if current:
            precision=Decimal(1).scaleb(sample.as_tuple().exponent)
            value=current[0].quantize(precision,rounding=ROUND_HALF_UP)
            refs={*subject[1],formula_ref,*prior[1],*current[1],sources.cell(table,r,0),sources.cell(table,r,col),
                  *(sources.para(pos) for pos,_ in notes)}
            number=format(value,',f' if ',' in compact(parsed[2]) else 'f')
            result[r]=(parsed[1]+number+parsed[3],refs,label)
            remember_profit_series(sources,table,r,first-1,scope,before,day,label,refs)
    return result


RATE_AXIS={'','项目','项目名称','指标','主要财务指标','期间','报告期','口径','报表口径','数据口径','单位'}
RATE_QUALIFIER=re.compile(r'(?:[():,%]|单位|百分比|发行人|本集团|本公司|母公司|合并|口径|实际数?|'
                          r'实际值|经审计|未经审计|数值|数据|报表|本部|单体)*')


def rate_header_levels(rows,header,row):
    """Find declarations attached to this band; a preceding band ends at its last numeric row."""
    def data_line(line):
        return (compact(line[0]) not in RATE_AXIS and
                any(amount(compact(v).removesuffix('%')) is not None for v in line[1:]))
    start=header
    while start and not data_line(rows[start-1]):
        start-=1
    return [*range(start,header+1),*(i for i in range(header+1,row) if not data_line(rows[i]))]


def rate_column_date(sources,table,levels,col,scope):
    from .direct_note_schedule_rollforward import header_basis_safe
    headers=[table['rows'][i][col] for i in levels]
    if not header_basis_safe([headers],sources.issuer,scope,unit='%'):
        return None
    days=set()
    for cell in headers:
        text=compact(cell).replace(sources.issuer,'发行人')
        dates=periods(text)
        if dates:
            if len(dates)!=1 or dates[0][1]!='flow':
                return None
            stamp,_,token=dates[0]
            days.add(stamp)
            text=text.replace(token,'',1)
        if not RATE_QUALIFIER.fullmatch(text):
            return None
    return days.pop() if len(days)==1 else None


def remember_profit_series(sources,table,row,header,scope,before,day,label,refs):
    """Attest the legal person, period, percentage, and physical cells of the entire historic series."""
    rows=table['rows']
    if not table.get('simple') or row_label(rows[row][0])!=(label,'%'):
        return
    levels=rate_header_levels(rows,header,row)
    if any(compact(rows[i][0]) not in RATE_AXIS for i in levels):
        return
    samples=rows[row][1:]
    days=[rate_column_date(sources,table,levels,c,scope) for c in range(1,len(samples)+1)]
    if None in days or len(set(days))!=len(days) or before not in days or day in days:
        return
    positions={sources.cell(table,idx,c) for idx in [*levels,row] for c in range(len(samples)+1)}
    if None in positions:
        return
    history={}
    for stamp,cell in zip(days,samples):
        sample=compact(cell).removesuffix('%')
        value=amount(sample)
        if value is None or sources.series.pairs.get((scope,stamp))!=(day if stamp==before else stamp):
            return
        calculated=profit.evaluate(sources,label,scope,stamp,current=False)
        if calculated:
            if not agrees(calculated[0],sample):
                return
            positions.update(calculated[1])
        else:
            # Only the earliest average can lack the previous opening balance. Recheck the two available operands.
            if label=='营业毛利率' or stamp!=min(days) or stamp==before:
                return
            balance='资产总计' if label=='平均总资产收益率' else profit.EQUITY
            opening=str(int(stamp[:4])-1)+'-12-31'
            try:
                if profit.read_fact(sources,balance,scope,opening,stamp,False,positions,optional=True):
                    return
                profit.read_fact(sources,'净利润',scope,stamp,stamp,False,positions)
                profit.read_fact(sources,balance,scope,stamp,stamp,False,positions)
            except AmbiguousNote:
                return
        history[stamp]=value
    book=sources.__dict__.setdefault('_printed_profit_series',{})
    book.setdefault((scope,before,day,label),[]).append((history,set(refs)|positions))


def series_shape(table,row,h):
    dates=[periods(cell) for cell in table['rows'][h][1:]]
    values=table['rows'][row][1:]
    if len(dates)!=len(values) or any(len(d)!=1 for d in dates):
        return []
    return [(date[0][0],amount(v)) for date,v in zip(dates,values)]


def corroborate_summary(sources,table,scope,unit):
    rows=table['rows']
    if unit not in UNIT_SCALE:
        return None
    refs=set()
    try:
        for label in ('总资产','总负债'):
            samples=[(r,row) for r,row in enumerate(rows) if compact(row[0])==label]
            require(len(samples)==1)
            r,row=samples[0]
            dates=series_shape(table,r,0)
            require(len(dates)>=2)
            for c,(day,sample) in enumerate(dates,1):
                require(sample is not None)
                formal=account(sources,ALIASES[label],scope,day,day,False,refs)
                require(agrees(formal/UNIT_SCALE[unit],row[c]))
                refs.add(sources.base+f'#docx/t/{table["index"]}/{r}/{c}')
        return refs
    except AmbiguousNote:
        return None


def bind_table(builder,table,sources,busy):
    if not table.get('simple'):
        return
    rows=table['rows']
    heads=[r for r,row in enumerate(rows) if row and compact(row[0]) in ('主要财务指标','项目','指标') and
           len(row)>1 and any(periods(v) for v in row[1:])]
    if not heads or heads[0]!=0:
        return
    summary=len(heads)>1
    subject=owner(sources,table,summary)
    if not subject:
        return
    scope,owner_refs=subject
    unit=None
    if summary:
        if any(compact(rows[r][0])!='主要财务指标' for r in heads):
            return
        units=[(p,u) for p,s in schedule_context(sources,table) for u in UNIT.findall(s)]
        if len({u for _,u in units})!=1:
            return
        unit=units[0][1]
        corroboration=corroborate_summary(sources,table,scope,unit)
        if not corroboration:
            return
        owner_refs.update(corroboration)
        owner_refs.update(sources.para(p) for p,_ in units)
    labels={row_label(row[0])[0] for row in rows}
    definitions=printed_formulas(sources,table,labels)
    sources._metric_total_debt={}
    sources._metric_principal_comparators={}
    debt_reconciliation=None
    if summary and '全部债务' in labels:
        from .direct_financial_metric_debt import bind_basis,reconcile_summary
        pairs=[(o,n) for (s,o),n in builder.pairs.items() if s==scope and o!=n]
        if len(pairs)==1:
            comparison=bind_basis(builder,sources,definitions,*pairs[0],scope)
            debt_reconciliation=(*pairs[0],comparison)
    for head,stop in zip(heads,[*heads[1:],len(rows)]):
        bind_column(builder,table,sources,busy,scope,owner_refs,head,stop,unit,definitions,summary)
    if debt_reconciliation:
        reconcile_summary(builder,sources,table,heads,scope,owner_refs,unit,definitions,*debt_reconciliation)


def bind_column(builder,table,sources,busy,scope,owner_refs,head,stop,table_unit,definitions,summary):
    rows=table['rows']
    if stop-head<2:
        return
    dates=[periods(v) for v in rows[head]]
    active=[(i,d[0]) for i,d in enumerate(dates) if len(d)==1 and
            builder.pairs.get((scope,d[0][0]),d[0][0])!=d[0][0]]
    if len(active)!=1:
        return
    col,(before,kind,_)=active[0]
    day=builder.pairs[scope,before]
    labels=[row_label(row[0]) for row in rows[head+1:stop]]
    names=[k for k,_ in labels]
    if len(set(names))!=len(names) or not summary and not (set(names)&(TURNOVER.keys()|SOLVENCY.keys())):
        return
    base=f'docx/t/{table["index"]}'
    if any(f'{base}/{r}/{col}' in busy for r in range(head,stop)):
        return
    common={*owner_refs,TARGET,sources.base+f'#{base}/{head}/{col}'}
    decisions=[]
    ebitda_disclosure=None
    from . import direct_financing_terms as financing
    for r,(label,unit) in enumerate(labels,head+1):
        old=rows[r][col]
        sample=amount(old)
        if not label or (sample is None and compact(old) not in EMPTY):
            return
        loc=f'{base}/{r}/{col}'
        evidence={*common,sources.base+'#'+loc,sources.base+f'#{base}/{r}/0'}
        matches=definitions.get('营业毛利率' if label=='营业毛利润' else label,[])
        evidence.update(ref for _,ref in matches)
        if (summary and kind=='flow' and label in financing.SERVICING and unit=='%' and
                (not matches or len(matches)==1 and matches[0][0].removesuffix('×100%').replace('本期','')
                 =='/'.join(financing.SERVICING[label]))):
            service=financing.service_rate(sources,label,scope,day,evidence)
            value=service[0]
            if isinstance(value,Decimal):
                precision=Decimal(1).scaleb(sample.as_tuple().exponent if sample is not None else -2)
                new=format(value.quantize(precision,rounding=ROUND_HALF_UP),'f')
            elif value is None:
                new=f'本期未核实（原{before}列示{old if old else "空白"}）'
            else:
                new=value
            decisions.append(dict(loc=loc,old=old,new=new,label=label,gap=value is None,refs=sorted(evidence),
                                  row=r,unit=unit,history=series_shape(table,r,head),service=service))
            continue
        try:
            require(sample is not None)
            if label=='EBITDA':
                from . import direct_financial_metric_ebitda as earnings
                quoted=[(n,u) for n,s in schedule_context(sources,table) for u in UNIT.findall(s)]
                require(len({u for _,u in quoted})==1 and len(matches)==1 and matches[0][0]==earnings.EXPRESSION)
                scale_unit=unit or quoted[0][1]
                require(scale_unit in UNIT_SCALE)
                scale=UNIT_SCALE[scale_unit]
                evidence.update(earnings.prior_disclosures(sources,scope,before,scale_unit,old))
                current,cr,operands=earnings.supported(sources,scope,day)
                evidence.update(cr)
                ebitda_disclosure=earnings.period_disclosure(builder,table,sources,day,current,operands,evidence)
                if ebitda_disclosure:
                    # Preserve the last dated figure in the cell. The conditional calculation is printed beside the table.
                    raise AmbiguousNote()
            elif label in AMOUNTS:
                # The date in an operating schedule can cover both flows and closing amounts.
                scale_unit=unit or table_unit
                require(scale_unit in UNIT_SCALE)
                scale=UNIT_SCALE[scale_unit]
            else:
                require(len(matches)==1)
                scale=Decimal(1)
            if label!='EBITDA':
                rhs=matches[0][0] if matches else ''
                if label=='资产负债率' and unit=='%' and not rhs.endswith('100%'):
                    rhs+='×100%'
                prior,pr=evaluate(sources,label,rhs,scope,before,False)
                evidence.update(pr)
                if not agrees(prior/scale,old):
                    # The prior metric may have used its separately verified financing subtotal.
                    # The current replacement always uses the independently calculated full formula.
                    subtotal=getattr(sources,'_metric_principal_comparators',{}).get((scope,before))
                    require(subtotal is not None and label in ('全部债务','债务资本比率'))
                    if label=='债务资本比率':
                        equity=account(sources,'所有者权益合计',scope,before,before,False,evidence)
                        require(subtotal+equity>0)
                        subtotal=100*subtotal/(subtotal+equity)
                    require(agrees(subtotal/scale,old))
                current,cr=evaluate(sources,label,rhs,scope,day,True)
            evidence.update(cr)
            precision=Decimal(1).scaleb(sample.as_tuple().exponent)
            value=(current/scale).quantize(precision,rounding=ROUND_HALF_UP)
            new=format(value,',f' if ',' in old else 'f')
            gap=False
        except AmbiguousNote:
            new=f'本期未核实（原{before}列示{old if old else "空白"}）'
            gap=True
        decisions.append(dict(loc=loc,old=old,new=new,label=label,gap=gap,refs=sorted(evidence),
                              row=r,unit=unit or '',history=series_shape(table,r,head)))
    if not any(not d['gap'] for d in decisions):
        return
    financing.service_disclosure(builder,sources,table,[r for r in decisions if 'service' in r],scope,day)
    from .direct_obligations import relabel
    header=dict(loc=f'{base}/{head}/{col}',old=rows[head][col],new=relabel(rows[head][col],before,day,kind),
                label='报告期',gap=False,refs=sorted(common),row=head,unit='',history=[])
    covered={d['loc'] for d in [header,*decisions]}
    builder.obligations[:]=[item for item in builder.obligations if item['location'] not in covered or
                            item['reason']!='historic_column_preserved']
    builder.limits[:]=[gap for gap in builder.limits if gap['location']!=header['loc'] or
                       gap['reason']!='historic_column_without_verified_mapping']
    witnessed={}
    for row in [header,*decisions]:
        marker=dict(label=row['label'],before=before,period=day,scope=scope,unverified=row['gap'])
        retained='service' in row and row['new']==row['old'] and not row['gap']
        builder.add('unchanged' if retained else 'ready','table_cell',row['loc'],row['old'],'financial_ratio_schedule',refs=row['refs'],new=row['new'],
                    extra=dict(ratio_schedule=marker,disclosed_gap=row['gap']))
        if 'service' in row and not retained and row['service'][0]=='不适用':
            builder.operations[-1].update(host_authorized=True,field_binding=dict(kind='zero_service_denominator',
                                         old=row['old'],new=row['new']))
        if row['gap']:
            builder.operations[-1].update(host_authorized=True,field_binding=dict(kind='historical_gap',
                                         old=row['old'],new=row['new'],period=before))
            builder.limits.append(dict(location=row['loc'],obligation_id=builder.obligations[-1]['id'],
                                       reason='ratio_schedule_field_unverified',label=row['label'],period=day,evidence=row['refs']))
        if row['label']=='EBITDA' and (not row['gap'] or ebitda_disclosure):
            builder.limits.append(dict(location=row['loc'],obligation_id=builder.obligations[-1]['id'],
                                       reason='historical_ebitda_components_unverified',
                                       label='历史EBITDA两处列示一致，未取得完整历史折旧、摊销分项',
                                       period=before,evidence=row['refs']))
            if ebitda_disclosure:
                earnings.publish_period_disclosure(builder,sources,day,ebitda_disclosure,row['refs'])
        if row['gap'] and row['label'] in ('EBITDA利息倍数','EBITDA利息保障倍数'):
            from . import direct_financial_metric_ebitda as earnings
            earnings.remember_coverage_gap(sources,table,head,row,before,day,scope)
        elif row['label'] in TURNOVER or row['label'] in SOLVENCY:
            if not row['gap']:
                witnessed[row['label']]=dict(**row,scope=scope,day=day,before=before,kind=kind)
        elif row['label'] in profit.FORMULAS and row['unit']=='%':
            if not row['gap']:
                remember_profit_series(sources,table,row['row'],head,scope,before,day,row['label'],row['refs'])
    sources.__dict__.setdefault('_rolling_ratio_tables',{}).setdefault(table['index'],{}).update(witnessed)


def bind_tables(builder,blocks):
    sources=builder.facts.component_shares
    busy={i['location'] for i in builder.obligations if i['reason']!='historic_column_preserved'}
    for table in blocks:
        if 'rows' in table:
            bind_table(builder,table,sources,busy)


def bind_narrative(builder,block,remaining):
    sources=builder.facts.component_shares
    if '利息' in remaining and 'EBITDA' in remaining:
        from .direct_financial_metric_ebitda import qualify_coverage
        if qualify_coverage(builder,block):
            return ''
    if not SERIES.search(compact(remaining)):
        return remaining
    table=next((p for p in range(block['index']-1,-1,-1) if 'rows' in sources.blocks.get(p,{})),None)
    available=getattr(sources,'_rolling_ratio_tables',{}).get(table,{})
    if not available:
        return remaining
    normalized=compact(remaining)
    if NON_STATUTORY.search(normalized) or OTHER_COMPANY.search(normalized.replace(sources.issuer,'')) or THIRD_PARTY.search(normalized):
        return remaining
    if block.get('entity_section',{}).get('name',sources.issuer)!=sources.issuer:
        return remaining
    hits=[]
    for sentence in re.finditer(r'[^。；;！？]+',normalized):
        for match in SERIES.finditer(sentence[0]):
            row=available.get(match[1])
            if not row or CONDITIONAL.search(sentence[0][:match.start()]) or scopes(sentence[0])-{row['scope']}:
                continue
            from .direct_narrative_subjects import following_basis_matches
            if not following_basis_matches(sources,block,normalized[sentence.start()+match.end():],row['scope'],[row['label']]):
                continue
            numbers=[amount(m[0].rstrip('%倍次')) for m in re.finditer(SAMPLE,match[2])]
            history=row['history']
            prefix=re.sub(r'((?:19|20)\d{2})年(?=[、,及和与])',r'\1年度',sentence[0][:match.start()])
            dates=[d for d,_,_ in periods(prefix)]
            orders=[seq for seq in (history,history[::-1]) if numbers==[v for _,v in seq] and
                    (not dates or dates==[d for d,_ in seq])]
            if len(orders)!=1:
                continue
            suffix='%' if row['label']=='资产负债率' else ('倍' if row['unit']=='倍' else '')
            target=dated(row['day'],row['kind'])
            text=f'{target}，发行人{SCOPE[row["scope"]]}{row["label"]}为{row["new"]}{suffix}。'
            hits.append((sentence.start()+match.start(),sentence.start()+match.end(),row,text))
    if not hits:
        return remaining
    loc=f'docx/p/{block["index"]}'
    evidence=sorted({sources.para(block['index']),*(ref for _,_,row,_ in hits for ref in row['refs'])})
    text=''.join(s for *_,s in hits)
    marker=[dict(label=row['label'],period=row['day'],table_cell=row['loc']) for _,_,row,_ in hits]
    builder.add('ready','narrative',loc,block['text'],'financial_ratio_schedule_text',refs=evidence,new=text,op='insert_after',
                extra=dict(ratio_schedule=marker,suggested_insert=text,fact_bindings=[],documentary_gaps=[]))
    for start,end,_,_ in reversed(hits):
        normalized=normalized[:start]+normalized[end:]
    return normalized


def verifies(physical,item,op,actual):
    if physical and physical['reason']=='financial_ratio_schedule' and physical['status']=='unchanged':
        return bool(not op and item==physical and actual==physical['old']==physical['expected'])
    if physical and physical['reason']=='debt_metric_reconciliation':
        if item.get('disclosed_gap')!=physical.get('disclosed_gap'):
            return False
        if physical['status']=='unchanged':
            return bool(not op and item.get('ratio_schedule')==physical['ratio_schedule'] and
                        actual==physical['expected'] and set(item['evidence'])==set(physical['evidence']))
    return bool(physical and op and item.get('ratio_schedule')==physical.get('ratio_schedule') and
                item['location']==op.get('location')==physical['location'] and
                item['old']==op.get('old')==physical['old'] and
                op.get('kind')==('insert_after' if item['kind']=='narrative' else 'replace') and
                item['expected']==op.get('new')==actual==physical['expected'] and
                set(op.get('evidence',()))==set(item.get('evidence',()))==set(physical['evidence']))
