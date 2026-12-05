import copy
import json
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

class SegmentDisclosureRecords(unittest.TestCase):
    def test_normal_bind_merges_verified_repeated_totals_and_keeps_each_physical_reference(self):
        from test_direct_income_schedules import IncomeSchedules
        from bondbuddy_file_authoring.direct_obligations import classify_locked_inputs

        fixture=IncomeSchedules()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.build()
        builder,*_=classify_locked_inputs(fixture.root,json.loads((fixture.root/'input.json').read_bytes()))
        sources=builder.facts.component_shares
        self.assertTrue(getattr(sources,'segment_disclosure_records',[]),'Verified rows were missing from the narrative evidence inventory.')
        from bondbuddy_file_authoring import direct_segment_disclosure_records as disclosures
        records=sources.segment_disclosure_records
        claim=dict(alias='营业收入',scope='consolidated',kind='flow',before='2031-06-30',end='2031-09-30',
                   dated_printed=[('2029-12-31','120','万元'),('2030-12-31','100','万元'),('2031-06-30','50','万元')])
        selected=disclosures.matches(records,**claim)
        self.assertEqual(selected['current']['value'],Decimal(80))
        for table in fixture.tables:
            self.assertIn(f'base.docx#docx/t/{table}/2/1',selected['history']['2031-06-30']['refs'])
        self.assertFalse(any('零售收入' in r['aliases'] for r in records))
        for change in ('current','history','source_identity'):
            other=copy.deepcopy(selected)
            if change=='current':
                other['current']['value']+=1
            elif change=='history':
                other['history']['2029-12-31']['value']+=1
            else:
                other['source_identity']=('different input',)
            self.assertIsNone(disclosures.matches([selected,other],**claim))

    def test_parent_identity_complete_history_zeros_and_percent_units(self):
        from bondbuddy_file_authoring import direct_segment_disclosure_records as disclosures
        source=SimpleNamespace(issuer='合成示例集团有限公司',base='base.docx',
                 data=dict(baseline_sha256='a'*64,materials=[dict(path='base.docx',sha256='a'*64),
                          dict(path='note.docx',sha256='b'*64),dict(path='book.xlsx',sha256='c'*64)]),
                 cell=lambda t,r,c:f'base.docx#docx/t/{t["index"]}/{r}/{c}')
        periods=['2038-06-30','2037-12-31','2036-12-31']
        block=dict(index=4,rows=[['项目','2038年1-6月','','2037年度','','2036年度',''],
                   ['项目','毛利润','毛利率','毛利润','毛利率','毛利润','毛利率'],
                   ['甲业务','18','20','20','30','10','20'],['其中：零售业务','16','12','12','10','20','8'],
                   ['乙业务','10','10','10','10','10','10'],['其中：零售业务','8','9','6','8','4','7'],
                   ['空格业务','0','0','','0','0','0'],['合计','28','20','30','21','20','17']])
        plan=(0,2,{p:{'amount':2*i+1,'margin':2*i+2} for i,p in enumerate(periods)})
        witness=('consolidated',periods[0],'2038-09-30',Decimal(60000),Decimal(20),{'book.xlsx#xlsx/sheet/B2'})
        members=[((Decimal(40000),Decimal(20000),1,1),None),((Decimal(30000),Decimal(24000),1,1),0),
                 ((Decimal(50000),Decimal(40000),1,1),None),((Decimal(30000),Decimal(25000),1,1),2),
                 ((Decimal(50000),Decimal(50000),1,1),None)]
        disclosures.register(source,block,'营业毛利润及毛利率','万元',plan,witness,members,{'note.docx#docx/t/8/2/1'})
        claim=dict(alias='零售毛利率',scope='consolidated',kind='flow',before=periods[0],end='2038-09-30',
                   dated_printed=list(zip(periods,['12','10','8'],['%']*3)))
        def find(**overrides):
            return disclosures.matches(source.segment_disclosure_records,**{**claim,**overrides})
        self.assertIsNone(find())
        self.assertEqual(find(parent='甲业务')['current']['value'],Decimal(20))
        self.assertIsNone(find(parent='乙业务'))
        self.assertIsNone(find(parent='甲业务',dated_printed=claim['dated_printed'][:-1]))
        self.assertIsNone(find(parent='甲业务',dated_printed=[claim['dated_printed'][0]]*3))
        self.assertIsNone(find(parent='甲业务',dated_printed=list(zip(periods,['12','10','8'],['元']*3))))
        self.assertIsNone(find(parent='甲业务',scope='parent'))
        self.assertIsNone(find(parent='甲业务',end='2038-12-31'))
        self.assertIsNone(find(alias='空格业务毛利润',dated_printed=list(zip(periods,['0']*3,['万元']*3))))
        self.assertEqual(find(alias='空格业务毛利率',dated_printed=list(zip(periods,['0']*3,['%']*3)))['current']['value'],0)


class ShortOperatingSeries(unittest.TestCase):
    days = ("2032-12-31", "2033-12-31", "2034-06-30")
    current = "2034-09-30"
    issuer = "合成远晖集团有限公司"
    heading = "（二）轻工业务"
    introduction = "发行人轻工业务为2033年新增业务板块。"
    short = "2033年和2034年1-6月，发行人轻工产品业务收入分别为24.00万元和15.00万元。"
    fixed = "历史采购合同仍按原约定履行。"

    def row(self, parent="主营业务", name="轻工业务", earliest="-", field="收入", current=33):
        from bondbuddy_file_authoring.direct_segment_disclosure_records import aliases_for

        history = {}
        for day, sample in zip(self.days, (earliest, "24", "15")):
            history[day] = dict(value=Decimal(sample) if sample not in ("-", "") else None,
                                unit="万元", printed=sample, refs=("base#" + day,))
        return dict(aliases=aliases_for(name, field), issuer=self.issuer, scope="consolidated",
                    kind="flow", field=field, before=self.days[-1], end=self.current,
                    path=(parent, name), row_ref="base#row", row_refs=("base#row",),
                    source_identity=("baseline", "interim"), history=history,
                    current=dict(value=Decimal(current), unit="万元", refs=("notes#segment",)))

    def render(self, sentence=None, introduction=None, heading=None, rows=None, other_issuer=False, preceding=(),
               gap_evidence=None, note_period=None):
        from bondbuddy_file_authoring import direct_rolling_disclosures as rolling

        sentence = self.short if sentence is None else sentence
        introduction = self.introduction if introduction is None else introduction
        text = introduction + sentence + self.fixed
        blocks = {i: dict(index=i, **block) for i, block in enumerate(preceding)}
        n = len(blocks)
        blocks[n] = dict(index=n, text=self.heading if heading is None else heading, heading_level=1)
        blocks[n + 1] = dict(index=n + 1, text=text)
        if other_issuer:
            blocks[n + 1]["entity_section"] = {"name": "合成其他主体股份有限公司"}
        pairs = {("consolidated", d): self.current if d == self.days[-1] else d for d in self.days}
        source = SimpleNamespace(issuer=self.issuer, scope_refs={"scope#1"}, blocks=blocks,
                                 series=SimpleNamespace(pairs=pairs), segment_disclosure_records=rows or [self.row()],
                                 para=lambda i: "base#p/" + str(i))
        if note_period:
            from test_direct_asset_note_columns import block as note_table
            source.notes=[('notes', [dict(index=0,text=self.issuer+'2034年1-9月财务报表附注'),
                dict(index=1,text='三、合并财务报表项目附注'),dict(index=2,text=f'“本期”指{note_period}，单位：元。'),
                dict(index=3,text='（一）营业收入及营业成本'),dict(index=4,text='主营业务收入及成本（分产品）'),
                note_table(5,[['项目','本期营业收入','本期营业成本'],['轻工业务','330000','40000']])])]
            for record in source.segment_disclosure_records:
                record['current']['refs']=('notes#docx/t/5/1/1','notes#docx/t/5/1/2')
        builder = SimpleNamespace(facts=SimpleNamespace(component_shares=source),
                                  document_scope=dict(scope="consolidated", source="scope#1"),obligations=[])
        with patch.object(rolling, "formal_value", return_value=None):
            edits, refs = rolling.edits(builder, blocks[n + 1],inception_gaps=gap_evidence,
                                        period_qualifiers=[] if note_period else None)
        for start, stop, value in sorted(edits, reverse=True):
            text = text[:start] + value + text[stop:]
        return text, refs

    def test_composition_after_another_period_window_uses_the_retained_segment_calendar(self):
        series='最近两年及一期，发行人轻工业务收入分别为11.00万元、24.00万元和15.00万元，'
        tail='报告期内，发行人轻工业务收入主要为维修费和租金。其中，维修费毛利率较高。'
        def render(tail,period):
            return self.render(sentence=series+tail,rows=[self.row(earliest='11')],introduction='',note_period=period)[0]
        self.assertIn('截至2034年6月30日的原'+tail,render(tail,'2034年1-6月'))
        self.assertIn(tail,render(tail,'2034年1-9月'))
        other=tail.replace('轻工业务','仓储业务')
        self.assertNotIn('的原'+other,render(other,'2034年1-6月'))

    def test_explicit_two_periods_inside_one_business_section(self):
        expected = self.short.replace("1-6月", "1-9月").replace("15.00万元", "33.00万元")
        for intro, preceding in [(self.introduction, ()), ("", (dict(text=self.introduction),))]:
            with self.subTest(intro=intro):
                result, refs = self.render(introduction=intro, preceding=preceding)
                self.assertEqual(result, intro + expected + self.fixed)
                self.assertTrue({"base#p/0", "base#p/1", "base#" + self.days[0], "notes#segment"} <= refs)
        reverse = "2034年1-6月和2033年，发行人轻工业务收入分别为15.00万元和24.00万元。"
        result, _ = self.render(sentence=reverse)
        self.assertEqual(result, self.introduction + reverse.replace("1-6月", "1-9月").replace("15.00万元", "33.00万元") + self.fixed)

    def test_wrong_issuer_heading_date_or_value_cannot_unlock_the_series(self):
        cases = [
            dict(other_issuer=True), dict(heading="（二）零售业务"),
            dict(sentence=self.short.replace("发行人", "担保人")),
            dict(sentence=self.short.replace("发行人", "发行人母公司")),
            dict(sentence=self.short.replace("发行人", "")),
            dict(sentence=self.short.replace("24.00万元", "25.00万元")),
            dict(sentence=self.short.replace("2033年", "2032年")),
            dict(sentence=self.short.replace("轻工产品业务收入", "轻工子业务收入")),
            dict(sentence=self.short.replace("轻工产品业务收入", "轻工产品收入")),
            dict(introduction="发行人轻工业务为2032年新增业务板块。"),
            dict(introduction="历史文件称：“发行人轻工业务为2033年新增业务板块。”"),
            dict(introduction=""), dict(introduction="", preceding=(dict(text=self.introduction, entity_section={"name":"其他公司"}),)),
            dict(introduction="", preceding=(dict(text=self.introduction), dict(text="第五节 财务信息", heading_level=0))),
            dict(introduction="", preceding=(dict(text=self.introduction), dict(text="发行人轻工业务为2032年新增业务板块。"))),
            dict(introduction="", sentence=self.short + self.introduction),
            dict(introduction="", preceding=(dict(text="以下为发行人财务预测数据。"), dict(text=self.introduction))),
        ]
        for options in cases:
            with self.subTest(options=options):
                old = options.get("introduction", self.introduction) + options.get("sentence", self.short) + self.fixed
                self.assertEqual(self.render(**options)[0], old)

    def test_identical_values_on_other_paths_are_ambiguous(self):
        for other in [self.row(parent="第二业务板块"), self.row(name="轻工产品业务"),
                      self.row(parent="轻工业务", name="轻工产品")]:
            with self.subTest(other=other["path"]):
                self.assertEqual(self.render(rows=[self.row(), other])[0], self.introduction + self.short + self.fixed)

    def test_a_withdrawn_inception_cannot_authorize_a_short_history(self):
        correction='更正：上述轻工业务新增年份有误，现撤销该表述。'
        for preceding in ((dict(text=self.introduction),dict(text=correction)),
                          (dict(text=self.introduction+correction),)):
            with self.subTest(preceding=preceding):
                gaps={}
                self.assertEqual(self.render(introduction='',preceding=preceding,gap_evidence=gaps)[0],self.short+self.fixed)
                self.assertIn('base#p/'+str(len(preceding)-1),gaps[('轻工业务',self.current)])
        generic='更正说明：前述新增业务板块的开办年度说法已撤回，具体开办年度尚待核对。'
        self.assertEqual(self.render(introduction=self.introduction+generic)[0],
                         self.introduction+generic+self.short+self.fixed)
        independent=correction.replace('轻工业务','零售业务')
        expected=self.short.replace('1-6月','1-9月').replace('15.00万元','33.00万元')
        self.assertEqual(self.render(introduction='',preceding=(dict(text=self.introduction),dict(text=independent)))[0],
                         expected+self.fixed)

    def test_missing_earlier_cell_differs_from_an_explicit_dash(self):
        for earliest in ["2", "0", ""]:
            with self.subTest(earliest=earliest):
                self.assertEqual(self.render(rows=[self.row(earliest=earliest)])[0], self.introduction + self.short + self.fixed)

    def test_missing_date_unproved_current_or_wrong_scope_precludes_edit(self):
        missing_date, missing_current, wrong_scope, wrong_issuer = (self.row() for _ in range(4))
        del missing_date["history"][self.days[1]]
        missing_current["current"]["value"] = None
        wrong_scope["scope"] = "parent"
        wrong_issuer["issuer"] = "另一集团有限公司"
        for invalid in [missing_date, missing_current, wrong_scope, wrong_issuer]:
            with self.subTest(row=invalid):
                self.assertEqual(self.render(rows=[invalid])[0], self.introduction + self.short + self.fixed)

    def test_unrelated_profit_and_revenue_do_not_share_a_field(self):
        self.assertEqual(self.render(rows=[self.row(field="毛利润", current=-10)])[0],
                         self.introduction + self.short + self.fixed)

    def test_dependent_unproved_clause_cannot_silently_change_date(self):
        original = self.short[:-1] + "，其中主要客户分别采购9.00万元和3.00万元。"
        self.assertEqual(self.render(sentence=original)[0], self.introduction + original + self.fixed)
