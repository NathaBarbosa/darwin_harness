"""Ferramentas expostas ao agente.

Por enquanto ha apenas uma calculadora de exemplo, para exercitar o ciclo
ReAct (chamada de ferramenta -> observacao -> resposta final). Novas
ferramentas do dominio do agente devem ser adicionadas aqui e incluidas em
``TOOLS``.
"""

from __future__ import annotations

import ast
import operator
from typing import Callable

from langchain_core.tools import BaseTool, tool

from .sandbox import run_python

_BINARY_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.FloorDiv: operator.floordiv,
}
_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        return _BINARY_OPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    raise ValueError("Expressao nao suportada: apenas numeros e operadores aritmeticos.")


@tool
def calculator(expression: str) -> str:
    """Calcula uma expressao aritmetica, por exemplo '(2 + 3) * 4 / 2'.

    Args:
        expression: Expressao matematica com numeros e os operadores
            +, -, *, /, //, %, ** e parenteses.
    """
    try:
        tree = ast.parse(expression, mode="eval")
        result = _eval_node(tree)
    except (SyntaxError, ValueError, ZeroDivisionError) as exc:
        return f"Erro ao calcular '{expression}': {exc}"
    if result.is_integer():
        return str(int(result))
    return str(result)


TOOLS: list[BaseTool] = [calculator, run_python]
