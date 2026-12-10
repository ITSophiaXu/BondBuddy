"""C6 tests-first: preserve immutable originals when model numeric edits lack evidence.

Origin: B/C5 tracing separates unsupported model edits from source-backed updates.
This exercises original retention, not certification of an unknown financial fact.
"""
import copy,unittest,unicodedata
from decimal import Decimal
from io import BytesIO
from .fixtures import TRANSFORMS
from .raw_sources import from_fixture
from .test_statement_item_identity import probe,locked
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.check import resolve_revisions,signature
from bondbuddy_file_authoring.word_patch import Patcher,serialized

AUTHOR='Synthetic retention'


def prepared(transform='identity',source_case='missing',changed=True):
    x,numeric,name,amount,before=probe('balance',transform,'correct')
    if source_case=='missing':x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
    if source_case=='ambiguous':
        from docx.table import Table
        clone=copy.deepcopy(x.source.tables[0]._tbl)
        x.source.add_paragraph(x.source.paragraphs[-1].text)._p.addnext(clone)
        Table(clone,x.source._body).cell(1,numeric).text=format(amount*3,'f')
    plan=locked(x)
    original=copy.deepcopy(x.original._element)
    stream=BytesIO();x.original.save(stream)
    sources={**from_fixture(x),'baseline':{'name':'original.docx','content':stream.getvalue()}}
    if changed:
        node=x.original.tables[0].cell(1,numeric).paragraphs[0]._p
        Patcher(x.original._element,True,AUTHOR).patch(node,f.paragraph_text(node),format(amount*2,'f'))
    return x,numeric,amount,plan,original,sources


class OriginalRetentionTests(unittest.TestCase):
    def test_unsubstantiated_model_edits_restore_originals_but_remain_pending(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    # No newer evidence in update/missing. The model's numeric
                    # alteration must not silently replace the immutable original.
                    x,col,amount,plan,original,sources=prepared(transform,'ambiguous' if case=='ambiguous' else 'missing',case!='correct')
                    report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                    actual=Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',',''))
                    self.assertEqual(actual,amount)
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    if case!='correct':
                        self.assertGreater(report.get('original_retention',{}).get('restored',0),0)
                        self.assertTrue(report['unresolved'] or report['uncovered'])
                        self.assertNotEqual(f.summary(report)['status'],'passed')
                    again=serialized(x.original._element)
                    f.repair_document(x.original._element,plan,AUTHOR,sources)
                    self.assertEqual(again,serialized(x.original._element))

    def test_source_verified_model_update_is_kept_even_when_primary_plan_is_incomplete(self):
        x,col,amount,plan,original,sources=prepared(source_case='complete')
        # Model edit really agrees with the raw source. A source-aware verifier
        # must preserve it even if a stale primary plan says unknown.
        x.source.tables[0].cell(1,col).text=format(amount*2,'f')
        sources.update(from_fixture(x))
        report=f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(Decimal(f.table_layout(x.original.tables[0]._tbl)[1][col]['text'].replace(',','')),amount*2)
        self.assertEqual(report.get('original_retention',{}).get('restored',0),0)

    def test_changed_period_or_label_and_other_author_cannot_be_restored_by_location(self):
        for mode in ('period','label','author','no_immutable_original','invalid_label'):
            with self.subTest(mode=mode):
                x,col,amount,plan,original,sources=prepared()
                if mode=='period':
                    node=x.original.tables[0].cell(0,col).paragraphs[0]._p
                    text=f.paragraph_text(node);year=int(x.data['target']['details']['target_reporting_periods'][0]['end'][:4])
                    Patcher(x.original._element,True,AUTHOR).patch(node,text,text.replace(str(year),str(year+1)))
                elif mode=='label':
                    node=x.original.tables[0].cell(1,1-col).paragraphs[0]._p
                    Patcher(x.original._element,True,AUTHOR).patch(node,f.paragraph_text(node),'另一合成概念')
                elif mode=='author':
                    for n in x.original._element.iter():
                        if n.tag in (f.q('ins'),f.q('del')):n.set(f.q('author'),'Other author')
                elif mode=='no_immutable_original':sources.pop('baseline')
                else:
                    # A punctuation marker is not a financial row concept.
                    for root in (original,x.original._element):
                        cell=root.find(f.q('body')).find(f.q('tbl')).findall(f.q('tr'))[1].findall(f.q('tc'))[1-col]
                        cell.find(f.q('p')).find(f.q('r')).find(f.q('t')).text='-'
                    # Retain exact original package formatting when replacing text.
                    from zipfile import ZipFile
                    src=sources['baseline']['content'];out=BytesIO()
                    with ZipFile(BytesIO(src)) as z,ZipFile(out,'w') as dest:
                        for name in z.namelist():dest.writestr(name,serialized(original) if name=='word/document.xml' else z.read(name))
                    sources['baseline']['content']=out.getvalue()
                current=serialized(x.original._element)
                report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                self.assertEqual(current,serialized(x.original._element))
                self.assertEqual(report.get('original_retention',{}).get('restored',0),0)

    def test_a_changed_inherited_unit_cannot_restore_an_old_scale(self):
        x,col,amount,plan,original,sources=prepared()
        # Put the unit on its own declaration so the nearest table caption
        # stays byte-identical while the amount scale changes.
        for doc in (x.original,):
            doc.paragraphs[-1].text='发行人合并资产负债表'
            p=doc.paragraphs[-1].insert_paragraph_before('单位：万元')
            Patcher(doc._element,True,AUTHOR).patch(p._p,p.text,'单位：亿元')
        baseline=copy.deepcopy(x.original._element)
        resolve_revisions(baseline,False,AUTHOR)
        out=BytesIO()
        from zipfile import ZipFile
        with ZipFile(BytesIO(sources['baseline']['content'])) as src,ZipFile(out,'w') as dest:
            for name in src.namelist():dest.writestr(name,serialized(baseline) if name=='word/document.xml' else src.read(name))
        sources['baseline']['content']=out.getvalue()
        current=serialized(x.original._element)
        f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(current,serialized(x.original._element))

    def test_duplicate_table_anchors_remain_ambiguous(self):
        x,col,amount,plan,original,sources=prepared()
        for root in (original,x.original._element):
            body=root.find(f.q('body'));table=body.find(f.q('tbl'))
            caption=table.getprevious();clone=copy.deepcopy(original.find(f.q('body')).find(f.q('tbl')))
            if root is original:clone=copy.deepcopy(table)
            body.append(copy.deepcopy(caption));body.append(clone)
        out=BytesIO()
        from zipfile import ZipFile
        with ZipFile(BytesIO(sources['baseline']['content'])) as src,ZipFile(out,'w') as dest:
            for name in src.namelist():dest.writestr(name,serialized(original) if name=='word/document.xml' else src.read(name))
        sources['baseline']['content']=out.getvalue()
        current=serialized(x.original._element)
        f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(current,serialized(x.original._element))

    def test_independent_new_period_band_keeps_old_claims_bound(self):
        x,col,amount,plan,original,sources=prepared()
        table=x.original.tables[0];layout=next(b for b in f.layout_document(x.original._element.body) if b['kind']=='t')
        old_end=x.data['target']['details']['target_reporting_periods'][0]['end'];new_end=str(int(old_end[:4])+1)+old_end[4:]
        field=f.fields(layout,default_unit='万元')[0]
        specs={'scope':'consolidated','unit':'万元','starts':{}}
        requests=[{'period':new_end,'account':field['account'],'scope':'consolidated','unit':'万元','precision':2,
            'expected':str(amount*3*10000),'source':{'synthetic':True},'old':{'row':1}}]
        self.assertTrue(f.add_sourced_period_band(table._tbl,layout,specs,requests,new_end,Patcher(x.original._element,True,AUTHOR),AUTHOR))
        current=x.original._element;report=f.repair_document(current,plan,AUTHOR,sources)
        rows=f.table_layout(current.find(f.q('body')).find(f.q('tbl')))
        self.assertEqual(Decimal(rows[1][2]['text'].replace(',','')),amount)
        self.assertEqual(Decimal(rows[1][1]['text'].replace(',','')),amount*3)
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(current),False,AUTHOR)),signature(original))
        self.assertGreater(report.get('original_retention',{}).get('restored',0),0)

    def test_duplicate_period_claims_cannot_select_an_original_column_by_position(self):
        x,col,amount,plan,original,sources=prepared()
        table=x.original.tables[0];layout=next(b for b in f.layout_document(x.original._element.body) if b['kind']=='t')
        old_end=x.data['target']['details']['target_reporting_periods'][0]['end'];new_end=str(int(old_end[:4])+1)+old_end[4:]
        field=f.fields(layout,default_unit='万元')[0]
        requests=[{'period':new_end,'account':field['account'],'scope':'consolidated','unit':'万元','precision':2,
            'expected':str(amount*3*10000),'source':{'synthetic':True},'old':{'row':1}}]
        self.assertTrue(f.add_sourced_period_band(table._tbl,layout,{'scope':'consolidated','unit':'万元','starts':{}},requests,new_end,Patcher(x.original._element,True,AUTHOR),AUTHOR))
        table=x.original._element.find(f.q('body')).find(f.q('tbl'))
        inserted=table.findall(f.q('tr'))[0].findall(f.q('tc'))[1]
        for n in inserted.iter(f.q('t')):n.text=n.text.replace(new_end[:4],old_end[:4])
        current=serialized(x.original._element)
        report=f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(current,serialized(x.original._element))
        self.assertEqual(report.get('original_retention',{}).get('restored',0),0)

    def test_inserted_rows_use_their_unchanged_claim_not_row_number(self):
        x,col,amount,plan,original,sources=prepared()
        from lxml import etree as E
        table=x.original.tables[0]._tbl;extra=copy.deepcopy(table.findall(f.q('tr'))[1])
        for n in list(extra.iter()):
            if n.tag in (f.q('ins'),f.q('del')):n.getparent().remove(n)
        for cell,value in zip(extra.findall(f.q('tc')),('额外合成类别','17')):
            for n in list(cell):
                if n.tag!=f.q('tcPr'):cell.remove(n)
            p=E.SubElement(cell,f.q('p'));r=E.SubElement(p,f.q('r'));E.SubElement(r,f.q('t')).text=value
        props=E.SubElement(extra,f.q('trPr'));E.SubElement(props,f.q('ins'),{f.q('author'):AUTHOR,f.q('id'):'999'})
        table.insert(table.index(table.findall(f.q('tr'))[1]),extra)
        report=f.repair_document(x.original._element,plan,AUTHOR,sources)
        rows=f.table_layout(x.original.tables[0]._tbl)
        self.assertEqual(rows[1][0]['text'],'额外合成类别')
        self.assertEqual(Decimal(rows[2][col]['text'].replace(',','')),amount)
        self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
        self.assertGreater(report.get('original_retention',{}).get('restored',0),0)

    def test_a_rolled_band_preserves_the_original_fact_in_its_current_period_column(self):
        for transform in ('identity','rename','scale','half','unit','precision','ordinal','width'):
            with self.subTest(transform=transform):
                x,col,name,amount,before=probe('balance',transform,'correct')
                self.assertEqual(col,1)
                x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
                table=x.original.tables[0];table.add_column(table.columns[-1].width)
                end=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4]);new_end=str(year+1)+end[4:]
                header=unicodedata.normalize('NFKC',table.cell(0,1).text);table.cell(0,2).text=header.replace(str(year),str(year-1))
                table.cell(1,2).text=format((amount/3).quantize(Decimal('.01')),'f')
                x.data['target']['details']['target_reporting_periods']=[{'end':new_end},{'end':end}]
                plan=locked(x);original=copy.deepcopy(x.original._element);stream=BytesIO();x.original.save(stream)
                sources={**from_fixture(x),'baseline':{'name':'original.docx','content':stream.getvalue()}}
                patcher=Patcher(x.original._element,True,AUTHOR)
                for c,destination in ((1,year+1),(2,year)):
                    node=table.cell(0,c).paragraphs[0]._p;old=f.paragraph_text(node)
                    previous=year if c==1 else year-1
                    patcher.patch(node,old,unicodedata.normalize('NFKC',old).replace(str(previous),str(destination)))
                for c,value in ((1,amount*5),(2,amount*2)):
                    node=table.cell(1,c).paragraphs[0]._p;patcher.patch(node,f.paragraph_text(node),format(value,'f'))
                report=f.repair_document(x.original._element,plan,AUTHOR,sources)
                rows=f.table_layout(x.original.tables[0]._tbl)
                self.assertEqual(Decimal(rows[1][2]['text'].replace(',','')),amount)
                self.assertEqual(Decimal(rows[1][1]['text'].replace(',','')),amount*5,'new period without an original fact stays pending')
                self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                self.assertGreater(report.get('original_retention',{}).get('restored',0),0)
                self.assertNotEqual(f.summary(report)['status'],'passed')

    def test_a_forged_original_or_untracked_mutation_never_authorizes_retention(self):
        x,col,amount,plan,original,sources=prepared()
        x.original.tables[0].cell(0,1-col).text='未跟踪的表头更改'
        current=serialized(x.original._element)
        report=f.repair_document(x.original._element,plan,AUTHOR,sources)
        self.assertEqual(current,serialized(x.original._element))
        self.assertEqual(report.get('original_retention',{}).get('restored',0),0)


if __name__=='__main__':unittest.main()
