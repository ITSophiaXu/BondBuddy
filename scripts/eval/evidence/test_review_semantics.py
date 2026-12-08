import json
from pathlib import Path
import tempfile
import unittest

from scripts.eval.evidence.build import formula_definitions, output_summary, assess_changes
from scripts.eval.evidence.number_support import build_numeric_context


class ReviewSemanticsTests(unittest.TestCase):
    def test_not_measured_zero_and_unassessed_are_distinct(self):
        not_measured = output_summary(None)
        self.assertFalse(not_measured['assessed'])
        self.assertIsNone(not_measured['counts'])
        zero = output_summary([])
        self.assertTrue(zero['assessed'])
        self.assertEqual({'B1':0,'B2':0,'B3':0,'B4':0,'B5':0}, zero['counts'])
        partial = output_summary([{'class':'unassessed'}, {'class':'B5'}])
        self.assertEqual(partial['counts']['B5'], 1)
        self.assertEqual(partial['unassessed'], 1)

    def test_formula_definitions_bind_the_case_material_and_reviewed_definition(self):
        with tempfile.TemporaryDirectory() as loc:
            file = Path(loc)/'evidence-formulas.json'
            job = {'case_id':'synthetic','expected_sha256':'expect','source_directory':loc,
                   'materials':[{'sha256':'a'*64}]}
            self.assertEqual(formula_definitions(job), ([],None))
            rule = {'label':'margin','op':'share','inputs':[{'label':'first'},{'label':'second'}],
                    'definition':{'material_sha256':'a'*64,'location':'sheet!A1'}}
            config = {'case_id':'synthetic','expected_sha256':'expect','rules':[rule]}
            file.write_text(json.dumps(config))
            self.assertEqual(formula_definitions(job)[0], [rule])
            config['rules'][0]['definition']['material_sha256'] = 'b'*64
            file.write_text(json.dumps(config))
            with self.assertRaises(ValueError):
                formula_definitions(job)

    def test_native_table_shape_needs_a_required_financial_cell(self):
        loc = {'part':'document','table':3}
        num = dict(id='num',dimension='number',kind='table_cell',expect='retain',actual='deleted',state='extra_change',
                   old_locator={**loc,'row':2,'cell':1}, detail={'old':{'value':'2','unit':'CNY'},'new':None})
        table = dict(id='table',dimension='structure',kind='table_shape',expect='retain',actual='deleted',state='extra_change',
                     old_locator=loc,detail={'old':{'nonempty':True},'new':None})
        other = dict(table, id='signature',old_locator={'part':'document','table':4})
        row = dict(table, id='row', kind='table_row',old_locator={**loc,'row':2})
        outcomes = assess_changes([num,table,other,row],[],{},build_numeric_context([]),{})
        self.assertEqual([('num','B4'),('table','B4'),('row','B4')],[(r['item_id'],r['class']) for r in outcomes])
