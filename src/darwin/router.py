"""Roteador automático de tarefas para subgrafos (capability ``task-router``).

O nó ``router`` do grafo principal usa :func:`triage_task` para encaminhar a
tarefa ao destino adequado: o subgrafo ``deep_research``, o subgrafo
``orchestrator`` (multiagente), o subgrafo ``validation`` (validação de
implementação git em worktree contra requisitos) ou o agente ReAct normal
(``agent``).

Triagem semântica (design D1-D4):

1. **Atalho sem LLM** — mensagens vazias ou conversa trivial curta
   (saudações, agradecimentos, confirmações) vão direto para ``agent``;
2. **Triagem LLM estruturada** — qualquer outra mensagem passa por uma
   chamada curta que devolve ``{"route": ..., "reason": ...}``, avaliando
   **necessidade** (ganho real de decompor/paralelizar em papéis distintos) e
   **viabilidade** (papéis e ferramentas somente leitura do catálogo
   ``AGENT_SPECS``; ferramentas mutantes com aprovação impedem a orquestração);
3. **Fallback seguro** — qualquer falha (modelo, parse inválido, rota
   desconhecida) cai em ``agent`` — o turno nunca morre por causa do roteamento.

**Sem cap de ``max_tokens``**: o Qwen4 é raciocinante — um teto baixo é
consumido pelo thinking e a resposta vem vazia (descoberto no e2e real da
mudança ``task-router``).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from .orchestrator import AGENT_SPECS, MUTATING_TOOLS

AGENT_ROUTE = "agent"
RESEARCH_ROUTE = "deep_research"
ORCHESTRATOR_ROUTE = "orchestrator"
VALIDATION_ROUTE = "validation"

TASK_MAX_CHARS = 4000
REASON_MAX_CHARS = 200
TRIVIAL_MAX_CHARS = 40

# Conversa trivial (pt/en) que dispensa a triagem LLM. A comparação é por
# match exato da mensagem normalizada (nunca substring) e limitada a
# ``TRIVIAL_MAX_CHARS`` — "compare A e B" é curto, mas NÃO é trivial.
_TRIVIAL_MESSAGES = frozenset(
    {
        # saudações
        "oi",
        "ola",
        "olá",
        "e ai",
        "e aí",
        "eai",
        "bom dia",
        "boa tarde",
        "boa noite",
        "tudo bem",
        "tudo bom",
        "td bem",
        # agradecimentos
        "obrigado",
        "obrigada",
        "muito obrigado",
        "muito obrigada",
        "valeu",
        "vlw",
        "thanks",
        "thank you",
        # confirmações
        "ok",
        "okay",
        "blz",
        "beleza",
        "certo",
        "entendi",
        "combinado",
        "sim",
        "nao",
        "não",
        "hmm",
        "hum",
    }
)

_ROUTE_SYNONYMS: dict[str, str] = {
    AGENT_ROUTE: AGENT_ROUTE,
    "chat": AGENT_ROUTE,
    "single": AGENT_ROUTE,
    "simples": AGENT_ROUTE,
    RESEARCH_ROUTE: RESEARCH_ROUTE,
    "research": RESEARCH_ROUTE,
    "pesquisa": RESEARCH_ROUTE,
    ORCHESTRATOR_ROUTE: ORCHESTRATOR_ROUTE,
    "orchestrate": ORCHESTRATOR_ROUTE,
    "orchestration": ORCHESTRATOR_ROUTE,
    "orquestrador": ORCHESTRATOR_ROUTE,
    "orquestracao": ORCHESTRATOR_ROUTE,
    "orquestração": ORCHESTRATOR_ROUTE,
    "multiagent": ORCHESTRATOR_ROUTE,
    "multi_agent": ORCHESTRATOR_ROUTE,
    VALIDATION_ROUTE: VALIDATION_ROUTE,
    "validate": VALIDATION_ROUTE,
    "validacao": VALIDATION_ROUTE,
    "validação": VALIDATION_ROUTE,
    "validar": VALIDATION_ROUTE,
    "verify": VALIDATION_ROUTE,
    "audit": VALIDATION_ROUTE,
    "auditoria": VALIDATION_ROUTE,
    "revisao": VALIDATION_ROUTE,
    "revisão": VALIDATION_ROUTE,
    "conferir": VALIDATION_ROUTE,
}

_FALLBACK_ORCHESTRATION_TOKENS = (
    "orchestr",
    "orquestr",
    "multiag",
    "multi-agent",
    "multi_agent",
)

_FALLBACK_VALIDATION_TOKENS = (
    "validation",
    "validacao",
    "validação",
    "validar",
    "audit",
    "auditoria",
)


@dataclass(frozen=True)
class RouteDecision:
    """Decisão da triagem: rota escolhida + motivo curto (observável no stream)."""

    route: str
    reason: str = ""


# ---------------------------------------------------------------------------
# Atalho sem LLM (design D2)
# ---------------------------------------------------------------------------


def _normalize_trivial(text: str) -> str:
    """Minúsculas, espaços colapsados e pontuação/emoji das bordas removidos."""
    normalized = " ".join((text or "").lower().split())
    start = 0
    end = len(normalized)
    while start < end and not normalized[start].isalnum():
        start += 1
    while end > start and not normalized[end - 1].isalnum():
        end -= 1
    return normalized[start:end].strip()


def _is_trivial(text: str) -> bool:
    normalized = _normalize_trivial(text)
    return (
        bool(normalized)
        and len(normalized) <= TRIVIAL_MAX_CHARS
        and normalized in _TRIVIAL_MESSAGES
    )


# ---------------------------------------------------------------------------
# Prompt de triagem (design D3/D4)
# ---------------------------------------------------------------------------


def build_triage_prompt(max_subtasks: int = 6) -> str:
    """Prompt da triagem estruturada, montado a partir do catálogo real de papéis."""
    roles = "\n".join(
        f"- {spec.name}: {spec.description} (ferramentas: {', '.join(spec.tool_names)})"
        for spec in AGENT_SPECS.values()
    )
    mutating = ", ".join(sorted(MUTATING_TOOLS))
    return (
        "Você é o triador de tarefas do Darwin. Decida para onde rotear a mensagem "
        "do usuário entre `agent`, `deep_research`, `orchestrator` e `validation`.\n"
        "Papéis de agente disponíveis para orquestração (somente leitura):\n"
        f"{roles}\n"
        "Ferramentas COM aprovação humana, indisponíveis a workers paralelos: "
        f"{mutating}.\n"
        "Critérios de necessidade e viabilidade:\n"
        "- `orchestrator`: SOMENTE quando a tarefa se decompõe em pelo menos 2 "
        "subtarefas úteis e distintas (no máximo "
        f"{max_subtasks} subtarefas) que se beneficiam de papéis diferentes do "
        "catálogo (ex.: pesquisador para levantar dados atuais na web + analista "
        "para calcular ou ler arquivos do projeto), com paralelismo e/ou "
        "dependências, E todas as ações necessárias cabem nas ferramentas "
        "somente leitura dos papéis (web_search, web_fetch, calculator, "
        "run_python, read_file, list_dir, find_files, grep_files).\n"
        "- `agent`: tarefa simples ou de um único domínio, conversa, QUALQUER "
        "tarefa que exija executar comandos de terminal ou escrever/editar "
        "arquivos (mesmo que pareça composta — ferramentas mutantes exigem "
        "aprovação e ficam no agente), ou quando a decomposição não trouxer "
        "ganho claro; na dúvida, escolha `agent`.\n"
        "- `deep_research`: a mensagem pede uma pesquisa profunda/ampla na web "
        "que gera um relatório com fontes.\n"
        "- `validation`: o pedido é validar/verificar/auditar uma implementação "
        "git (branch, tag ou commit identificável) contra requisitos (spec/change "
        "OpenSpec no repositório ou requisitos descritos na própria mensagem). "
        "Pode pausar para aprovação de verificações; revisão genérica de código "
        "sem alvo/fonte identificável, conversa ou tarefa comum continuam em "
        "`agent`.\n"
        "Responda APENAS com um objeto JSON válido, sem texto fora do JSON, no "
        "formato:\n"
        '{"route":"agent|deep_research|orchestrator|validation","reason":"<frase '
        'curta no idioma da tarefa>"}'
    )


# ---------------------------------------------------------------------------
# Parse tolerante da resposta (design D3)
# ---------------------------------------------------------------------------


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


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """Primeiro objeto JSON válido da resposta (tolerante a cercas e prosa)."""
    raw = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, flags=re.DOTALL)
    if fence:
        raw = fence.group(1).strip()
    decoder = json.JSONDecoder()
    for index, char in enumerate(raw):
        if char != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(raw[index:])
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def _normalize_route(value: Any) -> str:
    if not isinstance(value, str):
        return AGENT_ROUTE
    key = value.strip().lower()
    mapped = _ROUTE_SYNONYMS.get(key)
    if mapped is not None:
        return mapped
    key = key.replace("-", "_").replace(" ", "_")
    return _ROUTE_SYNONYMS.get(key, AGENT_ROUTE)


def _truncate_reason(value: str) -> str:
    text = (value or "").strip()
    if len(text) <= REASON_MAX_CHARS:
        return text
    return text[: REASON_MAX_CHARS - 3].rstrip() + "..."


def _fallback_route_from_text(text: str) -> str:
    """Veredito simples sobre o texto cru quando não há JSON válido."""
    lowered = (text or "").lower()
    if "research" in lowered:
        return RESEARCH_ROUTE
    if any(token in lowered for token in _FALLBACK_ORCHESTRATION_TOKENS):
        return ORCHESTRATOR_ROUTE
    if any(token in lowered for token in _FALLBACK_VALIDATION_TOKENS):
        return VALIDATION_ROUTE
    return AGENT_ROUTE


def parse_triage_response(text: str) -> RouteDecision:
    """Interpreta a resposta do LLM de triagem (JSON tolerante + fallback)."""
    obj = _extract_json_object(text)
    if obj is None:
        return RouteDecision(route=_fallback_route_from_text(text), reason="")
    route = _normalize_route(obj.get("route"))
    raw_reason = obj.get("reason")
    reason = _truncate_reason(raw_reason) if isinstance(raw_reason, str) else ""
    return RouteDecision(route=route, reason=reason)


# ---------------------------------------------------------------------------
# Triagem (design D1)
# ---------------------------------------------------------------------------


def triage_task(
    text: str,
    model: BaseChatModel | None = None,
    *,
    max_subtasks: int = 6,
) -> RouteDecision:
    """Decide a rota para a mensagem com critérios de necessidade/viabilidade.

    Mensagem vazia ou conversa trivial curta → ``agent`` sem chamar o modelo.
    Qualquer outra mensagem passa por uma chamada LLM de triagem estruturada.
    Fallback seguro: ``agent`` em ausência de modelo, exceção ou parse inválido.
    """
    stripped = (text or "").strip()
    if not stripped or _is_trivial(stripped):
        return RouteDecision(route=AGENT_ROUTE)
    if model is None:
        return RouteDecision(route=AGENT_ROUTE)
    try:
        response = model.invoke(
            [
                SystemMessage(content=build_triage_prompt(max_subtasks)),
                HumanMessage(content=stripped[:TASK_MAX_CHARS]),
            ]
        )
    except Exception:
        return RouteDecision(route=AGENT_ROUTE)
    try:
        return parse_triage_response(_extract_text(response))
    except Exception:
        return RouteDecision(route=AGENT_ROUTE)


def decide_route(
    text: str,
    model: BaseChatModel | None = None,
    *,
    max_subtasks: int = 6,
) -> str:
    """Wrapper de compatibilidade: devolve apenas a rota decidida pela triagem."""
    return triage_task(text, model, max_subtasks=max_subtasks).route


__all__ = [
    "AGENT_ROUTE",
    "ORCHESTRATOR_ROUTE",
    "RESEARCH_ROUTE",
    "VALIDATION_ROUTE",
    "RouteDecision",
    "build_triage_prompt",
    "decide_route",
    "parse_triage_response",
    "triage_task",
]
