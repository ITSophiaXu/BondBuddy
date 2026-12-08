"""XML transactions grouped by shared headers, rows, clauses and equations."""
import copy
import re
from collections import defaultdict
from lxml import etree as E
from .word_patch import q,paragraph_text,Patcher
from .direct_financial_review import scan,EQUATIONS


def clauses(text):
    return re.findall(r'[^。；;]*[。；;]|[^。；;]+$',text)


def _transplant(node,replacement):
    node.attrib.clear();node.attrib.update(replacement.attrib)
    node[:]=[copy.deepcopy(child) for child in replacement]


def _commit_existing_groups(root,candidate,reviewer,author):
    before=copy.deepcopy(root);old=before.find(q('body'));new=candidate.find(q('body'))
    if len(old)!=len(new):raise ValueError('financial_transaction_structure_unsupported')
    changed={i for i in range(len(old)) if E.tostring(old[i])!=E.tostring(new[i])}
    units=set()
    for bi in sorted(changed):
        a,b=old[bi],new[bi]
        if a.tag==q('tbl'):
            rows_a=a.findall(q('tr'));rows_b=b.findall(q('tr'))
            shell_a=copy.deepcopy(a);shell_b=copy.deepcopy(b)
            for child in list(shell_a):
                if child.tag==q('tr'):shell_a.remove(child)
            for child in list(shell_b):
                if child.tag==q('tr'):shell_b.remove(child)
            row_changes=[i for i,(x,y) in enumerate(zip(rows_a,rows_b)) if E.tostring(x)!=E.tostring(y)]
            # Period/header/grid/inserted-row changes share the whole table.
            structural=(len(rows_a)!=len(rows_b) or E.tostring(shell_a)!=E.tostring(shell_b) or bi-1 in changed or
                any(re.search(r'\d{4}年|期末|期初|本期|上期',' '.join(paragraph_text(p) for p in rows_b[i].iter(q('p')))) for i in row_changes))
            if not structural and row_changes:units.update((bi,'row',i) for i in row_changes)
            else:units.add((bi,'block',0))
        elif a.tag==q('p') and bi+1 not in changed:
            ca,cb=clauses(paragraph_text(a)),clauses(paragraph_text(b))
            if len(ca)==len(cb) and len(ca)>1:
                units.update((bi,'clause',i) for i,(x,y) in enumerate(zip(ca,cb)) if x!=y)
            else:units.add((bi,'block',0))
        else:units.add((bi,'block',0))
    parents={u:u for u in units}
    def find(u):
        while parents[u]!=u:u=parents[u]
        return u
    def join(items):
        items=[u for u in items if u in parents]
        for u in items[1:]:parents[find(u)]=find(items[0])
    def unit_for(record):
        bi=record['block'];row=(bi,'row',record.get('row'))
        return row if row in units else (bi,'block',0)
    for bi in changed:
        if new[bi].tag==q('tbl'):
            j=bi-1;related=[(bi,'block',0)]
            while j in changed and new[j].tag==q('p'):
                related.extend(u for u in units if u[0]==j);j-=1
            join(related)
    observations=scan(candidate,reviewer.issuer,target=True,baseline_periods=reviewer.baseline_periods)
    for total,parts in EQUATIONS:
        by_context=defaultdict(list)
        for record in observations:
            k=record['key']
            if k and record['kind']=='cell' and k[2] in (total,*parts) and not k[3]:
                by_context[(k[0],k[1],k[4],k[5],k[8],k[9],k[10])].append(record)
        for records in by_context.values():
            if {r['key'][2] for r in records}=={total,*parts}:join(unit_for(r) for r in records)
    note_tables={r['block'] for r in observations if r['key'] and r['key'][7] in ('table_total','subtotal')}
    for bi in note_tables:join(u for u in units if u[0]==bi)
    groups=defaultdict(list)
    for u in units:groups[find(u)].append(u)
    transactions=[];outcomes={}
    for items in sorted(groups.values(),key=min):
        trial=copy.deepcopy(root);body=trial.find(q('body'));blocks={u[0] for u in items}
        for bi,kind,index in sorted(items):
            if kind=='row':_transplant(body[bi].findall(q('tr'))[index],new[bi].findall(q('tr'))[index])
            elif kind=='clause':
                from .financial.repair import try_replace
                text=paragraph_text(body[bi]);pieces=clauses(text);pieces[index]=clauses(paragraph_text(new[bi]))[index]
                if not try_replace(body[bi],text,''.join(pieces),Patcher(trial,True,author),author):
                    raise ValueError('financial_clause_transaction_unsupported')
            else:_transplant(body[bi],new[bi])
        passed,reason,count=reviewer.check(root,trial,blocks)
        if passed:
            target=root.find(q('body'))
            for bi in blocks:_transplant(target[bi],body[bi])
        for u in items:outcomes[u]='committed' if passed else 'rolled_back'
        transactions.append({'units':[list(u) for u in sorted(items)],'blocks':sorted(blocks),
            'status':'committed' if passed else 'rolled_back','reason':reason,'independently_compared':count})
    return transactions,outcomes


def commit_groups(root,candidate,reviewer,author,insertions=()):
    if not insertions:return _commit_existing_groups(root,candidate,reviewer,author)
    from .check import resolve_revisions,signature
    stripped=copy.deepcopy(candidate);body=stripped.find(q('body'));source=candidate.find(q('body'))
    indices=sorted((source.index(n) for item in insertions for n in item['nodes']),reverse=True)
    for i in indices:body.remove(body[i])
    originals=list(root.find(q('body')))
    transactions,outcomes=_commit_existing_groups(root,stripped,reviewer,author)
    inserted=[];failed=[];next_revision_id=Patcher(root,True,author).next_id
    for item in sorted(insertions,key=lambda item:item['after']):
        trial=copy.deepcopy(root);new=trial.find(q('body'));target=root.find(q('body'))
        anchor=target.index(originals[item['after']]);at=anchor+1
        prepared=[]
        for node in item['nodes']:
            clone=copy.deepcopy(node)
            for marker in clone.iter():
                if marker.tag in {q('ins'),q('del'),q('cellIns')} and marker.get(q('id')) is not None:
                    marker.set(q('id'),str(next_revision_id));next_revision_id+=1
            prepared.append(clone)
        for offset,node in enumerate(prepared):new.insert(at+offset,copy.deepcopy(node))
        blocks=set(range(at,at+len(item['nodes'])))
        # Rejecting these new blocks must leave the entire previous revision
        # history unchanged; the reviewer re-reads only raw source identities.
        reversible=signature(resolve_revisions(copy.deepcopy(trial),False,author))==signature(resolve_revisions(copy.deepcopy(root),False,author))
        records=[r for r in reviewer.certify(trial) if r['block'] in blocks]
        from .direct_financial_review import contradictions,scan
        contradictions_ok=not (contradictions(scan(trial,reviewer.issuer,target=True))-contradictions(scan(root,reviewer.issuer,target=True)))
        from .financial.primitives import decimal
        expected_cells=sum(1 for node in item['nodes'] if node.tag==q('tbl') for row in node.findall(q('tr'))[1:]
            for cell in row.findall(q('tc'))[1:] if decimal(paragraph_text(cell)) is not None or not paragraph_text(cell).strip() or re.fullmatch(r'[-—–－]+',paragraph_text(cell).strip()))
        covered=sum(r['kind']=='cell' for r in records)==expected_cells
        population_ok=reviewer.population_check(records,blocks)
        passed=reversible and bool(records) and covered and population_ok and all(r['review']=='independently_verified' for r in records) and contradictions_ok and not reviewer.errors
        reason=('independently_verified' if passed else 'independent_insert_rejection_not_reversible' if not reversible else
                'independent_insert_source_unconfirmed' if not records or not covered or not population_ok or any(r['review']!='independently_verified' for r in records) else
                'independent_insert_reconciliation_conflict' if not contradictions_ok else reviewer.errors[0])
        if passed:
            for offset,node in enumerate(prepared):
                clone=copy.deepcopy(node);target.insert(at+offset,clone);inserted.append(clone)
        else:failed.append(item['disclosure'])
        transactions.append({'blocks':sorted(blocks),'status':'committed' if passed else 'rolled_back',
            'reason':reason,'independently_compared':len(records),'disclosure':item['disclosure']})
    target=root.find(q('body'));mapping={i:target.index(n) for i,n in enumerate(originals)}
    outcomes={(mapping.get(bi,bi),kind,index):value for (bi,kind,index),value in outcomes.items()}
    for node in inserted:outcomes[(target.index(node),'block',0)]='committed'
    for i,_ in enumerate(failed):outcomes[(-1,'disclosure',i)]='rolled_back'
    return transactions,outcomes


def outcome_at(position,outcomes,root):
    target=position.get('target') or {};bi=target.get('block',position.get('block'))
    whole=outcomes.get((bi,'block',0))
    if whole:return whole
    if position['kind']=='cell':return outcomes.get((bi,'row',target.get('row')))
    if position['kind']=='prose' and target.get('span') and bi is not None:
        offset=target['span'][0];start=0
        for index,piece in enumerate(clauses(paragraph_text(root.find(q('body'))[bi]))):
            if start<=offset<start+len(piece):return outcomes.get((bi,'clause',index))
            start+=len(piece)
    return None
