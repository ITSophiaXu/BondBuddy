"""Compare a published amount to the currency display of a locked Excel formula cell."""
import re
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import unquote

from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple

from .direct_income_formulas import workbook_rows
from .direct_source_facts import UNIT_SCALE, checked_path


CENT = Decimal('0.01')


def formula_format(sources, rel, sheet, address):
    formats = sources.__dict__.setdefault('_statement_formula_formats', {})
    if (rel, sheet) not in formats:
        material = next(m for m in sources.data['materials'] if m['path'] == rel)
        path = checked_path(sources.root, rel, material['sha256'])
        book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            ws = book[sheet]
            formats[rel, sheet] = ({c.coordinate: c.number_format for row in ws for c in row if c.data_type == 'f'}
                                   if ws.sheet_state == 'visible' else {})
        finally:
            book.close()
    return formats[rel, sheet].get(address)


def matches_currency_display(facts, fact, value, field):
    if value is None or field.value is None:
        return False
    scale = Decimal(UNIT_SCALE[fact['unit']])
    note_scale = Decimal(UNIT_SCALE[field.unit])
    current, published = value * scale, field.value * note_scale
    if current == published:
        return True
    # One last digit at Excel's 15 significant decimal digits, capped at one millionth of a fen.
    # Merely rounding two genuinely different amounts to the same display must not corroborate them.
    excel_digit = Decimal(1).scaleb(value.adjusted() - 14) * scale
    if (abs(current - published) > min(excel_digit, CENT / 1_000_000) or published % CENT
            or Decimal(1).scaleb(field.value.as_tuple().exponent) * note_scale > CENT):
        return False
    sources = getattr(facts, 'component_shares', None)
    if sources is None:
        return False
    rel, suffix = fact['source'].split('#xlsx/')
    sheet, address = suffix.rsplit('/', 1)
    sheet = unquote(sheet)
    fmt = formula_format(sources, rel, sheet, address)
    if not fmt:
        return False
    sections = fmt.split(';')
    active = sections[1] if current < 0 and len(sections) > 1 else sections[0]
    # Excel's padding, alignment and escaped signs do not change the displayed number.
    active = re.sub(r'_.|\*.|\\(?=[-+()])', '', active).strip()
    numeric = re.fullmatch(r'[-+(]?(?:#,##)?0\.(0+)\)?', active)
    if not numeric:
        return False
    quantum = Decimal(1).scaleb(-len(numeric[1])) * scale
    if quantum > CENT or (current / quantum).quantize(Decimal(1), rounding=ROUND_HALF_UP) * quantum != published:
        return False
    row, col = coordinate_to_tuple(address)
    cached = workbook_rows(sources, rel, sheet)[sheet][row - 1][col - 1]
    return isinstance(cached, float) and Decimal(str(cached)) == value
