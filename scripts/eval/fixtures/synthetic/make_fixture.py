"""Generate the invented Phase 1 case in a temporary directory, using OOXML only."""

import argparse
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from lxml import etree


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
DOC = "application/vnd.openxmlformats-officedocument.wordprocessingml"
SHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml"
ISSUER = "虚构星桥样本有限公司"
SOURCE_CUTOFF = "2025-12-31"
TARGET_CUTOFF = "2026-06-30"

# Raw yuan. The two totals deliberately distinguish rounding components from
# rounding the final debt/assets ratio (50.01 versus 50.00 percent).
BALANCE = {
    "资产总计": 1_000_041, "负债合计": 500_051, "所有者权益合计": 499_990,
    "流动资产合计": 560_100, "流动负债合计": 225_051, "非流动负债合计": 275_000,
    "存货": 67_450, "应付债券": 125_000, "递延收益": 0,
}
INCOME = {
    "营业收入": 340_400, "营业成本": 210_200, "净利润": 84_500, "营业外支出": 4_870,
    "销售费用": 7_490, "管理费用": 10_400, "财务费用": 3_580, "投资收益": 2_730,
    "归属于母公司所有者的净利润": 80_700,
}
CASH = {"经营活动产生的现金流量净额": 79_250}
STATEMENTS = {"资产负债表": BALANCE, "利润表": INCOME, "现金流量表": CASH}
OLD_PERIODS = (2023, 2024, 2025)
NEW_PERIODS = (2024, 2025, 2026)
FORMULAS = (
    "资产负债率=负债合计/资产总计×100%",
    "流动比率=流动资产合计/流动负债合计",
    "速动比率=(流动资产合计-存货)/流动负债合计",
    "营业毛利率=(营业收入-营业成本)/营业收入×100%",
    "EBITDA利息保障倍数=EBITDA/(计入财务费用的利息支出+资本化利息)",
)


def element(ns, tag, parent=None, **attributes):
    name = etree.QName(ns, tag)
    node = etree.Element(name) if parent is None else etree.SubElement(parent, name)
    for key, value in attributes.items():
        node.set(key, str(value))
    return node


def word(tag, parent, **attributes):
    node = element(W, tag, parent)
    for key, value in attributes.items():
        node.set(etree.QName(W, key), str(value))
    return node


def xml(node):
    return etree.tostring(node, encoding="UTF-8", xml_declaration=True, standalone=True)


def relationships(entries):
    root = etree.Element(etree.QName(RELS, "Relationships"), nsmap={None: RELS})
    for key, kind, target in entries:
        element(RELS, "Relationship", root, Id=key, Type=f"{R}/{kind}", Target=target)
    return xml(root)


def content_types(parts):
    root = etree.Element(etree.QName(TYPES, "Types"), nsmap={None: TYPES})
    element(TYPES, "Default", root, Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    element(TYPES, "Default", root, Extension="xml", ContentType="application/xml")
    for part, kind in parts.items():
        element(TYPES, "Override", root, PartName="/" + part, ContentType=kind)
    return xml(root)


def package(parts):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for name, value in sorted(parts.items()):
            info = ZipInfo(name, date_time=(2000, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o600 << 16
            archive.writestr(info, value)
    return data.getvalue()


def paragraph(parent, value, style="BodyText", align=None):
    p = word("p", parent)
    props = word("pPr", p)
    word("pStyle", props, val=style)
    if align:
        word("jc", props, val=align)
    word("t", word("r", p)).text = str(value)
    return p


def table(parent, rows, widths):
    tbl = word("tbl", parent)
    props = word("tblPr", tbl)
    word("tblW", props, w=sum(widths), type="dxa")
    word("tblLayout", props, type="fixed")
    grid = word("tblGrid", tbl)
    for width in widths:
        word("gridCol", grid, w=width)
    for values in rows:
        row = word("tr", tbl)
        for index, (value, width) in enumerate(zip(values, widths, strict=True)):
            cell = word("tc", row)
            word("tcW", word("tcPr", cell), w=width, type="dxa")
            paragraph(cell, value, align="right" if index else "left")


def styles():
    root = etree.Element(etree.QName(W, "styles"), nsmap={"w": W})
    normal = word("style", root, type="paragraph", styleId="Normal", default="1")
    word("name", normal, val="Normal")
    props = word("rPr", normal)
    word("rFonts", props, eastAsia="宋体", ascii="Times New Roman")
    word("sz", props, val=24)
    body = word("style", root, type="paragraph", styleId="BodyText")
    word("name", body, val="Body Text")
    word("basedOn", body, val="Normal")
    heading = word("style", root, type="paragraph", styleId="Heading1")
    word("name", heading, val="Heading 1")
    word("basedOn", heading, val="Normal")
    word("outlineLvl", word("pPr", heading), val=0)
    props = word("rPr", heading)
    word("rFonts", props, eastAsia="黑体")
    word("b", props)
    word("sz", props, val=32)
    return xml(root)


def period_label(year, stock):
    if year == 2026:
        return "2026年6月末" if stock else "2026年1-6月"
    return f"{year}年末" if stock else f"{year}年度"


def raw_amount(label, year, scope):
    target = next(items[label] for items in STATEMENTS.values() if label in items)
    if scope == "母公司":
        target = target * 3 // 5
    if label == "递延收益" and year < 2026:
        return Decimal((year - 2020) * 1_000)
    return Decimal(target) * Decimal({2023: "0.68", 2024: "0.79", 2025: "0.91", 2026: "1"}[year])


def display(value):
    return format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")


def ten_thousands(label, year, scope="合并"):
    return display(raw_amount(label, year, scope) / 10_000)


def indicators(year, pending_marker):
    values = {label: raw_amount(label, year, "合并") for labels in STATEMENTS.values() for label in labels}
    percent = lambda a, b: display(a / b * 100) + "%"
    return {
        "资产负债率": percent(values["负债合计"], values["资产总计"]),
        "流动比率": display(values["流动资产合计"] / values["流动负债合计"]),
        "速动比率": display((values["流动资产合计"] - values["存货"]) / values["流动负债合计"]),
        "营业毛利率": percent(values["营业收入"] - values["营业成本"], values["营业收入"]),
        "应付债券占非流动负债的比例": percent(values["应付债券"], values["非流动负债合计"]),
        "EBITDA利息保障倍数": pending_marker if year == 2026 else "2.45",
    }


def word_package(updated, pending_marker):
    periods = NEW_PERIODS if updated else OLD_PERIODS
    doc = etree.Element(etree.QName(W, "document"), nsmap={"w": W, "r": R})
    body = word("body", doc)
    paragraph(body, f"{ISSUER}募集说明书（合成测试文件）")
    paragraph(body, "第一节 释义", "Heading1")
    paragraph(body, "报告期间释义")
    table(body, [
        ("词语", "释义"),
        ("报告期", "、".join(period_label(year, False) for year in periods)),
        ("最近一期", period_label(periods[-1], False)),
        ("本期", period_label(periods[-1], False)),
        ("最近一期末", "2026年6月30日" if updated else "2025年12月31日"),
        ("发行人", ISSUER),
    ], [2600, 5900])
    paragraph(body, "第二节 偿债能力分析", "Heading1")
    paragraph(body, "发行人不存在对外担保。")
    paragraph(body, "发行人依托持续经营活动安排到期债务资金。" if updated
              else "发行人依托经营活动安排偿债资金。")
    if not updated:
        paragraph(body, "原合作安排已经列入本期跟踪计划。")
    paragraph(body, "发行人定期复核偿付计划和资金安排。")
    paragraph(body, "第五节 财务会计信息", "Heading1")
    paragraph(body, "本节金额除另有说明外均以万元列示。")
    years = "、".join(period_label(year, True) for year in periods)
    amounts = "、".join(ten_thousands("资产总计", year) for year in periods)
    paragraph(body, f"{years}，发行人合并资产总计分别为{amounts}万元。")
    for scope in ("合并", "母公司"):
        for statement, entries in STATEMENTS.items():
            paragraph(body, f"{scope}{statement}（单位：万元）")
            header = ["项目"] + [period_label(y, statement == "资产负债表") for y in periods]
            rows = [[label, *[ten_thousands(label, y, scope) for y in periods]] for label in entries]
            table(body, [header, *rows], [3400, 1700, 1700, 1700])
    paragraph(body, "主要财务指标（合并口径）")
    indicators_by_year = [indicators(year, pending_marker) for year in periods]
    ratio_rows = [[name, *[values[name] for values in indicators_by_year]] for name in indicators_by_year[0]]
    table(body, [["项目", *[period_label(year, True) for year in periods]], *ratio_rows], [3400, 1700, 1700, 1700])
    for index, formula in enumerate(FORMULAS, 1):
        paragraph(body, f"{index}、{formula}")
    paragraph(body, "专项备用额度为9.87万元。" if updated else "专项备用额度为7.77万元。")
    if updated:
        paragraph(body, "本次补充说明使用本期报表列示的合并口径。")
    section = word("sectPr", body)
    footer_ref = word("footerReference", section, type="default")
    footer_ref.set(etree.QName(R, "id"), "rFooter")
    word("pgSz", section, w=11906, h=16838)
    word("pgMar", section, top=1440, right=1440, bottom=1440, left=1440, header=720, footer=720, gutter=0)
    footer = etree.Element(etree.QName(W, "ftr"), nsmap={"w": W})
    paragraph(footer, "合成募集说明书", align="center")
    return package({
        "[Content_Types].xml": content_types({
            "word/document.xml": DOC + ".document.main+xml",
            "word/styles.xml": DOC + ".styles+xml", "word/footer1.xml": DOC + ".footer+xml",
        }),
        "_rels/.rels": relationships([("rMain", "officeDocument", "word/document.xml")]),
        "word/_rels/document.xml.rels": relationships([
            ("rStyles", "styles", "styles.xml"), ("rFooter", "footer", "footer1.xml"),
        ]),
        "word/document.xml": xml(doc), "word/styles.xml": styles(), "word/footer1.xml": xml(footer),
    })


def spreadsheet():
    book = etree.Element(etree.QName(S, "workbook"), nsmap={None: S, "r": R})
    sheets = element(S, "sheets", book)
    rels, parts = [], {}
    types = {"xl/workbook.xml": SHEET + ".sheet.main+xml"}
    for scope in ("合并", "母公司"):
        for statement, accounts in STATEMENTS.items():
            index = len(rels) + 1
            title = scope + statement
            sheet = element(S, "sheet", sheets, name=title, sheetId=index)
            sheet.set(etree.QName(R, "id"), f"r{index}")
            target = f"worksheets/sheet{index}.xml"
            rels.append((f"r{index}", "worksheet", target))
            page = etree.Element(etree.QName(S, "worksheet"), nsmap={None: S})
            data = element(S, "sheetData", page)
            rows = [[title], ["编制单位", ISSUER, "金额单位：元"],
                    ["项目", period_label(2026, statement == "资产负债表"),
                     period_label(2025, statement == "资产负债表")]]
            rows.extend([label, raw_amount(label, 2026, scope), raw_amount(label, 2025, scope)] for label in accounts)
            for number, values in enumerate(rows, 1):
                row = element(S, "row", data, r=number)
                for col, value in enumerate(values):
                    cell = element(S, "c", row, r=f"{chr(ord('A') + col)}{number}")
                    if isinstance(value, Decimal):
                        element(S, "v", cell).text = format(value, "f")
                    else:
                        cell.set("t", "inlineStr")
                        element(S, "t", element(S, "is", cell)).text = value
            parts["xl/" + target] = xml(page)
            types["xl/" + target] = SHEET + ".worksheet+xml"
    parts.update({
        "[Content_Types].xml": content_types(types),
        "_rels/.rels": relationships([("rMain", "officeDocument", "xl/workbook.xml")]),
        "xl/workbook.xml": xml(book), "xl/_rels/workbook.xml.rels": relationships(rels),
    })
    return package(parts)


def make_fixture(out, *, pending_policy="other"):
    """Write the canonical inputs. Return their paths; reuse identical generated files."""
    out = Path(out)
    marker = {"other": "【待人工确认】", "ppn": "【X】", "szse_private": "【X】"}[pending_policy]
    payloads = {
        "historical.docx": word_package(False, marker),
        "gold.docx": word_package(True, marker),
        "financial.xlsx": spreadsheet(),
        "requirements.txt": "请依据所附合成财务报表更新至 2026 年 6 月末，保留原稿结构和格式。\n".encode(),
        "authorization.md": "全部材料均为虚构的离线测试夹具，仅供评测工具测试。\n".encode(),
    }
    out.mkdir(parents=True, exist_ok=True)
    for name, content in payloads.items():
        target = out / name
        if target.exists() and target.read_bytes() != content:
            raise FileExistsError(f"Fixture output already contains a different {name}")
    for name, content in payloads.items():
        path = out / name
        try:
            with path.open("xb") as stream:
                stream.write(content)
        except FileExistsError:
            if path.read_bytes() != content:
                raise
    return {name: out / name for name in payloads}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--pending-policy", choices=("other", "ppn", "szse_private"), default="other")
    args = parser.parse_args()
    make_fixture(args.out, pending_policy=args.pending_policy)
