"""C20 tests first: every repeated model occurrence needs its own source proof.
Origin: raw-independent residual value mismatches occur outside primary mapped blocks,
while exact identity source-backed original requests already exist in the frozen plan.
"""
import copy,unittest
from decimal import Decimal
from io import BytesIO
from lxml import etree as E
from docx.table import Table
from financial_checker.test_statement_item_identity import probe,locked
from financial_checker.raw_sources import from_fixture
from financial_checker.fixtures import TRANSFORMS
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import q,serialized,paragraph_text
from bondbuddy_file_authoring.check import signature,resolve_revisions
AUTHOR='Synthetic repeated citation'

def fixture(case='update',transform='identity',requested=True):
    x,col,_,amount,_=probe('balance',transform,'correct')
    if case=='missing':x.source.tables[0]._tbl.remove(x.source.tables[0].rows[1]._tr)
    if case=='ambiguous':
        clone=copy.deepcopy(x.source.tables[0]._tbl);x.source.add_paragraph(x.source.paragraphs[-1].text)._p.addnext(clone);Table(clone,x.source._body).cell(1,col).text=str(amount*3)
    if not requested:
        for period in x.data['target']['details']['target_reporting_periods']:
            period['end']=str(int(period['end'][:4])+1)+period['end'][4:]
    plan=locked(x);original=copy.deepcopy(x.original._element);stream=BytesIO();x.original.save(stream)
    sources={**from_fixture(x),'baseline':{'name':'original.docx','content':stream.getvalue()}}
    original_table=x.original.tables[0]._tbl;duplicate=copy.deepcopy(original_table);body=x.original._element.find(q('body'));caption=copy.deepcopy(original_table.getprevious())
    props=caption.find(q('pPr'))
    if props is None:props=E.SubElement(caption,q('pPr'))
    E.SubElement(E.SubElement(props,q('rPr')),q('ins'),{q('author'):AUTHOR,q('id'):'1'})
    for i,row in enumerate(duplicate.findall(q('tr')),2):
        props=row.find(q('trPr'))
        if props is None:props=E.SubElement(row,q('trPr'))
        E.SubElement(props,q('ins'),{q('author'):AUTHOR,q('id'):str(i)})
    Table(duplicate,x.original._body).cell(1,col).text=str(amount if case=='correct' else amount*2)
    at=body.index(original_table)+1;body.insert(at,caption);body.insert(at+1,duplicate)
    assert signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR))==signature(original)
    return x,col,amount,plan,original,sources,duplicate

class RepeatedSourceFactTests(unittest.TestCase):
    def test_repeated_full_identity_four_outcomes_all_transformations(self):
        for transform in TRANSFORMS:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x,col,amount,plan,original,sources,duplicate=fixture(case,transform);before=serialized(x.original._element);report=f.repair_document(x.original._element,plan,AUTHOR,sources);actual=Decimal(paragraph_text(duplicate.findall(q('tr'))[1].findall(q('tc'))[col].find(q('p'))).replace(',',''))
                    if case=='update':self.assertEqual(actual,amount)
                    elif case=='correct':self.assertEqual(actual,amount);self.assertEqual(before,serialized(x.original._element))
                    else:self.assertEqual(actual,amount*2);self.assertEqual(before,serialized(x.original._element))
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    after=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources);self.assertEqual(after,serialized(x.original._element))
    def test_unmapped_untouched_originals_cannot_borrow_a_demand_elsewhere(self):
        # C20 real failure class: an unchanged original report outside the
        # frozen selected tables was overwritten using a request from elsewhere.
        for transform in TRANSFORMS:
            for revised in (False,True):
                with self.subTest(transform=transform,revised=revised):
                    x,col,amount,_,_,_,duplicate=fixture('update',transform)
                    for owner in (duplicate,duplicate.getprevious()):
                        for node in list(owner.iter(q('ins'))):
                            if node.getparent() is not None:node.getparent().remove(node)
                    for node in duplicate.getprevious().iter(q('t')):node.text=(node.text or '').replace('发行人','')
                    heading=x.original.add_heading('第一章 合成补充信息',level=1)._p
                    duplicate.getprevious().addprevious(heading)
                    plan=locked(x);body=x.original._element.find(q('body'));block=body.index(duplicate)
                    self.assertFalse(any(t.get('baseline_block')==block for t in plan['tables']))
                    original=copy.deepcopy(x.original._element);stream=BytesIO();x.original.save(stream)
                    sources={**from_fixture(x),'baseline':{'name':'original.docx','content':stream.getvalue()}}
                    if revised:
                        from bondbuddy_file_authoring.word_patch import Patcher
                        paragraph=duplicate.findall(q('tr'))[1].findall(q('tc'))[col].find(q('p'))
                        old=paragraph_text(paragraph);Patcher(x.original._element,True,AUTHOR).replace(paragraph,0,len(old),str(amount*3))
                    before=serialized(x.original._element);ids=[r['id'] for r in plan['positions']];inventory=copy.deepcopy(plan['inventory'])
                    f.repair_document(x.original._element,plan,AUTHOR,sources)
                    actual=Decimal(paragraph_text(duplicate.findall(q('tr'))[1].findall(q('tc'))[col].find(q('p'))).replace(',',''))
                    self.assertEqual(actual,amount if revised else amount*2)
                    if not revised:self.assertEqual(before,serialized(x.original._element))
                    self.assertEqual(ids,[r['id'] for r in plan['positions']]);self.assertEqual(inventory,plan['inventory'])
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

    def test_checker_row_insertion_cannot_transfer_model_edit_authority(self):
        from bondbuddy_file_authoring.financial.repeated_occurrences import prepare,model_edited_cells
        for transform in TRANSFORMS:
            with self.subTest(transform=transform):
                x,col,amount,plan,_,_,duplicate=fixture('update',transform)
                lineage=model_edited_cells(x.original._element,AUTHOR)
                model_row=duplicate.findall(q('tr'))[1];added=copy.deepcopy(model_row)
                for node in list(added.iter(q('ins'))):
                    if node.getparent() is not None:node.getparent().remove(node)
                duplicate.insert(duplicate.index(model_row),added)
                prepare(x.original._element,plan,AUTHOR,{'positions':[]},lineage)
                def value(row):return Decimal(paragraph_text(row.findall(q('tc'))[col].find(q('p'))).replace(',',''))
                self.assertEqual(value(added),amount*2)
                self.assertEqual(value(model_row),amount)

    def test_partial_source_states_veto_only_a_possible_same_population(self):
        for mode in ('unknown_period','known_other_population','blank_conflict','unindexed_source'):
            with self.subTest(mode=mode):
                x,col,amount,plan,original,sources,duplicate=fixture('update')
                if mode=='unindexed_source':plan['unresolved'].append('financial_source_unindexed:synthetic-unindexed.docx')
                else:
                    state=copy.deepcopy(plan['source_value_states'][0]);state['state']='blank'
                    if mode!='blank_conflict':state['identity']['end']='unknown'
                    if mode=='known_other_population':state['identity']['scope']='parent'
                    plan['source_value_states'].append(state)
                frozen_ids=[v['id'] for v in plan['positions']];inventory=copy.deepcopy(plan['inventory']);before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources);actual=Decimal(paragraph_text(duplicate.findall(q('tr'))[1].findall(q('tc'))[col].find(q('p'))).replace(',',''))
                if mode=='known_other_population':self.assertEqual(actual,amount)
                else:self.assertEqual(before,serialized(x.original._element));self.assertEqual(actual,amount*2)
                self.assertEqual(frozen_ids,[v['id'] for v in plan['positions']]);self.assertEqual(inventory,plan['inventory']);self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

    def test_primary_expected_is_not_the_oracle_and_false_sources_are_vetoed(self):
        for poison_sources in (False,True):
            with self.subTest(poison_sources=poison_sources):
                x,col,amount,plan,original,sources,duplicate=fixture('update')
                for position in plan['positions']:
                    if position.get('expected') is not None:position['expected']=str(Decimal(position['expected'])*9)
                if poison_sources:
                    for fact in plan['source_facts']:fact['value']=str(Decimal(fact['value'])*9)
                before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources);actual=Decimal(paragraph_text(duplicate.findall(q('tr'))[1].findall(q('tc'))[col].find(q('p'))).replace(',',''))
                if poison_sources:self.assertEqual(before,serialized(x.original._element));self.assertEqual(actual,amount*2)
                else:self.assertEqual(actual,amount)
                self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

    def test_incomplete_or_different_identity_and_missing_demand_cannot_write(self):
        for mode in ('other_population','conflicting_population','other_entity','gross','other_period','other_account','member_path','whereof','other_author','retained_request','derived_request','weak_scope','no_frozen_demand'):
            with self.subTest(mode=mode):
                x,col,amount,plan,original,sources,duplicate=fixture('update',requested=mode!='no_frozen_demand');caption=duplicate.getprevious()
                if mode in ('other_population','conflicting_population','other_entity'):
                    pnode=caption.find(q('r'))
                    for n in caption.iter(q('t')):
                        if mode=='other_population':n.text=(n.text or '').replace('合并','母公司')
                        elif mode=='conflicting_population':n.text=(n.text or '').replace('合并','合并及母公司')
                        else:n.text='另一合成主体有限公司合并资产负债表 单位：万元'
                elif mode=='gross':Table(duplicate,x.original._body).cell(0,col).text+=' 账面余额'
                elif mode=='other_period':
                    end=x.data['target']['details']['target_reporting_periods'][0]['end'];cell=Table(duplicate,x.original._body).cell(0,col);cell.text=cell.text.replace(end[:4],str(int(end[:4])+1))
                elif mode=='member_path':
                    label=1-col;table=Table(duplicate,x.original._body);props=E.SubElement(table.cell(1,label).paragraphs[0]._p,q('pPr'));E.SubElement(props,q('ind'),{q('left'):'420'});r=table.add_row();r.cells[label].text='合成业务范围';r.cells[col].text='';props=E.SubElement(r._tr,q('trPr'));E.SubElement(props,q('ins'),{q('author'):AUTHOR,q('id'):'9'});duplicate.insert(duplicate.index(duplicate.findall(q('tr'))[1]),r._tr)
                elif mode=='whereof':
                    table=Table(duplicate,x.original._body);table.cell(1,1-col).text='其中：'+table.cell(1,1-col).text
                elif mode=='other_author':
                    node=Table(duplicate,x.original._body).cell(1,col).paragraphs[0]._p;literal=paragraph_text(node)
                    for n in list(node):
                        if n.tag!=q('pPr'):node.remove(n)
                    ins=E.SubElement(node,q('ins'),{q('author'):'Another synthetic author',q('id'):'9'});E.SubElement(E.SubElement(ins,q('r')),q('t')).text=literal
                elif mode=='weak_scope':
                    for n in caption.iter(q('t')):n.text=(n.text or '').replace('合并','')
                elif mode=='derived_request':
                    for position in plan['positions']:position['value_type']='delta'
                    plan['type_counts']={'delta':len(plan['positions'])}
                elif mode=='retained_request':
                    for position in plan['positions']:position['action']='retain'
                elif mode=='other_account':Table(duplicate,x.original._body).cell(1,1-col).text='另一合成财务账户'
                before=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,sources);self.assertEqual(before,serialized(x.original._element));self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

if __name__=='__main__':unittest.main()
