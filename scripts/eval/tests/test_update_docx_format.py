import unittest
from io import BytesIO
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from scripts.eval.fixtures.synthetic import make_fixture as fixture
from scripts.eval.scorers.update.docx_format import FormatResolver, equivalent, number_display
from scripts.eval.scorers.update.docx_model import read_docx
from python.bondbuddy_file_authoring.word_patch import q, xml


def word(inner):
    wrapper = f'<w:root xmlns:w="{fixture.W}" xmlns:r="{fixture.R}">{inner}</w:root>'
    return xml(wrapper.encode())[0]


def paragraph(style=None, properties="", run_properties="", text="合成示例"):
    selector = f'<w:pStyle w:val="{style}"/>' if style else ""
    return word(f'<w:p><w:pPr>{selector}{properties}</w:pPr>'
                f'<w:r><w:rPr>{run_properties}</w:rPr><w:t>{text}</w:t></w:r></w:p>')


def parts(**overrides):
    with ZipFile(BytesIO(fixture.word_package(False, "【待人工确认】"))) as archive:
        result = {name: archive.read(name) for name in archive.namelist()}
    return {**result, **overrides}


class FormatTest(unittest.TestCase):
    def test_same_id_resolves_within_paragraph_character_and_table_chains(self):
        definitions = {
            "paragraph": ('<w:pPr><w:spacing w:line="360"/></w:pPr><w:rPr><w:sz w:val="24"/></w:rPr>',
                          '<w:pPr><w:jc w:val="both"/></w:pPr>'),
            "character": ('<w:rPr><w:sz w:val="30"/></w:rPr>', '<w:rPr><w:b/></w:rPr>'),
            "table": ('<w:rPr><w:sz w:val="22"/></w:rPr>',
                      '<w:tblStylePr w:type="firstRow"><w:pPr><w:jc w:val="center"/></w:pPr></w:tblStylePr>'),
        }
        table = word('<w:tbl><w:tblPr><w:tblStyle w:val="Shared"/><w:tblLook w:firstRow="1"/></w:tblPr>'
                     '<w:tr><w:tc><w:p><w:r><w:t>甲</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')
        for order in permutations(definitions):
            with self.subTest(order=order):
                styles = []
                for kind in order:
                    base, child = definitions[kind]
                    styles.extend([f'<w:style w:type="{kind}" w:styleId="Base">{base}</w:style>',
                                   f'<w:style w:type="{kind}" w:styleId="Shared"><w:basedOn w:val="Base"/>{child}</w:style>'])
                resolver = FormatResolver({"word/styles.xml": word("<w:styles>" + "".join(styles) + "</w:styles>")})
                body = resolver.paragraph(paragraph("Shared"))
                emphasis = resolver.paragraph(paragraph("Shared", run_properties='<w:rStyle w:val="Shared"/>'))
                cell = resolver.paragraph(next(table.iter(q("p"))))
                self.assertEqual((body["align"], body["line"], body["font_size_pt"]), ("both", 360, 12))
                self.assertEqual((emphasis["align"], emphasis["font_size_pt"], emphasis["bold"]), ("both", 15, True))
                self.assertEqual((cell["align"], cell["font_size_pt"], cell["bold"]), ("center", 11, False))

    def test_missing_style_type_defaults_to_paragraph_and_foreign_base_is_ignored(self):
        styles = word('''<w:styles><w:style w:styleId="Body" w:default="1">
            <w:basedOn w:val="Foreign"/><w:pPr><w:jc w:val="both"/></w:pPr></w:style>
            <w:style w:type="character" w:styleId="Foreign"><w:rPr><w:sz w:val="60"/></w:rPr></w:style>
            </w:styles>''')
        resolver = FormatResolver({"word/styles.xml": styles})
        default = resolver.paragraph(paragraph())
        self.assertEqual((default["align"], default["font_size_pt"]), ("both", None))
        explicit = resolver.paragraph(paragraph("Body", run_properties='<w:rStyle w:val="Foreign"/>'))
        self.assertEqual((explicit["align"], explicit["font_size_pt"]), ("both", 30))

    def test_document_outline_uses_the_paragraph_style_with_its_own_base(self):
        styles = word('''<w:styles><w:style w:type="paragraph" w:styleId="Base"><w:pPr>
            <w:outlineLvl w:val="1"/></w:pPr></w:style><w:style w:type="paragraph" w:styleId="Shared">
            <w:basedOn w:val="Base"/></w:style><w:style w:type="table" w:styleId="Base"/>
            <w:style w:type="table" w:styleId="Shared"/><w:style w:type="table" w:styleId="TableOnly">
            <w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style></w:styles>''')
        document = word('''<w:document><w:body><w:p><w:pPr><w:pStyle w:val="Shared"/></w:pPr>
            <w:r><w:t>合成标题文字</w:t></w:r></w:p><w:p><w:pPr><w:pStyle w:val="TableOnly"/></w:pPr>
            <w:r><w:t>普通合成段落</w:t></w:r></w:p><w:sectPr/></w:body></w:document>''')
        with TemporaryDirectory() as work:
            path = Path(work) / "sample.docx"
            path.write_bytes(fixture.package(parts(**{"word/document.xml": fixture.xml(document),
                                                     "word/styles.xml": fixture.xml(styles)})))
            headings = read_docx(path)["headings"]
        self.assertEqual([(h["text"], h["level"]) for h in headings], [("合成标题文字", 1)])

    def test_font_aliases_and_inherited_size_match_direct_display(self):
        resolver = FormatResolver(parts())
        inherited = resolver.paragraph(paragraph("BodyText"))
        self.assertEqual(inherited["font_size_pt"], 12)
        self.assertEqual(inherited["font_east_asia"], "SimSun")
        for a, b in (("宋体", "SimSun"), ("黑体", "SimHei"), ("仿宋_GB2312", "FangSong"),
                     ("楷体_GB2312", "KaiTi"), ("微软雅黑", "Microsoft YaHei")):
            with self.subTest(a=a, b=b):
                native = resolver.paragraph(paragraph(run_properties=f'<w:rFonts w:eastAsia="{a}"/>'))
                other = resolver.paragraph(paragraph(run_properties=f'<w:rFonts w:eastAsia="{b}"/>'))
                self.assertTrue(equivalent("paragraph_format", native, other))
        direct = resolver.paragraph(paragraph(run_properties='<w:rFonts w:eastAsia="SimSun"/><w:sz w:val="24"/>'))
        self.assertTrue(equivalent("paragraph_format", inherited, direct))
        different = resolver.paragraph(paragraph("BodyText", run_properties='<w:rFonts w:eastAsia="黑体"/>'))
        self.assertFalse(equivalent("paragraph_format", inherited, different))

    def test_theme_uses_script_faces_and_direct_overrides_parent_theme(self):
        theme = b'''<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
          <a:themeElements><a:fontScheme><a:minorFont>
          <a:latin typeface="Cambria"/><a:ea typeface=""/><a:font script="Hans" typeface="SimSun"/>
          <a:font script="Hant" typeface="MingLiU"/></a:minorFont></a:fontScheme></a:themeElements></a:theme>'''
        styles = word('''<w:styles><w:style w:type="paragraph" w:styleId="Body" w:default="1">
            <w:rPr><w:rFonts w:ascii="discard" w:asciiTheme="minorHAnsi"
                    w:eastAsiaTheme="minorEastAsia"/><w:sz w:val="21"/></w:rPr>
            </w:style></w:styles>''')
        resolver = FormatResolver({"word/styles.xml": styles, "word/theme/theme1.xml": theme})
        actual = resolver.paragraph(paragraph())
        self.assertEqual((actual["font_east_asia"], actual["font_western"], actual["font_size_pt"]),
                         ("SimSun", "Cambria", 10.5))
        traditional = resolver.paragraph(paragraph(run_properties='<w:lang w:eastAsia="zh-Hant"/>'))
        self.assertEqual(traditional["font_east_asia"], "MingLiU")
        explicit = resolver.paragraph(paragraph(run_properties='<w:rFonts w:ascii="Arial" w:eastAsia="黑体"/>'))
        self.assertEqual((explicit["font_east_asia"], explicit["font_western"]), ("SimHei", "Arial"))

    def test_defaults_numbering_then_direct_paragraph_properties(self):
        styles = word('''<w:styles><w:docDefaults><w:rPrDefault><w:rPr><w:sz w:val="24"/>
            </w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:before="120" w:line="360"/>
            </w:pPr></w:pPrDefault></w:docDefaults>
            <w:style w:type="paragraph" w:styleId="Numbered"><w:pPr>
            <w:ind w:left="100"/><w:numPr><w:numId w:val="7"/></w:numPr></w:pPr>
            </w:style></w:styles>''')
        numbering = word('''<w:numbering><w:abstractNum w:abstractNumId="2">
            <w:lvl w:ilvl="0"><w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr>
            <w:rPr><w:rFonts w:ascii="Symbol"/></w:rPr></w:lvl></w:abstractNum>
            <w:num w:numId="7"><w:abstractNumId w:val="2"/></w:num></w:numbering>''')
        resolver = FormatResolver({"word/styles.xml": styles, "word/numbering.xml": numbering})
        actual = resolver.paragraph(paragraph("Numbered", '<w:ind w:left="800"/>'))
        self.assertEqual((actual["before_twip"], actual["line"], actual["indent_left_twip"],
                          actual["first_line_twip"], actual["font_size_pt"]), (120, 360, 800, -360, 12))
        self.assertNotEqual(actual["font_western"], "Symbol")

    def test_dominant_run_counts_visible_text_and_resolves_character_style(self):
        styles = word('''<w:styles><w:style w:type="character" w:styleId="Em">
            <w:rPr><w:sz w:val="30"/><w:b/></w:rPr></w:style></w:styles>''')
        resolver = FormatResolver({"word/styles.xml": styles})
        mixed = word('''<w:p><w:r><w:rPr><w:sz w:val="20"/></w:rPr><w:t>甲乙丙</w:t></w:r>
            <w:ins><w:r><w:rPr><w:rStyle w:val="Em"/></w:rPr><w:t>甲乙</w:t></w:r></w:ins>
            <w:r><w:rPr><w:sz w:val="30"/><w:b/></w:rPr><w:t>丁戊</w:t></w:r>
            <w:del><w:r><w:rPr><w:sz w:val="90"/></w:rPr><w:t>大量已删除文本不参与权重</w:t></w:r></w:del>
            <w:r><w:drawing><w:txbxContent><w:p><w:r><w:t>文本框属于另外一个故事</w:t>
            </w:r></w:p></w:txbxContent></w:drawing></w:r></w:p>''')
        actual = resolver.paragraph(mixed)
        self.assertEqual((actual["font_size_pt"], actual["bold"]), (15, True))

    def test_paragraph_tolerances_distinguish_line_spacing(self):
        fmt = FormatResolver(parts()).paragraph(paragraph())
        for key in ("first_line_twip", "indent_right_twip", "before_twip", "after_twip"):
            with self.subTest(key=key):
                self.assertTrue(equivalent("paragraph_format", fmt, {**fmt, key: 20}))
                self.assertFalse(equivalent("paragraph_format", fmt, {**fmt, key: 21}))
        self.assertFalse(equivalent("paragraph_format", fmt, {**fmt, "line": fmt["line"] + 1}))
        self.assertFalse(equivalent("paragraph_format", fmt, {**fmt, "align": "right"}))

    def test_schema_paragraph_example_uses_display_units_and_font_aliases(self):
        stored = {
            "east_asia_font": "宋体", "ascii_font": "Times New Roman", "size_half_points": 24, "bold": False,
            "alignment": "both", "indent_twips": {"left": 0, "right": 0, "first_line": 480},
            "spacing": {"before": 0, "after": 0, "line": 360, "line_rule": "auto"},
        }
        rendered = FormatResolver(parts()).paragraph(paragraph(
            "BodyText", '<w:jc w:val="both"/><w:ind w:firstLineChars="200"/><w:spacing w:line="360"/>'))
        self.assertTrue(equivalent("paragraph_format", stored, rendered))
        self.assertFalse(equivalent("paragraph_format", {**stored, "size_half_points": 22}, rendered))
        self.assertFalse(equivalent("paragraph_format", {}, {}))

    def test_conditional_table_style_and_direct_cell_override(self):
        styles = word('''<w:styles><w:style w:type="table" w:styleId="Finance">
            <w:rPr><w:sz w:val="22"/></w:rPr>
            <w:tblStylePr w:type="firstRow"><w:pPr><w:jc w:val="center"/></w:pPr>
            <w:rPr><w:b/></w:rPr></w:tblStylePr>
            <w:tblStylePr w:type="band1Horz"><w:rPr><w:sz w:val="20"/></w:rPr></w:tblStylePr>
            </w:style></w:styles>''')
        tbl = word('''<w:tbl><w:tblPr><w:tblStyle w:val="Finance"/>
            <w:tblLook w:firstRow="1" w:noHBand="0"/></w:tblPr>
            <w:tr><w:tc><w:p><w:r><w:t>标题</w:t></w:r></w:p></w:tc></w:tr>
            <w:tr><w:tc><w:p><w:r><w:t>第一行</w:t></w:r></w:p></w:tc></w:tr>
            <w:tr><w:tc><w:p><w:pPr><w:jc w:val="right"/></w:pPr>
            <w:r><w:t>第二行</w:t></w:r></w:p></w:tc></w:tr></w:tbl>''')
        resolver = FormatResolver({"word/styles.xml": styles})
        first, data, last = map(resolver.paragraph, tbl.iter(q("p")))
        self.assertEqual((first["align"], first["bold"], first["font_size_pt"]), ("center", True, 11))
        self.assertEqual((data["align"], data["font_size_pt"]), ("left", 10))
        self.assertEqual((last["align"], last["font_size_pt"]), ("right", 11))

    def test_section_references_inherit_and_geometry_controls_content_width(self):
        data = parts()
        resolver = FormatResolver(data)
        first = resolver.section(xml(data["word/document.xml"]).find(".//" + q("sectPr")))
        self.assertTrue(first["has_footer"])
        self.assertEqual(first["body_width_twip"], 11906 - 2 * 1440)
        next_section = word('''<w:sectPr><w:pgSz w:w="11906" w:h="16838" />
            <w:pgMar w:left="1440" w:right="1440" w:top="1440" w:bottom="1440"
                     w:header="720" w:footer="720"/></w:sectPr>''')
        second = resolver.section(next_section, previous=first)
        self.assertTrue(equivalent("section_format", first, second))
        # LibreOffice writes zero header distance and separate footer refs
        # for unused page variants when saving this footer-only fixture.
        resaved = {**second, "margin_header_twip": 0, "footer_types": ["default", "even", "first"]}
        self.assertTrue(equivalent("section_format", first, resaved))
        self.assertFalse(equivalent("section_format", first, resolver.section(next_section)))
        self.assertTrue(equivalent("section_format", first, {**second, "margin_top_twip": 1460}))
        self.assertFalse(equivalent("section_format", first, {**second, "margin_top_twip": 1461}))
        self.assertFalse(equivalent("section_format", first, {**second, "orientation": "landscape"}))

    def test_table_width_shares_body_and_changed_column_subset(self):
        resolver = FormatResolver(parts())
        tbl = word('''<w:tbl><w:tblPr><w:tblW w:type="pct" w:w="5000"/></w:tblPr>
            <w:tblGrid><w:gridCol w:w="5000"/><w:gridCol w:w="5000"/></w:tblGrid></w:tbl>''')
        cells = [{"text": "合成项目", "col_start": 0, "col_span": 1, "format": {"font_size_pt": 12, "align": "left"}},
                 {"text": "12.45", "col_start": 1, "col_span": 1, "format": {"font_size_pt": 12, "align": "right"}}]
        fmt = resolver.table(tbl, [{"cells": cells}], {"body_width_twip": 10000})
        self.assertEqual((fmt["within_body"], fmt["width_twip"], fmt["numeric_alignments"]),
                         (True, 10000, [None, "right"]))
        for token in ("零", "—", "【X】"):
            marker_cells = [cells[0], {**cells[1], "text": token}]
            marked = resolver.table(tbl, [{"cells": marker_cells}], {"body_width_twip": 10000})
            self.assertTrue(equivalent("table_format", fmt, marked))
        for width, allowed in ((10100, True), (10101, False)):
            self.assertEqual(equivalent("table_format", fmt, {**fmt, "width_twip": width}), allowed)
        for widths, allowed in (([5200, 4800], True), ([5201, 4799], False), ([5000, 2500, 2500], False)):
            self.assertEqual(equivalent("table_format", fmt, {**fmt, "column_widths_twip": widths}), allowed)
        altered = {**fmt, "column_widths_twip": [2000, 4000, 4000], "font_size_pt": 10}
        self.assertTrue(equivalent("table_format", fmt, altered, period_columns_changed=True))
        overflow = resolver.table(tbl, [{"cells": cells}], {"body_width_twip": 9999})
        self.assertFalse(overflow["within_body"])
        self.assertFalse(equivalent("table_format", fmt, overflow, period_columns_changed=True))
        donor = resolver.column(1700, [cells[1]])
        self.assertEqual(donor, {"width_twip": 1700, "align": "right", "font_size_pt": 12})
        for key, value in (("width_twip", 1600), ("align", "left"), ("font_size_pt", 10)):
            self.assertFalse(equivalent("new_column_format", donor, {**donor, key: value}))

    def test_number_display_tracks_observable_precision_grouping_and_negative_style(self):
        for left, right, same in (
            ("1,234.50", "１，２３４．５０", True),
            ("1,234.50", "1234.50", False),
            ("－1,234.50", "−1,234.50", True),
            ("（1,234.50）", "-1,234.50", False),
            ("12.50%", "12.5%", False),
            ("0.00", "1,234.00", True),
            ("（1,234.50万元）", "(1,234.50)万元", True),
            (".50", "0.50", True),
            ("1.20倍", "1.20", True),
        ):
            with self.subTest(left=left, right=right):
                self.assertEqual(equivalent("number_display", number_display(left), number_display(right)), same)
        for value in ("", "【待人工确认】", "—", "零", "2025年末"):
            self.assertIsNone(number_display(value))


if __name__ == "__main__":
    unittest.main()
