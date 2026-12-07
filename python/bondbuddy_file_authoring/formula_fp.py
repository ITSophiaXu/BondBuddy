"""Evaluate only arithmetic on named rule-pack inputs; prove a formula on prior columns."""
import ast
from dataclasses import dataclass
from decimal import Decimal, DecimalException
from functools import lru_cache
import operator

from .numfmt import at_display


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


@lru_cache(maxsize=256)
def formula_tree(expression):
    return ast.parse(expression, mode="eval").body


def calculate(expression, inputs):
    def value(node):
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            return OPS[type(node.op)](value(node.left), value(node.right))
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            return inputs[node.value.id + "." + node.attr]
        if isinstance(node, ast.Name):
            return inputs[node.id]
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return Decimal(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -value(node.operand)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ABS" and len(node.args) == 1 and not node.keywords:
            return abs(value(node.args[0]))
        raise ValueError("unsupported financial formula")
    try:
        result = value(formula_tree(expression))
        return result if isinstance(result, Decimal) and result.is_finite() else None
    except (KeyError, DecimalException, ZeroDivisionError, TypeError):
        return None


@dataclass(frozen=True)
class Column:
    loc: str
    shown: Decimal
    places: int
    interim: bool
    inputs: dict


def fingerprint_and_compute(variants, history, target, places, *, minimum=2, interim=None):
    if len(history) < minimum or len({c.loc for c in history}) != len(history):
        return None, "FP_TOO_FEW_COLUMNS"
    if interim is not None and not any(c.interim == interim for c in history):
        return None, "FP_NO_SAME_KIND_COLUMN"
    fits = []
    for expression in variants:
        for c in history:
            computed = calculate(expression, c.inputs)
            if computed is None or at_display(computed, c.places) != c.shown:
                break
        else:
            fits.append(expression)
    if not fits:
        return None, "FP_NO_VARIANT"
    values = [calculate(expr, target) for expr in fits]
    if any(v is None for v in values):
        return None, "FP_INPUT_MISSING"
    shown = {at_display(v, places) for v in values}
    if len(shown) != 1:
        return None, "FP_AMBIGUOUS"
    return shown.pop(), {"variants": fits, "columns": [c.loc for c in history]}
