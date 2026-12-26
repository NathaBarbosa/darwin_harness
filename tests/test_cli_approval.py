"""Testes do fluxo de aprovação no CLI (interrupts de terminal e de arquivo)."""

from __future__ import annotations

import os
from types import SimpleNamespace

os.environ["LANGSMITH_TRACING"] = "false"

from langchain_core.messages import AIMessage
from langgraph.types import Command

from darwin import cli
from darwin.cli import build_run_config, run_turn
from darwin.validation import validation_recursion_limit

TERMINAL_PAYLOAD = {"type": "terminal_approval", "command": "dir"}
FILE_PAYLOAD = {"type": "file_approval", "operation": "write", "path": "teste.md", "preview": "olá"}
VALIDATION_PAYLOAD = {
    "type": "validation_approval",
    "commit": "abc123def456",
    "base": "def789abc012",
    "commands": [
        {
            "id": "C1",
            "command": "uv run pytest -q",
            "requirements": ["R1", "R2"],
            "rationale": "confirma a soma",
        },
        {
            "id": "C2",
            "command": "echo ok",
            "requirements": ["R2"],
        },
    ],
}


class FakeInterrupt:
    def __init__(self, value) -> None:
        self.value = value


class FakeState:
    def __init__(self, messages, interrupts=()) -> None:
        self.values = {"messages": messages}
        self.interrupts = interrupts


class FakeGraph:
    """Grafo que emite `rounds` rodadas de interrupt e encerra com resposta final."""

    def __init__(self, rounds: int = 1, payload: dict | None = None) -> None:
        self.rounds = rounds
        self.payload = payload if payload is not None else TERMINAL_PAYLOAD
        self.stream_payloads: list = []
        self._calls = 0

    def stream(self, payload, config=None, stream_mode=None):
        self.stream_payloads.append(payload)
        self._calls += 1
        return iter(())  # sem chunks de mensagem

    def get_state(self, config):
        if self._calls <= self.rounds:
            return FakeState(
                [AIMessage(content="resposta final")],
                interrupts=(FakeInterrupt(self.payload),),
            )
        return FakeState([AIMessage(content="resposta final")], interrupts=())


def test_run_turn_approves_and_resumes() -> None:
    graph = FakeGraph(rounds=1)
    prompts: list[dict] = []

    final = run_turn(
        graph,
        "liste os arquivos",
        {"configurable": {"thread_id": "t1"}},
        prompt=lambda payload: prompts.append(payload) or True,
    )

    assert prompts == [TERMINAL_PAYLOAD]  # payload do interrupt entregue ao prompt
    assert final == "resposta final"
    assert len(graph.stream_payloads) == 2
    resume_cmd = graph.stream_payloads[1]
    assert isinstance(resume_cmd, Command)
    assert resume_cmd.resume is True


def test_run_turn_rejects_and_resumes_with_false() -> None:
    graph = FakeGraph(rounds=1)
    prompts: list[dict] = []

    run_turn(graph, "apague tudo", {}, prompt=lambda payload: prompts.append(payload) or False)

    assert len(prompts) == 1
    assert graph.stream_payloads[1].resume is False


def test_run_turn_file_approval_roundtrip() -> None:
    graph = FakeGraph(rounds=1, payload=FILE_PAYLOAD)
    prompts: list[dict] = []

    final = run_turn(graph, "escreva o arquivo", {}, prompt=lambda payload: prompts.append(payload) or True)

    assert prompts == [FILE_PAYLOAD]  # escrita de arquivo também pausa e retoma
    assert final == "resposta final"
    assert graph.stream_payloads[1].resume is True


def test_run_turn_without_interrupt_preserves_behavior() -> None:
    graph = FakeGraph(rounds=0)
    prompts: list[dict] = []

    final = run_turn(graph, "oi", {}, prompt=lambda payload: prompts.append(payload))

    assert prompts == []  # nenhuma aprovação pedida
    assert len(graph.stream_payloads) == 1
    assert final == "resposta final"


def test_prompt_approval_terminal_payload(monkeypatch, capsys) -> None:
    answers = iter(["s"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.prompt_approval(TERMINAL_PAYLOAD) is True
    assert "dir" in capsys.readouterr().out  # comando impresso antes do prompt


def test_prompt_approval_file_payload(monkeypatch, capsys) -> None:
    answers = iter(["n"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.prompt_approval(FILE_PAYLOAD) is False
    out = capsys.readouterr().out
    assert "teste.md" in out  # caminho impresso
    assert "olá" in out  # preview impresso


def test_prompt_approval_file_edit_preview(monkeypatch, capsys) -> None:
    answers = iter(["s"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    payload = {
        "type": "file_approval",
        "operation": "edit",
        "path": "src/a.py",
        "preview": {"old": "linha velha", "new": "linha nova", "occurrences": 1},
    }

    assert cli.prompt_approval(payload) is True
    out = capsys.readouterr().out
    assert "linha velha" in out
    assert "linha nova" in out


def test_prompt_approval_reprompts_on_invalid_answer(monkeypatch) -> None:
    answers = iter(["quiz", "talvez", "N"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.prompt_approval(TERMINAL_PAYLOAD) is False


def test_prompt_approval_denies_on_eof(monkeypatch) -> None:
    def raise_eof(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", raise_eof)

    assert cli.prompt_approval(TERMINAL_PAYLOAD) is False  # padrão seguro: negar


def test_run_turn_validation_approval_roundtrip() -> None:
    graph = FakeGraph(rounds=1, payload=VALIDATION_PAYLOAD)
    prompts: list[dict] = []

    final = run_turn(
        graph,
        "valide a branch feature/x",
        {},
        prompt=lambda payload: prompts.append(payload) or True,
    )

    assert prompts == [VALIDATION_PAYLOAD]
    assert final == "resposta final"
    assert graph.stream_payloads[1].resume is True


def test_prompt_approval_validation_payload_prints_commit_base_and_commands(
    monkeypatch, capsys
) -> None:
    answers = iter(["s"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.prompt_approval(VALIDATION_PAYLOAD) is True
    out = capsys.readouterr().out
    assert "abc123def456" in out
    assert "def789abc012" in out
    assert "C1" in out and "uv run pytest -q" in out
    assert "R1" in out and "R2" in out
    assert "confirma a soma" in out
    assert "C2" in out and "echo ok" in out


def test_prompt_approval_validation_single_decision_rejects(monkeypatch, capsys) -> None:
    answers = iter(["n"])
    calls: list[str] = []

    def fake_input(prompt=""):
        calls.append(prompt)
        return next(answers)

    monkeypatch.setattr("builtins.input", fake_input)

    assert cli.prompt_approval(VALIDATION_PAYLOAD) is False
    # uma única pergunta cobre todos os comandos
    assert len(calls) == 1 and "[s/n]" in calls[0]
    assert "C1" in capsys.readouterr().out


def test_prompt_approval_validation_without_commands(monkeypatch, capsys) -> None:
    answers = iter(["n"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    payload = {"type": "validation_approval", "commit": "abc", "base": "def"}

    assert cli.prompt_approval(payload) is False
    out = capsys.readouterr().out
    assert "nenhum comando" in out


def test_build_run_config_includes_validation_recursion_limit() -> None:
    settings = SimpleNamespace(
        model_name="qwen/qwen4-35b-a3b",
        langsmith_agent_environment="local",
        validation_max_requirements=4,
        validation_max_checks=3,
    )
    config = build_run_config("t1", settings)  # type: ignore[arg-type]

    assert config["configurable"] == {"thread_id": "t1"}
    assert config["recursion_limit"] == validation_recursion_limit(settings)  # type: ignore[arg-type]
    assert config["recursion_limit"] == 4 * 4 + 4 * 3 + 40