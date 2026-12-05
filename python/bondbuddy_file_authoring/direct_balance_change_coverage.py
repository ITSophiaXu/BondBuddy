"""Identify which claims the accepted host plan already prints under the issuer's financial headings."""
import re
from collections import defaultdict
from decimal import Decimal

from .direct_narrative_comparisons import DECREASE, DELTA, RATE, YEAR_END, agrees as agrees_change
from .direct_narrative_series import agrees
from .direct_source_facts import DATE, UNIT, UNIT_SCALE, compact, periods, scopes

MONEY = re.compile(r'([-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(亿元|万元|千元|元)')
BALANCE = re.compile(r'(?:余额|金额|账面(?:余额|价值))?(?:为|达|是)$')
RATIO = re.compile(r'(?:占(?:发行人)?总(资产|负债)(?:的)?(?:比例|比重)?(?:为)?)(\d+(?:\.\d+)?)%')
UNSAFE_SCOPE = re.compile(r'预测|预计|担保人|担保方|子公司|关联方|同比分别|预算|假设|本部|部分业务')
UNSAFE = re.compile(UNSAFE_SCOPE.pattern+r'|同比')
SENTENCE = re.compile(r'[。；;！？]')

def plan_text(builder):
    """Project only determinate host actions. Review alternatives have no operation here."""
    result = defaultdict(list)
    for op in builder.operations:
        if op['location'].startswith('docx/p/') and op['kind'] in {'replace','insert_after'}:
            result[op['location']].append(op)
    return result

def printed_component(sources,choices,operations,metric,day,prior,why):
    pair=re.fullmatch(r'按附注列示的构成，(.+)由([\d,.]+)元变为([\d,.]+)元。',why)
    if not pair:
        return why,set()
    name,old,new=pair.groups()
    old,new=(Decimal(v.replace(',','')) for v in (old,new))
    edits={v['location']:v for v in operations if v['kind']=='replace'}
    blocks=sources.blocks
    heading=choices[0][1]
    for n in range(heading+1,max(blocks)+1):
        block=blocks.get(n,{})
        if block.get('heading_level') is not None:
            break
        if 'rows' not in block or (block.get('entity_section') or {}).get('name',sources.issuer)!=sources.issuer:
            continue
        context=[]
        refs=set()
        for i in range(n-1,max(heading,n-5),-1):
            entry=blocks.get(i,{})
            if 'rows' in entry:
                break
            loc=f'docx/p/{i}'
            text=compact(edits.get(loc,{}).get('new',entry.get('text','')))
            context.append(text)
            refs.add(sources.para(i))
            refs.update(edits.get(loc,{}).get('evidence',[]))
        units={v for t in context for v in UNIT.findall(t)}
        if len(units)!=1 or not any(metric in t and t.startswith('表') for t in context) or any(
                'parent' in scopes(t) or UNSAFE.search(t) for t in context):
            continue
        scale=UNIT_SCALE[units.pop()]
        def shown(row,col):
            ref=sources.cell(block,row,col)
            if not ref:
                return ''
            refs.add(ref)
            op=edits.get(ref.split('#',1)[1],{})
            refs.update(op.get('evidence',[]))
            return compact(op.get('new',block['rows'][row][col]))
        for row,entries in enumerate(block['rows'][1:],1):
            if not entries or compact(entries[0])!=name:
                continue
            matched=set()
            for col in range(1,len(entries)):
                dates=periods(shown(0,col))
                if len(dates)==1 and dates[0][:2] in ((day,'point'),(prior,'point')):
                    end=dates[0][0]
                elif shown(0,col) in ('期末余额','账面余额') and any(day in {d for d,k,_ in periods(t) if k=='point'} for t in context):
                    end=day
                else:
                    continue
                value=new if end==day else old
                if agrees(value/scale,shown(row,col)):
                    matched.add(end)
            if day in matched:
                shown(row,0)
                direction='增加' if new>old else '减少'
                if prior in matched:
                    return f'分项明细表列示，{name}较上年末{direction}。',refs
                return f'按附注的两期构成，{name}较上年末{direction}{abs(new-old):,.2f}元。',refs
    return why,set()

def printed_paragraphs(choices, plan):
    for block, _ in choices:
        location = f'docx/p/{block["index"]}'
        ops = plan.get(location, [])
        replacements = [v for v in ops if v['kind']=='replace']
        if len(replacements)>1:
            continue
        if replacements:
            yield block, replacements[0]['new'], replacements[0]['evidence']
        else:
            yield block, block['text'], []
        for op in ops:
            if op['kind']=='insert_after':
                yield block, op['new'], op['evidence']

def directional(match, diff, opening, percent=False):
    if not match:
        return False
    return agrees_change(diff, opening, dict(printed=match['value'],unit='%' if percent else match['unit'],
                                              decrease=match['direction'] in DECREASE))

def comparisons(tail,metric,prior,difference,previous):
    """Only complete predicates of the named subject can discharge a comparison."""
    proved=set()
    same_subject=True
    has_base=False
    for clause in re.split(r',(?!\d{3}(?!\d))',tail):
        repeated=re.match(r'(?:发行人|公司)?'+re.escape(metric),clause)
        if repeated:
            clause=clause[repeated.end():]
            same_subject=True
            has_base=False
        base=YEAR_END.search(clause)
        if base:
            prefix=clause[:base.start()]
            if prefix not in ('','余额','金额','账面余额','账面价值','其余额'):
                same_subject=False
            has_base=bool(same_subject and (not base['year'] or base['year']==prior[:4]))
            clause=clause[base.end():]
        delta=DELTA.fullmatch(clause)
        rate=RATE.fullmatch(clause)
        if has_base and delta and directional(delta,difference,previous):
            proved.add('delta')
        elif has_base and rate and directional(rate,difference,previous,True):
            proved.add('rate')
        elif not (delta or rate or RATIO.fullmatch(clause) or re.fullmatch(
                r'(?:余额|金额|账面余额|账面价值)?(?:为|达|是)'+MONEY.pattern,clause)):
            same_subject=has_base=False
    return proved

def same_amount(match,value):
    # Older insertions sometimes expose an Excel binary tail far below one
    # cent. Equality remains limited to the coarser of the two printed scales.
    return agrees(value/UNIT_SCALE[match[2]],match[1]) or abs(Decimal(match[1].replace(',',''))*UNIT_SCALE[match[2]]-value)<Decimal('0.005')

def reason_present(text,why):
    if not why:
        return False
    if compact(why) in text:
        return True
    pair=re.fullmatch(r'按附注列示的构成，(.+)由([\d,.]+)元变为([\d,.]+)元。',why)
    if pair:
        name,old,new=pair.groups()
        old,new=(Decimal(v.replace(',','')) for v in (old,new))
        for sentence in SENTENCE.split(text):
            if name not in sentence:
                continue
            tail=sentence.split(name,1)[1]
            amounts=list(MONEY.finditer(tail))
            if (len(amounts)==2 and re.search(r'(?:由|从)',tail[:amounts[0].start()]) and
                    re.search('变为|增至|升至|降至|减至|增长至|减少至',tail[amounts[0].end():amounts[1].start()]) and
                    same_amount(amounts[0],old) and same_amount(amounts[1],new)):
                return True
            if YEAR_END.search(tail) and any(directional(m,new-old,old) for m in DELTA.finditer(tail)):
                return True
    flow=re.fullmatch(r'附注列示((?:本[期年](?:增加|摊销|减少)(?:额|金额)?[\d,.]+元、?)+)。',why)
    if flow:
        movements=re.findall(r'本[期年](增加|摊销|减少)(?:额|金额)?([\d,.]+)元',flow[1])
        known=[]
        for action,value in movements:
            for match in re.finditer(r'本[期年]'+action+r'(?:额|金额)?(?:为|了)?'+MONEY.pattern,text):
                if same_amount(match,Decimal(value.replace(',',''))):
                    known.append(action)
                    break
        return len(known)==len(movements)
    return False

def direct_business_cause(text,metric,day,issuer,change,*,dated_note=False,flow=False):
    """A directly attributed operating event in the same dated, issuer-level assertion."""
    for sentence in SENTENCE.split(compact(text).replace(issuer,'发行人')):
        stamps={(d,k) for d,k,_ in periods(sentence)}
        if stamps!={(day,'flow' if flow else 'point')} and not (dated_note and not stamps and sentence.startswith('本期')):
            continue
        head,sep,tail=sentence.partition(metric)
        if (not sep or not re.fullmatch(r'(?:本期|截至|截止至|截止|于)?[,]?(?:发行人|公司|本公司|本集团)?(?:合并口径)?',
                                        DATE.sub('',head)) or (UNSAFE_SCOPE if flow else UNSAFE).search(sentence)):
            continue
        basis=r'(?:同比|较(?:上年|去年)同期)' if flow else r'(?:较(?:年初|上年末))?'
        cause=re.fullmatch(r'(?:余额|金额)?'+basis+r'(增加|增长|上升|减少|下降|降低)(?:了?'+MONEY.pattern+
                           r')?,(?:主要)?(?:经营|业务)?原因(?:系|是|为)([^,;。]{3,110})',tail)
        if not cause or (cause[1] in ('增加','增长','上升'))!=(change>0) or not change:
            continue
        printed,unit=cause.group(2,3)
        if printed is not None and Decimal(printed.replace(',','').replace('−','-'))*UNIT_SCALE[unit]!=abs(change):
            continue
        detail=cause.groups()[-1].removesuffix('所致')
        # An accounting line increasing/decreasing is a bridge, not an
        # explanation of a transaction. Preserve uncertainty when the note
        # gives a possible reason or the reporting event is not identified.
        if (not re.search('签订|履约|交付|验收|结算|偿还|还款|支付|收回|到期|处置|购置|销售|投产|竣工|开工|退租|结清',detail)
                or re.search('可能|预计|推测|假设|尚待|待(?:进一步)?(?:核实|确认|复核|核验|核查)|未核实|未能确认',detail)):
            continue
        return detail
    return ''

def coverage(choices, plan, sources, metric, day, prior, current, previous, side, total, why, fact_ref):
    found = defaultdict(set)
    samples = list(printed_paragraphs(choices,plan))
    for block,raw,refs in samples:
        proof = {sources.para(block['index']), *refs}
        text = compact(raw)
        difference = current-previous
        if metric not in text or 'parent' in scopes(text) or UNSAFE.search(text):
            continue
        if direct_business_cause(text,metric,day,sources.issuer,difference):
            found['business_reason'].update(proof)
        if day in {d for d,k,_ in periods(text) if k=='point'} and re.search(
                re.escape(metric)+r'(?:的)?(?:具体)?业务原因(?:仍|尚)?待核实',text):
            found['business_gap'].update(proof)
        for sentence in SENTENCE.split(text):
            if metric not in sentence:
                continue
            # A host-verified series was rolled in its original paragraph.
            # The old relative reporting window alone does not establish a date.
            series=re.search(r'(?:最近|近).{1,12}一期末[,，](?:发行人|公司)(?:的)?'+re.escape(metric)+
                             r'(?:余额|金额)?分别为([^。;，]*?(?:亿元|万元|千元|元)(?:[、和及](?:[-\d,.]+)(?:亿元|万元|千元|元))+)',sentence)
            if fact_ref in refs and series:
                amounts=list(MONEY.finditer(series[1]))
                if amounts and same_amount(amounts[-1],current):
                    found['balance'].update(proof)
            stamps = [d for d,k,_ in periods(sentence) if k=='point']
            if day not in stamps or any(d not in (day,prior) for d in stamps):
                continue
            start=sentence.index(metric)
            after=sentence[start+len(metric):]
            # Require a stand-alone named subject. A member such as "非经营性其他应收款"
            # or a similar-sounding instrument cannot satisfy the parent account.
            prefix=sentence[:start]
            if prefix and not re.search(r'(?:发行人|公司|集团|口径|合并|[,，]|[日末])$',prefix):
                continue
            first=MONEY.search(after)
            if first and BALANCE.fullmatch(after[:first.start()]) and same_amount(first,current):
                found['balance'].update(proof)
            ratio=RATIO.search(after)
            if ratio and ratio[1]==side and agrees(current*100/total,ratio[2]):
                found['share'].update(proof)
            for field in comparisons(after,metric,prior,difference,previous):
                found[field].update(proof)
        # Match an explicit assertion about this metric and these two dates only.
        if day in {d for d,k,_ in periods(text) if k=='point'}:
            dates={d for d,k,_ in periods(text) if k=='point'}
            if dates<={day,prior} and reason_present(text,why):
                found['reason'].update(proof)
    return found
