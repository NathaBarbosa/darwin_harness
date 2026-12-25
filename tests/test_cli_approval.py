"""Testes do fluxo de aprovação no CLI (run_turn com interrupts de terminal)."""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

from langchain_core.messages import AIMessage
from langgraph.types import Command

from darwin import cli
from darwin.cli import run_turn


class FakeInterrupt:
    def __init__(self, value) -> None:
        self.value = value


class FakeState:
    def __init__(self, messages, interrupts=()) -> None:
        self.values = {"messages": messages}
        self.interrupts = interrupts


class FakeGraph:
    """Grafo que emite `rounds` rodadas de interrupt de terminal e encerra."""

    def __init__(self, rounds: int = 1) -> None:
        self.rounds = rounds
        self.stream_payloads: list = []
        self._calls = 0

    def stream(self, payload, config=None, stream_mode=None):  # noqa: ANN001, ANN202
        self.stream_payloads.append(payload)
        self._calls += 1
        return iter(())  # sem chunks de mensagem

    def get_state(self, config):  # noqa: ANN001, ANN202
        if self._calls <= self.rounds:
            return FakeState(
                [AIMessage(content="resposta final")],
                interrupts=(FakeInterrupt({"type": "terminal_approval", "command": "dir"}),),
            )
        return FakeState([AIMessage(content="resposta final")], interrupts=())


def test_run_turn_approves_and_resumes() -> None:
    graph = FakeGraph(rounds=1)
    prompts: list[str] = []

    final = run_turn(
        graph,
        "liste os arquivos",
        {"configurable": {"thread_id": "t1"}},
        prompt=lambda command: prompts.append(command) or True,
    )

    assert prompts == ["dir"]  # comando impresso/perguntado
    assert final == "resposta final"
    assert len(graph.stream_payloads) == 2
    resume_cmd = graph.stream_payloads[1]
    assert isinstance(resume_cmd, Command)
    assert resume_cmd.resume is True


def test_run_turn_rejects_and_resumes_with_false() -> None:
    graph = FakeGraph(rounds=1)
    prompts: list[str] = []

    run_turn(
        graph,
        "apague tudo",
        {},
        prompt=lambda command: prompts.append(command) or False,
    )

    assert len(prompts) == 1
    resume_cmd = graph.stream_payloads[1]
    assert isinstance(resume_cmd, Command)
    assert resume_cmd.resume is False


def test_run_turn_without_interrupt_preserves_behavior() -> None:
    graph = FakeGraph(rounds=0)
    prompts: list[str] = []

    final = run_turn(graph, "oi", {}, prompt=lambda command: prompts.append(command))

    assert prompts == []  # nenhuma aprovação pedida
    assert len(graph.stream_payloads) == 1
    assert final == "resposta final"


def test_prompt_approval_reads_yes(monkeypatch, capsys) -> None:
    answers = iter(["s"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.prompt_approval("dir") is True
    assert "dir" in capsys.readouterr().out  # comando impresso antes do prompt


def test_prompt_approval_reads_no(monkeypatch) -> None:
    answers = iter(["n"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.prompt_approval("dir") is False


def test_prompt_approval_reprompts_on_invalid_answer(monkeypatch) -> None:
    answers = iter(["quiz", "talvez", "N"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))

    assert cli.prompt_approval("dir") is False


def test_prompt_approval_denies_on_eof(monkeypatch) -> None:
    def raise_eof(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", raise_eof)

    assert cli.prompt_approval("dir") is False  # padrão seguro: negar