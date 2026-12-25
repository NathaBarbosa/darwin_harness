"""Subgrafo de deep research: pesquisa iterativa com relatório Markdown.

A tool :func:`deep_research` invoca um subgrafo agêntico (design D1/D2 da
mudança ``deep-research``)::

    START -> researcher <-> collect -> (orçamento?) -> synthesizer -> END

- ``researcher``: LLM (``build_llm``) com ``web_search``/``web_fetch``
  vinculadas, guiado por prompt de metodologia (planejar -> buscar -> ler
  -> decidir quando há evidência suficiente);
- ``collect``: executa as chamadas pedidas, registra achados
  (``{url, title, excerpt}`` com trecho limitado a ``RESEARCH_EXCERPT_CHARS``
  — gestão de contexto do D3) e incrementa o orçamento
  (``RESEARCH_MAX_TOOL_CALLS``);
- ``synthesizer``: produz o relatório Markdown (Resumo/Achados/Fontes) com
  citações ``[n]``, limitações e no idioma da tarefa.

Isolamento (D7): o subgrafo só tem tools read-only — nenhum
``interrupt``/aprovação — e o estado interno não vaza para a conversa do
pai. O relatório volta inline truncado em ``MAX_OUTPUT_CHARS`` e é salvo
completo no workspace da thread quando há ``thread_id`` no contexto (D4).

O mesmo núcleo (:func:`run_research` + :func:`save_report`) serve à tool
:func:`deep_research` e ao nó roteado pelo router (:func:`build_research_node`,
mudança ``task-router``).
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph

from .config import Settings, get_settings
from .llm import build_llm
from .webfetch import fetch_page, format_search_results, search_results, web_fetch, web_search
from .workspaces import resolve_thread_id, resolve_thread_workspace

MAX_OUTPUT_CHARS = 20_000
RESEARCH_EXCERPT_CHARS = 3_000
SLUG_MAX_CHARS = 40


class Finding(TypedDict):
    """Fonte coletada na pesquisa (resultado de busca ou página lida)."""

    url: str
    title: str
    excerpt: str


def _extend(existing: list | None, new: list | None) -> list:
    """Reducer de acréscimo: ``messages`` e ``findings`` acumulam entre nós."""
    return [*(existing or []), *(new or [])]


class ResearchState(TypedDict):
    """Estado do subgrafo de pesquisa."""

    task: str
    messages: Annotated[list, _extend]
    findings: Annotated[list, _extend]
    tool_calls: int
    web_ok: int
    report: str


RESEARCHER_PROMPT = (
    "Você é um pesquisador sistemático. Recebe uma tarefa e deve cumpri-la "
    "usando web_search e web_fetch.\n"
    "Método: (1) identifique o que a tarefa pergunta; (2) busque amplo com "
    "web_search (várias consultas quando útil); (3) leia as fontes mais "
    "promissoras com web_fetch; (4) continue iterando enquanto houver lacuna "
    "de evidência; (5) quando tiver evidência suficiente, PARE de pedir "
    "ferramentas e responda apenas com a palavra PRONTO — o relatório final "
    "é gerado por outra etapa.\n"
    "Se uma ferramenta falhar (ex.: bloqueio/CAPTCHA), tente consulta ou "
    "fonte alternativa antes de desistir. Não invente fatos, dados nem URLs."
)

SYNTHESIZER_PROMPT = (
    "Você sintetiza um relatório de pesquisa em Markdown APENAS a partir dos "
    "achados registrados fornecidos. Estrutura obrigatória:\n\n"
    "# <título da pesquisa>\n\n"
    "## Resumo\n<2 a 4 parágrafos diretos>\n\n"
    "## Achados\n<subseções com afirmações citando as fontes como [n]>\n\n"
    "## Fontes\n<[n] título — URL, uma por linha>\n\n"
    "Inclua a seção '## Limitações' quando houver falhas ou lacunas.\n"
    "Regras: cite apenas fontes da lista; escreva no idioma da tarefa; não "
    "inventé conteúdo além dos achados."
)


def _message_text(response: BaseMessage) -> str:
    """Extrai texto plano de uma mensagem (content str ou lista de blocos)."""
    content = getattr(response, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks: list[str] = []
        for block in content:
            if isinstance(block, str):
                chunks.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                chunks.append(str(block.get("text", "")))
        return "".join(chunks)
    return str(content)


def _report_slug(task: str) -> str:
    """Slug sanitizado (e limitado) derivado da tarefa, para o nome do arquivo."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", task.strip().lower())[:SLUG_MAX_CHARS].strip("-._")
    return slug or "relatorio"


def build_research_graph(model: Any = None, settings: Settings | None = None):
    """Monta e compila o subgrafo de pesquisa (sem checkpointer — D1)."""
    settings = settings or get_settings()
    model = model or build_llm(settings)
    budget = max(1, settings.research_max_tool_calls)
    model_with_tools = model.bind_tools([web_search, web_fetch])

    def researcher(state: ResearchState) -> dict:
        messages = list(state.get("messages") or [])
        if not messages:
            messages = [
                SystemMessage(content=RESEARCHER_PROMPT),
                HumanMessage(content=state["task"]),
            ]
        response = model_with_tools.invoke(messages)
        return {"messages": [response]}

    def collect(state: ResearchState) -> dict:
        """Executa as tool calls do researcher, registra achados e conta orçamento."""
        last = list(state["messages"])[-1]
        tool_calls = state.get("tool_calls", 0)
        web_ok = state.get("web_ok", 0)
        new_findings: list[Finding] = []
        new_messages: list[BaseMessage] = []
        for call in getattr(last, "tool_calls", None) or []:
            tool_calls += 1
            name = call.get("name", "")
            args = call.get("args") or {}
            call_id = call.get("id", "")
            if name == "web_search":
                query = str(args.get("query", ""))
                results, error = search_results(query, args.get("max_results", 5))
                if error:
                    new_messages.append(ToolMessage(content=error, tool_call_id=call_id))
                    continue
                web_ok += 1
                for item in results:
                    new_findings.append(
                        {
                            "url": item["url"],
                            "title": item["title"] or item["url"],
                            "excerpt": item["snippet"][:RESEARCH_EXCERPT_CHARS],
                        }
                    )
                new_messages.append(
                    ToolMessage(content=format_search_results(query, results), tool_call_id=call_id)
                )
            elif name == "web_fetch":
                url = str(args.get("url", ""))
                text, error = fetch_page(url)
                if error:
                    new_messages.append(ToolMessage(content=error, tool_call_id=call_id))
                    continue
                web_ok += 1
                excerpt = text[:RESEARCH_EXCERPT_CHARS]
                title = next((line.strip() for line in excerpt.splitlines() if line.strip()), url)
                new_findings.append({"url": url, "title": title[:80], "excerpt": excerpt})
                new_messages.append(ToolMessage(content=f"[fetch: ok]\n{excerpt}", tool_call_id=call_id))
            else:
                new_messages.append(
                    ToolMessage(content=f"Erro: ferramenta '{name}' não existe no research.", tool_call_id=call_id)
                )
        return {
            "messages": new_messages,
            "findings": new_findings,
            "tool_calls": tool_calls,
            "web_ok": web_ok,
        }

    def route_from_researcher(state: ResearchState) -> str:
        last = list(state["messages"])[-1]
        if getattr(last, "tool_calls", None):
            return "collect"
        return "synthesizer"

    def route_after_collect(state: ResearchState) -> str:
        if state.get("tool_calls", 0) >= budget:
            return "synthesizer"  # orçamento esgotado: sintetiza com o coletado
        return "researcher"

    def synthesizer(state: ResearchState) -> dict:
        findings = list(state.get("findings") or [])
        if not findings:
            return {"report": ""}  # nada coletado: a tool trata a falha (D8)
        findings_block = "\n\n".join(
            f"[{index}] {finding['title']}\nURL: {finding['url']}\nTrecho: {finding['excerpt']}"
            for index, finding in enumerate(findings, start=1)
        )
        messages = [
            SystemMessage(content=SYNTHESIZER_PROMPT),
            HumanMessage(content=f"Tarefa: {state['task']}\n\nAchados registrados:\n\n{findings_block}"),
        ]
        response = model.invoke(messages)
        return {"report": _message_text(response).strip()}

    builder = StateGraph(ResearchState)
    builder.add_node("researcher", researcher)
    builder.add_node("collect", collect)
    builder.add_node("synthesizer", synthesizer)
    builder.add_edge(START, "researcher")
    builder.add_conditional_edges(
        "researcher",
        route_from_researcher,
        {"collect": "collect", "synthesizer": "synthesizer"},
    )
    builder.add_conditional_edges(
        "collect",
        route_after_collect,
        {"researcher": "researcher", "synthesizer": "synthesizer"},
    )
    builder.add_edge("synthesizer", END)
    return builder.compile()


def run_research(task: str, settings: Settings | None = None, model: Any = None) -> dict:
    """Invoca o subgrafo de pesquisa; devolve ``{"report": str, "web_ok": int}``.

    Núcleo compartilhado entre a tool :func:`deep_research` e o nó gerado
    por :func:`build_research_node` (tarefa roteada pelo router). Pode
    lançar exceções de infraestrutura — quem chama trata (fallback seguro).
    """
    settings = settings or get_settings()
    budget = max(1, settings.research_max_tool_calls)
    graph = build_research_graph(model=model, settings=settings)
    result = graph.invoke(
        {
            "task": task.strip(),
            "messages": [],
            "findings": [],
            "tool_calls": 0,
            "web_ok": 0,
            "report": "",
        },
        config={"recursion_limit": 2 * budget + 6},
    )
    return {
        "report": str(result.get("report") or "").strip(),
        "web_ok": int(result.get("web_ok", 0)),
    }


def save_report(settings: Settings, report: str, task: str, thread_id: str | None) -> Path | None:
    """Grava o relatório completo no workspace da thread; ``None`` se não couber."""
    if not thread_id:
        return None
    workspace = resolve_thread_workspace(settings, thread_id)
    if workspace is None:
        return None
    candidate = workspace / f"relatorio-{_report_slug(task)}-{uuid.uuid4().hex[:6]}.md"
    try:
        candidate.write_text(report, encoding="utf-8")
        return candidate
    except OSError:
        return None


@tool
def deep_research(task: str) -> str:
    """Realiza pesquisa profunda sobre um tema e devolve relatório Markdown com fontes.

    Use quando o usuário pedir pesquisa ou investigação aprofundada sobre um
    assunto: a tool planeja consultas, busca na web (web_search), lê páginas
    (web_fetch) e sintetiza um relatório com citações numeradas. Pode levar
    alguns minutos. Operação somente leitura: não requer aprovação.

    Args:
        task: Tópico ou pergunta de pesquisa (claro e completo).
    """
    settings = get_settings()
    if not task or not task.strip():
        return "Erro: task vazia. Informe um tópico ou pergunta de pesquisa."

    try:
        outcome = run_research(task.strip(), settings=settings)
    except Exception as exc:  # falha de infraestrutura: nunca derruba o grafo (D8)
        return f"Erro: research falhou: {type(exc).__name__}: {exc}"

    report = outcome["report"]
    if not report or outcome["web_ok"] == 0:
        return (
            "Erro: research não produziu relatório (nenhuma fonte coletada com "
            "sucesso). Tente novamente mais tarde ou reformule a tarefa."
        )

    parts = ["[research: ok]"]
    saved_path = save_report(settings, report, task.strip(), resolve_thread_id())
    if saved_path is not None:
        parts.append(f"Relatório completo salvo em: {saved_path}")
    parts.append(report)

    output = "\n".join(parts)
    if len(output) > MAX_OUTPUT_CHARS:
        output = output[:MAX_OUTPUT_CHARS] + f"\n... [saida truncada: {len(output)} caracteres no total]"
    return output


def build_research_node(settings: Settings | None = None, model: Any = None):
    """Constrói nó do grafo principal que executa deep research como resposta.

    Usado pelo ``SUBGRAPH_REGISTRY`` do grafo (tarefa roteada pelo router):
    a tarefa vem da última mensagem human do turno; o relatório (ou a falha
    amigável) vira mensagem do assistente e encerra o turno. Mesma fonte da
    tool (:func:`run_research` + :func:`save_report`) — nunca lança exceção.
    """

    def research_node(state: dict) -> dict:
        settings_node = settings or get_settings()
        task = ""
        for message in reversed(list(state.get("messages") or [])):
            if getattr(message, "type", "") == "human":
                task = _message_text(message).strip()
                break
        if not task:
            return {
                "messages": [
                    AIMessage(content="Erro: tarefa de pesquisa vazia. Especifique o que investigar.")
                ]
            }
        try:
            outcome = run_research(task, settings=settings_node, model=model)
        except Exception as exc:
            return {"messages": [AIMessage(content=f"Erro: research falhou: {type(exc).__name__}: {exc}")]}
        report = outcome["report"]
        if not report or outcome["web_ok"] == 0:
            return {
                "messages": [
                    AIMessage(
                        content=(
                            "Erro: research não produziu relatório "
                            "(nenhuma fonte coletada com sucesso)."
                        )
                    )
                ]
            }
        save_report(settings_node, report, task, resolve_thread_id())
        return {"messages": [AIMessage(content=report)]}

    return research_node


__all__ = [
    "deep_research",
    "build_research_graph",
    "run_research",
    "save_report",
    "build_research_node",
    "ResearchState",
    "Finding",
]