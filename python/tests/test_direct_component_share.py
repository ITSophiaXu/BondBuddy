"""Exercise source-bound component gross balances through physical Word and Excel files."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare, verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits


ISSUER = '合成山湖集团有限公司'


def grid(doc, rows):
    table = doc.add_table(rows=0, cols=len(rows[0]))
    for row in rows:
        for value, cell in zip(row, table.add_row().cells):
            cell.text = str(value)
    return list(doc.element.body).index(table._tbl)


class ComponentShare(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)

    def fixture(self, topic='存货', component='开发成本', end='2036-09-30',
                month=9, subject='发行人', historical_rate='5.00', detail='20.01',
                book_issuer=ISSUER, note_issuer=ISSUER, scope='合并', unit='元',
                closing='450000', opening='390000', gross='250005', net='240000',
                current_total='1100000', detail_sum='250005', duplicate=False, mixed=False,
                ambiguity=False, missing_bottom=False, note_edit=None):
        self.topic, self.component = topic, component
        self.base = base = Document()
        base.add_paragraph(ISSUER)
        base.add_paragraph('本募集说明书其他章节中若无特殊说明，则财务数据及财务指标均为合并口径。')
        self.old = f'截至2036年6月末，{subject}{topic}中{component}余额为20.00万元，占总资产比例为{historical_rate}%，项目尚在验收。'
        if mixed:
            self.old += '同期，发行人总资产较年初增幅为8.00%。'
        anchor = base.add_paragraph(self.old)
        self.loc = 'docx/p/'+str(list(base.element.body).index(anchor._p))
        base.add_paragraph('表1-1 发行人最近两年及一期末合并资产负债表')
        base.add_paragraph('单位：万元')
        grid(base,[['项目','2036年6月末'],[topic,'40.00'],['资产总计','400.00']])
        base.add_paragraph(f'表1-2 发行人最近两年及一期{topic}构成情况')
        base.add_paragraph('单位：万元')
        grid(base,[['项目','2036年6月末'],[component,'20.00'],['其他项目','20.00'],['合计','40.00']])
        base.add_paragraph(f'表1-3 截至2036年6月末发行人{component}构成情况')
        base.add_paragraph('单位：万元')
        self.hist_detail=grid(base,[['序号','项目名称','期末余额'],['1','项目甲',detail],['','合计',detail]])
        notes = Document()
        notes.add_paragraph(f'{note_issuer}2036年1-{month}月财务报表附注')
        notes.add_paragraph('一、'+scope+'财务报表项目附注')
        notes.add_paragraph('除另有说明者外，资产负债表项目“期末”指2036年6月31日数据，利润表“本期”指2036年1-6月，金额单位为人民币'+unit+'。')
        notes.add_paragraph('（一）'+topic)
        notes.add_paragraph('1、'+topic+'分类')
        def summary(head, first, second, total):
            return grid(notes,[['项目',head,'',''],['','账面余额','账面余额' if ambiguity else '跌价准备','账面价值'],
                        [component,first,'',second],['其他项目','210000','','210000'],['合计','','',total]])
        self.current=summary('期末余额', gross, net, closing)
        notes.add_paragraph('（续上表）')
        self.opening=summary('年初余额', '220000', '180000', opening)
        if duplicate:
            self.competing=summary('期末余额', '260000', net, closing)
        notes.add_paragraph('2、'+component)
        head=['项目名称','预计投资总额（万元）','期末余额','年初余额']
        self.first=grid(notes,[head,['工程甲','2','100000','80000']])
        notes.add_paragraph()
        self.last=grid(notes,[head,['工程乙','3','150005','130000'],['工程丙','1','','10000'],['合计','6',detail_sum,'220000']])
        if note_edit:
            note_edit(notes)
        book=Workbook()
        sheet=book.active
        sheet.title='合并资产负债表'
        for row in [['合并资产负债表'],['编制单位：'+book_issuer,f'2036年{month}月末','单位：元'],
                    ['项目','期末余额','年初余额'],[topic,'450000','390000'],
                    ['流动资产合计','600000','500000'],['非流动资产合计','500000','400000']]:
            sheet.append(row)
        if not missing_bottom:
            sheet.append(['资产总计',current_total,'900000'])
        entries=[('base.docx','historical',base),('note.docx','notes',notes),('book.xlsx','interimFinancial',book)]
        materials=[]
        for name,role,doc in entries:
            path=self.root/name
            doc.save(path)
            materials.append(dict(path=name,role=role,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        before=[dict(end='2036-06-30',scope='consolidated')]
        materials[0].update(editing_baseline=True,source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=before))
        data=dict(input_hash='5'*64,baseline_path='base.docx',baseline_sha256=materials[0]['sha256'],materials=materials,
                  knowledge=[],source_reporting_periods=before,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[
                      dict(end=end,scope='consolidated')])))
        (self.root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        files=prepare(self.root)
        self.ledger_path=self.root/files['ledger']
        self.plan_path=self.root/files['plan']
        self.ledger=json.loads(self.ledger_path.read_text(encoding='utf-8'))
        self.plan=json.loads(self.plan_path.read_text(encoding='utf-8'))['operations']
        self.items=[i for i in self.ledger['obligations'] if i['location']==self.loc]
        self.proved=[i for i in self.items if i.get('component_share')]

    def test_locked_gross_balance_percentage_historical_conflict_and_clean_reread(self):
        self.fixture()
        self.assertEqual(len(self.proved),1)
        item=self.proved[0]
        op=next(op for op in self.plan if op['obligation_id']==item['id'])
        self.assertEqual(op['kind'],'insert_after')
        self.assertIn('25.00万元',op['new'])
        self.assertIn('22.73%',op['new'])
        self.assertIn('历史',op['new'])
        self.assertEqual(set(item['evidence']),set(op['evidence']))
        for n,r,c in [(self.current,1,1),(self.current,2,1),(self.current,4,3),(self.opening,4,3),
                      (self.first,1,2),(self.last,1,2),(self.last,3,2)]:
            self.assertIn(f'note.docx#docx/t/{n}/{r}/{c}',op['evidence'])
        self.assertIn(f'base.docx#docx/t/{self.hist_detail}/2/2',op['evidence'])
        self.assertFalse(any(i['status']=='review' for i in self.items))
        apply_protected_edits(self.root/'base.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.plan)
        check=verify(self.root,'clean.docx')
        self.assertFalse(any(i.get('id')==item['id'] for i in check['issues']),check['issues'])
        self.assertTrue(any(g['id']==item['id'] and g['reason']=='historical_component_conflict' for g in check['pending']))
        doc=Document(self.root/'clean.docx')
        paragraph=next(p for p in doc.paragraphs if p.text==op['new'])
        paragraph.text=op['new'].replace('22.73%','22.74%')
        doc.save(self.root/'changed.docx')
        self.assertTrue(any(i.get('id')==item['id'] for i in verify(self.root,'changed.docx')['issues']))
        # Also alter ledger and plan together: verification must recover the physical witnesses.
        bad=f'note.docx#docx/t/{self.current}/2/1'
        for entry in [item,op]:
            entry['evidence']=[s.replace(bad,f'note.docx#docx/t/{self.current}/2/3') for s in entry['evidence']]
        self.ledger_path.write_text(json.dumps(self.ledger),encoding='utf-8')
        self.plan_path.write_text(json.dumps(dict(operations=self.plan)),encoding='utf-8')
        self.assertTrue(any(i.get('id')==item['id'] for i in verify(self.root,'clean.docx')['issues']))

    def test_different_topic_component_and_cutoff_with_consistent_history(self):
        self.fixture(topic='应收账款',component='服务合同款',end='2036-11-30',month=11,detail='20.00')
        self.assertEqual(len(self.proved),1)
        text=self.proved[0]['suggested_insert']
        self.assertIn('服务合同款',text)
        self.assertIn('11月30日',text)
        self.assertFalse(self.proved[0]['documentary_gaps'])

    def test_other_current_claim_in_same_paragraph_survives(self):
        self.fixture(mixed=True)
        self.assertEqual(len(self.proved),1)
        self.assertTrue(any(i['id']!=self.proved[0]['id'] and i['kind']=='narrative'
                            and (i.get('documentary_gaps') or i['status']=='review') for i in self.items))

    def test_bad_note_calendar_does_not_date_a_component_or_its_share_of_current_assets(self):
        self.fixture()
        text=self.proved[0]['suggested_insert']
        self.assertIn('6月31日',text)
        self.assertIn('25.00万元',text)
        self.assertRegex(text,r'若[^。]*同(?:期|日)[^。]*22.73%')
        self.assertIn('待核',text)

    def test_counterexamples_require_independent_complete_witnesses(self):
        for changes in [dict(subject='发行人子公司'),dict(subject='某控股公司'),dict(subject='假设发行人'),
                        dict(subject=''),dict(scope='母公司'),dict(note_issuer='另一家企业有限公司'),
                        dict(book_issuer='其他集团有限公司'),dict(unit='美元'),dict(ambiguity=True),
                        dict(closing='390000'),dict(opening='400000'),dict(gross=''),dict(detail_sum='250010'),
                        dict(current_total='1099000'),dict(duplicate=True),dict(historical_rate='4.99'),
                        dict(missing_bottom=True)]:
            with self.subTest(changes=changes):
                self.fixture(**changes)
                self.assertEqual(self.proved,[])

    def test_detached_subject_period_and_unit_do_not_authorize_the_schedule(self):
        def place_before(mark,text):
            def edit(notes):
                next(p for p in notes.paragraphs if p.text.startswith(mark)).insert_paragraph_before(text)
            return edit

        def only_sibling_has_unit(notes):
            policy=next(p for p in notes.paragraphs if '金额单位' in p.text)
            policy.text=policy.text.partition('，金额单位')[0]+'。'
            target=next(p for p in notes.paragraphs if p.text.startswith('（一）'))
            target.insert_paragraph_before('（七）其他流动资产')
            target.insert_paragraph_before('单位：元')

        for edit in [
                place_before('除另有','本附注资产负债表项目“期末”指2036年6月30日。'),
                place_before('（一）','本附注资产负债表项目“期末”指2036年6月30日。'),
                place_before('1、','编制单位：其他集团有限公司'),
                place_before('（一）','以下为交易标的合成外部科技有限公司财务报表附注。'),
                place_before('（一）','资产负债表项目“年初”指2035年1月1日。'),
                only_sibling_has_unit]:
            with self.subTest(edit=edit):
                self.fixture(note_edit=edit)
                self.assertEqual(self.proved,[])
