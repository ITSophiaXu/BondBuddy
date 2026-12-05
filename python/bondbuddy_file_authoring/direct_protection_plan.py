"""Bind approved edits to original Word nodes before changing any coordinates."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from .template_manifest import capability_limits, node_text
from .word_patch import paragraph_text, q


STRUCTURAL = {'delete', 'move', 'insert_row', 'insert_column', 'delete_column'}
NUMBER = r'[+＋−－-]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?'
UNIT = r'(?:万亿|亿|万|千)?元|[%％]'
PERIOD = r'(?:19|20)\d{2}年(?:年度|度|末|底|(?:1\s*[-至—–~～]\s*)?\d{1,2}月(?:末|底|\d{1,2}日)?)'
FIELD = re.compile(r'(?P<period>'+PERIOD+r')|(?P<number>'+NUMBER+r')(?P<spacing>\s*)(?P<unit>'+UNIT+r')')
ATOM = re.compile(r'(?:'+NUMBER+r')(?:\s*(?:'+UNIT+r'))?|'+PERIOD)
TERM = re.compile(r'(?:19|20)\d{2}[-./年]\d{1,2}[-./月]\d{1,2}日?')
LEGAL_CLAUSE = re.compile(r'应当|不得|须|违约|债权人|持有人会议|通知|决议|章程')
PLACEHOLDER = re.compile(
    r'^(?:[.。…—－_\s]+|[【\[（(]?(?:略|同上|不详|略去|省略|待补(?:充)?|待填(?:写)?|待完善|待人工确认|'
    r'参见(?:上文|下文|相关章节)|详见(?:上文|下文|相关(?:章节|内容)|附件))[】\]）)]?[。.!！]?)$')


def fail(code):
    raise ValueError('WORD_PROTECTION_' + code)


def checked_text(value, *, empty=False):
    if not isinstance(value, str) or len(value) > 100_000 or (not empty and not value.strip()):
        fail('TEXT_INVALID')
    if any(ord(c) < 32 and c not in '\t\n' for c in value):
        fail('TEXT_INVALID')
    return value


def physical(body, loc):
    m = re.fullmatch(r'docx/(p|t)/(\d{1,8})(?:/(\d{1,8})(?:/(\d{1,8}))?)?', loc) if isinstance(loc, str) else None
    if not m or int(m[2]) >= len(body):
        fail('LOCATION_INVALID')
    node = body[int(m[2])]
    if node.tag != q('p' if m[1] == 'p' else 'tbl') or (m[1] == 'p' and m[3]):
        fail('LOCATION_INVALID')
    for tag, idx in [('tr', m[3]), ('tc', m[4])]:
        if idx is not None:
            children = node.findall(q(tag))
            if int(idx) >= len(children):
                fail('LOCATION_INVALID')
            node = children[int(idx)]
    return node


def paragraphs_of(node):
    if node.tag == q('p'):
        return [node]
    if node.tag == q('tc') and node.find(q('tbl')) is None:
        merge = node.find(q('tcPr') + '/' + q('vMerge'))
        if merge is None or merge.get(q('val'), 'continue') != 'continue':
            return node.findall(q('p'))
    fail('LOCATION_INVALID')


def unique_span(value, old):
    start = value.find(old)
    if start < 0 or value.find(old, start + 1) >= 0:
        fail('ANCHOR_NOT_UNIQUE')
    return start


def normal_table(table):
    grid = table.find(q('tblGrid'))
    rows = table.findall(q('tr'))
    if not rows or grid is None or not len(grid) or capability_limits(table) or table.find('.//' + q('tbl')) is not None:
        fail('COMPLEX_TABLE')
    cols = grid.findall(q('gridCol'))
    for row in rows:
        cells = row.findall(q('tc'))
        if len(cells) != len(cols) or any(len(c.findall(q('p'))) != 1 for c in cells):
            fail('COMPLEX_TABLE')
    return rows, cols


@dataclass
class Structure:
    kind: str
    node: object
    op: dict
    anchor: object = None


def check_narrative(before, after):
    before, after = before.strip(), after.strip()
    if before and (not after or PLACEHOLDER.fullmatch(after)):
        fail('CONTENT_LOSS')
    if len(before) >= 32:
        # A long factual paragraph cannot become a heading or unrelated prose
        # through a sequence of individually small authorized field changes.
        if len(after) * 2 < len(before):
            fail('CONTENT_LOSS')


def _financial_signature(text):
    """Keep every character outside a financial value or reporting-period span."""
    parts=[]
    cursor=0
    for m in FIELD.finditer(text):
        if m['period']:
            context=re.split('[。；;！？]',text[max(0,m.start()-80):m.start()])[-1]
            token=m['period']
            if LEGAL_CLAUSE.search(context) or not (
                    re.search(r'截至|截止|报告期|报表|财务|报告年度|会计期间',context)
                    or token.endswith(('末','底','度')) or re.search(r'年1\s*[-至—–~～]',token)):
                continue
            kind=('reporting_period',)
        else:
            # A contractual sum cannot change under an adjacent financial edit.
            lead=re.split('[。；;，,！？]',text[max(0,m.start()-65):m.start()])[-1]
            if LEGAL_CLAUSE.search(lead):continue
            kind=('number',m['spacing'],m['unit'])
        parts.extend((text[cursor:m.start()],kind));cursor=m.end()
    parts.append(text[cursor:])
    return parts


def _ratio_projection(op,old,node,companion,fields):
    from .direct_ratio_prose_protection import projected
    from .direct_financial_ratio_schedules import TURNOVER,SOLVENCY,row_label
    if node.tag!=q('p') or node_text(node)!=old or not isinstance(fields,list) or not fields:
        fail('FIELD_AUTHORITY')
    more=op['field_binding'].get('other_spans',[])
    if not isinstance(more,list) or any(not isinstance(f,dict) or not isinstance(f.get('start'),int)
           or not isinstance(f.get('end'),int) or not isinstance(f.get('value'),str)
           or not 0<=f['start']<f['end']<=len(old) for f in [*fields,*more]):
        fail('FIELD_AUTHORITY')
    tables={}
    atoms=[]
    for f in fields:
        cell=f.get('cell')
        if not isinstance(cell,str) or not re.fullmatch(r'docx/t/\d+/\d+/\d+',cell) or not any(ref.endswith('#'+cell) for ref in op['evidence']):
            fail('FIELD_AUTHORITY')
        tid,_,c=map(int,cell.split('/')[2:])
        if tid>=list(node.getparent()).index(node):
            fail('FIELD_AUTHORITY')
        physical_cell=physical(node.getparent(),cell)
        ratio_label=row_label(node_text(physical_cell.getparent().find(q('tc'))))[0]
        if ratio_label not in TURNOVER and ratio_label not in SOLVENCY or f['value']==old[f['start']:f['end']]:
            fail('FIELD_AUTHORITY')
        tbl=physical_cell.getparent().getparent()
        if (tid,c) not in tables:
            tables[tid,c]=(tid,[[node_text(tc) for tc in row.findall(q('tc'))] for row in tbl.findall(q('tr'))],c)
        atoms.append(((f['start'],f['end'],f['value']),cell))
    body=node.getparent()
    blocks={i:({'text':paragraph_text(n)} if n.tag==q('p') else {'rows':True})
            for i,n in enumerate(body) if n.tag in (q('p'),q('tbl'))}
    return projected(old,[(f['start'],f['end'],f['value']) for f in more],tables.values(),companion,atoms,
                     blocks,body.index(node))


def comparative_gap_text(old,day):
    return f'{old}（{day}比较数待核）'


def printed_comparative(text,day):
    suffix=f'（{day}比较数待核）'
    if text.endswith(suffix):
        raw=text[:-len(suffix)]
        if re.fullmatch(NUMBER+r'\s*[%％]?',raw.strip()):
            return raw
    return text


REBUILT_FIELD_TAGS = {
    'zero_service_denominator':'tc',
    'note_period_narrative':'p',
    'retained_statement_share_period':'p',
    'note_period_table_cell':'tc',
    'ranked_other_receivable_text':'tc', 'other_receivable_cell':'tc',
    'published_contract_estimate':'tc', 'verified_disclosure_state':'tc',
    'historical_guarantor_name_cell':'tc', 'historical_director_count_paragraph':'p',
    'historical_governance_risk_paragraph':'p',
    'paired_reporting_period':'tc', 'accounting_change_declaration':'p','financial_assessment_period':'p',
    'issuance_pre_issue_basis':'p',
    'closed_interim_report_source':'p',
}


def _field_binding(op,old,new,node,companion=None,ranked_fields=None):
    binding=op.get('field_binding')
    if binding is None:return False
    if (op.get('host_authorized') is not True or not isinstance(binding,dict) or
            binding.get('old')!=old or binding.get('new')!=new):
        fail('FIELD_AUTHORITY')
    projected=old
    if binding.get('kind') in REBUILT_FIELD_TAGS:
        if node.tag!=q(REBUILT_FIELD_TAGS[binding['kind']]) or node_text(node)!=old or (ranked_fields or {}).get(op['location'])!=op:
            fail('FIELD_AUTHORITY')
        return True
    if 'ratio_cells' in binding:
        projected=_ratio_projection(op,old,node,companion or {},binding['ratio_cells'])
    if binding.get('kind')=='verified_ratio_series':
        if projected==old or projected!=new:
            fail('FIELD_AUTHORITY')
        return True
    if binding.get('kind')=='historical_point_qualifiers':
        # A dated qualification may precede the old balance composition or receipts
        # claim. Removing exactly these insertions must restore the ordinary full
        # paragraph signature, including every other character of every clause.
        qualifier=re.compile(r'(?<=[，,。；;])按截至(?P<day>'+PERIOD+r')的原披露，'
                             r'(?=\s*(?:主要[为是]|其中|虽然目前|发行人[^。；;，,]{0,12}主要[为是]|截至(?:报告期末|最近一期末)'
                             r'|具体情况如下|此外[，,]发行人存在融资租赁物受限))')
        series_qualifier=re.compile(r'(?<=[，,。；;])按截至(?P<day>\d{4}年\d{1,2}月\d{1,2}日)的原报告期披露，')
        series=list(series_qualifier.finditer(new))
        if series:
            from .direct_source_facts import periods
            from .direct_rolling_disclosures import historical_percentage_clause
            # The original amount and percentage span stays verbatim, and its
            # cutoff must exist on a physical table cited by the signed plan.
            origin=node.getparent()
            body_elements=list(origin)
            table_ids={int(m[1]) for ref in op.get('evidence',()) if (m:=re.search(r'#docx/t/(\d+)/',ref))}
            prior_days={day for i in table_ids if i<len(body_elements) and body_elements[i].tag==q('tbl')
                        for row in body_elements[i].findall(q('tr'))[:3] for tc in row.findall(q('tc'))
                        for day,_,_ in periods(node_text(tc))}
            for m in series:
                claim=historical_percentage_clause(new[m.end():])
                if (not periods(m['day']) or periods(m['day'])[0][0] not in prior_days or
                        not claim or claim not in old or LEGAL_CLAUSE.search(claim)):
                    fail('FIELD_AUTHORITY')
        kept=series_qualifier.sub('',qualifier.sub('',new))
        old_days={m[0] for m in re.finditer(PERIOD,old)}
        qualified_claims=[re.split(r'[。；;！？]',new[m.end():],maxsplit=1)[0] for m in qualifier.finditer(new)]
        if (node.tag!=q('p') or node_text(node)!=old or qualifier.search(old) or series_qualifier.search(old) or new==kept or old==kept
                or any(m['day'] not in old_days for m in qualifier.finditer(new))
                or any(LEGAL_CLAUSE.search(claim) or '承诺' in claim for claim in qualified_claims)
                or (projected!=kept if 'ratio_cells' in binding else _financial_signature(old)!=_financial_signature(kept))):
            fail('FIELD_AUTHORITY')
        return True
    if binding.get('kind')=='retained_bond_term':
        from .direct_bond_carrying_values import TERM_GAP,term_dates
        from .direct_component_note import AmbiguousNote
        row=node.getparent()
        raw=old.removesuffix(TERM_GAP)
        if (node.tag!=q('tc') or row.tag!=q('tr') or node_text(node)!=old or
                not (raw==old and new==old+TERM_GAP or raw!=old and new==raw)):
            fail('FIELD_AUTHORITY')
        header=row.getparent().find(q('tr'))
        col=row.findall(q('tc')).index(node)
        heads=[node_text(c).strip() for c in header.findall(q('tc'))]
        if col>=len(heads) or heads[col]!='发行期限' or '债券名称' not in heads or '债券净额' not in heads:
            fail('FIELD_AUTHORITY')
        try:
            term_dates(raw)
        except AmbiguousNote:
            fail('FIELD_AUTHORITY')
        return True
    if binding.get('kind')=='historical_gap':
        period=binding.get('period')
        try:
            valid_period=isinstance(period,str) and date.fromisoformat(period).isoformat()==period
        except ValueError:
            valid_period=False
        expected=f'本期未核实（原{period}列示{old if old else "空白"}）'
        if (not valid_period or node.tag!=q('tc') or node_text(node)!=old or new!=expected or
                not (ATOM.fullmatch(old.strip()) or old.strip() in ('','-','—','–','－'))):
            fail('FIELD_AUTHORITY')
        return True
    if binding.get('kind')=='retained_comparative_difference':
        day=binding.get('period')
        try:
            valid=isinstance(day,str) and date.fromisoformat(day).isoformat()==day
        except ValueError:
            valid=False
        raw=printed_comparative(old,day)
        if (not valid or node.tag!=q('tc') or node_text(node)!=old or not re.fullmatch(NUMBER+r'\s*[%％]?',raw.strip())
                or not any('#xlsx/' in ref for ref in op.get('evidence',()) if isinstance(ref,str))
                or not (old==raw and new==comparative_gap_text(raw,day) or old!=raw and new==raw)):
            fail('FIELD_AUTHORITY')
        return True
    valid={
        'legal_entity':r'[\w（）()·&＆\- ]{2,90}(?:公司|分行|支行|银行|合作社|委员会|管理局|管理中心|厂|集团)',
        'credit_rating':r'(?:[ABC]{1,3}|D)[+＋−－-]?',
        'loan_guarantee':r'(?:保证|担保|抵押|质押|信用)(?:[、和及+](?:保证|担保|抵押|质押|信用))*(?:借款|贷款)?',
    }.get(binding.get('kind')) if isinstance(binding.get('kind'),str) else None
    if not valid or not all(re.fullmatch(valid,v.strip()) and not LEGAL_CLAUSE.search(v) for v in (old,new)):
        fail('FIELD_AUTHORITY')
    return True


def _atomic_cell(before,after):
    old,new=before.strip(),after.strip()
    if not old or old in {'—','-'}:return bool(ATOM.fullmatch(new))
    if ATOM.fullmatch(old) and ATOM.fullmatch(new):return True
    # A standalone physical loan-tenor cell may contain several dated ranges.
    # Prose surrounding a date is protected by the narrative signature.
    def tenor(text):
        return bool(TERM.findall(text)) and not re.sub(r'[\s至年月日~～/—–－\-]+','',TERM.sub('',text))
    return tenor(old) and tenor(new)


def _structure(body, node, op):
    kind = op['kind']
    if kind == 'insert_after':
        if node.tag != q('p') or node.getparent() is not body:
            fail('LOCATION_INVALID')
        unique_span(node_text(node), checked_text(op.get('old')))
        props = node.find(q('pPr'))
        if props is not None and 'existing_revisions' in capability_limits(props):
            fail('COMPLEX_PARAGRAPH')
        value = checked_text(op.get('new'))
        if PLACEHOLDER.fullmatch(value.strip()) or '\n' in value:
            fail('TEXT_INVALID')
        return Structure(kind, node, op)
    if op.get('host_authorized') is not True:
        fail('STRUCTURE_AUTHORITY_REQUIRED')
    if kind in {'insert_row', 'insert_column', 'delete_column'}:
        if node.tag != q('tc') or node.getparent().getparent().tag != q('tbl'):
            fail('LOCATION_INVALID')
        row, table = node.getparent(), node.getparent().getparent()
        rows, cols = normal_table(table)
        if node_text(node) != checked_text(op.get('old'), empty=True):
            fail('ANCHOR_MISMATCH')
        if kind == 'delete_column':
            if len(cols) < 2:
                fail('LAST_COLUMN')
        else:
            values = op.get('cells')
            if not isinstance(values, list) or len(values) != (len(cols) if kind == 'insert_row' else len(rows)):
                fail('CELL_COUNT')
            for value in values:
                checked_text(value, empty=True)
            if not any(v.strip() for v in values) or op.get('new') != values[0]:
                fail('CELL_VALUES')
        if kind == 'insert_row' and row.findall(q('tc'))[0] is not node:
            fail('ROW_ANCHOR')
        if kind != 'insert_row' and rows[0] is not row:
            fail('COLUMN_ANCHOR')
        return Structure(kind, node, op)
    if node.tag not in {q('p'), q('tbl'), q('tr')} or node_text(node) != checked_text(op.get('old'), empty=True):
        fail('ANCHOR_MISMATCH')
    if kind == 'delete' and node.tag == q('tbl'):
        # Marking every original row is safe for a complete table deletion:
        # drawings and merged cells inside it stay in the rejected version.
        if 'existing_revisions' in capability_limits(node):
            fail('COMPLEX_STRUCTURE')
    elif capability_limits(node) or any(n.tag in {q('bookmarkStart'), q('bookmarkEnd'), q('commentRangeStart'),
                                                q('commentRangeEnd'), q('commentReference'), q('hyperlink'),
                                                q('footnoteReference'), q('endnoteReference')} for n in node.iter()):
        fail('COMPLEX_STRUCTURE')
    if kind == 'move':
        anchor = physical(body, op.get('destination'))
        if node is anchor or anchor.getparent() is not node.getparent() or (
                node.tag == q('tr') and anchor.tag != q('tr')):
            fail('MOVE_ANCHOR')
        return Structure(kind, node, op, anchor)
    if op.get('new') not in ('', None):
        fail('TEXT_INVALID')
    return Structure(kind, node, op)


def bind(body, ops, ranked_fields=None):
    if not isinstance(ops, list) or len(ops) > 5000:
        fail('OPERATION_COUNT')
    changes, structures = defaultdict(list), []
    bound_fields=set()
    restored_terms={}
    companion={op['location']:op for op in ops if isinstance(op,dict) and isinstance(op.get('location'),str)
               and op['location'].startswith('docx/t/') and op.get('kind')=='replace'}
    for op in ops:
        if not isinstance(op, dict) or not isinstance(op.get('obligation_id'), str) or not op['obligation_id'].strip():
            fail('OBLIGATION_REQUIRED')
        evidence = op.get('evidence')
        if not isinstance(evidence, list) or not evidence or not all(isinstance(s, str) and s.strip() for s in evidence):
            fail('EVIDENCE_REQUIRED')
        node = physical(body, op.get('location'))
        kind = op.get('kind')
        if not isinstance(kind, str):
            fail('OPERATION_KIND')
        if kind in STRUCTURAL or kind == 'insert_after':
            structures.append(_structure(body, node, op))
            continue
        if kind != 'replace':
            fail('OPERATION_KIND')
        old, new = checked_text(op.get('old'), empty=True), checked_text(op.get('new'))
        if old == new or PLACEHOLDER.fullmatch(new.strip()):
            fail('CONTENT_LOSS')
        ps = paragraphs_of(node)
        value = '\n'.join(paragraph_text(p) for p in ps)
        if not old.strip():
            # An empty source value is still an exact anchor when the physical
            # cell consists of one entirely empty paragraph.
            if node.tag != q('tc') or len(ps) != 1 or value != old:
                fail('ANCHOR_NOT_UNIQUE')
            start = 0
        else:
            start = unique_span(value, old)
        for p in ps:
            extent = len(paragraph_text(p))
            if start >= 0 and start + len(old) <= extent:
                if capability_limits(p):
                    fail('COMPLEX_PARAGRAPH')
                if '\n' in new and '\n' not in old:
                    fail('PARAGRAPH_BOUNDARY')
                changes[p].append((start, start + len(old), new))
                if _field_binding(op,old,new,node,companion,ranked_fields):
                    bound_fields.add((p,start,start+len(old),new))
                    if op['field_binding']['kind']=='retained_bond_term' and len(new)<len(old):
                        # The binding has verified the full cell, original dates and exact removed warning.
                        restored_terms[p]=new
                break
            start -= extent + 1
        else:
            fail('PARAGRAPH_BOUNDARY')
    for p, spans in changes.items():
        spans.sort(reverse=True)
        value = paragraph_text(p)
        right, after, guarded = len(value), value, value
        for start, end, new in spans:
            if end > right or (start == end and len(spans) > 1):
                fail('OVERLAPPING_EDITS')
            after = after[:start] + new + after[end:]
            if (p,start,end,new) not in bound_fields:
                guarded=guarded[:start]+new+guarded[end:]
            right = start
        check_narrative(restored_terms.get(p,value) if len(spans)==1 else value, after)
        if (value!=guarded and not (p.getparent().tag==q('tc') and _atomic_cell(value,guarded))
                and _financial_signature(value)!=_financial_signature(guarded)):
            fail('PROTECTED_PROSE')
    # Addresses always refer to the unmodified baseline. Detect incompatible
    # destructive edits in advance, including removing the destination anchor.
    removed = set()
    anchors = [action.anchor for action in structures if action.anchor is not None] + list(changes)
    for action in structures:
        if action.kind in {'delete', 'move'}:
            if action.node in removed:
                fail('STRUCTURAL_CONFLICT')
            removed.add(action.node)
        elif action.kind == 'delete_column':
            row = action.node.getparent()
            index = row.findall(q('tc')).index(action.node)
            removed_cells = [r.findall(q('tc'))[index] for r in row.getparent().findall(q('tr'))]
            if removed.intersection(removed_cells):
                fail('STRUCTURAL_CONFLICT')
            removed.update(removed_cells)
        else:
            anchors.append(action.node)
    for node in list(removed) + anchors:
        if (node in removed and node in anchors) or any(a in removed for a in node.iterancestors()):
            fail('STRUCTURAL_CONFLICT')
    return changes, structures
