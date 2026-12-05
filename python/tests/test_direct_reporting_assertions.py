import hashlib
import json
import unittest

from docx import Document
from openpyxl import load_workbook

from bondbuddy_file_authoring import direct_obligations as ob
from bondbuddy_file_authoring.direct_protection import apply_protected_edits, verify_protected_edits
from test_direct_component_share import grid
import test_direct_credit_disclosure_period as credit


ISSUER=credit.ISSUER
ISSUE=ISSUER+'2035年非公开发行公司债券（第三期）'
RULES=('重述、备考和合并范围变化分别保留。','中期依据对应报表与附注。','按附注和专项台账核对关系、金额、期限及口径。',
       '不把历史“无重大事项”当作当期证据。','从本期有效评级报告核对结论、含义、风险和跟踪安排。')
POINT='最近两年及一期末，发行人不存在为控股股东、实际控制人及其关联方违规提供担保的情况。'
DURING='（一）公司最近两年及一期内不存在资金被控股股东、实际控制人及其关联方违规占用，或者为控股股东、实际控制人提供担保的情形。'
SIGNING='截至本募集说明书签署之日，发行人不存在资金被控股股东、实际控制人及其关联方占用的情况。'
ERROR='报告期内，发行人无重要前期差错更正。'
FOOTNOTE='注：投资收益年末核算'
RATING=f'根据合成信用评级有限公司2035年5月10日出具的《{ISSUER}主体评级报告》，发行人主体评级为AA+，评级展望为稳定。'
SECURITY='本期债券无评级。'


class RollingAssertions(unittest.TestCase):
    def job(self, evidence=(), rules=RULES, positive_income=90, additional=(), title_lines=(ISSUE,),income_note=False):
        root,_,_=credit.CreditPeriod.job(self,entries=evidence,rules=rules,sites=(),independent=additional)
        draft=root/'draft.docx'
        doc=Document()
        for line in title_lines:
            doc.add_paragraph(line)
        doc.add_paragraph('募集说明书')
        grid(doc,[['发行人',ISSUER],['发行人主体信用等级','主体评级：AA+；评级展望：稳定'],
                  ['本期债券信用等级','本期债券无评级'],['主体评级机构','合成信用评级有限公司']])
        doc.add_heading('释义',level=1)
        doc.add_paragraph('在本募集说明书中，除非文中另有所指，下列词语具有如下含义：')
        grid(doc,[['发行人/本公司','指',ISSUER],['最近两年及一期','指','2033年度、2034年度和2035年1-6月']])
        for line in ('第四节 发行人基本情况','（四）发行人资金占用及担保情况',SIGNING,POINT,'八、发行人规范运作情况',DURING,
                     '第五节 发行人主要财务情况','（三）重要会计政策和会计估计变更','3、重要前期差错更正',ERROR,
                     '5、投资收益分析','表2-3 发行人近两年及一期投资收益明细','单位：万元'):
            doc.add_paragraph(line)
        grid(doc,[['项目','2035年1-6月','2034年度'],['投资处置收益','10.00','21.00'],['合计','10.00','21.00']])
        for line in (FOOTNOTE,'第六节 发行人及本期债券的资信情况','一、本期债券的信用评级情况',RATING,SECURITY):
            doc.add_paragraph(line)
        doc.save(draft)
        book=load_workbook(root/'current.xlsx')
        book['合并利润表'].append(['投资收益',positive_income,31])
        book.save(root/'current.xlsx')
        book.close()
        data=json.loads((root/'input.json').read_bytes())
        if income_note:
            notes=Document()
            notes.add_paragraph(ISSUER+'2035年1-9月财务报表附注')
            notes.add_paragraph('一、合并财务报表项目附注')
            notes.add_paragraph('除另有说明者外，金额单位为人民币万元。')
            notes.add_paragraph('（一）投资收益')
            grid(notes,[['项目','本期发生额','上期发生额'],['股利收入','40','20'],['处置收益','50','11'],['合计','90','31']])
            notes.save(root/'notes.docx')
            data['materials'].append(dict(path='notes.docx',role='notes'))
        for m in data['materials']:
            m['sha256']=hashlib.sha256((root/m['path']).read_bytes()).hexdigest()
        data['baseline_sha256']=data['materials'][0]['sha256']
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        bundle=ob.prepare(root)
        items=[i for i in json.loads((root/bundle['ledger']).read_bytes())['obligations'] if i['kind']=='reporting_assertion_scope']
        ops=json.loads((root/bundle['plan']).read_bytes())['operations']
        return root,{i['old']:i for i in items},ops

    def test_scoped_gaps_survive_physical_write_and_summary(self):
        root,items,ops=self.job()
        self.assertTrue({POINT,DURING,ERROR,FOOTNOTE,RATING,'募集说明书'} <= set(items),set(items))
        self.assertNotIn(SIGNING,items)
        marked,clean=root/'revised.docx',root/'clean.docx'
        self.assertEqual(apply_protected_edits(root/'draft.docx',marked,clean,'QA',ops)['status'],'passed')
        self.assertEqual(verify_protected_edits(root/'draft.docx',marked,clean,'QA',ops)['status'],'passed')
        check=ob.verify(root,clean)
        self.assertTrue(check['ok'],check['issues'])
        delivered={p['id']:p.get('disclosure') for p in check['pending']}
        lines=[p.text for p in Document(clean).paragraphs]
        for old,item in items.items():
            self.assertIn(old,lines)
            self.assertIn(item['expected'],lines)
            if item['disclosed_gap']:
                self.assertEqual(delivered[item['id']],item['expected'])
        self.assertIn('违规提供担保',items[POINT]['expected'])
        self.assertIn('期末',items[POINT]['expected'])
        self.assertIn('违规占用',items[DURING]['expected'])
        self.assertIn('提供担保',items[DURING]['expected'])
        self.assertNotIn('违规提供担保',items[DURING]['expected'])
        self.assertIn('重要前期差错更正',items[ERROR]['expected'])
        self.assertIn('900,000.00元',items[FOOTNOTE]['expected'])
        for text in ('2035年5月10日','AA+','稳定','债项','本期有效'):
            self.assertIn(text,items[RATING]['expected'])

    def test_new_evidence_must_match_scope_time_and_actor(self):
        point=f'截至2035年9月30日，{ISSUER}不存在为控股股东、实际控制人及其关联方违规提供担保的情况。'
        during=f'2035年1-9月，{ISSUER}不存在资金被控股股东、实际控制人及其关联方违规占用的情况。'
        yes=f'2035年1-9月，{ISSUER}曾为控股股东、实际控制人提供担保。'
        error=f'2035年1-9月，{ISSUER}发生重要前期差错更正。'
        _,items,_=self.job((point,during,yes,error))
        self.assertFalse(items[POINT]['disclosed_gap'])
        self.assertFalse(items[DURING]['disclosed_gap'])
        self.assertIn('曾为控股股东、实际控制人提供担保',items[DURING]['expected'])
        self.assertIn('发生重要前期差错更正',items[ERROR]['expected'])
        _,limited,_=self.job((point.replace('2035年9月30日','2035年6月30日'),during.replace(ISSUER,'其他股份有限公司'),
                             yes.replace('提供担保','违规提供担保').replace('曾为','不存在为').replace('。','的情况。'),
                             f'2035年1-9月，{ISSUER}未发生会计政策变更。'))
        self.assertTrue(all(limited[k]['disclosed_gap'] for k in (POINT,DURING,ERROR)))

    def test_retractions_and_unmandated_claims(self):
        confirm=f'2035年1-9月，{ISSUER}未发生重要前期差错更正。'
        _,items,_=self.job((confirm,'上述前期差错更正说明已作废。'))
        self.assertIn('待核',items[ERROR]['expected'])
        other=f'2035年1-9月，{ISSUER}曾为控股股东、实际控制人提供担保。'
        _,later,_=self.job((confirm,other,'上述前期差错更正说明已作废。'))
        self.assertIn('待核',later[ERROR]['expected'])
        _,without,_=self.job(rules=('参考资料的示例。',))
        self.assertFalse(without)

    def test_rating_report_validity_and_issue_binding(self):
        report=(ISSUER+'主体信用评级报告','评级机构：合成信用评级有限公司','报告出具日期：2035年9月8日',
                '主体评级：AAA；评级展望：正面','本期债券评级：AA+','本报告适用于'+ISSUE,
                '报告有效期：2035年9月8日至2036年9月7日')
        _,items,_=self.job(report)
        self.assertFalse(items[RATING]['disclosed_gap'])
        for expected in ('2035年9月8日','AAA','正面','债项评级为AA+'):
            self.assertIn(expected,items[RATING]['expected'])
        for changed in (report+('本评级报告已撤回。',),
                        (*report[:-1],'报告有效期：2035年10月8日至2036年9月7日'),
                        (*report[:5],'本报告适用于'+ISSUE.replace('第三期','第二期'),report[-1]),
                        (*report[:3],'担保人评级',*report[3:])):
            with self.subTest(changed=changed):
                _,uncertain,_=self.job(changed)
                self.assertTrue(uncertain[RATING]['disclosed_gap'])
        _,revoked,_=self.job(report,additional=(f'合成信用评级有限公司2035年9月8日签发的《{ISSUER}主体信用评级报告》已撤回。',))
        self.assertIn('已撤回',revoked[RATING]['expected'])
        self.assertTrue(revoked[RATING]['disclosed_gap'])

    def test_scoped_withdrawals_follow_the_same_actor_period_and_underlying_predicate(self):
        body='为控股股东、实际控制人提供担保'
        use='资金被控股股东、实际控制人及其关联方违规占用'
        error='重要前期差错更正'
        prefix='2035年7-9月，'+ISSUER
        claims=(prefix+'不存在'+use+'的情况。',prefix+'不存在'+body+'的情况。',prefix+'未发生'+error+'。')
        def withdraw(what):
            return ISSUER+'2035年7-9月'+what+'声明已经撤回，须重新核对。'
        for item,field in ((DURING,body),(DURING,use),(ERROR,error)):
            with self.subTest(field=field):
                root,items,ops=self.job(claims,additional=(withdraw(field),))
                self.assertTrue(items[item]['disclosed_gap'])
                self.assertIn('待核',items[item]['expected'])
                self.assertIn('confirmation.docx#docx/p/0',items[item]['evidence'])
                apply_protected_edits(root/'draft.docx',root/'marked.docx',root/'clean.docx','QA',ops)
                result=ob.verify(root,root/'clean.docx')
                self.assertTrue(result['ok'],result['issues'])
                self.assertIn(items[item]['expected'],[row.get('disclosure') for row in result['pending']])
        for notice in (withdraw(body).replace('2035','2034'),withdraw(body).replace(ISSUER,'其他股份有限公司'),
                       withdraw(body).replace('已经撤回','并未撤回'), '如果'+withdraw(body),
                       withdraw(body.replace('提供担保','违规提供担保'))):
            with self.subTest(notice=notice):
                _,items,_=self.job((*claims,notice))
                self.assertFalse(items[DURING]['disclosed_gap'])
                self.assertFalse(items[ERROR]['disclosed_gap'])
        _,items,_=self.job((*claims,'上述前期差错更正说明已作废。'),additional=(claims[-1],))
        self.assertFalse(items[ERROR]['disclosed_gap'])
        _,items,_=self.job((withdraw(error),),additional=claims)
        self.assertTrue(items[ERROR]['disclosed_gap'])

    def test_investment_item_confirmation_withdrawals_keep_the_independent_support(self):
        first='股利收入'
        other='处置收益'
        prefix='2035年1-9月，'+ISSUER+'的投资收益中仅'
        claim=prefix+first+'于年末核算。'
        notice=ISSUER+'2035年1-9月'+first+'于年末核算的确认已经撤回，另行更正。'
        def valid(entries,additional=()):
            root,items,ops=self.job(entries,additional=additional,income_note=True)
            item=items[FOOTNOTE]
            self.assertIn('股利收入400,000.00元',item['expected'])
            if item['disclosed_gap']:
                apply_protected_edits(root/'draft.docx',root/'marked.docx',root/'clean.docx','QA',ops)
                result=ob.verify(root,root/'clean.docx')
                self.assertTrue(result['ok'],result['issues'])
                self.assertIn(item['expected'],[row.get('disclosure') for row in result['pending']])
            return [name for name in (first,other) if '明确仅'+name+'于年末核算' in item['expected']]
        self.assertEqual(valid((claim,), (notice,)),[])
        self.assertEqual(valid((notice,), (claim,)),[])
        self.assertEqual(valid((claim,notice.replace('2035','2034'))),[first])
        self.assertEqual(valid((claim,notice.replace(first,other))),[first])
        self.assertEqual(valid((claim,notice.replace(ISSUER,'其他股份有限公司'))),[first])
        self.assertEqual(valid((claim,'如果'+notice)),[first])
        self.assertEqual(valid((claim,notice.replace('已经撤回','并未撤回'))),[first])
        self.assertEqual(valid((claim,'上述投资收益核算说明已撤回。'),(claim,)),[first])

    def test_split_cover_identifies_one_issue_and_rejects_ambiguous_titles(self):
        report=(ISSUER+'主体信用评级报告','评级机构：合成信用评级有限公司','报告出具日期：2035年9月8日',
                '主体评级：AAA；评级展望：正面','本期债券评级：AA+','本报告适用于'+ISSUE,
                '报告有效期：2035年9月8日至2036年9月7日')
        suffix=ISSUE.removeprefix(ISSUER)
        split=(ISSUER,'（住所：南堤大道）',suffix)
        root,items,ops=self.job(report,title_lines=split)
        self.assertFalse(items[RATING]['disclosed_gap'])
        for anchor in ('draft.docx#docx/p/0','draft.docx#docx/p/2'):
            self.assertIn(anchor,items[RATING]['evidence'])
        apply_protected_edits(root/'draft.docx',root/'marked.docx',root/'clean.docx','QA',ops)
        self.assertTrue(ob.verify(root,root/'clean.docx')['ok'])
        for ambiguous in ((*split,suffix.replace('第三期','第四期')),('另一投资发展有限公司',split[1],suffix)):
            _,items,_=self.job(report,title_lines=ambiguous)
            self.assertTrue(items[RATING]['disclosed_gap'])

    def test_illegal_and_all_guarantees_and_zero_income(self):
        during=f'2035年7-9月，{ISSUER}不存在为控股股东、实际控制人违规提供担保的情况。'
        all_groups=f'截至2035年9月30日，{ISSUER}不存在为控股股东、实际控制人及其关联方提供担保的情况。'
        _,items,_=self.job((during,all_groups),positive_income=0)
        self.assertFalse(items[POINT]['disclosed_gap'])
        self.assertTrue(items[DURING]['disclosed_gap'])
        self.assertNotIn(FOOTNOTE,items)
