"""Tools de arquivos no host: leitura, busca, escrita e edição (fs-host).

Seis tools nativas (mudança ``host-file-tools``):

Somente leitura (não pausam o grafo — filosofia ``web-fetch``/``deep-research``):

- :func:`read_file` — leitura de texto com paginação por linha (``offset``/``limit``);
- :func:`list_dir` — listagem de diretório (nome e tipo);
- :func:`find_files` — busca de arquivos por padrão glob de nome (recursiva);
- :func:`grep_files` — busca de conteúdo por regex (``caminho:linha: trecho``).

Escrita (pausam o grafo via ``interrupt` e só gravam após aprovação humana —
mesma filosofia de ``terminal-host``):

- :func:`write_file` — cria/substitui arquivo de texto inteiro;
- :func:`edit_file` — substitui ``old_string`` por ``new_string`` (ocorrência
  única, ou todas com ``replace_all``).

Escopo de caminhos (D2): todas as tools resolvem o caminho (``resolve()``
segue symlinks e consome ``..``) e só operam dentro das raízes permitidas —
raiz do projeto (``FILE_TOOLS_ROOT`` ou inferida do pacote) e o workspace de
conversas (``SANDBOX_WORKSPACE_ROOT``). Fora disso, erro amigável sem
operação alguma.

Limites (D5): ``MAX_RESULTS`` correspondências nas buscas, saída truncada em
``MAX_OUTPUT_CHARS``, ``IGNORED_DIRS`` podados no walk, binários recusados.
"""

from __future__ import annotations

import os
import re
from fnmatch import fnmatch
from pathlib import Path

from langchain_core.tools import BaseTool, tool
from langgraph.types import interrupt

from .config import get_settings

MAX_RESULTS = 200
MAX_OUTPUT_CHARS = 20_000
READ_DEFAULT_LIMIT = 500
PREVIEW_CHARS = 500
IGNORED_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__",
    ".pytest_cache", ".ruff_cache", "dist", "build", ".langgraph_api",
}


def _project_root(settings) -> Path:
    """Raiz do projeto: ``FILE_TOOLS_ROOT`` ou inferida do location do pacote."""
    if settings.file_tools_root:
        return Path(settings.file_tools_root).expanduser().resolve()
    # src/darwin/files.py -> parents[2] == raiz do repositório
    inferred = Path(__file__).resolve().parents[2]
    if inferred.is_dir():
        return inferred
    return Path.cwd().resolve()


def allowed_roots(settings=None) -> list[Path]:
    """Raízes permitidas para as tools de arquivos (projeto + workspace)."""
    settings = settings or get_settings()
    roots = [_project_root(settings), Path(settings.sandbox_workspace_root).expanduser().resolve()]
    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def resolve_in_scope(raw: str, settings=None) -> Path | str:
    """Resolve o caminho e valida dentro das raízes permitidas.

    Devolve o ``Path`` resolvido quando válido, ou a mensagem de erro
    (``str``) quando fora do escopo — quem chama devolve ao modelo.
    """
    settings = settings or get_settings()
    candidate = Path(str(raw)).expanduser()
    if not candidate.is_absolute():
        candidate = _project_root(settings) / candidate
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        return f"Erro: não foi possível resolver o caminho '{raw}': {exc}"
    for root in allowed_roots(settings):
        if resolved.is_relative_to(root):
            return resolved
    return f"Erro: caminho fora do escopo permitido (raiz do projeto e workspace de conversa): '{raw}'"


def _rel_display(path: Path, settings) -> str:
    """Caminho relativo a uma das raízes, para exibição nas tools/auditoria."""
    for root in allowed_roots(settings):
        if path.is_relative_to(root):
            try:
                return str(path.relative_to(root))
            except ValueError:
                pass
    return str(path)


def _truncate_output(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n... [saida truncada: {len(text)} caracteres no total]"


def _read_text(target: Path) -> str | None:
    """Lê utf-8; ``None`` quando binário ou ilegível (chamador trata)."""
    try:
        return target.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def _walk_files(root: Path):
    """Percorre arquivos de ``root`` podando ``IGNORED_DIRS``; nomes ordenados."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        for name in sorted(filenames):
            yield Path(dirpath) / name


# ---------------------------------------------------------------------------
# Somente leitura (sem aprovação)
# ---------------------------------------------------------------------------


@tool
def read_file(path: str, offset: int = 0, limit: int = READ_DEFAULT_LIMIT) -> str:
    """Lê um arquivo de texto com paginação por linha (somente leitura).

    Use para inspecionar código/configs antes de editar ou responder.
    Devolve as linhas numeradas (``n: conteúdo``) do trecho pedido; arquivos
    binários são recusados com explicação.

    Args:
        path: Caminho do arquivo (relativo à raiz do projeto ou absoluto no escopo).
        offset: Número da linha (0-based) onde começar a ler.
        limit: Máximo de linhas a devolver (padrão 500).
    """
    settings = get_settings()
    target = resolve_in_scope(path, settings)
    if isinstance(target, str):
        return target
    if not target.exists():
        return f"Erro: arquivo não encontrado: {path}"
    if not target.is_file():
        return f"Erro: não é um arquivo: {path}"
    content = _read_text(target)
    if content is None:
        return f"Erro: arquivo não textual (binário): {path}"
    lines = content.splitlines()
    offset = max(0, offset)
    limit = max(1, limit)
    selected = lines[offset : offset + limit]
    if not selected:
        return f"[read: ok] {path}: nenhuma linha a partir de {offset} (arquivo tem {len(lines)} linhas)"
    numbered = "\n".join(f"{offset + i + 1}: {line}" for i, line in enumerate(selected))
    header = f"[read: ok] {path} (linhas {offset + 1}-{offset + len(selected)} de {len(lines)})"
    return _truncate_output(f"{header}\n{numbered}")


@tool
def list_dir(path: str = ".") -> str:
    """Lista as entradas de um diretório: nome e tipo (somente leitura).

    Args:
        path: Caminho do diretório (padrão: raiz do projeto).
    """
    settings = get_settings()
    target = resolve_in_scope(path, settings)
    if isinstance(target, str):
        return target
    if not target.exists():
        return f"Erro: caminho não existe: {path}"
    if not target.is_dir():
        return f"Erro: não é um diretório: {path}"
    try:
        entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    except OSError as exc:
        return f"Erro ao listar {path}: {exc}"
    lines = [f"{'[dir] ' if p.is_dir() else '[arq] '}{p.name}" for p in entries[:MAX_RESULTS]]
    truncated = len(entries) > MAX_RESULTS
    header = f"[list: ok] {target.name or target} ({len(entries)} entradas{' — truncado' if truncated else ''}):"
    return _truncate_output(header + "\n" + "\n".join(lines))


@tool
def find_files(pattern: str, path: str = ".") -> str:
    """Busca arquivos por padrão glob de nome, recursivamente (somente leitura).

    Exemplos: ``*.py``, ``test_*.md``. Ignora ``.git``, ``.venv``,
    ``node_modules``, caches e similares; limita a ``MAX_RESULTS`` (200).

    Args:
        pattern: Padrão glob aplicado ao nome do arquivo.
        path: Diretório onde buscar (padrão: raiz do projeto).
    """
    settings = get_settings()
    target = resolve_in_scope(path, settings)
    if isinstance(target, str):
        return target
    if not target.is_dir():
        return f"Erro: diretório não encontrado: {path}"
    matches: list[str] = []
    truncated = False
    for file_path in _walk_files(target):
        if fnmatch(file_path.name, pattern):
            if len(matches) >= MAX_RESULTS:
                truncated = True
                break
            matches.append(file_path.relative_to(target).as_posix())
    if not matches:
        return f"[find: ok] nenhum arquivo correspondente a '{pattern}'"
    header = f"[find: ok] {len(matches)} arquivo(s) para '{pattern}'{' — truncado, há mais' if truncated else ''}:"
    return _truncate_output(header + "\n" + "\n".join(matches))


@tool
def grep_files(pattern: str, path: str = ".") -> str:
    """Busca um padrão regex no conteúdo de arquivos textuais (somente leitura).

    Devolve as ocorrências como ``caminho:linha: trecho`` (limitado a
    ``MAX_RESULTS``). Ignora binários e diretórios de controle/caches.

    Args:
        pattern: Expressão regular a procurar.
        path: Diretório onde buscar (padrão: raiz do projeto).
    """
    try:
        regex = re.compile(pattern)
    except re.error as exc:
        return f"Erro: regex inválida ('{pattern}'): {exc}"
    settings = get_settings()
    target = resolve_in_scope(path, settings)
    if isinstance(target, str):
        return target
    if not target.is_dir():
        return f"Erro: diretório não encontrado: {path}"
    matches: list[str] = []
    truncated = False
    for file_path in _walk_files(target):
        content = _read_text(file_path)
        if content is None:
            continue  # binário ou ilegível: pula
        rel = file_path.relative_to(target).as_posix()
        for number, line in enumerate(content.splitlines(), start=1):
            if regex.search(line):
                if len(matches) >= MAX_RESULTS:
                    truncated = True
                    break
                matches.append(f"{rel}:{number}: {line.strip()[:120]}")
        if truncated:
            break
    if not matches:
        return f"[grep: ok] nenhuma ocorrência de '{pattern}'"
    header = f"[grep: ok] {len(matches)} ocorrência(s) de '{pattern}'{' — truncado, há mais' if truncated else ''}:"
    return _truncate_output(header + "\n" + "\n".join(matches))


# ---------------------------------------------------------------------------
# Escrita (com aprovação humana via interrupt)
# ---------------------------------------------------------------------------


def _file_approval(operation: str, rel_path: str, preview) -> bool:
    """Pausa o grafo e devolve a decisão do usuário (True = aprova)."""
    decision = interrupt(
        {"type": "file_approval", "operation": operation, "path": rel_path, "preview": preview}
    )
    return bool(decision)


@tool
def write_file(path: str, content: str) -> str:
    """Cria ou substitui um arquivo de texto inteiro (requer aprovação do usuário).

    A operação pausa o grafo e mostra o caminho + preview do conteúdo; em
    caso de recusa, não grava nada. Cria diretórios-pai quando necessário.

    Args:
        path: Caminho do arquivo (raiz do projeto ou workspace de conversa).
        content: Conteúdo completo do arquivo (utf-8).
    """
    settings = get_settings()
    target = resolve_in_scope(path, settings)
    if isinstance(target, str):
        return target
    if target.is_dir():
        return f"Erro: '{path}' é um diretório; aponte para um arquivo"
    rel = _rel_display(target, settings)
    preview = content[:PREVIEW_CHARS] + ("…" if len(content) > PREVIEW_CHARS else "")
    if not _file_approval("write", rel, preview):
        return (
            f"Escrita do arquivo '{rel}' REJEITADA pelo usuario. Nao repita a mesma "
            "escrita; pergunte ao usuario ou siga por outro caminho."
        )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    except OSError as exc:
        return f"Erro ao gravar '{rel}': {exc}"
    return f"[write: ok] arquivo '{rel}' gravado ({len(content)} caracteres)"


@tool
def edit_file(path: str, old_string: str, new_string: str, replace_all: bool = False) -> str:
    """Substitui texto exato em um arquivo existente (requer aprovação do usuário).

    ``old_string`` deve ocorrer uma única vez (use ``replace_all`` para todas).
    Validação antes da aprovação: alvo ausente ou ocorrências múltiplas sem
    ``replace_all`` devolvem erro sem pausar o grafo nem alterar o arquivo.

    Args:
        path: Caminho do arquivo (raiz do projeto ou workspace de conversa).
        old_string: Texto exato a substituir (inclui espaçamento/quebras).
        new_string: Texto de substituição.
        replace_all: Substituir todas as ocorrências (padrão False).
    """
    settings = get_settings()
    target = resolve_in_scope(path, settings)
    if isinstance(target, str):
        return target
    if not target.is_file():
        return f"Erro: arquivo não encontrado: {path}"
    content = _read_text(target)
    if content is None:
        return f"Erro: arquivo não textual (binário): {path}"
    count = content.count(old_string)
    if count == 0:
        return (
            f"Erro: texto não encontrado em '{path}' (nada foi alterado). "
            "Confira o conteúdo exato, incluindo espaçamento e quebras de linha."
        )
    if count > 1 and not replace_all:
        return (
            f"Erro: o texto ocorre {count} vezes em '{path}'; use replace_all=True "
            "para substituir todas (nada foi alterado)."
        )
    rel = _rel_display(target, settings)
    preview = {
        "old": old_string[:PREVIEW_CHARS],
        "new": new_string[:PREVIEW_CHARS],
        "occurrences": count,
    }
    if not _file_approval("edit", rel, preview):
        return (
            f"Edição do arquivo '{rel}' REJEITADA pelo usuario. Nao repita a mesma "
            "edição; pergunte ao usuario ou siga por outro caminho."
        )
    new_content = content.replace(old_string, new_string) if replace_all else content.replace(old_string, new_string, 1)
    try:
        target.write_text(new_content, encoding="utf-8")
    except OSError as exc:
        return f"Erro ao editar '{rel}': {exc}"
    applied = count if replace_all else 1
    return f"[edit: ok] '{rel}': {applied} substituição(ões) aplicada(s)"


def _resolve_in_root(root: Path, raw: str) -> Path | str:
    """Resolve ``raw`` dentro de ``root`` (raiz já resolvida); erro em escape."""
    candidate = Path(str(raw)).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        return f"Erro: não foi possível resolver o caminho '{raw}': {exc}"
    if resolved == root or resolved.is_relative_to(root):
        return resolved
    return f"Erro: caminho fora do escopo permitido (worktree da validação): '{raw}'"


def make_scoped_read_tools(root: Path) -> dict[str, BaseTool]:
    """Tools somente leitura fechadas sobre ``root`` (worktree da validação).

    Mesmos nomes, parâmetros e formatação das tools globais de leitura, mas o
    escopo é apenas a raiz informada (caminhos absolutos, ``..`` e symlinks
    que escapem são recusados). Não expõe nenhuma tool de escrita/execução.
    """
    base = Path(root).expanduser().resolve()

    def _display(target: Path) -> str:
        try:
            rel = target.relative_to(base).as_posix()
        except ValueError:
            return str(target)
        return rel or "."

    @tool
    def read_file(path: str, offset: int = 0, limit: int = READ_DEFAULT_LIMIT) -> str:
        """Lê um arquivo de texto do worktree com paginação por linha (somente leitura).

        Args:
            path: Caminho do arquivo relativo à raiz do worktree.
            offset: Número da linha (0-based) onde começar a ler.
            limit: Máximo de linhas a devolver (padrão 500).
        """
        target = _resolve_in_root(base, path)
        if isinstance(target, str):
            return target
        display = _display(target)
        if not target.exists():
            return f"Erro: arquivo não encontrado: {display}"
        if not target.is_file():
            return f"Erro: não é um arquivo: {display}"
        content = _read_text(target)
        if content is None:
            return f"Erro: arquivo não textual (binário): {display}"
        lines = content.splitlines()
        offset = max(0, offset)
        limit = max(1, limit)
        selected = lines[offset : offset + limit]
        if not selected:
            return f"[read: ok] {display}: nenhuma linha a partir de {offset} (arquivo tem {len(lines)} linhas)"
        numbered = "\n".join(f"{offset + i + 1}: {line}" for i, line in enumerate(selected))
        header = f"[read: ok] {display} (linhas {offset + 1}-{offset + len(selected)} de {len(lines)})"
        return _truncate_output(f"{header}\n{numbered}")

    @tool
    def list_dir(path: str = ".") -> str:
        """Lista as entradas de um diretório do worktree: nome e tipo (somente leitura).

        Args:
            path: Caminho do diretório relativo à raiz do worktree.
        """
        target = _resolve_in_root(base, path)
        if isinstance(target, str):
            return target
        display = _display(target)
        if not target.exists():
            return f"Erro: caminho não existe: {display}"
        if not target.is_dir():
            return f"Erro: não é um diretório: {display}"
        try:
            entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except OSError as exc:
            return f"Erro ao listar {display}: {exc}"
        lines = [f"{'[dir] ' if p.is_dir() else '[arq] '}{p.name}" for p in entries[:MAX_RESULTS]]
        truncated = len(entries) > MAX_RESULTS
        header = f"[list: ok] {display} ({len(entries)} entradas{' — truncado' if truncated else ''}):"
        return _truncate_output(header + "\n" + "\n".join(lines))

    @tool
    def find_files(pattern: str, path: str = ".") -> str:
        """Busca arquivos por padrão glob de nome, recursivamente (somente leitura).

        Args:
            pattern: Padrão glob aplicado ao nome do arquivo (ex.: ``*.py``).
            path: Diretório do worktree onde buscar.
        """
        target = _resolve_in_root(base, path)
        if isinstance(target, str):
            return target
        display = _display(target)
        if not target.is_dir():
            return f"Erro: diretório não encontrado: {display}"
        matches: list[str] = []
        truncated = False
        for file_path in _walk_files(target):
            if fnmatch(file_path.name, pattern):
                if len(matches) >= MAX_RESULTS:
                    truncated = True
                    break
                matches.append(file_path.relative_to(target).as_posix())
        if not matches:
            return f"[find: ok] nenhum arquivo correspondente a '{pattern}'"
        header = f"[find: ok] {len(matches)} arquivo(s) para '{pattern}'{' — truncado, há mais' if truncated else ''}:"
        return _truncate_output(header + "\n" + "\n".join(matches))

    @tool
    def grep_files(pattern: str, path: str = ".") -> str:
        """Busca um padrão regex no conteúdo de arquivos textuais do worktree (somente leitura).

        Args:
            pattern: Expressão regular a procurar.
            path: Diretório do worktree onde buscar.
        """
        try:
            regex = re.compile(pattern)
        except re.error as exc:
            return f"Erro: regex inválida ('{pattern}'): {exc}"
        target = _resolve_in_root(base, path)
        if isinstance(target, str):
            return target
        display = _display(target)
        if not target.is_dir():
            return f"Erro: diretório não encontrado: {display}"
        matches: list[str] = []
        truncated = False
        for file_path in _walk_files(target):
            content = _read_text(file_path)
            if content is None:
                continue
            rel = file_path.relative_to(target).as_posix()
            for number, line in enumerate(content.splitlines(), start=1):
                if regex.search(line):
                    if len(matches) >= MAX_RESULTS:
                        truncated = True
                        break
                    matches.append(f"{rel}:{number}: {line.strip()[:120]}")
            if truncated:
                break
        if not matches:
            return f"[grep: ok] nenhuma ocorrência de '{pattern}'"
        header = f"[grep: ok] {len(matches)} ocorrência(s) de '{pattern}'{' — truncado, há mais' if truncated else ''}:"
        return _truncate_output(header + "\n" + "\n".join(matches))

    return {
        "read_file": read_file,
        "list_dir": list_dir,
        "find_files": find_files,
        "grep_files": grep_files,
    }


__all__ = [
    "allowed_roots",
    "edit_file",
    "find_files",
    "grep_files",
    "list_dir",
    "make_scoped_read_tools",
    "read_file",
    "resolve_in_scope",
    "write_file",
]