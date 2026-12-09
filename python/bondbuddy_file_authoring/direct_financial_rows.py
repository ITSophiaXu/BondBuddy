"""Preserve a missing original row beside a distinct, source-proven new row.

No primary plan, expected value or account similarity is preservation evidence.
All proofs are recomputed by the independent reviewer before a transaction commits.
"""
import copy,re
from collections import defaultdict,Counter
from lxml import etree as E
from .word_patch import q,paragraph_text,Patcher
from .check import resolve_revisions,signature
from .financial.primitives import entity_literal
from .financial.semantic_rules import REVIEW_RULES,ROLE_EQUIVALENCE
from . import direct_financial_preservation as original


def _row_origins(view,baseline,author):
    # A namespace declaration on a row also enters descendant gridSpan c14n.
    # Keep proof-only coordinates unqualified so untouched structure stays exact.
    marked=copy.deepcopy(view['node']);marker='bb-original-row-origin'
    for i,row in enumerate(marked.findall(q('tr'))):row.set(marker,str(i))
    try:resolve_revisions(marked,False,author)
    except ValueError:return {}
    if signature(marked)!=signature(copy.deepcopy(baseline['node'])):return {}
    return {int(row.get(marker)):i for i,row in enumerate(marked.findall(q('tr'))) if row.get(marker) is not None}


def _whole(record):
    key=record.get('key')
    return bool(key and not key[3] and key[4]=='whole' and key[5]=='whole_account' and key[7]=='account' and not key[8])


def _row(view,index,pending=False):
    rows=view['node'].findall(q('tr'))
    if index>=len(rows):return None
    row=rows[index];cells=row.findall(q('tc'));records={c:r for (ri,c),r in view['records'].items() if ri==index}
    if any(len(c.findall(q('p')))!=1 for c in cells):return None
    if not records or any(not _whole(r) for r in records.values()):return None
    labels={r['label_claim'] for r in records.values()}
    if len(labels)!=1:return None
    label=next(iter(labels));slots=[i for i,c in enumerate(cells) if len(c.findall(q('p')))==1 and entity_literal(paragraph_text(c.find(q('p'))))==label]
    if len(slots)!=1:return None
    missing=set(range(len(cells)))-set(slots)-set(records)
    if missing and (not pending or any(paragraph_text(cells[i].find(q('p')))!='待核' for i in missing)):return None
    forbidden=('tbl','gridSpan','vMerge','gridBefore','gridAfter','cellIns','cellDel','cellMerge','tcPrChange',
               'drawing','pict','object','footnoteReference','endnoteReference','commentReference','commentRangeStart','commentRangeEnd',
               'bookmarkStart','bookmarkEnd','hyperlink','fldChar','instrText')
    if any(n.tag in {q(name) for name in forbidden} for n in row.iter()):return None
    return {'node':row,'records':records,'label':slots[0],'literal':paragraph_text(cells[slots[0]].find(q('p')))}


def _column(record):
    # A column claim belongs to the report. Row-specific measurement belongs
    # to the original account and cannot be borrowed from its replacement.
    claim=original._claim(record);key=record['key']
    return (key[0],key[1],tuple(record.get('period_claim',())),record.get('unit'),claim[5])


def _source_safe(record,view,reviewer):
    if not original._eligible(record) or reviewer.source_identity_incomplete(record['key']):return False
    if original._original_refuted(record,reviewer):return False
    if reviewer.verdict(record) in ('independent_source_conflict','independent_source_state_conflict','independent_source_reconciliation_conflict'):return False
    if record.get('source_state') and not original._state_population_proven(view,record,reviewer):return False
    return True


def _contexts(before,after,reviewer,observations=None,views=None):
    baseline=getattr(reviewer,'retention_original',None)
    if baseline is None or not getattr(reviewer,'retention_author',None):return []
    if len(before.find(q('body')))!=len(after.find(q('body'))):return []
    left_origin=original._original_tables(before,reviewer);right_origin=original._original_tables(after,reviewer)
    if not left_origin or not right_origin:return []
    originals=getattr(reviewer,'retention_views',None) or original._views(baseline,reviewer,reviewer.retention_records)
    if views and len(views)==2:left,right=views
    else:
        a,b=observations or (None,None)
        left=original._views(before,reviewer,a);right=original._views(after,reviewer,b)
    result=[]
    for anchor,raw_views in originals.items():
        if len(raw_views)!=1 or len(left.get(anchor,()))!=1 or len(right.get(anchor,()))!=1:continue
        raw,current,trial=raw_views[0],left[anchor][0],right[anchor][0]
        if not re.search(REVIEW_RULES['original_retention']['statement_caption'],raw['scope_title']):continue
        if re.search(ROLE_EQUIVALENCE['statement_item_namespace']['blocked_title'],raw['scope_title']):continue
        if left_origin.get(current['block'])!=raw['block'] or right_origin.get(trial['block'])!=raw['block']:continue
        if any(n.tag==q('tblGridChange') for n in current['node'].iter()):continue
        current_origins=_row_origins(current,raw,reviewer.retention_author)
        trial_origins=_row_origins(trial,raw,reviewer.retention_author)
        counts=Counter(original._claim(r) for r in raw['records'].values())
        for ri in sorted({r for r,c in raw['records']}):
            old=_row(raw,ri)
            if old is None or any(counts[original._claim(r)]!=1 for r in old['records'].values()):continue
            names={r['key'][2] for r in old['records'].values()}
            if len(names)!=1 or any(r.get('key') and r['key'][2] in names for r in current['records'].values()):continue
            model_rows=[r for r,origin in current_origins.items() if origin==ri]
            trial_rows=[r for r,origin in trial_origins.items() if origin==ri]
            if len(model_rows)!=1 or len(trial_rows)!=1:continue
            model_index,trial_index=model_rows[0],trial_rows[0]
            model,target=_row(current,model_index),_row(trial,trial_index)
            if model is None or target is None:continue
            new_names={r['key'][2] for r in model['records'].values()}
            if len(new_names)!=1 or names==new_names:continue
            label=original._paragraph(current,(model_index,model['label']))
            if not original._numeric_revision(label,reviewer.retention_author):continue
            token=lambda r:(r.get('key'),r.get('value'),r.get('source_state'),original._claim(r))
            if Counter(token(r) for r in model['records'].values())!=Counter(token(r) for r in target['records'].values()):continue
            result.append({'raw':raw,'old':old,'old_row':ri,'current':current,'model':model,'model_row':model_index,
                           'trial':trial,'target':target,'target_row':trial_index})
    return result


def _proof(spec,reviewer):
    if not all(_source_safe(r,spec['raw'],reviewer) for r in spec['old']['records'].values()):return False
    return any(reviewer.verdict(r)=='independently_verified' for r in spec['model']['records'].values())


def _literals(spec):
    columns=defaultdict(list)
    for cell,record in spec['old']['records'].items():columns[_column(record)].append((cell,record))
    current=Counter(_column(record) for record in spec['target']['records'].values());result={}
    for cell,record in spec['target']['records'].items():
        column=_column(record);match=columns.get(column,())
        if current[column]!=1:continue
        if len(match)==1:
            source_cell,source_record=match[0]
            literal=paragraph_text(spec['old']['node'].findall(q('tc'))[source_cell].find(q('p')))
            if original._literal_matches(source_record,literal):result[cell]=(literal,source_record)
    return result


def prepare(before,candidate,reviewer,author):
    reviewer.retention_author=author;patcher=Patcher(candidate,True,author);inserted=[]
    for spec in reversed(_contexts(before,candidate,reviewer)):
        old_name=next(iter(spec['old']['records'].values()))['key'][2]
        if any(r.get('key') and r['key'][2]==old_name for r in spec['trial']['records'].values()):continue
        if not _proof(spec,reviewer):continue
        literals=_literals(spec)
        if not literals:continue
        row=resolve_revisions(copy.deepcopy(spec['target']['node']),True)
        props=row.find(q('trPr'))
        if props is None:props=E.Element(q('trPr'));row.insert(0,props)
        for node in list(props):
            if node.tag in (q('ins'),q('del'),q('tblHeader')):props.remove(node)
        marker=E.SubElement(props,q('ins'),{q('author'):author,q('id'):str(patcher.next_id),q('date'):patcher.date});patcher.next_id+=1
        for ci,cell in enumerate(row.findall(q('tc'))):
            p=cell.find(q('p'));text=spec['old']['literal'] if ci==spec['target']['label'] else literals.get(ci,('待核',None))[0]
            patcher.patch(p,paragraph_text(p),text)
        # Keep the source-proven numeric row at the start of the data band.
        # A following partially pending history row cannot extend its header.
        table=spec['trial']['node'];table.insert(table.index(spec['target']['node'])+1,row)
        inserted.append((spec['trial']['block'],table,row,tuple(literals)))
    from .direct_financial_surviving import prepare as preserve_surviving
    return ([{'block':bi,'row':table.findall(q('tr')).index(row),'cell':cell,'reason':'original_row_restored_pending_source'}
             for bi,table,row,cells in inserted for cell in cells]+preserve_surviving(before,candidate,reviewer,author))


def restored_record(record,before,after,reviewer,observations=None,views=None,context=None):
    if record.get('kind')!='cell':return False
    # A history row must already carry this author's tracked insertion.
    # Reject absent proof before expensive document-wide lineage parsing;
    # the complete original/source/row proofs below remain mandatory.
    node=after.find(q('body'))[record['block']]
    if node.tag!=q('tbl'):return False
    row=node.findall(q('tr'))[record['row']]
    marker=row.find(q('trPr')+'/'+q('ins'))
    if marker is None or marker.get(q('author'))!=getattr(reviewer,'retention_author',None):return False
    if context is None:context=[]
    if not context:context.append(_contexts(before,after,reviewer,observations,views))
    for spec in context[0]:
        if spec['trial']['block']!=record['block'] or not _proof(spec,reviewer):continue
        row=_row(spec['trial'],record['row'],pending=True)
        if row is None or row['literal']!=spec['old']['literal']:continue
        marker=row['node'].find(q('trPr')+'/'+q('ins'))
        if marker is None or marker.get(q('author'))!=reviewer.retention_author:continue
        if any(n.tag in (q('ins'),q('del'),q('moveFrom'),q('moveTo')) and n.get(q('author'))!=reviewer.retention_author for n in row['node'].iter()):continue
        literals=_literals(spec);cell=record['cell']
        if cell not in literals:continue
        literal,source=literals[cell]
        if original._claim(record)!=original._claim(source) or not original._same_value_and_state(record,source):continue
        if paragraph_text(row['node'].findall(q('tc'))[cell].find(q('p')))!=literal:continue
        # Re-read the complete inserted row, including every unmapped cell.
        for ci,node in enumerate(row['node'].findall(q('tc'))):
            expected=spec['old']['literal'] if ci==row['label'] else literals.get(ci,('待核',None))[0]
            if paragraph_text(node.find(q('p')))!=expected:return False
        return True
    from .direct_financial_surviving import restored_record as surviving_record
    if len(context)<2:context.append([])
    return surviving_record(record,before,after,reviewer,observations,views,context[1])
