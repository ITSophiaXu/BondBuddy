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
