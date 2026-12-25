"""Servidor FastAPI: interface HTTP do agente Darwin (capability web-api).

Expõe o mesmo grafo ReAct do CLI:

- ``POST /api/threads`` / ``GET /api/threads`` / ``GET /api/threads/{id}/messages``;
- ``POST /api/threads/{id}/messages`` — chat com **streaming SSE**
  (eventos ``token``, ``reasoning``, ``tool``, ``approval``, ``done``, ``error``);
- ``POST /api/threads/{id}/approval`` — retomada de turno HITL
  (``Command(resume=...)``), 409 quando não há interrupt pendente;
- ``/`` — frontend buildado (``web/dist``) quando existir.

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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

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

APPROVAL_TYPES = {"terminal_approval", "file_approval"}
DEFAULT_WEB_PORT = 8000
VITE_DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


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
        self._threads[thread_id] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return thread_id

    def list(self) -> list[dict[str, str]]:
        return [{"id": tid, "created_at": created} for tid, created in self._threads.items()]

    def has(self, thread_id: str) -> bool:
        return thread_id in self._threads


def _consume_stream(graph: Any, payload: Any, config: dict, out: "queue.Queue[tuple[str, dict]]") -> None:
    """Consome ``graph.stream`` (síncrono) empurrando ``(evento, dados)`` na fila.

    Roda em thread de fundo: tokens/reasoning do nó ``agent`` viram eventos
    ``token``/``reasoning``; chunks do nó ``tools`` viram ``tool`` (start pelo
    ``tool_calls`` do agente, deduplicado por id; end pela ``ToolMessage``).
    Exceções viram evento ``error`` (o stream encerra limpo, sem traceback nu).
    """
    seen_calls: set[str] = set()
    try:
        for chunk, metadata in graph.stream(payload, config=config, stream_mode="messages"):
            node = metadata.get("langgraph_node")
            if node == "agent":
                reasoning = (getattr(chunk, "additional_kwargs", None) or {}).get("reasoning_content")
                if reasoning:
                    out.put(("reasoning", {"text": reasoning}))
                text = getattr(chunk, "text", None)
                if not isinstance(text, str):
                    content = getattr(chunk, "content", "")
                    text = content if isinstance(content, str) else ""
                if text:
                    out.put(("token", {"text": text}))
                for call in getattr(chunk, "tool_calls", None) or []:
                    key = str(call.get("id") or call.get("name") or "")
                    if key and key not in seen_calls:
                        seen_calls.add(key)
                        out.put(("tool", {"status": "start", "name": str(call.get("name", ""))}))
            elif node == "tools":
                call_id = str(getattr(chunk, "tool_call_id", "") or "")
                if call_id in seen_calls:
                    seen_calls.discard(call_id)
                out.put(("tool", {"status": "end", "name": str(getattr(chunk, "name", "") or "")}))
    except Exception as exc:  # falha de modelo/infra: error event, stream limpo
        out.put(("error", {"message": f"{type(exc).__name__}: {exc}"}))
    finally:
        out.put(("__end__", {}))


async def _event_stream(graph: Any, config: dict, payload: Any) -> AsyncIterator[str]:
    """Ponte sync→async: drena a fila do consumidor e formata eventos SSE.

    Ao fim: erro observado encerra sem ``done``; interrupt de aprovação
    pendente vira evento ``approval``; caso contrário, ``done`` com o texto
    final (última mensagem do estado).
    """
    out: queue.Queue = queue.Queue()
    worker = threading.Thread(target=_consume_stream, args=(graph, payload, config, out), daemon=True)
    worker.start()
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
        yield _sse(event, data)

    if saw_error:
        return
    state = graph.get_state(config)
    approvals = _pending_approvals(state)
    if approvals:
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
        return {"configurable": {"thread_id": thread_id}}

    def _require_thread(thread_id: str) -> None:
        if not store.has(thread_id):
            raise HTTPException(status_code=404, detail="thread não encontrada")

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

    @app.post("/api/threads/{thread_id}/messages")
    def chat(thread_id: str, request: ChatRequest) -> StreamingResponse:
        _require_thread(thread_id)
        if _pending_approvals(graph.get_state(_config(thread_id))):
            raise HTTPException(status_code=409, detail="turno aguardando aprovação pendente")
        return StreamingResponse(
            _event_stream(graph, _config(thread_id), {"messages": [HumanMessage(content=request.message)]}),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/threads/{thread_id}/approval")
    def approval(thread_id: str, request: ApprovalRequest) -> StreamingResponse:
        _require_thread(thread_id)
        if not _pending_approvals(graph.get_state(_config(thread_id))):
            raise HTTPException(status_code=409, detail="nenhuma aprovação pendente nesta thread")
        return StreamingResponse(
            _event_stream(graph, _config(thread_id), Command(resume=request.approved)),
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
    """Entrypoint ``darwin-web``: sobe uvicorn local (127.0.0.1)."""
    import uvicorn

    settings = get_settings()
    port = int(os.getenv("DARWIN_WEB_PORT", str(DEFAULT_WEB_PORT)))
    app = create_app(settings=settings)
    print(f"Darwin web: http://127.0.0.1:{port} (docs da API: /docs)")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())