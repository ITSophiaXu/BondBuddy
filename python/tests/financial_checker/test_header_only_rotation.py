"""Tests-first C17: unsupported header-only rotations retain old facts, pending.
Origin: genuine D model changes period headers while numeric cells have no wrappers.
"""
import copy,unittest,unicodedata
from decimal import Decimal
from io import BytesIO
from financial_checker.test_statement_item_identity import probe
from financial_checker.raw_sources import from_fixture
from bondbuddy_file_authoring import direct_financial_preservation as preservation
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from bondbuddy_file_authoring.word_patch import q,Patcher,paragraph_text,serialized
from bondbuddy_file_authoring.check import resolve_revisions,signature
AUTHOR='Synthetic period rotation'


def fixture(case='update',transform='identity'):
    x,col,name,amount,_=probe('balance',transform,'correct');table=x.original.tables[0];table.add_column(table.columns[-1].width)
    end=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4]);header=unicodedata.normalize('NFKC',table.cell(0,1).text);table.cell(0,2).text=header.replace(str(year),str(year-1));prior=(amount/3).quantize(Decimal('.01'));table.cell(1,2).text=str(prior)
    if case in ('update','missing'):x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
    elif case=='correct':x.source.tables[0].cell(1,1).text=str(prior)
    else:
        from docx.table import Table
        duplicate=copy.deepcopy(x.source.tables[0]._tbl);x.source.add_paragraph(x.source.paragraphs[-1].text)._p.addnext(duplicate);Table(duplicate,x.source._body).cell(1,1).text=str(amount*2)
    original=copy.deepcopy(x.original._element);patcher=Patcher(x.original._element,True,AUTHOR)
    for c,old_y,new_y in ((1,year,year+1),(2,year-1,year)):
        node=table.cell(0,c).paragraphs[0]._p;old=paragraph_text(node);patcher.patch(node,old,unicodedata.normalize('NFKC',old).replace(str(old_y),str(new_y)))
    sources=from_fixture(x);reader=OriginalReviewer(sources['materials'],sources['issuer_name'],x.data.get('source_reporting_periods',[]));reader.bind_original(original);reader.retention_author=AUTHOR
    return x,reader,amount,prior,original


class HeaderOnlyRotationTests(unittest.TestCase):
    def test_header_only_model_rotation_four_outcomes_and_transformations(self):
        for transform in ('identity','rename','scale','half','unit','precision','ordinal','width'):
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,reader,amount,prior,original=fixture(case,transform);before=copy.deepcopy(x.original._element);trial=copy.deepcopy(before);proposals=preservation.prepare(before,trial,reader,AUTHOR);body=trial.find(q('body'));bi=next(i for i,n in enumerate(body) if n.tag==q('tbl'));cell=body[bi].findall(q('tr'))[1].findall(q('tc'))[2];current=Decimal(paragraph_text(cell.find(q('p'))).replace(',',''))
                    if case=='correct':self.assertFalse(proposals);self.assertEqual(current,prior)
                    else:
                        self.assertTrue(proposals);self.assertEqual(current,amount);passed,reason,_=reader.check(before,trial,{bi});self.assertTrue(passed,reason);self.assertEqual(reason,'independent_original_restored_pending')
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(trial),False,AUTHOR)),signature(original))
                    unchanged=serialized(trial);self.assertFalse(preservation.prepare(trial,copy.deepcopy(trial),reader,AUTHOR));self.assertEqual(unchanged,serialized(trial))

    def test_unchanged_untracked_other_author_or_ambiguous_header_never_grants_write(self):
        for mode in ('untracked','other_author','duplicate_period','unrelated_revision','no_original'):
            with self.subTest(mode=mode):
                x,reader,amount,prior,original=fixture();root=x.original._element;table=x.original.tables[0]
                if mode=='untracked':table.cell(1,1).text=str(amount*7)
                elif mode=='other_author':
                    for n in table.rows[0]._tr.iter():
                        if n.tag in (q('ins'),q('del')):n.set(q('author'),'Another synthetic author')
                elif mode=='duplicate_period':
                    node=table.cell(0,1).paragraphs[0]._p;text=paragraph_text(table.cell(0,2).paragraphs[0]._p);restored=resolve_revisions(copy.deepcopy(node),False,AUTHOR);Patcher(root,True,AUTHOR).patch(restored,paragraph_text(restored),text);node.getparent().replace(node,restored)
                elif mode=='no_original':reader.retention_original=None
                else:
                    resolve_revisions(root,False,AUTHOR);node=table.cell(1,0).paragraphs[0]._p;Patcher(root,True,AUTHOR).patch(node,paragraph_text(node),paragraph_text(node)+' ')
                trial=copy.deepcopy(root);self.assertFalse(preservation.prepare(root,trial,reader,AUTHOR));self.assertEqual(serialized(root),serialized(trial))

if __name__=='__main__':unittest.main()
