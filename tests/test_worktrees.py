"""Testes do gestor de git worktrees (repositórios temporários reais)."""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from darwin import worktrees
from darwin.config import get_settings
from darwin.worktrees import (
    WorktreeError,
    create_worktree,
    diff_context,
    list_worktrees,
    remove_worktree,
    resolve_base,
    resolve_ref,
    resolve_repo_root,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git não disponível")


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} falhou: {proc.stderr or proc.stdout}")
    return proc.stdout.strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True)
    _git(repo, "init")
    _git(repo, "config", "user.name", "Teste")
    _git(repo, "config", "user.email", "teste@example.com")
    _git(repo, "config", "commit.gpgsign", "false")


def _commit_file(repo: Path, name: str, content: str, message: str) -> str:
    (repo / name).write_text(content, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture()
def git_repo(tmp_path: Path) -> dict[str, object]:
    repo = tmp_path / "repo"
    _init_repo(repo)
    base_sha = _commit_file(repo, "app.py", "v1\n", "base")
    _git(repo, "branch", "-M", "main")
    _git(repo, "checkout", "-b", "feature/x")
    (repo / "app.py").write_text("v1\nv2\n", encoding="utf-8")
    (repo / "novo.py").write_text("print('novo')\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "implementa")
    feature_sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    return {"repo": repo, "base_sha": base_sha, "feature_sha": feature_sha, "tmp": tmp_path}


def _settings(tmp_path: Path, repo: Path, **overrides):
    values: dict[str, object] = {
        "file_tools_root": str(repo),
        "validation_worktree_root": str(tmp_path / "worktrees"),
        "validation_default_base": "origin/develop",
        "langsmith_tracing": False,
    }
    values.update(overrides)
    return replace(get_settings(), **values)


def test_resolve_repo_root_finds_toplevel(git_repo: dict[str, object], tmp_path: Path) -> None:
    repo = git_repo["repo"]
    sub = repo / "sub" / "dir"
    sub.mkdir(parents=True)
    settings = _settings(tmp_path, repo, file_tools_root=str(sub))

    assert resolve_repo_root(settings) == repo.resolve()


def test_resolve_repo_root_rejects_non_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plain = tmp_path / "sem-git"
    plain.mkdir()
    settings = _settings(tmp_path, plain)
    # A pasta temporária pode estar sob um repo git (ex.: home); simula git fora de repo.
    monkeypatch.setattr(
        worktrees,
        "_run_git",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=128, stdout="", stderr="fatal: not a git repository"
        ),
    )

    with pytest.raises(WorktreeError, match="repositório git"):
        resolve_repo_root(settings)


def test_resolve_ref_resolves_branch_tag_and_commit(git_repo: dict[str, object]) -> None:
    repo = git_repo["repo"]
    feature_sha = git_repo["feature_sha"]
    _git(repo, "tag", "v1", git_repo["base_sha"])

    assert resolve_ref(repo, "feature/x") == feature_sha
    assert resolve_ref(repo, "v1") == git_repo["base_sha"]
    assert resolve_ref(repo, feature_sha[:10]) == feature_sha


@pytest.mark.parametrize("bad_ref", ["", "   ", "nao-existe", "-D", "--help", "feature x", "x\ny"])
def test_resolve_ref_rejects_invalid_refs(git_repo: dict[str, object], bad_ref: str) -> None:
    with pytest.raises(WorktreeError):
        resolve_ref(git_repo["repo"], bad_ref)


def test_resolve_base_explicit(git_repo: dict[str, object]) -> None:
    repo = git_repo["repo"]
    settings = _settings(git_repo["tmp"], repo, validation_default_base="nao-existe")

    label, base_sha, merge_base = resolve_base(repo, "main", git_repo["feature_sha"], settings)

    assert label == "main"
    assert base_sha == git_repo["base_sha"]
    assert merge_base == git_repo["base_sha"]


def test_resolve_base_explicit_invalid_raises(git_repo: dict[str, object]) -> None:
    with pytest.raises(WorktreeError):
        resolve_base(
            git_repo["repo"],
            "nao-existe",
            git_repo["feature_sha"],
            _settings(git_repo["tmp"], git_repo["repo"]),
        )


def test_resolve_base_defaults_fall_back_to_main(git_repo: dict[str, object]) -> None:
    repo = git_repo["repo"]
    # sem origin/develop, sem develop, sem origin/main -> main
    label, base_sha, merge_base = resolve_base(
        repo, None, git_repo["feature_sha"], _settings(git_repo["tmp"], repo)
    )

    assert (label, base_sha, merge_base) == (
        "main",
        git_repo["base_sha"],
        git_repo["base_sha"],
    )


def test_resolve_base_prefers_configured_base_and_develop(git_repo: dict[str, object]) -> None:
    repo = git_repo["repo"]
    _git(repo, "branch", "outra", git_repo["base_sha"])
    settings = _settings(git_repo["tmp"], repo, validation_default_base="outra")

    label, _, _ = resolve_base(repo, None, git_repo["feature_sha"], settings)
    assert label == "outra"

    label, _, _ = resolve_base(
        repo, None, git_repo["feature_sha"], _settings(git_repo["tmp"], repo)
    )
    assert label == "main"


def test_resolve_base_uses_parent_when_no_default_branch(tmp_path: Path) -> None:
    repo = tmp_path / "trunk-repo"
    _init_repo(repo)
    root_sha = _commit_file(repo, "a.txt", "a\n", "root")
    second_sha = _commit_file(repo, "a.txt", "a\nb\n", "second")
    _git(repo, "branch", "-M", "trunk")
    settings = _settings(tmp_path, repo)

    label, base_sha, merge_base = resolve_base(repo, None, second_sha, settings)
    assert label == f"{second_sha[:12]}^"
    assert base_sha == root_sha
    assert merge_base == root_sha

    assert resolve_base(repo, None, root_sha, settings) == ("", "", None)


def test_create_worktree_detached_and_main_tree_intact(git_repo: dict[str, object]) -> None:
    repo = git_repo["repo"]
    tmp = git_repo["tmp"]
    settings = _settings(tmp, repo)
    (repo / "sujo.txt").write_text("não commitado", encoding="utf-8")
    (repo / "app.py").write_text("v1\nalterado sem commit\n", encoding="utf-8")

    path = create_worktree(repo, git_repo["feature_sha"], "thread/1", settings)

    assert path.exists()
    assert path.is_relative_to((tmp / "worktrees").resolve())
    assert path.name.startswith("validation-thread_1-")
    assert _git(path, "rev-parse", "HEAD") == git_repo["feature_sha"]
    assert _git(path, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"  # HEAD destacado
    assert (path / "app.py").read_text(encoding="utf-8") == "v1\nv2\n"
    assert (path / "novo.py").exists()

    # working tree, branch e alterações não commitadas do repo principal intactos
    assert _git(repo, "rev-parse", "main") == git_repo["base_sha"]
    assert _git(repo, "rev-parse", "feature/x") == git_repo["feature_sha"]
    assert (repo / "sujo.txt").read_text(encoding="utf-8") == "não commitado"
    assert "alterado sem commit" in (repo / "app.py").read_text(encoding="utf-8")

    entries = [e for e in list_worktrees(repo) if Path(str(e["path"])).resolve() == path]
    assert entries and entries[0].get("detached") is True


def test_create_worktree_uses_unique_directories(git_repo: dict[str, object]) -> None:
    repo = git_repo["repo"]
    settings = _settings(git_repo["tmp"], repo)

    first = create_worktree(repo, git_repo["feature_sha"], "mesma-thread", settings)
    second = create_worktree(repo, git_repo["feature_sha"], "mesma-thread", settings)

    assert first != second
    assert first.exists() and second.exists()
    remove_worktree(repo, first)
    remove_worktree(repo, second)


def test_create_worktree_rejects_root_inside_repo(git_repo: dict[str, object]) -> None:
    repo = git_repo["repo"]
    settings = _settings(git_repo["tmp"], repo, validation_worktree_root=str(repo / "wt"))

    with pytest.raises(WorktreeError, match="working tree"):
        create_worktree(repo, git_repo["feature_sha"], "run", settings)


def test_remove_worktree_removes_and_prunes(git_repo: dict[str, object]) -> None:
    repo = git_repo["repo"]
    settings = _settings(git_repo["tmp"], repo)
    path = create_worktree(repo, git_repo["feature_sha"], "run", settings)

    warning = remove_worktree(repo, path)

    assert warning is None
    assert not path.exists()
    assert all(Path(str(e["path"])).resolve() != path for e in list_worktrees(repo))


def test_remove_worktree_returns_warning_when_retained(
    git_repo: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = git_repo["repo"]
    settings = _settings(git_repo["tmp"], repo)
    path = create_worktree(repo, git_repo["feature_sha"], "run", settings)
    monkeypatch.setattr(
        worktrees,
        "_run_git",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr="falha"),
    )
    monkeypatch.setattr(worktrees.shutil, "rmtree", lambda *args, **kwargs: None)

    warning = remove_worktree(repo, path)

    assert warning is not None and "retido" in warning
    assert path.exists()


def test_diff_context_lists_files_and_truncates(git_repo: dict[str, object]) -> None:
    repo = git_repo["repo"]
    settings = _settings(git_repo["tmp"], repo, validation_max_diff_chars=20)

    context, files = diff_context(repo, git_repo["base_sha"], git_repo["feature_sha"], settings)

    assert set(files) == {"app.py", "novo.py"}
    assert "Arquivos alterados:" in context
    assert "Estatísticas:" in context
    assert "Diff:" in context
    assert "[diff truncado:" in context


def test_diff_context_root_commit_uses_empty_tree(tmp_path: Path) -> None:
    repo = tmp_path / "root-repo"
    _init_repo(repo)
    root_sha = _commit_file(repo, "unico.txt", "conteudo\n", "root")
    _git(repo, "branch", "-M", "trunk")

    context, files = diff_context(
        repo, None, root_sha, _settings(tmp_path, repo)
    )

    assert files == ["unico.txt"]
    assert "diff --git" in context
