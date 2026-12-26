"""Gestor de git worktrees descartáveis para validação de implementações.

Cada validação roda sobre um worktree próprio criado em **HEAD destacado**
(``git worktree add --detach``) no commit exato da implementação, sob uma raiz
gerenciada (``VALIDATION_WORKTREE_ROOT``), sem fazer checkout de branch nem
tocar na árvore de trabalho, índice ou branches do repositório principal.

Funções puras sobre ``git`` via ``subprocess.run`` (``shell=False``, timeout
curto, ambiente sem variáveis de segredo). Erros viram :class:`WorktreeError`
com mensagem amigável — quem chama decide o fallback/relatório.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from .config import Settings, get_settings
from .workspaces import sanitize_thread_id

GIT_TIMEOUT = 60
GIT_ADD_TIMEOUT = 120
_EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_SECRET_HINTS = ("API_KEY", "TOKEN", "SECRET", "PASSWORD")


class WorktreeError(RuntimeError):
    """Erro amigável do gestor de worktrees (git ausente, ref inválida, etc.)."""


def _git_env() -> dict[str, str]:
    """Ambiente dos comandos git, sem variáveis que pareçam segredos."""
    return {
        key: value
        for key, value in os.environ.items()
        if not any(hint in key.upper() for hint in _SECRET_HINTS)
    }


def _run_git(
    repo: Path,
    args: list[str],
    *,
    timeout: int = GIT_TIMEOUT,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Executa ``git`` em ``repo`` sem shell; erros de SO/timeout viram WorktreeError."""
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_git_env(),
            timeout=timeout,
            check=False,
            input=input_text,
        )
    except FileNotFoundError as exc:
        raise WorktreeError("git não encontrado no PATH; instale o git para validar") from exc
    except subprocess.TimeoutExpired as exc:
        raise WorktreeError(f"git {args[0] if args else ''} excedeu o timeout de {timeout}s") from exc
    except OSError as exc:
        raise WorktreeError(f"falha ao executar git: {exc}") from exc


def resolve_repo_root(settings: Settings | None = None) -> Path:
    """Raiz do repositório git validado (``FILE_TOOLS_ROOT`` ou raiz do pacote).

    Valida com ``git rev-parse --show-toplevel`` e devolve o top-level
    resolvido; falha com mensagem amigável quando não é um repositório git.
    """
    settings = settings or get_settings()
    candidate = (
        Path(settings.file_tools_root).expanduser()
        if settings.file_tools_root
        else Path(__file__).resolve().parents[2]
    )
    try:
        candidate = candidate.resolve()
    except OSError as exc:
        raise WorktreeError(f"não foi possível resolver o repositório '{candidate}': {exc}") from exc
    if not candidate.is_dir():
        raise WorktreeError(f"diretório do repositório não encontrado: {candidate}")
    proc = _run_git(candidate, ["rev-parse", "--show-toplevel"])
    lines = (proc.stdout or "").strip().splitlines()
    if proc.returncode != 0 or not lines:
        detail = (proc.stderr or "").strip()[:300]
        suffix = f" ({detail})" if detail else ""
        raise WorktreeError(f"repositório git não encontrado em {candidate}{suffix}")
    return Path(lines[0].strip()).resolve()


def resolve_ref(repo: Path, ref: str) -> str:
    """Resolve branch/tag/commit para o SHA completo do commit.

    Recusa vazio, espaços/caracteres de controle e refs iniciadas por ``-``
    (evita injeção de opção no git).
    """
    raw = (ref or "").strip()
    if not raw:
        raise WorktreeError("referência de implementação vazia")
    if raw.startswith("-"):
        raise WorktreeError(f"referência inválida (não pode começar com '-'): {raw!r}")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise WorktreeError(f"referência inválida (espaços/caracteres de controle): {raw!r}")
    proc = _run_git(repo, ["rev-parse", "--verify", "--quiet", f"{raw}^{{commit}}"])
    lines = (proc.stdout or "").strip().splitlines()
    sha = lines[0].strip() if lines else ""
    if proc.returncode != 0 or not sha:
        raise WorktreeError(f"referência git não encontrada ou não aponta para um commit: {raw}")
    return sha


def _try_resolve_ref(repo: Path, ref: str) -> str | None:
    try:
        return resolve_ref(repo, ref)
    except WorktreeError:
        return None


def resolve_base(
    repo: Path,
    base_ref: str | None,
    impl_sha: str,
    settings: Settings | None = None,
) -> tuple[str, str, str | None]:
    """Resolve a base do diff e o merge-base com a implementação.

    Ordem quando ``base_ref`` não é informada: ``VALIDATION_DEFAULT_BASE``,
    ``develop``, ``origin/main``, ``main`` e, por fim, o commit pai
    (``impl_sha^``). Sem pai (commit raiz), devolve ``("", "", None)`` — o
    chamador registra a limitação e o diff usa a árvore vazia.
    """
    settings = settings or get_settings()
    explicit = (base_ref or "").strip()
    if explicit:
        base_label = explicit
        base_sha = resolve_ref(repo, explicit)
    else:
        candidates: list[str] = []
        for candidate in (
            settings.validation_default_base,
            "develop",
            "origin/main",
            "main",
        ):
            candidate = (candidate or "").strip()
            if candidate and candidate not in candidates:
                candidates.append(candidate)
        base_label = ""
        base_sha = ""
        for candidate in candidates:
            sha = _try_resolve_ref(repo, candidate)
            if sha:
                base_label, base_sha = candidate, sha
                break
        if not base_sha:
            parent = _try_resolve_ref(repo, f"{impl_sha}^")
            if parent is None:
                return ("", "", None)
            base_label = f"{impl_sha[:12]}^"
            base_sha = parent

    proc = _run_git(repo, ["merge-base", base_sha, impl_sha])
    lines = (proc.stdout or "").strip().splitlines()
    merge_base = lines[0].strip() if proc.returncode == 0 and lines else base_sha
    return (base_label, base_sha, merge_base)


def create_worktree(
    repo: Path,
    impl_sha: str,
    run_id: str,
    settings: Settings | None = None,
) -> Path:
    """Cria worktree descartável em HEAD destacado no commit ``impl_sha``."""
    settings = settings or get_settings()
    repo_path = Path(repo).resolve()
    root = Path(settings.validation_worktree_root).expanduser().resolve()
    git_dir = repo_path / ".git"
    if root.is_relative_to(repo_path) and not root.is_relative_to(git_dir):
        raise WorktreeError(
            "VALIDATION_WORKTREE_ROOT não pode ficar dentro do working tree do "
            f"repositório validado ({repo_path})"
        )
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WorktreeError(f"não foi possível criar a raiz de worktrees '{root}': {exc}") from exc

    safe = sanitize_thread_id(str(run_id)) or "run"
    target = root / f"validation-{safe}-{uuid.uuid4().hex[:6]}"
    proc = _run_git(
        repo_path,
        ["worktree", "add", "--detach", str(target), str(impl_sha)],
        timeout=GIT_ADD_TIMEOUT,
    )
    if proc.returncode != 0 or not target.exists():
        detail = (proc.stderr or proc.stdout or "").strip()[:500]
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        raise WorktreeError(f"não foi possível criar o worktree: {detail or 'erro desconhecido'}")
    return target.resolve()


def diff_context(
    repo: Path,
    merge_base: str | None,
    impl_sha: str,
    settings: Settings | None = None,
) -> tuple[str, list[str]]:
    """Contexto do diff (name-status, stat, unificado truncado) e arquivos alterados."""
    settings = settings or get_settings()
    base = merge_base or _EMPTY_TREE_SHA
    status_proc = _run_git(
        repo, ["diff", "--name-status", base, impl_sha], timeout=GIT_ADD_TIMEOUT
    )
    status_out = (status_proc.stdout or "").strip() if status_proc.returncode == 0 else ""
    files: list[str] = []
    for line in status_out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            path = parts[-1].strip()
            if path:
                files.append(path)

    stat_proc = _run_git(repo, ["diff", "--stat", base, impl_sha], timeout=GIT_ADD_TIMEOUT)
    stat_out = (stat_proc.stdout or "").strip() if stat_proc.returncode == 0 else ""

    full_proc = _run_git(
        repo, ["diff", "--no-color", base, impl_sha], timeout=GIT_ADD_TIMEOUT
    )
    diff_text = (full_proc.stdout if full_proc.returncode == 0 else "") or ""
    max_chars = max(1, int(settings.validation_max_diff_chars))
    total = len(diff_text)
    if total > max_chars:
        diff_text = diff_text[:max_chars] + (
            f"\n... [diff truncado: {total} caracteres no total]"
        )

    sections = [
        "Arquivos alterados:\n" + (status_out or "(nenhum)"),
        "Estatísticas:\n" + (stat_out or "(sem alterações)"),
        "Diff:\n" + (diff_text or "(sem diff)"),
    ]
    return ("\n\n".join(sections), files)


def list_worktrees(repo: Path) -> list[dict[str, object]]:
    """Lista os worktrees registrados no repositório (tolerante a falha)."""
    try:
        proc = _run_git(Path(repo), ["worktree", "list", "--porcelain"])
    except WorktreeError:
        return []
    if proc.returncode != 0:
        return []
    entries: list[dict[str, object]] = []
    current: dict[str, object] = {}
    for raw_line in (proc.stdout or "").splitlines():
        line = raw_line.strip()
        if not line:
            if current:
                entries.append(current)
                current = {}
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            current["path"] = value
        elif key == "HEAD":
            current["head"] = value
        elif key == "branch":
            current["branch"] = value
        elif key == "detached":
            current["detached"] = True
        elif key == "locked":
            current["locked"] = value or True
        elif key == "prunable":
            current["prunable"] = value or True
    if current:
        entries.append(current)
    return entries


def remove_worktree(repo: Path, path: Path | str) -> str | None:
    """Remove o worktree e poda metadados; devolve aviso se ficar retido."""
    repo_path = Path(repo)
    target = Path(path)
    if target.exists():
        proc = _run_git(repo_path, ["worktree", "remove", "--force", str(target)])
        if proc.returncode != 0 or target.exists():
            shutil.rmtree(target, ignore_errors=True)
    warning: str | None = None
    if target.exists():
        warning = f"worktree retido em {target} (não foi possível removê-lo)"
    with contextlib.suppress(WorktreeError):
        _run_git(repo_path, ["worktree", "prune"])
    return warning


__all__ = [
    "WorktreeError",
    "create_worktree",
    "diff_context",
    "list_worktrees",
    "remove_worktree",
    "resolve_base",
    "resolve_ref",
    "resolve_repo_root",
]
