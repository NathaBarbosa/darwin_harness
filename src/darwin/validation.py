"""Subgrafo de validação inteligente de implementações em git worktrees.

Topologia (design D1 da mudança ``validacao-inteligente-worktrees``)::

    START → intake → create_worktree → requirements → plan_checks
              │            │                │              │
              │ falha      │ falha          │ falha        ├─(sem checks)─→ supervisor
              └────────────┴────────────────┴──────────→ cleanup → report → END
                                                             ▲
    (checks) approval_gate ─aprova→ run_checks → supervisor ─┤
                 │recusa (checks rejected)───────────────────┤
                 ▼                                           │
              supervisor ─Send(rodadas)→ inspetor / adversario → judge → cleanup
                 └──(todas evidências)──────────────────────┘

- ``intake``: agente extrai alvo/base/fonte; resolução determinística de refs
  git (``worktrees.py``) ANTES de criar worktree; falha → ``cleanup → report``.
- ``create_worktree``: worktree descartável em HEAD destacado no commit exato,
  sob ``VALIDATION_WORKTREE_ROOT``; diff unificado truncado no contexto.
- ``requirements``: parser determinístico de ``### Requirement:`` /
  ``#### Scenario:`` (OpenSpec) ou agente ``requisitos`` para texto livre,
  com limite ``VALIDATION_MAX_REQUIREMENTS`` e degradação registrada.
- ``plan_checks``/``approval_gate``/``run_checks``: testador propõe comandos;
  um ``interrupt("validation_approval")`` aprova ou recusa todos; execução
  sequencial no worktree via ``terminal.execute_command`` (timeout com kill da
  árvore, ambiente sem segredos, saída truncada, auditoria ``surface="validation"``).
- ``supervisor`` + ``inspetor``/``adversario``: fan-out em rodadas com ``Send``
  limitado a ``VALIDATION_MAX_PARALLEL``; papéis ReAct restritos a tools de
  leitura com escopo no worktree; citações validadas ``caminho:linha``;
  falhas isoladas por requisito.
- ``judge``: determinístico (sem LLM) — ``conforme`` exige inspetor
  ``supported`` com citação válida, adversário ``no_gap`` e checks vinculados
  aprovados; contradição, ``gap`` citado ou check falho/timeout → ``nao_conforme``;
  demais casos → ``inconclusivo``.
- ``cleanup``: remove o worktree em todos os caminhos terminais; retenção vira
  limitação. ``report``: relatório Markdown determinístico, único ``AIMessage``
  do turno e persistido no workspace da thread.

Eventos de progresso usam o stream custom do LangGraph com
``type="validation"`` (SSE ``validation`` / trace), com ``detail`` truncado em
``EVENT_PREVIEW_CHARS``; os não mutantes de ``interrupt`` são só o payload do
gate de aprovação.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Send, interrupt

from .config import Settings, get_settings
from .files import make_scoped_read_tools
from .llm import build_llm
from .terminal import audit_command, execute_command
from .workspaces import resolve_thread_id, resolve_thread_workspace, sanitize_thread_id
from .worktrees import (
    WorktreeError,
    create_worktree,
    diff_context,
    remove_worktree,
    resolve_base,
    resolve_ref,
    resolve_repo_root,
)

EVENT_TYPE = "validation"
EVENT_PREVIEW_CHARS = 500
TOOL_RESULT_MAX_CHARS = 8_000
MAX_OUTPUT_CHARS = 20_000
CHECK_OUTPUT_MAX_CHARS = 20_000
REQUIREMENT_TEXT_MAX_CHARS = 4_000
REQUIREMENT_ACCEPTANCE_MAX_CHARS = 6_000
COMMAND_MAX_CHARS = 500
RATIONALE_MAX_CHARS = 300
SUMMARY_MAX_CHARS = 1_000
DETAIL_MAX_CHARS = 300
PROMPT_DIFF_MAX_CHARS = 12_000
REPORT_EXCERPT_MAX_CHARS = 2_000
SLUG_MAX_CHARS = 40

MUTATING_TOOLS = frozenset({"run_terminal", "write_file", "edit_file"})
READ_ONLY_TOOLS = ("read_file", "list_dir", "find_files", "grep_files")

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_REQUIREMENT_HEADING_RE = re.compile(r"^###\s+Requirement:\s*(.+?)\s*$")
_SCENARIO_HEADING_RE = re.compile(r"^####\s+Scenario:\s*(.+?)\s*$")
_REQUIREMENT_BLOCK_END_RE = re.compile(r"^#{1,3}(?:\s+|$)")


# ---------------------------------------------------------------------------
# Papéis de validação (design D3)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ValidationRole:
    """Contrato de um papel de validação: prompt próprio + allowlist read-only."""

    name: str
    description: str
    system_prompt: str
    tool_names: tuple[str, ...]


_REQUISITOS_PROMPT = (
    "Você é o agente de requisitos da validação do Darwin. Recebe um texto "
    "livre com requisitos (pedido do usuário ou descrição de funcionalidade) "
    "e deve normalizá-lo em itens atômicos, verificáveis e fiéis ao texto.\n"
    "Regras: não invente requisitos fora do texto; cada item tem enunciado "
    "objetivo (statement), critério de aceitação (acceptance) e origem "
    "(source: arquivo/trecho ou 'mensagem'); se o texto descrever um único "
    "comportamento, devolva um item; escreva no idioma do texto.\n"
    "Responda APENAS com um objeto JSON válido, sem texto fora do JSON, no "
    'formato: {"requirements":[{"statement":"...","acceptance":"...",'
    '"source":"..."}]}'
)

_TESTADOR_PROMPT = (
    "Você é o agente testador da validação do Darwin. Recebe os requisitos "
    "extraídos, a lista de arquivos alterados e o diff de uma implementação. "
    "Use as ferramentas de leitura do worktree (read_file, list_dir, "
    "find_files, grep_files) para descobrir o runner e os manifestos reais do "
    "repositório (ex.: pyproject.toml, package.json, Makefile) antes de propor "
    "comandos.\n"
    "Proponha no máximo {max_checks} comandos de verificação executáveis a "
    "partir da raiz do worktree, cada um em UMA linha (sem quebras de linha), "
    "com até 500 caracteres e sem começar com '-'. Associe cada comando aos "
    "ids de requisitos que ele verifica (lista vazia permitida para checagem "
    "geral). Comandos rodarão após aprovação humana única, então prefira "
    "comandos não destrutivos.\n"
    "Responda APENAS com JSON válido:\n"
    '{"checks":[{"id":"C1","command":"...","requirements":["R1"],'
    '"rationale":"..."}]}'
)

_INSPETOR_PROMPT = (
    "Você é o agente inspetor da validação do Darwin. Avalie UM requisito "
    "contra o diff e o código do worktree usando apenas as ferramentas de "
    "leitura com escopo (read_file, list_dir, find_files, grep_files).\n"
    "Procure evidência concreta no código implementado e cite sempre o arquivo "
    "e a linha exatos (line inteiro > 0). Classifique: 'supported' (há "
    "implementação que atende ao requisito), 'contradicted' (a implementação "
    "contradiz o requisito) ou 'insufficient' (não há evidência suficiente). "
    "'supported' e 'contradicted' EXIGEM ao menos uma citação válida no "
    "worktree; sem citação válida o resultado é 'insufficient'. Não invente "
    "caminhos nem linhas; não modifique arquivos.\n"
    "Responda APENAS com JSON válido:\n"
    '{"requirement_id":"R1","assessment":"supported|contradicted|insufficient",'
    '"evidence":[{"path":"caminho/relativo","line":1,"detail":"..."}],'
    '"summary":"..."}'
)

_ADVERSARIO_PROMPT = (
    "Você é o agente adversário da validação do Darwin. Recebe UM requisito, "
    "a evidência do inspetor e o contexto da implementação. Tente REFUTAR a "
    "conformidade de forma independente: procure caminhos não cobertos, casos "
    "de borda ignorados, contradições com o critério de aceitação ou "
    "afirmações do inspetor sem suporte no código. Use apenas as ferramentas "
    "de leitura com escopo do worktree.\n"
    "Classifique: 'gap' (há lacuna real) exige ao menos uma citação válida "
    "(path/line no worktree); 'no_gap' (não encontrou lacuna após "
    "verificar); 'uncertain' (não conseguiu confirmar nem refutar). Não "
    "invente caminhos nem linhas; não modifique arquivos.\n"
    "Responda APENAS com JSON válido:\n"
    '{"requirement_id":"R1","finding":"no_gap|gap|uncertain",'
    '"evidence":[{"path":"caminho/relativo","line":1,"detail":"..."}],'
    '"summary":"..."}'
)

VALIDATION_ROLES: dict[str, ValidationRole] = {
    "requisitos": ValidationRole(
        name="requisitos",
        description="normaliza requisitos de texto livre em itens atômicos",
        system_prompt=_REQUISITOS_PROMPT,
        tool_names=(),
    ),
    "testador": ValidationRole(
        name="testador",
        description="propõe comandos de verificação a partir dos manifestos do worktree",
        system_prompt=_TESTADOR_PROMPT,
        tool_names=READ_ONLY_TOOLS,
    ),
    "inspetor": ValidationRole(
        name="inspetor",
        description="avalia cada requisito contra o código do worktree com citações",
        system_prompt=_INSPETOR_PROMPT,
        tool_names=READ_ONLY_TOOLS,
    ),
    "adversario": ValidationRole(
        name="adversario",
        description="revisa cada requisito tentando refutar a conformidade",
        system_prompt=_ADVERSARIO_PROMPT,
        tool_names=READ_ONLY_TOOLS,
    ),
}

INTAKE_PROMPT = (
    "Você é o agente de entrada da validação do Darwin. Analise o pedido do "
    "usuário e extraia um objeto JSON com:\n"
    "- implementation_ref: branch, tag ou commit git a validar (copie exatamente "
    "o que o usuário citou; NÃO invente refs);\n"
    "- base_ref: branch/commit base opcional (string vazia se não citada);\n"
    "- requirements_source: objeto com kind ('openspec_change', 'openspec_spec', "
    "'files' ou 'message'), name (nome da change/spec quando aplicável) e "
    "paths (lista de caminhos relativos quando kind='files'). Use "
    "'openspec_change' com o nome quando o pedido citar uma change OpenSpec; "
    "'openspec_spec' com o nome quando citar openspec/specs/<name>; 'files' "
    "quando citar arquivos de requisitos no repositório; 'message' quando os "
    "requisitos estiverem descritos na própria mensagem.\n"
    "Se o pedido não identificar uma implementação git, use implementation_ref "
    "vazio. Responda APENAS com JSON válido:\n"
    '{"implementation_ref":"...","base_ref":"","requirements_source":'
    '{"kind":"openspec_change|openspec_spec|files|message","name":"...",'
    '"paths":[]}}'
)


# ---------------------------------------------------------------------------
# Estado e modelos de dados (design D1/D4/D6/D7)
# ---------------------------------------------------------------------------


class Requirement(TypedDict):
    id: str
    statement: str
    source: str
    acceptance: str


class Check(TypedDict):
    id: str
    command: str
    requirements: list[str]
    rationale: str


class CheckResult(TypedDict):
    id: str
    command: str
    requirements: list[str]
    status: str  # passed | failed | timeout | rejected
    exit_code: int | None
    output_excerpt: str


class Citation(TypedDict):
    path: str
    line: int | None
    detail: str


class InspectorResult(TypedDict):
    status: str  # complete | error
    assessment: str  # supported | contradicted | insufficient
    evidence: list[Citation]
    summary: str
    error: str


class AdversaryResult(TypedDict):
    status: str  # complete | error
    finding: str  # no_gap | gap | uncertain
    evidence: list[Citation]
    summary: str
    error: str


class Verdict(TypedDict):
    requirement_id: str
    verdict: str  # conforme | nao_conforme | inconclusivo
    reasons: list[str]
    citations: list[Citation]
    checks: list[str]
    adversarial_summary: str


def _extend(existing: list | None, new: list | None) -> list:
    """Reducer de acréscimo para listas (limitações, mensagens internas)."""
    return [*(existing or []), *(new or [])]


def _merge_results(existing: dict | None, new: dict | None) -> dict:
    """Reducer de merge de resultados por id de requisito/check."""
    merged = dict(existing or {})
    merged.update(new or {})
    return merged


class ValidationState(TypedDict):
    """Estado do subgrafo de validação (apenas ``messages`` é compartilhado)."""

    messages: Annotated[list[AnyMessage], add_messages]
    run_id: str
    request: dict[str, Any]
    target: dict[str, Any]
    worktree_path: str
    diff_summary: str
    requirements: list[Requirement]
    requirements_meta: dict[str, Any]
    checks: list[Check]
    checks_approved: bool | None
    check_results: list[CheckResult]
    inspector: Annotated[dict[str, InspectorResult], _merge_results]
    adversary: Annotated[dict[str, AdversaryResult], _merge_results]
    verdicts: dict[str, Verdict]
    outcome: str
    limitations: Annotated[list[str], _extend]
    incomplete: bool
    failure: str
    report: str


# ---------------------------------------------------------------------------
# Helpers gerais e eventos (design D10)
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


def _truncate_output(text: str, limit: int = CHECK_OUTPUT_MAX_CHARS) -> str:
    """Trunca saída preservando marcador explícito de truncamento."""
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [saida truncada: {len(text)} caracteres no total]"


def _writer():
    """Stream writer do LangGraph (no-op fora de um contexto de streaming)."""
    try:
        return get_stream_writer()
    except Exception:  # pragma: no cover - defensivo (execução fora do grafo)
        return lambda _event: None


def _emit_validation(
    stage: str,
    status: str,
    *,
    role: str | None = None,
    requirement_id: str | None = None,
    check_id: str | None = None,
    verdict: str | None = None,
    outcome: str | None = None,
    detail: str | None = None,
    counts: dict[str, int] | None = None,
) -> None:
    """Emite evento custom ``type="validation"`` (SSE ``validation``)."""
    event: dict[str, Any] = {"type": EVENT_TYPE, "stage": stage, "status": status}
    for key, value in (
        ("role", role),
        ("requirement_id", requirement_id),
        ("check_id", check_id),
        ("verdict", verdict),
        ("outcome", outcome),
        ("counts", counts),
    ):
        if value is not None:
            event[key] = value
    if detail:
        event["detail"] = _truncate(str(detail), EVENT_PREVIEW_CHARS)
    _writer()(event)


def _last_human_text(messages: list | None) -> str:
    """Texto da última mensagem human do turno (fonte de requisitos/pedido)."""
    for message in reversed(list(messages or [])):
        if getattr(message, "type", "") == "human":
            return _message_text(message).strip()
    return ""


def extract_json(text: str) -> Any:
    """Extrai o primeiro objeto JSON da resposta do modelo (tolerante a cercas)."""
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


# ---------------------------------------------------------------------------
# Loop ReAct dos papéis (design D3)
# ---------------------------------------------------------------------------


def _force_summary(model: BaseChatModel, messages: list[BaseMessage]) -> str:
    """Pede um resumo final sem ferramentas (usado ao esgotar o orçamento)."""
    try:
        response = model.invoke(
            [
                *messages,
                HumanMessage(
                    content=(
                        "Orçamento de ferramentas encerrado. Responda agora com "
                        "o JSON/resumo final do que já foi coletado, sem chamar "
                        "ferramentas."
                    )
                ),
            ]
        )
        return _message_text(response).strip()
    except Exception:
        return ""


def run_role_react(
    role_name: str,
    model: BaseChatModel,
    *,
    scoped_tools: dict[str, BaseTool] | None = None,
    user_input: str = "",
    budget: int = 6,
) -> str:
    """Executa o ciclo ReAct de um papel de validação e devolve o texto final.

    Apenas tools da allowlist do papel (e presentes em ``scoped_tools``) podem
    executar; chamadas fora da allowlist devolvem ``ToolMessage`` de erro ao
    modelo. O orçamento limita execuções reais de ferramenta; ao esgotar, o
    resumo final é forçado sem tools. Exceções do modelo propagam para o
    chamador (que isola o papel).
    """
    role = VALIDATION_ROLES.get(role_name)
    if role is None:
        raise ValueError(f"papel de validação desconhecido: {role_name}")
    available = scoped_tools or {}
    tool_map = {name: available[name] for name in role.tool_names if name in available}
    tools = list(tool_map.values())
    allowed_names = ", ".join(role.tool_names) or "nenhuma"
    budget = max(1, int(budget))

    messages: list[BaseMessage] = [
        SystemMessage(content=role.system_prompt),
        HumanMessage(content=user_input),
    ]
    model_with_tools = model.bind_tools(tools) if tools else model
    used = 0
    summary: str | None = None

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
                            f"'{role_name}' (ferramentas permitidas: {allowed_names}). "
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
                            "Não execute mais ferramentas; responda com o "
                            "resultado do que já coletou."
                        ),
                        tool_call_id=call_id,
                    )
                )
                continue
            used += 1
            try:
                output = tool_map[name].invoke(args)
                text = (
                    output
                    if isinstance(output, str)
                    else json.dumps(output, ensure_ascii=False, default=str)
                )
            except Exception as exc:  # erro da ferramenta vira observação
                text = f"Erro ao executar '{name}': {type(exc).__name__}: {exc}"
            messages.append(
                ToolMessage(
                    content=_truncate(text, TOOL_RESULT_MAX_CHARS),
                    tool_call_id=call_id,
                )
            )
        if exhausted:
            summary = _force_summary(model, messages)
            break

    if summary is None:
        summary = _force_summary(model, messages)
    return (summary or "").strip()


# ---------------------------------------------------------------------------
# Citações e parser OpenSpec (design D4/D6)
# ---------------------------------------------------------------------------


def _resolve_relative_inside(root: Path, raw_path: str) -> Path | None:
    """Resolve um caminho relativo seguro dentro de ``root`` (ou ``None``)."""
    rel = str(raw_path or "").strip().replace("\\", "/")
    if not rel or rel.startswith("~"):
        return None
    pure = Path(rel)
    if pure.is_absolute() or rel.startswith("/"):
        return None
    try:
        root_resolved = Path(root).resolve()
        resolved = (root_resolved / rel).resolve()
    except OSError:
        return None
    if resolved == root_resolved or not resolved.is_relative_to(root_resolved):
        return None
    return resolved


def validate_citation(raw: Any, worktree_root: Path) -> Citation | None:
    """Valida uma citação ``{path, line?, detail}`` dentro do worktree."""
    if not isinstance(raw, dict):
        return None
    raw_path = raw.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    root = Path(worktree_root).resolve()
    resolved = _resolve_relative_inside(root, raw_path)
    if resolved is None or not resolved.is_file():
        return None
    try:
        rel = resolved.relative_to(root).as_posix()
    except ValueError:
        return None
    line_value: int | None = None
    raw_line = raw.get("line")
    if raw_line is not None:
        if isinstance(raw_line, bool) or not isinstance(raw_line, int):
            return None
        try:
            lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return None
        if raw_line < 1 or raw_line > len(lines):
            return None
        line_value = raw_line
    raw_detail = raw.get("detail")
    detail = raw_detail.strip()[:DETAIL_MAX_CHARS] if isinstance(raw_detail, str) else ""
    return {"path": rel, "line": line_value, "detail": detail}


def _merge_citations(*groups: list[Citation] | None) -> list[Citation]:
    merged: list[Citation] = []
    seen: set[tuple[Any, Any, Any]] = set()
    for group in groups:
        for citation in group or []:
            key = (citation.get("path"), citation.get("line"), citation.get("detail"))
            if key in seen:
                continue
            seen.add(key)
            merged.append(citation)
    return merged


def _parse_requirement_blocks(text: str) -> list[dict[str, Any]]:
    """Localiza blocos ``### Requirement: <título>`` até o próximo heading ≤3."""
    blocks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in (text or "").splitlines():
        match = _REQUIREMENT_HEADING_RE.match(line)
        if match:
            if current is not None:
                blocks.append(current)
            current = {"title": match.group(1).strip(), "lines": []}
            continue
        if current is not None and _REQUIREMENT_BLOCK_END_RE.match(line):
            blocks.append(current)
            current = None
            continue
        if current is not None:
            current["lines"].append(line)
    if current is not None:
        blocks.append(current)
    return blocks


def extract_openspec_requirements(text: str, source_path: str) -> list[Requirement]:
    """Parser determinístico de requisitos OpenSpec (``### Requirement:``).

    Cada bloco vira um requisito ``R1..Rn`` com enunciado (descrição antes do
    primeiro cenário), fonte (arquivo + título) e critério derivado dos
    cenários ``#### Scenario:``. Texto sem blocos devolve lista vazia.
    """
    requirements: list[Requirement] = []
    for block in _parse_requirement_blocks(text):
        title = str(block["title"])
        description_lines: list[str] = []
        scenarios: list[dict[str, Any]] = []
        current_scenario: dict[str, Any] | None = None
        for raw_line in block["lines"]:
            stripped = raw_line.strip()
            scenario_match = _SCENARIO_HEADING_RE.match(stripped)
            if scenario_match:
                if current_scenario is not None:
                    scenarios.append(current_scenario)
                current_scenario = {"title": scenario_match.group(1).strip(), "lines": []}
                continue
            if current_scenario is not None:
                if stripped:
                    current_scenario["lines"].append(stripped)
            elif stripped:
                description_lines.append(stripped)
        if current_scenario is not None:
            scenarios.append(current_scenario)
        statement = " ".join(description_lines).strip() or title
        if scenarios:
            parts: list[str] = []
            for scenario in scenarios:
                body = " ".join(scenario["lines"]).strip()
                title_text = str(scenario["title"])
                parts.append(f"{title_text}: {body}" if body else title_text)
            acceptance = "Cenários: " + " | ".join(parts)
        else:
            acceptance = "Sem cenários explícitos"
        requirements.append(
            {
                "id": f"R{len(requirements) + 1}",
                "statement": statement[:REQUIREMENT_TEXT_MAX_CHARS],
                "source": f"{source_path}#Requirement: {title}",
                "acceptance": acceptance[:REQUIREMENT_ACCEPTANCE_MAX_CHARS],
            }
        )
    return requirements


def validate_requirements_output(
    raw: Any, *, source: str = "mensagem"
) -> list[Requirement] | None:
    """Valida a saída JSON do agente ``requisitos``; ``None`` se inválida."""
    if not isinstance(raw, dict):
        return None
    items = raw.get("requirements")
    if not isinstance(items, list) or not items:
        return None
    requirements: list[Requirement] = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            return None
        statement = item.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            return None
        acceptance = item.get("acceptance")
        acceptance_text = (
            acceptance.strip()
            if isinstance(acceptance, str) and acceptance.strip()
            else "Atender ao enunciado"
        )
        source_raw = item.get("source")
        source_text = (
            source_raw.strip()
            if isinstance(source_raw, str) and source_raw.strip()
            else source
        )
        requirements.append(
            {
                "id": f"R{index}",
                "statement": statement.strip()[:REQUIREMENT_TEXT_MAX_CHARS],
                "source": source_text[:300],
                "acceptance": acceptance_text[:REQUIREMENT_ACCEPTANCE_MAX_CHARS],
            }
        )
    return requirements


def fallback_single_requirement(text: str, source: str = "mensagem") -> Requirement:
    """Fallback degradado: requisito único derivado do texto original."""
    statement = (text or "").strip()[:REQUIREMENT_TEXT_MAX_CHARS]
    return {
        "id": "R1",
        "statement": statement or "Requisito não especificado.",
        "source": source or "mensagem",
        "acceptance": "Atender ao texto de requisitos fornecido",
    }


def _reindex_requirements(requirements: list[Requirement]) -> list[Requirement]:
    return [
        {**requirement, "id": f"R{index}"}
        for index, requirement in enumerate(requirements, start=1)
    ]


def _is_safe_name(name: str) -> bool:
    return bool(name) and ".." not in name and bool(_SAFE_NAME_RE.fullmatch(name))


def _source_label(source: dict[str, Any] | None) -> str:
    source = source or {}
    kind = str(source.get("kind") or "")
    if kind == "message":
        return "mensagem do usuário"
    if kind == "openspec_change":
        return f"change OpenSpec '{source.get('name', '')}'"
    if kind == "openspec_spec":
        return f"spec OpenSpec '{source.get('name', '')}'"
    if kind == "files":
        paths = [str(p) for p in (source.get("paths") or [])]
        return "arquivos: " + ", ".join(paths)
    return kind or "(desconhecida)"


def _find_openspec_files(worktree: Path, kind: str, name: str) -> list[str]:
    """Localiza arquivos de spec OpenSpec dentro do worktree (ordem estável)."""
    if not _is_safe_name(name):
        return []
    base = Path(worktree).resolve()
    found: list[Path] = []
    if kind == "openspec_change":
        active = base / "openspec" / "changes" / name / "specs"
        if active.is_dir():
            found = [p for p in active.glob("**/spec.md") if p.is_file()]
        if not found:
            archive = base / "openspec" / "changes" / "archive"
            if archive.is_dir():
                for entry in sorted(archive.iterdir(), key=lambda p: p.name):
                    if not entry.is_dir():
                        continue
                    if entry.name == name or entry.name.endswith(f"-{name}"):
                        found.extend(p for p in entry.glob("specs/**/spec.md") if p.is_file())
    elif kind == "openspec_spec":
        candidate = base / "openspec" / "specs" / name / "spec.md"
        if candidate.is_file():
            found = [candidate]
    result: list[str] = []
    for path in sorted(set(found), key=lambda p: p.as_posix()):
        try:
            result.append(path.resolve().relative_to(base).as_posix())
        except (OSError, ValueError):
            continue
    return result


def _extract_free_text_requirements(
    model: BaseChatModel,
    text: str,
    *,
    source: str,
    budget: int,
) -> list[Requirement] | None:
    """Usa o agente ``requisitos`` para texto livre; ``None`` se falhar."""
    prompt_text = (
        f"Fonte dos requisitos: {source}\n\n"
        f"Texto de requisitos:\n{_truncate(text, 12_000)}\n\n"
        "Extraia os requisitos em itens atômicos e responda APENAS com o JSON exigido."
    )
    try:
        output = run_role_react(
            "requisitos", model, scoped_tools={}, user_input=prompt_text, budget=budget
        )
    except Exception:
        return None
    return validate_requirements_output(extract_json(output), source=source)


# ---------------------------------------------------------------------------
# Intake (design D4)
# ---------------------------------------------------------------------------


def parse_intake_response(text: str) -> dict[str, Any] | None:
    """Valida o JSON do agente de entrada (alvo, base opcional, fonte)."""
    raw = extract_json(text)
    if not isinstance(raw, dict):
        return None
    implementation_ref = raw.get("implementation_ref")
    if not isinstance(implementation_ref, str) or not implementation_ref.strip():
        return None
    base_ref = raw.get("base_ref", "")
    if base_ref is None:
        base_ref = ""
    if not isinstance(base_ref, str):
        return None
    source_raw = raw.get("requirements_source")
    if not isinstance(source_raw, dict):
        return None
    kind = source_raw.get("kind")
    if kind not in {"openspec_change", "openspec_spec", "files", "message"}:
        return None
    name_raw = source_raw.get("name", "")
    name = name_raw.strip() if isinstance(name_raw, str) else ""
    paths_raw = source_raw.get("paths", [])
    paths: list[str] = []
    if kind in {"openspec_change", "openspec_spec"}:
        if not _is_safe_name(name):
            return None
    elif kind == "files":
        if not isinstance(paths_raw, list) or not paths_raw:
            return None
        if not all(isinstance(item, str) and item.strip() for item in paths_raw):
            return None
        paths = [item.strip() for item in paths_raw]
    source: dict[str, Any] = {
        "kind": kind,
        "name": name if kind in {"openspec_change", "openspec_spec"} else "",
        "paths": paths,
    }
    return {
        "implementation_ref": implementation_ref.strip(),
        "base_ref": base_ref.strip(),
        "requirements_source": source,
    }


def make_intake_node(model: BaseChatModel, settings: Settings):
    """Nó ``intake``: extrai pedido e resolve refs git antes de qualquer worktree."""

    def intake(state: ValidationState) -> dict:
        run_id = uuid.uuid4().hex[:12]
        message_text = _last_human_text(state.get("messages") or [])
        if not message_text:
            return {
                "run_id": run_id,
                "failure": (
                    "Erro: pedido de validação vazio. Informe a branch/tag/commit "
                    "a validar e a fonte dos requisitos."
                ),
            }
        try:
            response = model.invoke(
                [
                    SystemMessage(content=INTAKE_PROMPT),
                    HumanMessage(content=message_text),
                ]
            )
            parsed = parse_intake_response(_message_text(response))
        except Exception:
            parsed = None
        if parsed is None:
            _emit_validation(
                "target", "error", detail="pedido de validação não reconhecido"
            )
            return {
                "run_id": run_id,
                "failure": (
                    "Erro: não foi possível interpretar o pedido de validação. "
                    "Informe explicitamente a branch/tag/commit a validar e a "
                    "fonte dos requisitos (change/spec OpenSpec, arquivos ou o "
                    "próprio texto da mensagem)."
                ),
            }

        implementation_ref = parsed["implementation_ref"]
        base_ref = parsed["base_ref"]
        source = parsed["requirements_source"]
        try:
            repo = resolve_repo_root(settings)
            impl_sha = resolve_ref(repo, implementation_ref)
            base_label, base_sha, merge_base = resolve_base(
                repo, base_ref or None, impl_sha, settings
            )
        except WorktreeError as exc:
            _emit_validation("target", "error", detail=_truncate(str(exc), 400))
            return {
                "run_id": run_id,
                "request": parsed,
                "failure": f"Erro: não foi possível resolver a implementação/base: {exc}",
            }

        target: dict[str, Any] = {
            "impl_ref": implementation_ref,
            "impl_sha": impl_sha,
            "base_ref": base_label,
            "base_sha": base_sha,
            "merge_base": merge_base or "",
            "repo_path": str(repo),
            "source": source,
        }
        limitations: list[str] = []
        if not merge_base:
            limitations.append(
                f"Base não resolvida para o commit {impl_sha[:12]} (commit raiz sem "
                "pai); o diff usa a árvore vazia."
            )
        base_detail = base_label or "(nenhuma)"
        if base_sha:
            base_detail += f" ({base_sha[:12]})"
        _emit_validation(
            "target",
            "resolved",
            detail=(
                f"alvo {implementation_ref} → {impl_sha[:12]}; base {base_detail}; "
                f"fonte {_source_label(source)}"
            ),
        )
        return {
            "run_id": run_id,
            "request": parsed,
            "target": target,
            "limitations": limitations,
        }

    return intake


# ---------------------------------------------------------------------------
# Worktree e requisitos (design D2/D4)
# ---------------------------------------------------------------------------


def make_worktree_node(settings: Settings):
    """Nó ``create_worktree``: cria worktree destacado e captura o diff."""

    def create_worktree_node(state: ValidationState) -> dict:
        target = state.get("target") or {}
        run_id = str(state.get("run_id") or uuid.uuid4().hex[:12])
        repo_raw = str(target.get("repo_path") or "").strip()
        try:
            repo = Path(repo_raw) if repo_raw else resolve_repo_root(settings)
            impl_sha = str(target.get("impl_sha") or "")
            if not impl_sha:
                raise WorktreeError("commit da implementação ausente no estado")
            path = create_worktree(repo, impl_sha, run_id, settings)
        except (WorktreeError, OSError, ValueError) as exc:
            message = f"Erro: não foi possível criar o worktree da validação: {exc}"
            _emit_validation("worktree", "error", detail=message)
            return {"failure": message}

        limitations: list[str] = []
        try:
            diff_summary, _files = diff_context(
                repo, target.get("merge_base") or None, impl_sha, settings
            )
        except WorktreeError as exc:
            diff_summary = ""
            limitations.append(f"Não foi possível obter o diff da implementação: {exc}")
        limitations.append(
            f"Apenas o código commitado em {impl_sha[:12]} foi avaliado; alterações "
            "não commitadas na árvore principal foram ignoradas."
        )
        _emit_validation(
            "worktree",
            "ready",
            detail=f"worktree criado para o commit {impl_sha[:12]}",
        )
        return {
            "worktree_path": str(path),
            "diff_summary": diff_summary,
            "limitations": limitations,
        }

    return create_worktree_node


def make_requirements_node(model: BaseChatModel, settings: Settings):
    """Nó ``requirements``: extração determinística (OpenSpec) ou agente."""
    max_requirements = max(1, int(settings.validation_max_requirements))
    budget = max(1, int(settings.validation_max_tool_calls))

    def requirements_node(state: ValidationState) -> dict:
        worktree_raw = str(state.get("worktree_path") or "").strip()
        worktree = Path(worktree_raw) if worktree_raw else None
        target = state.get("target") or {}
        source = target.get("source") or {}
        kind = str(source.get("kind") or "")
        if worktree is None or not worktree.is_dir():
            return {
                "failure": "Erro: worktree da validação indisponível para ler os requisitos."
            }

        limitations: list[str] = []
        degraded = False
        requirements: list[Requirement] = []
        source_label = _source_label(source)

        if kind in {"openspec_change", "openspec_spec"}:
            name = str(source.get("name") or "")
            files = _find_openspec_files(worktree, kind, name)
            if not files:
                return {
                    "failure": (
                        "Erro: fonte de requisitos não encontrada no worktree: "
                        f"{_source_label(source)}"
                    )
                }
            parsed: list[Requirement] = []
            for rel_path in files:
                try:
                    text = (worktree / rel_path).read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    return {
                        "failure": (
                            "Erro: não foi possível ler a fonte de requisitos "
                            f"'{rel_path}': {exc}"
                        )
                    }
                parsed.extend(extract_openspec_requirements(text, rel_path))
            if not parsed:
                return {
                    "failure": (
                        "Erro: nenhum requisito reconhecido em "
                        f"{_source_label(source)} ({', '.join(files)})"
                    )
                }
            requirements = _reindex_requirements(parsed)
        elif kind == "files":
            requested_paths = [str(item) for item in (source.get("paths") or [])]
            read_files: list[tuple[str, str]] = []
            for raw_path in requested_paths:
                resolved = _resolve_relative_inside(worktree, raw_path)
                if resolved is None:
                    limitations.append(
                        f"Caminho de requisitos ignorado (fora do worktree): {raw_path}"
                    )
                    continue
                if not resolved.is_file():
                    continue
                rel = resolved.relative_to(worktree.resolve()).as_posix()
                try:
                    text = resolved.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    return {
                        "failure": (
                            "Erro: não foi possível ler a fonte de requisitos "
                            f"'{rel}': {exc}"
                        )
                    }
                read_files.append((rel, text))
            if not read_files:
                return {
                    "failure": (
                        "Erro: fonte de requisitos não encontrada no worktree: "
                        f"{', '.join(requested_paths)}"
                    )
                }
            parsed = []
            for rel, text in read_files:
                parsed.extend(extract_openspec_requirements(text, rel))
            if parsed:
                requirements = _reindex_requirements(parsed)
            else:
                combined = "\n\n".join(text for _rel, text in read_files).strip()
                if not combined:
                    return {
                        "failure": (
                            "Erro: nenhum requisito reconhecido em "
                            + ", ".join(rel for rel, _text in read_files)
                        )
                    }
                agent_result = _extract_free_text_requirements(
                    model, combined, source=read_files[0][0], budget=budget
                )
                if agent_result is None:
                    degraded = True
                    requirements = [fallback_single_requirement(combined, read_files[0][0])]
                    limitations.append(
                        "Extração de requisitos degradada; requisito único derivado "
                        "do texto fornecido."
                    )
                else:
                    requirements = agent_result
            source_label = "arquivos: " + ", ".join(rel for rel, _text in read_files)
        elif kind == "message":
            message_text = _last_human_text(state.get("messages") or [])
            if not message_text:
                return {
                    "failure": "Erro: fonte de requisitos vazia (mensagem sem texto)."
                }
            agent_result = _extract_free_text_requirements(
                model, message_text, source="mensagem", budget=budget
            )
            if agent_result is None:
                degraded = True
                requirements = [fallback_single_requirement(message_text, "mensagem")]
                limitations.append(
                    "Extração de requisitos degradada; requisito único derivado da mensagem."
                )
            else:
                requirements = agent_result
            source_label = "mensagem do usuário"
        else:
            return {
                "failure": (
                    f"Erro: fonte de requisitos desconhecida: {kind or '(vazia)'}"
                )
            }

        truncated = len(requirements) > max_requirements
        if truncated:
            total = len(requirements)
            requirements = requirements[:max_requirements]
            limitations.append(
                f"{total - max_requirements} requisito(s) não avaliado(s) por limite "
                f"(VALIDATION_MAX_REQUIREMENTS={max_requirements})."
            )
        meta: dict[str, Any] = {
            "truncated": truncated,
            "degraded": degraded,
            "source": source_label,
        }
        _emit_validation(
            "requirements",
            "complete",
            detail=f"{len(requirements)} requisito(s) extraído(s) de {source_label}",
            counts={"requirements": len(requirements)},
        )
        return {
            "requirements": requirements,
            "requirements_meta": meta,
            "incomplete": bool(truncated or degraded),
            "limitations": limitations,
        }

    return requirements_node


# ---------------------------------------------------------------------------
# Testador, gate HITL e runner de verificações (design D5)
# ---------------------------------------------------------------------------


def validate_checks_output(
    raw: Any, requirement_ids: list[str], max_checks: int
) -> list[Check] | None:
    """Valida e normaliza o plano de checks do testador; ``None`` se inválido."""
    if not isinstance(raw, dict):
        return None
    items = raw.get("checks")
    limit = max(1, int(max_checks))
    if not isinstance(items, list) or not items or len(items) > limit:
        return None
    req_set = set(requirement_ids)
    checks: list[Check] = []
    for item in items:
        if not isinstance(item, dict):
            return None
        command = item.get("command")
        if not isinstance(command, str):
            return None
        command = command.strip()
        if not command or len(command) > COMMAND_MAX_CHARS:
            return None
        if any(ch in command for ch in ("\n", "\r", "\0")):
            return None
        if command.startswith("-"):
            return None
        reqs_raw = item.get("requirements", [])
        if reqs_raw is None:
            reqs_raw = []
        if not isinstance(reqs_raw, list):
            return None
        reqs: list[str] = []
        for value in reqs_raw:
            if isinstance(value, str) and value in req_set and value not in reqs:
                reqs.append(value)
        rationale = item.get("rationale", "")
        rationale_text = (
            rationale.strip()[:RATIONALE_MAX_CHARS] if isinstance(rationale, str) else ""
        )
        checks.append(
            {
                "id": f"C{len(checks) + 1}",
                "command": command,
                "requirements": reqs,
                "rationale": rationale_text,
            }
        )
    return checks


def make_plan_checks_node(model: BaseChatModel, settings: Settings):
    """Nó ``plan_checks``: agente testador propõe verificações executáveis."""
    max_checks = max(1, int(settings.validation_max_checks))
    budget = max(1, int(settings.validation_max_tool_calls))

    def plan_checks_node(state: ValidationState) -> dict:
        if not settings.validation_execute_checks:
            _emit_validation(
                "checks",
                "skipped",
                detail="Execução de verificações desabilitada (VALIDATION_EXECUTE_CHECKS=false).",
            )
            return {"checks": []}
        requirements = list(state.get("requirements") or [])
        req_ids = [str(req.get("id") or "") for req in requirements]
        req_lines = "\n".join(
            f"- {req.get('id', '')}: {req.get('statement', '')}" for req in requirements
        )
        diff_summary = _truncate(
            str(state.get("diff_summary") or ""), PROMPT_DIFF_MAX_CHARS
        )
        user_input = (
            "Requisitos extraídos:\n"
            f"{req_lines}\n\n"
            "Contexto do diff (arquivos alterados, estatísticas e diff truncado):\n"
            f"{diff_summary}\n\n"
            f"Proponha até {max_checks} comando(s) de verificação (ids C1..C{max_checks}) "
            "em JSON, usando as ferramentas de leitura para confirmar o runner real."
        )
        worktree_raw = str(state.get("worktree_path") or "").strip()
        scoped: dict[str, BaseTool] = {}
        if worktree_raw and Path(worktree_raw).is_dir():
            scoped = make_scoped_read_tools(Path(worktree_raw))
        try:
            output = run_role_react(
                "testador",
                model,
                scoped_tools=scoped,
                user_input=user_input,
                budget=budget,
            )
            checks = validate_checks_output(extract_json(output), req_ids, max_checks)
        except Exception:
            checks = None
        if not checks:
            limitation = (
                "Plano de verificações inválido/ausente; validação segue somente "
                "com evidência estática."
            )
            _emit_validation("checks", "degraded", detail=limitation)
            return {"checks": [], "limitations": [limitation]}
        ids = ", ".join(check["id"] for check in checks)
        _emit_validation(
            "checks",
            "proposed",
            detail=f"{len(checks)} verificação(ões) proposta(s) para aprovação: {ids}",
            counts={"checks": len(checks)},
        )
        return {"checks": checks}

    return plan_checks_node


def approval_gate(state: ValidationState) -> dict:
    """Gate HITL único: uma decisão booleana aprova ou recusa todos os checks.

    Emite eventos somente DEPOIS do ``interrupt`` (o nó reexecuta na retomada;
    emitir antes duplicaria os eventos). Recusa marca todos como ``rejected``
    sem executar nenhum comando.
    """
    checks = list(state.get("checks") or [])
    target = state.get("target") or {}
    base_value = str(target.get("base_sha") or target.get("base_ref") or "")
    payload = {
        "type": "validation_approval",
        "commit": str(target.get("impl_sha") or ""),
        "base": base_value,
        "commands": [
            {
                "id": str(check.get("id") or ""),
                "command": str(check.get("command") or ""),
                "requirements": list(check.get("requirements") or []),
                "rationale": str(check.get("rationale") or ""),
            }
            for check in checks
        ],
    }
    decision = bool(interrupt(payload))
    if decision:
        _emit_validation(
            "checks",
            "approved",
            detail=f"{len(checks)} comando(s) aprovado(s) pelo usuário.",
            counts={"checks": len(checks)},
        )
        return {"checks_approved": True}

    results: list[CheckResult] = [
        {
            "id": str(check.get("id") or ""),
            "command": str(check.get("command") or ""),
            "requirements": list(check.get("requirements") or []),
            "status": "rejected",
            "exit_code": None,
            "output_excerpt": "",
        }
        for check in checks
    ]
    _emit_validation(
        "checks",
        "rejected",
        detail=f"{len(checks)} comando(s) recusado(s) pelo usuário.",
        counts={"checks": len(checks)},
    )
    for check in checks:
        _emit_validation(
            "check",
            "rejected",
            check_id=str(check.get("id") or ""),
            detail="recusado pelo usuário",
        )
    return {"checks_approved": False, "check_results": results}


def make_run_checks_node(settings: Settings):
    """Nó ``run_checks``: executa checks aprovados em sequência no worktree."""

    def run_checks_node(state: ValidationState) -> dict:
        if not state.get("checks_approved"):
            return {}
        checks = list(state.get("checks") or [])
        worktree_raw = str(state.get("worktree_path") or "").strip()
        worktree = Path(worktree_raw) if worktree_raw else None
        if worktree is None or not worktree.is_dir():
            results: list[CheckResult] = []
            for check in checks:
                check_id = str(check.get("id") or "")
                results.append(
                    {
                        "id": check_id,
                        "command": str(check.get("command") or ""),
                        "requirements": list(check.get("requirements") or []),
                        "status": "failed",
                        "exit_code": None,
                        "output_excerpt": "Erro: worktree da validação não está disponível.",
                    }
                )
                _emit_validation(
                    "check", "failed", check_id=check_id, detail="worktree indisponível"
                )
            return {"check_results": results}

        timeout = max(1, int(settings.validation_command_timeout))
        run_id = str(state.get("run_id") or "")
        results = []
        for check in checks:
            check_id = str(check.get("id") or "")
            command = str(check.get("command") or "")
            requirements = list(check.get("requirements") or [])
            _emit_validation("check", "start", check_id=check_id, detail=command)
            run_error = ""
            exit_code: int | None = None
            output = ""
            try:
                exit_code, output = execute_command(command, timeout, cwd=worktree)
            except Exception as exc:
                run_error = f"Erro ao executar comando: {type(exc).__name__}: {exc}"
            excerpt = _truncate_output(output or "")
            if run_error:
                status = "failed"
                audit_result: str | int = "erro"
                excerpt = run_error
            elif exit_code is None:
                status = "timeout"
                audit_result = "timeout"
            elif exit_code == 0:
                status = "passed"
                audit_result = 0
            else:
                status = "failed"
                audit_result = exit_code
            audit_command(
                settings,
                command,
                "aprovado",
                audit_result,
                surface="validation",
                run_id=run_id,
            )
            results.append(
                {
                    "id": check_id,
                    "command": command,
                    "requirements": requirements,
                    "status": status,
                    "exit_code": exit_code,
                    "output_excerpt": excerpt,
                }
            )
            preview = excerpt.strip()
            detail = f"{check_id} {status}" + (
                f": {_truncate(preview, 300)}" if preview else ""
            )
            _emit_validation("check", status, check_id=check_id, detail=detail)
        return {"check_results": results}

    return run_checks_node


# ---------------------------------------------------------------------------
# Evidência estática e revisão adversarial (design D6)
# ---------------------------------------------------------------------------


def build_inspector_result(
    raw: Any, *, req_id: str, worktree_root: Path
) -> tuple[InspectorResult, list[str]]:
    """Valida a saída do inspetor, descartando citações inválidas."""
    limitations: list[str] = []
    if not isinstance(raw, dict):
        return (
            {
                "status": "error",
                "assessment": "insufficient",
                "evidence": [],
                "summary": "",
                "error": "JSON inválido/ausente do inspetor",
            },
            [f"Inspetor retornou JSON inválido/ausente para {req_id}."],
        )
    assessment = raw.get("assessment")
    if assessment not in {"supported", "contradicted", "insufficient"}:
        return (
            {
                "status": "error",
                "assessment": "insufficient",
                "evidence": [],
                "summary": "",
                "error": f"assessment inválido: {assessment!r}",
            },
            [f"Inspetor retornou avaliação inválida para {req_id}."],
        )
    raw_evidence = raw.get("evidence", [])
    if raw_evidence is None:
        raw_evidence = []
    if not isinstance(raw_evidence, list):
        return (
            {
                "status": "error",
                "assessment": "insufficient",
                "evidence": [],
                "summary": "",
                "error": "campo evidence não é uma lista",
            },
            [f"Inspetor retornou evidência inválida para {req_id}."],
        )
    citations: list[Citation] = []
    for item in raw_evidence:
        citation = validate_citation(item, worktree_root)
        if citation is None:
            limitations.append(f"Citação inválida descartada do inspetor ({req_id}).")
        else:
            citations.append(citation)
    raw_summary = raw.get("summary")
    summary = (
        raw_summary.strip()[:SUMMARY_MAX_CHARS] if isinstance(raw_summary, str) else ""
    )
    if assessment in {"supported", "contradicted"} and not citations:
        assessment = "insufficient"
        limitations.append(f"evidência sem citação válida ({req_id})")
    return (
        {
            "status": "complete",
            "assessment": assessment,
            "evidence": citations,
            "summary": summary,
            "error": "",
        },
        limitations,
    )


def build_adversary_result(
    raw: Any, *, req_id: str, worktree_root: Path
) -> tuple[AdversaryResult, list[str]]:
    """Valida a saída do adversário; ``gap`` sem citação vira ``uncertain``."""
    limitations: list[str] = []
    if not isinstance(raw, dict):
        return (
            {
                "status": "error",
                "finding": "uncertain",
                "evidence": [],
                "summary": "",
                "error": "JSON inválido/ausente do adversário",
            },
            [f"Adversário retornou JSON inválido/ausente para {req_id}."],
        )
    finding = raw.get("finding")
    if finding not in {"no_gap", "gap", "uncertain"}:
        return (
            {
                "status": "error",
                "finding": "uncertain",
                "evidence": [],
                "summary": "",
                "error": f"finding inválido: {finding!r}",
            },
            [f"Adversário retornou classificação inválida para {req_id}."],
        )
    raw_evidence = raw.get("evidence", [])
    if raw_evidence is None:
        raw_evidence = []
    if not isinstance(raw_evidence, list):
        return (
            {
                "status": "error",
                "finding": "uncertain",
                "evidence": [],
                "summary": "",
                "error": "campo evidence não é uma lista",
            },
            [f"Adversário retornou evidência inválida para {req_id}."],
        )
    citations: list[Citation] = []
    for item in raw_evidence:
        citation = validate_citation(item, worktree_root)
        if citation is None:
            limitations.append(f"Citação inválida descartada do adversário ({req_id}).")
        else:
            citations.append(citation)
    raw_summary = raw.get("summary")
    summary = (
        raw_summary.strip()[:SUMMARY_MAX_CHARS] if isinstance(raw_summary, str) else ""
    )
    if finding == "gap" and not citations:
        finding = "uncertain"
        limitations.append(f"lacuna sem citação válida ({req_id}); tratada como incerta")
    return (
        {
            "status": "complete",
            "finding": finding,
            "evidence": citations,
            "summary": summary,
            "error": "",
        },
        limitations,
    )


def _check_results_block(check_results: list[CheckResult] | None) -> str:
    results = list(check_results or [])
    if not results:
        return "Nenhuma verificação executada."
    lines: list[str] = []
    for result in results:
        lines.append(
            f"- {result.get('id', '')} ({result.get('status', '')}, exit "
            f"{result.get('exit_code')}): {result.get('command', '')}"
        )
    return "\n".join(lines)


def _inspector_input(payload: dict[str, Any]) -> str:
    requirement = payload.get("requirement") or {}
    diff = _truncate(str(payload.get("diff_summary") or ""), PROMPT_DIFF_MAX_CHARS)
    return (
        "Requisito a avaliar:\n"
        f"- id: {requirement.get('id', '')}\n"
        f"- enunciado: {requirement.get('statement', '')}\n"
        f"- critério de aceitação: {requirement.get('acceptance', '')}\n"
        f"- fonte: {requirement.get('source', '')}\n\n"
        "Resultados das verificações executadas (contexto; não substituem evidência no código):\n"
        f"{_check_results_block(payload.get('check_results'))}\n\n"
        "Contexto do diff:\n"
        f"{diff}\n\n"
        "Inspecione o worktree com as ferramentas de leitura e responda APENAS com o JSON exigido."
    )


def _adversary_input(payload: dict[str, Any]) -> str:
    requirement = payload.get("requirement") or {}
    inspector = payload.get("inspector_result") or {}
    evidence_lines: list[str] = []
    for citation in inspector.get("evidence") or []:
        location = str(citation.get("path") or "")
        if citation.get("line") is not None:
            location += f":{citation['line']}"
        detail = str(citation.get("detail") or "")
        evidence_lines.append(f"- `{location}`" + (f" — {detail}" if detail else ""))
    evidence_block = "\n".join(evidence_lines) if evidence_lines else "(sem citações válidas)"
    diff = _truncate(str(payload.get("diff_summary") or ""), PROMPT_DIFF_MAX_CHARS)
    return (
        "Requisito a revisar adversarialmente:\n"
        f"- id: {requirement.get('id', '')}\n"
        f"- enunciado: {requirement.get('statement', '')}\n"
        f"- critério de aceitação: {requirement.get('acceptance', '')}\n\n"
        f"Evidência do inspetor (assessment: {inspector.get('assessment', '?')}; "
        f"status: {inspector.get('status', '?')}):\n"
        f"{inspector.get('summary') or '(sem resumo)'}\n"
        f"{evidence_block}\n\n"
        "Resultados das verificações executadas:\n"
        f"{_check_results_block(payload.get('check_results'))}\n\n"
        "Contexto do diff:\n"
        f"{diff}\n\n"
        "Tente refutar a conformidade e responda APENAS com o JSON exigido."
    )


def make_inspector_node(model: BaseChatModel, settings: Settings):
    """Worker ``inspetor`` (via ``Send``): evidência estática por requisito."""
    budget = max(1, int(settings.validation_max_tool_calls))

    def inspetor(payload: dict[str, Any]) -> dict:
        requirement = payload.get("requirement") or {}
        req_id = str(requirement.get("id") or "")
        worktree_raw = str(payload.get("worktree_path") or "").strip()
        _emit_validation(
            "inspect",
            "start",
            role="inspetor",
            requirement_id=req_id,
            detail=f"avaliando {req_id}",
        )
        limitations: list[str] = []
        try:
            if not worktree_raw:
                raise RuntimeError("worktree ausente")
            root = Path(worktree_raw)
            if not root.is_dir():
                raise RuntimeError("worktree ausente")
            scoped = make_scoped_read_tools(root)
            output = run_role_react(
                "inspetor",
                model,
                scoped_tools=scoped,
                user_input=_inspector_input(payload),
                budget=budget,
            )
            result, new_limitations = build_inspector_result(
                extract_json(output), req_id=req_id, worktree_root=root
            )
            limitations.extend(new_limitations)
            if result["status"] == "error":
                limitations.append(
                    f"falha do inspetor em {req_id}: {result['error']}"
                )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            result = {
                "status": "error",
                "assessment": "insufficient",
                "evidence": [],
                "summary": "",
                "error": error,
            }
            limitations.append(f"falha do inspetor em {req_id}: {error}")
        status = "error" if result["status"] == "error" else "complete"
        detail = result["summary"] if status == "complete" else result["error"]
        _emit_validation(
            "inspect",
            status,
            role="inspetor",
            requirement_id=req_id,
            detail=detail,
        )
        return {"inspector": {req_id: result}, "limitations": limitations}

    return inspetor


def make_adversary_node(model: BaseChatModel, settings: Settings):
    """Worker ``adversario`` (via ``Send``): revisão independente pós-inspetor."""
    budget = max(1, int(settings.validation_max_tool_calls))

    def adversario(payload: dict[str, Any]) -> dict:
        requirement = payload.get("requirement") or {}
        req_id = str(requirement.get("id") or "")
        worktree_raw = str(payload.get("worktree_path") or "").strip()
        _emit_validation(
            "challenge",
            "start",
            role="adversario",
            requirement_id=req_id,
            detail=f"desafiando {req_id}",
        )
        limitations: list[str] = []
        try:
            if not worktree_raw:
                raise RuntimeError("worktree ausente")
            root = Path(worktree_raw)
            if not root.is_dir():
                raise RuntimeError("worktree ausente")
            scoped = make_scoped_read_tools(root)
            output = run_role_react(
                "adversario",
                model,
                scoped_tools=scoped,
                user_input=_adversary_input(payload),
                budget=budget,
            )
            result, new_limitations = build_adversary_result(
                extract_json(output), req_id=req_id, worktree_root=root
            )
            limitations.extend(new_limitations)
            if result["status"] == "error":
                limitations.append(
                    f"falha do adversário em {req_id}: {result['error']}"
                )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            result = {
                "status": "error",
                "finding": "uncertain",
                "evidence": [],
                "summary": "",
                "error": error,
            }
            limitations.append(f"falha do adversário em {req_id}: {error}")
        status = "error" if result["status"] == "error" else "complete"
        detail = result["summary"] if status == "complete" else result["error"]
        _emit_validation(
            "challenge",
            status,
            role="adversario",
            requirement_id=req_id,
            detail=detail,
        )
        return {"adversary": {req_id: result}, "limitations": limitations}

    return adversario


def make_supervisor_dispatch(settings: Settings):
    """Aresta condicional do ``supervisor``: fan-out limitado sem repetição."""
    max_parallel = max(1, int(settings.validation_max_parallel))

    def dispatch(state: ValidationState):
        requirements = list(state.get("requirements") or [])
        inspector = state.get("inspector") or {}
        adversary = state.get("adversary") or {}
        pending_inspector = [
            requirement
            for requirement in requirements
            if str(requirement.get("id") or "") not in inspector
        ]
        if pending_inspector:
            return [
                Send(
                    "inspetor",
                    {
                        "requirement": requirement,
                        "worktree_path": state.get("worktree_path", ""),
                        "diff_summary": state.get("diff_summary", ""),
                        "check_results": list(state.get("check_results") or []),
                    },
                )
                for requirement in pending_inspector[:max_parallel]
            ]
        pending_adversary = [
            requirement
            for requirement in requirements
            if str(requirement.get("id") or "") not in adversary
        ]
        if pending_adversary:
            return [
                Send(
                    "adversario",
                    {
                        "requirement": requirement,
                        "inspector_result": inspector.get(
                            str(requirement.get("id") or "")
                        )
                        or {},
                        "worktree_path": state.get("worktree_path", ""),
                        "diff_summary": state.get("diff_summary", ""),
                        "check_results": list(state.get("check_results") or []),
                    },
                )
                for requirement in pending_adversary[:max_parallel]
            ]
        return "judge"

    return dispatch


# ---------------------------------------------------------------------------
# Juiz determinístico e portão global (design D7)
# ---------------------------------------------------------------------------


def judge_requirement(
    requirement_id: str,
    *,
    inspector: dict[str, InspectorResult],
    adversary: dict[str, AdversaryResult],
    checks: list[Check],
    check_results: list[CheckResult],
) -> Verdict:
    """Aplica as regras determinísticas de D7 a um requisito."""
    insp = inspector.get(requirement_id)
    adv = adversary.get(requirement_id)
    linked_checks = [
        check
        for check in (checks or [])
        if requirement_id in (check.get("requirements") or [])
    ]
    results_by_id = {str(result.get("id") or ""): result for result in (check_results or [])}
    pairs = [
        (str(check.get("id") or ""), results_by_id.get(str(check.get("id") or "")))
        for check in linked_checks
    ]
    check_ids = [check_id for check_id, _result in pairs]
    citations = _merge_citations(
        (insp or {}).get("evidence") or [],
        (adv or {}).get("evidence") or [],
    )
    adversarial_summary = str((adv or {}).get("summary") or "")

    def build(verdict: str, reasons: list[str]) -> Verdict:
        return {
            "requirement_id": requirement_id,
            "verdict": verdict,
            "reasons": reasons,
            "citations": citations,
            "checks": check_ids,
            "adversarial_summary": adversarial_summary,
        }

    failed_checks = [
        f"verificação {check_id} com status {result.get('status')}"
        for check_id, result in pairs
        if result is not None and result.get("status") in {"failed", "timeout"}
    ]
    if failed_checks:
        return build("nao_conforme", failed_checks)

    if (
        insp
        and insp.get("status") == "complete"
        and insp.get("assessment") == "contradicted"
        and (insp.get("evidence") or [])
    ):
        return build(
            "nao_conforme",
            ["inspetor contradisse o requisito com evidência citada"],
        )

    if (
        adv
        and adv.get("status") == "complete"
        and adv.get("finding") == "gap"
        and (adv.get("evidence") or [])
    ):
        return build(
            "nao_conforme",
            ["adversário identificou lacuna com evidência citada"],
        )

    inspector_ok = bool(
        insp
        and insp.get("status") == "complete"
        and insp.get("assessment") == "supported"
        and (insp.get("evidence") or [])
    )
    adversary_ok = bool(
        adv and adv.get("status") == "complete" and adv.get("finding") == "no_gap"
    )
    check_problems: list[str] = []
    for check_id, result in pairs:
        if result is None:
            check_problems.append(f"verificação {check_id} sem resultado")
            continue
        status = result.get("status")
        if status == "passed":
            continue
        if status == "rejected":
            check_problems.append(f"verificação {check_id} recusada pelo usuário")
        elif status == "failed":
            check_problems.append(f"verificação {check_id} falhou")
        elif status == "timeout":
            check_problems.append(f"verificação {check_id} excedeu o timeout")
        else:
            check_problems.append(f"verificação {check_id} não aprovada ({status})")
    if inspector_ok and adversary_ok and not check_problems:
        reasons = [
            "inspetor confirmou o requisito com citação válida",
            "adversário não encontrou lacunas",
        ]
        if pairs:
            reasons.append("verificações vinculadas aprovadas")
        return build("conforme", reasons)

    reasons = []
    if insp is None:
        reasons.append("sem resultado do inspetor")
    elif insp.get("status") != "complete":
        reasons.append(f"inspetor falhou: {insp.get('error') or 'erro sem detalhes'}")
    elif insp.get("assessment") == "insufficient":
        reasons.append("evidência insuficiente do inspetor")
    elif insp.get("assessment") == "supported" and not (insp.get("evidence") or []):
        reasons.append("inspetor sem citação válida")
    elif insp.get("assessment") == "contradicted" and not (insp.get("evidence") or []):
        reasons.append("inspetor contradisse sem citação válida")
    if adv is None:
        reasons.append("sem resultado do adversário")
    elif adv.get("status") != "complete":
        reasons.append(f"adversário falhou: {adv.get('error') or 'erro sem detalhes'}")
    elif adv.get("finding") == "uncertain":
        reasons.append("adversário incerto")
    elif adv.get("finding") == "gap" and not (adv.get("evidence") or []):
        reasons.append("adversário apontou lacuna sem citação válida")
    reasons.extend(check_problems)
    if not reasons:
        reasons.append("evidência insuficiente para conformidade")
    return build("inconclusivo", reasons)


def compute_global_outcome(verdicts: dict[str, Verdict], *, incomplete: bool) -> str:
    """Portão global: reprovado > inconclusivo > aprovado (exige completo)."""
    values = [str(verdict.get("verdict") or "") for verdict in verdicts.values()]
    if any(value == "nao_conforme" for value in values):
        return "reprovado"
    if values and all(value == "conforme" for value in values) and not incomplete:
        return "aprovado"
    return "inconclusivo"


def judge_node(state: ValidationState) -> dict:
    """Nó ``judge`` determinístico (sem LLM)."""
    requirements = list(state.get("requirements") or [])
    inspector = dict(state.get("inspector") or {})
    adversary = dict(state.get("adversary") or {})
    checks = list(state.get("checks") or [])
    check_results = list(state.get("check_results") or [])
    verdicts: dict[str, Verdict] = {}
    for requirement in requirements:
        req_id = str(requirement.get("id") or "")
        verdict = judge_requirement(
            req_id,
            inspector=inspector,
            adversary=adversary,
            checks=checks,
            check_results=check_results,
        )
        verdicts[req_id] = verdict
        _emit_validation(
            "verdict",
            "complete",
            requirement_id=req_id,
            verdict=verdict["verdict"],
            detail="; ".join(verdict["reasons"]),
        )
    outcome = compute_global_outcome(verdicts, incomplete=bool(state.get("incomplete")))
    counts = {"conforme": 0, "nao_conforme": 0, "inconclusivo": 0}
    for verdict in verdicts.values():
        label = str(verdict.get("verdict") or "")
        counts[label] = counts.get(label, 0) + 1
    _emit_validation(
        "verdict",
        "outcome",
        outcome=outcome,
        detail=f"veredito global: {outcome}",
        counts=counts,
    )
    return {"verdicts": verdicts, "outcome": outcome}


# ---------------------------------------------------------------------------
# Limpeza e relatório (design D8)
# ---------------------------------------------------------------------------


def make_cleanup_node(settings: Settings):
    """Nó ``cleanup``: remove o worktree; retenção vira limitação."""

    def cleanup_node(state: ValidationState) -> dict:
        worktree_raw = str(state.get("worktree_path") or "").strip()
        if not worktree_raw:
            return {}
        target = state.get("target") or {}
        repo_raw = str(target.get("repo_path") or "").strip()
        worktree_name = Path(worktree_raw).name
        try:
            repo = Path(repo_raw) if repo_raw else resolve_repo_root(settings)
            warning = remove_worktree(repo, worktree_raw)
        except (WorktreeError, OSError) as exc:
            warning = (
                f"worktree retido em {worktree_raw} (falha ao remover: {exc})"
            )
        if warning:
            _emit_validation(
                "cleanup",
                "warning",
                detail="não foi possível remover o worktree; caminho retido nas limitações",
            )
            return {"worktree_path": "", "limitations": [warning]}
        _emit_validation(
            "cleanup",
            "complete",
            detail=f"worktree removido ({worktree_name})",
        )
        return {"worktree_path": ""}

    return cleanup_node


def _short_sha(sha: str) -> str:
    return sha[:12] if sha else ""


def _outcome_sentence(outcome: str, state: dict[str, Any], counts: dict[str, int]) -> str:
    if outcome == "aprovado":
        return (
            "Todos os requisitos foram avaliados como conformes, com evidência "
            "citada, confirmação adversarial sem lacunas e verificações vinculadas "
            "aprovadas."
        )
    if outcome == "reprovado":
        return (
            "Ao menos um requisito foi avaliado como não conforme; o portão global "
            "reprova a implementação."
        )
    if bool(state.get("incomplete")):
        return (
            "A extração de requisitos foi truncada ou degradada; o portão global "
            "não pode aprovar a implementação."
        )
    if counts.get("inconclusivo"):
        return (
            "Há requisito(s) inconclusivo(s): falta evidência estática citada, "
            "confirmação adversarial sem lacunas ou verificação vinculada aprovada."
        )
    return "O veredito global é inconclusivo."


def build_validation_report(state: dict[str, Any]) -> str:
    """Mensagem explicativa (falha fatal) ou relatório Markdown determinístico."""
    failure = str(state.get("failure") or "").strip()
    limitations = list(state.get("limitations") or [])
    if failure:
        lines = ["# Relatório de validação", "", failure, ""]
        if limitations:
            lines.extend(["## Limitações", "", *[f"- {item}" for item in limitations], ""])
        return "\n".join(lines).strip() + "\n"

    target = state.get("target") or {}
    source = target.get("source") or {}
    impl_ref = str(target.get("impl_ref") or "(desconhecido)")
    impl_sha = str(target.get("impl_sha") or "")
    base_ref = str(target.get("base_ref") or "")
    base_sha = str(target.get("base_sha") or "")
    merge_base = str(target.get("merge_base") or "")
    run_id = str(state.get("run_id") or "")
    requirements = list(state.get("requirements") or [])
    verdicts = dict(state.get("verdicts") or {})
    results = list(state.get("check_results") or [])
    outcome = str(state.get("outcome") or "inconclusivo")
    counts = {"conforme": 0, "nao_conforme": 0, "inconclusivo": 0}
    for requirement in requirements:
        req_id = str(requirement.get("id") or "")
        verdict = verdicts.get(req_id) or {}
        label = str(verdict.get("verdict") or "inconclusivo")
        counts[label] = counts.get(label, 0) + 1
    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "# Relatório de validação",
        "",
        f"- **Alvo:** `{impl_ref}` → commit `{_short_sha(impl_sha) or 'não resolvido'}` "
        f"(`{impl_sha or 'não resolvido'}`)",
        f"- **Base:** `{base_ref or '(padrão)'}` "
        f"(`{_short_sha(base_sha) or 'não resolvida'}` / `{base_sha or 'não resolvida'}`), "
        f"merge-base `{_short_sha(merge_base) or '(árvore vazia)'}` / "
        f"`{merge_base or '(árvore vazia)'}`",
        f"- **Fonte dos requisitos:** {_source_label(source)}",
        f"- **Execução:** run `{run_id or '(sem id)'}` em {generated}",
        "",
        "## Resultado",
        "",
        f"**Veredito global: `{outcome}`** (conforme: {counts['conforme']}, "
        f"nao_conforme: {counts['nao_conforme']}, inconclusivo: {counts['inconclusivo']})",
        "",
        _outcome_sentence(outcome, state, counts),
        "",
        "## Requisitos",
        "",
    ]
    results_by_id = {str(result.get("id") or ""): result for result in results}
    for requirement in requirements:
        req_id = str(requirement.get("id") or "")
        verdict = verdicts.get(req_id) or {
            "verdict": "inconclusivo",
            "reasons": ["sem veredito registrado"],
            "citations": [],
            "checks": [],
            "adversarial_summary": "",
        }
        lines.append(f"### {req_id} — `{verdict.get('verdict', 'inconclusivo')}`")
        lines.append("")
        lines.append(f"- **Enunciado:** {requirement.get('statement', '')}")
        lines.append(f"- **Critério de aceitação:** {requirement.get('acceptance', '')}")
        lines.append(f"- **Fonte:** {requirement.get('source', '')}")
        reasons = [str(item) for item in (verdict.get("reasons") or [])]
        lines.append(f"- **Motivos:** {'; '.join(reasons) if reasons else '(sem motivos)'}")
        citations = list(verdict.get("citations") or [])
        if citations:
            lines.append("- **Evidências:**")
            for citation in citations:
                location = str(citation.get("path") or "")
                if citation.get("line") is not None:
                    location += f":{citation['line']}"
                detail = str(citation.get("detail") or "")
                lines.append(
                    f"  - `{location}`" + (f" — {detail}" if detail else "")
                )
        else:
            lines.append("- **Evidências:** nenhuma citação válida")
        summary = str(verdict.get("adversarial_summary") or "").strip()
        if summary:
            lines.append(f"- **Resumo adversarial:** {summary}")
        check_ids = [str(item) for item in (verdict.get("checks") or [])]
        if check_ids:
            labels = []
            for check_id in check_ids:
                result = results_by_id.get(check_id)
                status = result.get("status") if result else "sem resultado"
                labels.append(f"{check_id} ({status})")
            lines.append(f"- **Verificações vinculadas:** {', '.join(labels)}")
        else:
            lines.append("- **Verificações vinculadas:** nenhuma")
        lines.append("")

    lines.extend(["## Verificações", ""])
    if not results:
        lines.extend(["Nenhuma verificação executada.", ""])
    else:
        for result in results:
            status = str(result.get("status") or "")
            exit_code = result.get("exit_code")
            header = f"### {result.get('id', '')} — `{status}`"
            if exit_code is not None:
                header += f" (código de saída: {exit_code})"
            lines.append(header)
            lines.append("")
            lines.append(f"- **Comando:** `{result.get('command', '')}`")
            reqs = [str(item) for item in (result.get("requirements") or [])]
            lines.append(
                f"- **Requisitos:** {', '.join(reqs) if reqs else 'nenhum (geral)'}"
            )
            excerpt = _truncate(
                str(result.get("output_excerpt") or ""), REPORT_EXCERPT_MAX_CHARS
            )
            lines.append("- **Saída (trecho):**")
            if excerpt:
                lines.extend(["```text", excerpt.replace("```", "'''"), "```"])
            else:
                lines.append("(sem saída)")
            lines.append("")

    lines.extend(["## Limitações", ""])
    if limitations:
        lines.extend(f"- {item}" for item in limitations)
    else:
        lines.append("Nenhuma limitação registrada.")
    lines.append("")
    return "\n".join(lines).strip() + "\n"


def _report_slug(state: dict[str, Any]) -> str:
    target = state.get("target") or {}
    source = target.get("source") or {}
    candidates = [
        str(target.get("impl_ref") or ""),
        str(source.get("name") or ""),
        str(state.get("run_id") or ""),
    ]
    for candidate in candidates:
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", candidate.strip().lower())
        slug = slug[:SLUG_MAX_CHARS].strip("-._")
        if slug:
            return slug
    return "validacao"


def make_report_node(settings: Settings):
    """Nó ``report``: relatório determinístico, persistido e única AIMessage."""

    def report_node(state: ValidationState) -> dict:
        full_report = build_validation_report(state)
        failure = str(state.get("failure") or "").strip()
        run_id = sanitize_thread_id(str(state.get("run_id") or "")) or "run"
        saved_path: Path | None = None
        thread_id = resolve_thread_id()
        if thread_id:
            workspace = resolve_thread_workspace(settings, thread_id)
            if workspace is not None:
                filename = f"validacao-{_report_slug(state)}-{run_id}.md"
                candidate = workspace / filename
                try:
                    candidate.write_text(full_report, encoding="utf-8")
                    saved_path = candidate
                except OSError:
                    saved_path = None
        inline = full_report
        if len(inline) > MAX_OUTPUT_CHARS:
            note = f"... [relatório truncado: {len(full_report)} caracteres no total]"
            if saved_path is not None:
                note += f" Relatório completo salvo em: {saved_path}"
            else:
                note += (
                    " Não foi possível salvar o relatório completo no workspace da thread."
                )
            inline = inline[:MAX_OUTPUT_CHARS].rstrip() + "\n" + note
        elif saved_path is not None:
            inline = full_report.rstrip() + f"\n\nRelatório completo salvo em: {saved_path}"
        outcome = str(state.get("outcome") or "")
        if failure:
            _emit_validation("report", "failed", detail=failure)
        else:
            counts = {"conforme": 0, "nao_conforme": 0, "inconclusivo": 0}
            for requirement in state.get("requirements") or []:
                req_id = str(requirement.get("id") or "")
                verdict = (state.get("verdicts") or {}).get(req_id) or {}
                label = str(verdict.get("verdict") or "inconclusivo")
                counts[label] = counts.get(label, 0) + 1
            _emit_validation(
                "report",
                "complete",
                outcome=outcome or None,
                detail=f"veredito global: {outcome or 'inconclusivo'}",
                counts=counts,
            )
        return {"report": full_report, "messages": [AIMessage(content=inline)]}

    return report_node


# ---------------------------------------------------------------------------
# Montagem do subgrafo (design D1)
# ---------------------------------------------------------------------------


def validation_recursion_limit(settings: Settings) -> int:
    """Limite de superpassos proporcional a requisitos e checks configurados."""
    return (
        4 * max(1, int(settings.validation_max_requirements))
        + 4 * max(1, int(settings.validation_max_checks))
        + 40
    )


def _continue_or_cleanup(next_node: str):
    def route(state: ValidationState) -> str:
        if state.get("failure"):
            return "cleanup"
        return next_node

    return route


def _after_plan_checks(state: ValidationState) -> str:
    if state.get("failure"):
        return "cleanup"
    return "approval_gate" if state.get("checks") else "supervisor"


def _after_approval_gate(state: ValidationState) -> str:
    return "run_checks" if state.get("checks_approved") else "supervisor"


def _noop_node(state: ValidationState) -> dict:
    return {}


def build_validation_graph(
    *, model: BaseChatModel | None = None, settings: Settings | None = None
):
    """Compila o subgrafo de validação (sem checkpointer próprio — D1)."""
    settings = settings or get_settings()
    model = model or build_llm(settings)

    builder = StateGraph(ValidationState)
    builder.add_node("intake", make_intake_node(model, settings))
    builder.add_node("create_worktree", make_worktree_node(settings))
    builder.add_node("requirements", make_requirements_node(model, settings))
    builder.add_node("plan_checks", make_plan_checks_node(model, settings))
    builder.add_node("approval_gate", approval_gate)
    builder.add_node("run_checks", make_run_checks_node(settings))
    builder.add_node("supervisor", _noop_node)
    builder.add_node("inspetor", make_inspector_node(model, settings))
    builder.add_node("adversario", make_adversary_node(model, settings))
    builder.add_node("judge", judge_node)
    builder.add_node("cleanup", make_cleanup_node(settings))
    builder.add_node("report", make_report_node(settings))

    builder.add_edge(START, "intake")
    builder.add_conditional_edges(
        "intake",
        _continue_or_cleanup("create_worktree"),
        {"create_worktree": "create_worktree", "cleanup": "cleanup"},
    )
    builder.add_conditional_edges(
        "create_worktree",
        _continue_or_cleanup("requirements"),
        {"requirements": "requirements", "cleanup": "cleanup"},
    )
    builder.add_conditional_edges(
        "requirements",
        _continue_or_cleanup("plan_checks"),
        {"plan_checks": "plan_checks", "cleanup": "cleanup"},
    )
    builder.add_conditional_edges(
        "plan_checks",
        _after_plan_checks,
        {
            "approval_gate": "approval_gate",
            "supervisor": "supervisor",
            "cleanup": "cleanup",
        },
    )
    builder.add_conditional_edges(
        "approval_gate",
        _after_approval_gate,
        {"run_checks": "run_checks", "supervisor": "supervisor"},
    )
    builder.add_edge("run_checks", "supervisor")
    builder.add_conditional_edges(
        "supervisor",
        make_supervisor_dispatch(settings),
        {"inspetor": "inspetor", "adversario": "adversario", "judge": "judge"},
    )
    builder.add_edge("inspetor", "supervisor")
    builder.add_edge("adversario", "supervisor")
    builder.add_edge("judge", "cleanup")
    builder.add_edge("cleanup", "report")
    builder.add_edge("report", END)
    return builder.compile()


__all__ = [
    "EVENT_PREVIEW_CHARS",
    "EVENT_TYPE",
    "INTAKE_PROMPT",
    "MAX_OUTPUT_CHARS",
    "MUTATING_TOOLS",
    "READ_ONLY_TOOLS",
    "VALIDATION_ROLES",
    "AdversaryResult",
    "Check",
    "CheckResult",
    "Citation",
    "InspectorResult",
    "Requirement",
    "ValidationRole",
    "ValidationState",
    "Verdict",
    "approval_gate",
    "build_adversary_result",
    "build_inspector_result",
    "build_validation_graph",
    "build_validation_report",
    "compute_global_outcome",
    "extract_json",
    "extract_openspec_requirements",
    "fallback_single_requirement",
    "judge_node",
    "judge_requirement",
    "make_adversary_node",
    "make_cleanup_node",
    "make_inspector_node",
    "make_intake_node",
    "make_plan_checks_node",
    "make_report_node",
    "make_requirements_node",
    "make_run_checks_node",
    "make_supervisor_dispatch",
    "make_worktree_node",
    "parse_intake_response",
    "run_role_react",
    "validate_checks_output",
    "validate_citation",
    "validate_requirements_output",
    "validation_recursion_limit",
]
