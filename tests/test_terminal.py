"""Testes da tool run_terminal (terminal no host com aprovação humana)."""

from __future__ import annotations

import json
import os

os.environ["LANGSMITH_TRACING"] = "false"

import subprocess
from pathlib import Path

import pytest

from darwin import terminal
from darwin.terminal import run_terminal


class FakeProc:
    """Popen falso: devolve saída/pré-condição pré-definida."""

    def __init__(self, returncode: int = 0, output: str = "ok\n", timeout_exc: bool = False) -> None:
        self.returncode = returncode
        self.pid = 4242
        self._output = output
        self._timeout_exc = timeout_exc

    def communicate(self, timeout=None):
        if self._timeout_exc:
            raise subprocess.TimeoutExpired(cmd="x", timeout=timeout)
        return self._output, ""


@pytest.fixture()
def audit_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "audit.log"
    monkeypatch.setenv("TERMINAL_AUDIT_LOG", str(path))
    return path


def _patch_popen(monkeypatch: pytest.MonkeyPatch, proc: FakeProc) -> dict:
    """Mocka Popen/_kill_tree; devolve registro de chamadas."""
    calls: dict = {"popen": 0, "command": None, "kwargs": {}, "kill": []}

    def fake_popen(command, **kwargs):
        calls["popen"] += 1
        calls["command"] = command
        calls["kwargs"] = kwargs
        return proc

    monkeypatch.setattr(terminal.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(terminal, "kill_tree", lambda pid: calls["kill"].append(pid))
    return calls


def _patch_interrupt(monkeypatch: pytest.MonkeyPatch, decision) -> list:
    """Mocka interrupt registrando o payload; devolve a lista de payloads."""
    seen: list = []

    def fake_interrupt(payload):
        seen.append(payload)
        return decision

    monkeypatch.setattr(terminal, "interrupt", fake_interrupt)
    return seen


def _audit_entries(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_approval_executes_and_audits(monkeypatch, audit_path: Path) -> None:
    seen = _patch_interrupt(monkeypatch, True)
    calls = _patch_popen(monkeypatch, FakeProc(returncode=0, output="arquivos\n"))

    result = run_terminal.invoke({"command": "dir"})

    assert seen == [{"type": "terminal_approval", "command": "dir"}]
    assert calls["popen"] == 1
    assert "[terminal: ok]" in result
    assert "arquivos" in result
    entry = _audit_entries(audit_path)[0]
    assert entry["command"] == "dir"
    assert entry["decision"] == "aprovado"
    assert entry["result"] == 0


def test_rejection_does_not_execute(monkeypatch, audit_path: Path) -> None:
    _patch_interrupt(monkeypatch, False)
    calls = _patch_popen(monkeypatch, FakeProc())

    result = run_terminal.invoke({"command": "del /q algo"})

    assert calls["popen"] == 0  # nenhum processo criado
    assert "REJEITADO" in result
    entry = _audit_entries(audit_path)[0]
    assert entry["decision"] == "rejeitado"


def test_timeout_kills_tree(monkeypatch, audit_path: Path) -> None:
    _patch_interrupt(monkeypatch, True)
    calls = _patch_popen(monkeypatch, FakeProc(timeout_exc=True))

    result = run_terminal.invoke({"command": "ping -t 127.0.0.1"})

    assert "timeout" in result.lower()
    assert calls["kill"] == [4242]  # árvore do processo morto no timeout
    entry = _audit_entries(audit_path)[0]
    assert entry["decision"] == "aprovado"
    assert entry["result"] == "timeout"


def test_failure_exit_code(monkeypatch, audit_path: Path) -> None:
    _patch_interrupt(monkeypatch, True)
    _patch_popen(monkeypatch, FakeProc(returncode=2, output="erro\n"))

    result = run_terminal.invoke({"command": "comando invalido"})

    assert "[terminal: falhou (exit code 2)]" in result


def test_truncates_large_output(monkeypatch, audit_path: Path) -> None:
    _patch_interrupt(monkeypatch, True)
    _patch_popen(monkeypatch, FakeProc(output="x" * 50_000))

    result = run_terminal.invoke({"command": "type grande.txt"})

    assert len(result) < 50_000
    assert "truncada" in result


def test_child_env_strips_secret_variables(monkeypatch) -> None:
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-segredo")
    monkeypatch.setenv("LANGSMITH_TOKEN", "abc")
    monkeypatch.setenv("MY_PASSWORD", "123")
    monkeypatch.setenv("PATH", "C:\\bin")

    env = terminal.child_env()

    assert "NVIDIA_API_KEY" not in env
    assert "LANGSMITH_TOKEN" not in env
    assert "MY_PASSWORD" not in env
    assert env["PATH"] == "C:\\bin"


def test_popen_uses_new_process_group(monkeypatch, audit_path: Path) -> None:
    _patch_interrupt(monkeypatch, True)
    calls = _patch_popen(monkeypatch, FakeProc())

    run_terminal.invoke({"command": "echo oi"})

    kwargs = calls["kwargs"]
    if os.name == "nt":
        assert kwargs["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        assert kwargs["start_new_session"] is True
    assert kwargs["env"]  # ambiente filtrado sempre presente


def test_audit_failure_does_not_break_execution(monkeypatch, tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("sou um arquivo")
    monkeypatch.setenv("TERMINAL_AUDIT_LOG", str(blocker / "audit.log"))
    _patch_interrupt(monkeypatch, True)
    _patch_popen(monkeypatch, FakeProc(output="ok\n"))

    result = run_terminal.invoke({"command": "echo oi"})

    assert "[terminal: ok]" in result  # auditoria é best-effort


# --------------------------------------------------------------------------
# execute_command reutilizável (validação em worktrees, task 2.1)
# --------------------------------------------------------------------------


def test_execute_command_uses_alternative_cwd(monkeypatch, tmp_path: Path) -> None:
    seen: dict = {}

    def fake_popen(command, **kwargs):
        seen["command"] = command
        seen["kwargs"] = kwargs
        return FakeProc(returncode=0, output="ok\n")

    monkeypatch.setattr(terminal.subprocess, "Popen", fake_popen)

    code, output = terminal.execute_command("echo oi", 10, cwd=tmp_path)

    assert code == 0
    assert output == "ok\n"
    assert seen["command"] == "echo oi"
    assert seen["kwargs"]["cwd"] == str(tmp_path)


def test_execute_command_without_cwd_keeps_default(monkeypatch) -> None:
    seen: dict = {}

    def fake_popen(command, **kwargs):
        seen["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(terminal.subprocess, "Popen", fake_popen)

    terminal.execute_command("echo oi", 10)

    assert "cwd" not in seen["kwargs"]


def test_execute_command_runs_in_real_directory(tmp_path: Path) -> None:
    command = "cd" if os.name == "nt" else "pwd"

    code, output = terminal.execute_command(command, 20, cwd=tmp_path)

    assert code == 0
    assert tmp_path.name in output


def test_execute_command_timeout_kills_tree(monkeypatch) -> None:
    killed: list = []
    monkeypatch.setattr(terminal, "kill_tree", lambda pid: killed.append(pid))
    monkeypatch.setattr(
        terminal.subprocess, "Popen", lambda command, **kwargs: FakeProc(timeout_exc=True)
    )

    code, output = terminal.execute_command("demorado", 1)

    assert code is None
    assert output == ""
    assert killed == [4242]


def test_audit_command_records_surface_and_run_id(monkeypatch, audit_path: Path) -> None:
    from darwin.config import get_settings

    terminal.audit_command(
        get_settings(),
        "pytest -q",
        "aprovado",
        0,
        surface="validation",
        run_id="run-42",
    )

    entry = _audit_entries(audit_path)[0]
    assert entry["command"] == "pytest -q"
    assert entry["decision"] == "aprovado"
    assert entry["result"] == 0
    assert entry["surface"] == "validation"
    assert entry["run_id"] == "run-42"


def test_run_terminal_audit_keeps_original_fields(monkeypatch, audit_path: Path) -> None:
    _patch_interrupt(monkeypatch, True)
    _patch_popen(monkeypatch, FakeProc())

    run_terminal.invoke({"command": "dir"})

    entry = _audit_entries(audit_path)[0]
    assert set(entry) == {"ts", "command", "decision", "result"}