"""Sandbox de execucao de Python em container Docker isolado.

A tool :func:`run_python` executa codigo Python arbitrario gerado pelo agente
dentro de um container Docker restrito:

- ``--network none``: sem acesso a rede;
- ``--read-only`` + ``--tmpfs /tmp`` limitado: filesystem raiz imutavel,
  /tmp efemero com tamanho controlado;
- ``--memory`` / ``--cpus`` / ``--pids-limit``: limites de recursos;
- ``--security-opt no-new-privileges=true`` e ``--cap-drop ALL``:
  hardening adicional;
- usuario nao-root (``USER sandbox``) da imagem ``darwin-sandbox``;
- timeout via ``subprocess``: ao exceder, ``docker kill`` encerra o container
  (matar o cliente ``docker run`` nao derruba o container no daemon);
- workspace persistente por conversa: com ``thread_id`` no contexto do
  LangGraph, ``SANDBOX_WORKSPACE_ROOT/<thread_id>`` e montado rw em
  ``/workspace``; sem contexto, workspace efemero descartado ao final;
- script montado somente leitura em ``/code`` e executado de ``/workspace``.

Configuracao via ambiente: ``SANDBOX_IMAGE``, ``SANDBOX_TIMEOUT``,
``SANDBOX_MEMORY``, ``SANDBOX_CPUS``, ``SANDBOX_PIDS_LIMIT``,
``SANDBOX_WORKSPACE_ROOT``, ``SANDBOX_MAX_TIMEOUT``,
``SANDBOX_MAX_MEMORY_MB`` e ``SANDBOX_TMPFS_SIZE``.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from langchain_core.tools import tool

from .config import get_settings

MAX_OUTPUT_CHARS = 20_000
MIN_MEMORY_MB = 64
_SAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9._-]")


def _truncate(text: str) -> str:
    """Corta a saida para nao estourar o contexto do modelo."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n... [saida truncada: {len(text)} caracteres no total]"


def _image_exists(image: str) -> bool:
    """Confere se a imagem existe localmente (o build da imagem e explicito)."""
    proc = subprocess.run(["docker", "image", "inspect", image], capture_output=True)
    return proc.returncode == 0


def _sanitize_thread_id(thread_id: str | None) -> str | None:
    """Nome de diretorio seguro para a thread; ``None`` => workspace efemero.

    Alem do filtro de caracteres, rejeita resultados vazios, ``.``, ``..`` ou
    iniciados por ``..`` (``..`` passaria pelo filtro, pois so contém pontos).
    """
    if not thread_id:
        return None
    name = _SAFE_NAME_CHARS.sub("_", str(thread_id))
    if not name or name in {".", ".."} or name.startswith(".."):
        return None
    return name


def _resolve_thread_id() -> str | None:
    """Le o ``thread_id`` do contexto de execucao do LangGraph (ou ``None``).

    Fora de um runnable context (chamada direta, testes) o LangGraph levanta
    erro; qualquer falha cai para ``None`` e o workspace fica efemero.
    """
    try:
        from langgraph.config import get_config

        config = get_config() or {}
        return (config.get("configurable") or {}).get("thread_id")
    except Exception:
        return None


def _resolve_workspace(settings, thread_id: str | None) -> tuple[Path, bool]:
    """Workspace por thread (persistente) ou tempdir (efemero).

    Retorna ``(caminho, persistente)``. Falha ao criar o diretorio persistente
    (permissao, disco) tambem cai no efemero.
    """
    safe = _sanitize_thread_id(thread_id)
    if safe:
        try:
            workspace = Path(settings.sandbox_workspace_root).expanduser() / safe
            workspace.mkdir(parents=True, exist_ok=True)
            return workspace, True
        except OSError:
            pass
    return Path(tempfile.mkdtemp(prefix="darwin_sandbox_ws_")), False


def _validate_range(value: int | None, name: str, low: int, high: int) -> str | None:
    """Valida um parametro inteiro opcional; devolve mensagem de erro ou None."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return f"Erro: {name} deve ser um inteiro (recebido: {value!r})."
    if not low <= value <= high:
        return f"Erro: {name} deve estar entre {low} e {high} (recebido: {value})."
    return None


def _docker_command(
    code_dir: Path,
    workspace: Path,
    container_name: str,
    settings,
    memory: str,
) -> list[str]:
    """Monta o comando `docker run` restrito para executar o codigo."""
    return [
        "docker",
        "run",
        "--rm",
        "-i",
        "--name", container_name,
        "--network", "none",
        "--memory", memory,
        "--cpus", str(settings.sandbox_cpus),
        "--pids-limit", str(settings.sandbox_pids_limit),
        "--read-only",
        "--tmpfs", f"/tmp:rw,size={settings.sandbox_tmpfs_size}",
        "--security-opt", "no-new-privileges=true",
        "--cap-drop", "ALL",
        "--workdir", "/workspace",
        "-v", f"{code_dir}:/code:ro",
        "-v", f"{workspace}:/workspace",
        settings.sandbox_image,
        "python", "-I", "/code/main.py",
    ]


def _kill_container(container_name: str) -> None:
    """Encerra o container de um timeout (best-effort); o ``--rm`` o remove.

    Matar o processo cliente ``docker run`` nao derruba o container no daemon:
    sem o ``docker kill``, um loop infinito continuaria rodando apos o timeout.
    """
    try:
        # sem flags de tempo: nem toda versao do CLI suporta --time em kill
        subprocess.run(
            ["docker", "kill", container_name],
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        pass


@tool
def run_python(code: str, timeout_s: int | None = None, memory_mb: int | None = None) -> str:
    """Executa codigo Python arbitrario em um container Docker isolado.

    Use para calcular, processar dados (numpy e pandas disponiveis) ou testar
    ideias que exigram computacao. O codigo roda sem rede, com filesystem
    imutavel, usuario nao-root e limites de CPU/memoria/pids. Se a conversa
    possuir um id de thread, arquivos gravados em /workspace persistem entre
    chamadas da mesma conversa. Retorna stdout+stderr, o codigo de saida e um
    aviso se a saida for truncada.

    Args:
        code: Codigo Python completo a executar (sem shebang).
        timeout_s: Tempo maximo de execucao em segundos (opcional; dentro do
            teto SANDBOX_MAX_TIMEOUT, padrao SANDBOX_TIMEOUT).
        memory_mb: Limite de memoria em megabytes (opcional; dentro do teto
            SANDBOX_MAX_MEMORY_MB, padrao SANDBOX_MEMORY).
    """
    settings = get_settings()

    error = _validate_range(timeout_s, "timeout_s", 1, settings.sandbox_max_timeout)
    if error:
        return error
    error = _validate_range(memory_mb, "memory_mb", MIN_MEMORY_MB, settings.sandbox_max_memory_mb)
    if error:
        return error

    if not shutil.which("docker"):
        return "Erro: Docker nao encontrado no PATH. Instale e inicie o Docker Desktop."

    if not _image_exists(settings.sandbox_image):
        return (
            f"Erro: imagem '{settings.sandbox_image}' nao encontrada no Docker local. "
            "Construa com: uv run python scripts/build_sandbox_image.py"
        )

    timeout = timeout_s if timeout_s is not None else settings.sandbox_timeout
    memory = f"{memory_mb}m" if memory_mb is not None else settings.sandbox_memory

    container_name = f"darwin-sandbox-{uuid.uuid4().hex[:12]}"
    workspace, persistent = _resolve_workspace(settings, _resolve_thread_id())
    try:
        with tempfile.TemporaryDirectory(prefix="darwin_sandbox_") as code_tmp:
            code_dir = Path(code_tmp)
            (code_dir / "main.py").write_text(code, encoding="utf-8")

            cmd = _docker_command(code_dir, workspace, container_name, settings, memory)
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                )
            except subprocess.TimeoutExpired:
                _kill_container(container_name)
                return f"Erro: execucao excedeu o timeout de {timeout}s e foi interrompida."
            except FileNotFoundError:
                return "Erro: Docker nao encontrado no PATH."
            except OSError as exc:
                return f"Erro ao executar o sandbox: {exc}"

            output = (proc.stdout or "") + (proc.stderr or "")
            status = "ok" if proc.returncode == 0 else f"falhou (exit code {proc.returncode})"
            if not output.strip():
                return f"[sandbox: {status}]"
            return _truncate(f"[sandbox: {status}]\n{output}")
    finally:
        if not persistent:
            shutil.rmtree(workspace, ignore_errors=True)


__all__ = ["run_python"]