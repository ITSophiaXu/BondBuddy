"""Verify an issuer's note component balance and its share of total assets at one date."""
import re
from datetime import date
from functools import cached_property
from urllib.parse import unquote

from .direct_narrative_series import NON_STATUTORY, OTHER_COMPANY, THIRD_PARTY, agrees, contradicted
from .direct_obligations_narrative import MONEY, TARGET, dated, numeric
from .direct_source_facts import (DATE, FOREIGN, HEADERS, UNIT, UNIT_SCALE, amount, checked_path,
                                  compact, headers, label_key, periods, scopes, word_content)


SUBJECT = r'(?:发行人|本集团)'
NAME = r'[\u3400-\u9fff]{2,18}?'
CLAIM = re.compile(r'^(?:\d+[、.])?(?:截至|截止至|截止)?(?P<day>'+DATE.pattern+r')(?:末)?[,、]?'
                   +SUBJECT+r'(?:的)?(?P<scope>合并(?:口径)?)?(?P<topic>'+NAME+r')(?:中|的)'
                   r'(?P<component>'+NAME+r')(?:的)?(?:账面)?余额(?:为|是)'+MONEY.pattern+
                   r'[,；;]占(?:发行人)?(?:合并)?总资产(?:的)?(?:比例|比重)?(?:为|是)?'
                   r'(?P<rate>\d+(?:\.\d+)?)%(?=$|[,。；;！？])')
MONEY_END = re.compile(MONEY.pattern+r'$')
SCOPE_CLAIM = re.compile(r'(?:本募集说明书|本报告).{0,30}(?:财务数据|财务指标).{0,20}均(?:为|按|采用)合并口径')
SCHEDULE_PREFIX = re.compile(r'^(?:表\d+(?:[-.－]\d+)*[:.、]?)?(?:截至|截止至|截止)?')
REPORT_WINDOW = re.compile(r'^(?:(?:最近|近)[一二两三四五六七八九十\d]+年(?:(?:及|又|和)?[一二两三四五六七八九十\d]+期)?末?)?')
CAPTION_END = r'(?:的)?(?:构成|分类|明细)(?:情况|列示)?(?:表)?'


def original_claim(text, issuer):
    normalized=compact(text).replace(issuer,'发行人')
    match=CLAIM.match(normalized)
    if not match:
        return None
    before=[day for day,kind,_ in periods(match['day']) if kind=='point']
    if len(before)!=1:
        return None
    money=MONEY_END.search(normalized[:normalized.index('占',match.start('component'))].rstrip(',；;'))
    topic,component=match['topic'],match['component']
    if (not money or THIRD_PARTY.search(topic+component) or OTHER_COMPANY.search(topic+component)
            or NON_STATUTORY.search(topic+component) or scopes(topic+component)):
        return None
    return dict(topic=topic,component=component,before=before[0],value=money[1],unit=money[2],rate=match['rate'],
                explicit_scope=bool(match['scope']),rest=normalized[:match.end('day')]+normalized[match.end():])


def surrounding(blocks, index):
    result=[]
    for pos in range(index-1,-1,-1):
        block=blocks.get(pos,{})
        if 'text' not in block:
            break
        line=compact(block['text'])
        if len(line)>110 or re.search('[。；！？]',line):
            break
        if line:
            result.append((pos,line))
    return list(reversed(result))


def caption(line, issuer, label):
    line=SCHEDULE_PREFIX.sub('',line.replace(issuer,'发行人'),count=1)
    line=DATE.sub('',line,count=1)
    if not line.startswith('发行人'):
        return False
    line=REPORT_WINDOW.sub('',line.removeprefix('发行人'),count=1)
    return bool(re.fullmatch(r'(?:合并(?:口径)?)?'+re.escape(label)+CAPTION_END,line))


class ComponentShares:
    def __init__(self,root,data,series,blocks):
        self.root,self.data,self.series=root,data,series
        self.issuer=series.index.issuer
        self.base=data['baseline_path']
        self.blocks={b['index']:b for b in blocks}
        self.proofs={}

    def para(self,n):
        return f'{self.base}#docx/p/{n}'

    def cell(self,b,r,c):
        pos=b['source_coords'][r][c]
        return f'{self.base}#docx/t/{b["index"]}/{r}/{pos}' if pos is not None else None

    @cached_property
    def scope_refs(self):
        return [self.para(n) for n,b in self.blocks.items() for s in re.split('[。；]',compact(b.get('text','')))
                if SCOPE_CLAIM.search(s) and scopes(s)=={'consolidated'} and not NON_STATUTORY.search(s)]

    @cached_property
    def notes(self):
        return [(m['path'],word_content(checked_path(self.root,m['path'],m['sha256']))) for m in self.data['materials']
                if m.get('role') in ('notes','interimFinancial','audit','financial') and m['path']!=self.base and
                not m.get('editing_baseline') and m['path'].lower().endswith('.docx')]

    def principal(self,key,day,historical=False):
        series=self.series
        if historical:
            hits=[f for f in series.original.get(key,()) if f['topic']=='balance' and
                  series.index.bound(f,'consolidated',day,'point')]
        else:
            hits=[f for f in series.formal_current(key,'consolidated',day,'point','balance') if '#xlsx/' in f['source']]
        return hits[0] if len(hits)==1 else None

    def historical_statement_refs(self,f):
        ref=f['source']
        n,r,p=map(int,ref.rsplit('/',3)[1:])
        b=self.blocks[n]
        where=[c for c,v in enumerate(b['source_coords'][r]) if v==p]
        if len(where)!=1:
            return []
        heads=[(i,c) for i,row in enumerate(b['rows'][:r]) for c in where if c<len(row)
               and [(d,k) for d,k,_ in periods(row[c])]==[(f['period'],'point')]]
        unit=[self.para(i) for i,v in surrounding(self.blocks,n) if UNIT.findall(v)==[f['unit']] and not FOREIGN.search(v)]
        if len(heads)!=1 or not unit:
            return []
        h,c=heads[0]
        return [ref,self.cell(b,r,0),self.cell(b,h,c),*unit,*f['issuer_statement_evidence']]

    def history(self,claim):
        before,topic,component=(claim[k] for k in ('before','topic','component'))
        found=[]
        conflicts=[]
        for n,b in self.blocks.items():
            if 'rows' not in b:
                continue
            context=surrounding(self.blocks,n)
            if any(contradicted(s,self.issuer) or NON_STATUTORY.search(s) or FOREIGN.search(s) or
                   ('parent' in scopes(s)) for _,s in context):
                continue
            captions=[(i,s) for i,s in context if caption(s,self.issuer,topic) or caption(s,self.issuer,component)]
            if not captions:
                continue
            pos,title=captions[-1]
            units=[(i,u) for i,v in context if i>=pos for u in UNIT.findall(v)]
            if len(units)!=1:
                return None
            uidx,unit=units[0]
            rows=b['rows']
            refs=[self.para(pos),self.para(uidx)]
            if caption(title,self.issuer,topic):
                layout=headers(rows,dict(stamp=None))
                if not layout:
                    continue
                h,first,fields,ratios=layout
                cols=[c for c,p in fields.items() if p==(before,'point') and c not in ratios]
                if not cols:
                    continue
                hits=[r for r in range(first,len(rows)) if rows[r] and label_key(rows[r][0])==component]
                if len(cols)!=1 or len(hits)!=1:
                    return None
                r,c=hits[0],cols[0]
                value=amount(rows[r][c]) if c<len(rows[r]) else None
                if value is None:
                    return None
                found.append((value*UNIT_SCALE[unit],refs+[self.cell(b,h,c),self.cell(b,r,0),self.cell(b,r,c)]))
            elif [(d,k) for d,k,_ in periods(title)]==[(before,'point')]:
                cols=[c for c,v in enumerate(rows[0]) if compact(v) in ('期末余额','期末账面余额')]
                if len(cols)!=1:
                    return None
                c=cols[0]
                totals=[(r,k) for r,row in enumerate(rows[1:],1) for k,v in enumerate(row[:c]) if compact(v) in ('合计','总计')]
                if len(totals)!=1:
                    return None
                r,k=totals[0]
                value=amount(rows[r][c]) if c<len(rows[r]) else None
                if value is None:
                    return None
                if not agrees(value*UNIT_SCALE[unit]/UNIT_SCALE[claim['unit']],claim['value']):
                    conflicts.extend(refs+[self.cell(b,0,c),self.cell(b,r,k),self.cell(b,r,c)])
        if len(found)!=1 or not agrees(found[0][0]/UNIT_SCALE[claim['unit']],claim['value']):
            return None
        return found[0][0],found[0][1],sorted(set(conflicts))

    def book_headers(self,facts,end):
        from openpyxl import load_workbook
        from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
        prefixes={f['source'].rsplit('/',1)[0] for f in facts}
        if len(prefixes)!=1:
            return []
        prefix=prefixes.pop()
        rel,sheet=prefix.split('#xlsx/',1)
        material=next(m for m in self.data['materials'] if m['path']==rel)
        book=load_workbook(checked_path(self.root,rel,material['sha256']),read_only=True,data_only=True)
        try:
            work=book[unquote(sheet)]
            cells=[coordinate_to_tuple(f['source'].rsplit('/',1)[1]) for f in facts]
            rows=list(work.iter_rows(max_row=min(r for r,c in cells)-1,values_only=True))
            header=next((r for r,row in enumerate(rows) if any(compact(v) in HEADERS for v in row)
                         and any(compact(v) in ('期末','期末余额','期末数') or periods(v) for v in row)),None)
            if header is None:
                return []
            refs=set()
            units=set()
            dates=set()
            for r,row in enumerate(rows[:header],1):
                for c,v in enumerate(row,1):
                    s=compact(v)
                    if UNIT.search(s) or periods(s):
                        refs.add(f'{prefix}/{get_column_letter(c)}{r}')
                        units.update(UNIT.findall(s))
                        dates.update(d for d,_,_ in periods(s))
            if units!={f['unit'] for f in facts} or dates!={end}:
                return []
            for f,(r,c) in zip(facts,cells):
                refs.update([f['source'],*f['issuer_statement_evidence'],f'{prefix}/{get_column_letter(c)}{header+1}'])
            return sorted(refs)
        finally:
            book.close()

    def prove(self,loc):
        """Parse the original paragraph afresh, including its scope and the original source addresses."""
        if loc in self.proofs:
            return self.proofs[loc]
        block=self.blocks.get(int(loc.rsplit('/',1)[1]),{})
        claim=original_claim(block.get('text',''),self.issuer)
        if claim:
            proof=self.reconcile(loc,claim)
        else:
            from .direct_carrying_component import prove
            proof=prove(self,loc,block)
        self.proofs[loc]=proof
        return proof

    def reconcile(self,loc,claim):
        from .direct_component_note import note_balance
        from .direct_obligations import percentage,shown
        if not (claim['explicit_scope'] or self.scope_refs):
            return None
        before,topic=claim['before'],claim['topic']
        end=self.series.pairs.get(('consolidated',before))
        if not end or end==before:
            return None
        old=self.principal('资产总计',before,True)
        prev=self.principal(topic,before,True)
        history=self.history(claim)
        if not old or not prev or not history or numeric(old)<=0 or not agrees(history[0]*100/numeric(old),claim['rate']):
            return None
        old_refs=[self.historical_statement_refs(f) for f in (old,prev)]
        if not all(old_refs):
            return None
        start=f'{date.fromisoformat(end).year-1}-12-31'
        keys=[(topic,end),(topic,start),('资产总计',end),('流动资产合计',end),('非流动资产合计',end)]
        current=[self.principal(k,d) for k,d in keys]
        if not all(current):
            return None
        closing,opening,total,current_assets,noncurrent_assets=map(numeric,current)
        if (total<=0 or not agrees(current_assets+noncurrent_assets,format(total,'.2f')) or
                agrees(closing/UNIT_SCALE[prev['unit']],prev['value'])):
            return None
        bookrefs=self.book_headers(current,end)
        if not bookrefs:
            return None
        cells=set()
        note=note_balance(self.notes,self.issuer,topic,claim['component'],end,closing,opening,numeric(prev),cells)
        if not note:
            return None
        gross,note_refs=note
        value=shown(dict(value=gross,unit='元'),claim['unit'],claim['value'])
        rate=percentage(gross,total,claim['rate']+'%')
        label=topic+'中'+claim['component']+'账面余额'
        from .direct_note_period_limits import component_ratio_text
        note_refs=set(note_refs)
        text=component_ratio_text(self,end,note_refs,cells,label,value+claim['unit'],rate,total)
        limited=bool(text)
        if not limited:
            text=f'{dated(end,"point")}，发行人合并口径{label}为{value}{claim["unit"]}，占合并总资产的比例为{rate}。'
        gaps=[]
        if history[2]:
            text+=f'{dated(before,"point")}的历史{claim["component"]}明细合计与构成汇总表余额不一致，差额待核实。'
            gaps.append(dict(reason='historical_component_conflict',period=before,label=claim['component'],
                             evidence=sorted(set([*history[1],*history[2]]))))
        refs=sorted(set([self.base+'#'+loc,TARGET,*self.scope_refs,*history[1],*history[2],
                         *[s for group in old_refs for s in group],*bookrefs,*note_refs]))
        return dict(text=text,remaining=claim['rest'],topic=topic,component=claim['component'],period=end,
                    amount=value,unit=claim['unit'],share=rate,evidence=refs,gaps=gaps,note_calendar_limited=limited)

    def verifies(self,item,op,text):
        proof=self.prove(item['location'])
        return bool(proof and op['kind']=='insert_after' and op['new']==text==proof['text']==item.get('suggested_insert')
                    and item.get('component_share')==self.summary(proof) and item.get('documentary_gaps')==proof['gaps']
                    and set(item['evidence'])==set(op['evidence'])==set(proof['evidence']))

    @staticmethod
    def summary(proof):
        return {k:proof[k] for k in ('topic','component','period','amount','unit','share')}
