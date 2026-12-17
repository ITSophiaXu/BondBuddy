"""Export with tracked changes on a small synthetic document (no real data needed).

Checks: accept-all == edited text, reject-all == original text, clean == accept-all, untouched blocks are
byte-identical, unchanged characters keep their run formatting, numbers are replaced as whole tokens."""
import copy
import zipfile

from docx import Document
from docx.oxml.ns import qn
from lxml import etree

from bondbuddy_docir.converter import convert, parse_docx
from bondbuddy_docir.exporter import _diff_ops, export


def _make_doc(path):
    d = Document()
    d.add_paragraph("封面")
    d.add_paragraph("第一节 财务会计信息")
    p = d.add_paragraph("截至2024年9月末，发行人")
    p.add_run("货币资金").bold = True
    p.add_run("为82,883.66万元。")
    d.add_paragraph("这一段不改。")
    t = d.add_table(rows=3, cols=3)
    t.cell(0, 0).text, t.cell(0, 1).text, t.cell(0, 2).text = "项目", "2024年9月末", "2023年末"
    t.cell(1, 0).text, t.cell(1, 1).text, t.cell(1, 2).text = "货币资金", "82,883.66", "74,343.19"
    a = t.cell(2, 0).merge(t.cell(2, 1))           # horizontal merge in the last row
    a.text = "合计"
    t.cell(2, 2).text = "74,343.19"
    d.save(path)


def _accept(root):
    r = copy.deepcopy(root)
    for d in list(r.iter(qn("w:del"))):
        if d.getparent() is not None and d.getparent().tag != qn("w:rPr"):
            d.getparent().remove(d)
    for i in list(r.iter(qn("w:ins"))):
        parent = i.getparent()
        if parent.tag == qn("w:rPr"):
            parent.remove(i); continue
        idx = parent.index(i)
        for ch in list(i):
            parent.insert(idx, ch); idx += 1
        parent.remove(i)
    return r


def _reject(root):
    r = copy.deepcopy(root)
    for p in list(r.iter(qn("w:p"))):        # paragraphs whose mark was inserted disappear entirely
        mark = p.find(qn("w:pPr") + "/" + qn("w:rPr") + "/" + qn("w:ins"))
        if mark is not None:
            p.getparent().remove(p)
    for i in list(r.iter(qn("w:ins"))):
        i.getparent().remove(i)
    for d in list(r.iter(qn("w:del"))):
        parent = d.getparent()
        idx = parent.index(d)
        for ch in list(d):
            for t in ch.iter(qn("w:delText")):
                t.tag = qn("w:t")
            parent.insert(idx, ch); idx += 1
        parent.remove(d)
    return r


def _texts(root):
    body = root.find(qn("w:body"))
    out = []
    for el in body:
        if el.tag == qn("w:p"):
            out.append("".join(t.text or "" for t in el.iter(qn("w:t"))))
        elif el.tag == qn("w:tbl"):
            out.append("|".join("".join(t.text or "" for t in tc.iter(qn("w:t"))) for tc in el.iter(qn("w:tc"))))
    return out


def _doc_root(path):
    with zipfile.ZipFile(path) as z:
        return etree.fromstring(z.read("word/document.xml"))


def test_token_diff_replaces_whole_numbers():
    ops = [(o[0], "截至2024年9月末82,883.66"[o[1]:o[2]], "截至2025年6月末70,936.60"[o[3]:o[4]])
           for o in _diff_ops("截至2024年9月末82,883.66", "截至2025年6月末70,936.60") if o[0] != "equal"]
    assert ops == [("replace", "2024", "2025"), ("replace", "9", "6"), ("replace", "82,883.66", "70,936.60")]


def test_export_tracked_and_clean(tmp_path):
    src = tmp_path / "orig.docx"
    _make_doc(src)
    run_dir = tmp_path / "run"
    convert(src, run_dir / "prep")
    # simulate the agent: copy chapter files to output/ and edit them
    out_dir = run_dir / "output" / "doc" / "sections"
    out_dir.mkdir(parents=True)
    for f in (run_dir / "prep" / "doc" / "sections").glob("*.md"):
        md = f.read_text(encoding="utf-8")
        md = md.replace("截至2024年9月末，发行人货币资金为82,883.66万元。", "截至2025年6月末，发行人货币资金为[[70,936.60|F0021]]万元。")
        md = md.replace("| 项目 | 2024年9月末 | 2023年末 |", "| 项目 | 2025年6月末 | 2024年末 |")
        md = md.replace("| 货币资金 | 82,883.66 | 74,343.19 |", "| 货币资金 | [[70,936.60|F0021]] | 待补 |")
        md = md.replace("这一段不改。", "这一段不改。\n\n<!-- b:new -->\n新增一段说明。")
        (out_dir / f.name).write_text(md, encoding="utf-8")

    rep = export(run_dir, tmp_path / "tracked.docx")
    assert rep["fallbacks"] == 0 and rep["new_paragraphs"] == 1 and rep["revisions"] > 0
    export(run_dir, tmp_path / "clean.docx", clean=True)

    orig, tracked, clean = _doc_root(src), _doc_root(tmp_path / "tracked.docx"), _doc_root(tmp_path / "clean.docx")
    expected = _texts(_accept(tracked))
    assert expected == _texts(clean)
    assert "截至2025年6月末，发行人货币资金为70,936.60万元。" in expected and "新增一段说明。" in expected
    assert any("2025年6月末" in x and "70,936.60" in x and "待补" in x for x in expected)
    assert _texts(_reject(tracked)) == _texts(orig)

    # untouched paragraph is byte-identical; "货币资金" keeps its bold run in the edited paragraph
    ob, tb = list(orig.find(qn("w:body"))), list(tracked.find(qn("w:body")))
    same = [etree.tostring(e) for e in ob if "".join(t.text or "" for t in e.iter(qn("w:t"))) == "这一段不改。"]
    assert same and same[0] in [etree.tostring(e) for e in tb]
    bold = [r for r in tracked.iter(qn("w:r")) if r.find(qn("w:rPr") + "/" + qn("w:b")) is not None]
    assert any("".join(t.text or "" for t in r.iter(qn("w:t"))) == "货币资金" for r in bold)
    # the exported file still parses with the converter (Word-compatible structure)
    assert len(parse_docx(tmp_path / "tracked.docx")) >= len(parse_docx(src))
