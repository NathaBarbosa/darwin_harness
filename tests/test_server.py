"""Testes do servidor FastAPI (web-api): threads, chat SSE e aprovação HITL."""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from darwin import terminal as terminal_module
from darwin.config import Settings
from darwin.graph import build_graph
from darwin.server import TraceStore, create_app
from darwin.tools import run_terminal, write_file


class ScriptedChatModel(BaseChatModel):
    """Modelo falso que devolve respostas pré-definidas em sequência."""

    responses: list[AIMessage]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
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


def _client(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    responses: list[AIMessage],
    tools: list | None = None,
    web_dist: Path | None = None,
) -> TestClient:
    """App de teste com grafo roteirizado e ambientes isolados em tmp_path."""
    monkeypatch.setenv("TERMINAL_AUDIT_LOG", str(tmp_path / "audit.log"))
    monkeypatch.setenv("FILE_TOOLS_ROOT", str(tmp_path / "proj"))
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(tmp_path / "ws"))
    (tmp_path / "proj").mkdir(exist_ok=True)
    model = ScriptedChatModel(responses=responses)
    graph = build_graph(
        model=model,
        tools=tools if tools is not None else [],
        settings=_settings(),
        router_model=AgentRouterModel(),
    )
    return TestClient(create_app(graph=graph, web_dist=web_dist))


def _sse_events(client: TestClient, method: str, url: str, **kwargs) -> list[tuple[str, dict]]:
    """Consome um stream SSE e devolve [(evento, dados), ...]."""
    events: list[tuple[str, dict]] = []
    with client.stream(method, url, **kwargs) as response:
        assert response.status_code == 200
        current_event: str | None = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                current_event = line[len("event: "):]
            elif line.startswith("data: ") and current_event is not None:
                events.append((current_event, json.loads(line[len("data: "):])))
                current_event = None
    return events


def _new_thread(client: TestClient) -> str:
    return client.post("/api/threads").json()["id"]


# --------------------------------------------------------------------------
# Threads e estáticos
# --------------------------------------------------------------------------


def test_create_list_and_history(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = _client(monkeypatch, tmp_path, [AIMessage(content="ok")])

    thread_id = _new_thread(client)

    listing = client.get("/api/threads").json()
    assert any(t["id"] == thread_id and "created_at" in t for t in listing["threads"])

    history = client.get(f"/api/threads/{thread_id}/messages").json()
    assert history["messages"] == []
    assert history["pending_approval"] is None


def test_unknown_thread_404(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = _client(monkeypatch, tmp_path, [AIMessage(content="ok")])

    assert client.get("/api/threads/nao-existe/messages").status_code == 404
    assert client.post("/api/threads/nao-existe/messages", json={"message": "oi"}).status_code == 404
    assert client.post("/api/threads/nao-existe/approval", json={"approved": True}).status_code == 404


def test_root_without_build(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # hermético: aponta para um dist inexistente (o web/dist real pode existir após build)
    client = _client(monkeypatch, tmp_path, [AIMessage(content="ok")], web_dist=tmp_path / "dist-nao-existe")

    response = client.get("/")

    assert response.status_code == 503
    assert "npm run build" in response.json()["detail"]


def test_root_serves_built_frontend(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>frontend ok</html>", encoding="utf-8")

    client = _client(monkeypatch, tmp_path, [AIMessage(content="ok")], web_dist=dist)

    response = client.get("/")
    assert response.status_code == 200
    assert "frontend ok" in response.text


# --------------------------------------------------------------------------
# Chat SSE
# --------------------------------------------------------------------------


def test_chat_streams_tokens_and_done(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = _client(monkeypatch, tmp_path, [AIMessage(content="Olá mundo!")])
    thread_id = _new_thread(client)

    events = _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "oi"})

    kinds = [event for event, _ in events]
    assert "token" in kinds
    assert kinds[-1] == "done"
    assert events[-1][1]["text"] == "Olá mundo!"

    history = client.get(f"/api/threads/{thread_id}/messages").json()
    roles = [m["role"] for m in history["messages"]]
    assert "human" in roles and "ai" in roles


def test_chat_reasoning_event_separate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = _client(
        monkeypatch,
        tmp_path,
        [AIMessage(content="resposta", additional_kwargs={"reasoning_content": "pensando"})],
    )
    thread_id = _new_thread(client)

    events = _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "oi"})

    reasoning = [data for event, data in events if event == "reasoning"]
    assert reasoning == [{"text": "pensando"}]
    tokens = "".join(data["text"] for event, data in events if event == "token")
    assert tokens == "resposta"


def test_chat_tool_events(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(terminal_module, "_execute", lambda command, timeout: (0, "listado\n"))
    client = _client(
        monkeypatch,
        tmp_path,
        [
            AIMessage(
                content="",
                tool_calls=[{"name": "run_terminal", "args": {"command": "dir"}, "id": "c1", "type": "tool_call"}],
            ),
            AIMessage(content="feito."),
        ],
        tools=[run_terminal],
    )
    thread_id = _new_thread(client)

    # consome até o approval (turno pausa); eventos de tool já vieram antes
    events = _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "liste"})

    starts = [d for e, d in events if e == "tool" and d.get("status") == "start"]
    assert any(s["name"] == "run_terminal" for s in starts)
    assert [e for e, _ in events][-1] == "approval"


def test_chat_model_error_emits_error_event(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = _client(monkeypatch, tmp_path, [])  # sem respostas -> IndexError no modelo
    thread_id = _new_thread(client)

    events = _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "oi"})

    kinds = [event for event, _ in events]
    assert "error" in kinds
    assert "done" not in kinds
    error_message = next(d["message"] for e, d in events if e == "error")
    assert "IndexError" in error_message


# --------------------------------------------------------------------------
# Aprovação HITL via API
# --------------------------------------------------------------------------


def test_terminal_approval_roundtrip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    executed: list[str] = []
    monkeypatch.setattr(
        terminal_module,
        "_execute",
        lambda command, timeout: (executed.append(command), (0, "listado\n"))[1],
    )
    client = _client(
        monkeypatch,
        tmp_path,
        [
            AIMessage(
                content="",
                tool_calls=[{"name": "run_terminal", "args": {"command": "dir"}, "id": "c1", "type": "tool_call"}],
            ),
            AIMessage(content="feito."),
        ],
        tools=[run_terminal],
    )
    thread_id = _new_thread(client)

    events = _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "liste"})
    approval = next(d for e, d in events if e == "approval")
    assert approval["type"] == "terminal_approval"
    assert approval["command"] == "dir"
    assert executed == []  # nada executado antes da decisão

    # chat novo com aprovação pendente -> 409
    assert client.post(f"/api/threads/{thread_id}/messages", json={"message": "mais uma"}).status_code == 409

    resumed = _sse_events(client, "POST", f"/api/threads/{thread_id}/approval", json={"approved": True})

    assert executed == ["dir"]
    kinds = [event for event, _ in resumed]
    assert kinds[-1] == "done"
    assert resumed[-1][1]["text"] == "feito."

    # sem pendência -> 409
    assert client.post(f"/api/threads/{thread_id}/approval", json={"approved": True}).status_code == 409


def test_terminal_approval_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    executed: list[str] = []
    monkeypatch.setattr(
        terminal_module,
        "_execute",
        lambda command, timeout: (executed.append(command), (0, "x"))[1],
    )
    client = _client(
        monkeypatch,
        tmp_path,
        [
            AIMessage(
                content="",
                tool_calls=[{"name": "run_terminal", "args": {"command": "del /q *"}, "id": "c1", "type": "tool_call"}],
            ),
            AIMessage(content="entendido, não executo."),
        ],
        tools=[run_terminal],
    )
    thread_id = _new_thread(client)

    _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "apague tudo"})
    resumed = _sse_events(client, "POST", f"/api/threads/{thread_id}/approval", json={"approved": False})

    assert executed == []
    assert [e for e, _ in resumed][-1] == "done"


def test_file_approval_writes_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = _client(
        monkeypatch,
        tmp_path,
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "write_file",
                        "args": {"path": "nota.txt", "content": "anotado"},
                        "id": "c1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="anotei."),
        ],
        tools=[write_file],
    )
    thread_id = _new_thread(client)

    events = _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "anote"})
    approval = next(d for e, d in events if e == "approval")
    assert approval["type"] == "file_approval"
    assert approval["operation"] == "write"
    assert approval["path"] == "nota.txt"  # relativo à raiz do projeto (FILE_TOOLS_ROOT)
    assert "preview" in approval
    assert not (tmp_path / "proj" / "nota.txt").exists()

    # histórico expõe a pendência (UI recarrega e reabre o modal)
    history = client.get(f"/api/threads/{thread_id}/messages").json()
    assert history["pending_approval"]["type"] == "file_approval"

    resumed = _sse_events(client, "POST", f"/api/threads/{thread_id}/approval", json={"approved": True})

    assert [e for e, _ in resumed][-1] == "done"
    assert (tmp_path / "proj" / "nota.txt").read_text(encoding="utf-8") == "anotado"


def test_file_approval_rejected_no_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = _client(
        monkeypatch,
        tmp_path,
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "write_file",
                        "args": {"path": "nota.txt", "content": "anotado"},
                        "id": "c1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="sem anotar."),
        ],
        tools=[write_file],
    )
    thread_id = _new_thread(client)

    _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "anote"})
    resumed = _sse_events(client, "POST", f"/api/threads/{thread_id}/approval", json={"approved": False})

    assert [e for e, _ in resumed][-1] == "done"
    assert not (tmp_path / "proj" / "nota.txt").exists()


# --------------------------------------------------------------------------
# Observabilidade: grafo, eventos de execução e trace (web-observability)
# --------------------------------------------------------------------------


def test_graph_endpoint(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # tools=[run_terminal] para o grafo ter o nó `tools` (sem tools o grafo é agent→END)
    client = _client(monkeypatch, tmp_path, [AIMessage(content="ok")], tools=[run_terminal])

    data = client.get("/api/graph").json()

    node_ids = {n["id"] for n in data["nodes"]}
    assert {"agent", "tools", "__start__", "__end__"} <= node_ids
    assert "orchestrator_run" in node_ids
    assert "validation_run" in node_ids
    assert all({"id", "name"} <= set(n) for n in data["nodes"])
    assert any(e["conditional"] for e in data["edges"])  # condicional do ReAct
    assert all({"source", "target", "conditional"} <= set(e) for e in data["edges"])


def test_step_events_during_turn(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = _client(monkeypatch, tmp_path, [AIMessage(content="ok")])
    thread_id = _new_thread(client)

    events = _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "oi"})

    steps = [d for e, d in events if e == "step"]
    assert any(s["node"] == "agent" and s["status"] == "start" for s in steps)
    assert any(s["node"] == "agent" and s["status"] == "complete" for s in steps)
    assert [e for e, _ in events][-1] == "done"  # eventos legados preservados


def test_tool_events_with_previews(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(terminal_module, "_execute", lambda command, timeout: (0, "listado\n"))
    client = _client(
        monkeypatch,
        tmp_path,
        [
            AIMessage(
                content="",
                tool_calls=[{"name": "run_terminal", "args": {"command": "dir"}, "id": "c1", "type": "tool_call"}],
            ),
            AIMessage(content="feito."),
        ],
        tools=[run_terminal],
    )
    thread_id = _new_thread(client)

    events = _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "liste"})
    start = next(d for e, d in events if e == "tool" and d.get("status") == "start")
    assert start["name"] == "run_terminal"
    assert "dir" in start["input_preview"]

    resumed = _sse_events(client, "POST", f"/api/threads/{thread_id}/approval", json={"approved": True})
    end = next(d for e, d in resumed if e == "tool" and d.get("status") == "end")
    assert end["name"] == "run_terminal"
    assert "listado" in end["output_preview"]


def test_trace_endpoint_after_tool_turn(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(terminal_module, "_execute", lambda command, timeout: (0, "listado\n"))
    client = _client(
        monkeypatch,
        tmp_path,
        [
            AIMessage(
                content="",
                tool_calls=[{"name": "run_terminal", "args": {"command": "dir"}, "id": "c1", "type": "tool_call"}],
            ),
            AIMessage(content="feito."),
        ],
        tools=[run_terminal],
    )
    thread_id = _new_thread(client)

    _sse_events(client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "liste"})
    _sse_events(client, "POST", f"/api/threads/{thread_id}/approval", json={"approved": True})

    steps = client.get(f"/api/threads/{thread_id}/trace").json()["steps"]

    types = [s["type"] for s in steps]
    assert "step" in types and "tool" in types
    tool_start = next(s for s in steps if s["type"] == "tool" and s.get("status") == "start")
    assert tool_start["name"] == "run_terminal"
    assert all("seq" in s and "ts" in s for s in steps)
    seqs = [s["seq"] for s in steps]
    assert seqs == sorted(seqs)


def test_trace_unknown_thread_404(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = _client(monkeypatch, tmp_path, [AIMessage(content="ok")])

    assert client.get("/api/threads/nao-existe/trace").status_code == 404


def test_trace_store_is_bounded() -> None:
    store = TraceStore(maxlen=2)
    for i in range(5):
        store.record("t", "step", {"node": f"n{i}"})

    steps = store.get("t")

    assert len(steps) == 2
    assert [s["node"] for s in steps] == ["n3", "n4"]
    assert [s["seq"] for s in steps] == [4, 5]


# --------------------------------------------------------------------------
# Decisão do router no stream/trace (task-router)
# --------------------------------------------------------------------------


def test_step_event_carries_route(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = _client(monkeypatch, tmp_path, [AIMessage(content="ok")])
    thread_id = _new_thread(client)

    events = _sse_events(
        client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "oi"}
    )

    router_steps = [d for e, d in events if e == "step" and d.get("node") == "router"]
    assert router_steps and router_steps[0].get("route") == "agent"

    trace = client.get(f"/api/threads/{thread_id}/trace").json()["steps"]
    assert any(
        s["type"] == "step" and s.get("node") == "router" and s.get("route") == "agent"
        for s in trace
    )


def test_step_event_carries_route_reason_in_stream_and_trace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client = _client(monkeypatch, tmp_path, [AIMessage(content="ok")])
    thread_id = _new_thread(client)

    events = _sse_events(
        client,
        "POST",
        f"/api/threads/{thread_id}/messages",
        json={"message": "calcule 2 + 2"},
    )

    router_steps = [
        d
        for e, d in events
        if e == "step" and d.get("node") == "router" and d.get("status") == "complete"
    ]
    assert router_steps and router_steps[0]["route"] == "agent"
    assert router_steps[0]["reason"] == "router de teste"

    trace = client.get(f"/api/threads/{thread_id}/trace").json()["steps"]
    trace_router = [
        s
        for s in trace
        if s["type"] == "step"
        and s.get("node") == "router"
        and s.get("status") == "complete"
    ]
    assert trace_router and trace_router[0]["route"] == "agent"
    assert trace_router[0]["reason"] == "router de teste"


def test_step_event_omits_reason_on_trivial_shortcut(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client = _client(monkeypatch, tmp_path, [AIMessage(content="olá!")])
    thread_id = _new_thread(client)

    events = _sse_events(
        client, "POST", f"/api/threads/{thread_id}/messages", json={"message": "oi"}
    )

    router_steps = [d for e, d in events if e == "step" and d.get("node") == "router"]
    assert router_steps and router_steps[0]["route"] == "agent"
    assert all("reason" not in d for d in router_steps)

    trace = client.get(f"/api/threads/{thread_id}/trace").json()["steps"]
    trace_router = [s for s in trace if s["type"] == "step" and s.get("node") == "router"]
    assert trace_router and all("reason" not in s for s in trace_router)


def test_triage_routes_to_orchestrator_with_reason_in_stream_and_trace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mensagem composta sem palavras-chave: triagem LLM roteia e explica a rota."""
    plan = json.dumps(
        {
            "subtasks": [
                {
                    "id": "t1",
                    "role": "pesquisador",
                    "objective": "Levantar precos atuais",
                    "depends_on": [],
                }
            ]
        }
    )
    router_model = ScriptedChatModel(
        responses=[
            AIMessage(
                content='{"route":"orchestrator","reason":"combina pesquisa web e calculo"}'
            )
        ]
    )
    research_model = ScriptedChatModel(
        responses=[
            AIMessage(content=plan),
            AIMessage(content="Resumo do worker."),
            AIMessage(content="# Relatorio\n\nResposta final [t1]."),
        ]
    )
    graph = build_graph(
        model=ScriptedChatModel(responses=[]),
        tools=[],
        settings=_settings(),
        router_model=router_model,
        research_model=research_model,
    )
    client = TestClient(create_app(graph=graph, web_dist=tmp_path / "dist"))
    thread_id = _new_thread(client)

    events = _sse_events(
        client,
        "POST",
        f"/api/threads/{thread_id}/messages",
        json={"message": "levante os precos atuais e calcule o custo total em 12 meses"},
    )

    router_steps = [
        d
        for e, d in events
        if e == "step" and d.get("node") == "router" and d.get("status") == "complete"
    ]
    assert [(d["route"], d["reason"]) for d in router_steps] == [
        ("orchestrator", "combina pesquisa web e calculo")
    ]
    assert events[-1][0] == "done"
    assert "Resposta final [t1]" in events[-1][1]["text"]

    trace = client.get(f"/api/threads/{thread_id}/trace").json()["steps"]
    trace_router = [
        s
        for s in trace
        if s["type"] == "step"
        and s.get("node") == "router"
        and s.get("status") == "complete"
    ]
    assert [(s["route"], s["reason"]) for s in trace_router] == [
        ("orchestrator", "combina pesquisa web e calculo")
    ]


# --------------------------------------------------------------------------
# Orquestração: eventos subtask no SSE e no trace (orquestrador-supervisor)
# --------------------------------------------------------------------------


def test_subtask_events_stream_and_trace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    plan = json.dumps(
        {
            "subtasks": [
                {
                    "id": "t1",
                    "role": "pesquisador",
                    "objective": "Pesquisar X",
                    "depends_on": [],
                }
            ]
        }
    )
    router_model = ScriptedChatModel(responses=[AIMessage(content="orchestrate")])
    research_model = ScriptedChatModel(
        responses=[
            AIMessage(content=plan),
            AIMessage(content="Resumo do worker."),
            AIMessage(content="# Relatorio\n\nResposta final [t1]."),
        ]
    )
    graph = build_graph(
        model=ScriptedChatModel(responses=[]),
        tools=[],
        settings=_settings(),
        router_model=router_model,
        research_model=research_model,
    )
    client = TestClient(create_app(graph=graph, web_dist=tmp_path / "dist"))
    thread_id = _new_thread(client)

    events = _sse_events(
        client,
        "POST",
        f"/api/threads/{thread_id}/messages",
        json={"message": "compare X e Y em etapas"},
    )

    subtasks = [d for e, d in events if e == "subtask"]
    assert [(d["id"], d["status"]) for d in subtasks] == [
        ("t1", "planned"),
        ("t1", "start"),
        ("t1", "complete"),
    ]
    assert all("type" not in d for d in subtasks)  # tipo vira o nome do evento SSE
    assert subtasks[0]["role"] == "pesquisador"
    assert subtasks[0]["objective"] == "Pesquisar X"
    assert subtasks[0]["depends_on"] == []
    assert subtasks[-1]["preview"] == "Resumo do worker."

    # eventos legados preservados; tokens do worker não vazam para o chat
    assert [e for e, _ in events if e == "token"] == []
    assert events[-1][0] == "done"
    assert "Resposta final [t1]" in events[-1][1]["text"]

    trace = client.get(f"/api/threads/{thread_id}/trace").json()["steps"]
    subtask_steps = [s for s in trace if s["type"] == "subtask"]
    assert [(s["id"], s["status"]) for s in subtask_steps] == [
        ("t1", "planned"),
        ("t1", "start"),
        ("t1", "complete"),
    ]
    assert all("seq" in s and "ts" in s for s in subtask_steps)


# --------------------------------------------------------------------------
# Validação em worktrees: eventos validation e approval validation_approval
# --------------------------------------------------------------------------


def _init_validation_repo(tmp_path: Path) -> dict[str, str]:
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
    base_sha = git("rev-parse", "HEAD")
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
    feature_sha = git("rev-parse", "HEAD")
    git("checkout", "main")
    return {
        "repo": str(repo),
        "base_sha": base_sha,
        "feature_sha": feature_sha,
    }


def _validation_client(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    repo_info: dict[str, str],
) -> tuple[TestClient, Settings]:
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(tmp_path / "ws"))
    audit_log = tmp_path / "audit.log"
    settings = replace(
        _settings(),
        file_tools_root=repo_info["repo"],
        validation_worktree_root=str(tmp_path / "worktrees"),
        validation_max_parallel=1,
        terminal_audit_log=str(audit_log),
        sandbox_workspace_root=str(tmp_path / "ws"),
    )
    router_model = ScriptedChatModel(
        responses=[
            AIMessage(content='{"route":"validation","reason":"valida branch"}'),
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
        ]
    )
    validation_model = ScriptedChatModel(
        responses=[
            AIMessage(
                content=json.dumps(
                    {
                        "checks": [
                            {
                                "id": "C1",
                                "command": "echo validation-server-ok",
                                "requirements": ["R1"],
                                "rationale": "smoke da validação",
                            }
                        ]
                    }
                )
            ),
            AIMessage(
                content=json.dumps(
                    {
                        "requirement_id": "R1",
                        "assessment": "supported",
                        "evidence": [
                            {
                                "path": "src/app.py",
                                "line": 2,
                                "detail": "implementa soma",
                            }
                        ],
                        "summary": "requisito atendido",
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
    # router_model recebe a triagem e o intake? Não: intake usa o modelo do
    # subgrafo (research_model). Mantemos o intake no validation_model abaixo.
    router_model = ScriptedChatModel(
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
            *validation_model.responses,
        ]
    )
    graph = build_graph(
        model=ScriptedChatModel(responses=[]),
        tools=[],
        settings=settings,
        router_model=router_model,
        research_model=validation_model,
    )
    client = TestClient(
        create_app(graph=graph, settings=settings, web_dist=tmp_path / "dist")
    )
    return client, settings


def test_validation_approval_sse_409_roundtrip_report_and_trace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo_info = _init_validation_repo(tmp_path)
    client, settings = _validation_client(monkeypatch, tmp_path, repo_info)
    thread_id = _new_thread(client)

    events = _sse_events(
        client,
        "POST",
        f"/api/threads/{thread_id}/messages",
        json={"message": "valide a branch feature/x contra a change foo"},
    )
    kinds = [event for event, _ in events]
    assert kinds[-1] == "approval"

    validation_events = [data for event, data in events if event == "validation"]
    assert validation_events
    assert all("type" not in data for data in validation_events)
    stages = [(data["stage"], data["status"]) for data in validation_events]
    assert ("target", "resolved") in stages
    assert ("worktree", "ready") in stages
    assert ("requirements", "complete") in stages
    assert ("checks", "proposed") in stages
    assert all(data["stage"] not in {"inspect", "challenge", "check"} for data in validation_events)

    approval = next(data for event, data in events if event == "approval")
    assert approval["type"] == "validation_approval"
    assert approval["commit"] == repo_info["feature_sha"]
    assert approval["base"] == repo_info["base_sha"]
    assert approval["commands"] == [
        {
            "id": "C1",
            "command": "echo validation-server-ok",
            "requirements": ["R1"],
            "rationale": "smoke da validação",
        }
    ]

    # sem vazamento de tokens/tools/steps internos dos papéis
    assert "token" not in kinds and "tool" not in kinds and "subtask" not in kinds
    root_steps = [data for event, data in events if event == "step"]
    assert all(data.get("node") in {"router", "validation_run"} for data in root_steps)

    # histórico expõe a pendência e bloqueia novo chat (409)
    history = client.get(f"/api/threads/{thread_id}/messages").json()
    pending = history["pending_approval"]
    assert pending["type"] == "validation_approval"
    assert pending["commit"] == repo_info["feature_sha"]
    assert client.post(
        f"/api/threads/{thread_id}/messages", json={"message": "mais uma"}
    ).status_code == 409
    assert not Path(settings.terminal_audit_log).exists()

    resumed = _sse_events(
        client,
        "POST",
        f"/api/threads/{thread_id}/approval",
        json={"approved": True},
    )
    resumed_kinds = [event for event, _ in resumed]
    assert resumed_kinds[-1] == "done"
    assert "token" not in resumed_kinds and "tool" not in resumed_kinds
    resumed_validation = [data for event, data in resumed if event == "validation"]
    resumed_stages = [(data["stage"], data["status"]) for data in resumed_validation]
    assert ("checks", "approved") in resumed_stages
    assert ("check", "passed") in resumed_stages
    assert ("inspect", "complete") in resumed_stages
    assert ("challenge", "complete") in resumed_stages
    assert ("verdict", "outcome") in resumed_stages
    assert ("cleanup", "complete") in resumed_stages
    assert ("report", "complete") in resumed_stages
    assert all("type" not in data for data in resumed_validation)
    assert any(
        data.get("stage") == "verdict" and data.get("outcome") == "aprovado"
        for data in resumed_validation
    )

    report_text = resumed[-1][1]["text"]
    assert "# Relatório de validação" in report_text
    assert "**Veredito global: `aprovado`**" in report_text
    assert "validation-server-ok" in report_text
    assert "src/app.py:2" in report_text

    # comando executado no worktree e auditado com surface validation/run_id
    entries = [
        json.loads(line)
        for line in Path(settings.terminal_audit_log)
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert len(entries) == 1
    assert entries[0]["surface"] == "validation"
    assert entries[0]["run_id"]
    assert entries[0]["result"] == 0
    assert not list((tmp_path / "worktrees").glob("validation-*"))

    # histórico: única resposta final com o relatório, sem pendência
    history = client.get(f"/api/threads/{thread_id}/messages").json()
    assert history["pending_approval"] is None
    assert [m["role"] for m in history["messages"]] == ["human", "ai"]
    assert "# Relatório de validação" in history["messages"][-1]["content"]

    # trace registra validation, approval e steps sem nodes internos dos papéis
    trace = client.get(f"/api/threads/{thread_id}/trace").json()["steps"]
    trace_types = [step["type"] for step in trace]
    assert "validation" in trace_types and "approval" in trace_types
    trace_validation = [step for step in trace if step["type"] == "validation"]
    assert any(
        step.get("stage") == "check" and step.get("check_id") == "C1"
        for step in trace_validation
    )
    assert any(
        step.get("type") == "approval"
        and step.get("payload", {}).get("type") == "validation_approval"
        for step in trace
    )
    assert not any(
        step["type"] == "step"
        and step.get("node") in {"inspetor", "adversario", "judge"}
        for step in trace
    )
    assert [step["seq"] for step in trace] == sorted(step["seq"] for step in trace)
    # sem pendência após conclusão -> 409
    assert (
        client.post(
            f"/api/threads/{thread_id}/approval", json={"approved": True}
        ).status_code
        == 409
    )


def test_validation_approval_rejected_does_not_execute(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo_info = _init_validation_repo(tmp_path)
    client, settings = _validation_client(monkeypatch, tmp_path, repo_info)
    thread_id = _new_thread(client)

    events = _sse_events(
        client,
        "POST",
        f"/api/threads/{thread_id}/messages",
        json={"message": "valide a branch feature/x contra a change foo"},
    )
    assert events[-1][0] == "approval"

    resumed = _sse_events(
        client,
        "POST",
        f"/api/threads/{thread_id}/approval",
        json={"approved": False},
    )
    assert resumed[-1][0] == "done"
    report_text = resumed[-1][1]["text"]
    assert "**Veredito global: `inconclusivo`**" in report_text
    assert "rejected" in report_text
    rejected = [data for event, data in resumed if event == "validation"]
    assert any(data.get("status") == "rejected" for data in rejected)
    assert any(
        data.get("stage") == "check" and data.get("check_id") == "C1"
        for data in rejected
    )
    assert not Path(settings.terminal_audit_log).exists()
    assert not list((tmp_path / "worktrees").glob("validation-*"))
    trace = client.get(f"/api/threads/{thread_id}/trace").json()["steps"]
    assert any(
        step.get("type") == "validation" and step.get("status") == "rejected"
        for step in trace
    )