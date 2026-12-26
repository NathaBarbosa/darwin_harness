"""Interface de linha de comando (terminal) para conversar com o agente."""

from __future__ import annotations

import argparse
import contextlib
import sys
import uuid
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.tracers.langchain import wait_for_all_tracers
from langgraph.types import Command
from langsmith import Client

from .config import Settings, get_settings
from .graph import build_graph
from .validation import validation_recursion_limit

_REASONING_STYLE = "\033[2m"
_APPROVAL_STYLE = "\033[1;33m"
_RESET = "\033[0m"


def configure_output_encoding() -> None:
    """Garante UTF-8 na saida para nao crashar em consoles com code page limitado.

    Em Windows, quando a saida e um pipe/arquivo (ou console cp1252),
    caracteres como emoji na resposta do modelo causavam
    ``UnicodeEncodeError`` no print do streaming. ``errors="replace"`` troca o
    que nao for representavel em vez de matar o processo; streams sem
    ``reconfigure`` (contextos embarcados) sao tolerados.
    """
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError, OSError):
            stream.reconfigure(encoding="utf-8", errors="replace")


def build_run_config(thread_id: str, settings: Settings) -> dict[str, Any]:
    """Config da execucao: thread_id, nome do run, tags e metadados.

    - ``thread_id`` mantem o historico da conversa no checkpointer e e copiado
      para os metadados para que todos os runs da thread sejam agrupaveis no
      LangSmith;
    - ``metadata``/``tags`` estaveis facilitam filtros e alertas no LangSmith.
    """
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": validation_recursion_limit(settings),
        "run_name": "darwin",
        "tags": ["darwin", settings.langsmith_agent_environment],
        "metadata": {
            "thread_id": thread_id,
            "app": "darwin",
            "model": settings.model_name,
            "environment": settings.langsmith_agent_environment,
        },
    }


def extract_text(message: BaseMessage) -> str:
    """Extrai o texto plano de uma mensagem do assistente."""
    text = getattr(message, "text", None)
    if isinstance(text, str) and text:
        return text
    content = message.content
    if isinstance(content, str):
        return content
    return str(content)


def flush_tracing() -> None:
    """Garante que os traces pendentes sejam enviados antes de sair."""
    with contextlib.suppress(Exception):
        wait_for_all_tracers()
    with contextlib.suppress(Exception):
        Client().flush()


def prompt_approval(payload: dict) -> bool:
    """Pergunta ao usuário (stdin) se a ação pendente é executada.

    ``payload`` é o valor do interrupt: comando de terminal
    (``terminal_approval``), operação de arquivo (``file_approval``) ou gate
    de validação (``validation_approval``, decisão única para todos os
    comandos propostos).
    """
    print()
    if payload.get("type") == "validation_approval":
        print(
            f"{_APPROVAL_STYLE}[aprovação] verificações da validação:{_RESET} "
            f"commit {payload.get('commit', '')} (base {payload.get('base', '')})"
        )
        commands = payload.get("commands")
        if not isinstance(commands, list) or not commands:
            print(f"{_APPROVAL_STYLE}  nenhum comando proposto{_RESET}")
        else:
            for item in commands:
                if not isinstance(item, dict):
                    continue
                check_id = item.get("id") or "?"
                print(
                    f"{_APPROVAL_STYLE}  {check_id}:{_RESET} "
                    f"{item.get('command', '')}"
                )
                requirements = item.get("requirements")
                if isinstance(requirements, list) and requirements:
                    print(
                        f"{_APPROVAL_STYLE}    requisitos:{_RESET} "
                        + ", ".join(str(req) for req in requirements)
                    )
                rationale = item.get("rationale")
                if isinstance(rationale, str) and rationale:
                    print(f"{_APPROVAL_STYLE}    justificativa:{_RESET} {rationale}")
    elif payload.get("type") == "file_approval":
        operation = "escrita" if payload.get("operation") == "write" else "edição"
        print(f"{_APPROVAL_STYLE}[aprovação] {operation} de arquivo:{_RESET} {payload.get('path', '')}")
        preview = payload.get("preview")
        if isinstance(preview, str):
            print(f"{_APPROVAL_STYLE}  preview:{_RESET} {preview[:300]}")
        elif isinstance(preview, dict):
            print(f"{_APPROVAL_STYLE}  old:{_RESET} {str(preview.get('old', ''))[:200]}")
            print(f"{_APPROVAL_STYLE}  new:{_RESET} {str(preview.get('new', ''))[:200]}")
    else:
        print(f"{_APPROVAL_STYLE}[aprovação] comando do terminal:{_RESET} {payload.get('command', '')}")
    while True:
        try:
            answer = input("executar? [s/n] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False  # sem stdin disponível: negar é o padrão seguro
        if answer in {"s", "sim", "y", "yes"}:
            return True
        if answer in {"n", "nao", "no"}:
            return False
        print("responda 's' (sim) ou 'n' (não).")


def _stream_segment(graph, payload: Any, config: dict[str, Any], *, show_reasoning: bool) -> None:
    """Imprime em streaming um segmento do turno (nó ``agent``).

    Usa ``stream_mode="messages"`` do LangGraph: cada chunk gerado pelo no
    ``agent`` e impresso na hora. O ``reasoning_content`` (habilitado por
    ``enable_thinking``) aparece em tom esmaecido; o restante e a resposta.
    """
    reasoning_open = False
    content_started = False

    for chunk, metadata in graph.stream(payload, config=config, stream_mode="messages"):
        if metadata.get("langgraph_node") != "agent":
            continue

        reasoning = (getattr(chunk, "additional_kwargs", None) or {}).get("reasoning_content")
        if reasoning and show_reasoning:
            if content_started:
                print()
                content_started = False
            print(_REASONING_STYLE + reasoning + _RESET, end="", flush=True)
            reasoning_open = True

        chunk_text = getattr(chunk, "text", None)
        if not isinstance(chunk_text, str):
            content = getattr(chunk, "content", "")
            chunk_text = content if isinstance(content, str) else ""
        if chunk_text:
            if reasoning_open:
                print()  # separa o raciocinio da resposta visivel
                reasoning_open = False
            print(chunk_text, end="", flush=True)
            content_started = True

    if reasoning_open or content_started:
        print()


def run_turn(
    graph,
    text: str,
    config: dict[str, Any],
    *,
    show_reasoning: bool = True,
    prompt=prompt_approval,
) -> str:
    """Executa um turno com streaming, tratando interrupts de aprovação.

    Após cada segmento de stream, consulta ``state.interrupts``: havendo
    aprovação pendente de comando (``run_terminal``), imprime o comando,
    pergunta via ``prompt`` (y/n) e retoma o grafo com ``Command(resume=...)``
    até o turno terminar. Retorna o texto final do assistente (ultima
    mensagem do estado).
    """
    payload: Any = {"messages": [HumanMessage(content=text)]}
    while True:
        _stream_segment(graph, payload, config, show_reasoning=show_reasoning)

        state = graph.get_state(config)
        interrupts = tuple(getattr(state, "interrupts", ()) or ())
        approvals = [
            item
            for item in interrupts
            if isinstance(getattr(item, "value", None), dict)
            and item.value.get("type")
            in {"terminal_approval", "file_approval", "validation_approval"}
        ]
        if not approvals:
            messages = state.values.get("messages", [])
            return extract_text(messages[-1]) if messages else ""

        approved = prompt(approvals[0].value)
        payload = Command(resume=approved)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Agente ReAct LangGraph (NVIDIA + LangSmith)")
    parser.add_argument(
        "--thread-id",
        default=None,
        help="ID da thread/conversa (padrao: gera um novo UUID).",
    )
    parser.add_argument(
        "--query",
        default=None,
        help="Faz uma unica pergunta e encerra (modo nao interativo).",
    )
    parser.add_argument(
        "--no-reasoning",
        action="store_true",
        help="Nao imprime o raciocinio (reasoning_content) do modelo.",
    )
    parser.add_argument(
        "--graph",
        action="store_true",
        help="Imprime o grafo (Mermaid e ASCII) e encerra, sem chamar o modelo.",
    )
    return parser.parse_args(argv)


def print_graph() -> int:
    """Imprime o grafo em Mermaid (para renderizar) e ASCII (para o terminal)."""
    graph = build_graph(settings=get_settings())
    mermaid = graph.get_graph().draw_mermaid()
    print("--- MERMAID (cole em https://mermaid.live) ---")
    print(mermaid)
    print("--- ASCII ---")
    try:
        print(graph.get_graph().draw_ascii())
    except ImportError:
        print("(instale 'grandalf' para o diagrama ASCII)")
    return 0


def main(argv: list[str] | None = None) -> int:
    configure_output_encoding()
    args = parse_args(argv)
    settings = get_settings()
    thread_id = args.thread_id or str(uuid.uuid4())

    if args.graph:
        try:
            return print_graph()
        except RuntimeError as exc:
            print(f"Erro: {exc}", file=sys.stderr)
            return 1

    try:
        graph = build_graph(settings=settings)
    except RuntimeError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1

    config = build_run_config(thread_id, settings)
    show_reasoning = not args.no_reasoning

    if settings.langsmith_tracing:
        print(
            "LangSmith: tracing ATIVO | "
            f"endpoint={settings.langsmith_endpoint} | "
            f"agent_id={settings.langsmith_agent_id} | "
            f"environment={settings.langsmith_agent_environment}"
        )
    else:
        print("LangSmith: tracing DESATIVADO (defina LANGSMITH_TRACING=true no .env)")
    print(f"Modelo: {settings.model_name} | thinking: {settings.enable_thinking} | thread_id: {thread_id}")

    try:
        if args.query is not None:
            print(f"voce> {args.query}")
            print("agente> ", end="", flush=True)
            run_turn(graph, args.query, config, show_reasoning=show_reasoning)
            return 0

        print("Digite sua mensagem ('/sair' para encerrar).")
        while True:
            try:
                text = input("voce> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not text:
                continue
            if text.lower() in {"/sair", "/exit", "/quit"}:
                break
            print("agente> ", end="", flush=True)
            run_turn(graph, text, config, show_reasoning=show_reasoning)
    finally:
        flush_tracing()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
