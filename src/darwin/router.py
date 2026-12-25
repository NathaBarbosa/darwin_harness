"""Roteador automático de tarefas para subgrafos (capability ``task-router``).

O nó ``router`` do grafo principal usa :func:`decide_route` para encaminhar
a tarefa ao subgrafo registrado adequado (hoje: deep research) ou ao agente
ReAct normal. Classificação em duas camadas (design D2):

1. **Gate por keyword** — mensagem sem palavras-chave de pesquisa vai
   direto para ``agent``, sem chamada de modelo (zero custo em texto comum,
   trivial ou longo);
2. **LLM de uma palavra** — com keyword, chamada mínima no mesmo modelo e
   parse defensivo. **Sem cap de ``max_tokens``**: o Qwen4 é raciocinante —
   um teto baixo é consumido pelo thinking e a resposta vem vazia (descoberto
   no e2e real da mudança ``task-router``); o prompt de uma palavra já basta.

**Fallback seguro**: qualquer falha (modelo, parse, rota desconhecida) cai
em ``agent`` — o turno nunca morre por causa do roteamento.
"""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

AGENT_ROUTE = "agent"
RESEARCH_ROUTE = "deep_research"
ORCHESTRATOR_ROUTE = "orchestrator"

# Palavras-chave que sinalizam pesquisa profunda (pt/en). Gate: sem uma
# delas, nenhuma chamada de classificação é feita.
RESEARCH_KEYWORDS = (
    "pesquis",
    "investig",
    "a fundo",
    "em profundidade",
    "deep research",
    "relatório",
    "relatorio",
    "fontes",
    "research",
    "report",
)

# Palavras-chave que sinalizam tarefa composta (orquestração). O gate só
# decide se vale chamar o LLM classificador; a rota final continua sendo
# decisão da classificação de uma palavra.
ORCHESTRATION_KEYWORDS = (
    "orchestr",
    "orquestr",
    "multiagente",
    "multi-agente",
    "múltiplos agentes",
    "multiplos agentes",
    "em etapas",
    "divida",
    "decomponha",
    "workflow",
    "fluxo de trabalho",
    "compare",
    "pesquise e",
    "investigue e",
)

_CLASSIFY_PROMPT = (
    "Classifique a mensagem do usuário. Responda APENAS com uma palavra: "
    "'research' se a mensagem pede pesquisa aprofundada com fontes (ex.: "
    "'pesquise a fundo', 'investigação com fontes', 'relatório sobre'); "
    "'orchestrate' se a mensagem pede uma tarefa composta que combina áreas "
    "ou etapas e se beneficia de subtarefas executadas por múltiplos agentes "
    "(ex.: 'compare', 'em etapas', 'múltiplos agentes', 'orquestre'); "
    "'chat' para qualquer outra coisa. Responda só a palavra."
)


def _extract_text(response: BaseMessage) -> str:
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


def _looks_routable(text: str) -> bool:
    lowered = text.lower()
    return any(keyword in lowered for keyword in RESEARCH_KEYWORDS) or any(
        keyword in lowered for keyword in ORCHESTRATION_KEYWORDS
    )


def decide_route(text: str, model: BaseChatModel | None = None) -> str:
    """Classifica a mensagem em uma rota (`deep_research`, `orchestrator` ou `agent`).

    Gate por keyword: sem keyword de pesquisa ou de orquestração (ou
    mensagem vazia) → ``agent`` sem nenhuma chamada de modelo. Com keyword
    → classificação LLM de uma palavra (`research`/`orchestrate`/`chat`).
    Fallback seguro: qualquer exceção ou resposta inesperada → ``agent``.
    """
    stripped = (text or "").strip()
    if not stripped or not _looks_routable(stripped):
        return AGENT_ROUTE
    if model is None:
        return AGENT_ROUTE
    try:
        response = model.invoke(
            [SystemMessage(content=_CLASSIFY_PROMPT), HumanMessage(content=stripped[:4000])],
        )
        verdict = _extract_text(response).strip().lower()
    except Exception:
        return AGENT_ROUTE
    if "research" in verdict:
        return RESEARCH_ROUTE
    if "orchestr" in verdict or "orquestr" in verdict:
        return ORCHESTRATOR_ROUTE
    return AGENT_ROUTE


__all__ = [
    "decide_route",
    "RESEARCH_KEYWORDS",
    "ORCHESTRATION_KEYWORDS",
    "AGENT_ROUTE",
    "RESEARCH_ROUTE",
    "ORCHESTRATOR_ROUTE",
]