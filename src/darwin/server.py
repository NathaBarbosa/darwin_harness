"""Servidor FastAPI: interface HTTP do agente Darwin (capability web-api).

Expõe o mesmo grafo ReAct do CLI:

- ``POST /api/threads`` / ``GET /api/threads`` / ``GET /api/threads/{id}/messages``;
- ``POST /api/threads/{id}/messages`` - chat com **streaming SSE**
  (eventos ``token``, ``reasoning``, ``tool``, ``subtask``, ``validation``,
  ``step``, ``approval``, ``done``, ``error``);
- ``POST /api/threads/{id}/approval`` — retomada de turno HITL
  (``Command(resume=...)``), 409 quando não há interrupt pendente;
- ``/`` — frontend buildado (``web/dist``) quando existir.

O grafo é consumido com ``subgraphs=True`` (``messages``/``updates``/
``custom``): eventos do grafo principal têm namespace vazio e preservam o
comportamento existente; de subgrafos aninhados somente eventos custom
``type="validation"`` são reemitidos como SSE ``validation`` (sem ``type``)
e registrados no trace — tokens/updates internos não vazam para o chat.

Uso local single-user: bind em ``127.0.0.1`` (porta ``DARWIN_WEB_PORT``,
padrão 8000), sem auth; threads efêmeras (InMemorySaver morre com o
processo). SSE artesanal: ``StreamingResponse`` + ponte thread/queue sobre
``graph.stream`` (síncrono) — sem ``sse-starlette``.
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import threading
import uuid
from collections import deque
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from pydantic import BaseModel

from .cli import extract_text
from .config import Settings, get_settings
from .graph import build_graph
from .validation import validation_recursion_limit

APPROVAL_TYPES = {"terminal_approval", "file_approval", "validation_approval"}
DEFAULT_WEB_PORT = 8000
VITE_DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]
TRACE_MAX_STEPS = 500
PREVIEW_CHARS = 500


class ChatRequest(BaseModel):
    message: str


class ApprovalRequest(BaseModel):
    approved: bool


def _sse(event: str, data: dict[str, Any]) -> str:
    """Um evento SSE (``event:`` + ``data:`` JSON)."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _pending_approvals(state: Any) -> list[dict]:
    """Payloads de interrupt de aprovação pendentes no estado (se houver)."""
    interrupts = tuple(getattr(state, "interrupts", ()) or ())
    return [
        item.value
        for item in interrupts
        if isinstance(getattr(item, "value", None), dict) and item.value.get("type") in APPROVAL_TYPES
    ]


def _serialize_message(message: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "role": getattr(message, "type", "unknown"),
        "content": extract_text(message),
    }
    name = getattr(message, "name", None)
    if name:
        payload["name"] = name
    return payload


class ThreadStore:
    """Registro em memória de threads (MVP: efêmero, por processo)."""

    def __init__(self) -> None:
        self._threads: dict[str, str] = {}  # id -> created_at (ISO-8601 UTC)

    def create(self) -> str:
        thread_id = str(uuid.uuid4())
        self._threads[thread_id] = datetime.now(UTC).isoformat(timespec="seconds")
        return thread_id

    def list(self) -> list[dict[str, str]]:
        return [{"id": tid, "created_at": created} for tid, created in self._threads.items()]

    def has(self, thread_id: str) -> bool:
        return thread_id in self._threads


def _preview(value: Any, limit: int = PREVIEW_CHARS) -> str:
    """Preview truncado de um valor (string ou serializável) para eventos/trace."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if len(text) > limit:
        return text[:limit] + "…"
    return text


class TraceStore:
    """Trace de execução por thread (em memória; deque acotada por thread).

    Sob estouro do limite, os passos mais antigos são descartados e o
    registro segue funcionando (spec "Log acotado").
    """

    def __init__(self, maxlen: int = TRACE_MAX_STEPS) -> None:
        self._traces: dict[str, deque] = {}
        self._counters: dict[str, int] = {}
        self._maxlen = maxlen

    def record(self, thread_id: str, event: str, data: dict) -> None:
        trace = self._traces.setdefault(thread_id, deque(maxlen=self._maxlen))
        seq = self._counters[thread_id] = self._counters.get(thread_id, 0) + 1
        trace.append(
            {
                "seq": seq,
                "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
                "type": event,
                **data,
            }
        )

    def get(self, thread_id: str) -> list[dict]:
        return list(self._traces.get(thread_id, ()))


def _consume_stream(graph: Any, payload: Any, config: dict, out: queue.Queue[tuple[str, dict]]) -> None:
    """Consome o grafo em multi-modo (``messages`` + ``updates`` + ``custom``) na fila.

    Roda em thread de fundo:

    - ``messages``: tokens/reasoning do nó ``agent`` e ``step`` (start) em
      transições de nó (deduplicado por visita);
    - ``updates``: deltas de superpasso → ``step`` (complete; o do router leva
      ``route`` e, quando houver, o ``reason`` da triagem), ``tool`` start
      (com preview dos argumentos) e ``tool`` end (com preview do resultado,
      casado por ``tool_call_id``);
    - ``custom``: eventos ``subtask`` do orquestrador (``type=subtask``) são
      reenviados sem a chave ``type``; eventos custom ``type=validation`` de
      subgrafos aninhados viram evento SSE ``validation`` (também sem
      ``type``); outros eventos custom são ignorados;
    - namespace não vazio (subgrafo): somente ``custom`` com
      ``type="validation"`` é processado; ``messages``/``updates``/outros
      custom de dentro do subgrafo são ignorados para não vazar tokens, tools
      ou steps internos dos papéis;
    - exceções viram evento ``error`` (o stream encerra limpo, sem traceback
      nu); falhas de captura de metadados nunca derrubam o stream.
    """
    current_node: str | None = None
    call_names: dict[str, str] = {}  # tool_call_id -> name (casa start/end)
    try:
        for namespace, mode, chunk in graph.stream(
            payload,
            config=config,
            stream_mode=["messages", "updates", "custom"],
            subgraphs=True,
        ):
            if namespace:
                if (
                    mode == "custom"
                    and isinstance(chunk, dict)
                    and chunk.get("type") == "validation"
                ):
                    validation_data = {
                        key: value for key, value in chunk.items() if key != "type"
                    }
                    out.put(("validation", validation_data))
                continue
            if mode == "messages":
                message, metadata = chunk
                node = metadata.get("langgraph_node")
                if node and node != current_node:
                    current_node = node
                    out.put(("step", {"node": node, "status": "start"}))
                if node == "agent":
                    reasoning = (getattr(message, "additional_kwargs", None) or {}).get("reasoning_content")
                    if reasoning:
                        out.put(("reasoning", {"text": reasoning}))
                    text = getattr(message, "text", None)
                    if not isinstance(text, str):
                        content = getattr(message, "content", "")
                        text = content if isinstance(content, str) else ""
                    if text:
                        out.put(("token", {"text": text}))
            elif mode == "updates":
                for node_name, delta in (chunk or {}).items():
                    if node_name == "__interrupt__":
                        # interrupts chegam como chunk especial no multi-modo;
                        # a decisão de aprovação é tratada pós-stream via estado
                        continue
                    if not isinstance(delta, dict):
                        continue
                    step_data: dict = {"node": node_name, "status": "complete"}
                    route = delta.get("route")
                    if isinstance(route, str) and route:
                        step_data["route"] = route  # decisão do router (task-router)
                    reason = delta.get("route_reason")
                    if isinstance(reason, str) and reason:
                        step_data["reason"] = reason  # motivo da triagem (opcional)
                    out.put(("step", step_data))
                    for message in delta.get("messages") or []:
                        for call in getattr(message, "tool_calls", None) or []:
                            call_id = str(call.get("id") or call.get("name") or "")
                            name = str(call.get("name", ""))
                            if call_id:
                                call_names[call_id] = name
                            out.put(
                                (
                                    "tool",
                                    {
                                        "status": "start",
                                        "name": name,
                                        "call_id": call_id,
                                        "input_preview": _preview(call.get("args") or {}),
                                    },
                                )
                            )
                        if getattr(message, "type", "") == "tool":
                            call_id = str(getattr(message, "tool_call_id", "") or "")
                            name = call_names.pop(call_id, str(getattr(message, "name", "") or ""))
                            out.put(
                                (
                                    "tool",
                                    {
                                        "status": "end",
                                        "name": name,
                                        "call_id": call_id,
                                        "output_preview": _preview(getattr(message, "content", "")),
                                    },
                                )
                            )
            elif (
                mode == "custom"
                and isinstance(chunk, dict)
                and chunk.get("type") == "subtask"
            ):
                subtask_data = {k: v for k, v in chunk.items() if k != "type"}
                out.put(("subtask", subtask_data))
    except Exception as exc:  # falha de modelo/infra: error event, stream limpo
        out.put(("error", {"message": f"{type(exc).__name__}: {exc}"}))
    finally:
        out.put(("__end__", {}))


async def _event_stream(
    graph: Any,
    config: dict,
    payload: Any,
    trace: TraceStore | None = None,
    thread_id: str | None = None,
) -> AsyncIterator[str]:
    """Ponte sync→async: drena a fila do consumidor e formata eventos SSE.

    Ao fim: erro observado encerra sem ``done``; interrupt de aprovação
    pendente vira evento ``approval``; caso contrário, ``done`` com o texto
    final (última mensagem do estado). Com ``trace``/``thread_id``, os
    eventos ``step``/``tool``/``approval`` são registrados no trace da
    thread (mesmo ponto da emissão SSE).
    """
    out: queue.Queue = queue.Queue()
    worker = threading.Thread(target=_consume_stream, args=(graph, payload, config, out), daemon=True)
    worker.start()

    def _record(event: str, data: dict) -> None:
        if trace is not None and thread_id is not None and event in {
            "step",
            "tool",
            "approval",
            "subtask",
            "validation",
        }:
            trace.record(thread_id, event, data)

    saw_error = False
    while True:
        try:
            event, data = out.get_nowait()
        except queue.Empty:
            if not worker.is_alive():
                break
            await asyncio.sleep(0.05)
            continue
        if event == "__end__":
            break
        if event == "error":
            saw_error = True
        _record(event, data)
        yield _sse(event, data)

    if saw_error:
        return
    state = graph.get_state(config)
    approvals = _pending_approvals(state)
    if approvals:
        # payload aninhado: o campo `type` do interrupt (terminal/file_approval)
        # não pode sobrescrever o `type` do registro de trace ("approval")
        _record("approval", {"payload": approvals[0]})
        yield _sse("approval", approvals[0])
    else:
        messages = state.values.get("messages", []) if state.values else []
        final = extract_text(messages[-1]) if messages else ""
        yield _sse("done", {"text": final})


def create_app(graph: Any = None, settings: Settings | None = None, web_dist: Path | None = None) -> FastAPI:
    """Monta o app FastAPI.

    Sem ``graph``, compila o grafo real (:func:`build_graph` com
    ``InMemorySaver``); testes injetam grafo com modelo roteirizado.
    ``web_dist`` sobrescreve o diretório do frontend buildado.
    """
    settings = settings or get_settings()
    if graph is None:
        graph = build_graph(settings=settings)
    store = ThreadStore()
    trace_store = TraceStore()

    app = FastAPI(
        title="Darwin",
        version="0.1.0",
        description="Interface web do copiloto Darwin (uso local, single-user).",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=VITE_DEV_ORIGINS,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _config(thread_id: str) -> dict:
        return {
            "configurable": {"thread_id": thread_id},
            "recursion_limit": validation_recursion_limit(settings),
        }

    def _require_thread(thread_id: str) -> None:
        if not store.has(thread_id):
            raise HTTPException(status_code=404, detail="thread não encontrada")

    @app.get("/api/graph")
    def get_graph_structure() -> dict:
        """Estrutura do grafo compilado (nós/arestas) para visualização na UI."""
        graph_data = graph.get_graph()
        nodes = [{"id": n.id, "name": str(getattr(n, "name", "") or n.id)} for n in graph_data.nodes.values()]
        edges = [
            {"source": e.source, "target": e.target, "conditional": bool(getattr(e, "conditional", False))}
            for e in graph_data.edges
        ]
        return {"nodes": nodes, "edges": edges}

    @app.post("/api/threads")
    def create_thread() -> dict:
        return {"id": store.create()}

    @app.get("/api/threads")
    def list_threads() -> dict:
        return {"threads": store.list()}

    @app.get("/api/threads/{thread_id}/messages")
    def get_messages(thread_id: str) -> dict:
        _require_thread(thread_id)
        state = graph.get_state(_config(thread_id))
        messages = state.values.get("messages", []) if state.values else []
        approvals = _pending_approvals(state)
        return {
            "messages": [_serialize_message(m) for m in messages],
            "pending_approval": approvals[0] if approvals else None,
        }

    @app.get("/api/threads/{thread_id}/trace")
    def get_trace(thread_id: str) -> dict:
        _require_thread(thread_id)
        return {"steps": trace_store.get(thread_id)}

    @app.post("/api/threads/{thread_id}/messages")
    def chat(thread_id: str, request: ChatRequest) -> StreamingResponse:
        _require_thread(thread_id)
        if _pending_approvals(graph.get_state(_config(thread_id))):
            raise HTTPException(status_code=409, detail="turno aguardando aprovação pendente")
        return StreamingResponse(
            _event_stream(
                graph,
                _config(thread_id),
                {"messages": [HumanMessage(content=request.message)]},
                trace_store,
                thread_id,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/threads/{thread_id}/approval")
    def approval(thread_id: str, request: ApprovalRequest) -> StreamingResponse:
        _require_thread(thread_id)
        if not _pending_approvals(graph.get_state(_config(thread_id))):
            raise HTTPException(status_code=409, detail="nenhuma aprovação pendente nesta thread")
        return StreamingResponse(
            _event_stream(
                graph,
                _config(thread_id),
                Command(resume=request.approved),
                trace_store,
                thread_id,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # Frontend estático (web/dist) quando existe; sem build, orientação em /.
    dist = web_dist if web_dist is not None else Path(__file__).resolve().parents[2] / "web" / "dist"
    if (dist / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="web")
    else:
        @app.get("/")
        def root_placeholder() -> JSONResponse:
            return JSONResponse(
                status_code=503,
                content={"detail": "frontend não buildado — em web/: npm install && npm run build"},
            )

    return app


def main() -> int:
    """Entrypoint ``darwin-web``: sobe uvicorn (default 127.0.0.1; ``DARWIN_WEB_HOST``)."""
    import uvicorn

    settings = get_settings()
    port = int(os.getenv("DARWIN_WEB_PORT", str(DEFAULT_WEB_PORT)))
    host = os.getenv("DARWIN_WEB_HOST", "127.0.0.1")
    app = create_app(settings=settings)
    print(f"Darwin web: http://{host}:{port} (docs da API: /docs)")
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())