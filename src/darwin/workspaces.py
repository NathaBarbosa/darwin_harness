"""Helpers de workspace por thread de conversa (sandbox e deep research).

Extraído de ``sandbox.py`` (mudança ``deep-research``, design D5) para que
sandbox e research compartilhem exatamente as mesmas regras de sanitização
de ``thread_id`` — drift entre os dois seria vetor de escape de caminho.
"""

from __future__ import annotations

import re
from pathlib import Path

_SAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9._-]")


def sanitize_thread_id(thread_id: str | None) -> str | None:
    """Nome de diretorio seguro para a thread; ``None`` => sem workspace por thread.

    Alem do filtro de caracteres, rejeita resultados vazios, ``.``, ``..`` ou
    iniciados por ``..`` (``..`` passaria pelo filtro, pois so contém pontos).
    """
    if not thread_id:
        return None
    name = _SAFE_NAME_CHARS.sub("_", str(thread_id))
    if not name or name in {".", ".."} or name.startswith(".."):
        return None
    return name


def resolve_thread_workspace(settings, thread_id: str | None) -> Path | None:
    """Diretório dedicado da thread em ``SANDBOX_WORKSPACE_ROOT`` (criado).

    Devolve ``None`` quando não há ``thread_id`` válido ou o diretório não
    pôde ser criado (permissão, disco) — quem chama decide o fallback.
    """
    safe = sanitize_thread_id(thread_id)
    if not safe:
        return None
    try:
        workspace = Path(settings.sandbox_workspace_root).expanduser() / safe
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace
    except OSError:
        return None


def resolve_thread_id() -> str | None:
    """Lê o ``thread_id`` do contexto de execução do LangGraph (ou ``None``).

    Fora de um runnable context (chamada direta, testes) o LangGraph levanta
    erro; qualquer falha cai para ``None``.
    """
    try:
        from langgraph.config import get_config

        config = get_config() or {}
        return (config.get("configurable") or {}).get("thread_id")
    except Exception:
        return None


__all__ = ["resolve_thread_id", "resolve_thread_workspace", "sanitize_thread_id"]