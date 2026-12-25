# Proposal

## Why

O Darwin (web + API) hoje roda direto no host via `uv run darwin-web`. Containerizar a app dá um ambiente reprodutível e sobe com um comando Docker (`docker compose up`), atendendo ao pedido de "migração para o Docker" — escopo confirmado com o usuário: **a web em container** (CLI no host permanece como está). Docker Engine já existe na máquina (Docker Desktop 29.10.1 — usado pela sandbox desde o início); nada a instalar.

## What Changes

- **Nova capability `docker-deployment`**:
  - `Dockerfile` **multi-stage**: estágio Node builda `web/dist`; estágio Python (`python:3.13-slim` + `uv` + `docker-ce-cli` + utilitários) instala deps e serve o app com `darwin-web`;
  - `compose.yaml`: sobe o app publicando **apenas em `127.0.0.1:8000`** no host, lendo `.env`, com volumes — repositório montado (`FILE_TOOLS_ROOT=/repo`), dados persistentes (`/data`: workspaces de conversa + auditoria de terminal) e **docker socket montado** (sandbox `run_python` funciona via daemon do host — docker-out-of-docker);
  - `DARWIN_WEB_HOST` no `server.py` (default `127.0.0.1`; compose usa `0.0.0.0` internamente com publicação local-only).
- **`terminal-host` MODIFIED**: "Execução de comandos no host" passa a contemplar a implantação containerizada (comandos executam no ambiente do servidor — o container — quando deployado via Docker); cenário novo. Comportamento no host inalterado.
- **`web-api` MODIFIED**: "Uso local single-user" cobre o bind em container (interface do container + publicação restrita a `127.0.0.1` no host); bind no host permanece `127.0.0.1` por padrão.
- `.dockerignore` (contexto de build enxuto: `.git`, `.venv`, `node_modules`, caches).

## Capabilities

### New Capabilities

- `docker-deployment`: empacotamento e execução da app web em container — imagem multi-stage reproduzível, compose local-only, volumes persistentes (projeto/dados/socket), sandbox via docker-out-of-docker e não-regressão do CLI no host.

### Modified Capabilities

- `terminal-host`: "Execução de comandos no host" ganha a alternativa "ambiente de execução do servidor (container)" + cenário de implantação containerizada (título inalterado; comportamento no host idêntico).
- `web-api`: "Uso local single-user" formaliza o bind em container com publicação restrita a `127.0.0.1` no host.

## Impact

- **Novos arquivos**: `Dockerfile`, `.dockerignore`, `compose.yaml`.
- **Código**: `src/darwin/server.py` (host bind via `DARWIN_WEB_HOST`, default inalterado) — mudança mínima.
- **Segurança/limites documentados**: container roda como root (acesso ao socket docker exige; boundary é o próprio container em máquina pessoal); `run_terminal` no container opera no ambiente do container (repo montado rw em `/repo` — mesmo risco do CLI no host, com aprovação HITL); socket docker = controle do daemon pelo container (intrínseco a d-out-d); conflito de porta se web do host e container rodarem juntos.
- **Fora de escopo**: containerizar o CLI; publicar imagem em registry; stack multi-serviço (Studio/LangGraph); hardening/scan de imagem; persistência de skills instaladas dentro do container (volume futuro quando o sistema de skills existir).