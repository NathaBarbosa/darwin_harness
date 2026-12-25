"""Testes do subgrafo deep_research e da tool (modelo roteirizado, sem rede)."""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

from typing import Any

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from darwin import research
from darwin.config import Settings
from darwin.research import build_research_graph, deep_research


class ScriptedChatModel(BaseChatModel):
    """Modelo falso que devolve respostas pré-definidas em sequência."""

    responses: list[AIMessage]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN202
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN202
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = dict(
        nvidia_api_key=None,
        nvidia_base_url=None,
        model_name="qwen/qwen4-35b-a3b",
        model_temperature=0.5,
        model_top_p=1.0,
        model_max_completion_tokens=1024,
        enable_thinking=True,
        system_prompt="Teste.",
        sandbox_image="python:3.13-slim",
        sandbox_timeout=30,
        sandbox_memory="512m",
        sandbox_cpus=1.0,
        sandbox_pids_limit=256,
        sandbox_workspace_root=".sandbox-workspaces-test",
        sandbox_max_timeout=120,
        sandbox_max_memory_mb=2048,
        sandbox_tmpfs_size="64m",
        terminal_timeout=60,
        terminal_audit_log=".terminal-audit-test.log",
        web_fetch_max_chars=30000,
        research_max_tool_calls=12,
        langsmith_tracing=False,
        langsmith_endpoint="https://aws.api.smith.langchain.com",
        langsmith_agent_id=None,
        langsmith_agent_environment="local",
    )
    base.update(overrides)
    return Settings(**base)


def _tool_call(name: str, args: dict, call_id: str = "c1") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}],
    )


def _initial_state(task: str = "pesquisar algo") -> dict:
    return {"task": task, "messages": [], "findings": [], "tool_calls": 0, "web_ok": 0, "report": ""}


SEARCH_RESULTS = [{"title": "LangGraph docs", "url": "https://example.com/docs", "snippet": "Framework para agentes."}]


@pytest.fixture()
def web_mocks(monkeypatch: pytest.MonkeyPatch):
    """Mocka search_results/fetch_page no módulo research (sem rede)."""
    state = {"search_error": None, "fetch_error": None, "fetch_text": "texto da página."}

    def fake_search(query, max_results=5):  # noqa: ANN001, ANN202
        if state["search_error"]:
            return [], state["search_error"]
        return list(SEARCH_RESULTS), None

    def fake_fetch(url):  # noqa: ANN001, ANN202
        if state["fetch_error"]:
            return "", state["fetch_error"]
        return state["fetch_text"], None

    monkeypatch.setattr(research, "search_results", fake_search)
    monkeypatch.setattr(research, "fetch_page", fake_fetch)
    return state


@pytest.fixture()
def tool_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(tmp_path / "ws"))
    monkeypatch.setenv("RESEARCH_MAX_TOOL_CALLS", "5")


def _patch_llm(monkeypatch: pytest.MonkeyPatch, model: ScriptedChatModel) -> None:
    monkeypatch.setattr(research, "build_llm", lambda settings=None: model)


# --------------------------------------------------------------------------
# Subgrafo (nível de grafo)
# --------------------------------------------------------------------------


def test_researcher_stops_and_synthesizes(web_mocks) -> None:  # noqa: ANN001
    model = ScriptedChatModel(
        responses=[
            _tool_call("web_search", {"query": "langgraph"}),
            AIMessage(content="PRONTO"),
            AIMessage(content="# Relatório\nresumo com [1]"),
        ]
    )
    graph = build_research_graph(model=model, settings=_settings(research_max_tool_calls=5))

    out = graph.invoke(_initial_state("o que é langgraph?"))

    assert out["report"] == "# Relatório\nresumo com [1]"
    assert out["tool_calls"] == 1
    assert out["web_ok"] == 1
    assert out["findings"][0]["url"] == "https://example.com/docs"


def test_budget_exhaustion_still_synthesizes(web_mocks) -> None:  # noqa: ANN001
    model = ScriptedChatModel(
        responses=[
            _tool_call("web_search", {"query": "a"}, "c1"),
            _tool_call("web_search", {"query": "b"}, "c2"),
            AIMessage(content="relatório final"),
        ]
    )
    graph = build_research_graph(model=model, settings=_settings(research_max_tool_calls=2))

    out = graph.invoke(_initial_state())

    assert out["tool_calls"] == 2
    assert out["report"] == "relatório final"
    assert model.calls == 3  # researcher x2 + synthesizer (guard cortou o loop)


def test_findings_excerpt_capped(web_mocks) -> None:  # noqa: ANN001
    web_mocks["fetch_text"] = "a" * 10_000
    model = ScriptedChatModel(
        responses=[
            _tool_call("web_fetch", {"url": "https://example.com/grande"}),
            AIMessage(content="PRONTO"),
            AIMessage(content="relatório"),
        ]
    )
    graph = build_research_graph(model=model, settings=_settings())

    out = graph.invoke(_initial_state())

    finding = out["findings"][0]
    assert len(finding["excerpt"]) <= research.RESEARCH_EXCERPT_CHARS
    assert finding["url"] == "https://example.com/grande"


# --------------------------------------------------------------------------
# Tool deep_research
# --------------------------------------------------------------------------


def test_deep_research_empty_task(tool_env) -> None:  # noqa: ANN001
    result = deep_research.invoke({"task": "   "})
    assert "task vazia" in result


def test_deep_research_success_with_thread_workspace(
    tool_env, monkeypatch: pytest.MonkeyPatch, web_mocks, tmp_path  # noqa: ANN001
) -> None:
    model = ScriptedChatModel(
        responses=[
            _tool_call("web_search", {"query": "langgraph"}),
            AIMessage(content="PRONTO"),
            AIMessage(content="# Relatório completo\nconteúdo [1]"),
        ]
    )
    _patch_llm(monkeypatch, model)

    result = deep_research.invoke(
        {"task": "o que é LangGraph?"},
        config={"configurable": {"thread_id": "thread-r1"}},
    )

    assert result.startswith("[research: ok]")
    assert "# Relatório completo" in result
    assert "Relatório completo salvo em:" in result
    files = list((tmp_path / "ws" / "thread-r1").glob("relatorio-*.md"))
    assert len(files) == 1
    assert files[0].read_text(encoding="utf-8") == "# Relatório completo\nconteúdo [1]"


def test_deep_research_without_thread_context(
    tool_env, monkeypatch: pytest.MonkeyPatch, web_mocks  # noqa: ANN001
) -> None:
    model = ScriptedChatModel(
        responses=[
            _tool_call("web_search", {"query": "x"}),
            AIMessage(content="PRONTO"),
            AIMessage(content="relatório"),
        ]
    )
    _patch_llm(monkeypatch, model)

    result = deep_research.invoke({"task": "pesquisar x"})

    assert "salvo em" not in result  # sem thread: nenhum arquivo
    assert "relatório" in result


def test_deep_research_total_failure(
    tool_env, monkeypatch: pytest.MonkeyPatch, web_mocks  # noqa: ANN001
) -> None:
    web_mocks["search_error"] = "Erro: falha de rede na busca por 'x': sem rede"
    model = ScriptedChatModel(
        responses=[
            _tool_call("web_search", {"query": "x"}),
            AIMessage(content="PRONTO"),
        ]
    )
    _patch_llm(monkeypatch, model)

    result = deep_research.invoke({"task": "pesquisar x"})

    assert result.startswith("Erro")
    assert "não produziu relatório" in result
    assert model.calls == 2  # synthesizer pulado (nenhum finding)


def test_deep_research_truncates_inline(
    tool_env, monkeypatch: pytest.MonkeyPatch, web_mocks  # noqa: ANN001
) -> None:
    model = ScriptedChatModel(
        responses=[
            _tool_call("web_search", {"query": "x"}),
            AIMessage(content="PRONTO"),
            AIMessage(content="r" * 25_000),
        ]
    )
    _patch_llm(monkeypatch, model)

    result = deep_research.invoke({"task": "x"})

    assert len(result) < 21_000
    assert "truncada" in result