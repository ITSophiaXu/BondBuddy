"""Independent arithmetic observations built only from accepted text and raw-source keys."""
import calendar,re
from decimal import Decimal
from .financial.primitives import account,PRIMARY_ACCOUNTS,ALIASES,periods,decimal,SCALES,semantic_text,FLOW,scope as reporting_scope
from .financial.semantic_rules import DERIVED_RULES,LIMITS,REVIEW_RULES,VOCABULARY


def _literal_operand_context(value,grammar):
    remaining=re.sub(REVIEW_RULES['point_year_series']['pattern'],'',value)
    for observed_date in reversed(periods(remaining)):
        begin,finish=observed_date['span'];remaining=remaining[:begin]+remaining[finish:]
    remaining=re.sub(grammar['prefix_words'],'',remaining)
    return not re.sub(grammar['punctuation'],'',remaining)


def observations(text,block,owner,scope,descriptor):
    result=[]
    amounts=re.compile(r'([-−－]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?)\s*(亿元|万元|元|%)')
    labels=re.compile('|'.join(re.escape(x) for x in sorted(PRIMARY_ACCOUNTS|set(ALIASES),key=len,reverse=True)))
    for sentence in re.finditer(r'[^。；;]+',text):
        from .direct_financial_review import _event_date
        raw=sentence[0];view=semantic_text(raw,(owner,));date_list=[d for d in periods(view) if not _event_date(view,d,owner)];previous=None
        if re.search(r'担保人|担保方|子公司|参股公司|全国|全省|全市|全行业|不超过|不低于|历史快照|历史截至',view):continue
        if not scope and not re.search(r'发行人|本公司',view) and not (owner and owner in raw):continue
        for match in amounts.finditer(raw):
            prefix=view[:match.start()];local=re.split(r'[，,]',prefix)[-1]
            hits=list(labels.finditer(prefix))
            if not hits:continue
            name=account(hits[-1][0]);kind=None;base=None;inputs=[];operand_unknown=False
            if match[2]=='%' and re.search(r'占|比重|比例',local):kind='share'
            elif re.search(DERIVED_RULES['direction']['pattern'],local):kind='rate' if match[2]=='%' else 'delta'
            definition=re.search(DERIVED_RULES['sum']['pattern'],raw)
            if not kind and definition and account(definition[1])==name:kind='sum'
            if not kind:previous=None;continue
            dates=[d for d in date_list if d['span'][1]<=match.start()]
            # A comparison date is an operand, never the current cutoff.
            current=[d for d in dates if not re.search(r'(?:较|比)\s*$',view[:d['span'][0]])]
            if not current:continue
            peers=[m for m in amounts.finditer(raw) if m[2]==match[2]]
            ordinal=next(i for i,item in enumerate(peers) if item.span()==match.span())
            from .direct_financial_periods import respectively_dates,binding_claim
            sequence=respectively_dates(view,current,len(peers),(owner,),point=name not in FLOW) if '分别' in local else None
            if '分别' in local and sequence is None:
                parsed=decimal(match[1])
                if parsed is not None:
                    result.append({'block':block,'key':None,'kind':'prose','span':(sentence.start()+match.start(),sentence.start()+match.end()),
                        'unit':match[2],'value':parsed*SCALES[match[2]],'quantum':SCALES[match[2]]*Decimal(1).scaleb(parsed.as_tuple().exponent),
                        'period_claim':(None,None),'period_binding_claim':binding_claim(view,current,(owner,)),
                        'derivation':{'kind':kind,'keys':[None],'direction':None}})
                continue
            if sequence:current=sequence
            dt=current[ordinal] if len(current)==len(peers)>1 else current[-1]
            end=dt['end'];y,m,d=map(int,end.split('-'));start=dt.get('start')
            if name in FLOW and not start:start=end[:4]+'-01-01'
            if kind in ('delta','rate'):
                if re.search(r'(?:较|比)(?:上年末|上年年底|年初)',local):base={'end':f'{y-1:04d}-12-31','start':None}
                elif re.search(r'同比|(?:较|比)上年同期',local):base={'end':f'{y-1:04d}-{m:02d}-{min(d,calendar.monthrange(y-1,m)[1]):02d}',
                    'start':str(int(start[:4])-1)+start[4:] if start else None}
                else:
                    explicit=[d for d in dates if re.search(r'(?:较|比)\s*$',view[:d['span'][0]])]
                    if len(explicit)==1:base=explicit[0]
                if not base and kind=='rate' and previous and previous['account']==name and re.fullmatch(DERIVED_RULES['rate_link']['pattern'],raw[previous['end']:match.start()]):base=previous['base']
                if not base:continue
                inputs=[(name,{'end':end,'start':start}),(name,base)]
            elif kind=='share':
                if '占' not in local:continue
                left,right=prefix.rsplit('占',1);ns=list(labels.finditer(left));ds=list(labels.finditer(right))
                if not ns or not ds:continue
                # Re-read literal words from this actual output, not the plan.
                grammar=DERIVED_RULES['share_operand_grammar']
                beginnings=(left[:ns[-1].start()],right[:ds[-1].start()])
                stated={reporting_scope(label) for label in VOCABULARY['reporting_scope_labels']['values']
                        if any(label in words for words in beginnings)}
                if stated and stated!={scope or 'consolidated'}:operand_unknown=True
                opening=beginnings[0];separator=max(opening.rfind(','),opening.rfind('，'))
                if separator>=0:
                    preceding=opening[:separator].rstrip();subjects=list(labels.finditer(preceding))
                    if subjects and _literal_operand_context(preceding[:subjects[-1].start()],grammar):
                        predicate=preceding[subjects[-1].end():];stated=list(amounts.finditer(predicate))
                        if (stated and stated[-1].end()==len(predicate) and
                            all(v[2] in ('元','万元','亿元') for v in stated) and
                            re.fullmatch(grammar['complete_amount_prefix'],predicate[:stated[0].start()].strip())):
                            connectors=amounts.sub('',predicate[stated[0].start():])
                            if re.fullmatch(grammar['complete_amount_joiners'],connectors):
                                beginnings=(opening[separator+1:],beginnings[1])
                if not all(_literal_operand_context(value,grammar) for value in beginnings):operand_unknown=True
                for observed in (left[ns[-1].end():],right[ds[-1].end():]):
                    residual=amounts.sub('',observed)
                    residual=re.sub(grammar['tail_words'],'',residual)
                    if re.sub(grammar['punctuation'],'',residual):operand_unknown=True
                inputs=[(account(ns[-1][0]),{'end':end,'start':start}),(account(ds[-1][0]),{'end':end,'start':start})]
            else:
                parts=[account(x) for x in re.split(r'[+＋]',definition[2])]
                if len(parts)<2 or len(set(parts))!=len(parts) or not any(set(parts)<=set(g) for g in DERIVED_RULES['sum']['disjoint_sets']):continue
                inputs=[(n,{'end':end,'start':start}) for n in parts]
            keys=[]
            for name,period in inputs:
                key=descriptor(owner,'主要财务指标',name,'',scope or 'consolidated',period,'元')
                keys.append(key)
            if operand_unknown:keys=[None,None]
            # Qualifiers belong to identities; grammar and direction do not.
            limits=tuple(sorted(n for n,pattern,_,_ in LIMITS if re.search(pattern,prefix)))
            keys=[tuple((*k[:8],limits,*k[9:])) if k else None for k in keys]
            direction=list(re.finditer(DERIVED_RULES['direction']['pattern'],local))
            token=direction[-1][0] if direction else None
            parsed=decimal(match[1])
            if parsed is None:continue
            result.append({'block':block,'key':None,'kind':'prose','span':(sentence.start()+match.start(),sentence.start()+match.end()),
                'unit':match[2],'value':parsed*SCALES[match[2]],'quantum':SCALES[match[2]]*Decimal(1).scaleb(parsed.as_tuple().exponent),
                'period_claim':(start,end),'derivation':{'kind':kind,'keys':keys,'direction':token}})
            previous={'account':inputs[0][0],'base':base,'end':match.end()} if kind=='delta' else None
    return result


def review(record,reviewer):
    spec=record['derivation'];keys=spec['keys'];values=[]
    if not keys or any(k is None for k in keys):return 'independent_derived_identity_unknown'
    shared=(0,1,3,4,5,6,7,8,11)
    shared+= (2,) if spec['kind'] in ('delta','rate') else (9,10)
    if any(any(k[i]!=keys[0][i] for i in shared) for k in keys):return 'independent_derived_basis_changed'
    if spec['kind'] in ('delta','rate') and keys[0][6]=='flow':
        if keys[0][9][4:]!=keys[1][9][4:] or keys[0][10][4:]!=keys[1][10][4:]:return 'independent_derived_interval_changed'
    for key in keys:
        rows=reviewer.lookup(key)
        if not rows:return 'independent_derived_source_missing'
        if key in reviewer.reconciliation_conflicts or reviewer.source_identity_incomplete(key):return 'independent_derived_source_unconfirmed'
        if len({r['value'] for r in rows})!=1:return 'independent_derived_source_conflict'
        values.append(rows[0]['value'])
    kind=spec['kind']
    if kind in ('delta','rate') and values[1]<=0:return 'independent_derived_nonpositive_base'
    if kind=='sum':value=sum(values,Decimal(0))
    elif kind=='delta':value=values[0]-values[1]
    else:
        if values[1]<=0:return 'independent_derived_nonpositive_base'
        value=((values[0]-values[1]) if kind=='rate' else values[0])/values[1]*100
    if kind in ('delta','rate'):
        token=spec.get('direction');families=[f for f in DERIVED_RULES['direction']['families'] if token in f]
        if token not in DERIVED_RULES['direction']['signed_tokens']:
            if not families or not any(token==(f[0] if value>0 else f[1] if value<0 else f[2]) for f in families):return 'independent_derived_direction_mismatch'
            value=abs(value)
    from .direct_financial_review import rounded
    return 'independently_verified' if record['value']==rounded(value,record['quantum']) else 'independent_derived_value_mismatch'
