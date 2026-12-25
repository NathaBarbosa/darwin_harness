"""Testes de fumaca do grafo ReAct com um modelo roteirizado (sem rede)."""

from __future__ import annotations

import os

# Nao enviar traces durante os testes.
os.environ["LANGSMITH_TRACING"] = "false"

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from darwin import cli
from darwin.cli import build_run_config, run_turn
from darwin.config import Settings
from darwin.graph import build_graph


class ScriptedChatModel(BaseChatModel):
    """Modelo falso que devolve respostas pre-definidas em sequencia."""

    responses: list[AIMessage]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])


def _settings() -> Settings:
    return Settings(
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
        langsmith_tracing=False,
        langsmith_endpoint="https://aws.api.smith.langchain.com",
        langsmith_agent_id=None,
        langsmith_agent_environment="local",
    )


def test_react_loop_calls_tool_and_answers() -> None:
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "calculator", "args": {"expression": "2 + 2"}, "id": "call_1", "type": "tool_call"}
                ],
            ),
            AIMessage(content="O resultado e 4."),
        ]
    )
    graph = build_graph(model=model, settings=_settings())
    config = {"configurable": {"thread_id": "test-thread"}}
    result = graph.invoke({"messages": [HumanMessage(content="Quanto e 2 + 2?")]}, config=config)

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    assert tool_messages[0].content == "4"
    assert result["messages"][-1].content == "O resultado e 4."
    assert model.calls == 2


def test_memory_keeps_history_per_thread() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="ok 1"), AIMessage(content="ok 2")])
    graph = build_graph(model=model, settings=_settings())
    config = {"configurable": {"thread_id": "thread-a"}}
    graph.invoke({"messages": [HumanMessage(content="primeira")]}, config=config)
    result = graph.invoke({"messages": [HumanMessage(content="segunda")]}, config=config)

    human_messages = [m for m in result["messages"] if isinstance(m, HumanMessage)]
    assert [m.content for m in human_messages] == ["primeira", "segunda"]


def test_run_turn_streams_and_returns_final_text(capsys) -> None:
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                additional_kwargs={"reasoning_content": "preciso calcular"},
                tool_calls=[
                    {"name": "calculator", "args": {"expression": "17 * 23"}, "id": "call_1", "type": "tool_call"}
                ],
            ),
            AIMessage(content="17 * 23 = 391."),
        ]
    )
    graph = build_graph(model=model, settings=_settings())
    config = build_run_config("thread-stream", _settings())

    final_text = run_turn(graph, "Quanto e 17 * 23?", config)

    captured = capsys.readouterr().out
    assert final_text == "17 * 23 = 391."
    assert "17 * 23 = 391." in captured
    assert "preciso calcular" in captured


def test_configure_output_encoding_applies_utf8(monkeypatch) -> None:
    calls: list[dict] = []

    class RecordingStream:
        def reconfigure(self, **kwargs) -> None:
            calls.append(kwargs)

    monkeypatch.setattr(cli.sys, "stdout", RecordingStream())
    monkeypatch.setattr(cli.sys, "stderr", RecordingStream())

    cli.configure_output_encoding()

    assert calls == [{"encoding": "utf-8", "errors": "replace"}] * 2


def test_configure_output_encoding_tolerates_missing_reconfigure(monkeypatch) -> None:
    class PlainStream:
        """Stream sem `reconfigure` (ex.: contexto embarcado): nao pode lancar."""

    monkeypatch.setattr(cli.sys, "stdout", PlainStream())
    monkeypatch.setattr(cli.sys, "stderr", PlainStream())

    cli.configure_output_encoding()  # deve apenas ignorar
