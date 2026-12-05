"""Locate disclosure checks in the delivered Word or the specific signed source material."""
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from .direct_source_facts import checked_path


class WordLabels:
    def __init__(self,reader):
        self.reader=reader
        self.numbers={}
        tables=paragraphs=0
        for n,b in sorted(reader.blocks.items()):
            if 'rows' in b:
                tables+=1
                self.numbers[n]=tables
            else:
                paragraphs+=1
                self.numbers[n]=paragraphs

    def position(self,loc,op=None,table_only=False):
        parts=loc.split('/')
        if not re.fullmatch(r'docx/(?:p/\d+|table/\d+|t/\d+/\d+/\d+)',loc):
            return ''
        block=int(parts[2])
        absolute=self.reader.block_position(block,op)
        b=self.reader.blocks.get(absolute)
        if b is None:
            return ''
        if 'rows' not in b:
            text=' '.join(b.get('text','').split())
            snippet=text[:48]+('…' if len(text)>48 else '')
            return f'第{self.numbers[absolute]}段'+(f'“{snippet}”' if snippet else '')
        title=''
        for n in range(absolute-1,-1,-1):
            prior=self.reader.blocks.get(n,{})
            if 'rows' in prior:
                break
            line=' '.join(prior.get('text','').split())
            if re.match(r'^表\s*[\d一二三四五六七八九十]+',line):
                title=line
                break
            if prior.get('heading_level') or n<absolute-12:
                break
        table=f'第{self.numbers[absolute]}张表'+(f'“{title}”' if title else '')
        if len(parts)!=5 or table_only:
            return table
        row,col=map(int,parts[3:])
        target=self.reader.row_position(block,row)
        if target>=len(b['rows']):
            return table
        row_values=b['rows'][target]
        coords=b['source_coords'][target]
        if col not in coords:
            return table
        logical=coords.index(col)
        # Borrower and lender can occupy separate columns; a row number alone
        # or just the first (often ordinal) cell does not identify a contract.
        names=[str(v).strip() for v in row_values[:logical] if v and re.search(r'[a-zA-Z\u3400-\u9fff]',str(v))]
        header=b['rows'][0]
        if target and logical<len(header) and header[logical]:
            names.append(str(header[logical]).strip())
        terms='、'.join(dict.fromkeys(names[:2]+names[2:][-1:]))
        return f'{table}第{target+1}行第{logical+1}列'+(f'（{terms}）' if terms else '')


# Each pair identifies the producer of a placeholder and its narrower source
# reason. A second reason on the same obligation (e.g. historic EBITDA) remains independent.
CELL_GAP_REASONS={
    'verified_note_schedule_rollforward':{'current_note_member_not_printed','current_note_member_period_unverified',
        'debt_tenor_subclass_not_verified','ranked_allowance_not_reconciled','current_note_table_basis_unverified'},
    'financial_ratio_schedule':{'ratio_schedule_field_unverified'},
}


def describe_check(root,data,anchors,reader,items,operations,pending,issues,retained):
    from .direct_obligations import FinalLocations
    labels=WordLabels(reader)
    for decision in retained:
        decision['display_location']=labels.position(decision['location'])
    materials={m['path']:m for m in data['materials']}
    knowledge={k['local_path']:k for k in data.get('knowledge',())}
    by_id=defaultdict(list)
    by_cell={}
    for p in pending:
        ident=p['id']
        item=items.get(ident,{})
        op=operations.get(ident)
        if (not p.get('disclosure') and len(item.get('documentary_gaps',()))==1
                and op and op['kind']=='insert_after' and p.get('reason')==item['documentary_gaps'][0].get('reason')
                and reader.read(p['location'],op)==op['new']):
            p['disclosure']=op['new']
        where=labels.position(p['location'],op if op and op['kind']=='insert_after' else None)
        if where:
            p['display_location']=where
        by_id[ident].append(p)
        if p.get('disclosure') and p['disclosure']==item.get('gap_summary'):
            for loc,field in item.get('covered_loan_fields',()):
                by_cell[loc,field]=ident

    @lru_cache(maxsize=None)
    def material_word(path):
        material=materials[path]
        return WordLabels(FinalLocations(checked_path(root,path,material.get('sha256')),[]))

    result=[]
    for source in issues:
        s=dict(source)
        reason=s['reason']
        loc=s.get('location') or ''
        if loc.startswith('docx/'):
            where=labels.position(loc,table_only=reason=='source_row_schedule_not_reconciled')
            if where:
                s['display_location']=where
            if reason=='historic_column_without_verified_mapping':
                s.update(original_header=anchors.read(loc),delivered_header=reader.read(loc))
        path,_,address=s.get('source','').partition('#')
        if path in materials:
            filename=materials[path].get('filename') or Path(path).name
            name=filename.replace('\\','/').rsplit('/',1)[-1]
            detail=''
            if address.startswith('docx/'):
                detail=material_word(path).position(address)
            elif m:=re.fullmatch(r'xlsx/([^/]+)/([A-Z]+[0-9]+)',address):
                detail=f'工作表“{unquote(m[1])}” {m[2]}'
            elif m:=re.match(r'pdf/(\d+)',address):
                detail=f'第{m[1]}页'
            s['source_display']='《'+name+'》'+detail
        elif path in knowledge:
            title=Path(knowledge[path].get('path') or path).name
            lines=re.fullmatch(r'text/(\d+)-(\d+)',address)
            s['source_display']='承销知识《'+title+'》'+(f'第{lines[1]}行' if lines else '')
        ident=s.get('obligation_id')
        item=items.get(ident,{})
        related=by_id.get(ident,[])
        cell_reason=reason in CELL_GAP_REASONS.get(item.get('reason'),()) or (
            reason=='new_period_cell_disclosed_as_unverified' and item.get('disclosed_gap'))
        if cell_reason and len(related)==1 and related[0]['action']=='disclosed_source_gap' and item['location']==loc:
            related[0]['source_reason']=reason
            s['covered_by_pending_id']=ident
        elif reason=='loan_field_not_disclosed' and (key:=(loc,s.get('field'))) in by_cell:
            s['covered_by_pending_id']=by_cell[key]
        elif not ident and loc:
            # Several unrelated obligations can share a cell. Require the exact
            # source reason, physical location and checked pending disclosure.
            qualified=s['qualification'] if reason=='generic_debt_value_superseded' else reason
            matches=[i for i in s['related_obligations'] if items.get(i,{}).get('reason')==qualified and
                     items[i]['location']==loc and len(by_id.get(i,[]))==1 and by_id[i][0].get('reason')==qualified and
                     by_id[i][0].get('disclosure') and not s.get('field') and not s.get('label')]
            if len(matches)==1:
                s['covered_by_pending_id']=matches[0]
                by_id[matches[0]][0]['source_reason']=qualified
        result.append(s)
    return result
