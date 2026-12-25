# Design

## Context

A app web (`src/darwin/server.py`, uvicorn em `127.0.0.1:8000`) e o frontend (`web/`, Vite→`web/dist` servido pelo FastAPI) rodam no host via `uv run darwin-web`. A sandbox `run_python` já depende de Docker (imagem `darwin-sandbox:0.1.0`). Ver proposal.md (Why) e deltas. Restrições: Docker Desktop no Windows (daemon Linux VM), `.env` com segredos, repositório é o espaço de trabalho do copiloto.

## Goals / Non-Goals

**Goals:**
- `docker compose up` → app web completa (UI + API) disponível em `127.0.0.1:8000`.
- Projecto montado (file tools/terminal operam no repo real), dados persistentes, sandbox funcionando via socket.
- Zero regressão: CLI no host e suíte de testes inalterados.

**Non-Goals:**
- Containerizar CLI/launchers; publicar imagem; stack multi-serviço (Studio); scan/hardening de imagem; volume de skills (sistema de skills não existe ainda).

## Decisions

### D1. Dockerfile multi-stage (node → python+uv+docker-cli)

Estágio 1 `node:24-slim` (LTS próprio da imagem; não depende do Node do host): `npm ci && npm run build` em `web/` → `web/dist`. Estágio 2 `python:3.13-slim`: copia o binário `uv` da imagem oficial `ghcr.io/astral-sh/uv`, `uv sync --frozen --no-dev` (lockfile), copia `src/` e `web/dist/`, instala `docker-ce-cli` + `git` + `curl` via apt (CLI docker para o socket; git/curl úteis para `run_terminal` no container). CMD: `darwin-web`. `.dockerignore`: `.git`, `.venv`, `web/node_modules`, `web/dist`, caches, `openspec/`, `tests/` (runtime não precisa; o repo completo entra via VOLUME, não via imagem).

### D2. `DARWIN_WEB_HOST` no `server.py`

`main()` passa a ler `DARWIN_WEB_HOST` (default `127.0.0.1` — comportamento atual inalterado); compose define `0.0.0.0` e o mapeamento de porta restringe a publicação ao loopback do host. Mudança mínima, coberta pelo cenário "Publicação local em container".

### D3. compose.yaml

```yaml
services:
  darwin-web:
    build: .
    ports: ["127.0.0.1:8000:8000"]
    env_file: .env
    environment:
      DARWIN_WEB_HOST: 0.0.0.0
      FILE_TOOLS_ROOT: /repo
      SANDBOX_WORKSPACE_ROOT: /data/workspaces
      TERMINAL_AUDIT_LOG: /data/terminal_audit.log
    volumes:
      - .:/repo
      - darwin-data:/data
      - //var/run/docker.sock:/var/run/docker.sock
    restart: unless-stopped
```

Volume `darwin-data` nomeado (workspaces + auditoria sobrevivem a restart/rebuild). Mount do repo **rw** em `/repo` (o copiloto trabalha no repo real — mesmo risco do CLI no host, com aprovação HITL). Socket `//var/run/docker.sock` é o caminho do Docker Desktop no Windows (VM Linux); em Linux/macOS o mesmo path sem o prefixo duplo funciona via compose normalization.

### D4. Root dentro do container (decisão consciente)

O app roda como root no container porque o socket docker (root:docker) exige-o na prática; boundary de segurança = o próprio container em máquina pessoal (mesma filosofia do host atual com aprovação HITL). `run_python` continua não-root DENTRO do container sandbox. Trade-off registrado; hardening (rootless, socket proxy) é mudança futura se um dia sair da máquina pessoal.

### D5. `run_terminal` no container = ambiente do container

Comandos executam dentro do container (repo em `/repo` rw; ferramentas: git/curl/python). Instalações "no sistema" (apt/pip globais) são efêmeras — persistem apenas em `/data` (futuro volume de skills quando existir). O MODIFIED em `terminal-host` formaliza. Alternativa rejeitada: terminal no host a partir do container (requer socket+privilégios — superfície enorme para ganho nenhum no MVP).

### D6. Porta e conflitos

Se a web do host (`agent.ps1 web`) e o container rodarem juntos, conflito na 8000 — documentar "um ou outro" (o compose pode mudar porta via `DARWIN_WEB_PORT` no `.env`… na prática a porta publicada é fixa no compose; mudar `ports` é edição trivial).

### D7. Modo container do sandbox (stdin + volume) — adicionado durante o apply

Bind mounts de caminhos do container da app NÃO resolvem para o daemon (d-out-d: `/tmp/...` e `/data/...` não existem no host/VM). Adaptação em `sandbox.py` ativada por env explícita `SANDBOX_DATA_VOLUME` (definida no compose; ausente = modo host, comportamento atual intacto):

- **código via stdin**: `docker run -i … python -I -` com o código em `communicate(input=…)` — sem mount `/code`, efêmero de verdade;
- **workspace de thread**: mount do volume nomeado (`-v <volume>:/data`, rw) + `--workdir /data/workspaces/<thread>` — app e sandbox veem os mesmos arquivos;
- **efêmero** (sem thread): sem mount, `--workdir /tmp` (tmpfs já montado; `/workspace` da imagem é read-only com `--read-only`).

Timeout com `docker kill`, auditoria, truncamento e flags de hardening: idênticos aos dois modos. O MODIFIED em `sandbox-execucao` cobre o mecanismo de entrega (mount `:ro` **ou** stream stdin).

## Risks / Trade-offs

- [Socket docker = controle do daemon pelo container] → intrínseco a d-out-d; máquina pessoal, app do usuário; documentado. Alternativa futura: socket proxy restritivo.
- [Repo montado rw: container pode alterar o repositório] → mesmo risco do CLI no host (aprovação HITL + git como rede de segurança); documentado.
- [Imagem ~400-500MB e build de alguns minutos] → aceito; stages separados mantêm rebuild de deps raro (lockfile).
- [`.env` com segredos entra no container via env_file] → mesmo segredo já vive no processo host; não vai para a imagem (só runtime).
- [Docker Desktop Windows: socket em VM Linux] → path `//var/run/docker.sock` funciona no Desktop; validar no e2e (task de integração).

## Migration Plan

1. Adicionar `Dockerfile`, `.dockerignore`, `compose.yaml` + `DARWIN_WEB_HOST` no `server.py` (default inalterado).
2. Validar: build, compose up, e2e dentro do container (sandbox via socket, terminal, persistência de workspace), suíte no host verde.
3. Rollback: parar o compose (`docker compose down`) — nada no host muda.

## Open Questions

- Nenhuma bloqueante. (Volume de skills e hardening de imagem são futuros naturais.)