"""Smoke test manual do sandbox (fora do pytest, exige Docker)."""

from hardness_agent.sandbox import run_python

NETWORK_CODE = (
    "import urllib.request\n"
    "try:\n"
    "    urllib.request.urlopen('https://example.com', timeout=3)\n"
    "    print('REDE ABERTA (inesperado)')\n"
    "except Exception as e:\n"
    "    print('REDE BLOQUEADA (esperado):', type(e).__name__)\n"
)

WRITE_CODE = (
    "try:\n"
    "    open('/etc/teste', 'w').write('x')\n"
    "    print('ESCRITA PERMITIDA (inesperado)')\n"
    "except Exception as e:\n"
    "    print('FS READ-ONLY (esperado):', type(e).__name__)\n"
)

if __name__ == "__main__":
    print("--- calculo basico ---")
    print(run_python.invoke({"code": "print(17 * 23)"}))
    print("--- rede ---")
    print(run_python.invoke({"code": NETWORK_CODE}))
    print("--- filesystem ---")
    print(run_python.invoke({"code": WRITE_CODE}))
