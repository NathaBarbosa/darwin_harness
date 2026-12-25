"""Testes da tool run_python (sandbox Docker) sem depender do Docker."""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

import subprocess

import pytest

from hardness_agent import sandbox
from hardness_agent.tools import TOOLS, run_python


def test_run_python_is_registered() -> None:
    assert run_python in TOOLS
    names = {t.name for t in TOOLS}
    assert "run_python" in names
    assert "calculator" in names


def test_run_python_requires_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sandbox.shutil, "which", lambda _: None)
    result = run_python.invoke({"code": "print(1)"})
    assert "Docker" in result


def test_run_python_builds_restricted_command(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class FakeProc:
        returncode = 0
        stdout = "391\n"
        stderr = ""

    def fake_run(cmd, **kwargs):  # noqa: ANN001
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(sandbox.shutil, "which", lambda _: "docker")
    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)

    result = run_python.invoke({"code": "print(17 * 23)"})

    cmd = captured["cmd"]
    assert cmd[:2] == ["docker", "run"]
    assert "--network" in cmd and cmd[cmd.index("--network") + 1] == "none"
    assert "--read-only" in cmd
    assert "--memory" in cmd
    assert "--cpus" in cmd
    assert "--pids-limit" in cmd
    assert captured["kwargs"]["timeout"] == 30
    assert "391" in result
    assert "ok" in result


def test_run_python_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(cmd, **kwargs):  # noqa: ANN001
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout"))

    monkeypatch.setattr(sandbox.shutil, "which", lambda _: "docker")
    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)

    result = run_python.invoke({"code": "import time; time.sleep(999)"})
    assert "timeout" in result.lower()


def test_run_python_truncates_large_output(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProc:
        returncode = 0
        stdout = "x" * 50_000
        stderr = ""

    monkeypatch.setattr(sandbox.shutil, "which", lambda _: "docker")
    monkeypatch.setattr(sandbox.subprocess, "run", lambda cmd, **kwargs: FakeProc())

    result = run_python.invoke({"code": "print('x' * 50000)"})
    assert len(result) < 50_000
    assert "truncada" in result
