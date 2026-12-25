"""Orquestração multiagente: planejar → despachar em paralelo → sintetizar.

Subgrafo roteado pela terceira rota do router (``orchestrator``)::

    START → planner → supervisor ─┬─(Send por subtarefa pronta)─→ worker ─┐
                                   │                                        │
                                   └────────────→ synthesize → END ←────────┘

- ``planner``: LLM decompõe a tarefa em subtarefas (id, papel, objetivo,
  dependências), com validação estrita e fallback ``generalista`` único;
- ``supervisor``: nó de passagem; a aresta condicional despacha em paralelo
  (``Send``) as subtarefas prontas — dependências já em estado terminal — até
  o limite de paralelismo — e aciona a síntese quando todas terminaram;
- ``worker``: agente ReAct limitado às ferramentas do seu papel (allowlist de
  ``AGENT_SPECS``) e a um orçamento de chamadas; falhas ficam isoladas na
  subtarefa (status ``error``), sem derrubar o turno;
- ``synthesize``: compõe a resposta final em Markdown citando as subtarefas e
  listando limitações; se o modelo falhar, monta um relatório determinístico.

Segurança (design D2/D5): nenhum papel desta capacidade expõe ferramentas
mutantes com aprovação (``run_terminal``, ``write_file``, ``edit_file``),
então workers paralelos nunca pausam em ``interrupt``. Eventos de progresso
são emitidos pelo stream custom do LangGraph com ``type="subtask"`` e
repassados pelo nó externo (:func:`build_orchestrator_node`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from .config import Settings, get_settings
from .llm import build_llm
from .tools import TOOLS

EVENT_TYPE = "subtask"
EVENT_PREVIEW_CHARS = 500
OBJECTIVE_MAX_CHARS = 2000
WORKER_RESULT_MAX_CHARS = 8000

# Ferramentas que pausam em aprovação humana (interrupt): proibidas nos
# workers desta capacidade (fan-out paralelo não tem HITL).
MUTATING_TOOLS = frozenset({"run_terminal", "write_file", "edit_file"})

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,15}$")


# ---------------------------------------------------------------------------
# Registro de agentes especializados (design D2)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AgentSpec:
    """Contrato de um papel de agente: prompt próprio + allowlist de tools."""

    name: str
    description: str
    system_prompt: str
    tool_names: tuple[str, ...]


_PESQUISADOR_PROMPT = (
    "Você é o agente pesquisador do Darwin. Cumpra o objetivo da sua subtarefa "
    "buscando e lendo fontes na web com web_search e web_fetch.\n"
    "Método: busque consultas variadas, leia as páginas mais promissoras, "
    "registre números, datas e URLs exatas; se uma fonte falhar, tente outra. "
    "Não invente fatos, dados nem URLs. Ao final, responda em texto corrido "
    "(Markdown curto) com um resumo factual do que encontrou, citando as URLs "
    "usadas. Se a evidência não bastar, diga o que ficou em aberto."
)

_ANALISTA_PROMPT = (
    "Você é o agente analista do Darwin. Cumpra o objetivo da sua subtarefa "
    "usando cálculo (calculator), execução de Python em sandbox isolado "
    "(run_python) e leitura de arquivos do projeto (read_file, list_dir, "
    "find_files, grep_files).\n"
    "Seja preciso: mostre as contas e valores obtidos, cite caminhos de arquivo "
    "e trechos relevantes; não invente resultados nem conteúdo de arquivo. Ao "
    "final, responda em texto corrido (Markdown curto) com o resumo do que "
    "analisou e concluiu. Você não pode alterar arquivos nem executar comandos "
    "no terminal."
)

_GENERALISTA_PROMPT = (
    "Você é o agente generalista do Darwin. Cumpra o objetivo da sua subtarefa "
    "usando as ferramentas somente leitura disponíveis (web_search, web_fetch, "
    "calculator, run_python, read_file, list_dir, find_files, grep_files) "
    "conforme necessário.\n"
    "Não invente fatos, dados nem URLs; se uma ferramenta falhar, adapte a "
    "abordagem. Ao final, responda em texto corrido (Markdown curto) com um "
    "resumo factual do que produziu e, se aplicável, o que ficou em aberto."
)

AGENT_SPECS: dict[str, AgentSpec] = {
    "pesquisador": AgentSpec(
        name="pesquisador",
        description="pesquisa na web (busca e leitura de fontes) e resume achados com URLs",
        system_prompt=_PESQUISADOR_PROMPT,
        tool_names=("web_search", "web_fetch"),
    ),
    "analista": AgentSpec(
        name="analista",
        description="cálculos, execução de Python em sandbox e leitura de arquivos do projeto",
        system_prompt=_ANALISTA_PROMPT,
        tool_names=("calculator", "run_python", "read_file", "list_dir", "find_files", "grep_files"),
    ),
    "generalista": AgentSpec(
        name="generalista",
        description="tarefa genérica; todas as ferramentas somente leitura (usado no fallback)",
        system_prompt=_GENERALISTA_PROMPT,
        tool_names=(
            "web_search",
            "web_fetch",
            "calculator",
            "run_python",
            "read_file",
            "list_dir",
            "find_files",
            "grep_files",
        ),
    ),
}


def tools_for_role(role: str, registry: Sequence[BaseTool] | None = None) -> list[BaseTool]:
    """Ferramentas da allowlist do papel, resolvidas no registro informado.

    Nomes fora do registro são ignorados; papel desconhecido devolve lista
    vazia. O plano nunca escolhe ferramentas diretamente — apenas o papel.
    """
    spec = AGENT_SPECS.get(role)
    if spec is None:
        return []
    by_name = {tool.name: tool for tool in (TOOLS if registry is None else registry)}
    return [by_name[name] for name in spec.tool_names if name in by_name]


# ---------------------------------------------------------------------------
# Estado e modelos de dados (design D3/D4)
# ---------------------------------------------------------------------------


class Subtask(TypedDict):
    id: str
    role: str
    objective: str
    depends_on: list[str]


class WorkerResult(TypedDict):
    status: str  # "complete" | "error"
    summary: str
    error: str


def _merge_results(
    existing: dict[str, WorkerResult] | None,
    new: dict[str, WorkerResult] | None,
) -> dict[str, WorkerResult]:
    """Reducer de merge dos resultados por id de subtarefa."""
    merged = dict(existing or {})
    merged.update(new or {})
    return merged


class OrchestratorState(TypedDict):
    task: str
    subtasks: list[Subtask]
    results: Annotated[dict[str, WorkerResult], _merge_results]
    report: str


class WorkerInput(TypedDict):
    task: str
    subtask: Subtask
    deps: dict[str, WorkerResult]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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


def _truncate(text: str, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[: max(0, limit)]
    return text[: limit - 3].rstrip() + "..."


def _writer():  # noqa: ANN202
    """Stream writer do LangGraph (no-op fora de um contexto de streaming)."""
    try:
        return get_stream_writer()
    except Exception:  # pragma: no cover - defensivo (execução fora do grafo)
        return lambda _event: None


def _subtask_event(subtask: Subtask, status: str, preview: str = "") -> dict[str, Any]:
    """Evento de progresso de subtarefa (stream custom → SSE ``subtask``)."""
    return {
        "type": EVENT_TYPE,
        "id": subtask["id"],
        "role": subtask["role"],
        "objective": subtask["objective"],
        "depends_on": list(subtask.get("depends_on") or []),
        "status": status,
        "preview": _truncate(preview, EVENT_PREVIEW_CHARS),
    }


def _emit_subtask(subtask: Subtask, status: str, preview: str = "") -> None:
    _writer()(_subtask_event(subtask, status, preview))


# ---------------------------------------------------------------------------
# Planejador: validação estrita + fallback (design D3)
# ---------------------------------------------------------------------------

PLANNER_PROMPT = (
    "Você planeja uma tarefa para um time de agentes especializados do Darwin.\n"
    "Decomponha a tarefa do usuário em no máximo {max_subtasks} subtarefas "
    "objetivas e executáveis de forma independente quando possível. Papéis "
    "disponíveis:\n{roles}\n"
    "Responda APENAS com um objeto JSON válido, sem texto fora do JSON, no "
    "formato:\n"
    '{{"subtasks":[{{"id":"t1","role":"pesquisador","objective":"...",'
    '"depends_on":[]}}]}}\n'
    "Regras: ids curtos (minúsculas, números, hífen/underscore, ex.: t1, t2); "
    "dependências apenas com ids existentes e sem ciclos; use dependências só "
    "quando uma subtarefa realmente precisar do resultado de outra; não crie "
    "subtarefas desnecessárias; escreva os objetivos no idioma da tarefa."
)

FALLBACK_ROLE = "generalista"


def _planner_prompt(max_subtasks: int) -> str:
    roles = "\n".join(
        f"- {spec.name}: {spec.description}" for spec in AGENT_SPECS.values()
    )
    return PLANNER_PROMPT.format(max_subtasks=max_subtasks, roles=roles)


def fallback_plan(task: str) -> list[Subtask]:
    """Plano de degradação: uma única subtarefa generalista com a tarefa."""
    objective = (task or "").strip()[:OBJECTIVE_MAX_CHARS]
    if not objective:
        objective = "Responder à tarefa do usuário."
    return [
        {
            "id": "t1",
            "role": FALLBACK_ROLE,
            "objective": objective,
            "depends_on": [],
        }
    ]


def extract_plan_json(text: str) -> Any:
    """Extrai o JSON do plano de uma resposta de modelo (tolerante a cercas)."""
    raw = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, flags=re.DOTALL)
    if fence:
        raw = fence.group(1).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(raw[start : end + 1])
    except (ValueError, TypeError):
        return None


def _has_cycle(subtasks: list[Subtask]) -> bool:
    """Detecta ciclo no grafo de dependências (Kahn)."""
    ids = [s["id"] for s in subtasks]
    indegree = {sid: 0 for sid in ids}
    dependents: dict[str, list[str]] = {sid: [] for sid in ids}
    for subtask in subtasks:
        for dep in subtask["depends_on"]:
            indegree[subtask["id"]] += 1
            dependents[dep].append(subtask["id"])
    queue = [sid for sid in ids if indegree[sid] == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for nxt in dependents[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    return visited != len(ids)


def validate_plan(raw: Any, max_subtasks: int) -> list[Subtask] | None:
    """Valida o plano cru do LLM; devolve subtarefas normalizadas ou ``None``."""
    if not isinstance(raw, dict):
        return None
    items = raw.get("subtasks")
    limit = max(1, max_subtasks)
    if not isinstance(items, list) or not items or len(items) > limit:
        return None

    subtasks: list[Subtask] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            return None
        raw_id = item.get("id")
        role = item.get("role")
        objective = item.get("objective")
        depends_on = item.get("depends_on", [])
        if not isinstance(raw_id, str) or not _ID_RE.fullmatch(raw_id):
            return None
        if raw_id in seen:
            return None
        seen.add(raw_id)
        if not isinstance(role, str) or role not in AGENT_SPECS:
            return None
        if not isinstance(objective, str) or not objective.strip():
            return None
        if not isinstance(depends_on, list) or not all(isinstance(d, str) for d in depends_on):
            return None
        deps: list[str] = []
        for dep in depends_on:
            if dep == raw_id or dep not in deps:
                deps.append(dep)
        subtasks.append(
            {
                "id": raw_id,
                "role": role,
                "objective": objective.strip()[:OBJECTIVE_MAX_CHARS],
                "depends_on": deps,
            }
        )

    ids = {s["id"] for s in subtasks}
    for subtask in subtasks:
        for dep in subtask["depends_on"]:
            if dep not in ids:
                return None
    if _has_cycle(subtasks):
        return None
    return subtasks


def _make_planner(model: BaseChatModel, settings: Settings):  # noqa: ANN202
    max_subtasks = max(1, settings.orchestrator_max_subtasks)

    def planner(state: OrchestratorState) -> dict:
        task = str(state.get("task") or "").strip()
        raw: Any = None
        try:
            response = model.invoke(
                [
                    SystemMessage(content=_planner_prompt(max_subtasks)),
                    HumanMessage(content=task),
                ]
            )
            raw = extract_plan_json(_message_text(response))
        except Exception:
            raw = None
        subtasks = validate_plan(raw, max_subtasks)
        if subtasks is None:
            subtasks = fallback_plan(task)
        for subtask in subtasks:
            _emit_subtask(subtask, "planned")
        return {"subtasks": subtasks}

    return planner


# ---------------------------------------------------------------------------
# Worker: ReAct com allowlist e orçamento (design D5)
# ---------------------------------------------------------------------------


def _deps_block(deps: dict[str, WorkerResult]) -> str:
    if not deps:
        return "Sem dependências."
    lines = ["Resultados das subtarefas anteriores (use como contexto):"]
    for dep_id, result in deps.items():
        status = result.get("status", "error")
        if status == "complete":
            body = result.get("summary", "")
        else:
            body = f"ERRO: {result.get('error', 'falha sem detalhes')}"
        lines.append(f"[{dep_id}] ({status}): {_truncate(body, WORKER_RESULT_MAX_CHARS)}")
    return "\n\n".join(lines)


def _worker_input(payload: WorkerInput, budget: int) -> str:
    subtask = payload["subtask"]
    task = payload.get("task", "")
    return (
        f"Tarefa original do usuário:\n{task}\n\n"
        f"Sua subtarefa [{subtask['id']}] (papel: {subtask['role']}):\n"
        f"{subtask['objective']}\n\n"
        f"{_deps_block(payload.get('deps') or {})}\n\n"
        f"Você tem no máximo {budget} chamada(s) de ferramenta. Quando tiver "
        "evidência suficiente, responda com o resumo final sem pedir ferramentas."
    )


def _force_summary(model: BaseChatModel, messages: list[BaseMessage]) -> str:
    """Pede um resumo final sem ferramentas (usado ao esgotar orçamento)."""
    try:
        response = model.invoke(
            [
                *messages,
                HumanMessage(
                    content=(
                        "Orçamento de ferramentas encerrado. Responda agora com "
                        "um resumo textual do que já foi coletado, sem chamar "
                        "ferramentas."
                    )
                ),
            ]
        )
        return _message_text(response).strip()
    except Exception:
        return ""


def _execute_worker(payload: WorkerInput, model: BaseChatModel, budget: int) -> WorkerResult:
    """Executa o ciclo ReAct do worker; exceções propagam para o nó tratar."""
    subtask = payload["subtask"]
    role = subtask["role"]
    spec = AGENT_SPECS[role]
    scoped = tools_for_role(role)
    tool_map = {tool.name: tool for tool in scoped}
    allowed_names = ", ".join(tool_map) or "nenhuma"

    messages: list[BaseMessage] = [
        SystemMessage(content=spec.system_prompt),
        HumanMessage(content=_worker_input(payload, budget)),
    ]
    model_with_tools = model.bind_tools(scoped) if scoped else model
    used = 0
    summary: str | None = None

    # Rodadas limitadas: cada rodada executa chamadas permitidas até o
    # orçamento; chamadas proibidas/em excesso recebem erro como observação;
    # se o modelo insistir, o teto de rodadas força o resumo final.
    for _round in range(budget + 2):
        response = model_with_tools.invoke(messages)
        messages.append(response)
        calls = list(getattr(response, "tool_calls", None) or [])
        if not calls:
            summary = _message_text(response).strip()
            break

        exhausted = False
        for call in calls:
            name = str(call.get("name") or "")
            call_id = str(call.get("id") or "")
            args = call.get("args") or {}
            if name not in tool_map:
                messages.append(
                    ToolMessage(
                        content=(
                            f"Erro: ferramenta '{name}' não permitida para o papel "
                            f"'{role}' (ferramentas permitidas: {allowed_names}). "
                            "Use apenas as ferramentas permitidas ou responda com "
                            "o que já tem."
                        ),
                        tool_call_id=call_id,
                    )
                )
                continue
            if used >= budget:
                exhausted = True
                messages.append(
                    ToolMessage(
                        content=(
                            "Erro: orçamento de chamadas de ferramenta esgotado. "
                            "Não execute mais ferramentas; responda com um resumo "
                            "do que já coletou."
                        ),
                        tool_call_id=call_id,
                    )
                )
                continue
            used += 1
            try:
                output = tool_map[name].invoke(args)
                text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, default=str)
            except Exception as exc:  # erro da ferramenta vira observação
                text = f"Erro ao executar '{name}': {type(exc).__name__}: {exc}"
            messages.append(
                ToolMessage(
                    content=_truncate(text, WORKER_RESULT_MAX_CHARS),
                    tool_call_id=call_id,
                )
            )
        if exhausted:
            summary = _force_summary(model, messages)
            break

    if summary is None:
        summary = _force_summary(model, messages)
    summary = _truncate(summary.strip() if summary else "", WORKER_RESULT_MAX_CHARS)
    if not summary:
        summary = "Subtarefa concluída sem resumo textual."
    return {"status": "complete", "summary": summary, "error": ""}


def _make_worker(model: BaseChatModel, settings: Settings):  # noqa: ANN202
    budget = max(1, settings.orchestrator_max_tool_calls)

    def worker(payload: WorkerInput) -> dict:
        subtask = payload["subtask"]
        _emit_subtask(subtask, "start")
        try:
            result = _execute_worker(payload, model, budget)
        except Exception as exc:  # falha isolada: não derruba o turno
            result = WorkerResult(
                status="error",
                summary="",
                error=f"{type(exc).__name__}: {exc}",
            )
        preview = result["summary"] if result["status"] == "complete" else result["error"]
        _emit_subtask(subtask, result["status"], preview)
        return {"results": {subtask["id"]: result}}

    return worker


# ---------------------------------------------------------------------------
# Supervisor: prontidão, limite de paralelismo e fan-out (design D4)
# ---------------------------------------------------------------------------


def select_ready(
    subtasks: list[Subtask],
    results: dict[str, WorkerResult],
    max_parallel: int,
) -> list[Subtask]:
    """Subtarefas ainda sem resultado cujas dependências já terminaram."""
    pending = [subtask for subtask in subtasks if subtask["id"] not in results]
    ready = [
        subtask
        for subtask in pending
        if all(dep in results for dep in subtask["depends_on"])
    ]
    return ready[: max(1, max_parallel)]


def _make_dispatch(settings: Settings):
    max_parallel = max(1, settings.orchestrator_max_parallel)

    def dispatch(state: OrchestratorState):
        subtasks = list(state.get("subtasks") or [])
        results = state.get("results") or {}
        ready = select_ready(subtasks, results, max_parallel)
        if not ready:
            return "synthesize"
        return [
            Send(
                "worker",
                {
                    "task": state.get("task", ""),
                    "subtask": subtask,
                    "deps": {dep: results[dep] for dep in subtask["depends_on"] if dep in results},
                },
            )
            for subtask in ready
        ]

    return dispatch


# ---------------------------------------------------------------------------
# Síntese final (design D6)
# ---------------------------------------------------------------------------

SYNTHESIZER_PROMPT = (
    "Você sintetiza a resposta final de uma tarefa executada por múltiplos "
    "agentes especializados, em Markdown e no idioma da tarefa.\n"
    "Use APENAS os resultados das subtarefas fornecidos. Regras: cite as "
    "subtarefas usadas pelo id entre colchetes (ex.: [t1]); responda de forma "
    "direta e útil ao usuário; não invente fatos, números, URLs nem fontes; "
    "se houver subtarefa com erro ou não executada, inclua uma seção "
    "'## Limitações' listando cada uma e o motivo."
)


def _synthesis_input(
    task: str,
    subtasks: list[Subtask],
    results: dict[str, WorkerResult],
) -> str:
    blocks: list[str] = []
    for subtask in subtasks:
        result = results.get(subtask["id"])
        if result is None:
            body = "NÃO EXECUTADA (sem resultado registrado)."
            status = "missing"
        elif result.get("status") == "complete":
            status = "complete"
            body = result.get("summary", "")
        else:
            status = "error"
            body = f"ERRO: {result.get('error', 'falha sem detalhes')}"
        blocks.append(
            f"[{subtask['id']}] papel: {subtask['role']} | status: {status}\n"
            f"Objetivo: {subtask['objective']}\n"
            f"Resultado: {body}"
        )
    return f"Tarefa original:\n{task}\n\nSubtarefas e resultados:\n\n" + "\n\n".join(blocks)


def build_deterministic_report(
    subtasks: list[Subtask],
    results: dict[str, WorkerResult],
) -> str:
    """Relatório de fallback quando o modelo de síntese falha ou volta vazio."""
    lines: list[str] = ["## Resultado da orquestração", ""]
    limitations: list[str] = []
    if not subtasks:
        lines.append("Nenhuma subtarefa foi executada.")
        return "\n".join(lines).strip()
    for subtask in subtasks:
        result = results.get(subtask["id"])
        if result is None:
            status_label = "não executada"
            detail = "A subtarefa não produziu resultado."
            limitations.append(f"- [{subtask['id']}] não executada: {detail}")
        elif result.get("status") == "complete":
            status_label = "concluída"
            detail = result.get("summary", "")
        else:
            status_label = "erro"
            detail = result.get("error", "falha sem detalhes")
            limitations.append(f"- [{subtask['id']}] erro: {detail}")
        lines.append(f"### [{subtask['id']}] {subtask['objective']} ({subtask['role']}) — {status_label}")
        lines.append("")
        lines.append(detail)
        lines.append("")
    if limitations:
        lines.append("## Limitações")
        lines.append("")
        lines.extend(limitations)
        lines.append("")
    return "\n".join(lines).strip()


def _make_synthesizer(model: BaseChatModel):  # noqa: ANN202
    def synthesize(state: OrchestratorState) -> dict:
        task = str(state.get("task") or "").strip()
        subtasks = list(state.get("subtasks") or [])
        results = state.get("results") or {}
        report = ""
        try:
            response = model.invoke(
                [
                    SystemMessage(content=SYNTHESIZER_PROMPT),
                    HumanMessage(content=_synthesis_input(task, subtasks, results)),
                ]
            )
            report = _message_text(response).strip()
        except Exception:
            report = ""
        if not report:
            report = build_deterministic_report(subtasks, results)
        return {"report": report}

    return synthesize


# ---------------------------------------------------------------------------
# Montagem do subgrafo e nó externo (design D4/D7)
# ---------------------------------------------------------------------------


def build_orchestrator_graph(
    *,
    model: BaseChatModel | None = None,
    settings: Settings | None = None,
    planner_model: BaseChatModel | None = None,
    worker_model: BaseChatModel | None = None,
    synthesizer_model: BaseChatModel | None = None,
):
    """Monta e compila o subgrafo orquestrador (sem checkpointer próprio)."""
    settings = settings or get_settings()
    base = model or planner_model or worker_model or synthesizer_model
    if base is None:
        base = build_llm(settings)
    planner_model = planner_model or base
    worker_model = worker_model or base
    synthesizer_model = synthesizer_model or base

    builder = StateGraph(OrchestratorState)
    builder.add_node("planner", _make_planner(planner_model, settings))
    builder.add_node("supervisor", lambda state: {})
    builder.add_node("worker", _make_worker(worker_model, settings))
    builder.add_node("synthesize", _make_synthesizer(synthesizer_model))

    builder.add_edge(START, "planner")
    builder.add_edge("planner", "supervisor")
    builder.add_conditional_edges(
        "supervisor",
        _make_dispatch(settings),
        {"worker": "worker", "synthesize": "synthesize"},
    )
    builder.add_edge("worker", "supervisor")
    builder.add_edge("synthesize", END)
    return builder.compile()


def orchestrator_recursion_limit(settings: Settings) -> int:
    """Limite de superpassos do subgrafo (planejamento, rodadas e síntese)."""
    return 4 * max(1, settings.orchestrator_max_subtasks) + 8


def initial_state(task: str) -> OrchestratorState:
    return {"task": task, "subtasks": [], "results": {}, "report": ""}


def run_orchestration(
    task: str,
    *,
    settings: Settings | None = None,
    model: BaseChatModel | None = None,
    planner_model: BaseChatModel | None = None,
    worker_model: BaseChatModel | None = None,
    synthesizer_model: BaseChatModel | None = None,
) -> str:
    """Executa o subgrafo do início ao fim e devolve o relatório final."""
    settings = settings or get_settings()
    graph = build_orchestrator_graph(
        model=model,
        settings=settings,
        planner_model=planner_model,
        worker_model=worker_model,
        synthesizer_model=synthesizer_model,
    )
    state = graph.invoke(
        initial_state((task or "").strip()),
        config={"recursion_limit": orchestrator_recursion_limit(settings)},
    )
    return str(state.get("report") or "").strip()


def build_orchestrator_node(settings: Settings | None = None, model: BaseChatModel | None = None):
    """Nó do grafo principal que executa a orquestração e responde o turno.

    O subgrafo roda via ``stream_mode=["custom", "updates"]``: eventos custom
    de subtarefa são reemitidos no stream do grafo principal (writer do nó
    externo) e o relatório final da síntese vira a única ``AIMessage``
    adicionada ao histórico da conversa.
    """
    from langchain_core.messages import AIMessage

    def orchestrator_node(state: dict) -> dict:
        task = ""
        for message in reversed(list(state.get("messages") or [])):
            if getattr(message, "type", "") == "human":
                task = _message_text(message).strip()
                break
        if not task:
            return {
                "messages": [
                    AIMessage(
                        content="Erro: tarefa de orquestração vazia. Descreva o que devo fazer."
                    )
                ]
            }

        settings_node = settings or get_settings()
        writer = _writer()
        report = ""
        try:
            graph = build_orchestrator_graph(model=model, settings=settings_node)
            for mode, chunk in graph.stream(
                initial_state(task),
                config={"recursion_limit": orchestrator_recursion_limit(settings_node)},
                stream_mode=["custom", "updates"],
            ):
                if mode == "custom":
                    if isinstance(chunk, dict) and chunk.get("type") == EVENT_TYPE:
                        writer(chunk)
                elif mode == "updates" and isinstance(chunk, dict):
                    delta = chunk.get("synthesize")
                    if isinstance(delta, dict) and delta.get("report"):
                        report = str(delta["report"]).strip()
        except Exception as exc:
            if not report:
                report = (
                    "Erro: a orquestração falhou antes de produzir um relatório "
                    f"({type(exc).__name__}: {exc})."
                )
        if not report:
            report = "Erro: a orquestração terminou sem produzir relatório."
        return {"messages": [AIMessage(content=report)]}

    return orchestrator_node


__all__ = [
    "AgentSpec",
    "AGENT_SPECS",
    "MUTATING_TOOLS",
    "Subtask",
    "WorkerResult",
    "OrchestratorState",
    "WorkerInput",
    "PLANNER_PROMPT",
    "SYNTHESIZER_PROMPT",
    "EVENT_TYPE",
    "EVENT_PREVIEW_CHARS",
    "OBJECTIVE_MAX_CHARS",
    "WORKER_RESULT_MAX_CHARS",
    "tools_for_role",
    "fallback_plan",
    "extract_plan_json",
    "validate_plan",
    "select_ready",
    "build_deterministic_report",
    "build_orchestrator_graph",
    "build_orchestrator_node",
    "orchestrator_recursion_limit",
    "initial_state",
    "run_orchestration",
]
