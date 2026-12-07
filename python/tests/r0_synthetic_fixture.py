"""生成 R0 与 direct_units 单测用的合成修订稿、假日志、真值和期望结果（10 组写法）。

用法：python r0_synthetic_fixture.py --out r0-fixture
输出：
  fixture-tracked.docx      本作者 BondBuddy 的修订稿；另有作者“张三”的旧修订
  logs/round-1/worklist.jsonl、logs/round-1/exec.jsonl   假日志（坐标用于校准；docx/p/10 不登记写入）
  keep-truth.csv            真值：应保留 3 条，期望更新 1 条
  expected.csv              期望报出的删除单元（7 个），R0 与 direct_units 的结果都应与之逐行相同

10 组写法与期望（坐标为原稿坐标，段落与表格共用编号，目录内容控件展开）：
  docx/p/4   一句更新，另一句（授信，缺材料）整句删除         → 句单元 1
  docx/p/5   同句两数，删去“其中受限资金”分句                  → 数单元 1
  docx/p/6   只更新期间和数                                    → 0
  docx/p/7   整句删除后同主题重写                              → 0
  docx/p/8   第二句挪到紧随的新增段落                          → 0
  docx/p/9   只有其他作者的旧修订                              → 0
  docx/p/10  同模板、不同主题替换（担保句换成受限资产句）      → 句单元 1
  docx/t/11  表格：数改“—”、整行删除、格中少了百分数           → 格、行、格中数各 1
  docx/p/12  拆成两句，受限资金的数原样留在后一句              → 0
  docx/p/13  数改成“[待补充]”                                  → 数单元 1
句单元 docx/p/4#s2 只含原最近一期“2025年6月末”：本例的 replace_latest（6 月→9 月）下，
P26 之后不能用 period_window 认定为有理由的删除。
"""
import argparse, json, os, sys, zipfile

A, O = 'BondBuddy', '张三'
D = 'w:date="2026-12-04T06:00:00Z"'

def r(t): return f'<w:r><w:t xml:space="preserve">{t}</w:t></w:r>'
def ins(t, a=A): return f'<w:ins w:id="1" w:author="{a}" {D}><w:r><w:t xml:space="preserve">{t}</w:t></w:r></w:ins>'
def dele(t, a=A): return f'<w:del w:id="2" w:author="{a}" {D}><w:r><w:delText xml:space="preserve">{t}</w:delText></w:r></w:del>'
def p(*runs, style=None, mark=None):
    ppr = ''
    if style or mark:
        ppr = '<w:pPr>' + (f'<w:pStyle w:val="{style}"/>' if style else '') + \
              (f'<w:rPr><w:ins w:id="9" w:author="{A}" {D}/></w:rPr>' if mark == 'ins' else '') + '</w:pPr>'
    return f'<w:p>{ppr}{"".join(runs)}</w:p>'
def tc(*runs): return f'<w:tc><w:p>{"".join(runs)}</w:p></w:tc>'
def tr(*cells, rev=None):
    trpr = f'<w:trPr><w:{rev} w:id="7" w:author="{A}" {D}/></w:trPr>' if rev else ''
    return f'<w:tr>{trpr}{"".join(cells)}</w:tr>'

def body():
    b = []
    b.append(p(r('第六节 发行人基本情况'), style='Heading1'))                                       # p/0
    b.append('<w:sdt><w:sdtContent>' + p(r('目录')) + p(r('第一节 风险提示')) + p(r('第六节 发行人基本情况')) + '</w:sdtContent></w:sdt>')  # p/1-3
    b.append(p(r('截至2025年'), dele('6'), ins('9'), r('月末，发行人货币资金余额为'), dele('12.30'), ins('13.10'), r('亿元。'),
               dele('截至2025年6月末，发行人获得银行授信合计85.00亿元，已使用40.00亿元。')))       # p/4
    b.append(p(r('截至2025年'), dele('6'), ins('9'), r('月末，发行人货币资金余额为'), dele('12.30'), ins('13.10'), r('亿元'),
               dele('，其中受限资金2.10亿元'), r('。')))                                            # p/5
    b.append(p(r('截至2025年'), dele('6'), ins('9'), r('月末，发行人总资产为'), dele('520.10'), ins('531.40'), r('亿元。')))  # p/6
    b.append(p(dele('截至2025年6月末，发行人资产负债率为62.5%。'), ins('截至2025年9月末，发行人的资产负债率为63.1%。')))  # p/7
    b.append(p(r('发行人主营业务为城市基础设施建设。'), dele('2025年1-6月，发行人实现营业收入8.20亿元。')))  # p/8
    b.append(p(ins('2025年1-9月，发行人实现营业收入12.60亿元。'), mark='ins'))                       # 新增段落，不编号
    b.append(p(r('发行人注册资本为'), ins('10.00', O), dele('8.00', O), r('亿元。')))                  # p/9
    b.append(p(dele('截至2025年6月末，发行人对外担保余额为5.00亿元。'), ins('截至2025年9月末，发行人受限资产余额为4.00亿元。')))  # p/10
    b.append('<w:tbl>' + tr(tc(r('项目')), tc(r('2025年'), dele('6'), ins('9'), r('月末')), tc(r('2024年末')))
             + tr(tc(r('货币资金')), tc(dele('12.30'), ins('13.10')), tc(r('10.00')))
             + tr(tc(r('担保余额')), tc(dele('5.20'), ins('—')), tc(r('4.00')))
             + tr(tc(dele('某贷款')), tc(dele('3.00')), tc(dele('3.00')), rev='del')
             + tr(tc(r('其他应收款')), tc(dele('3.00（2.1%）'), ins('3.50')), tc(r('2.00')))
             + '</w:tbl>')                                                                           # t/11
    b.append('<w:tbl>' + tr(tc(ins('新表')), tc(ins('1.00')), rev='ins') + '</w:tbl>')               # 新增整表，不编号
    b.append(p(r('截至2025年'), dele('6'), ins('9'), r('月末，发行人货币资金余额为'), dele('12.30'), ins('13.10'), r('亿元'),
               dele('，其中受限资金2.10亿元。'), ins('；截至2025年6月末，受限资金为2.10亿元。')))    # p/12
    b.append(p(r('截至2025年'), dele('6'), ins('9'), r('月末，发行人短期借款余额为'), dele('7.50'), ins('[待补充]'), r('亿元。')))  # p/13
    return ''.join(b)

NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
def write_docx(path):
    doc = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{NS}"><w:body>{body()}<w:sectPr/></w:body></w:document>'
    styles = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles xmlns:w="{NS}">'
              '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style></w:styles>')
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    drels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('[Content_Types].xml', ct); z.writestr('_rels/.rels', rels)
        z.writestr('word/document.xml', doc); z.writestr('word/styles.xml', styles)
        z.writestr('word/_rels/document.xml.rels', drels)

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', default='r0-fixture')
    out = ap.parse_args().out
    os.makedirs(os.path.join(out, 'logs', 'round-1'), exist_ok=True)
    write_docx(os.path.join(out, 'fixture-tracked.docx'))
    items = [{'id': 'I1', 'type': 'protected_section', 'loc': 'docx/p/0', 'priority': None, 'host': 'keep',
              'disposition': 'keep_no_material', 'cited_locations': []}]
    for i, l in enumerate(['docx/p/4', 'docx/p/5', 'docx/p/6', 'docx/p/7', 'docx/p/8']):
        items.append({'id': f'I{10+i}', 'type': 'period_text', 'loc': l, 'priority': 'H', 'host': 'model',
                      'disposition': 'changed', 'cited_locations': [l]})
    items.append({'id': 'I20', 'type': 'period_text', 'loc': 'docx/p/10', 'priority': 'M', 'host': 'model',
                  'disposition': 'pending', 'cited_locations': []})
    items.append({'id': 'I30', 'type': 'stale_table', 'loc': 'docx/t/11', 'priority': 'H', 'host': 'model',
                  'disposition': 'changed', 'cited_locations': ['docx/t/11/1/1', 'docx/t/11/2/1', 'docx/t/11/4/1']})
    with open(os.path.join(out, 'logs', 'round-1', 'worklist.jsonl'), 'w', encoding='utf-8') as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + '\n')
    open(os.path.join(out, 'logs', 'round-1', 'exec.jsonl'), 'w').close()
    with open(os.path.join(out, 'keep-truth.csv'), 'w', encoding='utf-8-sig') as f:
        f.write('loc,original,standard,expect\n')
        f.write('docx/p/4,截至2025年6月末，发行人获得银行授信合计85.00亿元，已使用40.00亿元。,截至2025年6月末，发行人获得银行授信合计85.00亿元，已使用40.00亿元。,keep\n')
        f.write('docx/t/11/2/1,5.20,5.20,保留\n')
        f.write('docx/p/5,2.10,2.10,keep\n')
        f.write('docx/p/10,截至2025年6月末，发行人对外担保余额为5.00亿元。,,update\n')
    with open(os.path.join(out, 'expected.csv'), 'w', encoding='utf-8-sig') as f:
        f.write('element,unit,kind,truth_keep\n')
        for row in [('docx/p/4', 'docx/p/4#s2', 'sentence', 'yes'),
                    ('docx/p/5', 'docx/p/5#s1n2', 'number', 'yes'),
                    ('docx/p/10', 'docx/p/10#s1', 'sentence', 'no'),
                    ('docx/t/11', 'docx/t/11/2/1', 'cell', 'yes'),
                    ('docx/t/11', 'docx/t/11/r3', 'row', 'no'),
                    ('docx/t/11', 'docx/t/11/4/1', 'cell_number', 'no'),
                    ('docx/p/13', 'docx/p/13#s1n1', 'number', 'no')]:
            f.write(','.join(row) + '\n')
    sys.stdout.write(f'written {out}\n')

if __name__ == '__main__':
    main()
