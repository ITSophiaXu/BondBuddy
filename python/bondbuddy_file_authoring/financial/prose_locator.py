"""Conservative, typed citation alignment and minimal fact-only recovery."""
import re
from collections import defaultdict,Counter
from functools import lru_cache
from decimal import Decimal
from .primitives import account,PRIMARY_ACCOUNTS,ALIASES,prose_amounts,periods,semantic_text,compact,clause_span,period_text,display,scope
from .semantic_rules import LOCATOR_RULES as RULES,LIMITS,MEASURES
from .narrative_types import classification
from .derived import direction_edits


@lru_cache(maxsize=4096)
def tokens(text):
    for d in reversed(periods(text)):text=text[:d['span'][0]]+text[d['span'][1]:]
    text=re.sub(r'\d[\d,.，．]*','',compact(text))
    chunks=re.findall(r'[\u4e00-\u9fff]+|[A-Za-z]+',text)
    return frozenset(piece[i:i+2] for piece in chunks for i in range(max(1,len(piece)-1)))


def similarity(a,b):
    a,b=tokens(a),tokens(b)
    return len(a&b)/max(1,min(len(a),len(b)))


def contexts(blocks):
    from .parsing import heading_rank
    from lxml import etree as E
    from .primitives import q
    stack=[];counts=Counter();result={};groups=defaultdict(list)
    for b in blocks:
        rank=(b.get('heading_rank') if 'heading_rank' in b else heading_rank(E.Element(q('p')),b.get('text','')) if '。' not in b.get('text','') and not prose_amounts(b.get('text','')) else None) if b['kind']=='p' else None
        if rank:
            text=b['text']
            while stack and stack[-1][0]>=rank:stack.pop()
            purpose=next((name for name,pattern in RULES['purposes'] if re.search(pattern,text)),'outline')
            prefix=tuple(stack);counts[(prefix,rank,purpose)]+=1
            stack.append((rank,purpose,counts[(prefix,rank,purpose)]))
        path=tuple(stack);result[b['block']]=path;groups[path].append(b)
    return result,groups


def annotate(plan,baseline):
    paths,groups=contexts(baseline['blocks']);by_id={b['block']:b for b in baseline['blocks']}
    for p in plan['positions']:
        if p['kind']!='prose':continue
        path=paths.get(p['block'],());peers=groups[path];index=next(i for i,b in enumerate(peers) if b['block']==p['block'])
        neighbours=[b['text'] for b in peers[max(0,index-1):index+2] if b['kind']=='p']
        p['locator']={'version':RULES['version'],'path':path,'relative':index/max(1,len(peers)-1),
                      'neighbours':neighbours,'section_size':len(peers)}
    return plan


def _qualifiers(text,issuer):
    value=semantic_text(text,(issuer,))
    return (tuple(sorted(n for n,pattern,_,_ in LIMITS if re.search(pattern,value))),
            tuple(sorted(n for n,pattern,_,_ in MEASURES if re.search(pattern,value))))


@lru_cache(maxsize=4096)
def _references(text,current_scope,names,issuer):
    view=semantic_text(text,(issuer,));result=[]
    labels=re.compile('|'.join(re.escape(n) for n in sorted(names,key=len,reverse=True)))
    for m in prose_amounts(text):
        lo,hi=clause_span(text,m['span'][0]);prefix=view[lo:m['span'][0]];hits=list(labels.finditer(prefix))
        if not hits:continue
        raw_name=hits[-1][0];name=account(raw_name)
        local=re.split(r'[，,]',prefix)[-1]
        foreign=bool(re.search(RULES['foreign'],prefix))
        legal=re.findall(r'[^，,。；;\s]+(?:有限责任公司|股份有限公司|有限公司)',view[lo:m['span'][0]])
        if legal:foreign=True
        kind,_=classification({'text':text,'span':m['span'],'unit':m['unit'],'other_entity':foreign},issuer)
        if kind=='share' and '占' in prefix:
            left,right=prefix.rsplit('占',1);ns=list(labels.finditer(left));ds=list(labels.finditer(right))
            if ns and ds:name=account(ns[-1][0])
        # A retained historical snapshot can be lexically ordinary; its date
        # is checked later, while level/delta/rate/share remain distinct.
        dates=[d for d in periods(view[lo:m['span'][0]]) if not re.search(r'(?:较|比)\s*$',view[lo:lo+d['span'][0]])]
        result.append({**m,'account':name,'value_type':kind,'qualifiers':_qualifiers(text[lo:hi],issuer),
            'scope':scope(prefix) or current_scope or 'consolidated','period':dates[-1]['end'] if dates else None,
            'paragraph':text,'foreign':foreign})
    from .prose_series import annotate as literal_series
    return tuple(literal_series(result,text,names,issuer))


def references(block,names,issuer):
    return [{**r,'block':block['block']} for r in _references(block['text'],block.get('scope'),tuple(sorted(names)),issuer)]


def original_paragraphs(root, original, author):
    """Prove paragraph ancestry from immutable input, without trusting Word IDs.

    Mark private copies, reject only this task's revisions, and compare the
    whole manuscript and every body block. Return current RAW body indices;
    accepting revisions can remove preceding paragraphs and change indices.
    """
    import copy
    from ..check import resolve_revisions,signature
    from .primitives import q
    if original is None or not author:return {}
    marked=copy.deepcopy(root);marker='bb-private-prose-origin'
    for bi,node in enumerate(marked.find(q('body'))):
        if node.tag in (q('p'),q('tbl')):node.set(marker,str(bi))
    try:
        rejected=resolve_revisions(copy.deepcopy(marked),False,author)
        if signature(rejected)!=signature(original):return {}
        old=list(original.find(q('body')));actual=list(rejected.find(q('body')))
        if len(old)!=len(actual) or any(a.tag!=b.tag or signature(a)!=signature(b) for a,b in zip(old,actual)):return {}
        ancestry={bi:int(node.get(marker)) for bi,node in enumerate(actual)
                  if node.tag==q('p') and node.get(marker) is not None}
        accepted=resolve_revisions(marked,True)
    except ValueError:return {}
    surviving={int(node.get(marker)) for node in accepted.find(q('body'))
               if node.tag==q('p') and node.get(marker) is not None}
    return {old:raw for old,raw in ancestry.items() if raw in surviving}


def _series_agrees(position,references,peers):
    count=position['period_count']
    if len(peers)!=count or {p.get('period_index') for p in peers}!=set(range(count)):return False
    for p in peers:
        name=p['account'].split('/')[-1]
        expected_kind=p.get('value_type','level')
        qualifiers=_qualifiers(p['text'][slice(*p['clause_span'])],p.get('reporting_entity_literal'))
        choices=[r for r in references if r.get('_literal_series',())[:2]==(p['period_index'],count)
                 and r['account']==name and r['unit']==p['unit'] and r['scope']==p['scope'] and not r['foreign']
                 and r['qualifiers']==qualifiers and
                 (r['value_type']==expected_kind or expected_kind=='historical' and r['value_type']=='level')]
        if len(choices)!=1 or choices[0]['period'] not in {p.get('old_period'),p.get('period')}:return False
    return True


def locate(plan,blocks,provenance=None):
    issuer=plan.get('reporting_entity_literal') or plan.get('issuer_name');paths,groups=contexts(blocks)
    captions={blocks[i-1]['block'] for i,b in enumerate(blocks) if i and b['kind']=='t' and blocks[i-1]['kind']=='p'}
    names={*PRIMARY_ACCOUNTS,*ALIASES,*(p['account'].split('/')[-1] for p in plan['positions'] if p['kind']=='prose')}
    index=defaultdict(list);paragraphs={b['block']:b for b in blocks if b['kind']=='p'}
    refs={bi:references(b,names,issuer) for bi,b in paragraphs.items()}
    for bi,items in refs.items():
        for ref in items:index[(paths[bi],ref['account'])].append(ref)
    result={};series_groups=defaultdict(list)
    for row in plan['positions']:
        if row.get('kind')=='prose' and row.get('period_count'):
            series_groups[(row['block'],repr(row.get('group')))].append(row)
    for p in plan['positions']:
        if p['kind']!='prose' or not p.get('locator'):continue
        raw_path=p['locator']['path'];path=tuple(tuple(x) for x in raw_path)
        kind=p.get('value_type','level');wanted_qualifiers=_qualifiers(p['text'][slice(*p['clause_span'])],issuer)
        name=((p.get('fraction') or {}).get('numerator') if kind=='share' else None) or (p['account'].split('/')[0] if '/占' in p['account'] else p['account'].split('/')[-1])
        # Only the independently supplied immutable original can provide this
        # map. Model attributes and layout/plan JSON never supply ancestry.
        original_block=(provenance or {}).get(p['block']);parent=paragraphs.get(original_block)
        if (parent and not parent.get('external') and p.get('source') and p.get('expected') is not None
                and not p.get('other_entity') and kind!='constraint'):
            own=[]
            for ref in refs.get(original_block,()):
                series=ref.get('_literal_series')
                if p.get('period_count') and (not series or series[:2]!=(p.get('period_index'),p['period_count'])):continue
                actual_kind='historical' if kind=='historical' and ref['value_type']=='level' else ref['value_type']
                if (ref['account']==name and not ref['foreign'] and ref['scope']==p['scope']
                    and actual_kind==kind and ref['unit']==p['unit'] and ref['qualifiers']==wanted_qualifiers
                    and ref['period'] in {p.get('old_period'),p.get('period')}):own.append(ref)
            if len(own)==1 and (not p.get('period_count') or
                    _series_agrees(p,refs.get(original_block,()),series_groups[(p['block'],repr(p.get('group')))])):
                result[p['id']]={'status':'located','reference':own[0]};continue
            if len(own)>1:
                result[p['id']]={'status':'ambiguous','reason':'prose_multiple_original_references'};continue
        if p.get('period_count'):
            result[p['id']]={'status':'ambiguous','reason':'prose_series_literal_binding_unconfirmed'};continue
        if path not in groups:
            result[p['id']]={'status':'ambiguous','reason':'prose_section_unconfirmed'};continue
        candidates=[];same_identity=[]
        for ref in index.get((path,name),[]):
            if ref['foreign'] or ref['scope']!=p['scope'] or ref['qualifiers']!=wanted_qualifiers:continue
            actual_kind=ref['value_type']
            if kind=='historical' and actual_kind=='level':actual_kind='historical'
            if actual_kind!=kind:continue
            same_identity.append(ref)
            if ref['unit']!=p['unit']:continue
            score=similarity(p['text'],ref['paragraph'])
            if score<RULES['minimum_similarity']:continue
            peers=groups[path];ordinal=next(i for i,b in enumerate(peers) if b['block']==ref['block'])/max(1,len(peers)-1)
            if abs(ordinal-p['locator']['relative'])>RULES['relative_window'] and score<.5:continue
            candidates.append((score,ref))
        candidates.sort(key=lambda item:item[0],reverse=True)
        marker=re.match(r'^\s*(\d+)[、.]',p['text'])
        if marker:
            numbered=[item for item in candidates if (m:=re.match(r'^\s*(\d+)[、.]',item[1]['paragraph'])) and m[1]==marker[1]]
            if numbered:candidates=numbered
        if candidates and (len(candidates)==1 or candidates[0][0]-candidates[1][0]>RULES['tie_margin']):
            ref=candidates[0][1];result[p['id']]={'status':'located','reference':ref}
        elif same_identity or any(not r['foreign'] and r['value_type']==kind for r in index.get((path,name),[])):
            result[p['id']]={'status':'ambiguous','reason':'prose_multiple_or_weak_candidates'}
        else:
            # Recover at an existing unique nearby paragraph. Never insert into
            # another section or invent a reason/evaluation from deleted prose.
            anchors=[]
            for b in groups[path]:
                if b['kind']!='p' or b.get('heading_rank') or b['block'] in captions or not b['text'].strip():continue
                score=max(similarity(n,b['text']) for n in p['locator']['neighbours'])
                if score>=RULES['minimum_similarity']:anchors.append((score,b))
            anchors.sort(key=lambda item:item[0],reverse=True)
            anchor=anchors[0][1]['block'] if anchors and (len(anchors)==1 or anchors[0][0]-anchors[1][0]>RULES['tie_margin']) else None
            result[p['id']]={'status':'deleted','anchor':anchor,'reason':'prose_fact_deleted' if anchor is not None else 'prose_deleted_anchor_unconfirmed'}
    # One physical citation cannot discharge multiple frozen requirements.
    used=defaultdict(list)
    for ident,row in result.items():
        if row['status']=='located':used[(row['reference']['block'],tuple(row['reference']['span']))].append(ident)
    for ids in used.values():
        if len(ids)>1:
            for ident in ids:result[ident]={'status':'ambiguous','reason':'prose_shared_citation'}
    return result


def audit_positions(plan,blocks,items,provenance=None):
    located=locate(plan,blocks,provenance)
    for p in items:
        entry=located.get(p['id'])
        if not entry:continue
        if (p.get('period_count') and not (entry.get('reference') or {}).get('_literal_series') or
                p.get('other_entity') or p.get('value_type')=='constraint'):
            p['location_status']='located' if p.get('target') and p['target'].get('span') else 'ambiguous'
            continue
        p['location_status']=entry['status']
        if p.get('expected') is None:continue
        if entry['status']=='located':
            r=entry['reference'];p['target']={'block':r['block'],'span':r['span'],'text':r['literal']}
            correct=r['value']==Decimal(display(p['expected'],p['unit'],p['precision']).replace(',','')) and r['period']==p['period']
            edits,reason=direction_edits(r['paragraph'],p,r['span'])
            p.update(verdict='unresolved' if reason else 'correct' if correct and not edits else 'missing' if p.get('action')=='update' and r['period']==p.get('old_period') else 'wrong',reason=reason)
        elif entry['status']=='deleted':
            p.update(verdict='missing',target={'block':entry['anchor'],'deleted':True} if entry['anchor'] is not None else None,reason=entry['reason'])
        else:p.update(verdict='uncovered',target=None,reason=entry['reason'])
    return items


def minimal_clause(p):
    if p.get('expected') is None or not p.get('source') or p.get('other_entity'):return None
    name=p['account'];derivation=p.get('derivation');kind=derivation.get('kind') if derivation else 'level'
    if p.get('identity',{}).get('members'):return None
    # Only a mechanically expressible fact is restored; qualifiers without a
    # reversible phrase remain pending rather than disappearing from the list.
    if p.get('identity',{}).get('limits'):return None
    date=period_text(p['period'],bool(p.get('start')),p.get('start'))
    owner='发行人母公司' if p['scope']=='parent' else '发行人合并'
    value=display(p['expected'],p['unit'],p['precision'])+p['unit']
    if kind=='share':
        fraction=p.get('fraction',{});n=fraction.get('numerator');d=fraction.get('denominator')
        return f'截至{date}，{owner}{n}占{d}的比例为{value}。' if n and d else None
    if '/' in name:return None
    if kind in ('delta','rate'):
        base=p.get('comparison',{}).get('end')
        if not base:return None
        sign=Decimal(derivation['signed_value']);word=('增加' if sign>0 else '减少' if sign<0 else '变动') if kind=='delta' else ('增幅' if sign>0 else '减幅' if sign<0 else '变动率')
        if Decimal(p['expected'])==sign:word='变动额' if kind=='delta' else '变动率'
        return f'{date}，{owner}{name}较{period_text(base)}{word}为{value}。'
    if kind=='sum':
        parts=[r.get('account') or r['identity']['account'] for r in derivation.get('inputs',[])]
        return f'{date}，{owner}{name}为{value}，{name}='+ '+'.join(parts)+'。' if parts else None
    return f'截至{date}，{owner}{name}为{value}。'
