"""Bind every frozen position to one complete identity, preserving all IDs."""
import copy
from decimal import Decimal, ROUND_HALF_UP
from .fact_identity import make_identity, with_entity, complete, compatible, identity_token, identity_key, UNKNOWN, DIMENSIONS
from .primitives import compact,entity_literal
from .semantic_rules import ROLE_EQUIVALENCE


def matching_records(identity,index):
    candidates=list(index.get(identity_key(identity),[]))
    if identity.get('role') in ('statement','analysis'):
        alternate={**identity,'role':'analysis' if identity['role']=='statement' else 'statement'}
        candidates.extend(index.get(identity_key(alternate),[]))
    return [r for r in candidates if compatible(identity,r['identity'])]


def verified_existing_ratio(position,index):
    formula=position.get('source') or {}
    inputs=formula.get('inputs',[])
    if ('existing_composition_ratio' not in ROLE_EQUIVALENCE or
        formula.get('source')!='composition_ratio' or len(inputs)!=2):return False
    identities=[item.get('identity',{}) for item in inputs]
    if not all(complete(identity) for identity in identities):return False
    shared=('entity','scope','start','end','measure','members','perimeter','role','level','limits','dimension')
    if any(identities[0].get(k)!=identities[1].get(k) for k in shared):return False
    if identities[0]['dimension']!='RMB' or identities[0]['limits']:return False
    if any(identities[0][k]!=position['identity'][k] for k in ('entity','scope','start','end')):return False
    for item in inputs:
        matches=matching_records(item['identity'],index)
        if not matches or any(r.get('identity_incomplete_peer') for r in matches):return False
        if any(Decimal(r['value'])!=Decimal(item['value']) for r in matches):return False
    return Decimal(inputs[1]['value'])>0 and Decimal(position['expected'])==Decimal(inputs[0]['value'])/Decimal(inputs[1]['value'])*100


def verified_formula_inputs(position,index):
    source=position.get('source') or {}
    if source.get('source') not in ('project_formula','narrative_ratio') or not source.get('inputs'):return False
    def leaves(record):
        return [v for item in record['inputs'] for v in leaves(item)] if record.get('inputs') else [record]
    for record in leaves(source):
        ident=record.get('identity',{})
        if not complete(ident):return False
        if any(ident.get(k)!=position['identity'].get(k) for k in ('entity','scope','end','limits')):return False
        if ident['measure']=='flow' and ident.get('start')!=position.get('start'):return False
        matches=matching_records(ident,index)
        if not matches or any(r.get('identity_incomplete_peer') for r in matches):return False
        if any(Decimal(r['value'])!=Decimal(record['value']) for r in matches):return False
    return source.get('value')==position.get('expected')


def finalize_identity_plan(plan,data,baseline):
    issuer=entity_literal(data.get('target',{}).get('issuer_name',''))
    plan['issuer_name']=issuer
    tables={b['block']:b for b in baseline['blocks'] if b['kind']=='t'}
    specs={s['id']:s for s in plan.get('tables',[])}
    records=plan.get('source_facts',[])
    wanted={x.get('end') for x in (data.get('target',{}).get('details') or {}).get('target_reporting_periods',[])}
    for record in records:
        # A pre-existing explicit report-format mapping carries its proven
        # original label; it is not a global operating-revenue alias.
        if record.get('mapping')=='explicit_main_statement_revenue_total' and record.get('identity'):
            record['identity']={**record['identity'],'account':record['account']}
    index={}
    for record in records:
        if record.get('identity'):index.setdefault(identity_key(record['identity']),[]).append(record)
    for p in plan['positions']:
        if p['kind']=='unlocated':
            p['identity']={key:UNKNOWN for key in DIMENSIONS}
            continue
        if p['kind']=='cell':
            table=tables.get(specs.get(p.get('table'),{}).get('baseline_block'),{})
            field={**p,'label':p.get('label',p['account'])}
            identity=with_entity(p.get('identity') or make_identity({**table,'_target_analysis':'财务' in table.get('section','')},field),issuer)
        else:
            lo,hi=p.get('clause_span',(0,len(p.get('text',''))))
            text=p.get('text','')[lo:hi]
            identity=make_identity({'family':'metrics','title':text},
                                   {**p,'label':p['account']},issuer=issuer or UNKNOWN)
            if p.get('other_entity'):identity['entity']=UNKNOWN
        identity['end']=p.get('period') or UNKNOWN
        if identity.get('measure')=='flow':identity['start']=p.get('start')
        p['identity']=identity
        p['id']+=':'+identity_token(identity)
        # Constraints and explicit historical/foreign retention do not become
        # current issuer updates just because a similarly named source exists.
        if p['kind']=='prose' and p['action']=='retain':continue
        if p['kind']=='prose' and p.get('reason')=='narrative_delta_or_subset':continue
        if p['action']=='retain_absence' and p.get('expected') is None:continue
        if not complete(identity):
            missing=[key for key in DIMENSIONS if identity.get(key,UNKNOWN)==UNKNOWN or
                     isinstance(identity.get(key),(tuple,list)) and UNKNOWN in identity[key]]
            p.update(expected=None,action='unresolved',source=None,
                     reason='financial_identity_unknown:'+','.join(missing or ['period_start']))
            continue
        if verified_existing_ratio(p,index):continue
        if verified_formula_inputs(p,index):
            p['formula_inputs_verified']=True
            continue
        matches=matching_records(identity,index)
        if any(r.get('identity_incomplete_peer') for r in matches):
            p.update(expected=None,action='unresolved',source=None,reason='financial_source_identity_incomplete')
            continue
        if not matches:
            if not (p['action']=='retain' and wanted and p.get('period') not in wanted):
                p.update(expected=None,action='unresolved',source=None,reason='financial_identity_source_unconfirmed')
            continue
        quantum=max(Decimal(r.get('quantum','.01')) for r in matches)
        values={(Decimal(r['value'])/quantum).quantize(Decimal(1),rounding=ROUND_HALF_UP) for r in matches}
        if len(values)!=1:
            p.update(expected=None,action='unresolved',source=None,reason='financial_identity_source_conflict')
            continue
        # At this point every candidate has the same physical identity. A
        # preferred representation may be chosen without changing that identity.
        chosen=max(matches,key=lambda r:r.get('priority',0))
        p.update(expected=chosen['value'],source=copy.deepcopy(chosen),action='insert' if p['action']=='insert' else 'update')
    assert len({p['id'] for p in plan['positions']})==len(plan['positions']), 'financial_position_identity_not_unique'
    return plan
