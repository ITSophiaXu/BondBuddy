"""Independent golden OOXML structure cases before a pure iteration change.

Expected paragraph order, nested table membership and protected structure are
specified here explicitly. They are not produced by the signature function.
"""
import unittest
from lxml import etree as E
from bondbuddy_file_authoring.check import signature
from bondbuddy_file_authoring.word_patch import q

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
FOREIGN = 'urn:bondbuddy:synthetic-signature-extension'


def child(parent, name, text=None):
    node = E.SubElement(parent, q(name))
    if text is not None:
        node.text = text
    return node


def paragraph(parent, value):
    node = child(parent, 'p')
    child(child(node, 'r'), 't', value)
    return node


def canonical(*nodes):
    return [E.tostring(node, method='c14n') for node in nodes]


class SignatureIterationEquivalenceTests(unittest.TestCase):
    def test_explicit_nested_tables_tabs_breaks_and_protected_structure(self):
        for prefix in ('w', 'word', 'a'):
            with self.subTest(prefix=prefix):
                doc = E.Element(q('document'), nsmap={prefix: W, 'foreign': FOREIGN})
                body = child(doc, 'body')
                start = paragraph(body, '甲')
                run = child(start, 'r')
                child(run, 'tab')
                child(run, 't', '乙')
                child(run, 'br')
                child(run, 't', '丙')
                child(run, 'cr')
                child(run, 't', '丁')
                table = child(body, 'tbl')
                grid = child(table, 'tblGrid')
                first = child(grid, 'gridCol')
                second = child(grid, 'gridCol')
                row = child(table, 'tr')
                left = child(row, 'tc')
                props = child(left, 'tcPr')
                span = child(props, 'gridSpan')
                span.set(q('val'), '1')
                merge = child(props, 'vMerge')
                merge.set(q('val'), 'restart')
                paragraph(left, '表甲')
                right = child(row, 'tc')
                paragraph(right, '表乙')
                nested = child(right, 'tbl')
                nested_grid = child(child(nested, 'tblGrid'), 'gridCol')
                nested_row = child(nested, 'tr')
                paragraph(child(nested_row, 'tc'), '内表')
                paragraph(body, '尾')
                section = child(body, 'sectPr')
                child(section, 'pgSz').set(q('w'), '12240')
                E.SubElement(body, '{' + FOREIGN + '}gridCol')
                before = E.tostring(doc)
                table_result = [[(2, ['表甲', '表乙内表'])], [(1, ['内表'])]]
                self.assertEqual(signature(doc), (
                    ['甲\t乙\n丙\n丁', '表甲', '表乙', '内表', '尾'],
                    table_result,
                    canonical(first, second, span, merge, nested_grid, section)))
                self.assertEqual(signature(table), (
                    ['表甲', '表乙', '内表'], table_result,
                    canonical(first, second, span, merge, nested_grid)))
                self.assertEqual(signature(right), (
                    ['表乙', '内表'], [[(1, ['内表'])]], canonical(nested_grid)))
                self.assertEqual(signature(start), (['甲\t乙\n丙\n丁'], [], []))
                self.assertEqual(signature(section), ([], [], canonical(section)))
                self.assertEqual(signature(E.Element(q('document'))), ([], [], []))
                self.assertEqual(E.tostring(doc), before)

    def test_inline_objects_nested_paragraphs_and_revision_text_keep_order(self):
        for prefix in ('w', 'word', 'a'):
            with self.subTest(prefix=prefix):
                doc = E.Element(q('document'), nsmap={prefix: W, 'foreign': FOREIGN})
                body = child(doc, 'body')
                main = paragraph(body, '前')
                drawing = child(child(main, 'r'), 'drawing')
                paragraph(drawing, '图')
                drawing.append(E.Comment('synthetic preserved object comment'))
                pict = child(child(main, 'r'), 'pict')
                paragraph(pict, '景')
                obj = child(child(main, 'r'), 'object')
                paragraph(obj, '物')
                child(child(child(main, 'del'), 'r'), 'delText', '旧字不作显示文本')
                child(child(child(main, 'ins'), 'r'), 't', '新')
                E.SubElement(main, '{' + FOREIGN + '}t').text = '外部扩展不当作Word文本'
                paragraph(body, '后')
                before = E.tostring(doc)
                expected_structure = canonical(drawing, pict, obj)
                self.assertEqual(signature(doc), (
                    ['前图景物新', '图', '景', '物', '后'], [], expected_structure))
                self.assertEqual(signature(main), (
                    ['前图景物新', '图', '景', '物'], [], expected_structure))
                self.assertEqual(signature(drawing), (['图'], [], canonical(drawing)))
                self.assertEqual(E.tostring(doc), before)


if __name__ == '__main__':
    unittest.main()
