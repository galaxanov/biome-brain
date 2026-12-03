"""Safe `when:` expression evaluator.

A biome rule like ``"moisture > 0.55 and tpi_canyon < 0 and elev < 700"`` is
compiled from a restricted AST (no ``eval`` of arbitrary Python) and evaluated
vectorized over the raster stack, returning a bool grid.

Supported: raster names (from ``allowed``), numeric constants, comparisons
(< <= > >= == !=), boolean and/or/not, unary minus, parentheses, and +-*/ for
simple arithmetic. Anything else raises ``WhenError``.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

import numpy as np

PHASE1_RASTERS = frozenset({
    "elev", "dem", "slope_deg", "aspect_deg", "northness", "eastness",
    "tpi_local", "tpi_canyon", "dist_coast_m", "dist_stream_m",
    "insolation", "fog", "moisture",
})


class WhenError(ValueError):
    pass


@dataclass(frozen=True)
class CompiledWhen:
    source: str
    node: ast.AST
    names: frozenset


_CMP = {
    ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b,
    ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b,
}
_BIN = {
    ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
}


def _collect_names(node: ast.AST, allowed: frozenset, out: set) -> None:
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            if child.id not in allowed:
                raise WhenError(f"unknown raster name {child.id!r} (allowed: {sorted(allowed)})")
            out.add(child.id)
        elif isinstance(child, ast.Call):
            raise WhenError("function calls are not allowed in when: expressions")
        elif isinstance(child, ast.Attribute):
            raise WhenError("attribute access is not allowed in when: expressions")


def compile_when(expr: str | None, allowed: frozenset = PHASE1_RASTERS) -> CompiledWhen | None:
    if expr is None:
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        raise WhenError(f"cannot parse when: {expr!r}: {e}") from e
    names: set = set()
    _collect_names(tree.body, allowed, names)
    return CompiledWhen(source=expr, node=tree.body, names=frozenset(names))


def _eval(node: ast.AST, rasters) -> "np.ndarray | float | bool":
    if isinstance(node, ast.BoolOp):
        vals = [_as_bool(_eval(v, rasters)) for v in node.values]
        op = np.logical_and if isinstance(node.op, ast.And) else np.logical_or
        out = vals[0]
        for v in vals[1:]:
            out = op(out, v)
        return out
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.Not):
            return np.logical_not(_as_bool(_eval(node.operand, rasters)))
        if isinstance(node.op, ast.USub):
            return -_eval(node.operand, rasters)
        raise WhenError(f"unsupported unary op {type(node.op).__name__}")
    if isinstance(node, ast.BinOp):
        fn = _BIN.get(type(node.op))
        if fn is None:
            raise WhenError(f"unsupported binary op {type(node.op).__name__}")
        return fn(_eval(node.left, rasters), _eval(node.right, rasters))
    if isinstance(node, ast.Compare):
        left = _eval(node.left, rasters)
        result = None
        for op, comp in zip(node.ops, node.comparators):
            fn = _CMP.get(type(op))
            if fn is None:
                raise WhenError(f"unsupported comparison {type(op).__name__}")
            right = _eval(comp, rasters)
            cmp = fn(left, right)
            result = cmp if result is None else np.logical_and(result, cmp)
            left = right
        return result
    if isinstance(node, ast.Name):
        return rasters[node.id]
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float, bool)):
            return float(node.value)
        raise WhenError(f"unsupported constant {node.value!r}")
    raise WhenError(f"unsupported expression node {type(node).__name__}")


def _as_bool(v) -> np.ndarray:
    if isinstance(v, np.ndarray) and v.dtype == bool:
        return v
    return np.asarray(v).astype(bool)


def eval_when(compiled: CompiledWhen, rasters) -> np.ndarray:
    """Evaluate a compiled when: over the raster mapping, returning a bool grid."""
    return _as_bool(_eval(compiled.node, rasters))
