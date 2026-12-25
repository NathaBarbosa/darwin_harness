"""Testes do servidor FastAPI (web-api): threads, chat SSE e aprovação HITL."""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

import json
from pathlib import Path
from typing import Any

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

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ANN202
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN202
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])


class AgentRouterModel(BaseChatModel):
    """Router falso: toda triagem decide ``agent`` sem consumir o modelo do agente."""

    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "agent-router"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001, ANN202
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