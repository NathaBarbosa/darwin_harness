# ============================================================================
# darwin-web — imagem multi-stage: Node builda o frontend; Python serve a app.
#
# Build:  docker build -t darwin-web:dev .
# Run:    docker compose up -d --build   (recomendado — ver compose.yaml)
# ============================================================================

# ---- Estágio 1: frontend (Vite + React + HeroUI) ---------------------------
FROM node:26-slim AS webbuild
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# ---- Estágio 2: runtime Python ----------------------------------------------
FROM python:3.15-slim

# docker-ce-cli (sandbox via socket montado — docker-out-of-docker) +
# git/curl úteis para run_terminal dentro do container.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        git \
        gnupg \
    && install -m 0755 -d /etc/apt/keyrings \
    && curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc \
    && . /etc/os-release \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian ${VERSION_CODENAME} stable" \
         > /etc/apt/sources.list.d/docker.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends docker-ce-cli \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

# Dependências primeiro (cache de camada via lockfile)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Código da app + frontend buildado
COPY src ./src
COPY --from=webbuild /build/web/dist ./web/dist
RUN uv sync --frozen --no-dev

# Bind padrão em container (compose publica só em 127.0.0.1 do host)
ENV DARWIN_WEB_HOST=0.0.0.0
EXPOSE 8000

CMD ["/app/.venv/bin/darwin-web"]