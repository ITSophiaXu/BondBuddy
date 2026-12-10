"""Tests first C37: retain surviving original row claims as explicit pending.

Origin: a model repurposes an original row label and the latest period while
older values survive. The new row has no independently verified source. Only
unchanged original period/unit/value claims may reappear under their immutable
original label; no source value or missing measurement may be invented.
"""
import copy,json,tempfile,unittest
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from docx import Document
from docx.table import Table
from openpyxl import Workbook
from .fixtures import generate,TRANSFORMS,SCALES
from .raw_sources import originals
from bondbuddy_file_authoring import financial_occurrences as f,direct_batch
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from bondbuddy_file_authoring.word_patch import Patcher,serialized
from bondbuddy_file_authoring.financial.primitives import entity_literal
from bondbuddy_file_authoring.check import signature,resolve_revisions

AUTHOR='Synthetic surviving original claim'


def fixture(transform='identity',role='whole',case='update',source_format='docx',negative=None):
    x=generate(transform=transform,case='correct');issuer=x.data['target']['issuer_name'];end=x.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4]);prior=str(year-1)+end[4:];new_end=str(year+1)+end[4:]
    unit='亿元' if transform=='unit' else '万元';precision=4 if transform=='precision' else 2;quantum=Decimal(1).scaleb(-precision)
    amount=next(Decimal(str(row[2].value)) for row in x.workbook.active.iter_rows(min_row=4) if row[0].value in ('资产总计','总资产')).quantize(quantum);old_prior=(amount/3).quantize(quantum)
    width=lambda text:str(text).translate(str.maketrans('0123456789','０１２３４５６７８９')) if transform=='width' else str(text)
    literal=lambda value:width(format(value,f'.{precision}f'))
    name=('总资产' if transform=='alias' else '资产总计') if role=='whole' else ('合成生产机器' if transform=='alias' else '合成生产设备')+issuer[2:6]
    if transform=='ordinal':name='（一）'+name
    renamed='新增'+name;caption='发行人合并'+('资产负债表' if role=='whole' else '固定资产明细')+' 单位：'+unit
    x.original=Document();x.source=Document();original=x.original;source=x.source
    for doc in (original,source):
        doc.add_paragraph(issuer);doc.add_paragraph('第五节 财务信息','Heading 1')
        if transform=='sections':doc.paragraphs[-1].insert_paragraph_before('第四节 合成无关事项','Heading 1')
        if transform=='tables':
            doc.add_paragraph('发行人合并格式参照');other=doc.add_table(rows=2,cols=2)
            for row,values in zip(other.rows,[['项目','说明'],['合成格式参照','无金额']]):
                for cell,text in zip(row.cells,values):cell.text=text
        doc.add_paragraph(caption)
    order=(1,0,2) if transform=='columns' else (0,1,2);label_col=order.index(0);first_col=order.index(1);last_col=order.index(2)
    def add_table(doc,rows):
        table=doc.add_table(rows=0,cols=3)
        for values in rows:
            for cell,text in zip(table.add_row().cells,[values[j] for j in order]):cell.text=text
        return table
    target_values=[name,literal(amount),literal(old_prior)];dummy=['合成格式参照项',literal(0),literal(0)];body=[target_values,dummy] if transform=='rows' else [dummy,target_values]
    table=add_table(original,[['项目',width(end),width(prior)],*body]);source_table=add_table(source,[['项目',width(end),width(prior)]])
    if negative=='source_refuted':
        row=source_table.add_row()
        for cell,text in zip(row.cells,[target_values[j] for j in order]):cell.text=text
        row.cells[first_col].text=literal(amount*7)
        if role=='note':source_table.cell(0,first_col).text+=' 账面价值'
    tables=[table]
    if transform in ('continued','omitted_header'):
        target_row=next(row for row in table.rows if row.cells[label_col].text==name);other=Table(copy.deepcopy(table._tbl),original._body)
        for row in list(other._tbl.findall(f.q('tr')))[1:]:other._tbl.remove(row)
        table._tbl.remove(target_row._tr);other._tbl.append(target_row._tr)
        if transform=='omitted_header':other._tbl.remove(other.rows[0]._tr)
        cap=original.add_paragraph(caption.replace(' 单位：','（续） 单位：'));table._tbl.addnext(cap._p);cap._p.addnext(other._tbl);tables.append(other);table=other
    if negative=='missing_unit':
        for doc in (original,source):
            for node in doc._element.iter(f.q('t')):
                if node.text:node.text=node.text.replace(' 单位：'+unit,'')
    if negative=='missing_period':
        for t in tables:
            for row in t.rows:
                if row.cells[label_col].text=='项目':row.cells[first_col].text='期间待确认'
    before=copy.deepcopy(original._element);stream=BytesIO();original.save(stream);baseline=stream.getvalue();patcher=Patcher(original._element,True,AUTHOR)
    for t in tables:
        for row in t.rows:
            if row.cells[label_col].text!='项目':continue
            for col,text in ((first_col,width(new_end)),(last_col,width(new_end if case=='ambiguous' else end))):
                p=row.cells[col].paragraphs[0]._p;patcher.patch(p,f.paragraph_text(p),text)
    target=next(row for row in table.rows if row.cells[label_col].text==name)
    for col,text in ((first_col,literal(amount*2)),(last_col,literal(amount if negative!='changed_shared_value' else amount*3))):
        p=target.cells[col].paragraphs[0]._p;patcher.patch(p,f.paragraph_text(p),text)
    if case!='correct':
        p=target.cells[label_col].paragraphs[0]._p;patcher.patch(p,f.paragraph_text(p),renamed)
    if negative=='other_author':
        for n in target.cells[label_col]._tc.iter():
            if n.tag in (f.q('ins'),f.q('del')):n.set(f.q('author'),'Other synthetic author')
    documents=[source]
    if source_format=='xlsx':
        book=Workbook();ws=book.active;ws.title='合并资产负债表' if role=='whole' else '固定资产明细';ws.append([issuer]);ws.append(['单位：'+unit]);ws.append(['项目',end,prior])
        if negative=='source_refuted':ws.append([name,float(amount*7),float(old_prior)])
        documents=[book]
    if transform=='members':
        child=Document();child.add_paragraph('编制单位：'+issuer.removesuffix('有限公司')+'合成子公司有限公司');child.add_paragraph(caption);ct=child.add_table(rows=2,cols=2)
        for row,values in zip(ct.rows,[['项目',end],[name,literal(amount*9)]]):
            for cell,text in zip(row.cells,values):cell.text=text
        documents.append(child)
    sources=originals(issuer,*documents);sources['baseline']={'name':'original.docx','content':baseline};sources['baseline_periods']=[{'end':end},{'end':prior}]
    if case=='missing':sources.pop('baseline')
    data=copy.deepcopy(x.data);data['source_reporting_periods']=sources['baseline_periods'];data['target']['details']['target_reporting_periods']=[{'end':new_end},{'end':end}]
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);(root/'original.docx').write_bytes(baseline);materials=[{'path':'original.docx','role':'baseline'}]
        for i,material in enumerate(sources['materials']):
            filename=material['name'];(root/filename).write_bytes(material['content']);materials.append({'path':filename,'role':'financial'})
        data['materials']=materials;(root/'input.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8');plan=f.build_plan(data,[r['financial_layout'] for r in direct_batch._records(root) if r.get('financial_layout')])
    return x,plan,sources,before,name,renamed,amount,label_col,last_col


def matching_rows(doc,label_col,name):
    return [row for table in doc.tables for row in f.table_layout(table._tbl) if len(row)>label_col and row[label_col]['text']==name]


class SurvivingOriginalClaimTests(unittest.TestCase):
    def test_synthetic_inputs_contain_a_surviving_claim_without_a_verified_replacement(self):
        for transform in TRANSFORMS:
            for role in ('whole','note'):
                with self.subTest(transform=transform,role=role):
                    x,_,context,original,name,new,value,_,_=fixture(transform,role);reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);reader.bind_original(original)
                    old=[r for r in reader.retention_records if entity_literal(r.get('label_claim',''))==entity_literal(name)];current=[r for r in reader.observations(x.original._element,baseline_periods=context['baseline_periods'],include_empty=True) if entity_literal(r.get('label_claim',''))==entity_literal(new)]
                    self.assertTrue(old);self.assertTrue(current);self.assertTrue(any(a.get('period_claim')==b.get('period_claim') and a.get('unit')==b.get('unit') and a.get('value')==b.get('value') for a in old for b in current));self.assertFalse(any(reader.verdict(r)=='independently_verified' for r in current))
                    self.assertEqual(all(r.get('key') is not None for r in old),role=='whole')
                    if transform=='unit':self.assertLessEqual(abs(value*SCALES['亿元']-fixture('identity',role)[6]*SCALES['万元']),Decimal('.005')*SCALES['亿元'])
                    if transform=='rows':self.assertEqual(value,fixture('identity',role)[6])

    def test_existing_original_claim_can_survive_an_unproved_new_row_without_certifying_it(self):
        for role in ('whole','note'):
            x,plan,context,original,name,new,amount,label_col,old_col=fixture(role=role);before=serialized(x.original._element)
            reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);reader.bind_original(original)
            old=[r for r in reader.retention_records if r.get('label_claim')==name];self.assertTrue(old)
            self.assertEqual(all(r.get('key') is not None for r in old),role=='whole');self.assertFalse(any(reader.verdict(r)=='independently_verified' for r in old))
            report=f.repair_document(x.original._element,plan,AUTHOR,context);restored=matching_rows(x.original,label_col,name)
            self.assertEqual(len(restored),1);self.assertEqual(f.decimal(restored[0][old_col]['text']),amount);self.assertEqual(len(matching_rows(x.original,label_col,new)),1)
            self.assertNotEqual(before,serialized(x.original._element));self.assertNotEqual(f.summary(report)['status'],'passed')
            self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original));saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(saved,serialized(x.original._element))

    def test_four_outcomes_all_transformations_are_bounded_by_original_provenance(self):
        for transform in TRANSFORMS:
            for role in ('whole','note'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,role=role,case=case):
                        x,plan,context,original,name,new,amount,label_col,old_col=fixture(transform,role,case);before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,context)
                        if case=='update':
                            rows=matching_rows(x.original,label_col,name);self.assertEqual(len(rows),1);self.assertEqual(f.decimal(rows[0][old_col]['text']),amount);self.assertEqual(len(matching_rows(x.original,label_col,new)),1);self.assertNotEqual(f.summary(report)['status'],'passed')
                        else:self.assertEqual(before,serialized(x.original._element))
                        if case!='missing':self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                        saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(saved,serialized(x.original._element))

    def test_missing_or_changed_shared_claim_source_counterevidence_and_author_never_choose_an_original_value(self):
        for role in ('whole','note'):
            for negative in ('changed_shared_value','source_refuted','other_author','missing_unit','missing_period'):
                with self.subTest(role=role,negative=negative):
                    x,plan,context,original,name,new,amount,label_col,old_col=fixture(role=role,negative=negative);before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(before,serialized(x.original._element))

    def test_raw_office_spreadsheet_sources_do_not_supply_an_answer_when_empty(self):
        for role in ('whole','note'):
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(role=role,case=case):
                    x,plan,context,original,name,new,amount,label_col,old_col=fixture(role=role,case=case,source_format='xlsx');before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,context)
                    if case=='update':
                        rows=matching_rows(x.original,label_col,name);self.assertEqual(len(rows),1);self.assertEqual(f.decimal(rows[0][old_col]['text']),amount);self.assertNotEqual(f.summary(report)['status'],'passed')
                    else:self.assertEqual(before,serialized(x.original._element))

    def test_independent_review_rejects_tampered_pending_history(self):
        from unittest.mock import patch
        from bondbuddy_file_authoring import direct_financial_surviving as rows
        for role in ('whole','note'):
            for mode in ('value','label','author','source','immutable_original'):
                with self.subTest(role=role,mode=mode):
                    x,plan,context,original,name,new,amount,label_col,old_col=fixture(role=role);before=serialized(x.original._element);prepare=rows.prepare
                    def tamper(left,right,reviewer,author):
                        result=prepare(left,right,reviewer,author);self.assertTrue(result)
                        candidates=[row for table in right.find(f.q('body')).iter(f.q('tbl')) for row in table.findall(f.q('tr')) if row.find(f.q('trPr')+'/'+f.q('ins')) is not None and f.paragraph_text(row.findall(f.q('tc'))[label_col].find(f.q('p')))==name];self.assertEqual(len(candidates),1);row=candidates[0]
                        if mode=='author':row.find(f.q('trPr')+'/'+f.q('ins')).set(f.q('author'),'Another synthetic author')
                        elif mode=='source':
                            end=x.data['target']['details']['target_reporting_periods'][0]['end'];old=next(r for r in reviewer.retention_records if entity_literal(r.get('label_claim',''))==entity_literal(name) and r.get('period_claim',(None,None))[1]==end)
                            if old.get('key'):reviewer.index[old['key']].append({**old,'value':old['value']*7})
                            else:reviewer.preservation_source_records.append({**old,'value':old['value']*7})
                        elif mode=='immutable_original':
                            raw=reviewer.retention_original.find(f.q('body')).find(f.q('tbl')).findall(f.q('tr'))[-1];next(raw.findall(f.q('tc'))[old_col].iter(f.q('t'))).text='合成篡改'
                        else:
                            cell=row.findall(f.q('tc'))[old_col if mode=='value' else label_col];nodes=list(cell.iter(f.q('t')));self.assertTrue(nodes)
                            for node in nodes:node.text=''
                            nodes[0].text=str(amount*7) if mode=='value' else '另一合成声明'
                        return result
                    with patch.object(rows,'prepare',tamper):f.repair_document(x.original._element,plan,AUTHOR,context)
                    self.assertEqual(before,serialized(x.original._element))

    def test_rejected_primary_write_cannot_suppress_independently_valid_pending_history(self):
        from unittest.mock import patch
        from bondbuddy_file_authoring.financial import repair
        for transform in TRANSFORMS:
            for role in ('whole','note'):
                for case in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,role=role,case=case):
                        x,plan,context,original,name,new,amount,label_col,old_col=fixture(transform,role,case);before=serialized(x.original._element);real=repair._repair_candidate;calls=[]
                        def bad_primary(candidate,locked,author,baseline=None):
                            report=real(candidate,locked,author,baseline);wanted=name if case=='correct' else new;rows=[row for table in candidate.find(f.q('body')).iter(f.q('tbl')) for row in table.findall(f.q('tr')) if f.paragraph_text(row.findall(f.q('tc'))[label_col].find(f.q('p')))==wanted];self.assertEqual(len(rows),1);p=rows[0].findall(f.q('tc'))[1-label_col].find(f.q('p'));self.assertTrue(repair.try_replace(p,f.paragraph_text(p),format(amount*7,'f'),Patcher(candidate,True,author),author));calls.append(True);return report
                        with patch.object(repair,'_repair_candidate',bad_primary):report=f.repair_document(x.original._element,plan,AUTHOR,context)
                        self.assertTrue(calls);self.assertTrue(any(g.get('status')=='rolled_back' for g in report['groups']))
                        if case=='update':
                            history=matching_rows(x.original,label_col,name);self.assertEqual(len(history),1);self.assertEqual(f.decimal(history[0][old_col]['text']),amount);self.assertEqual(len(matching_rows(x.original,label_col,new)),1);self.assertTrue(any(g.get('status')=='committed' and g.get('reason')=='independent_original_restored_pending' for g in report['groups']));self.assertNotEqual(f.summary(report)['status'],'passed')
                        else:self.assertEqual(before,serialized(x.original._element))
                        if case!='missing':self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                        saved=serialized(x.original._element)
                        with patch.object(repair,'_repair_candidate',bad_primary):f.repair_document(x.original._element,plan,AUTHOR,context)
                        self.assertEqual(saved,serialized(x.original._element))

    def test_later_pending_row_insertion_keeps_prior_retention_locations_and_rollback_truthful(self):
        from unittest.mock import patch
        from bondbuddy_file_authoring.financial import repair
        for transform in ('identity','columns'):
            with self.subTest(transform=transform):
                x,plan,context,_,name,new,amount,label_col,old_col=fixture(transform);baseline=Document(BytesIO(context['baseline']['content']));cash=(amount/5).quantize(Decimal('.01'));prior=(cash/3).quantize(Decimal('.01'));first=1-label_col
                for doc in (baseline,x.original):
                    row=doc.tables[0].add_row();row.cells[label_col].text='货币资金';row.cells[first].text=format(cash,'.2f');row.cells[old_col].text=format(prior,'.2f')
                cash_row=x.original.tables[0].rows[-1]
                for ci,value in ((first,cash*4),(old_col,cash*2)):
                    p=cash_row.cells[ci].paragraphs[0]._p;Patcher(x.original._element,True,AUTHOR).patch(p,f.paragraph_text(p),format(value,'.2f'))
                stream=BytesIO();baseline.save(stream);context['baseline']['content']=stream.getvalue();original=copy.deepcopy(baseline._element);self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                data=copy.deepcopy(x.data);end=context['baseline_periods'][0]['end'];data['source_reporting_periods']=context['baseline_periods'];data['target']['details']['target_reporting_periods']=[{'end':str(int(end[:4])+1)+end[4:]},{'end':end}];plan=f.build_plan(data,[{'file':'original.docx','blocks':f.layout_document(original.find(f.q('body')))},{'file':'source.docx','financial':True,'blocks':f.layout_document(x.source._element.body)}]);real=repair._repair_candidate
                def bad_primary(candidate,locked,author,raw=None):
                    report=real(candidate,locked,author,raw);rows=[row for table in candidate.find(f.q('body')).iter(f.q('tbl')) for row in table.findall(f.q('tr')) if f.paragraph_text(row.findall(f.q('tc'))[label_col].find(f.q('p')))=='合成格式参照项'];self.assertEqual(len(rows),1);p=rows[0].findall(f.q('tc'))[first].find(f.q('p'));self.assertTrue(repair.try_replace(p,f.paragraph_text(p),format(amount*7,'f'),Patcher(candidate,True,author),author));return report
                with patch.object(repair,'_repair_candidate',bad_primary):report=f.repair_document(x.original._element,plan,AUTHOR,context)
                history=matching_rows(x.original,label_col,name);self.assertEqual(len(history),1);self.assertEqual(f.decimal(history[0][old_col]['text']),amount);self.assertEqual(report.get('repair_status'),'rolled_back');self.assertNotEqual(f.summary(report)['status'],'passed');cash_cells=[]
                body=x.original._element.find(f.q('body'))
                for item in report.get('original_retention',{}).get('cells',[]):
                    row=body[item['block']].findall(f.q('tr'))[item['row']];label=f.paragraph_text(row.findall(f.q('tc'))[label_col].find(f.q('p')))
                    if label=='货币资金':cash_cells.append(item);self.assertEqual(f.decimal(f.paragraph_text(row.findall(f.q('tc'))[item['cell']].find(f.q('p')))),cash)
                self.assertTrue(cash_cells);self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original));saved=serialized(x.original._element)
                with patch.object(repair,'_repair_candidate',bad_primary):f.repair_document(x.original._element,plan,AUTHOR,context)
                self.assertEqual(saved,serialized(x.original._element))

    def test_pending_manifest_cannot_omit_inflate_or_mislocate_rows_or_change_existing_content(self):
        from unittest.mock import patch
        from bondbuddy_file_authoring import direct_financial_surviving as surviving
        for role in ('whole','note'):
            for mode in ('empty_report','wrong_row','duplicate_report','delete_existing','change_existing'):
                with self.subTest(role=role,mode=mode):
                    x,plan,context,original,name,new,amount,label_col,old_col=fixture(role=role);before=serialized(x.original._element);real=surviving.prepare;calls=[]
                    def tamper(left,right,reviewer,author):
                        result=real(left,right,reviewer,author)
                        if not result:return result
                        calls.append(True)
                        if mode=='empty_report':return []
                        if mode=='wrong_row':result[0]['row']+=3
                        elif mode=='duplicate_report':result.extend(copy.deepcopy(result))
                        else:
                            table=right.find(f.q('body')).find(f.q('tbl'));old=table.findall(f.q('tr'))[1]
                            if mode=='delete_existing':table.remove(old)
                            else:next(old.findall(f.q('tc'))[1-label_col].iter(f.q('t'))).text=format(amount*7,'f')
                        return result
                    with patch.object(surviving,'prepare',tamper):report=f.repair_document(x.original._element,plan,AUTHOR,context)
                    self.assertTrue(calls);self.assertEqual(before,serialized(x.original._element));self.assertEqual(report.get('original_retention',{}).get('restored',0),0);self.assertNotEqual(f.summary(report)['status'],'passed')
