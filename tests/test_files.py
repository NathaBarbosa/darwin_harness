"""Testes das tools de arquivos no host (fs-host): escopo, leitura e escrita."""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

from pathlib import Path

import pytest

from darwin import files
from darwin.files import (
    edit_file,
    find_files,
    grep_files,
    list_dir,
    make_scoped_read_tools,
    read_file,
    resolve_in_scope,
    write_file,
)


@pytest.fixture()
def sandbox_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Raiz do projeto = tmp/proj; workspace = tmp/ws (isolado do home real)."""
    project = tmp_path / "proj"
    (project / "src").mkdir(parents=True)
    (project / "src" / "a.py").write_text("linha 1\nlinha 2\nlinha 3\n", encoding="utf-8")
    (project / "README.md").write_text("# Título\n\nCorpo do readme.\n", encoding="utf-8")
    (project / ".git").mkdir()  # diretório ignorado nas buscas
    (project / ".git" / "config").write_text("x", encoding="utf-8")
    monkeypatch.setenv("FILE_TOOLS_ROOT", str(project))
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(tmp_path / "ws"))
    return project


def _patch_interrupt(monkeypatch: pytest.MonkeyPatch, decision) -> list:
    """Mocka interrupt registrando payloads; devolve a lista."""
    seen: list = []

    def fake_interrupt(payload):
        seen.append(payload)
        return decision

    monkeypatch.setattr(files, "interrupt", fake_interrupt)
    return seen


# --------------------------------------------------------------------------
# Escopo de caminhos (task 1.1)
# --------------------------------------------------------------------------


def test_resolve_in_scope_allows_project_relative(sandbox_root: Path) -> None:
    result = resolve_in_scope("src/a.py")
    assert isinstance(result, Path)
    assert result == sandbox_root / "src" / "a.py"


def test_resolve_in_scope_blocks_traversal(sandbox_root: Path) -> None:
    result = resolve_in_scope("../../fora.txt")
    assert isinstance(result, str) and "fora do escopo" in result


def test_resolve_in_scope_blocks_absolute_outside(sandbox_root: Path, tmp_path: Path) -> None:
    outside = tmp_path.parent / "definitivamente-fora.txt"
    result = resolve_in_scope(str(outside))
    assert isinstance(result, str) and "fora do escopo" in result


def test_resolve_in_scope_allows_workspace(sandbox_root: Path, tmp_path: Path) -> None:
    # sandbox_root aponta SANDBOX_WORKSPACE_ROOT para tmp_path/ws (isolado)
    ws = tmp_path / "ws" / "thread-1"
    ws.mkdir(parents=True)
    report = ws / "report.md"
    report.write_text("x", encoding="utf-8")
    result = resolve_in_scope(str(report))
    assert isinstance(result, Path) and result == report


@pytest.mark.skipif(os.name == "nt", reason="symlink no Windows exige privilégio")
def test_resolve_in_scope_blocks_symlink_escape(sandbox_root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "segredo.txt").write_text("s", encoding="utf-8")
    (sandbox_root / "link").symlink_to(outside, target_is_directory=True)

    result = resolve_in_scope("link/segredo.txt")

    assert isinstance(result, str) and "fora do escopo" in result


# --------------------------------------------------------------------------
# read_file (task 2.1)
# --------------------------------------------------------------------------


def test_read_file_pagination(sandbox_root: Path) -> None:
    result = read_file.invoke({"path": "src/a.py", "offset": 1, "limit": 1})
    assert "[read: ok]" in result
    assert "2: linha 2" in result
    assert "linha 1" not in result


def test_read_file_missing(sandbox_root: Path) -> None:
    result = read_file.invoke({"path": "nao_existe.txt"})
    assert "não encontrado" in result


def test_read_file_binary(sandbox_root: Path) -> None:
    (sandbox_root / "bin.dat").write_bytes(b"\x00\x01\x02\xff")
    result = read_file.invoke({"path": "bin.dat"})
    assert "binário" in result


def test_read_file_out_of_scope(sandbox_root: Path) -> None:
    result = read_file.invoke({"path": "../../etc/passwd"})
    assert "fora do escopo" in result


# --------------------------------------------------------------------------
# list_dir e find_files (task 2.2)
# --------------------------------------------------------------------------


def test_list_dir(sandbox_root: Path) -> None:
    result = list_dir.invoke({"path": "."})
    assert "[list: ok]" in result
    assert "src" in result
    assert "README.md" in result


def test_list_dir_invalid(sandbox_root: Path) -> None:
    result = list_dir.invoke({"path": "src/a.py"})
    assert "não é um diretório" in result


def test_find_files_glob(sandbox_root: Path) -> None:
    result = find_files.invoke({"pattern": "*.py"})
    assert "[find: ok]" in result
    assert "src/a.py" in result  # caminho posix, estável entre SOs


def test_find_files_ignores_control_dirs(sandbox_root: Path) -> None:
    result = find_files.invoke({"pattern": "config"})  # existe em .git/config
    assert "nenhum arquivo" in result


def test_find_files_truncates_at_limit(sandbox_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "MAX_RESULTS", 2)
    for i in range(4):
        (sandbox_root / f"f{i}.txt").write_text("x", encoding="utf-8")

    result = find_files.invoke({"pattern": "*.txt"})

    assert "truncado" in result
    assert result.count(".txt") >= 2


# --------------------------------------------------------------------------
# grep_files (task 2.3)
# --------------------------------------------------------------------------


def test_grep_files_matches(sandbox_root: Path) -> None:
    result = grep_files.invoke({"pattern": r"linha 2"})
    assert "[grep: ok]" in result
    assert "src/a.py:2: linha 2" in result


def test_grep_files_no_match(sandbox_root: Path) -> None:
    result = grep_files.invoke({"pattern": "xyzinexistente"})
    assert "nenhuma ocorrência" in result


def test_grep_files_invalid_regex(sandbox_root: Path) -> None:
    result = grep_files.invoke({"pattern": "[unclosed"})
    assert "regex inválida" in result.lower()


def test_grep_files_skips_binaries(sandbox_root: Path) -> None:
    (sandbox_root / "bin.dat").write_bytes(b"linha 2 \x00\xff")
    result = grep_files.invoke({"pattern": "linha 2"})
    assert "bin.dat" not in result  # binário pulado
    assert "src/a.py:2:" in result  # textual continua casando


# --------------------------------------------------------------------------
# write_file (task 3.1)
# --------------------------------------------------------------------------


def test_write_file_approved(sandbox_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _patch_interrupt(monkeypatch, True)

    result = write_file.invoke({"path": "novo.txt", "content": "olá"})

    assert "[write: ok]" in result
    assert "novo.txt" in result
    assert (sandbox_root / "novo.txt").read_text(encoding="utf-8") == "olá"
    assert seen and seen[0]["type"] == "file_approval" and seen[0]["operation"] == "write"


def test_write_file_rejected(sandbox_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_interrupt(monkeypatch, False)

    result = write_file.invoke({"path": "novo.txt", "content": "olá"})

    assert "REJEITADA" in result
    assert not (sandbox_root / "novo.txt").exists()


def test_write_file_creates_parents(sandbox_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_interrupt(monkeypatch, True)

    result = write_file.invoke({"path": "sub/dir/f.txt", "content": "x"})

    assert "[write: ok]" in result
    assert (sandbox_root / "sub" / "dir" / "f.txt").exists()


def test_write_file_out_of_scope_does_not_interrupt(
    sandbox_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _patch_interrupt(monkeypatch, True)

    result = write_file.invoke({"path": "../../fora.txt", "content": "x"})

    assert "fora do escopo" in result
    assert seen == []  # validação antes de pausar o grafo


# --------------------------------------------------------------------------
# edit_file (task 3.2)
# --------------------------------------------------------------------------


def test_edit_file_single_approved(sandbox_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _patch_interrupt(monkeypatch, True)

    result = edit_file.invoke(
        {"path": "src/a.py", "old_string": "linha 2", "new_string": "linha DOIS"}
    )

    assert "[edit: ok]" in result
    assert "linha DOIS" in (sandbox_root / "src" / "a.py").read_text(encoding="utf-8")
    assert seen[0]["operation"] == "edit"


def test_edit_file_multiple_without_replace_all(
    sandbox_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (sandbox_root / "dup.txt").write_text("a\na\na\n", encoding="utf-8")
    seen = _patch_interrupt(monkeypatch, True)

    result = edit_file.invoke({"path": "dup.txt", "old_string": "a", "new_string": "b"})

    assert "3 vezes" in result
    assert seen == []  # erro de semantics antes do interrupt
    assert (sandbox_root / "dup.txt").read_text(encoding="utf-8") == "a\na\na\n"


def test_edit_file_replace_all(sandbox_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (sandbox_root / "dup.txt").write_text("a a a\n", encoding="utf-8")
    _patch_interrupt(monkeypatch, True)

    result = edit_file.invoke(
        {"path": "dup.txt", "old_string": "a", "new_string": "b", "replace_all": True}
    )

    assert "[edit: ok]" in result
    assert (sandbox_root / "dup.txt").read_text(encoding="utf-8") == "b b b\n"


def test_edit_file_not_found(sandbox_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _patch_interrupt(monkeypatch, True)

    result = edit_file.invoke({"path": "src/a.py", "old_string": "zin", "new_string": "x"})

    assert "não encontrado" in result
    assert seen == []
    assert "linha 1" in (sandbox_root / "src" / "a.py").read_text(encoding="utf-8")  # intacto


def test_edit_file_rejected(sandbox_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_interrupt(monkeypatch, False)

    result = edit_file.invoke({"path": "src/a.py", "old_string": "linha 1", "new_string": "x"})

    assert "REJEITADA" in result
    assert "linha 1" in (sandbox_root / "src" / "a.py").read_text(encoding="utf-8")  # intacto


# --------------------------------------------------------------------------
# Tools com escopo no worktree (validacao-implementacao, task 1.2)
# --------------------------------------------------------------------------


@pytest.fixture()
def scoped_root(tmp_path: Path) -> Path:
    root = tmp_path / "worktree"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("linha 1\nlinha 2\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("x", encoding="utf-8")
    return root


def test_scoped_tools_expose_only_read_only_tools(scoped_root: Path) -> None:
    tools = make_scoped_read_tools(scoped_root)
    assert set(tools) == {"read_file", "list_dir", "find_files", "grep_files"}
    assert all(not hasattr(tool, "interrupt") for tool in tools.values())
    assert {"write_file", "edit_file", "run_terminal", "run_python"}.isdisjoint(tools)


def test_scoped_read_file_reads_inside_root(scoped_root: Path) -> None:
    tools = make_scoped_read_tools(scoped_root)
    result = tools["read_file"].invoke({"path": "src/app.py"})
    assert "[read: ok] src/app.py" in result
    assert "2: linha 2" in result


def test_scoped_tools_block_traversal_and_absolute_outside(
    scoped_root: Path, tmp_path: Path
) -> None:
    tools = make_scoped_read_tools(scoped_root)
    outside = tmp_path / "fora.txt"
    outside.write_text("segredo", encoding="utf-8")

    traversal = tools["read_file"].invoke({"path": "../fora.txt"})
    absolute = tools["read_file"].invoke({"path": str(outside)})
    list_outside = tools["list_dir"].invoke({"path": str(tmp_path)})

    assert "fora do escopo" in traversal
    assert "fora do escopo" in absolute
    assert "fora do escopo" in list_outside


@pytest.mark.skipif(os.name == "nt", reason="symlink no Windows exige privilégio")
def test_scoped_tools_block_symlink_escape(scoped_root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "segredo.txt").write_text("s", encoding="utf-8")
    (scoped_root / "link").symlink_to(outside, target_is_directory=True)

    result = make_scoped_read_tools(scoped_root)["read_file"].invoke(
        {"path": "link/segredo.txt"}
    )

    assert "fora do escopo" in result


def test_scoped_search_tools_work_and_ignore_control_dirs(scoped_root: Path) -> None:
    tools = make_scoped_read_tools(scoped_root)

    listed = tools["list_dir"].invoke({"path": "."})
    assert "[list: ok]" in listed and "src" in listed

    found = tools["find_files"].invoke({"pattern": "*.py"})
    assert "src/app.py" in found

    config = tools["find_files"].invoke({"pattern": "config"})
    assert "nenhum arquivo" in config  # .git ignorado

    grepped = tools["grep_files"].invoke({"pattern": "linha 2"})
    assert "src/app.py:2: linha 2" in grepped


def test_scoped_tools_do_not_use_global_roots(
    scoped_root: Path, sandbox_root: Path
) -> None:
    # O global aponta para sandbox_root; o escopo deve ler apenas scoped_root.
    tools = make_scoped_read_tools(scoped_root)
    result = tools["read_file"].invoke({"path": "README.md"})
    assert "não encontrado" in result