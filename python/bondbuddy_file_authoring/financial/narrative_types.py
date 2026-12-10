"""Typed numeric requirements and a generation-time immutable denominator."""
import calendar
from collections import Counter,defaultdict
from decimal import Decimal
import hashlib,json,re
from .primitives import account,compact,periods,semantic_text,PRIMARY_ACCOUNTS,ALIASES
from .fact_identity import complete,identity_key,compatible
from .semantic_rules import NARRATIVE_RULES as RULES,NARRATIVE_VERSION

VALUE_TYPES=('level','delta','rate','share','subset','constraint','other_entity','historical')
REASON_CODES=('location_unresolved','identity_unresolved','source_missing','source_conflict',
              'dependency_missing','dependency_ambiguous','calculation_pending','retained_constraint',
              'retained_historical','independent_review_pending','evidence_unresolved')


def inventory(positions):
    ids=[p['id'] for p in positions]
    if len(set(ids))!=len(ids):raise ValueError('financial_inventory_duplicate_id')
    return {'version':NARRATIVE_VERSION,'total':len(ids),'position_ids':sorted(ids),'ids_sha256':hashlib.sha256(
        json.dumps(sorted(ids),ensure_ascii=False,separators=(',',':')).encode()).hexdigest()}


def comparison_period(text,end,start=None):
    if not end:return None,None,'comparison_current_period_missing'
    y,m,d=map(int,end.split('-'))
    if re.search(RULES['year_end_base']['pattern'],text):return f'{y-1:04d}-12-31',None,None
    if re.search(RULES['year_on_year_base']['pattern'],text):
        pe=f'{y-1:04d}-{m:02d}-{min(d,calendar.monthrange(y-1,m)[1]):02d}'
        return pe,f'{int(start[:4])-1:04d}'+start[4:] if start else None,None
    dates=[dt for match in re.finditer(RULES['explicit_base']['pattern'],text) for dt in periods(text[match.end():])[:1]]
    if len({d['end'] for d in dates})==1:return dates[0]['end'],dates[0].get('start'),None
    return None,None,'comparison_base_not_explicit'


def classification(position,issuer=''):
    text=position.get('text','');lo,hi=position.get('span',(len(text),len(text)))
    view=semantic_text(text,(issuer,));prefix=view[:lo]
    local=re.split(r'[，,。；;]',prefix)[-1]
    if position.get('other_entity'):return 'other_entity',local
    if re.search(RULES['constraint']['pattern'],local):return 'constraint',local
    if position.get('unit')=='%' and re.search(RULES['share']['pattern'],local):return 'share',local
    if position.get('unit')=='%' and re.search(RULES['rate']['pattern'],local):return 'rate',local
    if re.search(RULES['delta']['pattern'],local):return 'delta',local
    if re.search(RULES['subset']['pattern'],local):return 'subset',local
    if re.search(RULES['historical']['pattern'],local) or position.get('action')=='retain' and position.get('old_period'):
        return 'historical',local
    return 'level',local


def _dependency(plan,position,role,name,pe,start=None):
    records=[r for r in plan.get('source_facts',[]) if r.get('account')==name and r.get('period')==pe
             and r.get('scope')==position.get('scope') and complete(r.get('identity',{}))
             and r['identity']['entity']==plan.get('issuer_name') and r['identity']['level']=='account'
             and not r['identity']['members'] and not r['identity']['limits']
             and r['identity']['dimension']=='RMB' and (not start or r.get('start')==start)]
    keys={identity_key(r['identity']) for r in records}
    reason='dependency_source_missing' if not records else 'dependency_identity_ambiguous' if len(keys)!=1 else (
        'dependency_source_conflict' if len({Decimal(r['value']) for r in records})!=1 else None)
    return {'role':role,'account':name,'period':pe,'start':start,'status':'unresolved' if reason else 'resolvable',
            'reason':reason,'identity':records[0]['identity'] if not reason else None}


def annotate(plan):
    counts=Counter();ambiguous_counts=Counter();prior=defaultdict(list)
    names=sorted(PRIMARY_ACCOUNTS|set(ALIASES),key=len,reverse=True)
    labels=re.compile('|'.join(re.escape(n) for n in names))
    for p in plan['positions']:
        if p['kind']!='prose' and not str(p['id']).startswith('unlocated-prose:'):continue
        kind,local=classification(p,plan.get('reporting_entity_literal') or plan.get('issuer_name',''))
        p['value_type']=kind;p['type_version']=NARRATIVE_VERSION;counts[kind]+=1
        p['classification_evidence']=local
        dependencies=[];reasons=[]
        if kind in ('delta','rate'):
            pe,start,reason=comparison_period(local,p.get('period'),p.get('start'))
            previous=prior[p.get('block')][-1:]
            if reason and kind=='rate' and previous:
                before=previous[0]
                gap=p.get('text','')[before.get('span',(0,0))[1]:p.get('span',(0,0))[0]]
                if (before.get('value_type')=='delta' and before.get('account')==p.get('account') and
                    before.get('period')==p.get('period') and before.get('scope')==p.get('scope') and
                    re.fullmatch(RULES['rate_anaphora']['pattern'],gap)):
                    base=before.get('comparison',{});pe,start,reason=base.get('end'),base.get('start'),base.get('reason')
            p['comparison']={'end':pe,'start':start,'reason':reason}
            dependencies=[_dependency(plan,p,'current',p['account'],p.get('period'),p.get('start')),
                          _dependency(plan,p,'comparison',p['account'],pe,start)]
            if reason:reasons.append(reason)
            p['calculation_status']='pending_pr8'
        elif kind=='share':
            hits=[account(m[0]) for m in labels.finditer(compact(local))]
            denominator=hits[-1] if hits else None
            previous=prior[p.get('block')]
            explicit=[account(m[0]) for m in labels.finditer(compact(local.rsplit('占',1)[0]))] if '占' in local else []
            numerator=(explicit[-1] if explicit else p['account'].split('/')[0] if '/占' in p['account'] else
                       previous[-1]['account'] if previous and previous[-1]['value_type']=='level' else None)
            p['fraction']={'numerator':numerator,'denominator':denominator}
            dependencies=[_dependency(plan,p,'numerator',numerator,p.get('period'),p.get('start')),
                          _dependency(plan,p,'denominator',denominator,p.get('period'),p.get('start'))]
            p['calculation_status']='pending_pr8'
        elif kind=='subset':
            matches=[r for r in plan.get('source_facts',[]) if compatible(p.get('identity',{}),r.get('identity',{}))]
            resolved=bool(matches) and len({Decimal(r['value']) for r in matches})==1
            dependencies=[{'role':'subset_identity','status':'resolvable' if resolved else 'unresolved',
                'identity':p.get('identity') if resolved else None,
                'reason':None if resolved else 'subset_membership_evidence_required'}]
        elif kind=='constraint':
            dependencies=[{'role':'original_constraint','status':'resolvable'}]
        elif kind=='other_entity':
            dependencies=[{'role':'other_entity_identity_and_source','status':'unresolved','reason':'other_entity_source_required'}]
        else:
            dependencies=[{'role':'historical_snapshot' if kind=='historical' else 'reported_fact',
                           'status':'resolvable' if p.get('expected') is not None else 'unresolved',
                           'reason':('reported_measure_or_qualifier_unresolved' if p.get('reason')=='narrative_delta_or_subset' else p.get('reason')) if p.get('expected') is None else None}]
        reasons.extend(d.get('reason') or 'dependency_missing' for d in dependencies if d['status']=='unresolved')
        p['dependencies']=dependencies;p['dependency_status']='unresolved' if reasons else 'resolvable'
        p['dependency_reasons']=list(dict.fromkeys(reasons))
        if p.get('reason')=='narrative_delta_or_subset':
            p['previous_classification']='ambiguous';ambiguous_counts[kind]+=1
            p['reason']='narrative_'+kind+':'+(','.join(p['dependency_reasons']) or 'derived_calculation_pending')
        if p['kind']=='prose':prior[p.get('block')].append(p)
    plan['inventory']=inventory(plan['positions']);plan['type_counts']=dict(sorted(counts.items()))
    plan['ambiguous_type_counts']=dict(sorted(ambiguous_counts.items()))
    return plan


def reason_code(position):
    reason=position.get('reason') or ''
    if position.get('verdict') in ('uncovered','missing') and not position.get('target'):return 'location_unresolved'
    if 'independent' in reason:return 'independent_review_pending'
    if 'conflict' in reason:return 'source_conflict'
    if 'identity' in reason:return 'identity_unresolved'
    if 'source' in reason and ('missing' in reason or 'unconfirmed' in reason):return 'source_missing'
    if position.get('dependency_status')=='unresolved':return 'dependency_missing'
    if position.get('calculation_status')=='pending_pr8':return 'calculation_pending'
    if position.get('value_type')=='constraint':return 'retained_constraint'
    if position.get('value_type')=='historical':return 'retained_historical'
    return 'evidence_unresolved'


def annotate_audit(plan,items):
    expected=inventory(plan['positions']);actual=inventory(items)
    if plan.get('inventory',expected)!=expected or expected!=actual:raise ValueError('financial_inventory_changed')
    for p in items:
        if p['verdict'] in ('unresolved','uncovered'):
            if not p.get('reason'):p['reason']='financial_position_evidence_unresolved'
            p['reason_code']=reason_code(p)
    return actual


def reason_counts(items):
    return dict(sorted(Counter(reason_code(p) for p in items if p['verdict']!='correct').items()))


def frozen_pending(plan,reason):
    """Even a rejected/corrupt intermediate plan cannot erase frozen IDs."""
    positions={p['id']:p for p in plan.get('positions',[])}
    ids=(plan.get('inventory') or {}).get('position_ids',list(positions))
    return [{**positions.get(ident,{'id':ident,'kind':'unlocated','account':'未定位财务位置',
             'scope':None,'period':None,'expected':None,'action':'unresolved'}),
             'verdict':'unresolved','target':None,'reason':reason,'reason_code':'evidence_unresolved'} for ident in ids]
