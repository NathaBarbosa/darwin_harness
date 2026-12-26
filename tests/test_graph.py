"""Testes de fumaca do grafo ReAct com um modelo roteirizado (sem rede)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

# Nao enviar traces durante os testes.
os.environ["LANGSMITH_TRACING"] = "false"

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.types import Command
from pydantic import Field

from darwin import cli
from darwin import research as research_module
from darwin import terminal as terminal_module
from darwin.cli import build_run_config, run_turn
from darwin.config import Settings
from darwin.graph import SUBGRAPH_REGISTRY, build_graph
from darwin.terminal import run_terminal
from darwin.validation import build_validation_graph


class ScriptedChatModel(BaseChatModel):
    """Modelo falso que devolve respostas pre-definidas em sequencia."""

    responses: list[AIMessage]
    calls: int = 0
    seen: list[list] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])


class AgentRouterModel(BaseChatModel):
    """Router falso: toda triagem decide ``agent`` sem consumir o modelo do agente."""

    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "agent-router"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls += 1
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(content='{"route":"agent","reason":"router de teste"}')
                )
            ]
        )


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
        terminal_timeout=60,
        terminal_audit_log=".terminal-audit-test.log",
        web_fetch_max_chars=30000,
        research_max_tool_calls=12,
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
    graph = build_graph(model=model, settings=_settings(), router_model=AgentRouterModel())
    config = {"configurable": {"thread_id": "test-thread"}}
    result = graph.invoke({"messages": [HumanMessage(content="Quanto e 2 + 2?")]}, config=config)

    tool_messages = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    assert tool_messages[0].content == "4"
    assert result["messages"][-1].content == "O resultado e 4."
    assert model.calls == 2


def test_memory_keeps_history_per_thread() -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="ok 1"), AIMessage(content="ok 2")])
    graph = build_graph(model=model, settings=_settings(), router_model=AgentRouterModel())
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
    graph = build_graph(model=model, settings=_settings(), router_model=AgentRouterModel())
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


def _terminal_graph(monkeypatch, tmp_path, responses, execute=None):
    """Grafo com o run_terminal real (_execute mockado) e modelo roteirizado."""
    monkeypatch.setenv("TERMINAL_AUDIT_LOG", str(tmp_path / "audit.log"))
    if execute is None:
        execute = lambda command, timeout: (0, f"executou: {command}\n")  # noqa: E731
    monkeypatch.setattr(terminal_module, "_execute", execute)
    model = ScriptedChatModel(responses=responses)
    return build_graph(
        model=model,
        tools=[run_terminal],
        system_prompt="Teste.",
        settings=_settings(),
        router_model=AgentRouterModel(),
    )


def test_terminal_approval_roundtrip_with_real_graph(monkeypatch, tmp_path) -> None:
    """interrupt real + Command(resume=True): executa o comando e o modelo segue."""
    graph = _terminal_graph(
        monkeypatch,
        tmp_path,
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "run_terminal",
                        "args": {"command": "echo oi"},
                        "id": "call_t1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="comando executado."),
        ],
    )
    config = {"configurable": {"thread_id": "thread-terminal"}}

    graph.invoke({"messages": [HumanMessage(content="liste")]}, config)
    snapshot = graph.get_state(config)
    assert snapshot.interrupts, "grafo deveria pausar para aprovação"
    assert snapshot.interrupts[0].value["command"] == "echo oi"

    out = graph.invoke(Command(resume=True), config)

    tool_messages = [m for m in out["messages"] if isinstance(m, ToolMessage)]
    assert any("executou: echo oi" in m.content for m in tool_messages)
    assert out["messages"][-1].content == "comando executado."


def test_terminal_rejection_returns_message_to_model(monkeypatch, tmp_path) -> None:
    """Command(resume=False): nada executa; o modelo vê a recusa."""
    executed: list[str] = []

    def fake_execute(command, timeout):
        executed.append(command)
        return 0, "x"

    graph = _terminal_graph(
        monkeypatch,
        tmp_path,
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "run_terminal",
                        "args": {"command": "del /q *"},
                        "id": "call_t2",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="entendido, nao vou executar."),
        ],
        execute=fake_execute,
    )
    config = {"configurable": {"thread_id": "thread-recusa"}}

    graph.invoke({"messages": [HumanMessage(content="apague tudo")]}, config)
    out = graph.invoke(Command(resume=False), config)

    assert executed == []  # nenhum comando chegou ao processo
    tool_messages = [m for m in out["messages"] if isinstance(m, ToolMessage)]
    assert any("REJEITADO" in m.content for m in tool_messages)
    assert out["messages"][-1].content == "entendido, nao vou executar."


# --------------------------------------------------------------------------
# Router automático de tarefas (task-router)
# --------------------------------------------------------------------------


def test_router_trivial_shortcut_goes_to_agent() -> None:
    """Conversa trivial: atalho pula a triagem LLM e vai direto ao agent."""
    model = ScriptedChatModel(responses=[AIMessage(content="olá!")])
    router = ScriptedChatModel(responses=[])  # nunca deve ser consumido
    graph = build_graph(model=model, tools=[], settings=_settings(), router_model=router)

    out = graph.invoke(
        {"messages": [HumanMessage(content="oi")]},
        config={"configurable": {"thread_id": "t-router-trivial"}},
    )

    assert out["messages"][-1].content == "olá!"
    assert router.calls == 0
    assert out["route"] == "agent"
    assert out["route_reason"] == ""


def test_router_routes_research_to_subgraph(monkeypatch) -> None:
    """Keyword + classificação 'research': subgrafo roteado responde o turno."""
    monkeypatch.setattr(
        research_module,
        "search_results",
        lambda query, max_results=5: (
            [{"title": "T", "url": "https://example.com", "snippet": "S"}],
            None,
        ),
    )
    router = ScriptedChatModel(responses=[AIMessage(content="research")])
    research_model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "web_search",
                        "args": {"query": "langgraph"},
                        "id": "c1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="PRONTO"),
            AIMessage(content="# Relatório\nfinal [1]"),
        ]
    )
    graph = build_graph(
        model=ScriptedChatModel(responses=[]),
        tools=[],
        settings=_settings(),
        router_model=router,
        research_model=research_model,
    )

    out = graph.invoke(
        {"messages": [HumanMessage(content="pesquise a fundo sobre langgraph com fontes")]},
        config={"configurable": {"thread_id": "t-router-research"}},
    )

    assert out["route"] == "deep_research"
    assert out["messages"][-1].content == "# Relatório\nfinal [1]"


# --------------------------------------------------------------------------
# Rota validation e registro no grafo (validacao-inteligente-worktrees)
# --------------------------------------------------------------------------


def test_validation_subgraph_registered() -> None:
    assert SUBGRAPH_REGISTRY["validation"] is build_validation_graph


def _init_validation_repo(tmp_path: Path) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git indisponível")
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} falhou: {proc.stderr or proc.stdout}")
        return proc.stdout.strip()

    git("init")
    git("config", "user.name", "Teste")
    git("config", "user.email", "teste@example.com")
    git("config", "commit.gpgsign", "false")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "base")
    git("branch", "-M", "main")
    git("checkout", "-b", "feature/x")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("def soma(a, b):\n    return a + b\n", encoding="utf-8")
    spec = repo / "openspec" / "changes" / "foo" / "specs" / "val" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(
        "### Requirement: Soma correta\nO sistema SHALL somar dois numeros.\n",
        encoding="utf-8",
    )
    git("add", ".")
    git("commit", "-m", "implementa soma")
    git("checkout", "main")
    return repo


def test_router_routes_validation_and_runs_subgraph(tmp_path: Path) -> None:
    repo = _init_validation_repo(tmp_path)
    settings = replace(
        _settings(),
        file_tools_root=str(repo),
        validation_worktree_root=str(tmp_path / "worktrees"),
        validation_max_parallel=1,
        validation_execute_checks=False,
        terminal_audit_log=str(tmp_path / "audit.log"),
    )
    router = ScriptedChatModel(
        responses=[
            AIMessage(content='{"route":"validation","reason":"valida branch"}')
        ]
    )
    validation_model = ScriptedChatModel(
        responses=[
            AIMessage(
                content=json.dumps(
                    {
                        "implementation_ref": "feature/x",
                        "base_ref": "main",
                        "requirements_source": {
                            "kind": "openspec_change",
                            "name": "foo",
                            "paths": [],
                        },
                    }
                )
            ),
            AIMessage(
                content=json.dumps(
                    {
                        "requirement_id": "R1",
                        "assessment": "insufficient",
                        "evidence": [],
                        "summary": "sem evidência",
                    }
                )
            ),
            AIMessage(
                content=json.dumps(
                    {
                        "requirement_id": "R1",
                        "finding": "no_gap",
                        "evidence": [],
                        "summary": "sem lacunas",
                    }
                )
            ),
        ]
    )
    graph = build_graph(
        model=ScriptedChatModel(responses=[]),
        tools=[],
        settings=settings,
        router_model=router,
        research_model=validation_model,
    )

    out = graph.invoke(
        {
            "messages": [
                HumanMessage(
                    content="valide a branch feature/x contra a change foo"
                )
            ]
        },
        config={"configurable": {"thread_id": "t-router-validation"}},
    )

    assert out["route"] == "validation"
    assert out["route_reason"] == "valida branch"
    last_content = out["messages"][-1].content
    assert "Relatório de validação" in last_content
    assert "inconclusivo" in last_content
    assert validation_model.calls == 3
    assert router.calls == 1
    assert not list((tmp_path / "worktrees").glob("validation-*"))
