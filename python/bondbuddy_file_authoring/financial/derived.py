"""Explicit derived facts, with complete input identities and no source balancing."""
import copy,re
from decimal import Decimal
from .primitives import PRIMARY_ACCOUNTS,ALIASES,account,periods,semantic_text,SCALES,prose_amounts,clause_span,scope as reporting_scope
from .fact_identity import complete,identity_key
from .semantic_rules import DERIVED_RULES,LIMITS,REVIEW_RULES,VOCABULARY


def calculate(kind,values):
    if kind=='delta' and len(values)==2:return values[0]-values[1]
    if kind=='rate' and len(values)==2:
        return (values[0]-values[1])/values[1]*100 if values[1]>0 else None
    if kind=='share' and len(values)==2:return values[0]/values[1]*100 if values[1]>0 else None
    if kind=='sum' and values:return sum(values,Decimal(0))
    return None


def _share_context(value,rule):
    value=re.sub(REVIEW_RULES['point_year_series']['pattern'],'',value)
    for date in reversed(periods(value)):
        start,end=date['span'];value=value[:start]+value[end:]
    value=re.sub(rule['prefix_words'],'',value)
    return not re.sub(rule['punctuation'],'',value)


def literal_share_operands(position,issuer):
    """Primary-only lexical proof; never erase an unmodeled operand suffix."""
    text=position.get('text','');at=position.get('span',(len(text),))[0]
    lo,_=clause_span(text,at);prefix=semantic_text(text[lo:at],(issuer,))
    if '占' not in prefix:return False
    left,right=prefix.rsplit('占',1)
    labels=re.compile('|'.join(re.escape(n) for n in sorted(PRIMARY_ACCOUNTS|set(ALIASES),key=len,reverse=True)))
    a,b=list(labels.finditer(left)),list(labels.finditer(right))
    if not a or not b:return False
    rule=DERIVED_RULES['share_operand_grammar']
    prefixes=(left[:a[-1].start()],right[:b[-1].start()])
    declared={reporting_scope(label) for label in VOCABULARY['reporting_scope_labels']['values']
              if any(label in context for context in prefixes)}
    if declared and declared!={position.get('scope')}:return False
    leading=prefixes[0];boundary=max(leading.rfind(','),leading.rfind('，'))
    if boundary>=0:
        previous=leading[:boundary].rstrip();subjects=list(labels.finditer(previous))
        if subjects and _share_context(previous[:subjects[-1].start()],rule):
            predicate=previous[subjects[-1].end():];observed=prose_amounts(predicate)
            if (observed and observed[-1]['span'][1]==len(predicate) and
                all(v['unit'] in ('元','万元','亿元') for v in observed) and
                re.fullmatch(rule['complete_amount_prefix'],predicate[:observed[0]['span'][0]].strip())):
                joins=predicate[observed[0]['span'][0]:]
                for amount in reversed(prose_amounts(joins)):
                    start,end=amount['span'];joins=joins[:start]+joins[end:]
                if re.fullmatch(rule['complete_amount_joiners'],joins):
                    prefixes=(leading[boundary+1:],prefixes[1])
    if not all(_share_context(context,rule) for context in prefixes):return False
    for tail in (left[a[-1].end():],right[b[-1].end():]):
        for amount in reversed(prose_amounts(tail)):
            start,end=amount['span'];tail=tail[:start]+tail[end:]
        tail=re.sub(rule['tail_words'],'',tail)
        if re.sub(rule['punctuation'],'',tail):return False
    return True


def input_fact(plan,p,name,end,start,limits):
    rows=[r for r in plan.get('source_facts',[]) if r.get('account')==name and r.get('period')==end
          and r.get('scope')==p.get('scope') and complete(r.get('identity',{}))
          and r['identity']['entity']==plan.get('issuer_name') and r['identity']['dimension']=='RMB'
          and r['identity']['level']=='account' and not r['identity']['members']
          and tuple(r['identity']['limits'])==tuple(limits) and r['identity']['perimeter']=='whole_account'
          and r['identity']['role'] in ('statement','analysis')
          and (not start or r['identity'].get('start')==start)]
    if not rows:return None,'derived_input_missing'
    if len({identity_key(r['identity']) for r in rows})!=1:return None,'derived_input_identity_ambiguous'
    if any(r.get('identity_incomplete_peer') for r in rows):return None,'derived_input_identity_incomplete'
    if len({Decimal(r['value']) for r in rows})!=1:return None,'derived_input_conflict'
    return rows[0],None


def comparable(inputs,kind):
    if not inputs:return False
    if kind not in ('delta','rate','share','sum') or kind!='sum' and len(inputs)!=2:return False
    dimensions=['entity','scope','measure','limits','perimeter','level','members','dimension']
    dimensions+=['account'] if kind in ('delta','rate') else ['start','end']
    if any(any(r['identity'].get(k)!=inputs[0]['identity'].get(k) for k in dimensions) for r in inputs[1:]):return False
    if kind in ('delta','rate') and inputs[0]['identity']['measure']=='flow':
        # A year-on-year interval must retain its month/day boundaries.
        a,b=[r['identity'] for r in inputs]
        if a['start'][4:]!=b['start'][4:] or a['end'][4:]!=b['end'][4:]:return False
    return True


def direction_edits(text,p,span):
    """Use a named direction token only inside this amount's comma clause."""
    if not p.get('derivation') or p['derivation']['kind'] not in ('delta','rate'):return [],None
    lo=max(text.rfind(mark,0,span[0]) for mark in '，,。；;')+1
    matches=list(re.finditer(DERIVED_RULES['direction']['pattern'],semantic_text(text[lo:span[0]],(p.get('reporting_entity_literal'),))))
    if len(matches)!=1:return [],'derived_direction_ambiguous'
    m=matches[0]
    if m[0] in DERIVED_RULES['direction']['signed_tokens']:return [],None
    positive,negative,neutral=next(x for x in DERIVED_RULES['direction']['families'] if m[0] in x)
    value=Decimal(p['derivation']['signed_value']);replacement=positive if value>0 else negative if value<0 else neutral
    return [(lo+m.start(),lo+m.end(),replacement)] if replacement!=m[0] else [],None


def normalize_directions(text):
    return re.sub(DERIVED_RULES['direction']['pattern'],'@direction@',text)


def apply(plan):
    from .narrative_types import comparison_period
    prior={}
    for p in plan['positions']:
        if p['kind']!='prose':continue
        if p.get('value_type')=='share' and not literal_share_operands(p,plan.get('reporting_entity_literal') or plan.get('issuer_name')):
            reason='derived_share_operand_unconfirmed'
            p.update(expected=None,action='unresolved',source=None,reason=reason,
                calculation_status='unresolved',dependency_status='unresolved',dependency_reasons=[reason],
                derivation={'version':DERIVED_RULES['version'],'kind':'share','formula':DERIVED_RULES['formulas']['share'],
                    'inputs':[],'signed_value':None,'limits':tuple(p.get('identity',{}).get('limits',()))})
            prior[p.get('block')]=p
            continue
        if p.get('formula_inputs_verified') and not re.search(DERIVED_RULES['sum']['pattern'],p.get('text','')):
            p.update(calculation_status='calculated',dependency_status='resolvable',dependency_reasons=[])
            prior[p.get('block')]=p
            continue
        kind=p.get('value_type');text=p['text'];at=p['span'][0]
        local=re.split(r'[，,。；;]',semantic_text(text[:at],(plan.get('reporting_entity_literal') or plan.get('issuer_name'),)))[-1]
        components=None
        if kind in ('level','historical') and not re.search(r'历史|当年|原时点|历史快照',local):
            definition=re.search(DERIVED_RULES['sum']['pattern'],text)
            if definition and account(definition[1])==p['account']:
                names=[account(x) for x in re.split(r'[+＋]',definition[2])]
                if len(names)>1:kind='sum';components=names
        if kind not in ('delta','rate','share','sum'):
            prior[p.get('block')]=p;continue
        requests=[];reason=None;limits=tuple(sorted(set(p.get('identity',{}).get('limits',()))|{name for name,pattern,_,_ in LIMITS if re.search(pattern,local)}))
        if kind in ('delta','rate'):
            pe,start,reason=comparison_period(local,p.get('period'),p.get('start'))
            previous=prior.get(p.get('block'))
            if reason and kind=='rate' and previous and previous.get('derivation',{}).get('kind')=='delta':
                if p['account']==previous['account'] and re.fullmatch(DERIVED_RULES['rate_link']['pattern'],text[previous['span'][1]:at]):
                    base=previous['comparison'];pe,start,reason=base['end'],base['start'],base.get('reason')
                    limits=tuple(previous['derivation'].get('limits',()))
            p['comparison']={'end':pe,'start':start,'reason':reason}
            requests=[(p['account'],p.get('period'),p.get('start')),(p['account'],pe,start)]
        elif kind=='share':
            fraction=p.get('fraction',{});requests=[(fraction.get(k),p.get('period'),p.get('start')) for k in ('numerator','denominator')]
        else:
            if len(set(components))!=len(components) or not any(set(components)<=set(group) for group in DERIVED_RULES['sum']['disjoint_sets']):
                reason='derived_components_not_proven_disjoint'
            requests=[(name,p.get('period'),p.get('start')) for name in components]
        inputs=[]
        for name,end,start in requests:
            item,why=input_fact(plan,p,name,end,start,limits)
            if why:reason=reason or why
            elif item:inputs.append(item)
        if not reason and not comparable(inputs,kind):reason='derived_measure_or_interval_changed'
        if not reason and kind in ('delta','rate') and Decimal(inputs[1]['value'])<=0:reason='derived_nonpositive_denominator'
        value=calculate(kind,[Decimal(r['value']) for r in inputs]) if not reason else None
        if value is None:reason=reason or 'derived_nonpositive_denominator'
        p['derivation']={'version':DERIVED_RULES['version'],'kind':kind,'formula':DERIVED_RULES['formulas'][kind],
            'inputs':copy.deepcopy(inputs),'signed_value':str(value) if value is not None else None,'limits':limits}
        p['calculation_status']='unresolved' if reason else 'calculated'
        p['dependency_status']='unresolved' if reason else 'resolvable'
        p['dependency_reasons']=[reason] if reason else []
        if not reason and kind in ('delta','rate'):
            _,reason=direction_edits(text,p,p['span'])
        if reason:
            p.update(expected=None,action='unresolved',source=None,reason=reason,calculation_status='unresolved')
        else:
            tokens=list(re.finditer(DERIVED_RULES['direction']['pattern'],local))
            signed=bool(tokens and tokens[-1][0] in DERIVED_RULES['direction']['signed_tokens'])
            p.update(expected=str(abs(value) if kind in ('delta','rate') and not signed else value),action='update',reason=None,
                source={'source':'explicit_derived_formula','value':str(value),'inputs':copy.deepcopy(inputs)})
        prior[p.get('block')]=p
    return plan
