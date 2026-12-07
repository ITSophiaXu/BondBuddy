import calendar
import copy
from decimal import Decimal
import unittest
from .fixtures import generate
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f
from bondbuddy_file_authoring.word_patch import serialized
from bondbuddy_file_authoring.check import resolve_revisions,signature
from bondbuddy_file_authoring.financial.primitives import periods,period_text
from bondbuddy_file_authoring.financial.period_binding import date_roles,bound_period_edits
from bondbuddy_file_authoring.financial.semantic_rules import PERIOD_RULES


def point(end):
    year,month,day=map(int,end.split('-'))
    return f'{year}年末' if month==12 and day==31 else f'{year}年{month}月末' if day==calendar.monthrange(year,month)[1] else f'{year}年{month}月{day}日'


def period_document(mode='update',transform='identity',layout='before',caption=False,partial=False,flow=False):
    fixture=generate(case='correct',transform=transform)
    end=fixture.data['target']['details']['target_reporting_periods'][0]['end']
    year,month,day=map(int,end.split('-'))
    if caption:month=12;day=31;end=f'{year}-12-31'
    if flow:month=6;day=30;end=f'{year}-06-30'
    old=f'{year-1}-{month:02d}-{min(day,calendar.monthrange(year-1,month)[1]):02d}'
    original_end=end if mode=='correct' else old
    unit='亿元' if transform=='unit' else '万元'
    a=Decimal(str(fixture.workbook.active.cell(4,3).value))
    source_amount=a.quantize(Decimal('.01'));old_amount=source_amount if mode=='correct' else (a/2).quantize(Decimal('.01'))
    owner=fixture.data['target']['issuer_name']
    for doc in (fixture.original,fixture.source):
        for node in list(doc._element.body):
            if node.tag!=f.q('sectPr'):doc._element.body.remove(node)
        doc.add_paragraph(owner);doc.add_paragraph('第五节 财务信息')
    target_start=f'{year}-04-01' if flow else None
    fixture.data['target']['details']['target_reporting_periods']=[{'end':end,**({'start':target_start} if flow else {})}]
    fixture.data['source_reporting_periods']=[{'end':original_end,**({'start':f'{int(original_end[:4])}-04-01'} if flow else {})}]
    def date(pe):
        return f'{int(pe[:4])}年4—6月' if flow else point(pe)
    family='利润表' if flow else '资产负债表'
    account='营业收入' if flow else '资产总计'
    def table(doc,pe,value):
        title=(f'{int(pe[:4])}年度' if caption else '')+'发行人合并'+family+' 单位：'+unit
        doc.add_paragraph(title)
        rows=[['项目',date(pe)],[account,f'{value:.2f}']]
        if partial:rows.append(['未明确计量的分类项目',f'{a/9:.2f}'])
        t=doc.add_table(rows=len(rows),cols=2)
        for row,values in zip(t.rows,rows):
            for cell,text in zip(row.cells,values):cell.text=text
        return t
    target=table(fixture.original,original_end,old_amount)
    if mode!='missing':table(fixture.source,end,source_amount)
    if mode=='ambiguous':table(fixture.source,end,source_amount*3)
    event=point(old)
    if not caption:
        claim=f'截至{date(original_end)}，发行人{account}为{old_amount:.2f}{unit}'
        text=f'公司于{event}签发文件，{claim}。' if layout=='before' else f'{claim}，公司于{event}签发文件。'
        if layout=='compact':text=f'公司于{event}签发文件，{date(original_end)}发行人{account}为{old_amount:.2f}{unit}。'
        if transform=='width':text=text.translate(str.maketrans('0123456789','０１２３４５６７８９'))
        fixture.original.add_paragraph(text)
    return fixture,target,source_amount,old_amount,end,old,unit


def document_plan(fixture):
    return f.build_plan(fixture.data,[{'file':'original.docx','blocks':f.layout_document(fixture.original._element.body)},
        {'file':'notes.docx','financial':True,'blocks':f.layout_document(fixture.source._element.body)}])


class PeriodBindingTests(unittest.TestCase):
    def test_synthetic_word_event_and_interval_matrix_is_reversible_and_idempotent(self):
        for transform in ('identity','rename','scale','perturb','annual','half','quarter','unit','width'):
            for layout in ('before','after','compact'):
                for mode in ('update','correct','missing','ambiguous'):
                    with self.subTest(transform=transform,layout=layout,mode=mode):
                        fixture,table,expected,old,end,event_end,unit=period_document(mode,transform,layout)
                        plan=document_plan(fixture);root=fixture.original._element;before=copy.deepcopy(root)
                        report=f.repair_document(root,plan,'Synthetic periods',from_fixture(fixture))
                        text=f.paragraph_text(fixture.original.paragraphs[-1]._p)
                        event=point(event_end)
                        if transform=='width':event=event.translate(str.maketrans('0123456789','０１２３４５６７８９'))
                        self.assertIn('公司于'+event+'签发文件',text)
                        if mode=='update':
                            self.assertIn(f'{expected:,.2f}'+unit,text)
                            self.assertIn(('' if layout=='compact' else '截至')+point(end),text)
                        else:self.assertEqual(serialized(before),serialized(root))
                        self.assertEqual(len(plan['positions']),report['total'])
                        self.assertEqual(signature(resolve_revisions(copy.deepcopy(root),False,'Synthetic periods')),signature(before))
                        first=serialized(root);f.repair_document(root,plan,'Synthetic periods',from_fixture(fixture))
                        self.assertEqual(first,serialized(root))

    def test_caption_four_modes_and_partial_coverage_never_rolls(self):
        for partial in (False,True):
            for mode in ('update','correct','missing','ambiguous'):
                with self.subTest(partial=partial,mode=mode):
                    fixture,table,expected,old,end,event_end,unit=period_document(mode,caption=True,partial=partial)
                    plan=document_plan(fixture);root=fixture.original._element;before=serialized(root)
                    report=f.repair_document(root,plan,'Synthetic periods',from_fixture(fixture))
                    title=f.paragraph_text(fixture.original.paragraphs[-1]._p)
                    if mode=='update' and not partial:
                        self.assertIn(end[:4]+'年度',title)
                        self.assertEqual(Decimal(f.table_layout(table._tbl)[1][1]['text'].replace(',','')),expected)
                    else:self.assertEqual(before,serialized(root))
                    if partial and mode!='correct':
                        self.assertEqual(plan['tables'][0]['period_binding_status'],'unresolved')
                        self.assertTrue(all(p['verdict']=='unresolved' for p in report['positions']))
                        if mode=='update':self.assertTrue(any(p.get('reason')=='financial_caption_partial_coverage' for p in report['positions']))

    def test_restored_unannotated_v2_plan_cannot_roll_a_partial_caption(self):
        fixture,_,expected,_,_,_,unit=period_document('update',caption=True,partial=True)
        plan=document_plan(fixture)
        for spec in plan['tables']:spec.pop('period_binding_status',None)
        for p in plan['positions']:
            if p['account']=='资产总计':
                p.update(action='update',expected=str(expected*(Decimal(10)**8 if unit=='亿元' else Decimal(10)**4)))
        root=fixture.original._element;before=serialized(root)
        report=f.repair_document(root,plan,'Synthetic periods',from_fixture(fixture))
        self.assertEqual(before,serialized(root))
        self.assertTrue(any(p.get('reason')=='financial_caption_partial_coverage' for p in report['positions']))

    def test_real_quarter_interval_keeps_event_point_and_start_month(self):
        for mode in ('update','correct','missing','ambiguous'):
            fixture,table,expected,old,end,event_end,unit=period_document(mode,flow=True)
            root=fixture.original._element;before=serialized(root);plan=document_plan(fixture)
            report=f.repair_document(root,plan,'Synthetic periods',from_fixture(fixture))
            text=f.paragraph_text(fixture.original.paragraphs[-1]._p)
            self.assertIn('公司于'+point(event_end)+'签发文件',text)
            if mode=='update':
                self.assertIn(end[:4]+'年4—6月',text)
                self.assertIn(f'{expected:,.2f}'+unit,text)
            else:self.assertEqual(before,serialized(root))

    def test_synthetic_word_shared_cutoff_preserves_historical_or_missing_sibling(self):
        for mode in ('update','correct','missing','ambiguous'):
            for retained in (False,True):
                fixture,table,expected,old,end,event_end,unit=period_document(mode)
                paragraph=fixture.original.paragraphs[-1]
                text=f'截至{point(end if mode=="correct" else event_end)}，发行人资产总计为{old:.2f}{unit}，货币资金为{old/7:.2f}{unit}。'
                paragraph.text=text;plan=document_plan(fixture)
                if retained:
                    # Inject a previously verified historical-retention decision,
                    # independently of the updater's proposed new-period value.
                    for p in plan['positions']:
                        if p['kind']=='prose' and p['account']=='货币资金':
                            p.update(action='retain',expected=str((old/7).quantize(Decimal('.01'))*(Decimal(10)**8 if unit=='亿元' else Decimal(10)**4)),
                                     period=end if mode=='correct' else event_end,source=None)
                report=f.repair_document(fixture.original._element,plan,'Synthetic periods',from_fixture(fixture))
                self.assertEqual(f.paragraph_text(paragraph._p),text)
                if mode=='update':self.assertTrue(any(p.get('reason')=='financial_period_shared_with_retained_or_unknown_value' for p in report['positions']))

    def test_repeated_historical_references_preserve_each_proven_date_and_keep_bare_reference_pending(self):
        for mode in ('update','correct','missing','ambiguous'):
            fixture,table,expected,old,end,event_end,unit=period_document(mode)
            body=fixture.original._element.body;body.remove(fixture.original.paragraphs[-1]._p)
            texts=[f'原报告披露截至{point(event_end)}，发行人资产总计为{old:.2f}{unit}。',
                   f'历史比较采用截至{point(event_end)}，发行人资产总计为{old:.2f}{unit}。',
                   f'另一处提及发行人资产总计为{old:.2f}{unit}。']
            paragraphs=[fixture.original.add_paragraph(text) for text in texts]
            plan=document_plan(fixture)
            for p in plan['positions']:
                if p['kind']=='prose' and p.get('old_period')==event_end:
                    p.update(action='retain',expected=str(old*(Decimal(10)**8 if unit=='亿元' else Decimal(10)**4)),period=event_end,source=None)
            report=f.repair_document(fixture.original._element,plan,'Synthetic periods',from_fixture(fixture))
            self.assertEqual([f.paragraph_text(p._p) for p in paragraphs],texts)
            last=list(body).index(paragraphs[-1]._p)
            self.assertTrue(any(p.get('block')==last and p['verdict'] in ('unresolved','uncovered') for p in report['positions']))
            self.assertEqual(report['total'],len(plan['positions']))

    def test_independent_review_vetoes_injected_event_or_caption_dates(self):
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        fixture,table,_,_,end,event_end,_=period_document('correct')
        reviewer=OriginalReviewer(from_fixture(fixture)['materials'],fixture.data['target']['issuer_name'])
        before=copy.deepcopy(fixture.original._element);after=copy.deepcopy(before)
        node=after.find(f.q('body'))[-2]
        text=f.paragraph_text(node).replace('公司于'+point(event_end),'公司于'+point(end))
        f.Patcher(after,False).patch(node,f.paragraph_text(node),text)
        passed,reason,_=reviewer.check(before,after,{list(after.find(f.q('body'))).index(node)})
        self.assertFalse(passed);self.assertEqual(reason,'independent_event_date_changed')
        fixture,table,_,_,end,_,_=period_document('correct',caption=True)
        reviewer=OriginalReviewer(from_fixture(fixture)['materials'],fixture.data['target']['issuer_name'])
        before=copy.deepcopy(fixture.original._element);after=copy.deepcopy(before)
        body=after.find(f.q('body'));node=body[2]
        text=f.paragraph_text(node).replace(end[:4],str(int(end[:4])+1))
        f.Patcher(after,False).patch(node,f.paragraph_text(node),text)
        passed,reason,_=reviewer.check(before,after,{2})
        self.assertFalse(passed);self.assertEqual(reason,'independent_caption_column_conflict')

    def test_event_actor_scope_cannot_replace_the_following_financial_subject_scope(self):
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        fixture,table,value,_,end,_,unit=period_document('correct')
        paragraph=fixture.original.paragraphs[-1]
        paragraph.text=paragraph.text.replace('公司于','母公司于')
        fixture.source.add_paragraph('发行人母公司资产负债表 单位：'+unit)
        parent=fixture.source.add_table(rows=2,cols=2)
        for row,values in zip(parent.rows,[['项目',point(end)],['资产总计',f'{value*3:.2f}']]):
            for cell,text in zip(row.cells,values):cell.text=text
        reviewer=OriginalReviewer(from_fixture(fixture)['materials'],fixture.data['target']['issuer_name'])
        refs=[r for r in reviewer.certify(fixture.original._element) if r['kind']=='prose']
        self.assertTrue(refs);self.assertTrue(all(r['review']=='independently_verified' for r in refs))
        paragraph.text=paragraph.text.replace(f'{value:.2f}'+unit,f'{value*3:.2f}'+unit)
        refs=[r for r in reviewer.certify(fixture.original._element) if r['kind']=='prose']
        self.assertTrue(all(r['review']=='independent_value_mismatch' for r in refs))

    def test_registered_owner_name_containing_an_event_word_is_not_a_predicate(self):
        fixture,_,expected,_,end,event_end,unit=period_document('update')
        previous=fixture.data['target']['issuer_name'];owner='签发'+previous
        fixture.data['target']['issuer_name']=owner
        for doc in (fixture.original,fixture.source):doc.paragraphs[0].text=owner
        paragraph=fixture.original.paragraphs[-1]
        paragraph.text=paragraph.text.replace('发行人资产总计',owner+'资产总计')
        plan=document_plan(fixture)
        f.repair_document(fixture.original._element,plan,'Synthetic periods',from_fixture(fixture))
        text=f.paragraph_text(paragraph._p)
        self.assertIn('公司于'+point(event_end)+'签发文件',text)
        self.assertIn('截至'+point(end),text)
        self.assertIn(f'{expected:,.2f}'+unit,text)

    def test_declared_name_dates_and_scope_words_are_opaque(self):
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        for token in ('年度','合并','母公司','账面余额','有息'):
            for mode in ('update','correct','missing','ambiguous'):
                with self.subTest(token=token,mode=mode):
                    fixture,_,expected,_,end,_,unit=period_document(mode)
                    previous=fixture.data['target']['issuer_name']
                    owner=(str(int(end[:4])+7) if token=='年度' else '')+token+previous
                    fixture.data['target']['issuer_name']=owner
                    for doc in (fixture.original,fixture.source):doc.paragraphs[0].text=owner
                    paragraph=fixture.original.paragraphs[-1]
                    paragraph.text=paragraph.text.replace('发行人资产总计',owner+'资产总计')
                    plan=document_plan(fixture);root=fixture.original._element;before=serialized(root)
                    report=f.repair_document(root,plan,'Synthetic periods',from_fixture(fixture))
                    if mode=='update':
                        self.assertIn(f'{expected:,.2f}'+unit,f.paragraph_text(paragraph._p))
                        self.assertEqual(report['wrong']+report['missing'],0)
                    else:self.assertEqual(before,serialized(root))
                    self.assertIn(owner,f.paragraph_text(paragraph._p))
        fixture,_,_,_,_,_,_=period_document('update')
        owner='合并'+fixture.data['target']['issuer_name'];fixture.data['target']['issuer_name']=owner
        for doc in (fixture.original,fixture.source):doc.paragraphs[0].text=owner
        fixture.source.paragraphs[2].text=fixture.source.paragraphs[2].text.replace('发行人合并',owner+'母公司')
        plan=document_plan(fixture);before=serialized(fixture.original._element)
        f.repair_document(fixture.original._element,plan,'Synthetic periods',from_fixture(fixture))
        self.assertEqual(before,serialized(fixture.original._element))

    def test_legal_name_word_boundaries_do_not_certify_another_owner(self):
        from bondbuddy_file_authoring.direct_financial_review import OriginalReviewer
        fixture,_,_,_,_,_,_=period_document('update')
        suffix=fixture.data['target']['issuer_name'];owner='AB C '+suffix
        fixture.data['target']['issuer_name']=owner
        fixture.original.paragraphs[0].text=owner
        fixture.source.paragraphs[0].text='A BC '+suffix
        reviewer=OriginalReviewer(from_fixture(fixture)['materials'],owner)
        self.assertTrue(all(k[0]!=owner for k in reviewer.index))
        plan=document_plan(fixture);before=serialized(fixture.original._element)
        f.repair_document(fixture.original._element,plan,'Synthetic periods',from_fixture(fixture))
        self.assertEqual(before,serialized(fixture.original._element))

    def test_period_vocabulary_has_general_basis_and_counterexamples(self):
        for rule in PERIOD_RULES.values():
            self.assertTrue(rule['basis']);self.assertTrue(rule['counterexample'])

    def test_unicode_seasons_explicit_ranges_and_historical_centuries(self):
        fixture=generate();year=int(fixture.data['target']['details']['target_reporting_periods'][0]['end'][:4])
        for y in (year,year-100):
            for label,month,start in [('上半年',6,1),('下半年',12,7),('第二季度',6,4),('半年度',6,1)]:
                text=f'{y}年{label}';dt=periods(text)[0]
                self.assertEqual(dt['end'],f'{y}-'+f'{month:02d}-{calendar.monthrange(y,month)[1]}')
                self.assertEqual(dt['start'],f'{y}-{start:02d}-01')
            raw=f'{y}年12月末末'
            wide=raw.translate(str.maketrans('0123456789','０１２３４５６７８９'))
            dt=periods(wide)[0];self.assertEqual(dt['span'],[0,len(wide)])
            self.assertEqual(period_text(dt['end']),f'{y}年末')
            interval=f'{y}年4月15日至{y}年6月末'
            dt=periods(interval)[0]
            self.assertEqual(dt['start'],f'{y}-04-15');self.assertEqual(dt['end'],f'{y}-06-30')
            self.assertEqual(periods(period_text(dt['end'],True,dt['start']))[0]['start'],dt['start'])

    def test_equal_event_and_data_dates_are_bound_by_syntax_not_value(self):
        fixture=generate();end=fixture.data['target']['details']['target_reporting_periods'][0]['end']
        year=int(end[:4]);old=period_text(end);new=f'{year+1}'+end[4:]
        amount=Decimal(str(fixture.workbook.active.cell(4,3).value))
        literal=f'{amount:.2f}';text=f'公司于{old}签发文件，截至{old}，发行人资产总计为{literal}万元。'
        lo=text.index(literal+'万元');hi=lo+len(literal+'万元')
        position={'id':'synthetic','target':{'span':[lo,hi]},'old_period':end,'period':new,
                  'action':'update','expected':str(amount*10000),'start':None}
        roles=date_roles(text);self.assertEqual([d['role'] for d in roles],['event','data'])
        edits,reason=bound_period_edits(text,[position])
        self.assertIsNone(reason);self.assertEqual(len(edits),1)
        self.assertEqual(edits[0][:2],tuple(roles[1]['span']))
        position['period']=end
        self.assertEqual(bound_period_edits(text,[position]),([],None))
        missing=text.replace('截至'+old+'，','')
        position['period']=new;position['target']['span']=[missing.index(literal+'万元'),missing.index(literal+'万元')+len(literal+'万元')]
        self.assertIsNone(bound_period_edits(missing,[position])[0])

    def test_a_shared_date_cannot_roll_over_a_retained_or_unknown_number(self):
        fixture=generate();end=fixture.data['target']['details']['target_reporting_periods'][0]['end'];year=int(end[:4])
        a=Decimal(str(fixture.workbook.active.cell(4,3).value));b=a/7
        first=f'{a:.2f}万元';second=f'{b:.2f}万元';text=f'截至{period_text(end)}，资产总计为{first}，货币资金为{second}。'
        def position(literal,action):
            lo=text.index(literal)
            return {'target':{'span':[lo,lo+len(literal)]},'action':action,'expected':str(a),
                    'period':f'{year+1}'+end[4:],'old_period':end,'start':None}
        update=position(first,'update')
        for other in (position(second,'retain'),position(second,'unresolved'),None):
            edits,reason=bound_period_edits(text,[update,*([other] if other else [])])
            self.assertIsNone(edits);self.assertEqual(reason,'financial_period_shared_with_retained_or_unknown_value')
