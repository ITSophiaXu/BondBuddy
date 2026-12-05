"""Reproduce the original liquidity deduction using independent physical statements and note schedules."""
import hashlib
import json
import unittest

from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
import test_direct_component_share as fixtures
from test_direct_component_share import grid,ISSUER


class RestrictedAssets(unittest.TestCase):
    setUp=fixtures.ComponentShare.setUp

    def job(self,*,month=9,detail='20000',summary='30000',cash='300000',opening='250000',
            inventory='150000',historical='32.00',basis='存货',scope='合并',issuer=ISSUER,
            detail_label='冻结的银行存款',summary_title='所有权和使用权受到限制的资产',unit='元',
            stray=None,review=False,foreign_head=False,duplicate=False,definition=None):
        baseline=Document()
        baseline.add_paragraph(ISSUER)
        if foreign_head:
            baseline.add_paragraph('二、山西树木有限公司')
        old=('运用流动资产管理偿债。2036年6月末，公司合并财务报表口径下流动资产余额为50.00万元，'
             '其中受限货币资金为3.00万元，存货为15.00万元，扣除受限货币资金和'+basis+
             '后的流动资产余额为'+historical+'万元。')
        if review:
            old+='2036年6月末，合并质押存货为9万元，占流动资产的比例为40%。'
        anchor=baseline.add_paragraph(old)
        self.loc='docx/p/'+str(list(baseline.element.body).index(anchor._p))
        baseline.add_paragraph('表1-1 发行人最近两年及一期末合并资产负债表')
        baseline.add_paragraph('单位：万元')
        grid(baseline,[['项目','2036年6月末'],['货币资金','25.00'],['存货','15.00'],['流动资产合计','50.00']])
        baseline.add_paragraph('截至2036年6月末，发行人及下属子公司受限资产账面价值具体情况如下：')
        baseline.add_paragraph('表1-2 截至2036年6月末发行人受限资产情况')
        baseline.add_paragraph('单位：万元')
        self.original=grid(baseline,[['项目','期末账面价值','受限原因'],['货币资金','3.00','保证金、业务冻结等'],
                                     ['存货','9.00','借款抵押'],['合计','12.00','']])
        note=Document()
        note.add_paragraph(f'{issuer}2036年1-{month}月财务报表附注')
        note.add_paragraph('五、'+scope+'财务报表主要项目注释')
        note.add_paragraph('金额单位为人民币'+unit+'。')
        if definition:
            note.add_paragraph(definition)
        note.add_paragraph('（一）货币资金')
        self.cash=grid(note,[['项目','期末余额','年初余额'],['银行存款',cash,opening],['合计',cash,opening]])
        note.add_paragraph('其中因抵押、质押或冻结等使用受到限制的货币资金明细如下：')
        if stray:
            note.add_paragraph(stray)
        rows=[['项目','期末余额','上年年末余额'],['保证金','10000','10000'],[detail_label,detail,'10000']]
        if definition:
            rows.append(['合计',str(10000+int(detail)),'20000'])
        self.detail=grid(note,rows)
        if duplicate:
            grid(note,[['项目','期末余额','上年年末余额'],['另列保证金','7000','1000']])
        note.add_paragraph('（九）'+summary_title)
        self.summary=grid(note,[['项目','期末账面价值','受限原因'],['货币资金',summary,'保证金、业务冻结等'],
                                ['存货','20000','借款抵押'],['合计',str(int(summary or '0')+20000),'']])
        book=Workbook()
        sheet=book.active
        sheet.title='合并资产负债表'
        for row in [['合并资产负债表'],['编制单位：'+ISSUER,f'2036年{month}月末','单位：元'],['项目','期末余额','年初余额'],
                    ['货币资金','300000','250000'],['存货',inventory,'180000'],['流动资产合计','600000','550000']]:
            sheet.append(row)
        files=[]
        for file,role,object_ in [('base.docx','historical',baseline),('notes.docx','notes',note),('book.xlsx','interimFinancial',book)]:
            path=self.root/file
            object_.save(path)
            files.append(dict(path=file,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before=[dict(end='2036-06-30',scope='consolidated')]
        files[0]['source_information']=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before)
        data=dict(input_hash='3'*64,baseline_path='base.docx',baseline_sha256=files[0]['sha256'],materials=files,
                  source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[
                      dict(end=f'2036-{month:02d}-30',scope='consolidated')])))
        if definition:
            rule=self.root/'conflict.md'
            rule.write_text('保留相互冲突的值、版本、时点和来源。',encoding='utf-8')
            data['knowledge']=[dict(local_path=rule.name,sha256=hashlib.sha256(rule.read_bytes()).hexdigest())]
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=prepare(self.root)
        self.ledger_path=self.root/paths['ledger']
        self.plan_path=self.root/paths['plan']
        self.items=json.loads((self.root/paths['ledger']).read_bytes())['obligations']
        self.plan=json.loads((self.root/paths['plan']).read_bytes())['operations']
        return [i for i in self.items if i.get('restricted_assets')]

    def test_both_definitions_and_full_inventory_tie_out_and_reread(self):
        item,=self.job()
        self.assertIn('扣除受限货币资金和存货后的流动资产余额为42.00万元',item['expected'])
        self.assertIn('受限货币资金为3.00万元',item['expected'])
        self.assertIn('存货为15.00万元',item['expected'])
        for table,row in [(self.detail,1),(self.detail,2),(self.summary,1)]:
            self.assertIn(f'notes.docx#docx/t/{table}/{row}/1',item['evidence'])
        self.assertIn(f'base.docx#docx/t/{self.original}/1/1',item['evidence'])
        self.assertFalse(any(i.get('business_questions') for i in self.items if i['location']==self.loc))
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.plan)
        self.assertTrue(verify(self.root,'clean.docx')['ok'])
        doc=Document(self.root/'clean.docx')
        p=next(p for p in doc.paragraphs if p.text==item['expected'])
        p.text=p.text.replace('42.00','41.00')
        doc.save(self.root/'changed.docx')
        self.assertFalse(verify(self.root,'changed.docx')['ok'])
        ledger=json.loads(self.ledger_path.read_bytes())
        physical=f'notes.docx#docx/t/{self.detail}/2/1'
        for row in [*ledger['obligations'],*self.plan]:
            if row.get('id',row.get('obligation_id'))==item['id']:
                row['evidence'].remove(physical)
        self.ledger_path.write_text(json.dumps(ledger),encoding='utf-8')
        self.plan_path.write_text(json.dumps(dict(operations=self.plan)),encoding='utf-8')
        self.assertFalse(verify(self.root,'clean.docx')['ok'])

    def test_physical_formula_is_disclosed_once_at_the_historical_anchor(self):
        self.job()
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',self.plan)
        paragraphs=[p.text for p in Document(self.root/'clean.docx').paragraphs]
        self.assertEqual(sum('扣除受限货币资金和存货后的流动资产余额为42.00万元' in p for p in paragraphs),1)
        self.assertTrue(verify(self.root,'clean.docx')['ok'])

    def test_conflicting_cutoff_introduces_the_assumption_before_updating_the_original_financial_sentence(self):
        self.job(detail='16000',summary='26000',definition='本节“期末”指2036年6月31日。')
        at=[o for o in self.plan if o['location']==self.loc]
        op,=[o for o in at if o['kind']=='replace']
        note,=[o for o in at if o.get('position')=='before']
        self.assertIn('同日同口径',note['new'])
        self.assertIn('6月31日',note['new'])
        self.assertIn('待核',note['new'])
        self.assertIn(op['old'].split('。',1)[1],note['new'])
        self.assertTrue(op['new'].startswith(op['old'].split('。',1)[0]+'。'))
        self.assertIn('2036年9月末，公司',op['new'])
        self.assertIn('42.40万元',op['new'])
        self.assertEqual(op['new'].count('2.60万元'),1)
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','QA',self.plan)
        doc=Document(self.root/'clean.docx')
        rendered=[p.text for p in doc.paragraphs]
        self.assertEqual(rendered[rendered.index(op['new'])-1],note['new'])
        checked=verify(self.root,'clean.docx')
        self.assertTrue(checked['ok'],checked['issues'])
        rows=[p['disclosure'] for p in checked['pending'] if '42.40万元' in p.get('disclosure','')]
        self.assertEqual(len(rows),1)
        self.assertTrue(all(word in rows[0] for word in ('60.00万元','15.00万元','2.60万元','同日同口径','6月31日','待核')))
        p=doc.paragraphs[rendered.index(note['new'])]
        p._p.getparent().remove(p._p)
        doc.save(self.root/'unqualified.docx')
        self.assertFalse(verify(self.root,'unqualified.docx')['ok'])

    def test_ambiguous_or_different_sources_cannot_prove_deduction(self):
        for changes in (dict(detail='10000'),dict(summary=''),dict(cash='280000'),dict(opening='250001'),
                        dict(historical='39.00'),dict(basis='受限存货'),dict(inventory=''),dict(scope='母公司'),
                        dict(issuer='另一家公司有限公司'),dict(unit='美元'),dict(foreign_head=True),dict(duplicate=True),
                        dict(detail_label='不受限的银行存款'),dict(summary_title='用于抵押的部分资产'),
                        dict(stray='以下为另一家子公司明细')):
            with self.subTest(changes=changes):
                self.assertEqual(self.job(**changes),[])

    def test_identical_formula_at_other_period_preserves_unrelated_claim(self):
        item,=self.job(month=11,detail='10000',summary='20000',inventory='120000',review=True)
        from bondbuddy_file_authoring.direct_source_facts import periods
        self.assertIn(('2036-11-30','point'),[(d,k) for d,k,_ in periods(item['expected'])])
        self.assertIn('流动资产余额为46.00万元',item['expected'])
        self.assertTrue(any(i.get('unbound_fields') for i in self.items if i['location']==self.loc))
