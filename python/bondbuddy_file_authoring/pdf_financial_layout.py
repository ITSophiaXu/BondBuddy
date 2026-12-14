"""Native PDF financial tables with physical source evidence; no model client."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

try:
    from .financial_occurrences import compact, family, scope, unit, periods, decimal
except ImportError:
    from financial_occurrences import compact, family, scope, unit, periods, decimal

MAX_PAGES=1500
MAX_BYTES=100*1024*1024


def source_location(table, row, cell, label=False):
    info=next((c for cells in table["rows"] for c in cells
               if c["row"]==row and c["cell"]==cell),None)
    if info is None:raise ValueError("PDF_SOURCE_CELL_MISSING")
    page=info.get("pdf_page",table["pdf_page"])
    number=info.get("pdf_table",table.get("pdf_table",0))
    r=info.get("pdf_row",row);c=info.get("pdf_cell",cell)
    return f"pdf/{page}/table/{number}/row/{r}/cell/{c}"


def _rows(table, page_number, table_number):
    extracted=table.extract(x_tolerance=2,y_tolerance=2)
    boundaries=sorted({round(x,3) for row in table.rows for cell in row.cells if cell for x in (cell[0],cell[2])})
    result=[]
    for ri,(values,row) in enumerate(zip(extracted,table.rows)):
        cells=[]
        for ci,(value,bbox) in enumerate(zip(values,row.cells)):
            if bbox is None:continue
            left=min(range(len(boundaries)),key=lambda i:abs(boundaries[i]-bbox[0]))
            right=min(range(len(boundaries)),key=lambda i:abs(boundaries[i]-bbox[2]))
            cells.append({"row":ri,"cell":len(cells),"col":left,"span":max(1,right-left),"vmerge":None,
                "text":value or "","pdf_page":page_number,"pdf_table":table_number,"pdf_row":ri,"pdf_cell":ci,
                "bbox":[round(float(v),3) for v in bbox]})
        result.append(cells)
    return result


def _equity_projection(table, block):
    """Closing balance columns corroborate main statements; retain raw locators."""
    if not re.search(r"所有者权益变动表|股东权益变动表",table["title"]):return None
    dates=periods(table["context"]+" "+" ".join(c["text"] for row in table["rows"][:2] for c in row))
    ends={d["end"] for d in dates if d.get("start")}
    if len(ends)!=1:return None
    end=next(iter(ends));closing=[r for r in table["rows"] if r and re.search(r"(?:本年年末|期末)余额",compact(r[0]["text"]))]
    if len(closing)!=1:return None
    closing=closing[0];headers=table["rows"][:4]
    header={}
    for col in range(max((c["col"]+c["span"] for row in headers for c in row),default=0)):
        labels=[compact(c["text"]) for row in headers for c in row if c["col"]<=col<c["col"]+c["span"]]
        if "资本公积" in labels:header[col]="资本公积"
        elif "未分配利润" in labels:header[col]="未分配利润"
        elif "实收资本" in labels:header[col]="实收资本"
        elif "少数股东权益" in labels:header[col]="少数股东权益"
        elif "小计" in labels:header[col]="归属于母公司所有者权益合计"
        elif "所有者权益合计" in labels:header[col]="所有者权益合计"
    rows=[[{"row":0,"cell":0,"col":0,"span":1,"vmerge":None,"text":"项目"},
           {"row":0,"cell":1,"col":1,"span":1,"vmerge":None,"text":end.replace('-','年',1).replace('-','月')+'日'}]]
    for original in closing[1:]:
        label=header.get(original["col"])
        if not label or decimal(original["text"]) is None:continue
        ri=len(rows)
        literal="小计" if label=="归属于母公司所有者权益合计" else label
        label_cell=next((c for row in headers for c in row if c["col"]<=original["col"]<c["col"]+c["span"] and compact(c["text"])==literal),original)
        rows.append([{**label_cell,"row":ri,"cell":0,"col":0,"span":1,"text":label},
                     {**original,"row":ri,"cell":1,"col":1,"span":1}])
    return {**table,"block":block,"title":table["title"]+"期末余额核对","family":"balance","rows":rows,
            "projection":"equity_closing","inventory_only":False,"context":table["context"],"raw_cell_inventory":False}


def extract_pdf_layout(path, relative, role, expected_sha256=None):
    import pdfplumber
    path=Path(path)
    if not path.is_file() or path.is_symlink() or not 0<path.stat().st_size<=MAX_BYTES:
        raise ValueError("PDF_FINANCIAL_FILE_INVALID")
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    if expected_sha256 and digest!=expected_sha256:raise ValueError("INPUT_REVISION_CONFLICT")
    blocks=[];coverage=[];unresolved=[];raw_amounts=0
    with pdfplumber.open(path) as document:
        if len(document.pages)>MAX_PAGES:raise ValueError("PDF_FINANCIAL_PAGE_LIMIT")
        for page_number,page in enumerate(document.pages,1):
            text=page.extract_text(x_tolerance=2,y_tolerance=3) or ""
            try:
                tables=page.find_tables()
            except (ValueError,TypeError,IndexError):
                tables=[]
                unresolved.append(f"pdf_page_table_parse_failed:{relative}:{page_number}")
            page_amounts=0;indexed=0
            # Paragraph context retains issuer/report period and notes, not a financial claim.
            if text:blocks.append({"kind":"p","block":len(blocks),"text":text[:20000],"pdf_page":page_number})
            for table_number,raw in enumerate(tables):
                rows=_rows(raw,page_number,table_number)
                if not rows or max((len(r) for r in rows),default=0)<2:continue
                # Context is physically above this table; no dates inherited from a later page.
                above=page.crop((0,0,page.width,max(1,raw.bbox[1]))).extract_text(x_tolerance=2,y_tolerance=3) or ""
                title=next((line.strip() for line in reversed(above.splitlines())
                            if re.search(r"资产负债表|利润表|现金流量表|权益变动表",line)),"")
                if not title:
                    title=next((line.strip() for line in reversed(above.splitlines())
                                if re.search(r"(?:[、.．]|[）)])\s*[^。]{1,30}$",line.strip())),"")
                # Standard unqualified issuer main statements denote the legal-entity scope.
                sc=scope(title)
                if not sc and re.fullmatch(r"(?:资产负债表|利润表|现金流量表|所有者权益变动表)(?:[（(]续[）)])?",compact(title)):
                    sc="parent"
                block={"kind":"t","block":len(blocks),"title":title,"context":above[-6000:],"family":family(title),
                       "unit":unit(above),"scope":sc,"scope_evidence":"explicit" if scope(title) else "unqualified_issuer_statement" if sc else "unresolved",
                       "inventory_only":bool(re.search(r"所有者权益变动表|股东权益变动表",title)),
                       "external":False,"rows":rows,"pdf_page":page_number,"pdf_table":table_number,"raw_cell_inventory":True}
                blocks.append(block);indexed+=1
                count=sum(decimal(c["text"]) is not None for row in rows[1:] for c in row[1:])
                raw_amounts+=count;page_amounts+=count
                projection=_equity_projection(block,len(blocks))
                if projection:blocks.append(projection)
            status="indexed" if indexed else "text_without_table" if text.strip() else "ocr_required"
            if status!="indexed":unresolved.append(f"pdf_page_{status}:{relative}:{page_number}")
            coverage.append({"page":page_number,"status":status,"tables":indexed,"raw_amount_cells":page_amounts})
    return {"file":relative,"financial":role in {"audit","financial","interimFinancial","notes"},
            "headers":" ".join(b["text"][:1000] for b in blocks[:3] if b["kind"]=="p"),
            "blocks":blocks,"format":"pdf","source_sha256":digest,"pdf_coverage":coverage,
            "raw_amount_cells":raw_amounts,"unresolved":unresolved}
