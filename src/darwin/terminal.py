"""Tool de terminal no host com aprovação humana por comando.

A tool :func:`run_terminal` executa comandos de shell na máquina do host.
Cada chamada pausa o grafo via ``langgraph.types.interrupt`` e só executa o
comando após aprovação do usuário (human-in-the-loop); recusa devolve
mensagem ao modelo sem executar nada.

Proteções (mudança ``approved-terminal-web-fetch``, design D5/D6/D7):

- timeout via ``Popen`` com kill da árvore de processos (``taskkill /T /F``
  no Windows; ``killpg`` em POSIX) — matar só o shell deixaria filhos vivos;
- ambiente do filho exclui variáveis com ``API_KEY``, ``TOKEN``, ``SECRET``
  ou ``PASSWORD`` (reduz superfície de exfiltração);
- auditoria best-effort em JSON lines (``TERMINAL_AUDIT_LOG``, padrão
  ``~/.darwin/terminal_audit.log``);
- saída truncada em ``MAX_OUTPUT_CHARS`` (20.000) caracteres.

No Windows os comandos rodam em ``cmd.exe`` (``shell=True``); use comandos
compatíveis com cmd (``dir`` em vez de ``ls``).
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from langchain_core.tools import tool
from langgraph.types import interrupt

from .config import get_settings

MAX_OUTPUT_CHARS = 20_000
_SECRET_HINTS = ("API_KEY", "TOKEN", "SECRET", "PASSWORD")


def _truncate(text: str) -> str:
    """Corta a saida para nao estourar o contexto do modelo."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n... [saida truncada: {len(text)} caracteres no total]"


def child_env() -> dict[str, str]:
    """Ambiente do processo filho, sem variaveis que parecam segredos."""
    return {
        key: value
        for key, value in os.environ.items()
        if not any(hint in key.upper() for hint in _SECRET_HINTS)
    }


def kill_tree(pid: int) -> None:
    """Encerra a árvore de processos do comando (best-effort)."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
            )
        else:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass


def execute_command(command: str, timeout: int, cwd: Path | str | None = None) -> tuple[int | None, str]:
    """Executa o comando em grupo de processo novo; devolve ``(código, saída)``.

    ``cwd`` opcional roda o comando em outro diretório (ex.: worktree da
    validação); ``None`` mantém o diretório do processo atual. ``código`` é
    ``None`` quando o timeout foi atingido (árvore já morta).
    """
    popen_kwargs: dict = {}
    if cwd is not None:
        popen_kwargs["cwd"] = str(cwd)
    if os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        command,
        shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=child_env(),
        **popen_kwargs,
    )
    try:
        output, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc.pid)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.communicate(timeout=10)
        return None, ""
    return proc.returncode, output or ""


def audit_command(
    settings,
    command: str,
    decision: str,
    result: str | int,
    *,
    surface: str = "terminal",
    run_id: str | None = None,
) -> None:
    """Acrescenta uma linha JSON ao log de auditoria (best-effort)."""
    try:
        path = Path(settings.terminal_audit_log).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        entry: dict[str, object] = {
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
            "command": command,
            "decision": decision,
            "result": result,
        }
        if surface != "terminal":
            entry["surface"] = surface
        if run_id is not None:
            entry["run_id"] = run_id
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _execute(
    command: str, timeout: int, cwd: Path | str | None = None
) -> tuple[int | None, str]:
    """Alias histórico de :func:`execute_command` (mantém monkeypatch em testes).

    ``run_terminal`` resolve ``_execute`` pelo módulo em tempo de chamada para
    que testes legados que substituem ``terminal._execute`` continuem
    interceptando a execução sem afetar ``execute_command``.
    """
    return execute_command(command, timeout, cwd=cwd)


# Aliases privados mantidos para compatibilidade com testes/código existentes.
_child_env = child_env
_kill_tree = kill_tree
_audit = audit_command


@tool
def run_terminal(command: str) -> str:
    """Executa um comando de shell na máquina do host (requer aprovação do usuário).

    Use para instalar pacotes/skills, manipular arquivos ou qualquer tarefa
    que precise do shell do sistema. O grafo pausa e o usuário aprova ou
    rejeita cada comando; em caso de recusa, não repita o mesmo comando.
    A saída combina stdout+stderr com status ``[terminal: ok]`` ou
    ``[terminal: falhou (exit code N)]``. No Windows os comandos rodam em
    ``cmd.exe`` (use ``dir`` em vez de ``ls``).

    Args:
        command: Comando de shell completo a executar.
    """
    settings = get_settings()

    decision = interrupt({"type": "terminal_approval", "command": command})
    if not decision:
        audit_command(settings, command, "rejeitado", "rejeitado_pelo_usuario")
        return (
            "Comando de terminal REJEITADO pelo usuario. Nao repita o mesmo "
            "comando; explique a situacao ou pergunte ao usuario como prosseguir."
        )

    returncode, output = _execute(command, settings.terminal_timeout)
    if returncode is None:
        audit_command(settings, command, "aprovado", "timeout")
        return f"Erro: comando excedeu o timeout de {settings.terminal_timeout}s e foi interrompido."

    audit_command(settings, command, "aprovado", returncode)
    status = "ok" if returncode == 0 else f"falhou (exit code {returncode})"
    if not output.strip():
        return f"[terminal: {status}]"
    return _truncate(f"[terminal: {status}]\n{output}")


__all__ = [
    "audit_command",
    "child_env",
    "execute_command",
    "kill_tree",
    "run_terminal",
]