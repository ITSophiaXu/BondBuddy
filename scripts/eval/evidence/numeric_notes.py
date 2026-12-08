"""Read dated monetary rows governed by an explicit financial-notes declaration."""
from collections import Counter
import re

from scripts.eval.core import sources


SCOPE_HEADING = re.compile(r"(?:合并|母公司|公司本部)(?:财务)?报表(?:主要)?项目(?:附注|注释|说明)$")
DATE_TERM = re.compile(r"(年初|期初|期末|上期|本期)[\"'“”‘’]?(?:是)?指[\"'“”‘’]?((?:\d{4})年\d{1,2}(?:[-—至]\d{1,2})?月(?:\d{1,2}日)?)")
STOCK_KEYS = {"期末":"期末", "期末余额":"期末", "期末数":"期末", "年初":"年初", "年初余额":"年初", "年初数":"年初",
              "期初":"期初", "期初余额":"期初", "上年年末余额":"年初"}
FLOW_KEYS = {"本期":"本期","本期发生额":"本期","本期金额":"本期","上期":"上期","上期发生额":"上期","上期金额":"上期"}


def _scope_root(section):
    return next((i for i,heading in enumerate(section) if SCOPE_HEADING.search(sources.compact(heading))), None)


def supplement_notes(document, sha):
    """Keep ambiguous balances, subtotals and undeclared comparison periods unresolved."""
    names = set()
    for para in document["paragraphs"][:4]:
        title = sources.compact(para["text"])
        m = re.match(r"^([\u3400-\u9fffA-Za-z0-9·()]{2,65}?(?:股份有限公司|有限责任公司|有限公司|集团公司))", title)
        if m and "财务报表附注" in title:
            names.add(m[1])
    if len(names) != 1:
        return []
    entity = names.pop()
    declarations = {}
    seen = Counter()
    facts = []
    active = None
    topic = None
    root_style = None
    blocks = sorted([(p["order"],0,p) for p in document["paragraphs"]] + [(t["order"],1,t) for t in document["tables"]],key=lambda x:x[0])
    for _, is_table, block in blocks:
        section = block.get("section", [])
        depth = _scope_root(section)
        declaration = sources.compact(block.get("text", ""))
        if not is_table and SCOPE_HEADING.search(declaration) and len(declaration) < 70:
            active, root_style, topic = declaration, block.get("style_id"), None
        elif not is_table and active:
            # Numbered subheadings inside notes can restart the DOCX comparison
            # model's section trail. Resolve the real chapter by its Word style
            # and printed chapter number, ending at the next peer heading.
            heading = re.fullmatch(r"\([一二三四五六七八九十百]+\)(.{1,35})", declaration)
            if heading:
                topic = sources.account(heading[1])
            elif ((root_style and block.get("style_id") == root_style and block.get("role") == "heading")
                    or re.match(r"^[一二三四五六七八九十百]+[、.][\u3400-\u9fff]", declaration)):
                active, topic = None, None
        if depth is not None:
            root = tuple(section[:depth+1])
            scope = sources.scope_of(root[-1])
            heading = sources.account(section[depth+1]) if len(section)>depth+1 else None
        elif active:
            root, scope, heading = (active,), sources.scope_of(active), topic
        else:
            continue
        root = SCOPE_HEADING.search(sources.compact(root[-1]))[0]
        if not is_table:
            dates = {term:sources.period(span) for term,span in DATE_TERM.findall(declaration)}
            unit = sources.monetary_unit([declaration])
            if dates and unit:
                declarations[root] = (dates,unit)
            continue
        if root not in declarations or not heading or not scope:
            continue
        if len(heading)>30 or not heading:
            continue
        key_topic = (root,heading)
        seen[key_topic] += 1
        dates, unit = declarations[root]
        columns = {}
        for col in block["columns"]:
            header = sources.compact(col["header"])
            # Compound gross/net/impairment headers carry distinct identities.
            # Only a plain date or a declared endpoint qualifies here.
            key = STOCK_KEYS.get(header) or FLOW_KEYS.get(header)
            bound = dates.get(key) if key else sources.period(header)
            if bound:
                columns[col["index"]] = bound
        for row in block["rows"]:
            label = sources.account(row["label"])
            if row.get("is_header") or not label or label in {"小计","其中","项目","类别"}:
                continue
            total = label in {"合计","总计"}
            if total and seen[key_topic] != 1:
                continue
            # A total for a named subset or a subsidiary is not the headline account.
            title = sources.compact(block.get("title") or block.get("caption"))
            if total and title and title != sources.compact(section[-1] if section else "") and sources.account(title) != heading:
                continue
            for cell in row["cells"]:
                bound = columns.get(cell["col_start"])
                amount, actual_unit = sources._cell_amount(cell["text"],unit)
                if amount is None or actual_unit not in sources.MONEY or not bound:
                    continue
                loc = cell["locator"]
                facts.append({"material_sha256":sha, "locator":f'{loc["part"]}/table[{loc["table"]}]/row[{loc["row"]}]/cell[{loc["cell"]}]',
                              "entity":entity,"scope":scope,"statement":"notes","period":bound,"unit":actual_unit,
                              "label":heading if total else label,"value":amount,"note_account":None if total else heading,
                              "extraction":"declared_financial_notes"})
    return facts
