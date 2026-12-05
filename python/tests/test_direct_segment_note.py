import unittest
from decimal import Decimal

from bondbuddy_file_authoring.direct_component_note import AmbiguousNote
from test_direct_asset_note_columns import block


class SegmentSchedules(unittest.TestCase):
    def setUp(self):
        from bondbuddy_file_authoring import direct_segment_note as segments
        self.module=segments
        self.headers=['项目','本期金额收入','本期金额成本','上期金额收入','上期金额成本']
        self.parent=block(2,[self.headers,['主营业务','80','48','70','42'],['其他业务','20','15','10','9'],
                             ['合计','100','63','80','51']])
        self.child=block(4,[['产品名称',*self.headers[1:]],['零售','50','30','40','24'],
                            ['批发','30','18','30','18'],['未披露','','','',''],['合计','80','48','70','42']])

    def table(self,table):
        return self.module.read_table('note.docx',table,Decimal(1),set())

    def test_definitions_and_share_denominators_follow_each_original_row(self):
        groups,totals=self.table(self.parent)
        children,child_total=self.table(self.child)
        self.assertEqual(totals,tuple(map(Decimal,(100,63,80,51))))
        self.assertEqual(child_total,groups['主营业务'])
        bindings=self.module.row_bindings(['主营业务','其中：零售','批发','未披露','其他业务','零售'],groups,{'主营业务':children})
        self.assertEqual([parent for _,parent in bindings],[None,0,0,0,None,None])
        self.assertEqual([value for value,_ in bindings],
            [groups['主营业务'],children['零售'],children['批发'],children['未披露'],groups['其他业务'],None])
        self.assertEqual(self.module.value_for(children['零售'],'营业毛利润及毛利率','amount',100),20)
        self.assertEqual(self.module.value_for(children['零售'],'营业毛利润及毛利率','margin',100),40)
        self.assertEqual(self.module.value_for(groups['其他业务'],'营业成本','share',63),Decimal(15)*100/63)
        self.assertIsNone(self.module.value_for(children['未披露'],'营业收入','amount',100))

    def test_prior_or_duplicate_axes_and_incomplete_rows_reject(self):
        for rows in [
                [self.headers,['甲','3','2','5','3'],['合计','3','2','4','3']],
                [[*self.headers[:-1],self.headers[1]],['甲','3','2','5','3'],['合计','3','2','5','3']],
                [self.headers,[],['合计','3','2','5','3']],
                [self.headers,['甲','3','2','5','3'],['甲','3','2','5','3'],['合计','6','4','10','6']]]:
            with self.subTest(rows=rows),self.assertRaises(AmbiguousNote):
                self.table(block(8,rows))

    def test_only_one_blank_current_product_is_proved_by_an_independently_controlled_parent(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        source=SimpleNamespace(issuer='合成公司')
        def proof(details,scale=Decimal(1),main=None,tail=''):
            reference=set()
            blocks=[dict(index=1,text='（一）营业收入及营业成本'),main or self.parent,
                    dict(index=3,text='主营业务收入及成本（分产品）'),details]
            if tail:blocks.append(dict(index=5,text=tail))
            with patch.object(self.module,'note_item_authority',return_value=(scale,[])), \
                 patch.object(self.module,'section_controls',return_value=tuple(Decimal(v)*scale for v in (100,63,80,51))):
                return self.module.read_section('notes.docx',blocks,0,'营业收入及营业成本',source,'2030-09-30',reference)[1]['主营业务']
        head=self.child['rows'][0]
        rows=[head,['零售','50','30','35','22'],['批发','30','18','30','17'],
              ['其他产品','','','5','3'],['合计','80','48','70','42']]
        exact=lambda rows: [rows[0],*[[row[0],*[f'{Decimal(value):.2f}' if value else '' for value in row[1:]]] for row in rows[1:]]]
        fine_parent=block(2,exact(self.parent['rows']))
        product=proof(block(4,exact(rows)),main=fine_parent)['其他产品']
        for tail in ('本表为2030年1-6月的金额。','上表数据按担保人口径列报。'):
            with self.subTest(tail=tail):
                self.assertEqual(proof(block(4,exact(rows)),main=fine_parent,tail=tail),{})
        for tail in ('上表空白代表不适用。','本表空白表示未单独列示。'):
            with self.subTest(tail=tail):
                current=proof(block(4,exact(rows)),main=fine_parent,tail=tail)
                self.assertEqual(current['其他产品'][:2],(None,None))
                self.assertEqual(current['零售'][:2],(50,30))
        current=proof(block(4,exact(rows)),main=fine_parent,tail='本表空白表示本期金额为零。')
        self.assertEqual(current['其他产品'][:2],(0,0))
        self.assertEqual(product,(0,0,5,3))
        self.assertEqual(self.module.value_for(product,'营业毛利润及毛利率','amount',100),0)
        self.assertEqual(self.module.value_for(product,'营业收入','share',100),0)
        self.assertIsNone(self.module.value_for(product,'营业毛利润及毛利率','margin',100))
        rounded=[[row[0],*[f'{Decimal(v):.1f}' if v else '' for v in row[1:]]] for row in rows[1:]]
        self.assertEqual(proof(block(4,[head,*rounded]),scale=Decimal(10000))['其他产品'][:2],(None,None))
        negative=exact(rows)
        negative[1][1],negative[2][1]='-1.00','81.00'
        self.assertIsNone(proof(block(4,negative),main=fine_parent)['其他产品'][0])
        rows.insert(-1,['另一产品','','','0','0'])
        self.assertEqual(proof(block(4,exact(rows)),main=fine_parent)['其他产品'][:2],(None,None))
        with self.assertRaises(AmbiguousNote):
            proof(block(4,[*rows[:-1],['合计','81','48','70','42']]))

    def test_zero_amount_with_suppressed_share_does_not_decide_the_denominator(self):
        from bondbuddy_file_authoring.direct_statement_schedules import share_denominator
        rows=[['主营业务','80','','40',''],['其他','0.00','','8','10.00'],['合计','100','','80','']]
        dates={'2030-06-30':{'amount':1,'share':2},'2029-12-31':{'amount':3,'share':4}}
        self.assertEqual(share_denominator(rows,1,[0,2],dates),2)
        rows[1][1]='1.00'
        self.assertIsNone(share_denominator(rows,1,[0,2],dates))

    def test_conflicting_product_column_cannot_date_a_zero_or_its_margin(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        day='2030-09-30'
        issuer='合成西海实业有限公司'
        def verify(current,definition,local=None):
            source=[dict(index=0,text=issuer+'2030年1-9月财务报表附注'),
                    dict(index=1,text='三、合并财务报表项目附注'),
                    dict(index=2,text='除另有指明者外，“本期”指'+definition+'，“上期”指2029年1-6月，单位：元。'),
                    dict(index=3,text='（一）营业收入及营业成本'),
                    block(4,[self.headers,['主营业务','80.00','48.00','70.00','42.00'],
                             ['其他业务','20.00','15.00','10.00','9.00'],['合计','100.00','63.00','80.00','51.00']]),
                    dict(index=5,text='主营业务收入及成本（分产品）'),
                    block(6,[['产品名称',*self.headers[1:]],['零售','80.00','48.00','65.00','38.00'],
                             ['出口',current,'','5.00','4.00'],['合计','80.00','48.00','70.00','42.00']])]
            if local:
                source.append(dict(index=7,text=local))
            sources=SimpleNamespace(notes=[('notes.docx',source)],issuer=issuer)
            with patch.object(self.module,'section_controls',return_value=(100,63,80,51)):
                rows,refs=self.module.verified_rows(sources,day,['主营业务','其中：零售','出口'])
            self.assertTrue(refs)
            self.assertEqual(rows[1][0][:2],(80,48))
            return rows[2][0]
        for raw in ('','0.00'):
            with self.subTest(raw=raw):
                self.assertEqual(verify(raw,'2030年1-6月')[:2],(None,None))
        self.assertEqual(verify('','2030年1-6月','本表空白代表本期金额为零。')[:2],(None,None))
        self.assertEqual(verify('','2030年1-9月')[:2],(0,0))
        self.assertEqual(verify('','2030年1-6月','上表“本期”指2030年1-9月。')[:2],(0,0))

    def test_unqualified_member_and_foreign_child_cannot_inherit_a_matching_name(self):
        groups,_=self.table(self.parent)
        children,_=self.table(self.child)
        bindings=self.module.row_bindings(['主营业务','零售','其他业务','其中：批发','零售'],groups,{'主营业务':children})
        self.assertEqual([v for v,_ in bindings],[groups['主营业务'],None,groups['其他业务'],None,None])

    def test_share_denominator_requires_all_published_periods_to_agree(self):
        from bondbuddy_file_authoring.direct_statement_schedules import share_denominator
        rows=[['主营业务',80,80,40,50],['其中:零售',40,50,12,30],['其他业务',20,20,40,50],['合计',100,100,80,100]]
        dates={'2030-06-30':{'amount':1,'share':2},'2029-12-31':{'amount':3,'share':4}}
        self.assertEqual(share_denominator(rows,1,[0,3],dates),0)
        rows[1][4]=15
        self.assertIsNone(share_denominator(rows,1,[0,3],dates))
        rows[1][2]=40
        self.assertEqual(share_denominator(rows,1,[0,3],dates),3)
