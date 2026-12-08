import unittest
from scripts.eval.evidence.build import assess_changes
from scripts.eval.evidence.number_support import build_numeric_context


class ScoreChangeTests(unittest.TestCase):
    def test_scored_changes_use_output_value_locator_and_soft_mismatch_flag(self):
        from test_number_support import document, fact
        source = fact('货币资金','2','synthetic-sheet!B2',unit='CNY',material_sha256='0'*64)
        ctx = build_numeric_context([source])
        loc = document(self.addCleanup,ctx,'output','货币资金','2元','合并','2024年12月31日')
        item = {'id':'item','dimension':'number','kind':'table_cell','expect':'change'}
        changed = {**item, 'actual':'changed','state':'covered','soft_value_mismatch':True,
                   'detail':{'old':{'value':'1','unit':'CNY'},'new':{'value':'2','unit':'CNY'}},
                   'locator':loc}
        result = assess_changes([changed], [], {item['id']:item}, ctx, {})
        self.assertEqual('B1', result[0]['class'])
        self.assertEqual(changed['locator'], result[0]['output_locator'])

    def test_financial_deletion_table_and_cell_remain_traceable(self):
        base = {'part':'document','table':3}
        num = dict(id='num',dimension='number',kind='table_cell',expect='retain',actual='deleted',state='extra_change',
                   old_locator={**base,'row':2,'cell':1},detail={'old':{'unit':'CNY_10K','value':'2'},'new':None})
        table = dict(id='tab', dimension='structure',kind='table',expect='retain',actual='deleted',state='extra_change',
                     old_locator=base,detail={'old':{'nonempty':True},'new':None})
        outcomes = assess_changes([num, table], [], {}, build_numeric_context([]), {})
        self.assertEqual(['B4','B4'], [x['class'] for x in outcomes])
        self.assertTrue(all(x['old_locator'] and x['evidence']['deletion_observation'] for x in outcomes))
