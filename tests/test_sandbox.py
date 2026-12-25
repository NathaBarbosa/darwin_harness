"""Testes da tool run_python (sandbox Docker) sem depender do Docker."""

from __future__ import annotations

import os

os.environ["LANGSMITH_TRACING"] = "false"

import subprocess
from pathlib import Path

import pytest

from darwin import sandbox
from darwin.tools import TOOLS, run_python


class OkProc:
    """Resposta genérica para comandos docker mockados fora do `docker run`."""

    returncode = 0
    stdout = ""
    stderr = ""


class RunProc:
    """Resposta do `docker run` mockado."""

    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _install_fake_docker(
    monkeypatch: pytest.MonkeyPatch,
    *,
    run_proc: RunProc | None = None,
    run_exc: Exception | None = None,
    inspect_rc: int = 0,
) -> list[tuple[list[str], dict]]:
    """Patcher `which`/`subprocess.run`; retorna a lista de chamadas (cmd, kwargs)."""
    calls: list[tuple[list[str], dict]] = []

    def fake_run(cmd, **kwargs):  # noqa: ANN001
        cmd = list(cmd)
        calls.append((cmd, kwargs))
        if cmd[:2] == ["docker", "run"]:
            if run_exc is not None:
                raise run_exc
            return run_proc if run_proc is not None else RunProc(stdout="ok\n")
        if cmd[:2] == ["docker", "image"]:
            return type("InspectProc", (), {"returncode": inspect_rc})()
        return OkProc()  # docker kill

    monkeypatch.setattr(sandbox.shutil, "which", lambda _: "docker")
    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    return calls


def _run_calls(calls: list[tuple[list[str], dict]]) -> list[tuple[list[str], dict]]:
    return [(c, k) for c, k in calls if c[:2] == ["docker", "run"]]


def _mount(cmd: list[str], container_path: str) -> tuple[str, bool] | None:
    """Retorna (origem_no_host, somente_leitura) do mount -v de container_path."""
    suffix_plain = ":" + container_path
    suffix_ro = ":" + container_path + ":ro"
    for i, tok in enumerate(cmd):
        if tok == "-v" and i + 1 < len(cmd):
            spec = cmd[i + 1]
            if spec.endswith(suffix_ro):
                return spec[: -len(suffix_ro)], True
            if spec.endswith(suffix_plain):
                return spec[: -len(suffix_plain)], False
    return None


def _flag(cmd: list[str], name: str) -> str:
    return cmd[cmd.index(name) + 1]


def test_tools_registry_complete() -> None:
    assert run_python in TOOLS
    names = {t.name for t in TOOLS}
    assert names == {
        "calculator", "run_python", "run_terminal", "web_fetch", "web_search",
        "deep_research", "read_file", "write_file", "edit_file", "list_dir",
        "find_files", "grep_files",
    }


def test_run_python_requires_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sandbox.shutil, "which", lambda _: None)
    result = run_python.invoke({"code": "print(1)"})
    assert "Docker" in result


def test_run_python_builds_restricted_command(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_fake_docker(monkeypatch, run_proc=RunProc(stdout="391\n"))

    result = run_python.invoke({"code": "print(17 * 23)"})

    (run_cmd, run_kwargs), = _run_calls(calls)
    assert run_cmd[:2] == ["docker", "run"]
    assert run_cmd[1] == "run"
    assert _flag(run_cmd, "--name").startswith("darwin-sandbox-")
    assert _flag(run_cmd, "--network") == "none"
    assert "--read-only" in run_cmd
    assert _flag(run_cmd, "--memory") == "512m"
    assert float(_flag(run_cmd, "--cpus")) == 1.0
    assert _flag(run_cmd, "--pids-limit") == "256"
    # hardening da mudança robust-sandbox
    assert _flag(run_cmd, "--security-opt") == "no-new-privileges=true"
    assert _flag(run_cmd, "--cap-drop") == "ALL"
    assert _flag(run_cmd, "--tmpfs") == "/tmp:rw,size=64m"
    assert _flag(run_cmd, "--workdir") == "/workspace"
    # mounts: código ro em /code; workspace em /workspace (efêmero sem thread)
    code_mount = _mount(run_cmd, "/code")
    assert code_mount is not None and code_mount[1] is True
    ws_mount = _mount(run_cmd, "/workspace")
    assert ws_mount is not None and ws_mount[1] is False
    assert "darwin_sandbox_ws_" in ws_mount[0]
    # script e imagem
    assert run_cmd[-3:] == ["python", "-I", "/code/main.py"]
    assert run_kwargs["timeout"] == 30
    assert "391" in result
    assert "ok" in result


def test_run_python_reports_failure_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_docker(
        monkeypatch, run_proc=RunProc(returncode=1, stderr="ValueError: boom\n")
    )

    result = run_python.invoke({"code": "raise ValueError('boom')"})

    assert "[sandbox: falhou (exit code 1)]" in result
    assert "ValueError: boom" in result


def test_missing_image_reports_build_command(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_fake_docker(monkeypatch, inspect_rc=1)

    result = run_python.invoke({"code": "print(1)"})

    assert "build_sandbox_image.py" in result
    assert "darwin-sandbox" in result
    assert not _run_calls(calls)  # nenhum container foi criado


def test_run_python_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_fake_docker(
        monkeypatch,
        run_exc=subprocess.TimeoutExpired(cmd=["docker", "run"], timeout=30),
    )

    result = run_python.invoke({"code": "import time; time.sleep(999)"})

    assert "timeout" in result.lower()
    # o container nomeado do `docker run` deve ser morto no timeout
    run_cmd = _run_calls(calls)[0][0]
    container_name = _flag(run_cmd, "--name")
    kill_cmds = [c for c, _ in calls if c[:2] == ["docker", "kill"]]
    assert kill_cmds == [["docker", "kill", container_name]]


def test_run_python_truncates_large_output(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_docker(monkeypatch, run_proc=RunProc(stdout="x" * 50_000))

    result = run_python.invoke({"code": "print('x' * 50000)"})

    assert len(result) < 50_000
    assert "truncada" in result


# --------------------------------------------------------------------------
# Workspace por thread (robust-sandbox)
# --------------------------------------------------------------------------


def test_ephemeral_workspace_without_thread_context(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "ws-root"
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(root))
    calls = _install_fake_docker(monkeypatch)

    run_python.invoke({"code": "print(1)"})

    run_cmd = _run_calls(calls)[0][0]
    src, read_only = _mount(run_cmd, "/workspace")
    assert src is not None and not read_only
    assert "darwin_sandbox_ws_" in src  # tempdir efêmero, não o root
    assert not Path(src).exists()  # removido ao final da chamada


def test_workspace_same_thread_reused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "ws-root"
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(root))
    calls = _install_fake_docker(monkeypatch)
    config = {"configurable": {"thread_id": "thread-a"}}

    run_python.invoke({"code": "print(1)"}, config=config)
    run_python.invoke({"code": "print(2)"}, config=config)

    run_cmds = [c for c, _ in _run_calls(calls)]
    assert len(run_cmds) == 2
    srcs = {_mount(cmd, "/workspace")[0] for cmd in run_cmds}
    assert len(srcs) == 1
    src = Path(next(iter(srcs)))
    assert src == root / "thread-a"
    assert src.is_dir()


def test_workspace_isolation_between_threads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "ws-root"
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(root))
    calls = _install_fake_docker(monkeypatch)

    run_python.invoke({"code": "print(1)"}, config={"configurable": {"thread_id": "thread-a"}})
    run_python.invoke({"code": "print(1)"}, config={"configurable": {"thread_id": "thread-b"}})

    run_cmds = [c for c, _ in _run_calls(calls)]
    src_a = Path(_mount(run_cmds[0], "/workspace")[0])
    src_b = Path(_mount(run_cmds[1], "/workspace")[0])
    assert src_a == root / "thread-a"
    assert src_b == root / "thread-b"
    assert src_a != src_b


def test_workspace_sanitizes_malicious_thread_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = tmp_path / "ws-root"
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(root))
    calls = _install_fake_docker(monkeypatch)

    # "/" vira "_"; o nome sanitizado permanece dentro do root
    run_python.invoke(
        {"code": "print(1)"}, config={"configurable": {"thread_id": "a/b/../c"}}
    )

    run_cmd = _run_calls(calls)[0][0]
    src = Path(_mount(run_cmd, "/workspace")[0])
    assert src.parent == root
    assert ".." not in src.parts


@pytest.mark.parametrize("thread_id", ["..", ".", "../../etc/passwd"])
def test_workspace_rejects_unsafe_thread_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, thread_id: str
) -> None:
    root = tmp_path / "ws-root"
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(root))
    calls = _install_fake_docker(monkeypatch)

    run_python.invoke({"code": "print(1)"}, config={"configurable": {"thread_id": thread_id}})

    run_cmd = _run_calls(calls)[0][0]
    src = _mount(run_cmd, "/workspace")[0]
    assert "darwin_sandbox_ws_" in src  # fallback efêmero, sem escape do root


# --------------------------------------------------------------------------
# Modo container (SANDBOX_DATA_VOLUME — docker-out-of-docker, docker-web D7)
# --------------------------------------------------------------------------


def test_container_mode_uses_stdin_and_volume(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SANDBOX_DATA_VOLUME", "darwin-data")
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(tmp_path / "ws"))
    calls = _install_fake_docker(monkeypatch, run_proc=RunProc(stdout="ok\n"))

    run_python.invoke(
        {"code": "print(1)"},
        config={"configurable": {"thread_id": "thread-vol"}},
    )

    (run_cmd, run_kwargs) = _run_calls(calls)[0]
    assert run_kwargs.get("input") == "print(1)"  # código via stdin
    assert run_cmd[-3:] == ["python", "-I", "-"]
    assert "-v" in run_cmd
    assert run_cmd[run_cmd.index("-v") + 1] == "darwin-data:/data"
    assert run_cmd[run_cmd.index("--workdir") + 1] == str(tmp_path / "ws" / "thread-vol")
    assert "/code" not in " ".join(run_cmd)  # sem mount de código


def test_container_mode_ephemeral_no_mount(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SANDBOX_DATA_VOLUME", "darwin-data")
    calls = _install_fake_docker(monkeypatch, run_proc=RunProc(stdout="ok\n"))

    run_python.invoke({"code": "print(1)"})  # sem thread → efêmero

    run_cmd = _run_calls(calls)[0][0]
    assert "-v" not in run_cmd
    assert run_cmd[run_cmd.index("--workdir") + 1] == "/tmp"


def test_container_mode_chowns_workspace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # a app container roda como root; o sandbox como uid 1000 — sem chown,
    # escritas no volume falhariam com PermissionError (e2e real)
    monkeypatch.setenv("SANDBOX_DATA_VOLUME", "darwin-data")
    monkeypatch.setenv("SANDBOX_WORKSPACE_ROOT", str(tmp_path / "ws"))
    _install_fake_docker(monkeypatch, run_proc=RunProc(stdout="ok\n"))
    chowned: list[tuple[str, int, int]] = []
    # raising=False: `os.chown` não existe no Windows (produção trata como no-op)
    monkeypatch.setattr(
        sandbox.os, "chown", lambda p, u, g: chowned.append((str(p), u, g)), raising=False
    )

    run_python.invoke(
        {"code": "print(1)"},
        config={"configurable": {"thread_id": "thread-ch"}},
    )

    assert chowned and chowned[0][1:] == (1000, 1000)


def test_host_mode_unchanged_without_volume_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SANDBOX_DATA_VOLUME", raising=False)
    calls = _install_fake_docker(monkeypatch, run_proc=RunProc(stdout="ok\n"))

    run_python.invoke({"code": "print(1)"})

    run_cmd = _run_calls(calls)[0][0]
    assert run_cmd[-3:] == ["python", "-I", "/code/main.py"]
    assert any(spec.endswith(":/code:ro") for spec in _mount_specs(run_cmd))


def _mount_specs(cmd: list[str]) -> list[str]:
    return [cmd[i + 1] for i, tok in enumerate(cmd) if tok == "-v"]


# --------------------------------------------------------------------------
# Limites por chamada: timeout_s / memory_mb (robust-sandbox)
# --------------------------------------------------------------------------


def test_timeout_s_within_cap_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_fake_docker(monkeypatch)

    run_python.invoke({"code": "print(1)", "timeout_s": 60})

    _, run_kwargs = _run_calls(calls)[0]
    assert run_kwargs["timeout"] == 60


def test_memory_mb_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _install_fake_docker(monkeypatch)

    run_python.invoke({"code": "print(1)", "memory_mb": 1024})

    run_cmd = _run_calls(calls)[0][0]
    assert _flag(run_cmd, "--memory") == "1024m"


@pytest.mark.parametrize("bad_timeout", [0, -5, 121, 9999])
def test_timeout_s_invalid_rejected(
    monkeypatch: pytest.MonkeyPatch, bad_timeout: int
) -> None:
    calls = _install_fake_docker(monkeypatch)

    result = run_python.invoke({"code": "print(1)", "timeout_s": bad_timeout})

    assert "timeout_s" in result
    assert not _run_calls(calls)  # nenhum container criado
    if bad_timeout > 120:
        assert "120" in result  # mensagem informa o teto


@pytest.mark.parametrize("bad_memory", [10, 63, 2049, 99999])
def test_memory_mb_invalid_rejected(
    monkeypatch: pytest.MonkeyPatch, bad_memory: int
) -> None:
    calls = _install_fake_docker(monkeypatch)

    result = run_python.invoke({"code": "print(1)", "memory_mb": bad_memory})

    assert "memory_mb" in result
    assert not _run_calls(calls)  # nenhum container criado
    if bad_memory > 2048:
        assert "2048" in result  # mensagem informa o teto