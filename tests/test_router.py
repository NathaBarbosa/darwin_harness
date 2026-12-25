"""Testes do roteador automático de tarefas (task-router)."""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from darwin.router import AGENT_ROUTE, RESEARCH_ROUTE, decide_route


class ScriptedChatModel(BaseChatModel):
    """Modelo falso: devolve respostas roteirizadas em sequência."""

    responses: list[AIMessage]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN202
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])


def test_gate_short_message_skips_llm() -> None:
    model = ScriptedChatModel(responses=[])  # qualquer chamada → IndexError
    assert decide_route("oi", model) == AGENT_ROUTE
    assert model.calls == 0


def test_gate_long_message_without_keyword_skips_llm() -> None:
    model = ScriptedChatModel(responses=[])
    text = "escreva um passo a passo bem detalhado sobre como organizar uma viagem de ferias longas"
    assert len(text) > 40
    assert decide_route(text, model) == AGENT_ROUTE
    assert model.calls == 0


def test_empty_goes_to_agent() -> None:
    model = ScriptedChatModel(responses=[])
    assert decide_route("   ", model) == AGENT_ROUTE
    assert model.calls == 0


def test_keyword_classifies_to_research() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="research")])
    route = decide_route("pesquise a fundo sobre LangGraph e traga fontes", model)
    assert route == RESEARCH_ROUTE
    assert model.calls == 1


def test_keyword_classified_as_chat_falls_back() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="chat")])
    assert (
        decide_route("me explique o que é deep research, sem pesquisar nada", model) == AGENT_ROUTE
    )


def test_unexpected_verdict_goes_to_agent() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="não sei")])
    assert decide_route("pesquise a fundo sobre X com fontes", model) == AGENT_ROUTE


def test_model_failure_falls_back_to_agent() -> None:
    model = ScriptedChatModel(responses=[])  # IndexError na classificação
    assert decide_route("investigação completa com relatório e fontes", model) == AGENT_ROUTE


def test_keyword_without_model_goes_to_agent() -> None:
    assert decide_route("pesquise a fundo sobre X com fontes", None) == AGENT_ROUTE


def test_classification_called_without_max_tokens() -> None:
    """Regressão do e2e: cap de tokens em modelo raciocinante devolve vazio.

    O Qwen4 gasta o teto com thinking e a resposta vem '' — sem kwargs
    extras, o modelo responde 'research' corretamente.
    """
    captured: dict = {}

    class KwargModel(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "kwarg"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN202
            captured.update(kwargs)
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="research"))])

    assert decide_route("pesquise a fundo sobre X com fontes", KwargModel()) == RESEARCH_ROUTE
    assert "max_tokens" not in captured