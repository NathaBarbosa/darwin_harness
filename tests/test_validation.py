"""Testes da validação inteligente de implementações em worktrees."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Any, TypedDict

os.environ["LANGSMITH_TRACING"] = "false"

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command
from pydantic import Field

import darwin.validation as validation
from darwin.config import Settings, get_settings
from darwin.files import make_scoped_read_tools
from darwin.validation import (
    VALIDATION_ROLES,
    approval_gate,
    build_adversary_result,
    build_inspector_result,
    build_validation_graph,
    build_validation_report,
    compute_global_outcome,
    extract_json,
    extract_openspec_requirements,
    fallback_single_requirement,
    judge_node,
    judge_requirement,
    make_adversary_node,
    make_cleanup_node,
    make_inspector_node,
    make_intake_node,
    make_plan_checks_node,
    make_report_node,
    make_requirements_node,
    make_run_checks_node,
    make_supervisor_dispatch,
    parse_intake_response,
    run_role_react,
    validate_checks_output,
    validate_citation,
    validate_requirements_output,
    validation_recursion_limit,
)
from darwin.worktrees import WorktreeError

# ---------------------------------------------------------------------------
# 1.1 Configuração (D11)
# ---------------------------------------------------------------------------


def test_validation_settings_defaults() -> None:
    settings = get_settings()
    assert settings.validation_default_base == "origin/develop"
    assert settings.validation_max_requirements == 12
    assert settings.validation_max_parallel == 3
    assert settings.validation_max_tool_calls == 6
    assert settings.validation_max_checks == 5
    assert settings.validation_command_timeout == 120
    assert settings.validation_execute_checks is True
    assert settings.validation_max_diff_chars == 20_000
    assert settings.validation_worktree_root == str(Path.home() / ".darwin" / "worktrees")


def test_validation_settings_parse_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = {
        "VALIDATION_WORKTREE_ROOT": str(tmp_path / "wt"),
        "VALIDATION_DEFAULT_BASE": "main",
        "VALIDATION_MAX_REQUIREMENTS": "4",
        "VALIDATION_MAX_PARALLEL": "2",
        "VALIDATION_MAX_TOOL_CALLS": "3",
        "VALIDATION_MAX_CHECKS": "2",
        "VALIDATION_COMMAND_TIMEOUT": "45",
        "VALIDATION_EXECUTE_CHECKS": "false",
        "VALIDATION_MAX_DIFF_CHARS": "5000",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    settings = get_settings()

    assert settings.validation_worktree_root == str(tmp_path / "wt")
    assert settings.validation_default_base == "main"
    assert settings.validation_max_requirements == 4
    assert settings.validation_max_parallel == 2
    assert settings.validation_max_tool_calls == 3
    assert settings.validation_max_checks == 2
    assert settings.validation_command_timeout == 45
    assert settings.validation_execute_checks is False
    assert settings.validation_max_diff_chars == 5000


def test_validation_settings_on_minimal_settings() -> None:
    """Settings construído em testes antigos sem campos novos herda defaults."""
    settings = Settings(
        nvidia_api_key=None,
        nvidia_base_url=None,
        model_name="m",
        model_temperature=0.5,
        model_top_p=1.0,
        model_max_completion_tokens=1024,
        enable_thinking=True,
        system_prompt="Teste.",
        sandbox_image="img",
        sandbox_timeout=30,
        sandbox_memory="512m",
        sandbox_cpus=1.0,
        sandbox_pids_limit=256,
        sandbox_workspace_root="ws",
        sandbox_max_timeout=120,
        sandbox_max_memory_mb=2048,
        sandbox_tmpfs_size="64m",
        terminal_timeout=60,
        terminal_audit_log="audit.log",
        web_fetch_max_chars=30000,
        research_max_tool_calls=12,
        langsmith_tracing=False,
        langsmith_endpoint="https://example.invalid",
        langsmith_agent_id=None,
        langsmith_agent_environment="local",
    )
    assert settings.validation_max_requirements == 12
    assert settings.validation_execute_checks is True


# ---------------------------------------------------------------------------
# Helpers compartilhados (modelos falsos, repositório git temporário)
# ---------------------------------------------------------------------------

GIT_AVAILABLE = shutil.which("git") is not None


class ScriptedChatModel(BaseChatModel):
    """Modelo falso sequencial: devolve respostas pré-definidas em ordem."""

    responses: list[AIMessage]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])


class RecordingChatModel(BaseChatModel):
    """Modelo falso que registra as mensagens recebidas em cada chamada."""

    responses: list[AIMessage]
    calls: int = 0
    seen: list[list[Any]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "recording"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])


class FailingChatModel(BaseChatModel):
    """Modelo falso que sempre levanta exceção."""

    @property
    def _llm_type(self) -> str:
        return "failing"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise RuntimeError("modelo fora do ar")


def _ai_json(payload: Any) -> AIMessage:
    return AIMessage(content=json.dumps(payload, ensure_ascii=False))


def _tool_call(name: str, args: dict[str, Any], call_id: str = "call-1") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}],
    )


def _settings(tmp_path: Path, repo: Path | None = None, **overrides: Any) -> Any:
    base = get_settings()
    values: dict[str, Any] = {
        "langsmith_tracing": False,
        "file_tools_root": str(repo if repo is not None else tmp_path),
        "validation_worktree_root": str(tmp_path / "worktrees"),
        "validation_default_base": "main",
        "sandbox_workspace_root": str(tmp_path / "ws"),
        "terminal_audit_log": str(tmp_path / "terminal_audit.log"),
        "validation_max_parallel": 1,
        "validation_max_tool_calls": 4,
    }
    values.update(overrides)
    return replace(base, **values)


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
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.name", "Teste")
    _git(repo, "config", "user.email", "teste@example.com")
    _git(repo, "config", "commit.gpgsign", "false")


SPEC_ONE_REQUIREMENT = """# Spec Delta

## ADDED Requirements

### Requirement: Soma correta
O sistema SHALL somar dois numeros corretamente.

#### Scenario: Soma simples
- **WHEN** somar 1 e 2
- **THEN** o resultado deve ser 3
"""


@pytest.fixture()
def git_repo(tmp_path: Path) -> dict[str, Any]:
    if not GIT_AVAILABLE:
        pytest.skip("git indisponível")
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    _git(repo, "branch", "-M", "main")
    base_sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-b", "feature/x")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("def soma(a, b):\n    return a + b\n", encoding="utf-8")
    spec_dir = repo / "openspec" / "changes" / "foo" / "specs" / "val"
    spec_dir.mkdir(parents=True)
    (spec_dir / "spec.md").write_text(SPEC_ONE_REQUIREMENT, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "implementa soma")
    feature_sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "main")
    return {"repo": repo, "base_sha": base_sha, "feature_sha": feature_sha, "tmp": tmp_path}


def _intake_payload(
    impl_ref: str = "feature/x",
    base_ref: str = "main",
    kind: str = "openspec_change",
    name: str = "foo",
    paths: list[str] | None = None,
) -> AIMessage:
    return _ai_json(
        {
            "implementation_ref": impl_ref,
            "base_ref": base_ref,
            "requirements_source": {
                "kind": kind,
                "name": name,
                "paths": paths or [],
            },
        }
    )


# ---------------------------------------------------------------------------
# 3.1 Papéis, loop ReAct e extrator JSON
# ---------------------------------------------------------------------------


def test_validation_roles_registry_and_allowlists() -> None:
    assert set(VALIDATION_ROLES) == {"requisitos", "testador", "inspetor", "adversario"}
    for role in VALIDATION_ROLES.values():
        assert role.system_prompt.strip()
        assert not (set(role.tool_names) & validation.MUTATING_TOOLS)
        assert not (
            set(role.tool_names)
            & {"web_search", "web_fetch", "run_python", "calculator"}
        )
    assert VALIDATION_ROLES["requisitos"].tool_names == ()
    for name in ("testador", "inspetor", "adversario"):
        assert VALIDATION_ROLES[name].tool_names == (
            "read_file",
            "list_dir",
            "find_files",
            "grep_files",
        )


def test_extract_json_tolerates_fences_and_text() -> None:
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('resposta: {"a": [1, 2]} fim') == {"a": [1, 2]}
    assert extract_json("sem json") is None
    assert extract_json("{quebrado}") is None


def test_role_react_executes_allowed_tool_and_returns_final(tmp_path: Path) -> None:
    root = tmp_path / "wt"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("linha 1\nlinha 2\n", encoding="utf-8")
    scoped = make_scoped_read_tools(root)
    model = RecordingChatModel(
        responses=[
            _tool_call("read_file", {"path": "src/app.py"}),
            AIMessage(content='{"ok": true}'),
        ],
        seen=[],
    )

    result = run_role_react(
        "inspetor", model, scoped_tools=scoped, user_input="avalie", budget=3
    )

    assert result == '{"ok": true}'
    assert model.calls == 2
    tool_messages = [m for m in model.seen[1] if isinstance(m, ToolMessage)]
    assert len(tool_messages) == 1
    assert "[read: ok] src/app.py" in tool_messages[0].content


def test_role_react_rejects_tool_outside_allowlist(tmp_path: Path) -> None:
    root = tmp_path / "wt"
    root.mkdir()
    scoped = make_scoped_read_tools(root)
    model = RecordingChatModel(
        responses=[
            _tool_call("run_terminal", {"command": "dir"}),
            AIMessage(content='{"done": true}'),
        ],
        seen=[],
    )

    result = run_role_react(
        "inspetor", model, scoped_tools=scoped, user_input="avalie", budget=3
    )

    assert result == '{"done": true}'
    tool_messages = [m for m in model.seen[1] if isinstance(m, ToolMessage)]
    assert tool_messages and "não permitida" in tool_messages[0].content
    assert "run_terminal" in tool_messages[0].content


def test_role_react_budget_exhausted_forces_summary(tmp_path: Path) -> None:
    root = tmp_path / "wt"
    root.mkdir()
    (root / "a.txt").write_text("conteudo\n", encoding="utf-8")
    scoped = make_scoped_read_tools(root)
    model = RecordingChatModel(
        responses=[
            _tool_call("read_file", {"path": "a.txt"}, "c1"),
            _tool_call("read_file", {"path": "a.txt"}, "c2"),
            AIMessage(content='{"summary": "resumo forcado"}'),
        ],
        seen=[],
    )

    result = run_role_react(
        "inspetor", model, scoped_tools=scoped, user_input="avalie", budget=1
    )

    assert result == '{"summary": "resumo forcado"}'
    force_call = model.seen[2]
    assert any("Orçamento de ferramentas encerrado" in str(m.content) for m in force_call)
    tool_messages = [m for m in force_call if isinstance(m, ToolMessage)]
    assert any("orçamento" in m.content.lower() for m in tool_messages)
    ok_reads = [m for m in tool_messages if "[read: ok]" in m.content]
    assert len(ok_reads) == 1  # a segunda chamada não executou


def test_role_react_unknown_role_raises() -> None:
    with pytest.raises(ValueError):
        run_role_react("hacker", FailingChatModel(), user_input="x")


# ---------------------------------------------------------------------------
# 3.2 Intake e requisitos
# ---------------------------------------------------------------------------


def test_parse_intake_response_valid_and_variants() -> None:
    parsed = parse_intake_response(
        json.dumps(
            {
                "implementation_ref": " feature/x ",
                "base_ref": "main",
                "requirements_source": {"kind": "openspec_change", "name": "foo"},
            }
        )
    )
    assert parsed == {
        "implementation_ref": "feature/x",
        "base_ref": "main",
        "requirements_source": {"kind": "openspec_change", "name": "foo", "paths": []},
    }
    files = parse_intake_response(
        json.dumps(
            {
                "implementation_ref": "abc123",
                "requirements_source": {"kind": "files", "paths": ["spec.md"]},
            }
        )
    )
    assert files is not None and files["base_ref"] == ""
    assert files["requirements_source"]["paths"] == ["spec.md"]
    # inválidos
    assert parse_intake_response("não é json") is None
    assert parse_intake_response(json.dumps({"implementation_ref": ""})) is None
    assert (
        parse_intake_response(
            json.dumps(
                {
                    "implementation_ref": "x",
                    "requirements_source": {"kind": "outro"},
                }
            )
        )
        is None
    )
    assert (
        parse_intake_response(
            json.dumps(
                {
                    "implementation_ref": "x",
                    "requirements_source": {"kind": "files", "paths": []},
                }
            )
        )
        is None
    )
    assert (
        parse_intake_response(
            json.dumps(
                {
                    "implementation_ref": "x",
                    "requirements_source": {"kind": "openspec_spec", "name": "../escape"},
                }
            )
        )
        is None
    )


def test_intake_valid_json_resolves_target(git_repo: dict[str, Any]) -> None:
    repo = git_repo["repo"]
    tmp = git_repo["tmp"]
    settings = _settings(tmp, repo)
    model = ScriptedChatModel(
        responses=[_intake_payload()],
    )
    intake = make_intake_node(model, settings)

    update = intake({"messages": [HumanMessage(content="valide a branch feature/x")]})

    assert "failure" not in update
    target = update["target"]
    assert target["impl_ref"] == "feature/x"
    assert target["impl_sha"] == git_repo["feature_sha"]
    assert target["base_ref"] == "main"
    assert target["base_sha"] == git_repo["base_sha"]
    assert target["merge_base"] == git_repo["base_sha"]
    assert target["source"]["kind"] == "openspec_change"
    assert update["run_id"]


def test_intake_invalid_ref_fails_without_worktree(git_repo: dict[str, Any]) -> None:
    repo = git_repo["repo"]
    settings = _settings(git_repo["tmp"], repo)
    intake = make_intake_node(
        ScriptedChatModel(responses=[_intake_payload(impl_ref="nao-existe")]),
        settings,
    )

    update = intake({"messages": [HumanMessage(content="valide nao-existe")]})

    assert "failure" in update and "não foi possível resolver" in update["failure"]
    assert "worktree_path" not in update
    assert not (git_repo["tmp"] / "worktrees").exists() or not any(
        (git_repo["tmp"] / "worktrees").iterdir()
    )


def test_intake_rejects_leading_dash_ref(git_repo: dict[str, Any]) -> None:
    settings = _settings(git_repo["tmp"], git_repo["repo"])
    intake = make_intake_node(
        ScriptedChatModel(responses=[_intake_payload(impl_ref="--help")]),
        settings,
    )

    update = intake({"messages": [HumanMessage(content="valide --help")]})

    assert "failure" in update


def test_intake_message_without_target_fails(git_repo: dict[str, Any]) -> None:
    settings = _settings(git_repo["tmp"], git_repo["repo"])
    intake = make_intake_node(
        ScriptedChatModel(
            responses=[
                _ai_json(
                    {
                        "implementation_ref": "",
                        "requirements_source": {"kind": "message"},
                    }
                )
            ]
        ),
        settings,
    )

    update = intake({"messages": [HumanMessage(content="revise meu código")]})

    assert "failure" in update and "pedido de validação" in update["failure"]


def test_intake_model_failure_fails_gracefully(git_repo: dict[str, Any]) -> None:
    settings = _settings(git_repo["tmp"], git_repo["repo"])
    intake = make_intake_node(FailingChatModel(), settings)

    update = intake({"messages": [HumanMessage(content="valide feature/x")]})

    assert "failure" in update


def test_intake_empty_message_fails(git_repo: dict[str, Any]) -> None:
    settings = _settings(git_repo["tmp"], git_repo["repo"])
    intake = make_intake_node(ScriptedChatModel(responses=[]), settings)

    update = intake({"messages": []})

    assert "failure" in update and "vazio" in update["failure"]


def test_extract_openspec_requirements_parses_blocks() -> None:
    text = """# Spec

Intro.

### Requirement: Primeiro requisito
O sistema SHALL fazer A.

Detalhes adicionais aqui.

#### Scenario: Caso feliz
- **WHEN** condição X
- **THEN** resultado Y

#### Scenario: Caso de erro
- **WHEN** condição Z
- **THEN** erro W

## Outra seção
```

### Requirement: Segundo requisito
O sistema SHALL fazer B.
"""
    requirements = extract_openspec_requirements(text, "openspec/specs/x/spec.md")

    assert [r["id"] for r in requirements] == ["R1", "R2"]
    first = requirements[0]
    assert first["statement"] == "O sistema SHALL fazer A. Detalhes adicionais aqui."
    assert first["source"] == "openspec/specs/x/spec.md#Requirement: Primeiro requisito"
    assert "Cenários:" in first["acceptance"]
    assert "Caso feliz" in first["acceptance"]
    assert "condição X" in first["acceptance"]
    assert "resultado Y" in first["acceptance"]
    assert "Caso de erro" in first["acceptance"]
    second = requirements[1]
    assert second["statement"] == "O sistema SHALL fazer B."
    assert second["acceptance"] == "Sem cenários explícitos"


def test_extract_openspec_requirements_no_blocks_returns_empty() -> None:
    assert extract_openspec_requirements("# Só prosa\n\nNada aqui.\n", "x.md") == []


def test_validate_requirements_output_valid() -> None:
    raw = {
        "requirements": [
            {"statement": " Deve somar ", "acceptance": " 1+1=2 ", "source": "msg"},
            {"statement": "Deve subtrair"},
        ]
    }
    reqs = validate_requirements_output(raw)
    assert reqs == [
        {
            "id": "R1",
            "statement": "Deve somar",
            "source": "msg",
            "acceptance": "1+1=2",
        },
        {
            "id": "R2",
            "statement": "Deve subtrair",
            "source": "mensagem",
            "acceptance": "Atender ao enunciado",
        },
    ]
    assert validate_requirements_output({"requirements": []}) is None
    assert validate_requirements_output({"requirements": [{"statement": " "}]}) is None
    assert validate_requirements_output({"requirements": "x"}) is None
    assert validate_requirements_output(None) is None


def test_requirements_node_openspec_change_extracts_from_worktree(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    spec = wt / "openspec" / "changes" / "foo" / "specs" / "val" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(SPEC_ONE_REQUIREMENT, encoding="utf-8")
    node = make_requirements_node(FailingChatModel(), _settings(tmp_path))
    state = {
        "worktree_path": str(wt),
        "target": {"source": {"kind": "openspec_change", "name": "foo"}},
    }

    update = node(state)  # type: ignore[arg-type]

    assert "failure" not in update
    reqs = update["requirements"]
    assert len(reqs) == 1 and reqs[0]["id"] == "R1"
    assert "somar dois numeros" in reqs[0]["statement"]
    assert reqs[0]["source"] == "openspec/changes/foo/specs/val/spec.md#Requirement: Soma correta"
    assert update["incomplete"] is False
    assert update["requirements_meta"]["truncated"] is False
    assert update["requirements_meta"]["degraded"] is False


def test_requirements_node_openspec_change_archive_fallback(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    spec = wt / "openspec" / "changes" / "archive" / "2026-01-01-foo" / "specs" / "val" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(SPEC_ONE_REQUIREMENT, encoding="utf-8")
    node = make_requirements_node(FailingChatModel(), _settings(tmp_path))
    state = {
        "worktree_path": str(wt),
        "target": {"source": {"kind": "openspec_change", "name": "foo"}},
    }

    update = node(state)  # type: ignore[arg-type]

    assert "failure" not in update and len(update["requirements"]) == 1


def test_requirements_node_openspec_spec_missing_source_fails(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    wt.mkdir()
    node = make_requirements_node(FailingChatModel(), _settings(tmp_path))
    state = {
        "worktree_path": str(wt),
        "target": {"source": {"kind": "openspec_spec", "name": "foo"}},
    }

    update = node(state)  # type: ignore[arg-type]

    assert "failure" in update and "não encontrada" in update["failure"]


def test_requirements_node_openspec_spec_without_blocks_fails(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    spec = wt / "openspec" / "specs" / "foo" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text("# Spec sem requisitos\n\nSó texto.\n", encoding="utf-8")
    node = make_requirements_node(FailingChatModel(), _settings(tmp_path))
    state = {
        "worktree_path": str(wt),
        "target": {"source": {"kind": "openspec_spec", "name": "foo"}},
    }

    update = node(state)  # type: ignore[arg-type]

    assert "failure" in update and "nenhum requisito reconhecido" in update["failure"]


def test_requirements_node_truncates_to_max_requirements(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    spec = wt / "openspec" / "changes" / "foo" / "specs" / "val" / "spec.md"
    spec.parent.mkdir(parents=True)
    blocks = []
    for index in range(3):
        blocks.append(
            f"### Requirement: Req {index}\nO sistema SHALL fazer {index}.\n\n"
            f"#### Scenario: Caso {index}\n- **WHEN** x\n- **THEN** y\n"
        )
    spec.write_text("\n".join(blocks), encoding="utf-8")
    node = make_requirements_node(
        FailingChatModel(), _settings(tmp_path, validation_max_requirements=2)
    )
    state = {
        "worktree_path": str(wt),
        "target": {"source": {"kind": "openspec_change", "name": "foo"}},
    }

    update = node(state)  # type: ignore[arg-type]

    assert [r["id"] for r in update["requirements"]] == ["R1", "R2"]
    assert update["incomplete"] is True
    assert update["requirements_meta"]["truncated"] is True
    assert any("não avaliado(s) por limite" in item for item in update["limitations"])


def test_requirements_node_files_resolves_relative_and_blocks_escape(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    (wt / "docs").mkdir(parents=True)
    (wt / "docs" / "req.md").write_text(SPEC_ONE_REQUIREMENT, encoding="utf-8")
    outside = tmp_path / "segredo.md"
    outside.write_text("### Requirement: Fora\nNão deve ler.\n", encoding="utf-8")
    node = make_requirements_node(FailingChatModel(), _settings(tmp_path))
    state = {
        "worktree_path": str(wt),
        "target": {
            "source": {"kind": "files", "paths": ["docs/req.md", "../segredo.md"]}
        },
    }

    update = node(state)  # type: ignore[arg-type]

    assert "failure" not in update
    assert len(update["requirements"]) == 1
    assert update["requirements"][0]["statement"].startswith("O sistema SHALL somar")
    assert any("fora do worktree" in item for item in update["limitations"])


def test_requirements_node_message_agent_valid(tmp_path: Path) -> None:
    model = ScriptedChatModel(
        responses=[
            _ai_json(
                {
                    "requirements": [
                        {
                            "statement": "Deve validar e-mails",
                            "acceptance": "Rejeitar endereços inválidos",
                            "source": "mensagem",
                        },
                        {"statement": "Deve registrar logs", "acceptance": "Log JSON"},
                    ]
                }
            )
        ]
    )
    node = make_requirements_node(model, _settings(tmp_path, validation_max_requirements=5))
    state = {
        "worktree_path": str(tmp_path),
        "target": {"source": {"kind": "message"}},
        "messages": [HumanMessage(content="Quero validar e-mails e registrar logs.")],
    }

    update = node(state)  # type: ignore[arg-type]

    assert [r["id"] for r in update["requirements"]] == ["R1", "R2"]
    assert update["requirements"][0]["statement"] == "Deve validar e-mails"
    assert update["requirements"][1]["source"] == "mensagem"
    assert update["incomplete"] is False
    assert update["requirements_meta"]["degraded"] is False


def test_requirements_node_message_agent_invalid_falls_back(tmp_path: Path) -> None:
    model = ScriptedChatModel(responses=[AIMessage(content="não consigo extrair")])
    node = make_requirements_node(model, _settings(tmp_path))
    text = "Deve fazer algo importante."
    state = {
        "worktree_path": str(tmp_path),
        "target": {"source": {"kind": "message"}},
        "messages": [HumanMessage(content=text)],
    }

    update = node(state)  # type: ignore[arg-type]

    assert update["requirements"] == [fallback_single_requirement(text, "mensagem")]
    assert update["incomplete"] is True
    assert update["requirements_meta"]["degraded"] is True
    assert any("degradada" in item for item in update["limitations"])


def test_requirements_node_message_model_failure_falls_back(tmp_path: Path) -> None:
    node = make_requirements_node(FailingChatModel(), _settings(tmp_path))
    state = {
        "worktree_path": str(tmp_path),
        "target": {"source": {"kind": "message"}},
        "messages": [HumanMessage(content="Requisito X.")],
    }

    update = node(state)  # type: ignore[arg-type]

    assert update["requirements"][0]["statement"] == "Requisito X."
    assert update["incomplete"] is True


def test_requirements_node_files_free_text_uses_agent(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / "req.md").write_text("O sistema deve exportar relatórios em CSV.\n", encoding="utf-8")
    model = ScriptedChatModel(
        responses=[
            _ai_json(
                {
                    "requirements": [
                        {"statement": "Exportar relatórios em CSV", "acceptance": "Arquivo CSV"}
                    ]
                }
            )
        ]
    )
    node = make_requirements_node(model, _settings(tmp_path))
    state = {
        "worktree_path": str(wt),
        "target": {"source": {"kind": "files", "paths": ["req.md"]}},
    }

    update = node(state)  # type: ignore[arg-type]

    assert update["requirements"][0]["statement"] == "Exportar relatórios em CSV"


# ---------------------------------------------------------------------------
# 3.3 Testador, gate de aprovação e execução de checks
# ---------------------------------------------------------------------------


def _check_state(tmp_path: Path, **overrides: Any) -> dict[str, Any]:
    wt = tmp_path / "wt"
    wt.mkdir(exist_ok=True)
    state: dict[str, Any] = {
        "run_id": "run-abc",
        "worktree_path": str(wt),
        "target": {
            "impl_ref": "feature/x",
            "impl_sha": "a" * 40,
            "base_ref": "main",
            "base_sha": "b" * 40,
            "merge_base": "b" * 40,
            "source": {"kind": "openspec_change", "name": "foo"},
        },
        "checks": [
            {
                "id": "C1",
                "command": "echo ok",
                "requirements": ["R1"],
                "rationale": "roda testes",
            },
            {
                "id": "C2",
                "command": "echo falha",
                "requirements": ["R1", "R2"],
                "rationale": "smoke",
            },
        ],
    }
    state.update(overrides)
    return state


def test_validate_checks_output_normalizes() -> None:
    raw = {
        "checks": [
            {
                "id": "x",
                "command": " pytest -q ",
                "requirements": ["R1", "R9", "R1"],
                "rationale": " testes ",
            },
            {"command": "python -c 'print(1)'", "requirements": []},
        ]
    }
    checks = validate_checks_output(raw, ["R1", "R2"], 3)
    assert checks == [
        {
            "id": "C1",
            "command": "pytest -q",
            "requirements": ["R1"],
            "rationale": "testes",
        },
        {
            "id": "C2",
            "command": "python -c 'print(1)'",
            "requirements": [],
            "rationale": "",
        },
    ]


@pytest.mark.parametrize(
    "command",
    [
        "",
        "   ",
        "-rf /",
        "--flag",
        "echo a\necho b",
        "echo a\recho b",
        "echo a\x00b",
        "x" * 501,
    ],
)
def test_validate_checks_output_rejects_invalid_commands(command: str) -> None:
    raw = {"checks": [{"id": "C1", "command": command, "requirements": []}]}
    assert validate_checks_output(raw, ["R1"], 3) is None


def test_validate_checks_output_rejects_empty_excess_or_bad_shape() -> None:
    assert validate_checks_output({"checks": []}, ["R1"], 3) is None
    assert validate_checks_output({"checks": "x"}, ["R1"], 3) is None
    assert validate_checks_output(None, ["R1"], 3) is None
    too_many = {
        "checks": [{"command": f"echo {i}", "requirements": []} for i in range(3)]
    }
    assert validate_checks_output(too_many, ["R1"], 2) is None
    bad_reqs = {"checks": [{"command": "echo ok", "requirements": "R1"}]}
    assert validate_checks_output(bad_reqs, ["R1"], 3) is None


def test_plan_checks_node_uses_testador_and_returns_checks(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    model = RecordingChatModel(
        responses=[
            _tool_call("read_file", {"path": "pyproject.toml"}),
            _ai_json(
                {
                    "checks": [
                        {
                            "id": "C1",
                            "command": "pytest -q",
                            "requirements": ["R1"],
                            "rationale": "roda os testes",
                        }
                    ]
                }
            ),
        ],
        seen=[],
    )
    node = make_plan_checks_node(model, _settings(tmp_path))
    state = {
        "worktree_path": str(wt),
        "diff_summary": "diff resumido",
        "requirements": [
            {"id": "R1", "statement": "Soma", "source": "s", "acceptance": "a"}
        ],
    }

    update = node(state)  # type: ignore[arg-type]

    assert update["checks"][0]["id"] == "C1"
    assert update["checks"][0]["command"] == "pytest -q"
    tool_messages = [m for m in model.seen[1] if isinstance(m, ToolMessage)]
    assert tool_messages and "[read: ok] pyproject.toml" in tool_messages[0].content


def test_plan_checks_node_degrades_on_invalid_plan(tmp_path: Path) -> None:
    node = make_plan_checks_node(
        ScriptedChatModel(responses=[AIMessage(content="plano inválido")]),
        _settings(tmp_path),
    )
    state = {
        "worktree_path": str(tmp_path),
        "diff_summary": "",
        "requirements": [{"id": "R1", "statement": "S", "source": "s", "acceptance": "a"}],
    }

    update = node(state)  # type: ignore[arg-type]

    assert update["checks"] == []
    assert any("Plano de verificações inválido" in item for item in update["limitations"])


def test_plan_checks_disabled_skips_testador(tmp_path: Path) -> None:
    node = make_plan_checks_node(
        FailingChatModel(),
        _settings(tmp_path, validation_execute_checks=False),
    )
    state = {
        "worktree_path": str(tmp_path),
        "diff_summary": "",
        "requirements": [{"id": "R1", "statement": "S", "source": "s", "acceptance": "a"}],
    }

    update = node(state)  # type: ignore[arg-type]

    assert update == {"checks": []}


def _fake_interrupt(monkeypatch: pytest.MonkeyPatch, decision: Any) -> list[Any]:
    payloads: list[Any] = []

    def fake(payload: Any) -> Any:
        payloads.append(payload)
        return decision

    monkeypatch.setattr(validation, "interrupt", fake)
    return payloads


def test_approval_gate_payload_and_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payloads = _fake_interrupt(monkeypatch, False)
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(validation, "_emit_validation", lambda *a, **k: events.append({"a": a, "k": k}))
    state = _check_state(tmp_path)

    update = approval_gate(state)  # type: ignore[arg-type]

    assert payloads == [
        {
            "type": "validation_approval",
            "commit": "a" * 40,
            "base": "b" * 40,
            "commands": [
                {
                    "id": "C1",
                    "command": "echo ok",
                    "requirements": ["R1"],
                    "rationale": "roda testes",
                },
                {
                    "id": "C2",
                    "command": "echo falha",
                    "requirements": ["R1", "R2"],
                    "rationale": "smoke",
                },
            ],
        }
    ]
    assert update["checks_approved"] is False
    results = update["check_results"]
    assert [r["status"] for r in results] == ["rejected", "rejected"]
    assert all(r["exit_code"] is None for r in results)
    assert events  # eventos emitidos somente após o interrupt


def test_approval_gate_approval(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    payloads = _fake_interrupt(monkeypatch, True)

    update = approval_gate(_check_state(tmp_path))  # type: ignore[arg-type]

    assert update == {"checks_approved": True}
    assert len(payloads) == 1


def test_run_checks_executes_in_worktree_and_audits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    calls: list[tuple[str, int, Any]] = []
    outputs = [(0, "ok\n"), (2, "falhou\n")]

    def fake_execute(command: str, timeout: int, cwd: Any = None):
        calls.append((command, timeout, cwd))
        return outputs[len(calls) - 1]

    monkeypatch.setattr(validation, "execute_command", fake_execute)
    node = make_run_checks_node(settings)
    state = _check_state(tmp_path, checks_approved=True)

    update = node(state)  # type: ignore[arg-type]

    results = update["check_results"]
    assert [r["status"] for r in results] == ["passed", "failed"]
    assert results[0]["exit_code"] == 0 and results[1]["exit_code"] == 2
    assert results[0]["output_excerpt"] == "ok\n"
    assert [c[0] for c in calls] == ["echo ok", "echo falha"]
    assert all(c[1] == settings.validation_command_timeout for c in calls)
    assert all(Path(c[2]) == tmp_path / "wt" for c in calls)
    entries = [
        json.loads(line)
        for line in Path(settings.terminal_audit_log).read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 2
    assert entries[0]["surface"] == "validation"
    assert entries[0]["run_id"] == "run-abc"
    assert entries[0]["decision"] == "aprovado"
    assert entries[0]["result"] == 0
    assert entries[1]["result"] == 2
    assert all("output" not in key for entry in entries for key in entry)


def test_run_checks_timeout_and_truncates_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path, validation_command_timeout=7)
    node = make_run_checks_node(settings)
    outputs = [(None, ""), (0, "x" * 30_000)]

    monkeypatch.setattr(
        validation,
        "execute_command",
        lambda command, timeout, cwd=None: outputs.pop(0),
    )
    state = _check_state(tmp_path, checks_approved=True)
    state["checks"] = [
        {"id": "C1", "command": "a", "requirements": [], "rationale": ""},
        {"id": "C2", "command": "b", "requirements": [], "rationale": ""},
    ]

    update = node(state)  # type: ignore[arg-type]

    results = update["check_results"]
    assert results[0]["status"] == "timeout" and results[0]["exit_code"] is None
    assert results[1]["status"] == "passed"
    assert len(results[1]["output_excerpt"]) <= 20_000 + 100
    assert "truncada" in results[1]["output_excerpt"]
    entries = [
        json.loads(line)
        for line in Path(settings.terminal_audit_log).read_text(encoding="utf-8").splitlines()
    ]
    assert entries[0]["result"] == "timeout"


def test_run_checks_real_command_in_worktree_without_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MY_API_KEY", "segredo-super-secreto")
    settings = _settings(tmp_path)
    wt = tmp_path / "wt"
    wt.mkdir(exist_ok=True)
    node = make_run_checks_node(settings)
    cwd_command = "cd" if os.name == "nt" else "pwd"
    env_command = "set" if os.name == "nt" else "env"
    state = _check_state(
        tmp_path,
        checks_approved=True,
        checks=[
            {"id": "C1", "command": cwd_command, "requirements": [], "rationale": ""},
            {"id": "C2", "command": env_command, "requirements": [], "rationale": ""},
        ],
    )

    update = node(state)  # type: ignore[arg-type]

    results = update["check_results"]
    assert results[0]["status"] == "passed"
    assert wt.name in results[0]["output_excerpt"]
    assert results[1]["status"] == "passed"
    assert "segredo-super-secreto" not in results[1]["output_excerpt"]
    entries = [
        json.loads(line)
        for line in Path(settings.terminal_audit_log).read_text(encoding="utf-8").splitlines()
    ]
    assert [entry["surface"] for entry in entries] == ["validation", "validation"]


def test_run_checks_without_approval_executes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("não deveria executar")

    monkeypatch.setattr(validation, "execute_command", boom)
    node = make_run_checks_node(_settings(tmp_path))

    update = node(_check_state(tmp_path, checks_approved=False))  # type: ignore[arg-type]

    assert update == {}


# ---------------------------------------------------------------------------
# 3.4 Citações, inspetor/adversario e fan-out
# ---------------------------------------------------------------------------


def _evidence_wt(tmp_path: Path) -> Path:
    root = tmp_path / "wt"
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "app.py").write_text(
        "def soma(a, b):\n    return a + b\n", encoding="utf-8"
    )
    return root


def test_validate_citation_accepts_valid_and_rejects_invalid(tmp_path: Path) -> None:
    root = _evidence_wt(tmp_path)
    outside = tmp_path / "fora.txt"
    outside.write_text("fora\n", encoding="utf-8")

    valid = validate_citation(
        {"path": "src/app.py", "line": 2, "detail": "retorna soma"}, root
    )
    assert valid == {"path": "src/app.py", "line": 2, "detail": "retorna soma"}
    # sem line é aceita se o arquivo existe
    assert validate_citation({"path": "src/app.py"}, root) == {
        "path": "src/app.py",
        "line": None,
        "detail": "",
    }
    # normaliza subpasta com ./
    assert validate_citation({"path": "./src/app.py", "line": 1}, root)["path"] == "src/app.py"

    assert validate_citation({"path": "../fora.txt", "line": 1}, root) is None
    assert validate_citation({"path": str(outside), "line": 1}, root) is None
    assert validate_citation({"path": "src/inexistente.py", "line": 1}, root) is None
    assert validate_citation({"path": "src/app.py", "line": 0}, root) is None
    assert validate_citation({"path": "src/app.py", "line": 99}, root) is None
    assert validate_citation({"path": "src/app.py", "line": "2"}, root) is None
    assert validate_citation({"path": "src/app.py", "line": True}, root) is None
    assert validate_citation({"path": ""}, root) is None
    assert validate_citation("src/app.py", root) is None


def test_build_inspector_result_valid_and_invalid_citations(tmp_path: Path) -> None:
    root = _evidence_wt(tmp_path)
    raw = {
        "requirement_id": "R1",
        "assessment": "supported",
        "evidence": [
            {"path": "src/app.py", "line": 2, "detail": "implementa soma"},
            {"path": "../fora.py", "line": 1},
            {"path": "src/app.py", "line": 99},
        ],
        "summary": "Implementado.",
    }
    result, limitations = build_inspector_result(raw, req_id="R1", worktree_root=root)
    assert result["status"] == "complete"
    assert result["assessment"] == "supported"
    assert result["evidence"] == [
        {"path": "src/app.py", "line": 2, "detail": "implementa soma"}
    ]
    assert len(limitations) == 2
    assert all("Citação inválida descartada do inspetor (R1)" in item for item in limitations)


def test_build_inspector_result_degrades_claims_without_valid_citation(
    tmp_path: Path,
) -> None:
    root = _evidence_wt(tmp_path)
    for assessment in ("supported", "contradicted"):
        result, limitations = build_inspector_result(
            {
                "assessment": assessment,
                "evidence": [{"path": "../escape.py", "line": 1}],
                "summary": "algo",
            },
            req_id="R1",
            worktree_root=root,
        )
        assert result["status"] == "complete"
        assert result["assessment"] == "insufficient"
        assert any("evidência sem citação válida (R1)" in item for item in limitations)
    # insufficient sem citações é permitido
    result, limitations = build_inspector_result(
        {"assessment": "insufficient", "evidence": [], "summary": "sem evidência"},
        req_id="R1",
        worktree_root=root,
    )
    assert result["assessment"] == "insufficient"
    assert limitations == []


def test_build_inspector_result_invalid_json_or_assessment_is_error(tmp_path: Path) -> None:
    root = _evidence_wt(tmp_path)
    for raw in (None, "texto", {"assessment": "talvez"}, {"assessment": "supported", "evidence": "x"}):
        result, limitations = build_inspector_result(raw, req_id="R1", worktree_root=root)
        assert result["status"] == "error"
        assert result["assessment"] == "insufficient"
        assert result["error"]
        assert limitations


def test_build_adversary_result_gap_requires_valid_citation(tmp_path: Path) -> None:
    root = _evidence_wt(tmp_path)
    result, limitations = build_adversary_result(
        {
            "finding": "gap",
            "evidence": [{"path": "src/app.py", "line": 2, "detail": "não valida tipos"}],
            "summary": "falta validação",
        },
        req_id="R1",
        worktree_root=root,
    )
    assert result["status"] == "complete"
    assert result["finding"] == "gap"
    assert result["evidence"][0]["path"] == "src/app.py"
    assert limitations == []

    result, limitations = build_adversary_result(
        {"finding": "gap", "evidence": [{"path": "../fora.py", "line": 1}], "summary": "x"},
        req_id="R1",
        worktree_root=root,
    )
    assert result["status"] == "complete"
    assert result["finding"] == "uncertain"
    assert any("lacuna sem citação válida (R1)" in item for item in limitations)

    result, _ = build_adversary_result(
        {"finding": "no_gap", "evidence": [], "summary": "sem lacunas"},
        req_id="R1",
        worktree_root=root,
    )
    assert result["finding"] == "no_gap"


def test_build_adversary_result_invalid_is_error(tmp_path: Path) -> None:
    root = _evidence_wt(tmp_path)
    for raw in (None, {"finding": "talvez"}, {"finding": "gap", "evidence": "x"}):
        result, limitations = build_adversary_result(raw, req_id="R1", worktree_root=root)
        assert result["status"] == "error"
        assert result["finding"] == "uncertain"
        assert limitations


def test_inspector_worker_reads_tool_and_isolates_failure(tmp_path: Path) -> None:
    root = _evidence_wt(tmp_path)
    payload = {
        "requirement": {
            "id": "R1",
            "statement": "Soma correta",
            "source": "s",
            "acceptance": "a",
        },
        "worktree_path": str(root),
        "diff_summary": "diff",
        "check_results": [],
    }
    good_model = ScriptedChatModel(
        responses=[
            _tool_call("read_file", {"path": "src/app.py"}),
            _ai_json(
                {
                    "requirement_id": "R1",
                    "assessment": "supported",
                    "evidence": [{"path": "src/app.py", "line": 2, "detail": "soma"}],
                    "summary": "ok",
                }
            ),
        ]
    )
    settings = _settings(tmp_path)
    good = make_inspector_node(good_model, settings)(payload)
    assert good["inspector"]["R1"]["status"] == "complete"
    assert good["inspector"]["R1"]["assessment"] == "supported"

    bad = make_inspector_node(
        ScriptedChatModel(responses=[AIMessage(content="sem json")]), settings
    )(payload)
    assert bad["inspector"]["R1"]["status"] == "error"
    assert bad["inspector"]["R1"]["assessment"] == "insufficient"
    assert any("falha do inspetor em R1" in item for item in bad["limitations"])

    failing = make_inspector_node(FailingChatModel(), settings)(payload)
    assert failing["inspector"]["R1"]["status"] == "error"
    assert any("modelo fora do ar" in item for item in failing["limitations"])


def test_adversary_worker_isolates_failure(tmp_path: Path) -> None:
    root = _evidence_wt(tmp_path)
    payload = {
        "requirement": {
            "id": "R1",
            "statement": "Soma correta",
            "source": "s",
            "acceptance": "a",
        },
        "inspector_result": {
            "status": "complete",
            "assessment": "supported",
            "evidence": [{"path": "src/app.py", "line": 2, "detail": "soma"}],
            "summary": "ok",
            "error": "",
        },
        "worktree_path": str(root),
        "diff_summary": "diff",
        "check_results": [],
    }
    settings = _settings(tmp_path)
    good = make_adversary_node(
        ScriptedChatModel(
            responses=[
                _ai_json(
                    {
                        "requirement_id": "R1",
                        "finding": "no_gap",
                        "evidence": [],
                        "summary": "sem lacunas",
                    }
                )
            ]
        ),
        settings,
    )(payload)
    assert good["adversary"]["R1"]["status"] == "complete"
    assert good["adversary"]["R1"]["finding"] == "no_gap"

    bad = make_adversary_node(
        ScriptedChatModel(responses=[AIMessage(content="lixo")]), settings
    )(payload)
    assert bad["adversary"]["R1"]["status"] == "error"
    assert bad["adversary"]["R1"]["finding"] == "uncertain"
    assert any("falha do adversário em R1" in item for item in bad["limitations"])


def _requirements_three() -> list[dict[str, str]]:
    return [
        {"id": f"R{i}", "statement": f"Req {i}", "source": "s", "acceptance": "a"}
        for i in (1, 2, 3)
    ]


def test_supervisor_dispatch_rounds_without_repetition(tmp_path: Path) -> None:
    settings = _settings(tmp_path, validation_max_parallel=2)
    dispatch = make_supervisor_dispatch(settings)
    reqs = _requirements_three()
    base_state: dict[str, Any] = {
        "requirements": reqs,
        "worktree_path": str(tmp_path / "wt"),
        "diff_summary": "diff",
        "inspector": {},
        "adversary": {},
    }

    first = dispatch(base_state)  # type: ignore[arg-type]
    assert [send.arg["requirement"]["id"] for send in first] == ["R1", "R2"]
    assert all(send.node == "inspetor" for send in first)

    state = {**base_state, "inspector": {"R1": {}, "R2": {}}}
    second = dispatch(state)  # type: ignore[arg-type]
    assert [send.arg["requirement"]["id"] for send in second] == ["R3"]
    assert second[0].node == "inspetor"

    all_inspectors = {"inspector": {rid: {} for rid in ("R1", "R2", "R3")}}
    state = {**base_state, **all_inspectors}
    third = dispatch(state)  # type: ignore[arg-type]
    assert [send.arg["requirement"]["id"] for send in third] == ["R1", "R2"]
    assert all(send.node == "adversario" for send in third)
    assert third[0].arg["inspector_result"] == {}

    state = {
        **base_state,
        "inspector": {rid: {} for rid in ("R1", "R2", "R3")},
        "adversary": {"R1": {}, "R2": {}, "R3": {}},
    }
    assert dispatch(state) == "judge"  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3.5 Juiz determinístico, cleanup e relatório
# ---------------------------------------------------------------------------


def _complete_inspector(evidence: bool = True) -> dict[str, Any]:
    return {
        "status": "complete",
        "assessment": "supported",
        "evidence": (
            [{"path": "src/app.py", "line": 2, "detail": "implementa"}] if evidence else []
        ),
        "summary": "ok",
        "error": "",
    }


def _complete_adversary(finding: str = "no_gap", evidence: bool = False) -> dict[str, Any]:
    return {
        "status": "complete",
        "finding": finding,
        "evidence": (
            [{"path": "src/app.py", "line": 2, "detail": "lacuna"}] if evidence else []
        ),
        "summary": "revisado",
        "error": "",
    }


def test_judge_conforme_with_approved_check() -> None:
    verdict = judge_requirement(
        "R1",
        inspector={"R1": _complete_inspector()},
        adversary={"R1": _complete_adversary()},
        checks=[{"id": "C1", "command": "pytest -q", "requirements": ["R1"], "rationale": ""}],
        check_results=[
            {
                "id": "C1",
                "command": "pytest -q",
                "requirements": ["R1"],
                "status": "passed",
                "exit_code": 0,
                "output_excerpt": "ok",
            }
        ],
    )
    assert verdict["verdict"] == "conforme"
    assert verdict["checks"] == ["C1"]
    assert verdict["citations"] == [{"path": "src/app.py", "line": 2, "detail": "implementa"}]
    assert verdict["adversarial_summary"] == "revisado"


def test_judge_conforme_without_linked_checks() -> None:
    verdict = judge_requirement(
        "R1",
        inspector={"R1": _complete_inspector()},
        adversary={"R1": _complete_adversary()},
        checks=[{"id": "C1", "command": "x", "requirements": ["R2"], "rationale": ""}],
        check_results=[
            {"id": "C1", "command": "x", "requirements": ["R2"], "status": "passed", "exit_code": 0, "output_excerpt": ""}
        ],
    )
    assert verdict["verdict"] == "conforme"
    assert verdict["checks"] == []


@pytest.mark.parametrize("status", ["failed", "timeout"])
def test_judge_nao_conforme_by_failed_or_timeout_check(status: str) -> None:
    verdict = judge_requirement(
        "R1",
        inspector={"R1": _complete_inspector()},
        adversary={"R1": _complete_adversary()},
        checks=[{"id": "C1", "command": "pytest -q", "requirements": ["R1"], "rationale": ""}],
        check_results=[
            {"id": "C1", "command": "pytest -q", "requirements": ["R1"], "status": status, "exit_code": None, "output_excerpt": ""}
        ],
    )
    assert verdict["verdict"] == "nao_conforme"
    assert any("C1" in reason and status in reason for reason in verdict["reasons"])


def test_judge_nao_conforme_by_contradicted_inspector() -> None:
    insp = {**_complete_inspector(), "assessment": "contradicted"}
    verdict = judge_requirement(
        "R1",
        inspector={"R1": insp},
        adversary={"R1": _complete_adversary()},
        checks=[],
        check_results=[],
    )
    assert verdict["verdict"] == "nao_conforme"
    assert any("contradisse" in reason for reason in verdict["reasons"])


def test_judge_nao_conforme_by_gap_adversary() -> None:
    verdict = judge_requirement(
        "R1",
        inspector={"R1": _complete_inspector()},
        adversary={"R1": _complete_adversary("gap", evidence=True)},
        checks=[],
        check_results=[],
    )
    assert verdict["verdict"] == "nao_conforme"
    assert any("lacuna" in reason for reason in verdict["reasons"])


def test_judge_inconclusivo_cases() -> None:
    checks = [{"id": "C1", "command": "x", "requirements": ["R1"], "rationale": ""}]
    rejected = [
        {"id": "C1", "command": "x", "requirements": ["R1"], "status": "rejected", "exit_code": None, "output_excerpt": ""}
    ]
    cases = [
        ({}, {"R1": _complete_adversary()}, [], []),
        ({"R1": {**_complete_inspector(), "status": "error", "error": "falhou", "evidence": []}}, {"R1": _complete_adversary()}, [], []),
        ({"R1": {**_complete_inspector(), "assessment": "insufficient", "evidence": []}}, {"R1": _complete_adversary()}, [], []),
        ({"R1": _complete_inspector(evidence=False)}, {"R1": _complete_adversary()}, [], []),
        ({"R1": _complete_inspector()}, {}, [], []),
        ({"R1": _complete_inspector()}, {"R1": {**_complete_adversary(), "status": "error", "error": "falhou"}}, [], []),
        ({"R1": _complete_inspector()}, {"R1": _complete_adversary("uncertain")}, [], []),
        (
            {"R1": _complete_inspector()},
            {"R1": _complete_adversary()},
            checks,
            rejected,
        ),
        ({"R1": _complete_inspector()}, {"R1": _complete_adversary()}, checks, []),
    ]
    for inspector, adversary, linked, results in cases:
        verdict = judge_requirement(
            "R1",
            inspector=inspector,
            adversary=adversary,
            checks=linked,
            check_results=results,
        )
        assert verdict["verdict"] == "inconclusivo", (inspector, adversary, results)
        assert verdict["reasons"]


def test_judge_passed_check_alone_is_not_enough() -> None:
    verdict = judge_requirement(
        "R1",
        inspector={},
        adversary={"R1": _complete_adversary()},
        checks=[{"id": "C1", "command": "x", "requirements": ["R1"], "rationale": ""}],
        check_results=[
            {"id": "C1", "command": "x", "requirements": ["R1"], "status": "passed", "exit_code": 0, "output_excerpt": ""}
        ],
    )
    assert verdict["verdict"] == "inconclusivo"
    assert any("inspetor" in reason for reason in verdict["reasons"])


def test_compute_global_outcome_gate() -> None:
    conforme = {"requirement_id": "R1", "verdict": "conforme", "reasons": [], "citations": [], "checks": [], "adversarial_summary": ""}
    inconclusivo = {**conforme, "verdict": "inconclusivo"}
    nao_conforme = {**conforme, "verdict": "nao_conforme"}
    assert compute_global_outcome({"R1": conforme}, incomplete=False) == "aprovado"
    assert compute_global_outcome({"R1": conforme}, incomplete=True) == "inconclusivo"
    assert compute_global_outcome({"R1": conforme, "R2": inconclusivo}, incomplete=False) == "inconclusivo"
    assert (
        compute_global_outcome(
            {"R1": conforme, "R2": nao_conforme, "R3": inconclusivo}, incomplete=False
        )
        == "reprovado"
    )
    assert compute_global_outcome({}, incomplete=False) == "inconclusivo"


def test_judge_node_sets_verdicts_and_outcome(tmp_path: Path) -> None:
    state: dict[str, Any] = {
        "requirements": [
            {"id": "R1", "statement": "S1", "source": "s", "acceptance": "a"},
            {"id": "R2", "statement": "S2", "source": "s", "acceptance": "a"},
        ],
        "inspector": {"R1": _complete_inspector(), "R2": _complete_inspector()},
        "adversary": {
            "R1": _complete_adversary(),
            "R2": _complete_adversary("uncertain"),
        },
        "checks": [],
        "check_results": [],
        "incomplete": False,
    }

    update = judge_node(state)  # type: ignore[arg-type]

    assert update["verdicts"]["R1"]["verdict"] == "conforme"
    assert update["verdicts"]["R2"]["verdict"] == "inconclusivo"
    assert update["outcome"] == "inconclusivo"


def test_cleanup_removes_worktree_and_reports_warning(
    git_repo: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = git_repo["repo"]
    tmp = git_repo["tmp"]
    settings = _settings(tmp, repo)
    wt = tmp / "worktrees" / "validation-run"
    wt.mkdir(parents=True)
    _git(repo, "worktree", "add", "--detach", str(wt), git_repo["feature_sha"])
    node = make_cleanup_node(settings)
    state = {
        "worktree_path": str(wt),
        "target": {"repo_path": str(repo)},
    }

    update = node(state)  # type: ignore[arg-type]

    assert not wt.exists()
    assert update["worktree_path"] == ""
    assert "limitations" not in update

    # retenção vira limitação (sem derrubar)
    wt2 = tmp / "worktrees" / "validation-run2"
    wt2.mkdir(parents=True)
    monkeypatch.setattr(
        validation,
        "remove_worktree",
        lambda repo_path, path: f"worktree retido em {path} (não foi possível removê-lo)",
    )
    update = node({"worktree_path": str(wt2), "target": {"repo_path": str(repo)}})  # type: ignore[arg-type]
    assert update["worktree_path"] == ""
    assert any("retido" in item for item in update["limitations"])


def _report_state() -> dict[str, Any]:
    return {
        "run_id": "run123",
        "target": {
            "impl_ref": "feature/x",
            "impl_sha": "a" * 40,
            "base_ref": "main",
            "base_sha": "b" * 40,
            "merge_base": "b" * 40,
            "source": {"kind": "openspec_change", "name": "foo", "paths": []},
        },
        "requirements": [
            {
                "id": "R1",
                "statement": "Somar corretamente",
                "source": "spec.md#Requirement: Soma",
                "acceptance": "Cenários: soma simples",
            }
        ],
        "verdicts": {
            "R1": {
                "requirement_id": "R1",
                "verdict": "conforme",
                "reasons": ["inspetor confirmou o requisito com citação válida"],
                "citations": [{"path": "src/app.py", "line": 2, "detail": "implementa"}],
                "checks": ["C1"],
                "adversarial_summary": "sem lacunas",
            }
        },
        "checks": [{"id": "C1", "command": "pytest -q", "requirements": ["R1"], "rationale": ""}],
        "check_results": [
            {
                "id": "C1",
                "command": "pytest -q",
                "requirements": ["R1"],
                "status": "passed",
                "exit_code": 0,
                "output_excerpt": "3 passed\n",
            }
        ],
        "outcome": "aprovado",
        "limitations": ["Apenas o código commitado foi avaliado."],
        "incomplete": False,
    }


def test_build_validation_report_sections() -> None:
    report = build_validation_report(_report_state())

    assert report.startswith("# Relatório de validação")
    for heading in (
        "## Resultado",
        "## Requisitos",
        "## Verificações",
        "## Limitações",
    ):
        assert heading in report
    assert "aprovado" in report
    assert "feature/x" in report
    assert "a" * 40 in report and "b" * 40 in report
    assert "openspec_change" in report or "change OpenSpec 'foo'" in report
    assert "src/app.py:2" in report
    assert "C1" in report and "pytest -q" in report and "3 passed" in report
    assert "Apenas o código commitado foi avaliado." in report


def test_build_validation_report_failure_and_limitations() -> None:
    report = build_validation_report(
        {"failure": "Erro: fonte de requisitos não encontrada.", "limitations": ["x"]}
    )
    assert "# Relatório de validação" in report
    assert "Erro: fonte de requisitos não encontrada." in report
    assert "Veredito global" not in report
    assert "## Limitações" in report and "x" in report

    state = _report_state()
    state["limitations"] = []
    state["check_results"] = []
    state["verdicts"]["R1"]["verdict"] = "inconclusivo"
    state["outcome"] = "inconclusivo"
    report = build_validation_report(state)
    assert "Nenhuma verificação executada." in report
    assert "Nenhuma limitação registrada." in report


def test_report_node_saves_in_thread_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(validation, "resolve_thread_id", lambda: "thread-1")
    node = make_report_node(settings)

    update = node(_report_state())  # type: ignore[arg-type]

    full = build_validation_report(_report_state())
    assert update["report"] == full
    messages = update["messages"]
    assert len(messages) == 1 and isinstance(messages[0], AIMessage)
    assert "Relatório de validação" in messages[0].content
    files = list((tmp_path / "ws" / "thread-1").glob("validacao-*.md"))
    assert len(files) == 1
    assert files[0].name.startswith("validacao-feature-x-run123")
    assert files[0].read_text(encoding="utf-8") == full
    assert str(files[0]) in messages[0].content


def test_report_node_truncates_inline_and_handles_missing_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    giant_state = _report_state()
    giant_state["limitations"] = ["x" * 25_000]
    monkeypatch.setattr(validation, "resolve_thread_id", lambda: "thread-big")
    node = make_report_node(settings)

    update = node(giant_state)  # type: ignore[arg-type]

    content = update["messages"][0].content
    assert "relatório truncado" in content
    assert "Relatório completo salvo em:" in content
    assert len(content) < 21_000
    saved = list((tmp_path / "ws" / "thread-big").glob("validacao-*.md"))
    assert saved and len(saved[0].read_text(encoding="utf-8")) > 25_000

    monkeypatch.setattr(validation, "resolve_thread_id", lambda: None)
    update = node(giant_state)  # type: ignore[arg-type]
    content = update["messages"][0].content
    assert "relatório truncado" in content
    assert "Não foi possível salvar" in content


def test_report_node_failure_single_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(validation, "resolve_thread_id", lambda: None)
    node = make_report_node(settings)

    update = node({"failure": "Erro: alvo inválido.", "run_id": "r1"})  # type: ignore[arg-type]

    assert len(update["messages"]) == 1
    assert "Erro: alvo inválido." in update["messages"][0].content
    assert "Veredito global" not in update["messages"][0].content


def test_validation_recursion_limit_formula() -> None:
    settings = _settings(Path("C:/tmp"))
    assert validation_recursion_limit(settings) == 4 * 12 + 4 * 5 + 40
    zero = replace(settings, validation_max_requirements=0, validation_max_checks=-1)
    assert validation_recursion_limit(zero) == 4 + 4 + 40



# ---------------------------------------------------------------------------
# 3.6 Grafo completo (fluxo feliz, reprovação, inconclusivo, falhas e retomada)
# ---------------------------------------------------------------------------


class _ValidationParentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]


def _graph_app(settings: Any, model: BaseChatModel) -> Any:
    child = build_validation_graph(model=model, settings=settings)
    builder = StateGraph(_ValidationParentState)
    builder.add_node("validation_run", child)
    builder.add_edge(START, "validation_run")
    builder.add_edge("validation_run", END)
    return builder.compile(checkpointer=InMemorySaver())


def _graph_config(settings: Any, thread_id: str) -> dict[str, Any]:
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": validation_recursion_limit(settings),
    }


def _plan(command: str, requirements: list[str] | None = None) -> AIMessage:
    return _ai_json(
        {
            "checks": [
                {
                    "id": "C1",
                    "command": command,
                    "requirements": requirements if requirements is not None else ["R1"],
                    "rationale": "verificação proposta",
                }
            ]
        }
    )


def _inspector_supported() -> AIMessage:
    return _ai_json(
        {
            "requirement_id": "R1",
            "assessment": "supported",
            "evidence": [
                {"path": "src/app.py", "line": 2, "detail": "retorna a soma"}
            ],
            "summary": "requisito atendido",
        }
    )


def _inspector_insufficient() -> AIMessage:
    return _ai_json(
        {
            "requirement_id": "R1",
            "assessment": "insufficient",
            "evidence": [],
            "summary": "sem evidência",
        }
    )


def _adversary_no_gap() -> AIMessage:
    return _ai_json(
        {
            "requirement_id": "R1",
            "finding": "no_gap",
            "evidence": [],
            "summary": "sem lacunas",
        }
    )


def test_validation_graph_full_flow_approve(git_repo: dict[str, Any]) -> None:
    repo = git_repo["repo"]
    tmp = git_repo["tmp"]
    settings = _settings(tmp, repo)
    model = ScriptedChatModel(
        responses=[
            _intake_payload(),
            _plan("echo validation-ok"),
            _inspector_supported(),
            _adversary_no_gap(),
        ]
    )
    app = _graph_app(settings, model)
    config = _graph_config(settings, "thread-approve")

    app.invoke(
        {"messages": [HumanMessage(content="valide a branch feature/x")]}, config
    )
    snapshot = app.get_state(config)
    assert snapshot.interrupts, "grafo deveria pausar no gate de aprovação"
    payload = snapshot.interrupts[0].value
    assert payload["type"] == "validation_approval"
    assert payload["commit"] == git_repo["feature_sha"]
    assert payload["base"] == git_repo["base_sha"]
    assert payload["commands"] == [
        {
            "id": "C1",
            "command": "echo validation-ok",
            "requirements": ["R1"],
            "rationale": "verificação proposta",
        }
    ]
    assert model.calls == 2  # intake + testador antes do gate

    out = app.invoke(Command(resume=True), config)

    last = out["messages"][-1]
    assert isinstance(last, AIMessage)
    content = last.content
    assert content.startswith("# Relatório de validação")
    assert "**Veredito global: `aprovado`**" in content
    assert "validation-ok" in content
    assert "src/app.py:2" in content
    assert "C1" in content
    assert "```text" in content
    assert model.calls == 4  # intake + testador + inspetor + adversário
    assert not list((tmp / "worktrees").glob("validation-*"))
    entries = [
        json.loads(line)
        for line in Path(settings.terminal_audit_log).read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 1
    assert entries[0]["surface"] == "validation"
    assert entries[0]["run_id"]
    assert entries[0]["command"] == "echo validation-ok"
    assert entries[0]["result"] == 0


def test_validation_graph_reject_approval_does_not_execute(
    git_repo: dict[str, Any],
) -> None:
    repo = git_repo["repo"]
    tmp = git_repo["tmp"]
    settings = _settings(tmp, repo)
    model = ScriptedChatModel(
        responses=[
            _intake_payload(),
            _plan("echo nao-deve-executar"),
            _inspector_insufficient(),
            _adversary_no_gap(),
        ]
    )
    app = _graph_app(settings, model)
    config = _graph_config(settings, "thread-reject")

    app.invoke(
        {"messages": [HumanMessage(content="valide a branch feature/x")]}, config
    )
    out = app.invoke(Command(resume=False), config)

    content = out["messages"][-1].content
    assert "**Veredito global: `inconclusivo`**" in content
    assert "nao-deve-executar" in content
    assert "rejected" in content
    assert not Path(settings.terminal_audit_log).exists()
    assert not list((tmp / "worktrees").glob("validation-*"))
    assert model.calls == 4


def test_validation_graph_nao_conforme_by_failed_check(
    git_repo: dict[str, Any],
) -> None:
    repo = git_repo["repo"]
    tmp = git_repo["tmp"]
    settings = _settings(tmp, repo)
    model = ScriptedChatModel(
        responses=[
            _intake_payload(),
            _plan("exit 3"),
            _inspector_supported(),
            _adversary_no_gap(),
        ]
    )
    app = _graph_app(settings, model)
    config = _graph_config(settings, "thread-reprovado")

    app.invoke(
        {"messages": [HumanMessage(content="valide a branch feature/x")]}, config
    )
    out = app.invoke(Command(resume=True), config)

    content = out["messages"][-1].content
    assert "**Veredito global: `reprovado`**" in content
    assert "C1" in content and "failed" in content
    assert "exit 3" in content
    assert not list((tmp / "worktrees").glob("validation-*"))


def test_validation_graph_inconclusivo_without_checks(git_repo: dict[str, Any]) -> None:
    repo = git_repo["repo"]
    tmp = git_repo["tmp"]
    settings = _settings(tmp, repo, validation_execute_checks=False)
    model = ScriptedChatModel(
        responses=[_intake_payload(), _inspector_insufficient(), _adversary_no_gap()]
    )
    app = _graph_app(settings, model)
    config = _graph_config(settings, "thread-inconclusivo")

    out = app.invoke(
        {"messages": [HumanMessage(content="valide a branch feature/x")]}, config
    )

    assert "**Veredito global: `inconclusivo`**" in out["messages"][-1].content
    assert "Nenhuma verificação executada." in out["messages"][-1].content
    assert model.calls == 3
    assert not list((tmp / "worktrees").glob("validation-*"))


def test_validation_graph_intake_invalid_target_reports_without_worktree(
    git_repo: dict[str, Any],
) -> None:
    repo = git_repo["repo"]
    tmp = git_repo["tmp"]
    settings = _settings(tmp, repo)
    model = ScriptedChatModel(responses=[_intake_payload(impl_ref="nao-existe")])
    graph = build_validation_graph(model=model, settings=settings)

    out = graph.invoke(
        {"messages": [HumanMessage(content="valide a branch nao-existe")]}
    )

    content = out["messages"][-1].content
    assert "Erro:" in content
    assert "referência git não encontrada" in content
    assert "Veredito global" not in content
    assert not (tmp / "worktrees").exists() or not any((tmp / "worktrees").iterdir())
    assert model.calls == 1


def test_validation_graph_worktree_failure_goes_to_cleanup_and_report(
    git_repo: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = git_repo["repo"]
    tmp = git_repo["tmp"]
    settings = _settings(tmp, repo)
    model = ScriptedChatModel(responses=[_intake_payload()])

    def failing_create_worktree(*args: Any, **kwargs: Any) -> Path:
        raise WorktreeError("falha simulada no git worktree")

    monkeypatch.setattr(validation, "create_worktree", failing_create_worktree)
    graph = build_validation_graph(model=model, settings=settings)

    out = graph.invoke(
        {"messages": [HumanMessage(content="valide a branch feature/x")]}
    )

    content = out["messages"][-1].content
    assert "não foi possível criar o worktree da validação" in content
    assert "falha simulada no git worktree" in content
    assert "Veredito global" not in content
    assert model.calls == 1


def test_validation_graph_emits_custom_events(git_repo: dict[str, Any]) -> None:
    repo = git_repo["repo"]
    tmp = git_repo["tmp"]
    settings = _settings(tmp, repo)
    model = ScriptedChatModel(responses=[AIMessage(content="não é json")])
    graph = build_validation_graph(model=model, settings=settings)

    events = list(
        graph.stream(
            {"messages": [HumanMessage(content="valide algo")]}, stream_mode="custom"
        )
    )

    assert events
    assert all(event.get("type") == "validation" for event in events)
    stages = [(event["stage"], event["status"]) for event in events]
    assert ("target", "error") in stages
    assert ("report", "failed") in stages
    for event in events:
        if "detail" in event:
            assert len(event["detail"]) <= validation.EVENT_PREVIEW_CHARS
        assert "C:\\Users" not in str(event)


def test_emit_validation_payload_and_detail_truncation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def fake_writer(event: dict[str, Any]) -> None:
        captured.append(event)

    monkeypatch.setattr(validation, "_writer", lambda: fake_writer)

    validation._emit_validation(
        "verdict",
        "complete",
        role="inspetor",
        requirement_id="R1",
        check_id="C1",
        verdict="conforme",
        outcome="aprovado",
        detail="x" * 900,
        counts={"requirements": 2},
    )
    validation._emit_validation("target", "resolved")

    assert captured[0]["type"] == "validation"
    assert captured[0]["stage"] == "verdict"
    assert captured[0]["status"] == "complete"
    assert captured[0]["role"] == "inspetor"
    assert captured[0]["requirement_id"] == "R1"
    assert captured[0]["check_id"] == "C1"
    assert captured[0]["verdict"] == "conforme"
    assert captured[0]["outcome"] == "aprovado"
    assert captured[0]["counts"] == {"requirements": 2}
    assert len(captured[0]["detail"]) == validation.EVENT_PREVIEW_CHARS
    assert captured[0]["detail"].endswith("...")
    assert set(captured[1]) == {"type", "stage", "status"}
