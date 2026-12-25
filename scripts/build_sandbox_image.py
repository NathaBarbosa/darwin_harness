"""Constrói a imagem padrão da sandbox (`darwin-sandbox`).

Uso:
    uv run python scripts/build_sandbox_image.py

Lê a tag de ``SANDBOX_IMAGE`` (padrão ``darwin-sandbox:0.1.0``) e roda
``docker build`` em ``docker/sandbox.Dockerfile``. Exige Docker em execução e
rede no host (pull da imagem base e instalacao de numpy/pandas via pip).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from darwin.config import get_settings  # noqa: E402

DOCKERFILE = REPO_ROOT / "docker" / "sandbox.Dockerfile"


def main() -> int:
    image = get_settings().sandbox_image
    cmd = [
        "docker", "build",
        "-t", image,
        "-f", str(DOCKERFILE),
        str(DOCKERFILE.parent),
    ]
    print("Rodando:", " ".join(cmd))
    proc = subprocess.run(cmd)
    if proc.returncode != 0:
        print(f"Build falhou (exit code {proc.returncode}).", file=sys.stderr)
        return proc.returncode
    print(f"Imagem {image} pronta.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())