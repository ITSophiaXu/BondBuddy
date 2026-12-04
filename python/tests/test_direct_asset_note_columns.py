import unittest
from unittest.mock import patch
from decimal import Decimal
from bondbuddy_file_authoring import direct_note_carrying_schedules as schedules
from bondbuddy_file_authoring.direct_component_note import AmbiguousNote


def block(index,rows):
    return dict(index=index,rows=rows,coords=[list(range(len(r))) for r in rows],source_coords=[list(range(len(r))) for r in rows])


class AssetNoteColumns(unittest.TestCase):
    def test_inventory_uses_carrying_values_at_both_comparators(self):
        table=lambda i,stamp,data: block(i,[['项目',stamp,'',''],['','账面余额','跌价准备','账面价值'],*data])
        blocks=[dict(index=0,text='（二）存货'),dict(index=1,text='1、存货分类'),
                table(2,'期末余额',[['原材料','90','20','70'],['库存商品','50','','50'],['合计','140','20','120']]),
                dict(index=3,text='（续上表）'),
                table(4,'年初余额',[['原材料','80','20','60'],['库存商品','40','','40'],['合计','120','20','100']])]
        def proof():
            return schedules.carrying_members('note.docx',blocks,0,'合成主体有限公司','存货','2037-09-30',
                                              Decimal(120),Decimal(100))
        with patch.object(schedules,'note_item_authority',return_value=(Decimal(1),[0])):
            values,refs=proof()
            self.assertEqual(values['原材料'],Decimal(70))
            self.assertIn('note.docx#docx/t/4/4/3',refs)
            blocks[-1]['rows'][-1][-1]='101'
            with self.assertRaises(AmbiguousNote):
                proof()

    def test_net_of_impairment_is_distinct_from_depreciated_cost(self):
        tables=[dict(index=0,text='（三）固定资产'),
                block(1,[['类别','年初余额','期末余额'],['一、固定资产原值合计','80','120'],
                         ['机器设备','80','120'],['二、固定资产折旧合计','10','20'],['机器设备','10','20'],
                         ['三、固定资产账面净值','70','100'],['机器设备','70','100']]),
                dict(index=2,text='续表：'),block(3,[['类别','年初余额','期末余额'],
                         ['四、固定资产减值准备合计','5','10'],['机器设备','5','10'],
                         ['五、固定资产账面价值','65','90'],['机器设备','65','90']])]
        with patch.object(schedules,'note_item_authority',return_value=(Decimal(1),[0])):
            values,refs=schedules.carrying_members('note.docx',tables,0,'合成主体有限公司','固定资产','2037-09-30',
                                                   Decimal(90),Decimal(65))
            self.assertEqual(values,{'机器设备':Decimal(90)})
            self.assertIn('note.docx#docx/t/3/4/2',refs)
