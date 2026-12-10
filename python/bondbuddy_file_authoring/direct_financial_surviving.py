"""Preserve surviving immutable row claims, never certify an unknown amount.

A tracked replacement label can hide an original claim although its value and
column claim still survive. Copy only those unchanged literals into a pending
history row. The proposed replacement remains untouched and unsupported.
"""
import copy
from collections import Counter,defaultdict
from lxml import etree as E
from . import direct_financial_preservation as original
from .check import resolve_revisions,signature
from .financial.primitives import entity_literal
from .financial.semantic_rules import REVIEW_RULES
from .word_patch import q,paragraph_text,Patcher


def _raw_claim(record):
    claim=record.get('raw_original_row');rule=REVIEW_RULES['surviving_original_rows']
    if record.get('key') is not None or not isinstance(claim,dict) or claim.get('version')!=rule['raw_claim_version']:
        return None
    if not isinstance(claim.get('owner'),str) or not claim['owner'] or not isinstance(claim.get('perimeter'),str) or claim.get('role') not in rule['roles']:
        return None
    if (claim.get('scope_status'),claim.get('scope')) not in {('unconfirmed',None),('explicit','parent'),('explicit','consolidated')}:
        return None
    if not claim.get('members') or tuple(claim['members'])!=tuple(record.get('row_member_path',())):
        return None
    if not isinstance(claim.get('column_claim'),str):
        return None
    if tuple(claim.get('period',()))!=tuple(record.get('period_claim',())) or claim.get('unit')!=record.get('unit'):
        return None
    return claim


def _eligible(record):
    if record.get('value') is None or not original._eligible(record):
        return False
    key=record.get('key')
    if key:
        return key[4] in REVIEW_RULES['surviving_original_rows']['roles']
    # The legacy gap and raw-row token are separate preservation paths.
    # Neither supplies financial authority.
    return original._pending_state_claim(record) is not None or _raw_claim(record) is not None


def _row(view,index,pending=False):
    rows=view['node'].findall(q('tr'))
    if index>=len(rows):
        return None
    node=rows[index];cells=node.findall(q('tc'))
    if any(len(cell.findall(q('p')))!=1 for cell in cells):
        return None
    records={ci:r for (ri,ci),r in view['records'].items() if ri==index}
    if not records or any(not _eligible(r) for r in records.values()):
        return None
    labels={r.get('label_claim') for r in records.values()}
    if len(labels)!=1 or not next(iter(labels)):
        return None
    label=next(iter(labels))
    slots=[ci for ci,cell in enumerate(cells)
           if entity_literal(paragraph_text(cell.find(q('p'))))==label]
    if len(slots)!=1:
        return None
    missing=set(range(len(cells)))-set(records)-set(slots)
    if missing and (not pending or any(paragraph_text(cells[ci].find(q('p')))!='待核' for ci in missing)):
        return None
    forbidden={'tbl','gridSpan','vMerge','gridBefore','gridAfter','cellIns','cellDel','cellMerge','tcPrChange',
               'drawing','pict','object','footnoteReference','endnoteReference','commentReference',
               'commentRangeStart','commentRangeEnd','bookmarkStart','bookmarkEnd','hyperlink','fldChar','instrText'}
    if any(n.tag in {q(name) for name in forbidden} for n in node.iter()):
        return None
    return {'node':node,'records':records,'label':slots[0],
            'literal':paragraph_text(cells[slots[0]].find(q('p')))}


def _column(record):
    claim=original._claim(record);key=record.get('key');gap=original._pending_state_claim(record)
    raw=_raw_claim(record);column=raw['column_claim'] if raw else None
    if raw:
        from .direct_financial_point_display import normalized_headers
        headers=normalized_headers(record,raw)
        if headers is not None:
            claim=original._claim({**record,'header_claim':headers});column=''
    population=((raw['owner'],'raw_pending',raw['scope_status'],raw['scope'],raw['role'],raw['perimeter'],column) if raw else
                (key[0],key[1]) if key else (gap['owner'],gap['scope']))
    return (*population,tuple(record.get('period_claim',())),record.get('unit'),claim[5])



def _same_original_claim(left,right):
    a,b=_raw_claim(left),_raw_claim(right)
    if a or b:
        return bool(a and b and original._claim(left)[:5]==original._claim(right)[:5]
                    and _column(left)==_column(right))
    return original._claim(left)==original._claim(right)


def _same_population_context(left,right,reviewer):
    a,b=left.get('population_context'),right.get('population_context')
    if a==b:return True
    if not isinstance(a,dict) or not isinstance(b,dict):return False
    version=REVIEW_RULES['original_population_context']['version']
    if a.get('version')!=version or b.get('version')!=version:return False
    if a.get('status')!='proven' or b.get('status')!='proven':return False
    ignored={'relative_witness','relative_root_blocks'}
    if {k:v for k,v in a.items() if k not in ignored}!={k:v for k,v in b.items() if k not in ignored}:return False
    return original._same_relative_paragraphs(right,reviewer,a,b)


def _safe_raw_source(record,view,reviewer):
    claim=_raw_claim(record)
    if claim is None or claim['owner']!=reviewer.issuer or getattr(reviewer,'errors',None):
        return False
    declared=original._population_literals(view,record,reviewer)
    if declared!=({claim['scope']} if claim['scope_status']=='explicit' else set()):
        return False
    if (view.get('population_context') or {}).get('status')=='ambiguous':
        return False
    old_path=tuple(record.get('row_member_path',()));money={'元','万元','亿元'}
    for source in getattr(reviewer,'preservation_source_records',()):
        path=tuple(source.get('row_member_path',()))
        if not path:
            label=source.get('label_claim') or source.get('account');path=(label,) if label else ()
        if path:
            width=min(len(old_path),len(path))
            if old_path[-width:]!=path[-width:]:continue
        end=(source.get('period_claim') or (None,None))[1]
        if end not in (None,claim['period'][1]):continue
        unit=source.get('unit')
        if unit not in (None,claim['unit']) and not (unit in money and claim['unit'] in money):continue
        # Any possibly corresponding raw source is a veto, never an answer.
        # In particular, do not use the inherited population to exclude it.
        return False
    return True


def _safe_source(record,view,reviewer):
    if not _eligible(record):
        return False
    if _raw_claim(record):return _safe_raw_source(record,view,reviewer)
    key=record.get('key')
    if key:
        if reviewer.source_identity_incomplete(key) or reviewer.states.get(key):
            return False
        return reviewer.verdict(record) not in {
            'independent_value_mismatch','independent_source_conflict',
            'independent_source_state_conflict','independent_source_reconciliation_conflict'}
    if not original._state_population_proven(view,record,reviewer):
        return False
    # The existing partial-identity reader can only veto preservation here.
    # Any possibly corresponding source value or state remains counterevidence.
    return not original._pending_state_refuted({**record,'source_state':None},reviewer)


def _contexts(before,after,reviewer,observations=None,views=None):
    from .direct_financial_rows import _row_origins
    baseline=getattr(reviewer,'retention_original',None)
    author=getattr(reviewer,'retention_author',None)
    if baseline is None or not author or len(before.find(q('body')))!=len(after.find(q('body'))):
        return []
    left_origin=original._original_tables(before,reviewer)
    right_origin=original._original_tables(after,reviewer)
    if not left_origin or not right_origin:
        return []
    raw_views=original._views(baseline,reviewer,reviewer.retention_records)
    if views and len(views)==2:
        left,right=views
    else:
        a,b=observations or (None,None)
        left=original._views(before,reviewer,a);right=original._views(after,reviewer,b)
    counts=Counter((r.get('logical_table',r['block']),original._claim(r))
                   for r in reviewer.retention_records if r.get('kind')=='cell')
    contexts=[]
    token=lambda r:(r.get('key'),r.get('value'),r.get('source_state'),original._claim(r))
    for anchor,raw_group in raw_views.items():
        for raw in raw_group:
            current=[v for v in left.get(anchor,()) if left_origin.get(v['block'])==raw['block']]
            trial=[v for v in right.get(anchor,()) if right_origin.get(v['block'])==raw['block']]
            if len(current)!=1 or len(trial)!=1:
                continue
            current,trial=current[0],trial[0]
            if any(n.tag==q('tblGridChange') for n in current['node'].iter()):
                continue
            current_origins=_row_origins(current,raw,author)
            trial_origins=_row_origins(trial,raw,author)
            for ri in sorted({ri for ri,ci in raw['records']}):
                old=_row(raw,ri)
                if old is None or any(counts[(r.get('logical_table',r['block']),original._claim(r))]!=1
                                      for r in old['records'].values()):
                    continue
                if any(r.get('label_claim')==entity_literal(old['literal']) for r in current['records'].values()):
                    continue
                mi=[r for r,origin in current_origins.items() if origin==ri]
                ti=[r for r,origin in trial_origins.items() if origin==ri]
                if len(mi)!=1 or len(ti)!=1:
                    continue
                model=_row(current,mi[0],pending=True);target=_row(trial,ti[0],pending=True)
                if model is None or target is None or model['literal']==old['literal']:
                    continue
                if any(_raw_claim(r) for r in old['records'].values()):
                    if not all(_raw_claim(r) for group in (old,model,target) for r in group['records'].values()):
                        continue
                    if not all(_same_population_context(raw,v,reviewer) for v in (current,trial)):
                        continue
                label=original._paragraph(current,(mi[0],model['label']))
                if not original._numeric_revision(label,author):
                    continue
                if Counter(token(r) for r in model['records'].values())!=Counter(token(r) for r in target['records'].values()):
                    continue
                contexts.append({'raw':raw,'old':old,'old_row':ri,'current':current,'model':model,
                                 'trial':trial,'target':target,'target_row':ti[0]})
    return contexts


def _literals(spec):
    old_columns=defaultdict(list)
    for ci,record in spec['old']['records'].items():
        old_columns[_column(record)].append((ci,record))
    current_counts=Counter(_column(r) for r in spec['target']['records'].values())
    literals={}
    for ci,current in spec['target']['records'].items():
        column=_column(current);matches=old_columns.get(column,())
        if current_counts[column]!=1 or len(matches)!=1:
            continue
        old_ci,old=matches[0]
        # Equality is preservation evidence after the column was identified;
        # it is never used to locate a row, column, period or source.
        if not original._same_value_and_state(old,current):
            continue
        literal=paragraph_text(spec['old']['node'].findall(q('tc'))[old_ci].find(q('p')))
        if original._literal_matches(old,literal):
            literals[ci]=(literal,old)
    return literals


def _proof(spec,reviewer):
    if any(reviewer.verdict(r)=='independently_verified' for r in spec['model']['records'].values()):
        return False
    return bool(_literals(spec)) and all(_safe_source(r,spec['raw'],reviewer)
                                        for r in spec['old']['records'].values())


def prepare(before,candidate,reviewer,author):
    reviewer.retention_author=author;patcher=Patcher(candidate,True,author);inserted=[]
    for spec in reversed(_contexts(before,candidate,reviewer)):
        if any(r.get('label_claim')==entity_literal(spec['old']['literal'])
               for r in spec['trial']['records'].values()):
            continue
        if not _proof(spec,reviewer):
            continue
        literals=_literals(spec)
        row=resolve_revisions(copy.deepcopy(spec['target']['node']),True)
        props=row.find(q('trPr'))
        if props is None:
            props=E.Element(q('trPr'));row.insert(0,props)
        for node in list(props):
            if node.tag in (q('ins'),q('del'),q('tblHeader')):
                props.remove(node)
        E.SubElement(props,q('ins'),{q('author'):author,q('id'):str(patcher.next_id),q('date'):patcher.date});patcher.next_id+=1
        for ci,cell in enumerate(row.findall(q('tc'))):
            p=cell.find(q('p'))
            text=spec['old']['literal'] if ci==spec['target']['label'] else literals.get(ci,('待核',None))[0]
            patcher.patch(p,paragraph_text(p),text)
        table=spec['trial']['node'];table.insert(table.index(spec['target']['node'])+1,row)
        inserted.append((spec['trial']['block'],table,row,tuple(literals)))
    return [{'block':bi,'row':table.findall(q('tr')).index(row),'cell':ci,
             'reason':'original_surviving_row_restored_pending_source'}
            for bi,table,row,cells in inserted for ci in cells]


def restored_record(record,before,after,reviewer,observations=None,views=None,context=None):
    if not any(_same_original_claim(record,r) and original._same_value_and_state(record,r)
               for r in reviewer.retention_records if r.get('kind')=='cell'):
        return False
    if context is None:
        context=[]
    if not context:
        context.append(_contexts(before,after,reviewer,observations,views))
    for spec in context[0]:
        if spec['trial']['block']!=record['block'] or not _proof(spec,reviewer):
            continue
        restored=_row(spec['trial'],record['row'],pending=True)
        if restored is None or restored['literal']!=spec['old']['literal']:
            continue
        marker=restored['node'].find(q('trPr')+'/'+q('ins'))
        if marker is None or marker.get(q('author'))!=reviewer.retention_author:
            continue
        if any(n.tag in (q('ins'),q('del'),q('moveFrom'),q('moveTo')) and n.get(q('author'))!=reviewer.retention_author
               for n in restored['node'].iter()):
            continue
        literals=_literals(spec);ci=record['cell']
        if ci not in literals:
            continue
        literal,source=literals[ci]
        if not _same_original_claim(record,source) or not original._same_value_and_state(record,source):
            continue
        for i,cell in enumerate(restored['node'].findall(q('tc'))):
            wanted=spec['old']['literal'] if i==restored['label'] else literals.get(i,('待核',None))[0]
            if paragraph_text(cell.find(q('p')))!=wanted:
                return False
        return True
    return False


def _insertion_only(before,candidate,blocks,rows,author):
    """The pending producer cannot modify or remove any existing XML row.

    Node identity is a delta restriction on a private clone, not financial
    evidence. The independent reviewer must still prove each added claim.
    """
    left=list(before.find(q('body')));right=list(candidate.find(q('body')))
    if len(left)!=len(right) or len(right)!=len(blocks):
        return False
    for bi,(old,new,expected) in enumerate(zip(left,right,blocks)):
        if new is not expected or old.tag!=new.tag:
            return False
        if old.tag!=q('tbl'):
            if E.tostring(old)!=E.tostring(new):return False
            continue
        original_rows=rows[bi];actual=new.findall(q('tr'));known=set(original_rows)
        if [row for row in actual if row in known]!=original_rows:
            return False
        added=[i for i,row in enumerate(actual) if row not in known]
        for i in added:
            marker=actual[i].find(q('trPr')+'/'+q('ins'))
            if marker is None or marker.get(q('author'))!=author:
                return False
        stripped=copy.deepcopy(new);stripped_rows=stripped.findall(q('tr'))
        for i in reversed(added):stripped.remove(stripped_rows[i])
        if signature(stripped)!=signature(copy.deepcopy(old)):
            return False
    return True



def _registered(candidate,rows,pending,reviewer):
    """The report must describe every actual inserted numeric cell exactly.

    This is an additional rejection gate, never financial authority. Values
    and original/source provenance are still checked by commit_groups.
    """
    inserted={(bi,ri) for bi,node in enumerate(candidate.find(q('body'))) if bi in rows
              for ri,row in enumerate(node.findall(q('tr'))) if row not in set(rows[bi])}
    reported=[]
    for item in pending:
        if any(type(item.get(name)) is not int for name in ('block','row','cell')):
            return False
        if item.get('reason')!='original_surviving_row_restored_pending_source':
            return False
        reported.append((item['block'],item['row'],item['cell']))
    if len(reported)!=len(set(reported)):
        return False
    observed={(r['block'],r['row'],r['cell']) for r in reviewer.observations(candidate,
              baseline_periods=reviewer.baseline_periods,include_empty=True,original_units=reviewer.original_units)
              if r.get('kind')=='cell' and r.get('value') is not None and (r['block'],r['row']) in inserted}
    return bool(inserted) and {pair[:2] for pair in observed}==inserted and set(reported)==observed


def settle(root,reviewer,author,retained,outcomes):
    """Commit pending history after primary transactions have settled.

    A failed primary proposal stays failed in the audit. It cannot suppress
    a separately proved preservation, and cannot acquire a committed status
    from the later whole-table insertion. Existing retained cells and row
    outcomes are relocated by clone-node identity after inserted rows shift.
    """
    kept=[dict(r) for r in retained if outcomes.get((r['block'],'block',0),
          outcomes.get((r['block'],'row',r['row'])))=='committed']
    if getattr(reviewer,'retention_original',None) is None:
        return kept,[],outcomes
    candidate=copy.deepcopy(root);body=candidate.find(q('body'));blocks=list(body)
    rows={bi:node.findall(q('tr')) for bi,node in enumerate(blocks) if node.tag==q('tbl')}
    row_units={unit:rows[unit[0]][unit[2]] for unit in outcomes
               if unit[1]=='row' and unit[0] in rows and 0<=unit[2]<len(rows[unit[0]])}
    cells=[]
    for item in kept:
        if item['block'] not in rows or not 0<=item['row']<len(rows[item['block']]):
            continue
        row=rows[item['block']][item['row']];columns=row.findall(q('tc'))
        if 0<=item['cell']<len(columns):cells.append((item,row,columns[item['cell']]))
    # The producer sees private before/after clones. Only commit_groups can
    # mutate the accepted root, after its independent original-source proof.
    pending=prepare(copy.deepcopy(root),candidate,reviewer,author)
    if E.tostring(root)==E.tostring(candidate):
        return kept,[],outcomes
    structure_ok=_insertion_only(root,candidate,blocks,rows,author)
    registered=structure_ok and _registered(candidate,rows,pending,reviewer)
    if not structure_ok or not registered:
        changed=[bi for bi,(a,b) in enumerate(zip(root.find(q('body')),candidate.find(q('body'))))
                 if E.tostring(a)!=E.tostring(b)]
        return kept,[{'blocks':changed,'status':'rolled_back',
                      'reason':'independent_pending_structure_unconfirmed' if not structure_ok else 'independent_pending_registration_unconfirmed','independently_compared':0,
                      'phase':'pending_original_preservation'}],outcomes
    from .direct_financial_transactions import commit_groups
    transactions,post=commit_groups(root,candidate,reviewer,author)
    for group in transactions:group['phase']='pending_original_preservation'
    mapped={}
    for unit,status in outcomes.items():
        bi,kind,index=unit;row=row_units.get(unit)
        if row is not None and post.get((bi,'block',0))=='committed':
            index=body[bi].findall(q('tr')).index(row)
        mapped[(bi,kind,index)]=status
    relocated=[]
    for item,row,cell in cells:
        if post.get((item['block'],'block',0))=='committed':
            item['row']=body[item['block']].findall(q('tr')).index(row)
            item['cell']=row.findall(q('tc')).index(cell)
        relocated.append(item)
    accepted=[r for r in pending if post.get((r['block'],'block',0))=='committed']
    return relocated+accepted,transactions,mapped
