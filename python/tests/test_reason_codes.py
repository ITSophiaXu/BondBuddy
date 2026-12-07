import unittest
from copy import deepcopy
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from bondbuddy_file_authoring import direct_table_diagnostics as diag
from bondbuddy_file_authoring.finance_rules import Facts


def row(ident, value):
    return dict(account='BS.cash', label='货币资金',scope='合并',format='general',kind='point',period='2030-09-30',
                material=ident,source='xlsx',statement='balance_sheet',sheet='资产负债表',cell='C3',loc=ident+'/sheet/C3',
                value=str(value),value_yuan=str(value),unit='元',opening=False,restated=False,issuer='测试公司')


class DiagnosticReasonTests(unittest.TestCase):
    def test_duplicates_use_existing_candidates_and_decimal_precision_without_changing_uniqueness(self):
        rows=[row('m1','10.0'),row('m2','10.04')]; facts=Facts({'records':rows}); diagnostics=diag.DuplicateLedger(facts)
        key=('general','合并','BS.cash','point','2030-09-30');self.assertIsNone(facts.unique(*key))
        self.assertEqual(diagnostics.code(key),('F1_MULTI_SAME_VALUE','D1'))
        self.assertEqual(len(diagnostics.groups[0]['records']),2)
        rows[1]=row('m2','10.06'); other=diag.DuplicateLedger(Facts({'records':rows}));self.assertEqual(other.code(key),('F1_MULTI_CONFLICT','D1'))
        self.assertEqual(other.code((*key[:-1],'2030-12-31')),('F1_NO_RECORD',None))

    def test_table_reason_counts_are_from_first_blocked_group_and_exclude_atomic_rows_from_primary_reason(self):
        rows=[{'code':'F1_GROUP_ATOMIC'}]*5+[{'code':'F1_NO_RECORD'}]*2+[{'code':'F1_LABEL_AMBIGUOUS'}]
        second=[{'code':'F1_NOT_WRITABLE'}]*9
        reason,counts=diag.table_reasons([{'cells':rows},{'cells':second}]);self.assertEqual(reason,'F1_NO_RECORD')
        self.assertEqual(counts,{'F1_GROUP_ATOMIC':5,'F1_NO_RECORD':2,'F1_LABEL_AMBIGUOUS':1,'F1_NOT_WRITABLE':9})

    def test_existing_f1_decision_explained_for_each_condition(self):
        source, history = row("source", "20.00"), row("history", "10.00")
        history["period"] = "2029-12-31"
        def cell(loc, text, col):
            return {"loc": "docx/t/1/" + loc, "text": text, "gc": col, "span": 1}
        header = [cell("0/0", "项目", 0), cell("0/1", "2030年6月末", 1), cell("0/2", "2029年末", 2)]
        table = {"id":"t1", "kind":"balance_sheet", "header_rows":1, "caption":"发行人合并资产负债表",
                 "section_path":[], "scope":"合并", "unit":"元", "format":"general", "issuer_statement":True,
                 "protected":False, "comparative":False, "rows":[header, [cell("1/0","货币资金",0),
                    cell("1/1","12.00",1),cell("1/2","10.00",2)]],
                 "columns":[{"gc":c, "period":p, "sub":"amount", "kind":"point", "header":header[c]["loc"]}
                            for c,p in ((1,"2030-06-30"),(2,"2029-12-31"))]}
        term = SimpleNamespace(old_end=date(2030,6,30), new_end=date(2030,9,30), transition="replace_latest")
        app = {"same_issuer":True, "host_rules":True}
        def report(t=None, records=None, writable=lambda c,v:None, ctx=app, formats=("general",), decision="blocked"):
            return diag.explain(t or table, term, diag.DuplicateLedger(Facts({"records":records if records is not None else [source,history]})),
                                writable, ctx, formats, "H", decision, None)
        def check(expected, t=None, **options):
            report_row = report(t, **options)
            self.assertEqual(report_row["reason"], expected)
            first = report_row["groups"][0]["cells"][0]
            self.assertEqual((first["code"], first["fail"]), (expected,diag.CONDITIONS.get(expected,"type")))
        for field, code in (("scope","F1_SCOPE_UNDECLARED"),("unit","F1_UNIT_UNDECLARED"),("format","F1_FORMAT_MISMATCH")):
            check(code, dict(table, **{field:None}))
        check("F1_ENTITY_UNCONFIRMED", dict(table,issuer_statement=False))
        check("F1_ENTITY_NOT_ISSUER", dict(table,issuer_statement=False,section_path=["担保人财务报表"]))
        check("F1_TYPE_NOT_APPLICABLE:other", dict(table,kind="other", issuer_statement=False,
              rows=[header,[cell("1/0","无对应项目",0),cell("1/1","12.00",1)]]))
        unknown = deepcopy(table)
        unknown["rows"][1][0]["text"]="无对应项目"
        check("F1_LABEL_UNMATCHED",unknown)
        with patch.object(diag,"account_matches",return_value={("a","balance_sheet"),("b","income_statement")}):
            check("F1_LABEL_AMBIGUOUS",unknown)
        wrong = deepcopy(table)
        wrong["columns"][0]["kind"]="flow"
        check("F1_PERIOD_SEMANTICS",wrong)
        check("F1_NO_RECORD",records=[history])
        check("F1_MULTI_SAME_VALUE",records=[source,row("second","20.00"),history])
        check("F1_MULTI_CONFLICT",records=[source,row("second","30.00"),history])
        check("F1_NO_HISTORY",records=[source])
        check("F1_HISTORY_MISMATCH",records=[source,dict(history,value="15.00",value_yuan="15.00")])
        zeros = deepcopy(table)
        zeros["rows"][1][2]["text"]="0.00"
        check("F1_SIGN_MIXED",zeros,records=[source,dict(history,value="0.00",value_yuan="0.00")])
        check("F1_NOT_WRITABLE",writable=lambda c,v:"PROTECTED_CONTENT" if c["loc"].endswith("/1/1") else None)
        check("F1_PRIOR_YEAR_COLUMN",dict(table,comparative=True))
        atomic = deepcopy(table)
        atomic["rows"].append([cell("2/0","未注册",0),cell("2/1","9.00",1),cell("2/2","9.00",2)])
        group = report(atomic)["groups"][0]["cells"]
        self.assertEqual((group[0]["code"],group[0]["fail"],group[0]["first_blocker"]),("F1_GROUP_ATOMIC","c8","F1_LABEL_UNMATCHED"))
        self.assertIn("F1_NO_RECORD",diag.LEGACY_REASONS["F1_SOURCE_NOT_UNIQUE"])
        self.assertIn("F1_TYPE_NOT_APPLICABLE:*",diag.LEGACY_REASONS["F1_NOT_ISSUER_STATEMENT"])
