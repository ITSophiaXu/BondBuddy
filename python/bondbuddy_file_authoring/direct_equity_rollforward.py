"""Verify an equity total against the current-period roll-forward in the same pinned workbook."""
import re
from decimal import Decimal
from urllib.parse import quote, unquote

from .direct_source_facts import UNIT, UNIT_SCALE, amount, compact, periods, scopes

OPEN = re.compile(r'^(?:本年|本期)(?:年初|期初|初)余额$')
CHANGE = re.compile(r'^(?:本年|本期)(?:增减)?变动金额')
CLOSE = re.compile(r'^(?:本年|本期)(?:年末|期末|末)余额$')

def identifies_issuer(lines, issuer):
    # A subsidiary name can contain the complete parent name. Match a declared
    # entity field or the stand-alone title instead of accepting a substring.
    field=r'(?:编制单位|编报单位|单位名称|报表主体|公司名称)[:：]?'
    suffix=r'(?=$|[,，;；(（]|(?:金额单位|单位|币种)[:：])'
    return any(s==issuer or re.search(field+re.escape(issuer)+suffix,s) for s in lines)


def precision(cell, scale):
    """Use only the displayed currency precision when the format declares one."""
    fmt = (cell.number_format or '').split(';')[0]
    fmt = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', '', fmt)
    parsed = re.search(r'[0#][0#,]*(?:\.([0#]+))?', fmt)
    return scale * Decimal(1).scaleb(-len(parsed[1] or '')) / 2 if parsed else Decimal(0)


def schedules(book, issuer, rel):
    evidence = []
    for sheet in book:
        if sheet.sheet_state != 'visible':
            continue
        top = list(sheet.iter_rows(max_row=min(sheet.max_row, 12)))
        titles = [compact(sheet.title), *[compact(c.value) for row in top for c in row if c.value]]
        named = [t for t in titles if '权益变动表' in t]
        if not named or not identifies_issuer(titles,issuer):
            continue
        scope_set = {s for t in named for s in scopes(t)}
        units = {unit for t in titles for unit in UNIT.findall(t)}
        if len(scope_set) != 1 or len(units) != 1:
            continue
        scope, unit = scope_set.pop(), units.pop()
        scale = Decimal(UNIT_SCALE[unit])
        rows = list(sheet.rows)
        markers, dates, totals, row_ids = [], [], [], {}
        for r, row in enumerate(rows):
            label = re.sub(r'^(?:[一二三四五六七八九十]+[、.]|\d+[、.])', '', compact(row[0].value))
            for name, pattern in [('open', OPEN), ('change', CHANGE), ('close', CLOSE)]:
                if pattern.match(label):
                    row_ids.setdefault(name, []).append(r)
            if r >= 8:
                continue
            group_headers=any(compact(cell.value)=='项目' for cell in row)
            for c, cell in enumerate(row):
                s = compact(cell.value)
                if s in ('本期金额','本年金额','上期金额','上年金额'):
                    markers.append((c,s))
                elif group_headers and re.match(r'^(?:19|20)\d{2}年',s):
                    # A malformed date in a comparative group remains a boundary;
                    # never inherit the date of the current block to its left.
                    parsed=periods(s)
                    markers.append((c,parsed[0][0] if len(parsed)==1 else 'unknown'))
                if s in ('所有者权益合计','股东权益合计','所有者权益总计'):
                    totals.append(c)
                for end, _, _ in periods(s):
                    dates.append((r,c,end))
        if not all(len(row_ids.get(k, [])) == 1 for k in ('open','change','close')):
            continue
        rr = [row_ids[k][0] for k in ('open','change','close')]
        for col in set(totals):
            group = max((entry for entry in markers if entry[0] <= col), default=None)
            if group is None or group[1] in ('上期金额','上年金额','unknown'):
                continue
            # The report date above the header can appear in both comparative blocks.
            # Only the selected current monetary column supplies operands.
            local = [end for r,c,end in dates if group[0] <= c <= col]
            use = ({group[1]} if group[1] not in ('本期金额','本年金额')
                   else set(local or [end for _,_,end in dates]))
            if len(use) != 1:
                continue
            cells = [rows[r][col] for r in rr]
            amounts = [amount(cell.value) for cell in cells]
            if any(x is None for x in amounts):
                continue
            vals = [v * scale for v in amounts]
            tol = [precision(cell,scale) for cell in cells]
            if abs(vals[0] + vals[1] - vals[2]) > sum(tol):
                continue
            refs = [f'{rel}#xlsx/{quote(sheet.title,safe="")}/{c.coordinate}' for c in cells]
            evidence.append(dict(scope=scope,period=use.pop(),unit=unit,value_yuan=vals[2],tolerance=tol[2],
                                 operands=refs,source=refs[2]))
    return evidence


def confirmed(rolls, scope, end, assets, liabilities):
    candidates = [r for r in rolls if r['scope'] == scope and r['period'] == end]
    if len(candidates) != 1 or not assets or not liabilities:
        return None
    r = candidates[0]
    if abs(r['value_yuan'] - (assets[0] - liabilities[0])) > r['tolerance'] + assets[1] + liabilities[1]:
        return None
    return r


def add_workbook_proof(book, issuer, rel, facts, issues):
    rolls = schedules(book,issuer,rel)
    for row in rolls:
        def find(key):
            return [f for f in facts if f['key']==key and f['source'].startswith(rel+'#xlsx/') and f['topic']=='balance'
                    and f['scope']==row['scope'] and f['period']==row['period'] and f['issuer']==issuer and f['unique_column']]
        assets, liabilities = find('资产总计'), find('负债合计')
        if len(assets)!=1 or len(liabilities)!=1:
            continue
        def norm(f):
            sheet_name,coord=f['source'].split('#xlsx/',1)[1].split('/',1)
            scale=Decimal(UNIT_SCALE[f['unit']])
            return Decimal(f['value'])*scale, precision(book[unquote(sheet_name)][coord],scale)
        proof = confirmed(rolls,row['scope'],row['period'],norm(assets[0]),norm(liabilities[0]))
        if not proof:
            issues.append(dict(source=row['source'],reason='equity_rollforward_net_assets_conflict'))
            continue
        refs=[*row['operands'],assets[0]['source'],liabilities[0]['source']]
        total=row['value_yuan']
        derived={'所有者权益合计':total,'负债和所有者权益总计':norm(assets[0])[0]}
        minority=find('少数股东权益')
        if len(minority)==1:
            derived['归属于母公司所有者权益合计']=total-norm(minority[0])[0]
        for key, value in derived.items():
            prior=find(key)
            if prior:
                if any(abs(norm(f)[0]-value)>row['tolerance']+norm(f)[1] for f in prior):
                    issues.append(dict(source=row['source'],reason='equity_rollforward_reported_value_conflict'))
                    for f in prior:
                        f['unique_column']=False
                continue
            evidence=refs+[minority[0]['source']] if key=='归属于母公司所有者权益合计' else refs
            facts.append(dict(source=row['source']+'#'+key,label=key,key=key,period=row['period'],period_kind='point',
                              scope=row['scope'],issuer=issuer,unit='元',value=str(value),topic='balance',subtopic='',
                              unique_column=True,derivation='equity_rollforward_and_net_assets',operands=evidence))
