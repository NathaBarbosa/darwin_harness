# Imagem da sandbox da tool run_python do Darwin.
# Build (uma vez por máquina): uv run python scripts/build_sandbox_image.py
FROM python:3.13-slim

# Bibliotecas de dados para o copiloto (faixas compatíveis com Python 3.13).
RUN pip install --no-cache-dir "numpy>=2.1,<3" "pandas>=2.2,<3"

# Usuário não-root: o container não roda como root.
RUN useradd -m -u 1000 sandbox
USER sandbox

WORKDIR /workspace
ENV PYTHONUNBUFFERED=1