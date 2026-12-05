"""Reconcile balance-sheet equity totals against two independent sets of printed operands."""
import re
from decimal import Decimal

from .direct_source_facts import amount, compact, headers, label_key


PARENT='归属于母公司所有者权益合计'
EQUITY='所有者权益合计'
TOTAL='负债和所有者权益总计'
ALIASES={
    '资产合计':'资产总计','负债总计':'负债合计',
    '归属于母公司股东权益合计':PARENT,'归属于母公司所有者权益':PARENT,
    '归属于母公司所有者权益(或股东权益)合计':PARENT,
    '股东权益合计':EQUITY,'所有者权益(或股东权益)合计':EQUITY,
    '负债和所有者权益合计':TOTAL,'负债和所有者权益(或股东权益)总计':TOTAL,
    '负债及所有者权益总计':TOTAL,'负债和股东权益总计':TOTAL,
}
COMPONENTS=re.compile(r'实收资本(?:\(或股本\))?|股本|其他权益工具|资本公积|库存股|其他综合收益|专项储备|'
                      r'盈余公积|一般风险准备|未分配利润|外币报表折算差额|其他储备')
SUBCOMPONENTS={'优先股','永续债'}


def key(label):
    value=label_key(label)
    return ALIASES.get(value,value)


def reconcile(rows,meta,address,facts,issues):
    if meta['topic']!='balance' or not all(meta[k] for k in ('scope','issuer','unit')):
        return
    header=headers(rows,meta)
    if not header:
        return
    _,first,cols,ratios=header
    labels=[key(row[0]) if row else '' for row in rows]
    matches=lambda k:[i for i in range(first,len(rows)) if labels[i]==k]
    def once(k):
        indexes=matches(k)
        return indexes[0] if len(indexes)==1 else None
    assets,liabilities,equity,owners,minority=map(once,('资产总计','负债合计',EQUITY,PARENT,'少数股东权益'))
    first_equity=next((i for i in range(first,len(rows)) if re.fullmatch('实收资本(?:\\(或股本\\))?|股本',labels[i])),None)
    if None in (assets,liabilities,equity,first_equity):
        return
    cutoff=owners if owners is not None else equity
    if not first_equity<cutoff or (meta['scope']=='consolidated' and (minority is None or owners is None)):
        return
    total=once(TOTAL)
    for c,(period,kind) in cols.items():
        if kind!='point' or c in ratios:
            continue
        read=lambda i:rows[i][c] if i is not None and c<len(rows[i]) else None
        asset,liability=amount(read(assets)),amount(read(liabilities))
        if asset is None or liability is None:
            continue
        proved=[]
        component_sum=Decimal(0)
        for r in range(first_equity,cutoff):
            raw,account=read(r),labels[r]
            if account in SUBCOMPONENTS or compact(rows[r][0]).startswith('其中'):
                continue
            if not compact(raw) or compact(raw) in ('-','—','–'):
                if account and COMPONENTS.fullmatch(account):
                    proved.append(address(r,c))
                continue
            val=amount(raw)
            if val is None or not COMPONENTS.fullmatch(account):
                break
            component_sum+=-val if account=='库存股' else val
            proved.append(address(r,c))
        else:
            minority_val=amount(read(minority))
            if minority is not None and minority_val is None and compact(read(minority)) not in ('','-','—','–'):
                continue
            minority_val=minority_val or 0
            if len(proved)<2:
                continue
            independently_summed=component_sum+minority_val
            if independently_summed!=asset-liability:
                issues.append({'reason':'equity_component_reconciliation_failed','source':address(equity,c)})
                # Contradictory numerical totals must not become certifiable source facts.
                for f in facts:
                    if f['source'] in {address(r,c) for r in (owners,equity,total) if r is not None}:
                        f['unique_column']=False
                continue
            proof=[address(assets,c),address(liabilities,c),*proved]
            if minority is not None:
                proof.append(address(minority,c))
            for idx,value in ((owners,component_sum),(equity,independently_summed),(total,asset)):
                if idx is None or amount(read(idx))==value:
                    continue
                source=address(idx,c)
                existing=[f for f in facts if f['source']==source]
                for f in existing:
                    facts.remove(f)
                facts.append(dict(source=source,label=compact(rows[idx][0]),key=label_key(rows[idx][0]),
                                  period=period,period_kind=kind,scope=meta['scope'],issuer=meta['issuer'],
                                  unit=meta['unit'],value=str(value),topic='balance',subtopic='',unique_column=True,
                                  derivation='equity_components_and_net_assets',operands=proof))
