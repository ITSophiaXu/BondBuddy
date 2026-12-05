import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits


class CarryingComponents(unittest.TestCase):
    def job(self,subtype=False,note_net='24000',conflict=False):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=self.root=Path(area.name)
        issuer='合成柳川食品有限公司'
        base=Document()
        base.add_paragraph(issuer)
        base.add_paragraph('本募集说明书的财务数据均为合并口径。')
        text='截至2033年5月末，发行人固定资产中机器设备账面价值为2.00万元，'+('其中停用设备账面价值为1.00万元，' if subtype else '')+'占总资产的2.00%，相关资产已投入使用。'
        self.old=text
        p=base.add_paragraph(text)
        self.loc='docx/p/'+str(list(base.element.body).index(p._p))
        def table(doc,rows):
            t=doc.add_table(rows=0,cols=len(rows[0]))
            for record in rows:
                for v,c in zip(record,t.add_row().cells):c.text=str(v)
            return list(doc.element.body).index(t._tbl)
        base.add_paragraph('发行人合并资产负债表')
        base.add_paragraph('单位：万元')
        table(base,[['项目','2033年5月末'],['固定资产','8.00'],['资产总计','100.00']])
        base.add_paragraph('最近两年及一期末发行人固定资产构成情况')
        base.add_paragraph('单位：万元')
        self.h=table(base,[['项目','2033年5月末'],['一、原价合计','10'],['其中：机器设备','3'],['房屋','7'],
                    ['二、累计折旧合计','2'],['其中：机器设备','1'],['房屋','1'],
                    ['三、减值准备金额合计',''],['其中：机器设备',''],['房屋',''],
                    ['四、账面价值合计','8'],['其中：机器设备','2'],['房屋','6']])
        doc=Document()
        doc.add_paragraph(issuer+'2033年1-7月财务报表附注')
        doc.add_paragraph('一、合并财务报表项目附注')
        doc.add_paragraph('除特别说明外，金额单位为人民币元。')
        doc.add_paragraph('（一）固定资产')
        if conflict:doc.add_paragraph('本节期末指2033年5月31日。')
        head=['项目','年初余额','本期增加','本期减少','期末余额']
        self.n1=table(doc,[head,['一、原价合计','90000','','','120000'],['其中：机器设备','20000','','','40000'],['房屋','70000','','','80000']])
        doc.add_paragraph()
        self.n2=table(doc,[head,['二、累计折旧合计','10000','','','30000'],['其中：机器设备','5000','','','16000'],['房屋','5000','','','14000'],
                       ['三、减值准备金额合计','','','',''],['其中：机器设备','','','',''],['房屋','','','',''],
                       ['四、账面价值合计','80000','','','90000'],['其中：机器设备','15000','','',note_net],['房屋','65000','','','66000']])
        book=Workbook(); ws=book.active;ws.title='合并资产负债表'
        for row in [['合并资产负债表'],['编制单位：'+issuer,'2033年7月末','单位：元'],['项目','期末余额','年初余额'],
                    ['固定资产','90000','80000'],['流动资产合计','360000','310000'],['非流动资产合计','840000','690000'],['资产总计','1200000','1000000']]:
            ws.append(row)
        ent=[]
        for name,obj,role in [('origin.docx',base,'historical'),('notes.docx',doc,'notes'),('amounts.xlsx',book,'financial')]:
            obj.save(root/name)
            ent.append(dict(path=name,role=role,sha256=hashlib.sha256((root/name).read_bytes()).hexdigest()))
        before=[dict(end='2033-05-31')]
        ent[0]['source_information']=dict(relation='same_issuer',issuer_name=issuer,reporting_periods=before)
        d=dict(input_hash='5'*64,baseline_path='origin.docx',baseline_sha256=ent[0]['sha256'],materials=ent,knowledge=[],
               source_reporting_periods=before,target=dict(issuer_name=issuer,details=dict(target_reporting_periods=[dict(end='2033-07-31')])))
        (root/'input.json').write_text(json.dumps(d),encoding='utf-8')
        files=self.files=prepare(root)
        self.proved=[o for o in json.loads((root/files['ledger']).read_bytes())['obligations'] if o['location']==self.loc and o.get('component_share')]
        self.ops=json.loads((root/files['plan']).read_bytes())['operations']

    def test_explicit_carrying_value_matches_both_dated_schedules_and_clean_paragraph(self):
        self.job()
        self.assertEqual(len(self.proved),1)
        o=self.proved[0]
        self.assertIn('2.40万元',o['expected'])
        self.assertIn('2.00%',o['expected'])
        self.assertIn(f'notes.docx#docx/t/{self.n2}/8/4',o['evidence'])
        self.assertIn(f'notes.docx#docx/t/{self.n1}/2/4',o['evidence'])
        self.assertIn(f'origin.docx#docx/t/{self.h}/11/1',o['evidence'])
        apply_protected_edits(self.root/'origin.docx',self.root/'tracked.docx',self.root/'clean.docx','Synthetic QA',self.ops)
        self.assertFalse(any(i.get('id')==o['id'] for i in verify(self.root,'clean.docx')['issues']))

    def test_intervening_subtype_bad_adjustment_and_conflicting_note_cutoff_stay_open(self):
        for kw in [dict(subtype=True),dict(note_net='25000'),dict(conflict=True)]:
            with self.subTest(kw=kw):
                self.job(**kw)
                self.assertEqual(self.proved,[])
