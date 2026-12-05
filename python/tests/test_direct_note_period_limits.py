import unittest
from decimal import Decimal
from types import SimpleNamespace

from bondbuddy_file_authoring import direct_note_period_limits as limits
from bondbuddy_file_authoring.direct_obligations import Facts
from test_direct_asset_note_columns import block


class TablePeriod(unittest.TestCase):
    day='2030-09-30'
    owner='合成西海实业有限公司'

    def test_a_leading_row_of_markers_is_data_below_a_complete_income_header(self):
        source=[dict(index=0,text=self.owner+'2030年1-9月财务报表附注'),
                dict(index=1,text='三、合并财务报表项目附注'),
                dict(index=2,text='“本期”指2030年1-6月，单位：元。'),
                dict(index=3,text='（一）投资收益'),
                block(4,[['产生投资收益的来源','本期金额','上期金额'],['投资甲','-','-'],
                         ['投资乙','7.38','5.24'],['合计','7.38','5.24']])]
        inputs=SimpleNamespace(issuer=self.owner,notes=[('n.docx',source)])
        fields=limits.source_columns(inputs,self.day)
        total=fields['n.docx#docx/t/4/3/1']
        self.assertEqual((total.row,total.column,total.value),('合计','本期金额',Decimal('7.38')))
        self.assertNotIn('n.docx#docx/t/4/1/1',total.refs)
        markers=limits.source_columns(inputs,self.day,markers_only=True)
        self.assertEqual(set(markers),{'n.docx#docx/t/4/1/1'})

    def notes(self, exception='', wrong_owner=False):
        source=[dict(index=0,text=('合成其他发展有限公司' if wrong_owner else self.owner)+'2030年1-9月财务报表附注'),
                dict(index=1,text='三、合并财务报表项目附注'),
                dict(index=2,text='除另有指明者外，“期末”指2030年6月31日，“本期”指2030年1-6月，单位：元。'),
                dict(index=3,text='（一）预付款项'),dict(index=4,text='按预付对象归集的期末余额前五名'),
                block(5,[['单位名称','金额','占比（%）'],['合成对象甲','6250','25']]),
                dict(index=6,text='（二）营业收入及营业成本'),dict(index=7,text='主营业务收入及成本（分产品）'),
                block(8,[['产品名称','本期营业收入','本期营业成本','上期营业收入'],
                         ['合成甲业务','120000','105000','70000'],['合成乙业务','120000','80000','60000']])]
        if exception:
            source.append(dict(index=9,text=exception))
        return SimpleNamespace(issuer=self.owner,notes=[('notes.docx',source)])

    def test_definitions_are_local_to_the_account_and_axis(self):
        sources=self.notes()
        fields=limits.source_columns(sources,self.day)
        p=fields['notes.docx#docx/t/5/1/1']
        self.assertEqual((p.row,p.axis,p.value,p.unit),('合成对象甲','期末',6250,'元'))
        self.assertIn('2030年6月31日',p.definition)
        c=fields['notes.docx#docx/t/8/1/1']
        self.assertEqual((c.axis,c.definition,c.row),('本期','2030年1-6月','合成甲业务'))
        self.assertNotIn('notes.docx#docx/t/8/1/3',fields)
        other=self.notes('上表“本期”指2030年1-9月。')
        self.assertFalse(any('/8/' in r for r in limits.source_columns(other,self.day)))
        self.assertIn('notes.docx#docx/t/5/1/1',limits.source_columns(other,self.day))
        self.assertEqual(limits.source_columns(self.notes(wrong_owner=True),self.day),{})

    def test_reconciled_total_or_same_cash_for_another_member_cannot_date_a_subaccount(self):
        src=self.notes()
        fields=limits.source_columns(src,self.day)
        record=dict(end=self.day,path=('主营业务','合成甲业务'),field='毛利率',current=dict(refs=set(fields)))
        matched=limits.segment_fields(src,record)
        self.assertEqual({(f.row,f.value) for f in matched},{('合成甲业务',120000),('合成甲业务',105000)})
        self.assertFalse(any('上期' in f.column for f in matched))
        f=fields['notes.docx#docx/t/5/1/1']
        base=dict(source='formal.xlsx#xlsx/sheet/D5',value='6250',unit='元',issuer=self.owner,
                  scope='consolidated',period=self.day,period_kind='point',unique_column=True,
                  issuer_statement_evidence=['formal.xlsx#xlsx/sheet/A3'],topic='balance')
        facts=Facts([dict(base,key='预付款项')],self.owner)
        self.assertFalse(limits.independently_dated(facts,f,self.day))
        total=limits.Printed(f.rel,f.axis,f.definition,'预付款项',f.caption,'合计',f.column,Decimal(6250),'元',f.refs)
        self.assertFalse(limits.independently_dated(facts,total,self.day))
        from dataclasses import replace
        self.assertTrue(limits.independently_dated(facts,replace(total,caption='预付款项构成'),self.day))
        unrelated=dict(location='docx/p/12',old='历史记录。',expected='其他收入列示6,250.00元。')
        self.assertEqual(limits.printed_matches(unrelated,{},[f]),set())
        derived=dict(location='docx/p/12',old='历史记录。',expected='合成甲业务的毛利率由21.10%降至12.50%。')
        self.assertEqual(limits.printed_matches(derived,{},matched),matched)

    def test_comparative_columns_keep_their_own_calendar_across_merged_headings(self):
        periods={'本期':({'notes.docx#docx/p/2'},'2030年1-6月'),
                 '期末':({'notes.docx#docx/p/2'},'2030年6月31日')}
        for header in ('上年年末余额','上期期末余额','上年同期本期发生额','本期比较期间金额',
                       '上期期末与本期期末余额','比较期期末余额','年初至上年年末余额'):
            with self.subTest(header=header):
                matrix=block(8,[['客户','期末余额',header],['合成对象甲','351','818']])
                fields=dict(limits.table_prints('notes.docx',matrix,'预付款项','期末前五名',periods,{},'元',self.day))
                self.assertEqual(set(fields),{'notes.docx#docx/t/8/1/1'})
        matrix=block(8,[['客户','本年度','上年度','上年度','本期及上期','本期及上期'],
                        ['客户','期末余额','本期收入','期末余额','本期收入','上期收入'],
                        ['合成对象甲','351','100','818','210','107']])
        matrix['source_coords'][0]=[0,1,2,2,3,3]
        fields=dict(limits.table_prints('notes.docx',matrix,'应收款项','明细',periods,{},'元',self.day))
        self.assertEqual(set(fields),{'notes.docx#docx/t/8/2/1','notes.docx#docx/t/8/2/4'})

    def test_generic_subaccount_binding_uses_its_note_calendar_and_a_primary_witness_remains_current(self):
        from bondbuddy_file_authoring.direct_obligations_narrative import field_lookup,disclosure_text
        src=self.notes()
        fact=dict(source='notes.docx#docx/t/5/1/1',value='6250',unit='元',issuer=self.owner,scope='consolidated',
                  period=self.day,period_kind='point',unique_column=True,key='合成对象甲',topic='预付款项')
        slot=dict(label='合成对象甲',scope='consolidated',period=self.day,period_kind='point',topic='预付款项',
                  display_unit='元',precision_example='0.00',anchor_sources=['base#anchor'])
        index=Facts([fact],self.owner)
        index.component_shares=src
        binding,gap=field_lookup(index,slot)
        self.assertIsNone(binding)
        self.assertIn('6月31日',disclosure_text([],[gap]))
        self.assertIn('6,250.00元',disclosure_text([],[gap]))
        primary={**fact,'source':'book.xlsx#xlsx/sheet/D6','issuer_statement_evidence':['book.xlsx#xlsx/sheet/A3'],
                 'topic':'balance'}
        index=Facts([fact,primary],self.owner)
        index.component_shares=src
        binding,gap=field_lookup(index,{**slot,'topic':'balance'})
        self.assertIsNone(gap)
        self.assertEqual(binding['value'],'6250.00')

    def test_computed_amount_uses_its_operands_even_when_an_unrelated_row_equals_the_sum(self):
        source=self.notes()
        fields=limits.source_columns(source,self.day)
        first='notes.docx#docx/t/8/1/1'
        second='notes.docx#docx/t/8/2/1'
        calculation=dict(label='两个产品收入合计',yuan='240000',operands=[
            dict(source=first,yuan='120000'),dict(source=second,yuan='120000')])
        facts=Facts([],self.owner)
        expected={fields[first],fields[second]}
        self.assertEqual(limits.calculation_fields(calculation,fields,facts,self.day),expected)
        self.assertEqual(limits.calculation_fields({**calculation,'yuan':'239900'},fields,facts,self.day),set())
        duplicate={**calculation,'operands':[calculation['operands'][0]]*2}
        self.assertEqual(limits.calculation_fields(duplicate,fields,facts,self.day),set())

    def test_existing_local_disclosure_only_covers_its_own_cells_and_never_its_computed_uses(self):
        source=self.notes()
        fields=limits.source_columns(source,self.day)
        a='notes.docx#docx/t/8/1/1'
        b='notes.docx#docx/t/8/2/1'
        cost='notes.docx#docx/t/8/1/2'
        source.disclosed_note_period_fields={(self.day,n):{fields[a]} for n in (20,22)}
        source.blocks={n:dict(index=n,text=f'原段{n}') for n in (20,21,22)}
        source.para=lambda n:f'base.docx#docx/p/{n}'
        facts=Facts([],self.owner)
        facts.component_shares=source
        rows=[dict(status='ready',reason='note',expected='合成甲业务收入120,000.00元、成本105,000.00元，合成乙业务收入120,000.00元。',
                   location=f'docx/p/{n}',old=source.blocks[n]['text'],evidence=[a,b,cost]) for n in (20,21,22)]
        rows[0]['note_period_calculations']=[dict(label='另一处计算',yuan='120000',operands=[dict(source=a,yuan='120000')])]
        issued={}
        def capture(status,kind,loc,old,reason,**args):
            issued[loc]=args['new']
        builder=SimpleNamespace(facts=facts,targets={'consolidated':{self.day}},operations=[],obligations=rows,
                                knowledge=[dict(text='保留冲突的值、版本、时点和来源。',source='rule.md')],add=capture)
        limits.bind(builder,source.blocks)
        self.assertIn('另一处计算 120,000.00元',issued['docx/p/20'])
        for loc in ('docx/p/20','docx/p/22'):
            self.assertIn('合成乙业务',issued[loc])
            self.assertIn('合成甲业务／成本 105,000.00元',issued[loc])
            self.assertNotIn('合成甲业务／收入 120,000.00元',issued[loc])
        self.assertIn('合成甲业务／收入 120,000.00元',issued['docx/p/21'])
        self.assertIn('合成乙业务',issued['docx/p/21'])

    def test_enumerated_project_rows_are_bound_by_the_named_member_and_published_unit(self):
        source=self.notes()
        fields=limits.source_columns(source,self.day)
        grid=block(20,[['序号','项目名称','2030年9月末'],['1','合成甲业务','1.20']])
        entry=dict(location='docx/t/20/1/2',expected='12.00',old='1.20')
        matched=limits.printed_matches(entry,grid,set(fields.values()),'万元')
        self.assertEqual({(f.row,f.value) for f in matched},{('合成甲业务',120000)})

    def test_caption_and_paragraph_share_only_identical_physical_note_facts(self):
        source=self.notes()
        source.notes.append(('supplement.docx',source.notes[0][1]))
        fields=limits.source_columns(source,self.day)
        first=fields['notes.docx#docx/t/8/1/1']
        second=fields['notes.docx#docx/t/8/2/1']
        cost=fields['notes.docx#docx/t/8/1/2']
        other_file=fields['supplement.docx#docx/t/8/1/1']
        source.withheld_segment_periods={20:{first,second},21:{first,second},22:{first,cost},23:{first}}
        source.withheld_table_periods={20:{first,second,cost,other_file},21:{first},22:{first,second},24:{first}}
        source.blocks={n:dict(index=n,text=f'原段{n}') for n in range(20,25)}
        source.para=lambda n:f'base.docx#docx/p/{n}'
        facts=Facts([],self.owner)
        facts.component_shares=source
        emitted=[]
        builder=SimpleNamespace(facts=facts,targets={'consolidated':{self.day}},operations=[],obligations=[],
                                knowledge=[dict(text='保留冲突的值、版本、时点和来源。',source='rule.md')],
                                add=lambda status,kind,loc,old,reason,**kwargs:emitted.append((loc,kwargs)))
        limits.bind(builder,source.blocks)
        for index,wanted in ((20,{first,second,cost,other_file}),(21,{first,second}),(22,{first,cost,second}),
                             (23,{first}),(24,{first})):
            with self.subTest(index=index):
                here=[data for loc,data in emitted if loc==f'docx/p/{index}']
                for field in wanted:
                    reports=[d for d in here if set(field.refs)<=set(d['refs']) and limits.field_text(field) in d['new']]
                    self.assertEqual(len(reports),1,field)
                self.assertTrue(all(d['new']==d['extra']['gap_summary'] and d['extra']['disclosed_gap'] for d in here))
                if index==20:
                    self.assertEqual(len(here),2)

    def test_same_caption_keeps_a_derived_use_and_its_operand_witness_when_the_raw_field_is_repeated(self):
        source=self.notes()
        cells=limits.source_columns(source,self.day)
        ref='notes.docx#docx/t/8/1/1'
        raw=cells[ref]
        source.withheld_segment_periods={20:{raw}}
        source.withheld_table_periods={20:{raw,cells['notes.docx#docx/t/8/2/1']}}
        source.withheld_segment_calculations={(self.day,20,'p',raw.rel,raw.axis,raw.definition):
                                              {'合成业务毛利率为12.50%':{raw,cells['notes.docx#docx/t/8/1/2']}}}
        source.withheld_segment_periods[20].add(cells['notes.docx#docx/t/8/1/2'])
        source.blocks={20:dict(index=20,text='原段')}
        source.para=lambda n:f'base.docx#docx/p/{n}'
        facts=Facts([],self.owner)
        facts.component_shares=source
        emitted=[]
        builder=SimpleNamespace(facts=facts,targets={'consolidated':{self.day}},operations=[],obligations=[],
                                knowledge=[dict(text='保留冲突的值、版本、时点和来源。',source='rule.md')],
                                add=lambda *args,**data:emitted.append(data))
        limits.bind(builder,source.blocks)
        self.assertEqual(sum(limits.field_text(raw) in d['new'] for d in emitted),1)
        derived,=[d for d in emitted if '按附注自身口径暂算，合成业务毛利率为12.50%' in d['new']]
        self.assertTrue(set(raw.refs)<=set(derived['refs']))
        self.assertIn('仍待核实',derived['extra']['gap_summary'])

    def test_local_period_warning_only_covers_its_own_obligation(self):
        source=self.notes()
        source.blocks={20:dict(index=20,text='原段')}
        source.para=lambda n:f'base.docx#docx/p/{n}'
        facts=Facts([],self.owner)
        facts.component_shares=source
        one='notes.docx#docx/t/8/1/1'
        two='notes.docx#docx/t/8/2/1'
        base=dict(status='ready',reason='note',expected='两项均为120,000.00元。',old='原段',location='docx/p/20')
        first=dict(base,evidence=[one,two],note_period_usage=[one,two],note_period_disclosed=[one,two])
        second=dict(base,evidence=[one],note_period_usage=[one])
        issued=[]
        builder=SimpleNamespace(facts=facts,targets={'consolidated':{self.day}},operations=[],obligations=[first,second],
                                knowledge=[dict(text='保留冲突的值、版本、时点和来源。',source='rule.md')],
                                add=lambda *args,**kwargs:issued.append(kwargs['new']))
        limits.bind(builder,source.blocks)
        self.assertEqual(len(issued),1)
        self.assertIn('合成甲业务',issued[0])
        self.assertNotIn('合成乙业务',issued[0])
