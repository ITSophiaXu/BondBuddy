import json
import hashlib
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from docx import Document
from bondbuddy_file_authoring import direct_obligations as ob
from test_direct_debt_assertions import job


class FinancingPortfolios(unittest.TestCase):
    def test_instrument_shares_of_disclosed_subtotal_reach_word_and_verified_pending(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            outputs, paths, _ = job(root, perimeter=False)
            rows = json.loads((root / paths['ledger']).read_bytes())['obligations']
            reports = [r for r in rows if r.get('reason') == 'financing_instrument_portfolio']
            self.assertEqual(len(reports), 1)
            report = reports[0]
            body = [p.text for p in Document(outputs[-1]).paragraphs]
            self.assertIn(report['gap_summary'], body)
            self.assertIn('银行借款70.00万元（48.95%）', report['gap_summary'])
            self.assertIn('143.00万元', report['gap_summary'])
            self.assertIn('全口径', report['gap_summary'])
            verified = ob.verify(root, outputs[-1])
            self.assertTrue(verified['ok'], verified['issues'])
            self.assertIn(report['gap_summary'], [p.get('disclosure') for p in verified['pending']])

            # A user can resume from a draft in which this calculation was already added.
            from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits
            doc = Document(outputs[0])
            doc.tables[1]._tbl.addprevious(doc.add_paragraph(report['gap_summary'])._p)
            doc.save(outputs[0])
            data=json.loads((root/'input.json').read_bytes())
            data['baseline_sha256']=hashlib.sha256(outputs[0].read_bytes()).hexdigest()
            next(m for m in data['materials'] if m['path']==data['baseline_path'])['sha256']=data['baseline_sha256']
            (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
            paths=ob.prepare(root)
            revised=json.loads((root/paths['ledger']).read_bytes())['obligations']
            existing=[r for r in revised if r.get('reason')=='financing_instrument_portfolio']
            self.assertEqual([r['status'] for r in existing],['unchanged'])
            ops=json.loads((root/paths['plan']).read_bytes())['operations']
            apply_protected_edits(*outputs,'QA',ops)
            self.assertEqual(verify_protected_edits(*outputs,'QA',ops)['status'],'passed')
            self.assertEqual(sum(p.text==report['gap_summary'] for p in Document(outputs[-1]).paragraphs),1)
            checked=ob.verify(root,outputs[-1])
            self.assertTrue(checked['ok'],checked['issues'])
            self.assertEqual(sum(r.get('disclosure')==report['gap_summary'] for r in checked['pending']),1)

    def test_inactive_or_illustrative_clauses_do_not_authorize_security_structure(self):
        from bondbuddy_file_authoring.direct_financing_portfolio import active_rules
        mandate='债务类型、期限、信用/担保结构逐项与台账和报表勾稽。'
        positive=dict(text=mandate,source='rule#5')
        negatives=[dict(text=f'{tag}：{mandate}',source='rule#7')
                   for tag in ('本条已停用','示例','不适用','反例','无需','仅供参考')]
        self.assertEqual(active_rules(negatives),[])
        self.assertEqual(active_rules(negatives+[positive]),[positive])

    def test_calendar_bands_require_current_source_date_ranges_and_closed_boundaries(self):
        from bondbuddy_file_authoring.direct_financing_portfolio import maturity_band
        point = date(2032, 2, 29)
        cases = {
            '2030.1.1-2033.2.28': 0, '2030.1.1-2033.3.1': 1,
            '2030.1.1-2035.2.28': 1, '2030.1.1-2037.2.28': 2,
            '2030.1.1-2037.3.1': 3,
            '2030.1.1-2035.1.1/2030.6.1-2035.1.1': 1,
            '2030.1.1-2035.1.1/2030.6.1-2041.1.1': None,
            '2030.1.1-2032.2.28': None, '2032.2.30-2035.2.1': None,
            '2033.1.1-2035.2.1': None, '预计2034.1.1': None,
            '2030.1.1-2033.2.28（有展期）': None, '': None,
        }
        for term, expected in cases.items():
            with self.subTest(term=term):
                self.assertEqual(maturity_band(term, point), expected)
        self.assertEqual(maturity_band('',point,'2033年2月28日'),0)
        self.assertIsNone(maturity_band('2030.1.1-2035.2.28',point,'2035.8.10'))
        self.assertIsNone(maturity_band('',point,'2033.2.30'))
        self.assertIsNone(maturity_band('',point,'预计2035.8.10'))

    def test_missing_terms_and_disputed_security_preserve_only_observed_balances(self):
        from bondbuddy_file_authoring.direct_financing_portfolio import contract_groups
        def rec(who, amount, cat, term, **options):
            return dict(borrower=who, lender='江河银行', gross=Decimal(amount)*10_000, category=cat, term=term, **options)
        entries = [rec('甲公司',30,'保证借款',''),rec('乙公司',70,'保证、抵押借款','2031.2.1-2036.2.1'),
                   rec('丙公司',20,'信用借款','2030.2.1-2036.2.1',security_disputes=[('担保方式','note#docx/p/12')])]
        secured, maturity = contract_groups(entries,'2034-09-30')
        self.assertIn('100.00万元',secured)
        self.assertIn('保证借款30.00万元（30.00%）',secured)
        self.assertIn('保证、抵押借款70.00万元（70.00%）',secured)
        self.assertNotIn('信用借款20.00万元（',secured)
        self.assertIn('丙公司',secured)
        self.assertIn('90.00万元',maturity)
        self.assertIn('1年以上至3年（含）90.00万元（100.00%）',maturity)
        self.assertIn('甲公司',maturity)
        self.assertIn('30.00万元',maturity)
        self.assertEqual(contract_groups(entries+[rec('丁公司',-10,'保证借款','')],'2034-09-30'),('',''))
