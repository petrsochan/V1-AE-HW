"""Nástroj: bezpečný matematický výpočet (bez eval – vlastní vyhodnocení AST)."""

from __future__ import annotations

import ast
import math
import operator

from pydantic import BaseModel, Field, field_validator

from .base import ToolError

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}

_FUNCTIONS = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "floor": math.floor,
    "ceil": math.ceil,
    "log": math.log,      # log(x) nebo log(x, základ)
    "log10": math.log10,
    "exp": math.exp,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "factorial": math.factorial,
    "min": min,
    "max": max,
}
_CONSTANTS = {"pi": math.pi, "e": math.e}

MAX_EXPONENT = 10_000
MAX_INT_BITS = 13_000  # ≈ 3900 číslic – pod limitem 4300 číslic pro int -> str v Pythonu 3.11+
MAX_LENGTH = 300


class CalculateArgs(BaseModel):
    expression: str = Field(
        ...,
        description=(
            "Matematický výraz v syntaxi Pythonu, např. '(12.5 * 4) / 3 + sqrt(16)'. "
            "Podporuje + - * / // % **, závorky, funkce "
            + ", ".join(sorted(_FUNCTIONS))
            + " a konstanty pi, e. Desetinná čárka musí být tečka."
        ),
        min_length=1,
        max_length=MAX_LENGTH,
    )

    @field_validator("expression")
    @classmethod
    def _normalize(cls, v: str) -> str:
        v = v.strip().replace("^", "**").replace("×", "*").replace("÷", "/")
        if not v:
            raise ValueError("výraz nesmí být prázdný")
        return v


def _check_size(value: float | int) -> float | int:
    if isinstance(value, int) and value.bit_length() > MAX_INT_BITS:
        raise ToolError("Výsledek je příliš velké číslo")
    return value


def _eval(node: ast.AST) -> float | int:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in _CONSTANTS:
            return _CONSTANTS[node.id]
        raise ToolError(f"Neznámá proměnná nebo konstanta '{node.id}'")
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > MAX_EXPONENT:
                raise ToolError(f"Exponent je příliš velký (max {MAX_EXPONENT})")
            # Odhad velikosti výsledku ještě před výpočtem – (10**10000)**10000 by zamrzlo.
            if isinstance(left, int) and isinstance(right, int) and right > 0 and (left.bit_length() - 1) * right > MAX_INT_BITS:
                raise ToolError("Výsledek by byl příliš velké číslo")
        result = _BIN_OPS[type(node.op)](left, right)
        if isinstance(result, complex):
            raise ToolError("Výsledek by byl komplexní číslo (záporný základ s neceločíselným exponentem)")
        return _check_size(result)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fname = node.func.id
        if fname not in _FUNCTIONS:
            raise ToolError(f"Nepodporovaná funkce '{fname}'. Povolené: {', '.join(sorted(_FUNCTIONS))}")
        if node.keywords:
            raise ToolError("Pojmenované argumenty funkcí nejsou podporovány")
        args = [_eval(a) for a in node.args]
        if fname == "factorial" and args and args[0] > 1000:
            raise ToolError("factorial je omezen na n <= 1000")
        return _check_size(_FUNCTIONS[fname](*args))
    raise ToolError(f"Nepodporovaná část výrazu: {ast.dump(node)[:80]}")


def calculate(args: CalculateArgs) -> dict:
    try:
        tree = ast.parse(args.expression, mode="eval")
    except SyntaxError as exc:
        raise ToolError(f"Syntaktická chyba ve výrazu '{args.expression}': {exc.msg}") from exc
    try:
        result = _eval(tree)
    except ZeroDivisionError as exc:
        raise ToolError("Dělení nulou není definováno") from exc
    except (ValueError, OverflowError, TypeError) as exc:
        raise ToolError(f"Matematická chyba: {exc}") from exc
    if isinstance(result, float):
        if math.isnan(result) or math.isinf(result):
            raise ToolError("Výsledek není konečné číslo")
        result = round(result, 10)
    return {"expression": args.expression, "result": result}
