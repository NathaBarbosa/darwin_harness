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

**Modo container** (``SANDBOX_DATA_VOLUME`` definido, ex.: no compose):
bind mounts de caminhos do container da app nao resolvem para o daemon
(docker-out-of-docker) — neste modo o script vai por **stdin**
(``python -I -``) e o workspace da thread e compartilhado por **volume
nomeado** (``-v <volume>:/data``, ``--workdir /data/workspaces/<thread>``);
efemero usa ``--workdir /tmp``. O modo host permanece inalterado.

Configuracao via ambiente: ``SANDBOX_IMAGE``, ``SANDBOX_TIMEOUT``,
``SANDBOX_MEMORY``, ``SANDBOX_CPUS``, ``SANDBOX_PIDS_LIMIT``,
``SANDBOX_WORKSPACE_ROOT``, ``SANDBOX_MAX_TIMEOUT``,
``SANDBOX_MAX_MEMORY_MB`` e ``SANDBOX_TMPFS_SIZE``.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from langchain_core.tools import tool

from .config import get_settings
from .workspaces import resolve_thread_id, resolve_thread_workspace

MAX_OUTPUT_CHARS = 20_000
MIN_MEMORY_MB = 64


def _truncate(text: str) -> str:
    """Corta a saida para nao estourar o contexto do modelo."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n... [saida truncada: {len(text)} caracteres no total]"


def _image_exists(image: str) -> bool:
    """Confere se a imagem existe localmente (o build da imagem e explicito)."""
    proc = subprocess.run(["docker", "image", "inspect", image], capture_output=True)
    return proc.returncode == 0


def _resolve_workspace(settings, thread_id: str | None) -> tuple[Path, bool]:
    """Workspace por thread (persistente) ou tempdir (efemero).

    Retorna ``(caminho, persistente)``. A resolução por thread (sanitização e
    criação do diretório) vive em :mod:`darwin.workspaces`, compartilhada com
    o deep research; falha ao criar cai no efemero.
    """
    workspace = resolve_thread_workspace(settings, thread_id)
    if workspace is not None:
        return workspace, True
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


def _docker_flags(settings, container_name: str, memory: str) -> list[str]:
    """Flags de restrição compartilhadas pelos modos host e container."""
    return [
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
    ]


def _container_mode() -> tuple[bool, str]:
    """Modo container (docker-out-of-docker): ativado por ``SANDBOX_DATA_VOLUME``."""
    volume = os.getenv("SANDBOX_DATA_VOLUME", "").strip()
    return bool(volume), volume


def _docker_command(
    code_dir: Path,
    workspace: Path,
    container_name: str,
    settings,
    memory: str,
) -> list[str]:
    """Monta o comando `docker run` restrito para executar o codigo (modo host)."""
    return [
        "docker",
        "run",
        *_docker_flags(settings, container_name, memory),
        "--workdir", "/workspace",
        "-v", f"{code_dir}:/code:ro",
        "-v", f"{workspace}:/workspace",
        settings.sandbox_image,
        "python", "-I", "/code/main.py",
    ]


def _docker_command_container(
    volume: str,
    workspace_dir: str | None,
    container_name: str,
    settings,
    memory: str,
) -> list[str]:
    """`docker run` do modo container: codigo via stdin; workspace via volume nomeado.

    ``workspace_dir`` é o caminho do workspace da thread dentro do volume
    (``/data/workspaces/<thread>``); ``None`` para efêmero (sem mount,
    ``--workdir /tmp``).
    """
    cmd = ["docker", "run", *_docker_flags(settings, container_name, memory)]
    if workspace_dir is not None:
        cmd += ["-v", f"{volume}:/data", "--workdir", workspace_dir]
    else:
        cmd += ["--workdir", "/tmp"]
    cmd += [settings.sandbox_image, "python", "-I", "-"]
    return cmd


def _chown_for_sandbox(workspace: Path) -> None:
    """Best-effort: dá uid 1000 (usuário da imagem sandbox) posse do workspace.

    No modo container a app roda como root e o sandbox como não-root (uid
    1000); sem a posse, escritas no volume nomeado falham com PermissionError.
    No-op silencioso fora do Linux/root (ex.: modo host no Windows).
    """
    with contextlib.suppress(OSError, AttributeError, NotImplementedError):
        os.chown(workspace, 1000, 1000)


def _kill_container(container_name: str) -> None:
    """Encerra o container de um timeout (best-effort); o ``--rm`` o remove.

    Matar o processo cliente ``docker run`` nao derruba o container no daemon:
    sem o ``docker kill``, um loop infinito continuaria rodando apos o timeout.
    """
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        # sem flags de tempo: nem toda versao do CLI suporta --time em kill
        subprocess.run(
            ["docker", "kill", container_name],
            capture_output=True,
            timeout=15,
        )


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
    volume_mode, volume = _container_mode()
    workspace, persistent = _resolve_workspace(settings, resolve_thread_id())
    code_dir: Path | None = None
    try:
        run_input: str | None = None
        if volume_mode:
            # modo container (d-out-d): código via stdin; workspace via volume
            if persistent:
                _chown_for_sandbox(workspace)  # sandbox roda como uid 1000
            cmd = _docker_command_container(
                volume,
                str(workspace) if persistent else None,
                container_name,
                settings,
                memory,
            )
            run_input = code
        else:
            code_dir = Path(tempfile.mkdtemp(prefix="darwin_sandbox_"))
            (code_dir / "main.py").write_text(code, encoding="utf-8")
            cmd = _docker_command(code_dir, workspace, container_name, settings, memory)
        try:
            proc = subprocess.run(
                cmd,
                input=run_input,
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
        if code_dir is not None:
            shutil.rmtree(code_dir, ignore_errors=True)
        if not persistent:
            shutil.rmtree(workspace, ignore_errors=True)


__all__ = ["run_python"]