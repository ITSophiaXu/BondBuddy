"""Tests first C40: an inserted opaque claim cannot consume an unchanged peer.

Origin: the independent review multiset omitted preservation-only row identity.
An original history claim and a different existing row may report identical
scalars for the same period/unit. Their equal values are never row identity.
"""
import copy,hashlib,json,tempfile,unittest
from pathlib import Path
from decimal import Decimal
from lxml import etree as E
from financial_checker.fixtures import TRANSFORMS
from financial_checker.test_opaque_surviving_original_claims import fixture as previous_fixture,packed,matching_rows,AUTHOR
from bondbuddy_file_authoring import financial_occurrences as f,direct_batch,direct_financial_surviving as surviving
from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
from bondbuddy_file_authoring.financial.primitives import entity_literal
from bondbuddy_file_authoring.check import signature,resolve_revisions
from bondbuddy_file_authoring.word_patch import serialized,Patcher


def fixture(transform='identity',case='update',kind='mixed',position='after',negative=None):
    x,_,context,original,name,new,value,col,oldcol=previous_fixture(transform,case,kind,negative=negative,caption_mode='neutral')
    peer='合成并列分类'+context['issuer_name'][2:6]
    for root,label in ((original,name),(x.original._element,name if case=='correct' else new)):
        row=next(row for table in root.iter(f.q('tbl')) for row in table.findall(f.q('tr'))
                 if f.paragraph_text(row.findall(f.q('tc'))[col].find(f.q('p')))==label)
        clone=copy.deepcopy(row);paragraph=clone.findall(f.q('tc'))[col].find(f.q('p'))
        for child in list(paragraph):
            if child.tag!=f.q('pPr'):paragraph.remove(child)
        E.SubElement(E.SubElement(paragraph,f.q('r')),f.q('t')).text=peer
        if root is x.original._element and negative=='changed_shared_value':
            # The counterexample changes the target's shared claim only. The
            # existing peer must remain correct; otherwise its own legitimate
            # original-value restoration would invalidate the no-change oracle.
            shared=[oldcol]+([3+[i for i in range(3) if i!=col].index(oldcol)] if kind=='mixed' else [])
            patcher=Patcher(clone,True,AUTHOR)
            for ci in shared:
                paragraph=clone.findall(f.q('tc'))[ci].find(f.q('p'))
                prior=f.paragraph_text(resolve_revisions(copy.deepcopy(paragraph),False,AUTHOR))
                current=f.decimal(f.paragraph_text(resolve_revisions(copy.deepcopy(paragraph),True,AUTHOR)))
                literal=format((current/3).quantize(Decimal(1).scaleb(current.as_tuple().exponent)),'f')
                if transform=='width':literal=literal.translate(str.maketrans('0123456789','０１２３４５６７８９'))
                for child in list(paragraph):
                    if child.tag!=f.q('pPr'):paragraph.remove(child)
                E.SubElement(E.SubElement(paragraph,f.q('r')),f.q('t')).text=prior
                patcher.patch(paragraph,prior,literal)
        ids=[int(n.get(f.q('id'),'0')) for n in root.iter() if n.tag in (f.q('ins'),f.q('del'))]
        next_id=max(ids,default=0)+1
        for node in clone.iter():
            if node.tag in (f.q('ins'),f.q('del')):node.set(f.q('id'),str(next_id));next_id+=1
        row.addnext(clone) if position=='after' else row.addprevious(clone)
    baseline=packed(x.original,original)
    if 'baseline' in context:context['baseline']['content']=baseline
    data=copy.deepcopy(x.data)
    with tempfile.TemporaryDirectory() as td:
        folder=Path(td);(folder/'original.docx').write_bytes(baseline);inputs=[{'path':'original.docx','role':'baseline'}]
        for m in context['materials']:(folder/m['name']).write_bytes(m['content']);inputs.append({'path':m['name'],'role':'financial'})
        data['materials']=inputs
        if 'baseline_sha256' in data:data['baseline_sha256']=hashlib.sha256(baseline).hexdigest()
        (folder/'input.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
        plan=f.build_plan(data,[r['financial_layout'] for r in direct_batch._records(folder) if r.get('financial_layout')])
    x.data=data
    return x,plan,context,original,name,new,value,col,oldcol,peer


def peer_node(root,col,peer):
    return next(row for table in root.iter(f.q('tbl')) for row in table.findall(f.q('tr'))
                if f.paragraph_text(row.findall(f.q('tc'))[col].find(f.q('p')))==peer)


class OpaqueClaimTransactionIdentityTests(unittest.TestCase):
    def test_equal_scalars_are_distinct_unconfirmed_claims_with_exact_original_lineage(self):
        for kind in ('amount','ratio','mixed'):
            for position in ('before','after'):
                with self.subTest(kind=kind,position=position):
                    x,_,context,original,name,new,_,col,_,peer=fixture(kind=kind,position=position)
                    reader=OriginalReviewer(context['materials'],context['issuer_name'],context['baseline_periods']);reader.bind_original(original)
                    records=reader.observations(x.original._element,baseline_periods=context['baseline_periods'],include_empty=True,original_units=reader.original_units)
                    left=[r for r in records if r.get('label_claim')==entity_literal(new)];right=[r for r in records if r.get('label_claim')==entity_literal(peer)]
                    self.assertTrue(left and right)
                    self.assertTrue(all(r['key'] is None and r.get('raw_original_row') and reader.verdict(r)!='independently_verified' for r in left+right))
                    self.assertTrue(all(any(a['value']==b['value'] and a['period_claim']==b['period_claim'] and a['unit']==b['unit'] and a['raw_original_row']!=b['raw_original_row'] for b in right) for a in left))
                    self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))

    def test_four_outcomes_all_transformations_and_peer_orders_preserve_without_certification(self):
        scenarios=[(t,'mixed',position) for t in TRANSFORMS for position in ('before','after')]+[('identity',kind,position) for kind in ('amount','ratio') for position in ('before','after')]
        for transform,kind,position in scenarios:
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,kind=kind,position=position,case=case):
                    x,plan,context,original,name,new,value,col,oldcol,peer=fixture(transform,case,kind,position)
                    before=serialized(x.original._element);other=serialized(peer_node(x.original._element,col,peer))
                    report=f.repair_document(x.original._element,plan,AUTHOR,context)
                    if case=='update':
                        rows=matching_rows(x.original,col,name);self.assertEqual(len(rows),1);self.assertEqual(f.decimal(rows[0][oldcol]['text']),value)
                        self.assertEqual(len(matching_rows(x.original,col,new)),1)
                        self.assertTrue(any(g.get('phase')=='pending_original_preservation' and g.get('status')=='committed' for g in report['groups']))
                        self.assertNotEqual(f.summary(report)['status'],'passed')
                    else:self.assertEqual(before,serialized(x.original._element))
                    self.assertEqual(other,serialized(peer_node(x.original._element,col,peer)))
                    if case!='missing':self.assertEqual(signature(resolve_revisions(copy.deepcopy(x.original._element),False,AUTHOR)),signature(original))
                    saved=serialized(x.original._element);f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(saved,serialized(x.original._element))

    def test_equal_value_peer_never_replaces_missing_or_conflicting_proof(self):
        for kind in ('amount','ratio','mixed'):
            for mode in ('source_refuted','other_author','untracked_label','changed_shared_value','no_shared_period','missing_unit','missing_period'):
                if kind=='ratio' and mode=='missing_unit':continue
                with self.subTest(kind=kind,mode=mode):
                    x,plan,context,_,_,_,_,_,_,_=fixture(kind=kind,negative=mode);before=serialized(x.original._element)
                    f.repair_document(x.original._element,plan,AUTHOR,context);self.assertEqual(before,serialized(x.original._element))

    def test_preservation_cannot_change_existing_equal_value_peer_or_omit_inserted_cells(self):
        from unittest.mock import patch
        for mode in ('existing_peer','missing_manifest','changed_history'):
            with self.subTest(mode=mode):
                x,plan,context,_,_,_,_,col,oldcol,peer=fixture();before=serialized(x.original._element);prepare=surviving.prepare
                def tamper(left,right,reviewer,author):
                    result=prepare(left,right,reviewer,author);self.assertTrue(result)
                    if mode=='missing_manifest':return result[1:]
                    row=peer_node(right,col,peer) if mode=='existing_peer' else next(row for table in right.iter(f.q('tbl')) for row in table.findall(f.q('tr')) if row.find(f.q('trPr')+'/'+f.q('ins')) is not None)
                    paragraph=row.findall(f.q('tc'))[oldcol].find(f.q('p'))
                    for child in list(paragraph):
                        if child.tag!=f.q('pPr'):paragraph.remove(child)
                    E.SubElement(E.SubElement(paragraph,f.q('r')),f.q('t')).text='合成篡改'
                    return result
                with patch.object(surviving,'prepare',tamper):f.repair_document(x.original._element,plan,AUTHOR,context)
                self.assertEqual(before,serialized(x.original._element))


if __name__=='__main__':unittest.main()
