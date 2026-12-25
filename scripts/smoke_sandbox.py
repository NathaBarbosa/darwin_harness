"""Smoke test manual do sandbox (fora do pytest, exige Docker).

Cobre os cenários da spec `sandbox-execucao` contra containers reais:
saída/status, rede, filesystem, hardening, workspace por thread, workspace
efêmero sem contexto e limites por chamada.

Uso:
    uv run python scripts/smoke_sandbox.py

Sai com código 1 se algum check falhar. Workspaces `smoke-*` criados no
root são removidos ao final.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from darwin.config import get_settings
from darwin.sandbox import run_python

NETWORK_CODE = (
    "import urllib.request\n"
    "try:\n"
    "    urllib.request.urlopen('https://example.com', timeout=3)\n"
    "    print('REDE ABERTA (inesperado)')\n"
    "except Exception as e:\n"
    "    print('REDE BLOQUEADA (esperado):', type(e).__name__)\n"
)

WRITE_ETC_CODE = (
    "try:\n"
    "    open('/etc/teste', 'w').write('x')\n"
    "    print('ESCRITA PERMITIDA (inesperado)')\n"
    "except Exception as e:\n"
    "    print('FS READ-ONLY (esperado):', type(e).__name__)\n"
)

HARDENING_CODE = (
    "import os\n"
    "caps = [l for l in open('/proc/self/status') if l.startswith('CapEff')][0].split()[1]\n"
    "print('UID', os.geteuid())\n"
    "print('CAPEFF', caps)\n"
)

TMPFS_CODE = (
    "line = [l for l in open('/proc/mounts') if l.split()[1] == '/tmp'][0]\n"
    "print('TMPFS_LINE', line)\n"
)

FAILURES: list[str] = []


def check(name: str, result: str, must_contain: list[str]) -> None:
    missing = [s for s in must_contain if s not in result]
    if missing:
        print(f"[FAIL] {name} (ausente: {missing})")
        print("       resultado:", result[:300].replace("\n", " | "))
        FAILURES.append(name)
    else:
        print(f"[OK]   {name}")


def invoke(code: str, thread_id: str | None = None, **kwargs) -> str:
    payload = {"code": code, **kwargs}
    if thread_id:
        return run_python.invoke(payload, config={"configurable": {"thread_id": thread_id}})
    return run_python.invoke(payload)


def main() -> int:
    thread = f"smoke-{uuid.uuid4().hex[:8]}"
    other_thread = f"smoke-{uuid.uuid4().hex[:8]}"

    check("calculo basico", invoke("print(17 * 23)"), ["[sandbox: ok]", "391"])
    check(
        "numpy/pandas na imagem",
        invoke("import numpy, pandas; print('libs', numpy.__version__, pandas.__version__)"),
        ["[sandbox: ok]", "libs"],
    )
    check("rede bloqueada", invoke(NETWORK_CODE), ["REDE BLOQUEADA"])
    check("filesystem read-only", invoke(WRITE_ETC_CODE), ["FS READ-ONLY"])
    check(
        "usuario nao-root e capabilities vazias",
        invoke(HARDENING_CODE),
        ["UID 1000", "CAPEFF 0000000000000000"],
    )
    check("tmpfs /tmp com limite", invoke(TMPFS_CODE), ["tmpfs", "size="])
    check(
        "escrita em /workspace",
        invoke("open('/workspace/arquivo.txt', 'w').write('x'); print('gravou')"),
        ["[sandbox: ok]", "gravou"],
    )

    # persistência na mesma thread e isolamento entre threads
    check(
        "workspace: grava na thread",
        invoke("open('/workspace/persist.txt', 'w').write('darwin-ok'); print('escrito')", thread_id=thread),
        ["[sandbox: ok]", "escrito"],
    )
    check(
        "workspace: persiste na chamada seguinte (mesma thread)",
        invoke("print('lido:', open('/workspace/persist.txt').read())", thread_id=thread),
        ["[sandbox: ok]", "lido: darwin-ok"],
    )
    check(
        "workspace: isolado entre threads",
        invoke("open('/workspace/persist.txt')", thread_id=other_thread),
        ["falhou (exit code 1)"],
    )

    # efêmero sem contexto de thread
    invoke("open('/workspace/eph.txt', 'w').write('x'); print('ok')")
    check(
        "workspace efemero sem thread nao persiste",
        invoke("open('/workspace/eph.txt')"),
        ["falhou (exit code 1)"],
    )

    # limites por chamada
    check(
        "timeout_s acima do teto e rejeitado",
        invoke("print(1)", timeout_s=99999),
        ["timeout_s", "120"],
    )

    # limpeza dos workspaces smoke-* criados nesta execução
    root = Path(get_settings().sandbox_workspace_root).expanduser()
    for tid in (thread, other_thread):
        shutil.rmtree(root / tid, ignore_errors=True)

    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) falharam: {FAILURES}")
        return 1
    print("\nTodos os checks passaram.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())