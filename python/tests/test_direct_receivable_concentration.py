"""Reconcile a dated top-five disclosure from an original, a note and a signed statement."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits
from test_direct_component_share import grid, ISSUER


class ReceivableConcentration(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)

    def job(self, *, end_month=11, issuer=ISSUER, sheet_scope='合并', note_scope='合并',
            gross='800000', net='790000', opening='750000', bad='10000',
            percent='75.00', detail='600000', historical='45.00', bad_date='6月31日',
            names=('甲厂','乙厂','丙厂','丁厂','戊厂'), header='期末余额', note_unit='元',
            claim_subject='发行人', extra_detail=False, detail_title=None, first_historical='9.00',
            qualifier=None,rank='前五名',tail=''):
        base = Document()
        base.add_paragraph(ISSUER)
        base.add_paragraph('本募集说明书中财务数据均为合并口径。')
        self.original = ('截至2036年6月末，'+claim_subject+rank+'客户的应收账款账面余额为'+historical+
                         '万元，占应收账款余额的比例为75.00%，相对集中。截至2036年6月末，应收账款主要为应收老客户款项。'+tail)
        paragraph = base.add_paragraph(self.original)
        self.loc = 'docx/p/'+str(list(base.element.body).index(paragraph._p))
        base.add_paragraph('表2-3 2036年6月末发行人前五名应收账款情况')
        base.add_paragraph('单位：万元、%')
        if qualifier:
            base.add_paragraph(qualifier)
        cols = ['单位名称','期末余额','占应收账款期末余额合计数的比例','坏账准备']
        self.historical = grid(base,[cols,*[[n,first_historical if i==0 else '9.00','15.00','0.01']
                                             for i,n in enumerate(('老甲','老乙','老丙','老丁','老戊'))],
                                    ['合计','45.00','75.00','0.05']])
        notes = Document()
        notes.add_paragraph(f'{issuer}2036年1-{end_month}月财务报表附注')
        notes.add_paragraph('五、'+note_scope+'财务报表项目附注')
        notes.add_paragraph('资产负债表项目“期末”指2036年'+bad_date+'数据，金额单位为人民币'+note_unit+'。')
        notes.add_paragraph('（三）应收账款')
        notes.add_paragraph('1、按账龄披露')
        aging_header = ['账龄','期末数','年初数']
        self.first = grid(notes,[aging_header,['1年以内','300000','400000']])
        self.age = grid(notes,[aging_header,['1年以上','500000','380000'],['小计',gross,'780000'],
                               ['减：坏账准备',bad,'30000'],['合计',net,opening]])
        notes.add_paragraph('3、'+(detail_title or '按欠款方归集的期末余额前五名的应收账款情况：'))
        rows = [[*cols[:1],header,cols[2]+'(%)','坏账准备期末余额'],
                *[[n,'120000','15.00','200'] for n in names],['合计',detail,percent,'1000']]
        self.detail = grid(notes,rows)
        if extra_detail:
            grid(notes,rows)
        book = Workbook()
        sheet = book.active
        sheet.title = sheet_scope+'资产负债表'
        for row in [[sheet.title],['编制单位：'+ISSUER,f'2036年{end_month}月末','单位：元'],
                    ['项目','期末余额','年初余额'],['应收账款','790000','750000']]:
            sheet.append(row)
        files = []
        for name,role,doc in [('base.docx','historical',base),('note.docx','notes',notes),('book.xlsx','interimFinancial',book)]:
            path = self.root/name
            doc.save(path)
            files.append(dict(path=name,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before = [dict(end='2036-06-30',scope='consolidated')]
        files[0].update(editing_baseline=True,source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        data = dict(input_hash='d'*64,baseline_path='base.docx',baseline_sha256=files[0]['sha256'],materials=files,
                    source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[
                        dict(end=f'2036-{end_month:02d}-30',scope='consolidated')])))
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths = prepare(self.root)
        self.ledger_path, self.plan_path = (self.root/paths[k] for k in ('ledger','plan'))
        self.ledger = json.loads(self.ledger_path.read_bytes())
        self.plan = json.loads(self.plan_path.read_bytes())['operations']
        return [i for i in self.ledger['obligations'] if i.get('receivable_concentration')]

    def test_five_individuals_gross_denominator_and_original_survive(self):
        item, = self.job()
        self.assertIn('6月31日',item['suggested_insert'])
        self.assertRegex(item['suggested_insert'],r'附注[^。]+60.00万元[^。]+75.00%')
        self.assertIn('待核',item['suggested_insert'])
        self.assertIn('60.00万元',item['suggested_insert'])
        self.assertIn('75.00%',item['suggested_insert'])
        self.assertIn('2036年11月30日',item['suggested_insert'])
        for ref in [f'note.docx#docx/t/{self.detail}/{r}/1' for r in range(1,7)]+[
                f'note.docx#docx/t/{self.age}/2/1',f'note.docx#docx/t/{self.age}/4/2',
                'book.xlsx#xlsx/%E5%90%88%E5%B9%B6%E8%B5%84%E4%BA%A7%E8%B4%9F%E5%80%BA%E8%A1%A8/C4']:
            self.assertIn(ref,item['evidence'])
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.plan)
        clean = Document(self.root/'clean.docx')
        self.assertIn(self.original,[p.text for p in clean.paragraphs])
        self.assertTrue(verify(self.root,'clean.docx')['ok'])
        para = next(p for p in clean.paragraphs if p.text==item['suggested_insert'])
        para.text = para.text.replace('75.00%','75.95%')
        clean.save(self.root/'changed.docx')
        self.assertFalse(verify(self.root,'changed.docx')['ok'])
        op = next(x for x in self.plan if x['obligation_id']==item['id'])
        addr = f'note.docx#docx/t/{self.age}/2/1'
        for obj in (item,op):
            obj['evidence'].remove(addr)
        self.ledger_path.write_text(json.dumps(self.ledger),encoding='utf-8')
        self.plan_path.write_text(json.dumps(dict(operations=self.plan)),encoding='utf-8')
        self.assertFalse(verify(self.root,'clean.docx')['ok'])

    def test_rejects_mixed_period_scope_basis_and_false_totals(self):
        for changes in (dict(gross='790000'),dict(net='790001'),dict(opening='750001'),dict(bad='10001'),
                        dict(percent='75.95'),dict(detail='600001'),dict(historical='45.01'),
                        dict(bad_date='6月30日'),dict(issuer='另一个发行主体有限公司'),dict(sheet_scope='母公司'),
                        dict(note_scope='母公司'),dict(note_unit='美元'),dict(names=['甲厂']*5),dict(extra_detail=True),
                        dict(header='坏账准备期末余额'),dict(claim_subject='发行人子公司'),dict(detail_title='其他应收款前五名'),
                        dict(qualifier='本表单列收购标的往来余额'),dict(first_historical='9.04')):
            with self.subTest(changes=changes):
                self.assertEqual(self.job(**changes),[])

    def test_rounding_interval_is_limited_to_the_historical_display(self):
        item,=self.job(end_month=9,first_historical='9.01')
        self.assertIn('2036年9月30日',item['suggested_insert'])

    def test_numeric_rank_and_conflicting_detail_cannot_use_whole_account_as_subset(self):
        item,=self.job(rank='前5名')
        self.assertIn('75.00%',item['suggested_insert'])
        for conflict in [dict(bad_date='6月30日'),dict(detail='500000')]:
            with self.subTest(conflict=conflict):
                tail='截至2036年6月末，发行人合并应收账款余额为55.00万元。'
                self.assertEqual(self.job(**conflict,tail=tail),[])
                edits=[op['new'] for op in self.plan if op['location']==self.loc]
                self.assertFalse(any('100.00%' in text for text in edits))
                self.assertTrue(any('79.00万元' in text for text in edits))
                self.assertTrue(any('前五名' in q['measure'] for item in self.ledger['obligations']
                                    if item['location']==self.loc for q in item.get('business_questions',[])))
