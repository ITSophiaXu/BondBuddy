import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from docx import Document

from bondbuddy_file_authoring import direct_obligations as ob, direct_protection as word


ISSUER='合成城乡建设有限公司'
REGISTERED='合成交通发展（集团）有限责任公司'
MISPRINT=REGISTERED.replace('有限责任公司','有发限责任公司')
GUARANTEE='提供全额无条件不可撤销连带责任保证担保'
CLAIM='截至本募集说明书签署之日，公司董事会成员3人、监事会成员1人，人员简历详见发行人基本情况。'


def grid(doc,rows):
    table=doc.add_table(rows=len(rows),cols=len(rows[0]))
    for r,row in zip(table.rows,rows):
        for cell,txt in zip(r.cells,row):
            cell.text=txt


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


class HistoricalIdentity(unittest.TestCase):
    def job(self,cover=MISPRINT,detail=REGISTERED,declaration=REGISTERED,term=REGISTERED,claim=CLAIM,
            roster=(('甲某','董事'),('乙某','外部董事')),prior_intro='目前，发行人董事会共有2名董事。',
            caption='表4-1 发行人董事、监事及高管人员基本情况表',role='董事会',charter=3,resolution='',
            term_prefix='本期债券设定保证担保，由',term_detail='',term_title='2035年非公开发行公司债券（第一期）'):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        d=Document()
        for line in (ISSUER,'2035年非公开发行公司债券（第一期）','募集说明书'):
            d.add_paragraph(line)
        grid(d,[['本期发行金额','10亿元'],['增信情况',cover+GUARANTEE],['发行人',ISSUER]])
        d.add_paragraph('签署日期： 年 月 日')
        d.add_paragraph('一、本期债券条款')
        d.add_paragraph(term_prefix+term+GUARANTEE+'。')
        if term_detail:
            d.add_paragraph('（三）本期债券的主要条款')
            d.add_paragraph('1、发行主体：'+ISSUER+'。')
            d.add_paragraph('2、债券名称：'+ISSUER+term_title+'。')
            d.add_paragraph('14、担保方式：由'+term_detail+GUARANTEE+'。')
        d.add_paragraph('根据发行人《公司章程》，公司董事会由'+str(charter)+'名董事组成。')
        d.add_paragraph('第四节 发行人基本情况')
        d.add_paragraph('一、发行人董事、监事和高级管理人员的情况')
        d.add_paragraph(prior_intro)
        d.add_paragraph(caption)
        grid(d,[['职务','姓名','性别','职务'],*[[role if i==0 else '',name,'女',title]
             for i,(name,title) in enumerate(roster)],['高级管理人员','甲某','女','总经理、董事']])
        d.add_paragraph('三、关联方、关联关系及关联交易')
        d.add_paragraph('（一）关联方')
        d.add_paragraph('4、发行人的董事、监事和高级管理人员')
        d.add_paragraph(claim)
        if resolution:
            d.add_paragraph(resolution)
        d.add_paragraph('第七节 增信情况')
        d.add_paragraph('一、增信基本情况')
        d.add_paragraph('本期债券由'+declaration+GUARANTEE+'。')
        d.add_paragraph('表7-1 担保人基本情况简介')
        grid(d,[['注册名称',detail],['法定代表人','陈某']])
        d.save(root/'base.docx')
        rule='保留相互冲突的值、版本、时点和来源。'
        (root/'rule.md').write_text(rule,encoding='utf-8')
        old=[dict(end='2035-06-30',scope='consolidated')]
        material=dict(path='base.docx',role='historical',sha256=digest(root/'base.docx'),
                      source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=old))
        data=dict(materials=[material],knowledge=[dict(local_path='rule.md',path='knowledge/common.md',sha256=digest(root/'rule.md'))],
                  input_hash='3'*64,baseline_path='base.docx',baseline_sha256=material['sha256'],source_reporting_periods=old,
                  target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=[dict(end='2035-09-30',scope='consolidated')])))
        (root/'input.json').write_text(json.dumps(data),encoding='utf-8')
        paths=ob.prepare(root)
        operations=json.loads((root/paths['plan']).read_bytes())['operations']
        items=[o for o in json.loads((root/paths['ledger']).read_bytes())['obligations'] if o['kind']=='historical_identity_disclosure']
        word.apply_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',operations)
        return root,items,Document(root/'clean.docx'),operations

    def test_exact_corporate_suffix_misprint_is_corrected_in_original_cell_and_reversible(self):
        root,items,d,ops=self.job()
        self.assertEqual(d.tables[0].cell(1,1).text,REGISTERED+GUARANTEE)
        self.assertEqual([o['reason'] for o in items if o['location'].startswith('docx/t/')],['historical_guarantor_name_spelling'])
        self.assertEqual(word.verify_protected_edits(root/'base.docx',root/'marked.docx',root/'clean.docx','QA',ops)['status'],'passed')

    def test_legal_names_retained_as_unresolved_and_ambiguous_evidence_is_not_a_correction(self):
        other='合成轨道运输有限公司'
        for legal in (other,REGISTERED.replace('有限责任公司','股份有限公司')):
            with self.subTest(legal=legal):
                root,items,d,ops=self.job(cover=legal)
                text=d.tables[0].cell(1,1).text
                self.assertTrue(text.startswith(legal+GUARANTEE))
                self.assertIn(REGISTERED,text)
                self.assertIn('待核实',text)
        for opts in ({'cover':REGISTERED},{'declaration':other},{'term':other},
                     {'term_prefix':'上期债券设定保证担保，由'},{'term_prefix':'本期债券拟由'},{'term_detail':other}):
            with self.subTest(opts=opts):
                _,rows,document,_=self.job(**opts)
                self.assertFalse(any(o['location'].startswith('docx/t/') for o in rows))
                self.assertEqual(document.tables[0].cell(1,1).text,opts.get('cover',MISPRINT)+GUARANTEE)

    def test_signing_day_claim_distinguishes_named_incumbents_and_charter_seats(self):
        root,items,d,ops=self.job()
        board,=[o for o in items if o['reason']=='historical_director_count_basis']
        self.assertIn('实名',board['expected'])
        self.assertIn('2人',board['expected'])
        self.assertIn('3席',board['expected'])
        self.assertIn('签署日',board['expected'])
        self.assertFalse(board['expected'].startswith('截至本募集说明书签署之日，公司董事会成员3人'))
        self.assertIn('监事会成员1人，人员简历详见发行人基本情况。',board['expected'])
        check=ob.verify(root,root/'clean.docx')
        self.assertTrue(check['ok'],check['issues'])
        self.assertIn(board['gap_summary'],[p.get('disclosure') for p in check['pending']])
        p=next(p for p in d.paragraphs if p.text==board['expected'])
        p.text=CLAIM
        d.save(root/'tampered.docx')
        self.assertFalse(ob.verify(root,root/'tampered.docx')['ok'])

    def test_self_reported_names_and_counts_cannot_authorize_word_changes(self):
        root,items,d,ops=self.job()
        for item in items:
            with self.subTest(item=item['reason']):
                op=copy.deepcopy(next(o for o in ops if o['obligation_id']==item['id']))
                op['new']=op['field_binding']['new']='未经原件证明的替换'
                with self.assertRaisesRegex(ValueError,'FIELD_AUTHORITY'):
                    word.apply_protected_edits(root/'base.docx',root/'bad-rev.docx',root/'bad-clean.docx','QA',[op])

    def test_distinct_historical_counts_and_unfilled_seat_remain_open(self):
        for opts in ({'charter':4},{'resolution':'签署日前尚未完成增补。'},
                     {'resolution':'子公司截至签署日实有3名董事。'}):
            with self.subTest(opts=opts):
                _,items,_,_=self.job(**opts)
                self.assertTrue(any(o['reason']=='historical_director_count_basis' for o in items))

    def test_equal_counts_subsidiaries_candidates_and_earlier_dated_rosters_are_not_contradictions(self):
        for opts in ({'claim':CLAIM.replace('成员3人','成员2人')},
                     {'caption':'表4-1 子公司董事、监事及高管人员基本情况表'},
                     {'roster':(('甲某','董事候选人'),('乙某','外部董事'))},
                     {'prior_intro':'截至2030年12月末，发行人董事会共有2名董事。'},
                     {'claim':CLAIM+'签署前已增补一名董事，签署日实有3名董事。'},
                     {'resolution':'公司已按任免决定补选，签署日实有3名董事。'}):
            with self.subTest(opts=opts):
                _,items,_,_=self.job(**opts)
                self.assertFalse(any(o['reason']=='historical_director_count_basis' for o in items))

    def test_disputed_or_retracted_signing_counts_do_not_discharge_the_historical_gap(self):
        for text,unresolved in (
                ('人事部门已否认“签署日实有3名董事”的说法。',True),
                ('签署日实有3名董事的说法已被撤回。',True),
                ('签署日实有3名董事，上述结论已被撤回。',True),
                ('此前人事部门表示，签署日实有3名董事。该人数认定已被撤回。',True),
                ('据其他公司任免文件，签署日实有3名董事。',True),
                ('根据发行人董事名册，签署日发行人实有3名董事。该人数认定已被撤回。',True),
                ('根据'+ISSUER+'任免文件核定，'+ISSUER+'签署日实有3名董事。',False),
                ('根据发行人董事任免文件，签署日发行人实有3名董事。',False)):
            with self.subTest(text=text):
                root,items,doc,_=self.job(resolution=text)
                self.assertEqual(any(o['reason']=='historical_director_count_basis' for o in items),unresolved)
                check=ob.verify(root,root/'clean.docx')
                self.assertTrue(check['ok'],check['issues'])
                self.assertEqual(any(o.get('reason')=='historical_director_count_basis' for o in check['pending']),unresolved)


class IssuerRepresentative(unittest.TestCase):
    rule='中期依据对应报表与附注；工商依据官方登记/章程。保留相互冲突的值、版本、时点和来源。'

    def job(self, note_owner=ISSUER, date='2036年1-9月', note_field='法人代表：周明',
            before_field=(), after_field=(), rule=None, old='郑云', extra=(), note_intro=()):
        area=tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root=Path(area.name)
        base=Document()
        old_field='法定代表人：'+old
        fields=('第二节 发行条款','一、发行人基本情况','发行人名称：'+ISSUER,old_field,
                '第四节 发行人基本情况','名称：'+ISSUER,'注册地址：星河路',old_field,
                '第十一节 本期债券发行的有关机构','（一）发行人','名称：'+ISSUER,old_field,
                '（二）主承销商','名称：合成证券有限公司','法定代表人：秦平',
                '第十二节 声明及签署','名称：'+ISSUER,'法定代表人（签字）：________',
                '第十三节 备查文件','名称：'+ISSUER,old_field,
                '一、附录：历史示例','（一）发行人','名称：'+ISSUER,'法定代表人：温青')
        for line in fields:
            base.add_paragraph(line)
        base.save(root/'old.docx')
        notes=Document()
        for line in (note_owner+date+'财务报表附注',*note_intro,'一、公司基本情况','（一）公司概况',
                     '公司名称：'+note_owner,*before_field,note_field,*after_field,'二、财务报表编制基础',*extra):
            notes.add_paragraph(line)
        notes.save(root/'current.docx')
        (root/'rule.md').write_text(self.rule if rule is None else rule,encoding='utf-8')
        src=[dict(start='2036-01-01',end='2036-06-30',period_kind='interim',scope='consolidated')]
        target=[dict(start='2036-01-01',end='2036-09-30',period_kind='interim',scope='consolidated')]
        raw=dict(baseline_path='old.docx',baseline_sha256=digest(root/'old.docx'),input_hash='4'*64,
                 source_reporting_periods=src,target=dict(issuer_name=ISSUER,details=dict(target_reporting_periods=target)),
                 materials=[dict(path='old.docx',role='historical',sha256=digest(root/'old.docx'),
                                 source_information=dict(issuer_name=ISSUER,relation='same_issuer',reporting_periods=src)),
                            dict(path='current.docx',role='notes',sha256=digest(root/'current.docx'))],
                 knowledge=[dict(path='knowledge/common.md',local_path='rule.md',sha256=digest(root/'rule.md'))])
        (root/'input.json').write_text(json.dumps(raw),encoding='utf-8')
        files=ob.prepare(root)
        ops=json.loads((root/files['plan']).read_bytes())['operations']
        items=[x for x in json.loads((root/files['ledger']).read_bytes())['obligations']
               if x['reason']=='issuer_legal_representative_source_difference']
        word.apply_protected_edits(root/'old.docx',root/'marked.docx',root/'clean.docx','QA',ops)
        return root,items,ops

    def test_conflict_is_disclosed_at_each_current_issuer_field_and_in_the_delivery_summary(self):
        root,items,ops=self.job()
        self.assertEqual(len(items),4)
        doc=Document(root/'clean.docx')
        body=[p.text for p in doc.paragraphs]
        for i in [i for i,line in enumerate(body) if line=='法定代表人：郑云']:
            self.assertIn('周明',body[i+1])
        for original in ('法定代表人（签字）：________','法定代表人：秦平','法定代表人：温青'):
            self.assertEqual(body.count(original),1)
        checked=ob.verify(root,root/'clean.docx')
        self.assertTrue(checked['ok'],checked['issues'])
        pending=[p for p in checked['pending'] if p['reason']=='issuer_legal_representative_source_difference']
        self.assertEqual(len(pending),4)
        for row in pending:
            for term in ('原稿','郑云','2036','附注','周明','工商登记','签署日','待核'):
                self.assertIn(term,row['disclosure'])
        self.assertEqual(word.verify_protected_edits(root/'old.docx',root/'marked.docx',root/'clean.docx','QA',ops)['status'],'passed')

    def test_equal_or_unsupported_financial_profile_does_not_change_issuer_identity(self):
        for args in ({'old':'周明'}, {'date':'2036年1-6月'}, {'note_owner':'合成轨交有限公司'},
                     {'note_field':'法人代表：暂未确定'}, {'before_field':['（二）子公司基本情况']},
                     {'before_field':['以下仅为示例。']}, {'after_field':['上述法定代表人信息已撤回。']},
                     {'note_intro':['第一章 历史示例']},
                     {'before_field':['下列公司登记信息截至2035年12月31日。']},
                     {'before_field':['截至2034年6月末，公司登记信息如下。']},
                     {'after_field':['上述法定代表人已不再任职。']},
                     {'rule':'已废止：'+self.rule},
                     {'rule':'核对报表合计。'}):
            with self.subTest(args=args):
                _,items,_=self.job(**args)
                self.assertEqual(items,[])

    def test_scoped_registry_record_can_resolve_registration_but_not_signing_authority(self):
        registration=('企业登记信息查询单','企业名称：'+ISSUER,'登记机关：星河市市场监督管理局',
                      '信息截至日期：2036年9月30日','法定代表人：周明')
        for contents,expected in ((registration,True),(registration[:-2]+('信息截至日期：2035年9月30日',registration[-1]),False),
                                  (registration+('本查询单已作废。',),False),
                                  (('示例：企业登记信息查询单',*registration[1:]),False),
                                  (('以下为企业登记查询单示例。',*registration),False)):
            with self.subTest(contents=contents):
                _,rows,_=self.job(extra=contents)
                self.assertEqual(len(rows),4)
                for row in rows:
                    self.assertEqual('工商登记资料列示' in row['expected'],expected)
                    self.assertEqual('工商登记的法定代表人待核实' in row['expected'],not expected)
                    self.assertIn('签署人身份及授权资格待核实',row['expected'])

    def test_later_registry_withdrawal_follows_the_referenced_record_beyond_its_fields(self):
        registration=('企业登记信息查询单','企业名称：'+ISSUER,'登记机关：星河市市场监督管理局',
                      '信息截至日期：2036年9月30日','法定代表人：周明')
        other=('企业登记信息查询单','企业名称：合成轨交有限公司','登记机关：星河市市场监督管理局',
               '信息截至日期：2036年9月30日','法定代表人：许平')
        prior=registration[:-2]+('信息截至日期：2035年9月30日','法定代表人：许平')
        for later,valid in ((('本查询单未被作废。',),True),
                            (('以上为登记机关提供的查询记录。','本查询单已被作废。'),False),
                            (('第三节 补充说明','上述企业登记信息查询单已撤回。'),False),
                            (('第三节 补充说明','上述查询单并未被撤回。'),True),
                            (('更正说明：本查询单未被作废。',),True),
                            (('更正说明：本查询单已被作废。',),False),
                            (('第三节 补充说明','上述查询单原未被作废，但现已撤回。'),False),
                            (('本查询单仅供示范。',),False),
                            (('第三节 补充说明','如需撤回上述查询单，应通知登记机关。'),True),
                            ((*other,'上述查询单已被撤回。'),True),
                            ((*prior,'第三节 补充说明','信息截至2036年9月30日的查询单已作废。'),False),
                            ((*prior,'第三节 补充说明','信息截至2035年9月30日的查询单已作废。'),True),
                            ((*prior,'第三节 补充说明','2036年9月30日，上述查询单已作废。'),True),
                            ((*other,'第三节 补充说明',ISSUER+'的企业登记信息查询单已作废。'),False)):
            with self.subTest(later=later):
                root,rows,_=self.job(extra=(*registration,*later))
                self.assertEqual(len(rows),4)
                checked=ob.verify(root,root/'clean.docx')
                self.assertTrue(checked['ok'],checked['issues'])
                actual=[p for p in checked['pending'] if p['reason']=='issuer_legal_representative_source_difference']
                self.assertEqual(len(actual),4)
                self.assertTrue(all(('工商登记资料列示' in p['disclosure'])==valid for p in actual))

    def test_later_profile_withdrawal_distinguishes_subject_names_and_negation(self):
        for options,valid in (({'after_field':['上述法定代表人信息未被撤回。']},True),
                              ({'extra':['上述法定代表人信息已撤回。']},False),
                              ({'extra':['公司概况中所列法人代表周明的记载已撤回。']},False),
                              ({'extra':['发行人未撤回上述法定代表人信息。']},True),
                              ({'after_field':['上述信息已撤回。']},False),
                              ({'extra':['上述法定代表人信息起初未撤回，但现已正式撤回。']},False),
                              ({'extra':['合成轨交有限公司的上述法定代表人信息已撤回。']},True),
                              ({'extra':['公司概况中所列法人代表许平的记载已撤回。']},True),
                              ({'extra':['（一）子公司情况','公司名称：合成轨交有限公司',
                                         '法人代表：许平','上述法定代表人信息已撤回。']},True)):
            with self.subTest(options=options):
                root,rows,_=self.job(**options)
                self.assertEqual(len(rows),4 if valid else 0)
                actual=Document(root/'clean.docx')
                self.assertEqual(any('工商登记的法定代表人待核实' in p.text for p in actual.paragraphs),valid)

    def test_profile_cutoff_and_future_effective_dates_bound_the_following_fields(self):
        for line,valid in (('截至上年末的公司基本情况如下。',False),
                           ('截至上一年末，公司法定代表人信息如下。',False),
                           ('以下为公司上年末的登记信息。',False),
                           ('自2037年1月1日起，公司基本情况如下。',False),
                           ('自2037年1月1日起，基本情况如下。',False),
                           ('以下登记资料自2037年1月1日起生效。',False),
                           ('截至2036年9月30日，公司基本情况如下。',True),
                           ('公司基本情况较上年末无变化。',True),
                           ('公司于2020年建立了登记档案。',True)):
            with self.subTest(line=line):
                root,rows,ops=self.job(before_field=[line])
                self.assertEqual(len(rows),4 if valid else 0)
                checked=ob.verify(root,root/'clean.docx')
                if valid:
                    self.assertTrue(checked['ok'],checked['issues'])
                else:
                    # This fixture has no independent current financial edit. The product
                    # must not publish the untouched draft as a completed update.
                    self.assertEqual(ops,[])
                    self.assertEqual({e['code'] for e in checked['issues']},
                                     {'no_financial_disclosures_identified','no_verified_current_period_edits'})
                    self.assertEqual([p.text for p in Document(root/'clean.docx').paragraphs],
                                     [p.text for p in Document(root/'old.docx').paragraphs])
