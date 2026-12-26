"""Testes do roteador automático de tarefas (task-router).

Cobertura da triagem semântica: atalho sem LLM apenas para vazio/conversa
trivial curta, triagem LLM para qualquer outra mensagem (curta ou longa),
parse tolerante de JSON, sinônimos, fallback seguro e motivo observável.
"""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from darwin.router import (
    AGENT_ROUTE,
    ORCHESTRATOR_ROUTE,
    REASON_MAX_CHARS,
    RESEARCH_ROUTE,
    TASK_MAX_CHARS,
    VALIDATION_ROUTE,
    RouteDecision,
    build_triage_prompt,
    decide_route,
    parse_triage_response,
    triage_task,
)


class ScriptedChatModel(BaseChatModel):
    """Modelo falso: devolve respostas pré-definidas em sequência."""

    responses: list[AIMessage]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])


class CapturingChatModel(BaseChatModel):
    """Modelo falso que grava prompts e kwargs recebidos."""

    reply: str = '{"route":"agent","reason":"ok"}'
    seen_prompts: list[list] = Field(default_factory=list)
    seen_kwargs: list[dict] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "capturing"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen_prompts.append(list(messages))
        self.seen_kwargs.append(dict(kwargs))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.reply))])


# --------------------------------------------------------------------------
# Atalho sem LLM: vazio e conversa trivial curta
# --------------------------------------------------------------------------


def test_empty_message_skips_triage() -> None:
    model = ScriptedChatModel(responses=[])  # qualquer chamada → IndexError
    decision = triage_task("   ", model)
    assert decision == RouteDecision(route=AGENT_ROUTE)
    assert decide_route("", model) == AGENT_ROUTE
    assert model.calls == 0


@pytest.mark.parametrize(
    "message",
    [
        "oi",
        "Olá!",
        "bom dia!",
        "obrigado",
        "Muito obrigada!!!",
        "ok",
        "tudo bem? 😊",
        "👍 ok",
        "THANK YOU!",
        "ok.",
        "valeu :)",
    ],
)
def test_trivial_conversation_skips_triage(message: str) -> None:
    model = ScriptedChatModel(responses=[])
    assert decide_route(message, model) == AGENT_ROUTE
    assert model.calls == 0


def test_trivial_shortcut_requires_full_match() -> None:
    """Mensagem que apenas contém uma saudação não é trivial: passa pela triagem."""
    model = ScriptedChatModel(responses=[AIMessage(content='{"route":"agent","reason":"tarefa"}')])
    assert decide_route("ok, agora calcule 2 + 2", model) == AGENT_ROUTE
    assert model.calls == 1


# --------------------------------------------------------------------------
# Toda tarefa não trivial passa pela triagem LLM, mesmo sem palavras-chave
# --------------------------------------------------------------------------


def test_short_task_without_keyword_is_triaged() -> None:
    model = ScriptedChatModel(
        responses=[AIMessage(content='{"route":"orchestrator","reason":"compara opções"}')]
    )
    decision = triage_task("compare A e B", model)
    assert decision.route == ORCHESTRATOR_ROUTE
    assert decision.reason == "compara opções"
    assert model.calls == 1


def test_long_task_without_keywords_is_triaged() -> None:
    model = ScriptedChatModel(
        responses=[AIMessage(content='{"route":"deep_research","reason":"pesquisa ampla"}')]
    )
    text = (
        "avalie se vale mais a pena o plano A ou o B: levante os preços atuais, "
        "calcule o custo em 12 meses e compare com o orçamento do projeto"
    )
    assert len(text) > 40
    route = decide_route(text, model)
    assert route == RESEARCH_ROUTE
    assert model.calls == 1


def test_simple_task_can_stay_on_agent_via_triage() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content='{"route":"agent","reason":"simples"}')])
    assert decide_route("liste os arquivos do projeto", model) == AGENT_ROUTE
    assert model.calls == 1


# --------------------------------------------------------------------------
# Parse tolerante da resposta: JSON com cercas/prosa, sinônimos, fallbacks
# --------------------------------------------------------------------------


def test_json_with_markdown_fence_and_prose() -> None:
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content=(
                    "Claro, aqui está a decisão:\n"
                    "```json\n"
                    '{"route": "orchestrator", "reason": "precisa de pesquisador e analista"}\n'
                    "```\n"
                    "Feito."
                )
            )
        ]
    )
    decision = triage_task("levantar preços e calcular custo", model)
    assert decision == RouteDecision(
        route=ORCHESTRATOR_ROUTE, reason="precisa de pesquisador e analista"
    )


def test_json_with_surrounding_prose_without_fence() -> None:
    decision = parse_triage_response(
        'Decisão: {"route": "deep_research", "reason": "pede relatório com fontes"} pronto.'
    )
    assert decision == RouteDecision(route=RESEARCH_ROUTE, reason="pede relatório com fontes")


@pytest.mark.parametrize(
    ("raw_route", "expected"),
    [
        ("agent", AGENT_ROUTE),
        ("chat", AGENT_ROUTE),
        ("single", AGENT_ROUTE),
        ("simples", AGENT_ROUTE),
        ("deep_research", RESEARCH_ROUTE),
        ("research", RESEARCH_ROUTE),
        ("pesquisa", RESEARCH_ROUTE),
        ("orchestrator", ORCHESTRATOR_ROUTE),
        ("orchestrate", ORCHESTRATOR_ROUTE),
        ("orchestration", ORCHESTRATOR_ROUTE),
        ("multiagent", ORCHESTRATOR_ROUTE),
        ("multi_agent", ORCHESTRATOR_ROUTE),
        ("multi-agent", ORCHESTRATOR_ROUTE),
        ("  Orchestrator  ", ORCHESTRATOR_ROUTE),
        ("validation", VALIDATION_ROUTE),
        ("validate", VALIDATION_ROUTE),
        ("validacao", VALIDATION_ROUTE),
        ("validação", VALIDATION_ROUTE),
        ("validar", VALIDATION_ROUTE),
        ("verify", VALIDATION_ROUTE),
        ("audit", VALIDATION_ROUTE),
        ("auditoria", VALIDATION_ROUTE),
        ("revisao", VALIDATION_ROUTE),
        ("revisão", VALIDATION_ROUTE),
        ("conferir", VALIDATION_ROUTE),
        ("  Validation  ", VALIDATION_ROUTE),
    ],
)
def test_route_synonyms(raw_route: str, expected: str) -> None:
    assert parse_triage_response(f'{{"route":"{raw_route}","reason":"x"}}').route == expected


def test_unknown_route_falls_back_to_agent() -> None:
    decision = parse_triage_response('{"route":"banana","reason":"rota inventada"}')
    assert decision.route == AGENT_ROUTE
    assert decision.reason == "rota inventada"


def test_missing_or_non_string_reason_becomes_empty() -> None:
    assert parse_triage_response('{"route":"research"}') == RouteDecision(route=RESEARCH_ROUTE)
    assert parse_triage_response('{"route":"research","reason":42}') == RouteDecision(
        route=RESEARCH_ROUTE
    )


def test_invalid_json_falls_back_by_verdict() -> None:
    assert parse_triage_response("research").route == RESEARCH_ROUTE
    assert parse_triage_response("orchestrate").route == ORCHESTRATOR_ROUTE
    assert parse_triage_response("responsabilidade multiagente").route == ORCHESTRATOR_ROUTE
    assert parse_triage_response("validation").route == VALIDATION_ROUTE
    assert parse_triage_response("validar a branch feature/x").route == VALIDATION_ROUTE
    assert parse_triage_response("auditoria do commit abc123").route == VALIDATION_ROUTE
    assert parse_triage_response("audit this implementation").route == VALIDATION_ROUTE
    assert parse_triage_response("não sei").route == AGENT_ROUTE
    assert parse_triage_response("").route == AGENT_ROUTE
    assert parse_triage_response("research").reason == ""


def test_validation_fallback_after_research_and_orchestration() -> None:
    # pesquisa/orquestração têm precedência sobre validação no fallback textual
    assert parse_triage_response("research validation").route == RESEARCH_ROUTE
    assert (
        parse_triage_response("orchestrate validation").route == ORCHESTRATOR_ROUTE
    )
    assert parse_triage_response("revise o código").route == AGENT_ROUTE


def test_validation_route_returned_by_triage() -> None:
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content='{"route":"validation","reason":"validar branch contra change"}'
            )
        ]
    )
    decision = triage_task(
        "valide a branch feature/x contra a change foo", model
    )
    assert decision == RouteDecision(
        route=VALIDATION_ROUTE, reason="validar branch contra change"
    )
    assert model.calls == 1


def test_prompt_lists_four_routes_with_validation_criteria() -> None:
    prompt = build_triage_prompt()
    for route in ("agent", "deep_research", "orchestrator", "validation"):
        assert route in prompt
    assert "branch" in prompt and "commit" in prompt
    assert "OpenSpec" in prompt and "requisitos" in prompt
    assert "aprovação" in prompt
    assert '"route":"agent|deep_research|orchestrator|validation"' in prompt


def test_one_word_verdicts_via_decide_route() -> None:
    assert decide_route("compare X e Y", ScriptedChatModel(responses=[AIMessage(content="orchestrate")])) == ORCHESTRATOR_ROUTE
    assert decide_route("pesquise a fundo sobre X", ScriptedChatModel(responses=[AIMessage(content="research")])) == RESEARCH_ROUTE
    assert decide_route("organize minha agenda", ScriptedChatModel(responses=[AIMessage(content="chat")])) == AGENT_ROUTE


def test_reason_is_truncated_to_limit() -> None:
    long_reason = "a" * (REASON_MAX_CHARS + 80)
    decision = parse_triage_response(f'{{"route":"agent","reason":"{long_reason}"}}')
    assert len(decision.reason) == REASON_MAX_CHARS
    assert decision.reason.endswith("...")
    assert decision.reason.startswith("aaa")


def test_reason_is_stripped() -> None:
    decision = parse_triage_response('{"route":"agent","reason":"  motivo curto  "}')
    assert decision.reason == "motivo curto"


# --------------------------------------------------------------------------
# Prompt montado com o catálogo real e sem cap de tokens
# --------------------------------------------------------------------------


def test_prompt_uses_role_catalog_max_subtasks_and_mutation_rules() -> None:
    model = CapturingChatModel(reply='{"route":"agent","reason":"ok"}')
    triage_task("tarefa qualquer", model, max_subtasks=4)

    assert len(model.seen_prompts) == 1
    system, human = model.seen_prompts[0]
    assert isinstance(system, SystemMessage) and isinstance(human, HumanMessage)
    prompt = system.content
    assert "no máximo 4 subtarefas" in prompt
    for role in ("pesquisador", "analista", "generalista"):
        assert role in prompt
    assert "web_search" in prompt and "run_python" in prompt
    for mutating in ("run_terminal", "write_file", "edit_file"):
        assert mutating in prompt
    assert "deep_research" in prompt and "orchestrator" in prompt and "agent" in prompt
    assert human.content == "tarefa qualquer"


def test_prompt_default_max_subtasks() -> None:
    assert "no máximo 6 subtarefas" in build_triage_prompt()


def test_task_is_truncated_in_human_message() -> None:
    model = CapturingChatModel(reply='{"route":"agent","reason":"ok"}')
    triage_task("x" * (TASK_MAX_CHARS + 500), model)
    human = model.seen_prompts[0][1]
    assert len(human.content) == TASK_MAX_CHARS


def test_triage_called_without_max_tokens() -> None:
    """Regressão do e2e: cap de tokens em modelo raciocinante devolve vazio.

    O Qwen4 gasta o teto com thinking e a resposta vem '' — sem kwargs
    extras, o modelo responde corretamente.
    """
    model = CapturingChatModel(reply='{"route":"deep_research","reason":"fonte"}')
    assert triage_task("pesquise a fundo sobre X com fontes", model).route == RESEARCH_ROUTE
    assert "max_tokens" not in model.seen_kwargs[0]


# --------------------------------------------------------------------------
# Fallback seguro
# --------------------------------------------------------------------------


def test_model_failure_falls_back_to_agent() -> None:
    model = ScriptedChatModel(responses=[])  # IndexError na triagem
    decision = triage_task("investigação completa com relatório e fontes", model)
    assert decision == RouteDecision(route=AGENT_ROUTE)


def test_missing_model_goes_to_agent() -> None:
    assert triage_task("pesquise a fundo sobre X com fontes", None) == RouteDecision(
        route=AGENT_ROUTE
    )
    assert decide_route("compare A e B", None) == AGENT_ROUTE
