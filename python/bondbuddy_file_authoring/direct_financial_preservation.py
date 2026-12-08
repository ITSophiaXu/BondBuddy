"""Independent, pending-only restoration of unsubstantiated numeric model edits.

An immutable original is preservation evidence, never certification of a new fact.
No primary plan, expected value or source-selection object is consumed here.
"""
import copy,re
from collections import defaultdict
from .word_patch import q,paragraph_text,Patcher
from .financial.primitives import decimal,entity_literal,semantic_text,unit,scope,periods
from .financial.semantic_rules import REVIEW_RULES,VOCABULARY


def _original_tables(root,reviewer):
    """Prove raw table lineage by exact rejection, using a private copy only."""
    from .check import resolve_revisions,signature
    original=getattr(reviewer,'retention_original',None);author=getattr(reviewer,'retention_author',None)
    if original is None or not author:return {}
    marked=copy.deepcopy(root);marker='bb-original-table-block'
    for bi,node in enumerate(marked.find(q('body'))):
        if node.tag==q('tbl'):node.set(marker,str(bi))
    try:resolve_revisions(marked,False,author)
    except ValueError:return {}
    old=list(original.find(q('body')));rejected=list(marked.find(q('body')))
    if len(old)!=len(rejected) or any(a.tag!=b.tag or signature(a)!=signature(b) for a,b in zip(old,rejected)):return {}
    return {int(node.get(marker)):bi for bi,node in enumerate(rejected) if node.tag==q('tbl') and node.get(marker) is not None}

def _views(root,reviewer,observations=None):
    from .direct_financial_review import scan,_cells,_owner,_perimeter
    records=defaultdict(dict)
    for r in (observations if observations is not None else scan(root,reviewer.issuer,target=True,baseline_periods=reviewer.baseline_periods,include_empty=True,original_units=reviewer.original_units)):
        if r['kind']=='cell':records[r['block']][(r['row'],r['cell'])]=r
    body=root.find(q('body'));result=defaultdict(list);section='';prior=[];financial=False;current_unit=None;current_scope=None;lineage=None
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
        metadata=lambda x:not re.sub(r'[\s:：()（）]','',re.sub(VOCABULARY['caption_unit']['pattern'],'',x))
        title=next((x for x in reversed(prior) if len(x)<150 and '。' not in x and not metadata(x)),'')
        publisher_context=list(prior);prior=[]
        semantic=semantic_text(title,(reviewer.issuer,))
        if not financial and not re.search(REVIEW_RULES['original_retention']['statement_caption'],semantic):continue
        rows=_cells(node)
        owner=_owner([*publisher_context,*(v for row in rows[:5] for _,_,v in row)],reviewer.issuer)
        if owner is not None and owner!=reviewer.issuer:continue
        # Bind the table purpose, then bind each row path and full column
        # claim separately. Independent inserted rows/bands do not relocate it.
        caption=_perimeter(title,reviewer.issuer)
        if not caption:
            if not financial:continue
            # The complete rejected manuscript, block by block, proves which
            # immutable table this is despite unrelated tracked row changes.
            # Financial claims still match independently in the accepted view.
            if lineage is None:lineage=_original_tables(root,reviewer)
            if bi not in lineage:continue
            original_records=(r for r in reviewer.retention_records if r['kind']=='cell' and r['block']==lineage[bi])
            labels=tuple(sorted({(r.get('account',''),tuple(r.get('row_member_path',())),r.get('label_claim',''))
                                 for r in original_records if r.get('label_claim')}))
            if not labels:continue
            caption=('uncaptioned_financial',labels)
        anchor=(entity_literal(section),caption,scope(semantic) or current_scope,owner or reviewer.issuer)
        claims=defaultdict(list)
        for position,record in records[bi].items():claims[_claim(record)].append(position)
        result[anchor].append({'block':bi,'node':node,'records':records[bi],'claims':claims})
    return result


def _claim(record):
    headers=[]
    for value in record.get('header_claim',()):
        for date in reversed(periods(value)):
            lo,hi=date['span'];value=value[:lo]+'<period>'+value[hi:]
        headers.append(entity_literal(value))
    return (record.get('account'),tuple(record.get('row_member_path',())),
            record.get('label_claim'),tuple(record.get('period_claim',())),record.get('unit'),tuple(headers))


def _matching(view,record):
    found=view['claims'].get(_claim(record),())
    return found[0] if len(found)==1 else None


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


def _proof(original,model,position,reviewer,author,model_position=None):
    model_position=model_position if model_position is not None else position
    old=original['records'].get(position);current=model['records'].get(model_position)
    if not old or not current or not _eligible(old) or old['value']==current.get('value'):return False
    if _claim(old)!=_claim(current):return False
    if reviewer.verdict(current)=='independently_verified' or reviewer.verdict(old)=='independent_value_mismatch':return False
    node=_paragraph(model,model_position);baseline=_paragraph(original,position)
    if baseline is None or not _numeric_revision(node,author):return False
    # A model may roll a whole band. This fact can now occupy a physical
    # column whose rejected text belongs to another period. The immutable
    # fact literal, not that column's deleted text, is preservation evidence.
    return decimal(paragraph_text(baseline)) is not None


def prepare(root,candidate,reviewer,author):
    from .check import resolve_revisions,signature
    original=getattr(reviewer,'retention_original',None)
    if original is None or not any(n.tag in (q('ins'),q('del')) and n.get(q('author'))==author for n in root.iter()):return []
    try:
        if signature(resolve_revisions(copy.deepcopy(root),False,author))!=signature(original):return []
    except ValueError:return []
    reviewer.retention_author=author
    originals=_views(original,reviewer,reviewer.retention_records);before=_views(root,reviewer);after=_views(candidate,reviewer);proposed=[]
    reviewer.retention_views=originals;patcher=Patcher(candidate,True,author)
    for anchor,views in originals.items():
        if len(views)!=1 or len(before.get(anchor,()))!=1 or len(after.get(anchor,()))!=1:continue
        raw,model,trial=views[0],before[anchor][0],after[anchor][0]
        for position,old in raw['records'].items():
            model_position=_matching(model,old);trial_position=_matching(trial,old)
            if model_position is None or trial_position is None:continue
            record=trial['records'][trial_position];current=model['records'][model_position]
            if record.get('value')!=current.get('value'):continue
            if not _proof(raw,model,position,reviewer,author,model_position):continue
            node=_paragraph(trial,trial_position)
            if node is None:continue
            if any(n.tag in (q('ins'),q('del')) and n.get(q('author'))!=author for n in node.iter()):continue
            literal=paragraph_text(_paragraph(raw,position))
            try:
                restored=resolve_revisions(copy.deepcopy(node),False,author)
                patcher.patch(restored,paragraph_text(restored),literal)
            except (ValueError,TypeError,IndexError):continue
            node.getparent().replace(node,restored)
            proposed.append({'block':trial['block'],'row':trial_position[0],'cell':trial_position[1],'reason':'original_restored_pending_source'})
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
        original=originals[anchor][0];prior=old_views[anchor][0]
        origin_position=_matching(original,record);prior_position=_matching(prior,record)
        if origin_position is None or prior_position is None:return False
        raw=original['records'][origin_position]
        if record.get('value')!=raw.get('value'):return False
        if not _proof(original,prior,origin_position,reviewer,reviewer.retention_author,prior_position):return False
        from .check import signature,resolve_revisions
        a=_paragraph(views[0],position);b=_paragraph(original,origin_position);previous=_paragraph(prior,prior_position)
        if a is None or b is None or previous is None:return False
        if decimal(paragraph_text(a))!=decimal(paragraph_text(b)):return False
        try:
            rejected_before=resolve_revisions(copy.deepcopy(previous),False,reviewer.retention_author)
            rejected_after=resolve_revisions(copy.deepcopy(a),False,reviewer.retention_author)
        except ValueError:return False
        return signature(rejected_before)==signature(rejected_after)
    return False
