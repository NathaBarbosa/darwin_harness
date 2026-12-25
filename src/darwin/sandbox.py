"""Sandbox de execucao de Python em container Docker isolado.

A tool :func:`run_python` executa codigo Python arbitrario gerado pelo agente
dentro de um container Docker restrito:

- ``--network none``: sem acesso a rede;
- ``--read-only`` + ``--tmpfs /tmp``: filesystem raiz imutavel, /tmp efemero;
- ``--memory`` / ``--cpus`` / ``--pids-limit``: limites de recursos;
- timeout via ``subprocess``: ao exceder, ``docker kill`` encerra o container
  (matar o cliente ``docker run`` nao derruba o container no daemon);
- diretorio temporario montado somente leitura em ``/workspace``.

Configuracao via ambiente: ``SANDBOX_IMAGE``, ``SANDBOX_TIMEOUT``,
``SANDBOX_MEMORY``, ``SANDBOX_CPUS``, ``SANDBOX_PIDS_LIMIT``.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from langchain_core.tools import tool

from .config import get_settings

MAX_OUTPUT_CHARS = 20_000


def _truncate(text: str) -> str:
    """Corta a saida para nao estourar o contexto do modelo."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n... [saida truncada: {len(text)} caracteres no total]"


def _docker_command(code_path: Path, workdir: Path, settings, container_name: str) -> list[str]:
    """Monta o comando `docker run` restrito para executar o codigo."""
    return [
        "docker",
        "run",
        "--rm",
        "-i",
        "--name", container_name,
        "--network", "none",
        "--memory", settings.sandbox_memory,
        "--cpus", str(settings.sandbox_cpus),
        "--pids-limit", str(settings.sandbox_pids_limit),
        "--read-only",
        "--tmpfs", "/tmp",
        "--workdir", "/workspace",
        "-v", f"{workdir}:/workspace:ro",
        settings.sandbox_image,
        "python", "-I", str(code_path.name),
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
def run_python(code: str) -> str:
    """Executa codigo Python arbitrario em um container Docker isolado.

    Use para calcular, processar dados ou testar ideias que exigram computacao.
    O codigo roda sem rede, com filesystem efemero e limites de CPU/memoria.
    Retorna stdout+stderr, o codigo de saida e um aviso se a saida for truncada.

    Args:
        code: Codigo Python completo a executar (sem shebang).
    """
    settings = get_settings()

    if not shutil.which("docker"):
        return "Erro: Docker nao encontrado no PATH. Instale e inicie o Docker Desktop."

    container_name = f"darwin-sandbox-{uuid.uuid4().hex[:12]}"

    with tempfile.TemporaryDirectory(prefix="darwin_sandbox_") as tmp:
        workdir = Path(tmp)
        code_path = workdir / "main.py"
        code_path.write_text(code, encoding="utf-8")

        cmd = _docker_command(code_path, workdir, settings, container_name)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=settings.sandbox_timeout,
            )
        except subprocess.TimeoutExpired:
            _kill_container(container_name)
            return f"Erro: execucao excedeu o timeout de {settings.sandbox_timeout}s e foi interrompida."
        except FileNotFoundError:
            return "Erro: Docker nao encontrado no PATH."
        except OSError as exc:
            return f"Erro ao executar o sandbox: {exc}"

        output = (proc.stdout or "") + (proc.stderr or "")
        status = "ok" if proc.returncode == 0 else f"falhou (exit code {proc.returncode})"
        if not output.strip():
            return f"[sandbox: {status}]"
        return _truncate(f"[sandbox: {status}]\n{output}")


__all__ = ["run_python"]
