"""Independent, pending-only restoration of unsubstantiated financial model edits.

An immutable original is preservation evidence, never certification of a new fact.
No primary plan, expected value or source-selection object is consumed here.
"""
import copy,re
from collections import defaultdict
from .word_patch import q,paragraph_text,Patcher
from .financial.primitives import decimal,entity_literal,semantic_text,unit,scope,periods
from .financial.semantic_rules import REVIEW_RULES,VOCABULARY,STRUCTURE_RULES


def _original_tables(root,reviewer):
    """Reuse only exact-input structural proofs, never financial verdicts.

    Cache detached integer maps in a bounded reviewer-local store. Both complete
    raw XML trees and the revision author are keys, including rejected content.
    Caller mutation cannot alter a later proof; no live nodes are retained.
    """
    from collections import OrderedDict
    from lxml import etree as E
    original=getattr(reviewer,'retention_original',None);author=getattr(reviewer,'retention_author',None)
    if original is None or not author:return {}
    key=(E.tostring(root),E.tostring(original),author)
    cache=getattr(reviewer,'_table_lineage_cache',None)
    if cache is None:cache=OrderedDict();reviewer._table_lineage_cache=cache
    if key in cache:cache.move_to_end(key);return dict(cache[key])
    result=_read_original_tables(root,original,author)
    cache[key]=dict(result)
    while len(cache)>3:cache.popitem(last=False)
    return result


def _read_original_tables(root,original,author):
    """Prove raw table lineage by exact rejection, using a private copy only."""
    from .check import resolve_revisions,signature
    marked=copy.deepcopy(root);marker='bb-original-table-block'
    for bi,node in enumerate(marked.find(q('body'))):
        if node.tag==q('tbl'):node.set(marker,str(bi))
    try:resolve_revisions(marked,False,author)
    except ValueError:return {}
    old=list(original.find(q('body')));rejected=list(marked.find(q('body')))
    if len(old)!=len(rejected) or any(a.tag!=b.tag or signature(a)!=signature(b) for a,b in zip(old,rejected)):return {}
    return {int(node.get(marker)):bi for bi,node in enumerate(rejected) if node.tag==q('tbl') and node.get(marker) is not None}

def _views(root,reviewer,observations=None):
    """Reuse only pure structural metadata for exactly the same raw inputs.

    Original bytes, author, observed records and every scan context invalidate
    the three-entry reviewer-local cache. XML nodes are never cached: returned
    views attach live nodes from this call's root. Source verdicts and write
    authority are always recomputed by the caller's independent proofs.
    """
    if observations is not None and not isinstance(observations,(list,tuple)):
        return _read_views(root,reviewer,observations)
    from collections import OrderedDict
    from lxml import etree as E
    original=getattr(reviewer,'retention_original',None)
    key=(E.tostring(root),reviewer.issuer,repr(reviewer.baseline_periods),repr(reviewer.original_units),
         getattr(reviewer,'retention_author',None),E.tostring(original) if original is not None else None,
         repr(getattr(reviewer,'retention_records',())),repr(observations) if observations is not None else None)
    cache=getattr(reviewer,'_preservation_view_cache',None)
    if cache is None:cache=OrderedDict();reviewer._preservation_view_cache=cache
    if key in cache:
        cache.move_to_end(key)
        result=copy.deepcopy(cache[key]);body=root.find(q('body'))
        for group in result.values():
            for view in group:view['node']=body[view['block']]
        return result
    result=_read_views(root,reviewer,observations)
    metadata=defaultdict(list,{anchor:[{name:value for name,value in view.items() if name!='node'}
                                      for view in group] for anchor,group in result.items()})
    cache[key]=copy.deepcopy(metadata)
    while len(cache)>3:cache.popitem(last=False)
    return result


def _read_views(root,reviewer,observations=None):
    from .direct_financial_review import scan,_cells,_owner,_perimeter
    from .direct_financial_population import original_bindings
    populations=original_bindings(root,reviewer.issuer)
    records=defaultdict(dict)
    for r in (observations if observations is not None else reviewer.observations(root,baseline_periods=reviewer.baseline_periods,include_empty=True,original_units=reviewer.original_units)):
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
        result[anchor].append({'block':bi,'node':node,'records':records[bi],'claims':claims,'scope_title':semantic,'population_context':populations.get(bi)})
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


def _header_rotation(original,model,position,record,author):
    """Prove a header revision moved an unchanged cell to a different claim.

    This is preservation evidence only. Exact table rejection establishes the
    old physical cell, then both full row/column claims are checked separately.
    """
    from .check import resolve_revisions,signature
    from .direct_financial_review import _cells
    node=_paragraph(model,position)
    if node is None or any(n.tag in (q('ins'),q('del'),q('moveFrom'),q('moveTo')) for n in node.iter()):return False
    rows=_cells(model['node']);ri,ci=position
    if ri>=len(rows) or ci>=len(rows[ri]):return False
    column,width,_=rows[ri][ci]
    if width!=1:return False
    # An unrelated revision does not explain this cell's changed period.
    revised=[]
    for row_index,row in enumerate(rows[:ri]):
        if any(decimal(value) is not None for _,_,value in row):break
        for cell_index,(col,span,_) in enumerate(row):
            if not col<=column<col+span:continue
            cell=model['node'].findall(q('tr'))[row_index].findall(q('tc'))[cell_index]
            for paragraph in cell.findall(q('p')):
                if not _numeric_revision(paragraph,author):continue
                dates=periods(paragraph_text(paragraph))
                try:prior=periods(paragraph_text(resolve_revisions(copy.deepcopy(paragraph),False,author)))
                except ValueError:continue
                current_claim=tuple(record.get('period_claim',()))
                if current_claim in {(d.get('start'),d['end']) for d in dates} and [(d.get('start'),d['end']) for d in dates]!=[(d.get('start'),d['end']) for d in prior]:revised.extend(prior)
    if not revised:return False
    marked=copy.deepcopy(model['node']);marker='{urn:bondbuddy:independent-retention-origin}cell'
    for cell in marked.iter(q('tc')):cell.attrib.pop(marker,None)
    marked.findall(q('tr'))[ri].findall(q('tc'))[ci].set(marker,'selected')
    try:resolve_revisions(marked,False,author)
    except ValueError:return False
    # Compare detached tables on both sides; inherited unused namespace
    # declarations are not document structure and deepcopy drops them.
    if signature(marked)!=signature(copy.deepcopy(original['node'])):return False
    found=[(r,c) for r,row in enumerate(marked.findall(q('tr'))) for c,cell in enumerate(row.findall(q('tc'))) if cell.get(marker)=='selected']
    if len(found)!=1:return False
    prior=original['records'].get(found[0])
    if not prior or not _same_value_and_state(prior,record):return False
    old_claim,new_claim=_claim(prior),_claim(record)
    if old_claim[3]==new_claim[3] or any(old_claim[i]!=new_claim[i] for i in (0,1,2,4,5)):return False
    return tuple(prior.get('period_claim',())) in {(d.get('start'),d['end']) for d in revised}


def _same_value_and_state(left,right):
    # None is not a value shared by blanks, dashes and arbitrary text.
    return left.get('value')==right.get('value') and left.get('source_state')==right.get('source_state')


def _literal_matches(record,literal):
    if record.get('value') is not None:return decimal(literal) is not None
    state='blank' if not literal.strip() else 'dash' if re.fullmatch(STRUCTURE_RULES['dash']['pattern'],literal.strip()) else None
    return state in REVIEW_RULES['original_retention']['restorable_states'] and state==record.get('source_state')


def _same_literal(left,right):
    a,b=decimal(left),decimal(right)
    return a==b if a is not None and b is not None else left==right


def _original_refuted(record,reviewer):
    if not record.get('source_state'):return reviewer.verdict(record)=='independent_value_mismatch'
    # A same-identity numeric source or exclusively different original states
    # cannot authorize restoring an old empty/dash glyph. Do not select an
    # amount or a competing state when the source itself remains ambiguous.
    key=record.get('key')
    if key and any(r.get('value') is not None for r in reviewer.lookup(key)):return True
    states={r['source_state'] for r in reviewer.states.get(key,())}
    return bool(states) and record['source_state'] not in states


def _population_literals(view,record,reviewer):
    def claims(texts):
        return {scope(label) for text in texts for label in VOCABULARY['reporting_scope_labels']['values']
                if label in semantic_text(text,(reviewer.issuer,))}
    declared=claims(record.get('header_claim',()))
    if not declared:declared=claims((view.get('scope_title',''),))
    return declared


def _original_paragraphs(root,reviewer):
    """Independent paragraph origins, never a financial match or a write verdict.

    This extra permission supports only the explicit body grammar. Fresh plain
    markers stay in a private clone, so they cannot alter drawing namespaces or
    trust an input-supplied origin. Cache exact raw structure, not source verdicts.
    """
    from collections import OrderedDict
    from lxml import etree as E
    from .check import resolve_revisions,signature
    original=getattr(reviewer,'retention_original',None);author=getattr(reviewer,'retention_author',None)
    if original is None or not author:return {}
    body=root.find(q('body'));old_body=original.find(q('body'))
    if body is None or old_body is None:return {}
    transparent={q('bookmarkStart'),q('bookmarkEnd')}
    allowed={q('p'),q('tbl'),q('sectPr')}|transparent
    if any(n.tag not in allowed for b in (body,old_body) for n in b):return {}
    # Standard empty navigation anchors have no heading/content semantics.
    # Their names/IDs are never consulted, and nonempty lookalikes stay unknown.
    if any((b.text or '').strip() or any((n.tail or '').strip() for n in b) for b in (body,old_body)):return {}
    if any(len(n) or (n.text or '').strip() for b in (body,old_body) for n in b if n.tag in transparent):return {}
    if root is original:return {i:i for i,n in enumerate(body) if n.tag==q('p')}
    key=(E.tostring(root),E.tostring(original),author)
    cache=getattr(reviewer,'_paragraph_lineage_cache',None)
    if cache is None:cache=OrderedDict();reviewer._paragraph_lineage_cache=cache
    if key in cache:cache.move_to_end(key);return dict(cache[key])
    marked=copy.deepcopy(root);marker='bb-original-paragraph-block'
    for i,n in enumerate(marked.find(q('body'))):
        if n.tag==q('p'):n.attrib.pop(marker,None);n.set(marker,str(i))
    try:resolve_revisions(marked,False,author)
    except ValueError:return {}
    old=[(i,n) for i,n in enumerate(old_body) if n.tag not in transparent]
    rejected=[n for n in marked.find(q('body')) if n.tag not in transparent]
    if len(old)!=len(rejected) or any(a.tag!=b.tag or signature(a)!=signature(b) for (_,a),b in zip(old,rejected)):return {}
    result={}
    for (i,_),n in zip(old,rejected):
        if n.tag!=q('p'):continue
        try:physical=int(n.get(marker))
        except (ValueError,TypeError):return {}
        if physical in result:return {}
        result[physical]=i
    cache[key]=dict(result)
    while len(cache)>3:cache.popitem(last=False)
    return result


def _same_relative_paragraphs(view,reviewer,expected_context,current_context):
    """Allow only an anchor-title rename after proving both original root IDs."""
    for context in (expected_context,current_context):
        witnesses=context.get('relative_witness',())
        if not witnesses or any(not isinstance(w,(tuple,list)) or len(w)!=5 or not w[1] or not w[3] for w in witnesses):return False
    original=getattr(reviewer,'retention_original',None);node=view.get('node')
    if original is None or node is None:return False
    body=node.getparent()
    if body is None or body.tag!=q('body'):return False
    root=body.getparent()
    if root is None or root.tag!=q('document'):return False
    def normalized(context,origins):
        rows=context.get('relative_root_blocks',());result=[]
        if not rows:return None
        for row in rows:
            if not isinstance(row,(tuple,list)) or len(row)!=6:return None
            declaration,anchor,anchor_level,target,target_level,title=row
            if not isinstance(declaration,str) or not declaration or not isinstance(title,str) or not title:return None
            if any(type(x) is not int for x in (anchor,anchor_level,target,target_level)):return None
            if anchor_level!=0 or target_level!=0 or anchor not in origins or target not in origins or origins[anchor]==origins[target]:return None
            result.append((declaration,origins[anchor],anchor_level,origins[target],target_level,title))
        return tuple(sorted(result))
    left=normalized(expected_context,_original_paragraphs(original,reviewer))
    return left is not None and left==normalized(current_context,_original_paragraphs(root,reviewer))


def _state_population_proven(view,record,reviewer,expected_scope=None,expected_context=None):
    expected=expected_scope or (record['key'][1] if record.get('key') else (record.get('preservation_gap') or {}).get('scope'))
    declared=_population_literals(view,record,reviewer)
    if declared:return declared=={expected}
    context=view.get('population_context') or {}
    if not (_pending_state_claim(record) and context.get('version')==REVIEW_RULES['original_population_context']['version'] and
            context.get('status')=='proven' and context.get('scope')==expected):return False
    if expected_context is not None:
        original=expected_context.get('relative_witness');current=context.get('relative_witness')
        if (original or current) and original!=current and not _same_relative_paragraphs(view,reviewer,expected_context,context):return False
    return True


def _pending_state_claim(record):
    claim=record.get('preservation_gap')
    rule=REVIEW_RULES['original_retention']
    return claim if (record.get('key') is None and isinstance(claim,dict) and
        claim.get('version')==rule['pending_state_version'] and claim.get('role')=='note' and
        claim.get('level') in ('member','subset') and claim.get('members')) else None


def _pending_state_refuted(record,reviewer):
    """Unknown source dimensions can veto, never supply a financial match."""
    claim=_pending_state_claim(record)
    if not claim:return True
    core=(claim['owner'],claim['scope'],claim['account'],tuple(claim['members']),claim['role'],
          claim['perimeter'],claim['level'],tuple(claim['limits']),claim['period'][1],claim['currency'])
    currencies=('元','万元','亿元')
    for source in getattr(reviewer,'preservation_source_records',()):
        scope_conflict=source.get('preservation_scope_conflict',False)
        context=source.get('preservation_population_context') or {};raw_key=source.get('key')
        if context.get('status')=='ambiguous':scope_conflict=True
        elif context.get('status')=='proven':
            bound=raw_key[1] if raw_key else source.get('scope_claim')
            if bound is not None and bound!=context.get('scope'):scope_conflict=True
        key=None if scope_conflict else raw_key
        if key:
            # A complete different identity cannot be this missing-measure
            # claim. Agreement here can only veto preservation, never approve.
            if (*key[:6],*key[7:9],key[10],key[11])!=core:continue
        else:
            old_path=tuple(record.get('row_member_path',()));path=tuple(source.get('row_member_path',()))
            if not old_path or not path:continue
            width=min(len(old_path),len(path))
            if old_path[-width:]!=path[-width:]:continue
            if not scope_conflict and source.get('scope_claim') not in (None,claim['scope']):continue
            if (source.get('period_claim') or (None,None))[1] not in (None,claim['period'][1]):continue
            if source.get('unit') not in (None,record.get('unit')) and not (source.get('unit') in currencies and record.get('unit') in currencies):continue
        if source.get('value') is not None:return True
        if source.get('source_state') and source['source_state']!=record['source_state']:return True
    return False


def _eligible(record):
    rule=REVIEW_RULES['original_retention']
    return ((record.get('value') is not None or record.get('source_state') in rule['restorable_states'] and bool(record.get('key') or _pending_state_claim(record))) and record.get('unit') in ('元','万元','亿元','%','倍') and
        (record.get('period_claim') or (None,None))[1] and
        bool(re.search(r'[A-Za-z\u4e00-\u9fff]',record.get('account',''))) and
        not re.fullmatch(rule['non_financial_row'],record.get('account','')))


def _proof(original,model,position,reviewer,author,model_position=None):
    model_position=model_position if model_position is not None else position
    old=original['records'].get(position);current=model['records'].get(model_position)
    if not old or not current or not _eligible(old) or _same_value_and_state(old,current):return False
    if _claim(old)!=_claim(current):return False
    gap=_pending_state_claim(old)
    if old.get('source_state'):
        if not _state_population_proven(original,old,reviewer):return False
        if not _population_literals(original,old,reviewer) and not _state_population_proven(model,current,reviewer,gap['scope'],original.get('population_context') or {}):return False
        if gap:
            if _pending_state_refuted(old,reviewer) or not _header_rotation(original,model,model_position,current,author):return False
        elif reviewer.source_identity_incomplete(old['key']):return False
    if reviewer.verdict(current)=='independently_verified' or _original_refuted(old,reviewer):return False
    node=_paragraph(model,model_position);baseline=_paragraph(original,position)
    if baseline is None or not (_numeric_revision(node,author) or _header_rotation(original,model,model_position,current,author)):return False
    # A model may roll a whole band. This fact can now occupy a physical
    # column whose rejected text belongs to another period. The immutable
    # fact literal, not that column's deleted text, is preservation evidence.
    return _literal_matches(old,paragraph_text(baseline))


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
            if not _same_value_and_state(record,current):continue
            if not _proof(raw,model,position,reviewer,author,model_position):continue
            if old.get('source_state') and not _population_literals(raw,old,reviewer) and not _state_population_proven(trial,record,reviewer,old['preservation_gap']['scope'],raw.get('population_context') or {}):continue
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
    # Restoration must ultimately find this exact original claim and literal
    # state/value. Reject an absent necessary witness before constructing
    # document-wide views. This filter never grants restoration authority.
    claim=_claim(record)
    if not any(_same_value_and_state(record,view['records'][position])
               for group in originals.values() for view in group for position in view['claims'].get(claim,())):return False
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
        if not _same_value_and_state(record,raw):return False
        if not _proof(original,prior,origin_position,reviewer,reviewer.retention_author,prior_position):return False
        if raw.get('source_state') and not _population_literals(original,raw,reviewer) and not _state_population_proven(views[0],record,reviewer,raw['preservation_gap']['scope'],original.get('population_context') or {}):return False
        from .check import signature,resolve_revisions
        a=_paragraph(views[0],position);b=_paragraph(original,origin_position);previous=_paragraph(prior,prior_position)
        if a is None or b is None or previous is None:return False
        if not _same_literal(paragraph_text(a),paragraph_text(b)):return False
        try:
            rejected_before=resolve_revisions(copy.deepcopy(previous),False,reviewer.retention_author)
            rejected_after=resolve_revisions(copy.deepcopy(a),False,reviewer.retention_author)
        except ValueError:return False
        return signature(rejected_before)==signature(rejected_after)
    return False
