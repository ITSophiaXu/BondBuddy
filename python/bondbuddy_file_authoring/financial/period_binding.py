"""Bind period tokens to their own numeric references; never substitute by value."""
import re
from collections import defaultdict
from .primitives import periods,prose_amounts,clause_span,period_text,compact,within_declared_name
from .semantic_rules import PERIOD_RULES,PERIOD_VERSION


def known_entities(positions):
    names={p.get('reporting_entity_literal') or p.get('identity',{}).get('entity') for p in positions}
    return tuple(sorted((name for name in names if isinstance(name,str) and name and name!='unknown'),key=len,reverse=True))


def date_roles(text,context='prose',entities=()):
    result=[]
    for date in periods(text):
        lo,hi=date['span'];begin,end=clause_span(text,lo)
        if within_declared_name(text,date['span'],entities):
            result.append({**date,'role':'entity_name','binding_version':PERIOD_VERSION});continue
        prefix=text[begin:lo];suffix=compact(text[hi:end]).lstrip(',，')
        names=[compact(name) for name in entities if isinstance(name,str) and name and name!='unknown']
        actor=next((name for name in sorted(names,key=len,reverse=True) if suffix.startswith(name)),None)
        if actor:suffix=suffix[len(actor):]
        else:suffix=re.sub(PERIOD_RULES['event_actor']['pattern'],'',suffix,count=1)
        event=(re.search(PERIOD_RULES['event_before']['pattern'],prefix) or
               re.search(PERIOD_RULES['event_after']['pattern'],suffix))
        if event:role='event'
        elif re.search(r'(?:较|比)\s*$',prefix):role='comparison'
        elif context in ('caption','column_header','report_heading'):role='coverage'
        elif re.search(PERIOD_RULES['data_before']['pattern'],prefix):role='data'
        elif prose_amounts(suffix):role='interval' if date.get('start') or '年度' in date['raw'] else 'data'
        else:role='unbound'
        result.append({**date,'role':role,'binding_version':PERIOD_VERSION})
    return result


def source_report_dates(layout,owner):
    """Primary-only report coverage from original declarations, never targets."""
    rule=PERIOD_RULES['source_report_context'];front=[]
    for block in layout['blocks']:
        if block['kind']=='t':break
        if block['kind']=='p':front.append(block.get('text',''))
    found=[]
    for text,is_header in [(layout.get('headers',''),True),*((t,False) for t in front)]:
        value=compact(text)
        if re.fullmatch(PERIOD_RULES['entity_identifier']['pattern'],value):continue
        dates=date_roles(text,'report_heading',(owner,))
        dates=[d for d in dates if d['role']=='coverage']
        if not dates:continue
        residual=text
        for d in reversed(dates):residual=residual[:d['span'][0]]+residual[d['span'][1]:]
        title_residual=residual.replace(owner,'') if isinstance(owner,str) and owner and owner!='unknown' else residual
        permitted=(is_header or re.fullmatch(rule['label'],compact(residual)) or
            re.search(rule['financial_title'],value) and re.fullmatch(rule['title_tail'],compact(title_residual)))
        if permitted:found.extend({**d,'start':d.get('start') or (d['end'][:4]+'-01-01' if '年度' in d['raw'] else None)} for d in dates)
    return found


def freeze_period_requirements(positions,tables,baseline,issuer):
    """Keep otherwise unrepresented report periods without inventing a binding."""
    from .prose_locator import contexts
    rule=PERIOD_RULES['report_period_inventory'];blocks=baseline['blocks'];paths,_=contexts(blocks)
    prose=defaultdict(list);table_periods=defaultdict(set)
    specs={spec['id']:spec for spec in tables}
    for position in positions:
        if position['kind']=='prose':prose[position['block']].append(position)
        if position['kind']=='cell' and position.get('table') in specs:
            old=position.get('old') or {}
            if old.get('period'):table_periods[specs[position['table']]['baseline_block']].add(old['period'])
    for index,block in enumerate(blocks):
        if block['kind']!='p' or block.get('external') or not any(p[1]==rule['purpose'] for p in paths.get(block['block'],())):continue
        associated=None
        for following in blocks[index+1:]:
            text=compact(following.get('text',''))
            if following['kind']=='p' and (not text or re.fullmatch(r'(?:金额单位|单位)[:：]?(?:人民币)?(?:亿元|万元|元)',text)):continue
            if following['kind']=='t':associated=following['block']
            break
        for period in date_roles(block['text'],entities=(issuer,)):
            if period['role'] not in rule['roles']:continue
            lo,hi=period['span']
            if any(p.get('old_period')==period['end'] and p.get('clause_span',[0,0])[0]<=lo<p.get('clause_span',[0,0])[1] for p in prose[block['block']]):continue
            if associated is not None and period['end'] in table_periods[associated]:continue
            positions.append({'id':f"report-period:{block['block']}:{lo}:{hi}",'kind':'unlocated',
                'requirement_type':'report_period','block':block['block'],'span':[lo,hi],
                'clause_span':list(clause_span(block['text'],lo)),'old_period':period['end'],
                'account':'报告期间','scope':block.get('scope'),'period':period['end'],
                'old_literal':period['raw'],'period_role':period['role'],
                'expected':None,'action':'unresolved','reason':'financial_period_binding_unconfirmed'})


def bound_period_edits(text,positions,allow_implicit=False,skip=None):
    """Return (edits, reason); None edits veto the shared numeric transaction."""
    dates=date_roles(text,entities=known_entities(positions));amounts=prose_amounts(text);bound=defaultdict(list);by_span={}
    for position in positions:
        span=(position.get('target') or {}).get('span') or position.get('span')
        if span:by_span[tuple(span)]=position
    skipped=set()
    if skip:
        skipped={i for i,d in enumerate(dates) if skip[0]<=d['span'][0]<skip[1]}
    for amount in amounts:
        span=tuple(amount['span']);position=by_span.get(span)
        begin,end=clause_span(text,span[0])
        candidates=[(i,d) for i,d in enumerate(dates) if begin<=d['span'][0]<span[0] and d['role'] in ('data','interval')]
        selected=candidates[-1:] if candidates else []
        if position and position.get('period_count'):
            local=[(i,d) for i,d in candidates if d['span'][1]<=min((p.get('target') or {}).get('span',p.get('span',[span[0]]))[0] for p in positions
                   if tuple(p.get('group') or ())==tuple(position.get('group') or ()))]
            if len(local)==position['period_count'] and re.search(PERIOD_RULES['series']['pattern'],text[local[0][1]['span'][1]:span[0]]):
                selected=[local[position['period_index']]]
        if not selected:
            if position and allow_implicit and position.get('implicit_periods'):continue
            if position and position.get('action') in ('update','insert'):
                return None,'financial_period_binding_unconfirmed'
            continue
        index,date=selected[0]
        if index in skipped:continue
        bound[index].append(position)
    edits=[]
    for index,entries in bound.items():
        date=dates[index]
        updates=[p for p in entries if p and p.get('action') in ('update','insert') and p.get('expected') is not None]
        if not updates:continue
        desired={p['period'] for p in updates}
        if len(desired)!=1:return None,'financial_period_binding_ambiguous'
        target=next(iter(desired))
        if target==date['end']:continue
        if len(updates)!=len(entries):return None,'financial_period_shared_with_retained_or_unknown_value'
        if any(p.get('old_period') not in (None,date['end']) for p in updates):
            return None,'financial_period_binding_identity_conflict'
        starts={p.get('start') for p in updates}
        if len(starts)>1:return None,'financial_period_interval_conflict'
        lo,hi=date['span']
        edits.append((lo,hi,period_text(target,bool(date.get('start') or '年度' in date['raw']),next(iter(starts)))))
    return edits,None


def caption_pending(spec,positions):
    if spec.get('new_disclosure'):return False
    coverage=[d for d in date_roles(spec.get('title',''),'caption',known_entities(positions)) if d['role']=='coverage']
    return (bool(coverage) and spec.get('baseline_periods')!=spec.get('periods') and
            any(p.get('expected') is None for p in positions))


def annotate_plan(plan,baseline,issuer=None):
    blocks={b['block']:b for b in baseline['blocks']}
    used={p['block'] for p in plan['positions'] if p['kind']=='prose'}
    if issuer:
        plan['reporting_entity_literal']=issuer
        for position in plan['positions']:position['reporting_entity_literal']=issuer
    plan['period_binding_version']=PERIOD_VERSION
    plan['period_bindings']={str(bi):date_roles(blocks[bi]['text'],entities=(issuer or plan.get('issuer_name'),)) for bi in sorted(used) if bi in blocks}
    for spec in plan.get('tables',[]):
        positions=[p for p in plan['positions'] if p.get('table')==spec['id']]
        spec['caption_period_bindings']=date_roles(spec.get('title',''),'caption',known_entities(positions))
        if caption_pending(spec,positions):
            spec['period_binding_status']='unresolved'
            for position in positions:
                if position.get('action') in ('update','insert'):
                    position.update(action='unresolved',expected=None,reason='financial_caption_partial_coverage')
    return plan


def annotate_report(items,blocks,specs):
    by_block={b['block']:b for b in blocks};groups=defaultdict(list)
    for position in items:
        target=position.get('target') or {}
        if position['kind']=='prose' and target.get('span') and target.get('block') in by_block:
            text=by_block[target['block']]['text'];lo,hi=clause_span(text,target['span'][0])
            groups[(target['block'],lo,hi)].append(position)
    for (bi,lo,hi),positions in groups.items():
        text=by_block[bi]['text'][lo:hi]
        local=[{**p,'target':{**p['target'],'span':[x-lo for x in p['target']['span']]}} for p in positions]
        implicit=all(p.get('implicit_periods') and p.get('source_periods') for p in positions)
        _,reason=bound_period_edits(text,local,allow_implicit=implicit)
        if reason:
            for position in positions:
                if position.get('action') in ('update','insert') and position['verdict'] in ('correct','missing','wrong'):
                    position.update(verdict='unresolved',reason=reason)
    for spec in specs:
        positions=[p for p in items if p.get('table')==spec['id']]
        if spec.get('period_binding_status')=='unresolved' or caption_pending(spec,positions):
            for position in positions:
                if position.get('action') in ('update','insert'):
                    position.update(verdict='unresolved',reason='financial_caption_partial_coverage')
