import tempfile
import unittest
from pathlib import Path
from lxml import etree

from scripts.eval.fixtures.synthetic import make_fixture as fixture
from scripts.eval.scorers.update import docx_model, gates
from scripts.eval.tests.test_update_docx_model import document, write_document


class ContentsGateTest(unittest.TestCase):
    def structure(self, specs):
        tree, body = document()
        for kind, value in specs:
            if kind == 'field':
                paragraph = fixture.word('p', body)
                field = fixture.word('fldSimple', paragraph, instr='TOC \\o "1-3"')
                fixture.word('t', fixture.word('r', field)).text = value
            elif kind in ('field_begin', 'field_end'):
                paragraph = fixture.word('p', body)
                if kind == 'field_begin':
                    fixture.word('fldChar', fixture.word('r', paragraph), fldCharType='begin')
                    fixture.word('instrText', fixture.word('r', paragraph)).text = ' TOC '
                    fixture.word('fldChar', fixture.word('r', paragraph), fldCharType='separate')
                fixture.word('t', fixture.word('r', paragraph)).text = value
                if kind == 'field_end':
                    fixture.word('fldChar', fixture.word('r', paragraph), fldCharType='end')
            else:
                paragraph = fixture.paragraph(body, value, 'ContentsItem' if kind == 'styled_entry' else 'BodyText')
                if kind in ('chapter', 'subheading'):
                    props = paragraph.find(f'{{{fixture.W}}}pPr')
                    fixture.word('outlineLvl', props, val=0 if kind == 'chapter' else 1)
        styles = etree.fromstring(fixture.styles())
        base_style = fixture.word('style', styles, type='paragraph', styleId='ContentsBase')
        fixture.word('name', base_style, val='TOC 1')
        item_style = fixture.word('style', styles, type='paragraph', styleId='ContentsItem')
        fixture.word('name', item_style, val='Indented Contents')
        fixture.word('basedOn', item_style, val='ContentsBase')
        with tempfile.TemporaryDirectory() as work:
            path = write_document(Path(work) / 'sample.docx', tree, extras={'word/styles.xml': styles})
            sample = docx_model.read_docx(path)
            result = gates.evaluate_gates({'pending_policy': 'other'}, None, sample, sample, None,
                                          base_path=path, output_path=path)
        return result['hard_gates']['structure_preserved'], result['details']['empty_chapter_slots'], len(sample['toc'])

    def test_real_contents_chapter_is_filled_by_its_own_word_toc_field_or_style(self):
        for kind in ('field', 'styled_entry'):
            with self.subTest(kind=kind):
                self.assertEqual(self.structure([('chapter', '目　录'), (kind, '合成财务信息……5'),
                                                 ('chapter', '经营情况'), ('body', '真实业务内容。')]), ('pass', [], 1))
        self.assertEqual(self.structure([('chapter', '目录'), ('field_begin', ''), ('field_end', '合成财务信息……5')]),
                         ('pass', [], 1))

    def test_empty_contents_and_unmarked_static_title_do_not_qualify_as_entries(self):
        for blocks in ([], [('body', '合成财务信息……5')], [('subheading', '合成财务信息')],
                       [('field', '')], [('styled_entry', '……5')]):
            with self.subTest(blocks=blocks):
                self.assertEqual(self.structure([('chapter', '目录'), *blocks]), ('fail', [1], 0))

    def test_toc_entry_in_another_section_does_not_fill_the_contents_chapter(self):
        for kind in ('chapter', 'subheading'):
            with self.subTest(kind=kind):
                state, empty, count = self.structure([('chapter', '目录'), (kind, '附录资料'),
                                                      ('field', '合成财务信息……5')])
                self.assertEqual((state, count), ('fail', 1))
                self.assertIn(1, empty)
        self.assertEqual(self.structure([('chapter', '目录'), ('chapter', '目录'),
                                         ('field', '合成财务信息……5')]), ('fail', [1], 1))

    def test_equal_display_text_never_moves_word_field_evidence_to_another_section(self):
        entry = '合成财务信息……5'
        self.assertEqual(self.structure([('chapter', '目录'), ('body', entry),
                                         ('chapter', '附录资料'), ('field', entry), ('body', '真实附录内容。')]),
                         ('fail', [1], 1))
        self.assertEqual(self.structure([('chapter', '普通章节'), ('body', entry),
                                         ('chapter', '目录'), ('field', entry)]), ('pass', [], 1))
        self.assertEqual(self.structure([('chapter', '目录'), ('body', entry),
                                         ('chapter', '普通章节'), ('field', entry)]), ('fail', [1, 2], 1))

    def test_heading_containing_contents_word_does_not_turn_other_chapters_into_an_index(self):
        for title in ('经营情况', '产品目录', '目录编制说明'):
            with self.subTest(title=title):
                self.assertEqual(self.structure([('chapter', title), ('field', '合成财务信息……5')]), ('fail', [1], 1))
        self.assertEqual(self.structure([('chapter', '普通章节'), ('subheading', '目录'),
                                         ('field', '合成财务信息……5')]), ('fail', [1], 1))
        self.assertEqual(self.structure([('chapter', '普通章节'), ('field', '……5')]), ('fail', [1], 0))
