"""Draft: immutable blank/dash/zero remain distinct after header-only rotations.
Origin: genuine D missing baseline corrections include original nonnumeric states;
original-retention currently accepts only decimal baseline values.
"""
import copy,unittest
from decimal import Decimal
from financial_checker.test_header_only_rotation import fixture,AUTHOR
from financial_checker.fixtures import TRANSFORMS
from bondbuddy_file_authoring import direct_financial_preservation as p
from bondbuddy_file_authoring.word_patch import q,paragraph_text,serialized
from bondbuddy_file_authoring.check import resolve_revisions,signature


class OriginalStateRetentionTests(unittest.TestCase):
    def test_blank_dash_and_zero_four_outcomes_all_transformations(self):
        for transform in TRANSFORMS:
            for literal in ('','—','0'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,literal=literal,case=case):
                        x,reader,amount,prior,original=fixture(case,transform);numeric=0 if transform=='columns' else 1
                        for root in (original,x.original._element):
                            cell=root.find(q('body')).find(q('tbl')).findall(q('tr'))[1].findall(q('tc'))[numeric]
                            nodes=list(cell.iter(q('t')));self.assertEqual(len(nodes),1);nodes[0].text=literal
                        reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);proposals=p.prepare(before,trial,reader,AUTHOR);body=trial.find(q('body'));bi=next(i for i,n in enumerate(body) if n.tag==q('tbl'));cell=body[bi].findall(q('tr'))[1].findall(q('tc'))[2];text=paragraph_text(cell.find(q('p')))
                        if case=='correct' or case=='ambiguous' and literal in ('','—'):
                            # Both conflicting raw sources are numeric. They
                            # cannot authorize selecting an amount or clearing
                            # it back to an old missing-value state.
                            self.assertFalse(proposals);self.assertEqual(Decimal(text.replace(',','')),prior)
                        else:
                            self.assertTrue(proposals);self.assertEqual(text,literal);passed,reason,_=reader.check(before,trial,{bi});self.assertTrue(passed,reason);self.assertEqual(reason,'independent_original_restored_pending')
                        self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))
                        self.assertFalse(p.prepare(trial,copy.deepcopy(trial),reader,AUTHOR))

    def test_original_states_with_direct_tracked_amount_replacements(self):
        from financial_checker.test_statement_item_identity import probe
        from financial_checker.raw_sources import from_fixture
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        from bondbuddy_file_authoring.word_patch import Patcher
        from docx.table import Table
        for transform in TRANSFORMS:
            for literal in ('','—','0'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,literal=literal,case=case):
                        x,col,_,amount,_=probe('balance',transform,'correct');x.original.tables[0].cell(1,col).text=literal
                        if case in ('update','missing'):x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
                        else:
                            x.source.tables[0].cell(1,col).text=str(amount*2)
                            if case=='ambiguous':
                                clone=copy.deepcopy(x.source.tables[0]._tbl);x.source.add_paragraph(x.source.paragraphs[-1].text)._p.addnext(clone);Table(clone,x.source._body).cell(1,col).text=str(amount*3)
                        original=copy.deepcopy(x.original._element);node=x.original.tables[0].cell(1,col).paragraphs[0]._p;Patcher(x.original._element,True,AUTHOR).patch(node,paragraph_text(node),str(amount*2));src=from_fixture(x);reader=OriginalReviewer(src['materials'],src['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);proposals=p.prepare(before,trial,reader,AUTHOR);body=trial.find(q('body'));bi=next(i for i,n in enumerate(body) if n.tag==q('tbl'));text=paragraph_text(body[bi].findall(q('tr'))[1].findall(q('tc'))[col].find(q('p')))
                        if case=='correct' or case=='ambiguous' and literal in ('','—'):self.assertFalse(proposals);self.assertEqual(Decimal(text.replace(',','')),amount*2)
                        else:self.assertTrue(proposals);self.assertEqual(text,literal);self.assertEqual(reader.check(before,trial,{bi})[:2],(True,'independent_original_restored_pending'))
                        self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original));self.assertFalse(p.prepare(trial,copy.deepcopy(trial),reader,AUTHOR))

    def test_a_restored_blank_or_dash_cannot_certify_a_different_state_or_glyph(self):
        from lxml import etree as E
        for original_literal,wrong in (('', '—'),('—',''),('—','–'),('', '0'),('—','0')):
            with self.subTest(original=original_literal,wrong=wrong):
                x,reader,_,_,original=fixture('missing');column=1
                for root in (original,x.original._element):
                    cell=root.find(q('body')).find(q('tbl')).findall(q('tr'))[1].findall(q('tc'))[column]
                    next(cell.iter(q('t'))).text=original_literal
                reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
                self.assertTrue(p.prepare(before,trial,reader,AUTHOR))
                body=trial.find(q('body'));bi=next(i for i,n in enumerate(body) if n.tag==q('tbl'));cell=body[bi].findall(q('tr'))[1].findall(q('tc'))[2];node=cell.find(q('p'))
                accepted=list(node.iter(q('t')))
                for t in accepted:t.text=''
                if accepted:accepted[0].text=wrong
                else:
                    ins=E.SubElement(node,q('ins'),{q('author'):AUTHOR,q('id'):'1'});E.SubElement(E.SubElement(ins,q('r')),q('t')).text=wrong
                self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))
                observations=reader.observations(trial,baseline_periods=reader.baseline_periods,include_empty=True,original_units=reader.original_units)
                record=next(r for r in observations if r['kind']=='cell' and r['block']==bi and r['row']==1 and r['cell']==2)
                self.assertFalse(p.restored_record(record,before,trial,reader))
                self.assertFalse(reader.check(before,trial,{bi})[0])

    def test_raw_source_contradiction_does_not_authorize_restoring_an_old_state(self):
        from financial_checker.test_statement_item_identity import probe
        from financial_checker.raw_sources import from_fixture
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        from bondbuddy_file_authoring.word_patch import Patcher
        for transform in TRANSFORMS:
            for literal in ('','—'):
                for source_case in ('numeric','other_state'):
                    with self.subTest(transform=transform,literal=literal,source_case=source_case):
                        x,col,_,amount,_=probe('balance',transform,'correct');x.original.tables[0].cell(1,col).text=literal
                        if source_case=='other_state':x.source.tables[0].cell(1,col).text='—' if not literal else ''
                        original=copy.deepcopy(x.original._element);node=x.original.tables[0].cell(1,col).paragraphs[0]._p
                        Patcher(x.original._element,True,AUTHOR).patch(node,paragraph_text(node),str(amount*2))
                        sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original)
                        before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
                        self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))
                        self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))

    def test_original_empty_state_requires_confirmed_account_and_population(self):
        from financial_checker.test_statement_item_identity import probe
        from financial_checker.raw_sources import from_fixture
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        from bondbuddy_file_authoring.word_patch import Patcher
        for transform in TRANSFORMS:
            for literal in ('','—'):
                for mode in ('unknown_account','conflicting_scope'):
                    with self.subTest(transform=transform,literal=literal,mode=mode):
                        x,col,_,amount,_=probe('balance',transform,'correct');x.original.tables[0].cell(1,col).text=literal
                        if mode=='unknown_account':x.original.tables[0].cell(1,1-col).text='尚未确定口径的分类项目'
                        else:
                            caption=x.original.tables[0]._tbl.getprevious()
                            for text in caption.iter(q('t')):text.text=(text.text or '').replace('合并','合并及母公司')
                            self.assertIn('合并及母公司',paragraph_text(caption))
                        original=copy.deepcopy(x.original._element);node=x.original.tables[0].cell(1,col).paragraphs[0]._p
                        Patcher(x.original._element,True,AUTHOR).patch(node,paragraph_text(node),str(amount*2))
                        sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original)
                        records=[r for r in reader.retention_records if r.get('source_state')];self.assertTrue(records)
                        if mode=='unknown_account':self.assertTrue(all(r['key'] is None for r in records))
                        before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
                        self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))
                        self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))

    def test_arbitrary_text_is_not_a_blank_dash_or_numeric_original(self):
        x,reader,_,_,original=fixture('missing')
        for root in (original,x.original._element):
            cell=root.find(q('body')).find(q('tbl')).findall(q('tr'))[1].findall(q('tc'))[1]
            next(cell.iter(q('t'))).text='合成资料说明'
        reader.bind_original(original);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before)
        self.assertFalse(p.prepare(before,trial,reader,AUTHOR));self.assertEqual(serialized(before),serialized(trial))

if __name__=='__main__':unittest.main()
