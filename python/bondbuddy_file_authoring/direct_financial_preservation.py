"""Independent, pending-only restoration of unsubstantiated numeric model edits.

An immutable original is preservation evidence, never certification of a new fact.
No primary plan, expected value or source-selection object is consumed here.
"""
import copy,re
from collections import defaultdict
from .word_patch import q,paragraph_text
from .financial.primitives import decimal,entity_literal,semantic_text,unit,scope
from .financial.semantic_rules import REVIEW_RULES


def _views(root,reviewer,observations=None):
    from .direct_financial_review import scan,_cells,_owner
    records=defaultdict(dict)
    for r in (observations if observations is not None else scan(root,reviewer.issuer,target=True,baseline_periods=reviewer.baseline_periods,include_empty=True,original_units=reviewer.original_units)):
        if r['kind']=='cell':records[r['block']][(r['row'],r['cell'])]=r
    body=root.find(q('body'));result=defaultdict(list);section='';prior=[];financial=False;current_unit=None;current_scope=None
    for bi,node in enumerate(body):
        if node.tag==q('p'):
            text=paragraph_text(node)
            if re.match(r'第[一二三四五六七八九十]+[章节]',text.strip()):
                section=text;financial='财务' in text
            evidence=semantic_text(text,(reviewer.issuer,))
            if unit(evidence):current_unit=unit(evidence)
            if scope(evidence) and len(text)<150 and '。' not in text:current_scope=scope(evidence)
            if text:prior.append(text)
            continue
        if node.tag!=q('tbl'):continue
        title=next((x for x in reversed(prior) if len(x)<150 and '。' not in x),'');prior=[]
        semantic=semantic_text(title,(reviewer.issuer,))
        if not financial and not re.search(REVIEW_RULES['original_retention']['statement_caption'],semantic):continue
        rows=_cells(node)
        owner=_owner([title,*(v for row in rows[:5] for _,_,v in row)],reviewer.issuer)
        if owner is not None and owner!=reviewer.issuer:continue
        # All original non-amount text, column spans, row order and cell counts
        # are part of the anchor. Changes to a header/period/label cannot match.
        structure=tuple(tuple((col,width,'<numeric>' if decimal(value) is not None else entity_literal(value)) for col,width,value in row) for row in rows)
        anchor=(entity_literal(section),entity_literal(title),unit(semantic) or current_unit,scope(semantic) or current_scope,structure)
        result[anchor].append({'block':bi,'node':node,'records':records[bi]})
    return result


def _paragraph(view,position):
    row,cell=position
    node=view['node'].findall(q('tr'))[row].findall(q('tc'))[cell]
    ps=node.findall(q('p'))
    return ps[0] if len(ps)==1 else None


def _numeric_revision(node,author):
    if node is None:return False
    wrappers=[n for n in node.iter() if n.tag in (q('ins'),q('del'),q('moveFrom'),q('moveTo'))]
    return bool(wrappers) and all(n.tag in (q('ins'),q('del')) and n.get(q('author'))==author for n in wrappers)


def _eligible(record):
    rule=REVIEW_RULES['original_retention']
    return (record.get('value') is not None and record.get('unit') in ('元','万元','亿元','%','倍') and
        (record.get('period_claim') or (None,None))[1] and
        bool(re.search(r'[A-Za-z\u4e00-\u9fff]',record.get('account',''))) and
        not re.fullmatch(rule['non_financial_row'],record.get('account','')))


def _proof(original,model,position,reviewer,author):
    from .check import resolve_revisions,signature
    old=original['records'].get(position);current=model['records'].get(position)
    if not old or not current or not _eligible(old) or old['value']==current.get('value'):return False
    if any(old.get(k)!=current.get(k) for k in ('unit','period_claim','row_member_path','account')):return False
    if reviewer.verdict(current)=='independently_verified' or reviewer.verdict(old)=='independent_value_mismatch':return False
    node=_paragraph(model,position);baseline=_paragraph(original,position)
    if baseline is None or not _numeric_revision(node,author):return False
    restored=resolve_revisions(copy.deepcopy(node),False,author)
    return signature(restored)==signature(baseline) and decimal(paragraph_text(restored)) is not None


def prepare(root,candidate,reviewer,author):
    from .check import resolve_revisions,signature
    original=getattr(reviewer,'retention_original',None)
    if original is None or not any(n.tag in (q('ins'),q('del')) and n.get(q('author'))==author for n in root.iter()):return []
    try:
        if signature(resolve_revisions(copy.deepcopy(root),False,author))!=signature(original):return []
    except ValueError:return []
    reviewer.retention_author=author
    originals=_views(original,reviewer,reviewer.retention_records);before=_views(root,reviewer);after=_views(candidate,reviewer);proposed=[]
    reviewer.retention_views=originals
    for anchor,views in originals.items():
        if len(views)!=1 or len(before.get(anchor,()))!=1 or len(after.get(anchor,()))!=1:continue
        raw,model,trial=views[0],before[anchor][0],after[anchor][0]
        for position,old in raw['records'].items():
            record=trial['records'].get(position);current=model['records'].get(position)
            if not record or not current or record.get('value')!=current.get('value'):continue
            if not _proof(raw,model,position,reviewer,author):continue
            node=_paragraph(trial,position);source=_paragraph(model,position)
            if node is None:continue
            restored=resolve_revisions(copy.deepcopy(source),False,author)
            node.getparent().replace(node,restored)
            proposed.append({'block':trial['block'],'row':position[0],'cell':position[1],'reason':'original_restored_pending_source'})
    return proposed


def restored_record(record,before,after,reviewer,observations=None,views=None):
    """Re-read raw before/after/original anchors; no proposal grants approval."""
    if not hasattr(reviewer,'retention_views'):return False
    originals=reviewer.retention_views
    if views is None:views=[]
    if not views:
        old_records,new_records=observations or (None,None)
        views.extend((_views(before,reviewer,old_records),_views(after,reviewer,new_records)))
    old_views,new_views=views
    position=(record.get('row'),record.get('cell'))
    for anchor,views in new_views.items():
        if len(views)!=1 or views[0]['block']!=record['block']:continue
        if len(originals.get(anchor,()))!=1 or len(old_views.get(anchor,()))!=1:return False
        original=originals[anchor][0];prior=old_views[anchor][0];raw=original['records'].get(position)
        if not raw or record.get('value')!=raw.get('value'):return False
        if not _proof(original,prior,position,reviewer,reviewer.retention_author):return False
        from .check import signature
        a=_paragraph(views[0],position);b=_paragraph(original,position)
        return a is not None and b is not None and signature(a)==signature(b)
    return False
