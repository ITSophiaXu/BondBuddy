import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document
from openpyxl import Workbook

from bondbuddy_file_authoring.direct_obligations import prepare,verify
from bondbuddy_file_authoring.direct_protection import apply_protected_edits,verify_protected_edits


ISSUER='合成远石实业有限公司'
MAJOR='合成湖明交通（集团）有限责任公司'
MINOR='合成山城市资产管理办公室'
COUNTER='合成荷岭施工有限公司'
RULES=('更新财务报表和合并范围；核对工商/章程、实缴与注册资本、股权穿透、主要子公司。\n'
       '保留相互冲突的值、版本、时点和来源。\n按附注和专项台账核对关系、金额、期限及口径。')


def grid(d,rows):
    t=d.add_table(rows=0,cols=len(rows[0]))
    for row in rows:
        for cell,value in zip(t.add_row().cells,row):
            cell.text=str(value)


class IssuerRelationshipDisclosure(unittest.TestCase):
    def job(self,*,rules=RULES,note_issuer=ISSUER,stated_count=2,scope_date='2030年9月30日',
            same_name=COUNTER,relation='合营',prepayment=125000,ratio=25,cap_total=400000,
            existing=None,distant=(),ambiguous=False,aged=False,aged_name=COUNTER,aged_header='期末余额',
            aged_definition='',aged_sum='9,876.50',detached=False,aged_schedules=False,scope_lines=()):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        base=Document()
        for line in (ISSUER,'第四节 发行人基本情况','三、发行人的重要权益投资情况',
                     '截至2030年6月末，纳入发行人合并范围内直接控股的子公司共计1家，子公司基本情况如下：',
                     '四、发行人股权结构、实际控制人情况','2、实际控制人情况',
                     f'截至本募集说明书出具日，{MAJOR}持有公司75.00%股份，为发行人控股股东，合成市国资委为发行人实际控制人。',
                     '十、关联方、关联关系、关联交易及关联方担保情况','1、发行人的控股股东',
                     '发行人的控股股东为合成县财管办。发行人控股股东情况参见本募集说明书“第四节 发行人基本情况”中“四、发行人股权结构、实际控制人情况”。',
                     '2、发行人的实际控制人','截至本募集说明书签署之日，发行人实际控制人为合成县政府。发行人实际控制人情况参见本募集说明书“第四节 发行人基本情况”中“四、发行人股权结构、实际控制人情况”。',
                     '（三）关联方交易情况','1、关联交易明细','报告期内，发行人与关联方交易活动明细如下表：',
                     '表4-1 发行人关联交易明细','单位：万元'):
            base.add_paragraph(line)
        accounts=[('核算科目','公司名称','与发行人间的关系','2029年末','2028年末'),
                  ('预付账款',COUNTER,'参股子公司','12.50','6.00')]
        if aged:
            accounts.append(('其他应付款',COUNTER,'参股子公司','2.1','1.4'))
        grid(base,accounts)
        for line in ('第五节 发行人主要财务情况','三、最近两年及一期合并财务报表范围',
                     '（一）财务报表合并范围','发行人纳入合并报表范围内的二级子公司共计1家，详细情况请参阅“第四节”。',
                     '（二）财务报表合并范围变化','2030年1-6月，发行人合并范围无变化。',
                     '第七节 增信情况','担保人的实际控制人为合成县财管办。'):
            base.add_paragraph(line)
        if existing:
            for anchor,text in existing:
                place=next(p for p in base.paragraphs if p.text==anchor)
                place._p.addnext(base.add_paragraph(text)._p)
        for text in distant:
            marker='第七节' if '纳入合并范围的子公司共' in text else '第五节'
            next(p for p in base.paragraphs if p.text.startswith(marker)).insert_paragraph_before(text)
        if aged_schedules:
            next_section=next(p for p in base.paragraphs if p.text.startswith('第七节'))
            for idx,stamp in enumerate(('2030年6月末','2029年末')):
                next_section.insert_paragraph_before(f'表5-{idx+1} 截至{stamp}发行人账龄超过1年的重要其他应付款情况')
                next_section.insert_paragraph_before('单位：万元')
                grid(base,[('债权单位名称','期末余额','账龄','未偿还或结转的原因'),
                           (COUNTER,'0.98','2至3年','设备往来款'),('合计','0.98','','')])
                next_section._p.addprevious(base.tables[-1]._tbl)
        if detached:
            next(p for p in base.paragraphs if p.text.startswith('表4-1 ')).insert_paragraph_before('另一事项的会计政策说明。')
        base.save(root/'base.docx')
        note=Document()
        for line in (note_issuer+'2030年1-9月财务报表附注','财务报表附注','一、公司基本情况',
                     '（一）合并财务报表范围',f'截止{scope_date}，本公司将合成北石环境有限公司、合成南石物业有限公司等{stated_count}家子公司纳入合并范围。',
                     '五、合并财务报表项目附注','单位：元','（一）预付款项','1、预付款项按账龄列示'):
            note.add_paragraph(line)
        next_section=next(p for p in note.paragraphs if p.text.startswith('五、'))
        for line in scope_lines:
            next_section.insert_paragraph_before(line)
        grid(note,[('账龄','期末余额','年初余额'),('一年以内','500000','360000'),('合计','500000','360000')])
        note.add_paragraph('2、按预付对象归集的期末余额前五名的预付款情况')
        grid(note,[('单位名称','金额','占预付款项总额的比例（%）'),(same_name,prepayment,ratio)])
        note.add_paragraph('（二）长期股权投资')
        note.add_paragraph(f'2、对{relation}企业投资明细')
        grid(note,[('被投资单位','期末余额','减值准备期末余额'),(COUNTER,'10400',''),('合计','10400','')])
        note.add_paragraph('（三）实收资本')
        header=('投资者名称','年初余额投资金额','年初余额所占比例（%）','本年增加','本年减少','期末余额投资金额','期末余额所占比例（%）')
        grid(note,[header,(MINOR,100000,25,'','',100000,25),('合成湖明交通（集',300000,75,'','',300000,75)])
        grid(note,[header,('团）有限责任公司','','','','','',''),('合计',cap_total,100,'','',cap_total,100)])
        if aged:
            note.add_paragraph('（四）其他应付款')
            if aged_definition:
                note.add_paragraph(aged_definition)
            note.add_paragraph('（2）账龄超过1年的重要其他应付款')
            grid(note,[('债权单位名称',aged_header,'账龄','未偿还或结转的原因'),
                       (aged_name,'9,876.50','2至3年','设备往来款'),('合计',aged_sum,'','')])
        note.save(root/'notes.docx')
        wb=Workbook()
        sh=wb.active
        sh.title='合并资产负债表'
        for row in ((ISSUER+'合并资产负债表',),('编制单位：'+ISSUER,'2030年9月30日','单位：元'),
                    ('项目','2030年9月末','2029年末'),('预付款项',500000,360000),('实收资本',400000,400000)):
            sh.append(row)
        wb.save(root/'formal.xlsx')
        wb.close()
        (root/'rule.md').write_text(rules,encoding='utf-8')
        digest=lambda name:hashlib.sha256((root/name).read_bytes()).hexdigest()
        def period(date):
            return dict(start='2030-01-01',end=date,period_kind='interim',scope='consolidated')
        history=dict(path='base.docx',role='historical',sha256=digest('base.docx'),editing_baseline=True,
                     source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=[period('2030-06-30')]))
        materials=[history,dict(path='formal.xlsx',role='financial',sha256=digest('formal.xlsx')),
                   dict(path='notes.docx',role='notes',sha256=digest('notes.docx'))]
        if ambiguous:
            note.paragraphs[4].text=note.paragraphs[4].text.replace('合成南石物业有限公司','合成西石航运有限公司')
            note.save(root/'amended.docx')
            materials.append(dict(path='amended.docx',role='notes',sha256=digest('amended.docx')))
        data=dict(input_hash='d'*64,baseline_path='base.docx',baseline_sha256=history['sha256'],
                  source_reporting_periods=[period('2030-06-30')],target=dict(issuer_name=ISSUER,
                  details=dict(target_reporting_periods=[period('2030-09-30')])),materials=materials,
                  knowledge=[dict(local_path='rule.md',sha256=digest('rule.md'))])
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        result=prepare(root)
        load=lambda key:json.loads((root/result[key]).read_bytes())
        ops=load('plan')['operations']
        ids={it['id']:it for it in load('ledger')['obligations'] if it['kind']=='issuer_relationship_disclosure'}
        return root,ops,ids

    def test_period_changes_are_independent_of_the_closing_perimeter(self):
        rules=RULES+'\n重大重组备考报表及合并范围变化单列。'
        history='2030年1-6月，发行人合并范围无变化。'
        confirmed='2030年1-9月，本公司合并范围未发生变化。'
        for lines,proved in [
                ((),False),((confirmed,),True),((confirmed.replace('1-9月','1-6月'),),False),
                ((confirmed,'以上结论撤回，尚待核对。'),False),
                (('附录：担保人资料','一、合并财务报表范围',confirmed),False),
                (('六、其他主体信息','（一）合并范围的变化',confirmed),False),
                ((confirmed.replace('本公司','担保人'),),False)]:
            with self.subTest(lines=lines):
                root,ops,items=self.job(rules=rules,scope_lines=lines)
                item,=[x for x in items.values() if x['reason']=='consolidation_changes_in_period']
                op,=[o for o in ops if o['obligation_id']==item['id']]
                self.assertEqual(op['old'],history)
                self.assertEqual(item['disclosed_gap'],not proved)
                if proved:
                    self.assertIn('本公司合并范围未发生变化',op['new'])
                else:
                    self.assertIn('取得或丧失控制',op['new'])
                    self.assertIn('变动台账',item['gap_summary'])
                    self.assertNotIn('新增了1家',op['new'])
                revision,clean=root/'revision.docx',root/'clean.docx'
                apply_protected_edits(root/'base.docx',revision,clean,'QA',ops)
                self.assertEqual(verify_protected_edits(root/'base.docx',revision,clean,'QA',ops)['status'],'passed')
                self.assertIn(history,[p.text for p in Document(clean).paragraphs])
                self.assertIn(op['new'],[p.text for p in Document(clean).paragraphs])
        events=tuple(f'2030年1-9月，本公司因取得对{company}的控制权，将其纳入合并范围。'
                     for company in ('合成北城实业有限公司','合成西城交通有限公司'))
        _,_,items=self.job(rules=rules,scope_lines=events)
        item,=[x for x in items.values() if x['reason']=='consolidation_changes_in_period']
        self.assertIn('合成北城实业有限公司',item['expected'])
        self.assertIn('合成西城交通有限公司',item['expected'])
        self.assertIn('完整',item['gap_summary'])

    def test_three_proven_topics_reach_both_downloads_without_altering_history(self):
        root,ops,items=self.job()
        self.assertEqual(len(items),3)
        relevant=[op for op in ops if op['obligation_id'] in items]
        self.assertEqual(len(relevant),3)
        self.assertTrue(all(op['kind']=='insert_after' and any(r.startswith('rule.md#') for r in op['evidence']) for op in relevant))
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',ops)
        self.assertEqual(verify_protected_edits(root/'base.docx',marked,clean,'QA',ops)['status'],'passed')
        self.assertTrue(verify(root,clean)['ok'])
        text='\n'.join(p.text for p in Document(clean).paragraphs)
        for term in ('合成北石环境有限公司','合成南石物业有限公司','2家','125,000.00元',
                     '25.00%','合营',MAJOR,'300,000.00元','合成县政府','合成市国资委','待核实'):
            self.assertIn(term,text)
        self.assertNotIn('新增1家',text)
        self.assertEqual(Document(clean).tables[0].cell(1,3).text,'12.50')
        self.assertEqual(Document(clean).tables[0].cell(0,3).text,'2029年末')

    def test_each_gate_uses_its_own_rule_authority_scope_and_full_counterparty(self):
        for options,reason in (
            ({'rules':''},None),({'note_issuer':'合成其他主体有限公司'},None),
            ({'stated_count':3},'consolidated_perimeter'),({'scope_date':'2030年6月30日'},'consolidated_perimeter'),
            ({'same_name':'合成荷岭施工集团有限公司'},'related_prepayment'),({'ratio':37},'related_prepayment'),
            ({'relation':'其他'},'related_prepayment'),({'prepayment':0},'related_prepayment'),
            ({'ambiguous':True},'consolidated_perimeter')):
            with self.subTest(options=options):
                _,_,items=self.job(**options)
                self.assertFalse(any(reason is None or it['reason']==reason for it in items.values()))
        _,ops,items=self.job(cap_total=380000)
        # A conflict in the source draft still warrants a qualification. An unreconciled
        # paid-in schedule cannot supply confirmed numbers in that qualification.
        conflict=[o['new'] for o in ops if o['obligation_id'] in items and items[o['obligation_id']]['reason']=='issuer_control_conflict']
        self.assertEqual(len(conflict),1)
        self.assertNotIn('300,000.00元',conflict[0])

    def test_existing_disclosures_are_read_back_and_wrong_amount_fails_verification(self):
        root,ops,items=self.job()
        texts=[(op['old'],op['new']) for op in ops if op['obligation_id'] in items]
        self.assertEqual(len(texts),3)
        again,duplicate_ops,verified=self.job(existing=texts)
        self.assertEqual({it['status'] for it in verified.values()},{'unchanged'})
        self.assertEqual(len(verified),3)
        self.assertFalse(any(op['obligation_id'] in verified for op in duplicate_ops))
        clean,marked=root/'clean.docx',root/'marked.docx'
        apply_protected_edits(root/'base.docx',marked,clean,'QA',ops)
        bad=Document(clean)
        entry=next(p for p in bad.paragraphs if '125,000.00元' in p.text)
        entry.text=entry.text.replace('125,000.00元','1,250,000.00元')
        bad.save(clean)
        result=verify(root,clean)
        issue_id,=tuple(i for i,it in items.items() if it['reason']=='related_prepayment')
        self.assertTrue(any(x.get('id')==issue_id for x in result['issues']))

    def test_remote_copy_is_preserved_and_cannot_satisfy_another_anchor(self):
        _,ops,items=self.job()
        claims=[(op['old'],op['new']) for op in ops if op['obligation_id'] in items]
        distant=[text for _,text in claims]
        for adjacent in ([],claims):
            with self.subTest(adjacent=bool(adjacent)):
                root,new_ops,found=self.job(existing=adjacent,distant=distant)
                self.assertEqual(len(found),3)
                self.assertEqual({i['status'] for i in found.values()},{'unchanged' if adjacent else 'ready'})
                clean=root/'actual.docx'
                apply_protected_edits(root/'base.docx',root/'marked.docx',clean,'QA',new_ops)
                result=verify(root,clean)
                self.assertEqual(result['issues'],[{'code':'no_verified_current_period_edits'}] if adjacent else [])
                texts=[p.text for p in Document(clean).paragraphs]
                for anchor,body in claims:
                    self.assertEqual(texts.count(body),2)
                    self.assertEqual(texts[texts.index(anchor)+1],body)

    def test_attachment_cannot_cross_a_table_or_a_paragraph_from_a_different_anchor(self):
        from types import SimpleNamespace
        from bondbuddy_file_authoring.direct_relationship_disclosures import attached_disclosure
        anchor={'index':3,'text':'原段'}
        source=SimpleNamespace(blocks={4:dict(index=4,text='同处补充'),5:dict(index=5,text='本次披露')})
        self.assertEqual(attached_disclosure(source,{'同处补充':1},anchor,'本次披露'),source.blocks[5])
        self.assertIsNone(attached_disclosure(source,{},anchor,'本次披露'))
        source.blocks[4]=dict(index=4,rows=[['表内数据']])
        self.assertIsNone(attached_disclosure(source,{'同处补充':1},anchor,'本次披露'))

    def test_named_payable_is_a_partial_amount_and_dates_must_be_provable_locally(self):
        for definition,header,dated in [('“期末”指2030年6月31日。','期末余额',False),
                                         ('“期末”指2030年6月30日。','期末余额',False),
                                         ('','2030年9月末余额',True)]:
            with self.subTest(definition=definition,header=header):
                root,ops,items=self.job(aged=True,aged_definition=definition,aged_header=header)
                item,=[i for i in items.values() if i['reason']=='related_payable_aging']
                self.assertIn('9,876.50元',item['expected'])
                self.assertIn('2至3年',item['expected'])
                self.assertIn('设备往来款',item['expected'])
                self.assertIn('全户余额',item['gap_summary'])
                for identifying_fact in ('关联往来', '9,876.50元', '账龄2至3年', '设备往来款'):
                    self.assertIn(identifying_fact,item['gap_summary'])
                self.assertEqual('余额时点' in item['gap_summary'],not dated)
                clean=root/'clean.docx'
                apply_protected_edits(root/'base.docx',root/'marked.docx',clean,'QA',ops)
                result=verify(root,clean)
                self.assertTrue(result['ok'],result['issues'])
                self.assertTrue(any(p.get('disclosure')==item['gap_summary'] for p in result['pending']))
        for options in [dict(aged_name='另一个独立主体有限公司'),dict(aged_sum='90,000.00'),dict(rules='')]:
            with self.subTest(options=options):
                _,_,items=self.job(aged=True,**options)
                self.assertFalse(any(i['reason']=='related_payable_aging' for i in items.values()))

    def test_prepayment_and_payable_share_only_their_own_table_introduction(self):
        _,ops,items=self.job(aged=True)
        claims=[(o['old'],o['new']) for o in ops if o['obligation_id'] in items]
        _,_,existing=self.job(aged=True,existing=list(reversed(claims)))
        self.assertEqual(len(existing),4)
        self.assertEqual({i['status'] for i in existing.values()},{'unchanged'})
        _,_,detached=self.job(aged=True,detached=True)
        self.assertFalse(any(i['reason'] in ('related_prepayment','related_payable_aging') for i in detached.values()))

    def test_only_the_rolling_age_schedule_gets_its_own_period_gap(self):
        root,ops,_=self.job(aged=True,aged_definition='“期末”指2030年6月31日。',aged_schedules=True)
        additions=[o for o in ops if o['kind']=='insert_after' and '重要其他应付款情况' in o['old']]
        self.assertEqual(len(additions),1)
        entry,=additions
        self.assertIn('2030年6月末',entry['old'])
        self.assertIn('余额时点',entry['new'])
        self.assertIn('2030-09-30',entry['new'])
        old=Document(root/'base.docx')
        clean=root/'actual.docx'
        apply_protected_edits(root/'base.docx',root/'marked.docx',clean,'QA',ops)
        result=verify(root,clean)
        self.assertTrue(result['ok'],result['issues'])
        self.assertTrue(any(g.get('id')==entry['obligation_id'] and '余额时点' in g.get('disclosure','') for g in result['pending']))
        tables=lambda d: [[[c.text for c in r.cells] for r in t.rows] for t in d.tables if t.cell(0,0).text=='债权单位名称']
        self.assertEqual(tables(old),tables(Document(clean)))
        _,dated,_=self.job(aged=True,aged_header='2030年9月末余额',aged_schedules=True)
        self.assertFalse(any(o['kind']=='insert_after' and '重要其他应付款情况' in o['old'] for o in dated))


if __name__=='__main__':
    unittest.main()
