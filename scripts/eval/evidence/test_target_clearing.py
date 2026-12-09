import unittest

from scripts.eval.evidence.build import cleared_amount


class TargetClearingTests(unittest.TestCase):
    def result(self, original_word, old_name, new_name, other_value='', project_names=None):
        old = {'part':'main','table':4,'row':1,'cell':2}
        new = {**old, 'table':5}
        alt = {**new,'cell':3}
        def node(name, loc, text, more=None, project=None):
            cells = [{'locator':{**loc, 'cell':0},'text':name}]
            if project:
                cells.append({'locator':{**loc, 'cell':1},'text':project})
            cells.append({'locator':loc,'text':text})
            if more: cells.append({'locator':alt,'text':more})
            return ({'unit':'CNY'}, {'label':name, 'cells':cells}, {'unit':'CNY'}, '')
        old_project, new_project = project_names or (None,None)
        original = node(old_name,old,original_word,project=old_project)
        output = node(new_name,new,'',other_value,project=new_project)
        ctx = {'original_doc':{tuple(old.values()):original},
               'output_doc':{tuple(new.values()):output,tuple(alt.values()):output}}
        request={'old_locator':old,'output_locator':new,'observation':{}}
        return cleared_amount(request,{'value':'2','unit':'CNY'},ctx)

    def test_confirmed_original_literal_and_account_can_support_a_financial_deletion(self):
        self.assertEqual(self.result('2元','应付账款','应付账款')['class'],'B4')

    def test_dash_relabelled_row_and_same_row_relocated_amount_go_to_review(self):
        for inputs in [('-','应付账款','应付账款'),('2元','应付账款','应收账款'),('2元','合计','合计','2元')]:
            with self.subTest(inputs=inputs):
                self.assertEqual(self.result(*inputs)['class'],'unassessed')

    def test_equal_serial_number_cannot_substitute_for_project_identity(self):
        changed = self.result('2元','1','1',project_names=('工程甲','工程乙'))
        self.assertEqual(changed['class'],'unassessed')
        same = self.result('2元','1','1',project_names=('工程甲','工程甲'))
        self.assertEqual(same['class'],'B4')
        numbered_only = self.result('2元','1','1')
        self.assertEqual(numbered_only['class'],'unassessed')
