"""C1 tests-first: B found unregistered body periods (530/156 old positions).

Only PR0-generated entities/periods are used. These are mechanism probes, not
copies of private project text or independent answers from the candidate.
"""
import unittest
from datetime import date
from .fixtures import generate
from .raw_sources import from_fixture
from bondbuddy_file_authoring import financial_occurrences as f


def literal(value):
    d=date.fromisoformat(value)
    return f'{d.year}年{d.month}月{d.day}日'


def previous_end(x):
    d=date.fromisoformat(x.data['target']['details']['target_reporting_periods'][0]['end'])
    return d.replace(year=d.year-1).isoformat()


def locked(x,source=True):
    layouts=[{'file':'original.docx','blocks':f.layout_document(x.original._element.body)}]
    if source:layouts.append({'file':'notes.docx','financial':True,'blocks':f.layout_document(x.source._element.body)})
    return f.build_plan(x.data,layouts)


def requirements(plan,block):
    return [p for p in plan['positions'] if p.get('requirement_type')=='report_period' and p.get('block')==block]


class PeriodInventoryTests(unittest.TestCase):
    def test_unbound_body_period_is_frozen_before_model_and_survives_deletion(self):
        # B category: a date-only report declaration was absent from the plan.
        for transform in ('identity','rename','scale','perturb','quarter','half','unit','precision','columns','sections'):
            for case in ('update','correct','missing','ambiguous'):
                with self.subTest(transform=transform,case=case):
                    x=generate(transform=transform,case=case)
                    end=previous_end(x)
                    para=x.original.add_paragraph('本节报告期间为'+literal(end)+'。')
                    block=len(x.original._element.body)-2
                    plan=locked(x);selected=requirements(plan,block)
                    self.assertEqual(len(selected),1)
                    self.assertEqual(selected[0]['action'],'unresolved')
                    self.assertIsNone(selected[0]['expected'])
                    self.assertEqual(selected[0]['reason'],'financial_period_binding_unconfirmed')
                    ids={p['id'] for p in plan['positions']}
                    x.original._element.body.remove(para._element)
                    report=f.audit(plan,f.layout_document(x.original._element.body))
                    self.assertEqual({p['id'] for p in report['positions']},ids)
                    self.assertEqual(report['total'],len(ids))

    def test_correct_standalone_period_does_not_authorize_an_unbound_rewrite(self):
        x=generate(case='correct')
        end=x.data['target']['details']['target_reporting_periods'][0]['end']
        para=x.original.add_paragraph('本节报告期间为'+literal(end)+'。');before=f.serialized(x.original._element)
        plan=locked(x);report=f.repair_document(x.original._element,plan,'Synthetic C1',from_fixture(x))
        self.assertEqual(f.serialized(x.original._element),before)
        self.assertEqual(para.text,'本节报告期间为'+literal(end)+'。')
        self.assertTrue(any(p.get('requirement_type')=='report_period' and p['verdict']=='unresolved' for p in report['positions']))

    def test_missing_source_and_multiple_cutoffs_stay_explicitly_pending(self):
        x=generate(case='missing');ends=[previous_end(x),x.data['target']['details']['target_reporting_periods'][0]['end']]
        x.original.add_paragraph('本节涉及'+literal(ends[0])+'及'+literal(ends[1])+'两个报告时点。')
        block=len(x.original._element.body)-2;plan=locked(x,source=False);selected=requirements(plan,block)
        self.assertEqual(len(selected),2);self.assertEqual(len({p['id'] for p in selected}),2)
        self.assertTrue(all(p['expected'] is None and p['action']=='unresolved' for p in selected))

    def test_event_entity_and_nonfinancial_dates_do_not_expand_financial_requirements(self):
        x=generate();end=previous_end(x);text=literal(end)
        x.original.add_paragraph('发行人于'+text+'成立。');event=len(x.original._element.body)-2
        name=x.data['target']['issuer_name'].replace('有限公司',text+'有限公司')
        x.data['target']['issuer_name']=name;x.original.paragraphs[0].text=name;x.source.paragraphs[0].text=name
        x.original.add_paragraph(name+'财务信息说明。');entity=len(x.original._element.body)-2
        x.original.add_paragraph('第七节 法律文件','Heading 1')
        x.original.add_paragraph('本节文件日期为'+text+'。');outside=len(x.original._element.body)-2
        plan=locked(x)
        for block in (event,entity,outside):self.assertFalse(requirements(plan,block))

    def test_a_period_already_bound_to_a_frozen_fact_is_not_duplicated(self):
        x=generate();end=previous_end(x)
        x.original.add_paragraph('截至'+literal(end)+'，发行人资产总计为0万元。');block=len(x.original._element.body)-2
        plan=locked(x)
        self.assertTrue(any(p['kind']=='prose' and p.get('block')==block for p in plan['positions']))
        self.assertFalse(requirements(plan,block))


if __name__=='__main__':unittest.main()
