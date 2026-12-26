"""Ferramentas expostas ao agente.

Registro ``TOOLS``: ``calculator`` (aritmética), ``run_python`` (sandbox
Docker), ``run_terminal`` (terminal no host com aprovação humana por
comando), ``web_search``/``web_fetch`` (web somente leitura),
``deep_research`` (subgrafo de pesquisa profunda) e as tools de arquivos
no host ``read_file``/``write_file``/``edit_file``/``list_dir``/
``find_files``/``grep_files`` (fs-host: leitura sem aprovação, escrita
com aprovação). Novas ferramentas do dominio do agente devem ser
adicionadas aqui e incluidas em ``TOOLS``.
"""

from __future__ import annotations

import ast
import operator
from collections.abc import Callable

from langchain_core.tools import BaseTool, tool

from .files import edit_file, find_files, grep_files, list_dir, read_file, write_file
from .research import deep_research
from .sandbox import run_python
from .terminal import run_terminal
from .webfetch import web_fetch, web_search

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


TOOLS: list[BaseTool] = [
    calculator,
    run_python,
    run_terminal,
    web_fetch,
    web_search,
    deep_research,
    read_file,
    write_file,
    edit_file,
    list_dir,
    find_files,
    grep_files,
]
