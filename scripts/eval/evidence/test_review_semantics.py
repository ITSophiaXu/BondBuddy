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

    def test_cleared_required_amount_needs_two_locations_and_a_physically_blank_cell(self):
        from test_number_support import document
        ctx = build_numeric_context([])
        loc = document(self.addCleanup,ctx,'output','货币资金','','合并','2024年12月31日')
        old = document(self.addCleanup,ctx,'original','货币资金','2元','合并','2024年12月31日',shifted=True)
        detail = {'old':{'value':'2','unit':'CNY'},'new':{'blank':True}}
        retain = dict(id='retain',dimension='number',kind='table_cell',expect='retain',actual='changed',
                      raw_state='extra_change',state='retained',ignored=True,detail=detail,old_locator=old,locator=loc)
        change = dict(retain,id='change',expect='change',state='missed',raw_state='missed',ignored=False)
        absent = dict(change,id='insert',expect='insert',old_locator=None,detail={'old':None,'new':{'blank':True}})
        results = assess_changes([retain,change,absent],[],{},ctx,{})
        self.assertEqual([(r['item_id'],r['class']) for r in results],[('retain','B4'),('change','B4')])
        self.assertTrue(results[0]['scored_observation']['ignored'])
        self.assertEqual(results[0]['scored_observation']['raw_state'],'extra_change')
        self.assertEqual(results[1]['evidence']['deletion_observation']['actual'],'changed')
        self.assertEqual(results[1]['evidence']['old_locator'],old)
        self.assertEqual(results[1]['evidence']['new_locator'],loc)
        document(self.addCleanup,ctx,'output','货币资金','0元','合并','2024年12月31日')
        self.assertEqual(assess_changes([change],[],{},ctx,{})[0]['class'],'unassessed')

    def test_human_equivalence_keeps_the_raw_source_question_visible(self):
        from test_number_support import document, fact
        ctx = build_numeric_context([fact('货币资金','2','synthetic!B2',unit='CNY',material_sha256='0'*64)])
        loc = document(self.addCleanup,ctx,'output','货币资金','2元','合并','2024年12月31日')
        record = dict(id='item',dimension='number',kind='table_cell',expect='change',actual='changed',
                      state='changed_ok',raw_state='changed_wrong',ignored=True,locator=loc,
                      detail={'old':{'value':'1','unit':'CNY'},'new':{'value':'2','unit':'CNY','decimal_places':0}})
        result = assess_changes([record],[],{},ctx,{})
        self.assertEqual([r['class'] for r in result],['B1'])
        self.assertEqual(result[0]['scored_observation']['state'],'changed_ok')


    def test_numeric_identifiers_are_outside_financial_deletion_scope(self):
        loc = {'part':'main','table':3,'row':1,'cell':1}
        record = dict(id='address-data',dimension='number',kind='table_cell',expect='retain',actual='deleted',
                      state='extra_change',raw_state='extra_change',old_locator=loc,locator=None,
                      anchor={'row_label':'邮政编码'},detail={'old':{'value':'123456','unit':None},'new':None})
        self.assertEqual(assess_changes([record],[],{},build_numeric_context([]),{}),[])

    def test_effective_expectation_governs_if_a_deleted_amount_was_required(self):
        loc = {'part':'main','table':3,'row':1,'cell':1}
        item = dict(id='item',dimension='number',kind='table_cell',expect='retain')
        scored = dict(item,expect='delete',actual='deleted',state='changed_ok',raw_state='changed_ok',erratum=2,
                      old_locator=loc,locator=None,detail={'old':{'unit':'CNY','value':'2'},'new':None})
        self.assertEqual(assess_changes([scored],[],{'item':item},build_numeric_context([]),{}),[])
