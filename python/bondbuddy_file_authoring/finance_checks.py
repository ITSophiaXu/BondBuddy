"""Reconcile mapped clean text with original statement rows and same-scope current facts."""
from collections import defaultdict
from decimal import Decimal
import re
from . import numfmt
from .direct_financial import AMOUNT_WITH_UNIT
from .finance_labels import account, normalize_label, rulepack
from .finance_rules import Facts
from .period_terms import RELATIVE_TERMS, strip_years


def displayed(cell):
    pair=numfmt.parse(cell)
    if not pair: return None
    return (Decimal(0),0) if pair[0]=="DASH" else (pair[0],pair[1].places)


def sum_proofs(table,current,old,new):
    issues=[]
    cols=[c for c in table["columns"] if c["sub"]=="amount"]
    old_columns=[c for c in cols if c["period"]!=old]
    target=[c for c in cols if c["period"]==old and _end(current.get(c["header"],""))==new]
    if len({c["period"] for c in old_columns})<2 or not target: return issues
    group=[]
    for row in table["rows"][table["header_rows"]:]:
        if not row: continue
        mapped={c["gc"]:c for c in row if c["span"]==1}
        if normalize_label(row[0]["text"]) not in {"合计","小计","总计"}:
            group.append(mapped)
            continue
        observations=group+[mapped]
        def relation(col,live=False):
            cells=[r.get(col["gc"]) for r in observations]
            if not all(cells): return None
            values=[displayed(current.get(c["loc"],"") if live else c["text"]) for c in cells]
            if not all(values): return None
            delta=abs(sum(v for v,p in values[:-1])-values[-1][0])
            return delta<=sum(Decimal(5).scaleb(-p-1) for v,p in values)
        if len(group)>=2 and all(relation(c) is True for c in old_columns):
            for col in target:
                if relation(col,True) is False:
                    issues.append({"code":"TOTAL_ROW_MISMATCH","loc":mapped[col["gc"]]["loc"],"priority":"H",
                                   "group_locs":[col["header"]]+[r[col["gc"]]["loc"] for r in observations]})
        group=[]
    return issues


def check_values(work, content, current):
    profile = work.inventory
    old, new = profile.get("old_end"), profile.get("new_end")
    if not old or not new:
        return []
    ledger=work.facts()
    facts, old_values, issues = Facts(ledger), defaultdict(set), []
    table_facts=defaultdict(list)
    net_gross=defaultdict(list)
    for r in ledger.get("note_records",[]):
        if r["issuer_verified"] and r["period"]==new and r["scope"] and r["unit"]:
            net_gross[r["scope"],normalize_label(r["account"])].append(r)
    from .direct_worklist import load
    shadows=load(work.root,"scratch/shadow-rules.json",{})
    for t in content["tables"]:
        unit, scope, form = t["unit"], t["scope"], t.get("format")
        issues.extend(sum_proofs(t,current,old,new))
        for result in shadows.get(t["id"],[]):
            target,header=result.get("target"),result.get("header")
            if not target or result.get("value") is None or _end(current.get(header,""))!=new: continue
            value=displayed(current.get(target,""))
            if value and not numfmt.close(value[0],Decimal(result["value"]),value[1]):
                issues.append({"code":"DERIVED_VALUE_MISMATCH","loc":target,"priority":"H","rule":result["rule"],"shadow":True})
        if not (unit and scope and form):
            continue
        columns = [c for c in t["columns"] if c["period"] == old and c["sub"] == "amount"]
        rows = t["rows"][t["header_rows"]:]
        for col in columns:
            is_new = _end(current.get(col["header"], "")) == new
            totals = {}
            group_locs=[col["header"]]+[c["loc"] for row in rows for c in row if c["gc"]==col["gc"]]
            for row in rows:
                if not row:
                    continue
                label = normalize_label(row[0]["text"])
                match = account(label,form)
                cell = next((c for c in row if c["gc"] == col["gc"] and c["span"]==1),None)
                if not match or not cell:
                    continue
                prior = numfmt.numeric(cell["text"],amount_column=True)
                actual = numfmt.numeric(current.get(cell["loc"],""),amount_column=True)
                if prior is None or actual is None:
                    continue
                kind = "point" if match[1]=="balance_sheet" else "flow"
                if col["kind"] != kind:
                    continue
                old_values[label,scope,match[0],form,kind].add(numfmt.convert(prior,unit,"元"))
                if not is_new:
                    continue
                fmt = numfmt.parse(current[cell["loc"]])
                places = 0 if fmt[0]=="DASH" else fmt[1].places
                totals[match[0]] = (actual,places)
                if t.get("issuer_statement"):
                    table_facts[scope,match[0],form,kind].append((cell["loc"],numfmt.convert(actual,unit,"元")))
                r = facts.unique(form,scope,match[0],kind,new)
                if r:
                    expected = numfmt.convert(Decimal(r["value_yuan"]),"元",unit)
                    if not numfmt.close(actual,expected,places):
                        issues.append({"code":"TABLE_PERIOD_VALUE_STALE" if prior==actual else "TABLE_SOURCE_MISMATCH",
                                       "loc":cell["loc"],"source":r["loc"],"header":col["header"],"group_locs":group_locs,"priority":"H"})
                        gross=[v for v in net_gross[scope,label] if "账面余额" in v["column"]]
                        net=[v for v in net_gross[scope,label] if any(s in v["column"] for s in ("账面价值","账面净额"))]
                        if len(gross)==1 and len(net)==1 and numfmt.close(actual,numfmt.convert(Decimal(gross[0]["value"]),gross[0]["unit"],unit),places):
                            issues.append({"code":"GROSS_NET_BASIS_MISMATCH","loc":cell["loc"],"source":gross[0]["loc"],"priority":"M"})
            if all(k in totals for k in ("BS.assets_total","BS.liab_total","BS.equity_total")):
                a,l,e = (totals[k] for k in ("BS.assets_total","BS.liab_total","BS.equity_total"))
                tol = sum(Decimal(5).scaleb(-p-1) for _,p in (a,l,e))
                if abs(a[0]-l[0]-e[0]) > tol:
                    issues.append({"code":"BALANCE_SHEET_TOTAL_MISMATCH","loc":col["header"],"group_locs":group_locs,"priority":"H"})
    for p in content["paragraphs"]:
        s = strip_years(current.get(p["loc"], ""))
        for clause in re.split("[。；]",s):
            tokens = list(AMOUNT_WITH_UNIT.finditer(clause))
            relative = RELATIVE_TERMS.search(clause)
            dated = _end(clause) == new
            if len(tokens)!=1 or not (relative or dated):
                continue
            keys = [k for k in old_values if k[0] in clause]
            explicit_scope = "母公司" if "母公司" in clause else "合并" if "合并" in clause else None
            if explicit_scope:
                keys = [k for k in keys if k[1]==explicit_scope]
            if len(keys) != 1:
                continue
            label,scope,acct,form,kind = key = keys[0]
            r = facts.unique(form,scope,acct,kind,new)
            value,fmt = numfmt.parse(tokens[0][1])
            if not r or len(old_values[key])!=1:
                continue
            cv = lambda v: numfmt.convert(v,"元",tokens[0][2])
            peers=table_facts[scope,acct,form,kind]
            for other,table_value in peers:
                if not numfmt.close(value,cv(table_value),fmt.places):
                    issues.append({"code":"DOCUMENT_FACT_INCONSISTENT","loc":p["loc"],"other":other,"source":r["loc"],"priority":"H","shadow":True})
            if not numfmt.close(value,cv(Decimal(r["value_yuan"])),fmt.places) and numfmt.close(value,cv(next(iter(old_values[key]))),fmt.places):
                issues.append({"code":"LATEST_PERIOD_STALE" if relative else "PERIOD_VALUE_STALE","loc":p["loc"],"source":r["loc"],"priority":"H"})
    return issues


def _end(value):
    from .finance_ledger import explicit_end
    end = explicit_end(value)
    return end.isoformat() if end else None


def account_names():
    return {name for form in rulepack("accounts").values() for statement in form.values()
            for _,names in statement for name in names.split("|")} | {
                name for spec in rulepack("indicators").values() if isinstance(spec,dict) for name in spec["names"]}
