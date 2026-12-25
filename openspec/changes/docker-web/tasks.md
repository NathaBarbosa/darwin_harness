# Tasks

## 1. Imagem e compose

- [x] 1.1 Adicionar `DARWIN_WEB_HOST` em `src/darwin/server.py` (default `127.0.0.1`, comportamento atual inalterado) e criar `Dockerfile` multi-stage (node builda `web/dist`; runtime `python:3.13-slim` + uv + `uv sync --frozen --no-dev` + docker-ce-cli/git/curl + COPY src e dist + CMD darwin-web) e `.dockerignore`; verificação: `docker build -t darwin-web:test .` conclui e `docker run` com `-e DARWIN_WEB_HOST=0.0.0.0 -p 127.0.0.1:8001:8000` responde `GET /api/graph` em 8001
- [x] 1.2 Criar `compose.yaml` conforme D3 (publicação `127.0.0.1:8000`, `env_file: .env`, `DARWIN_WEB_HOST=0.0.0.0`, `FILE_TOOLS_ROOT=/repo`, `SANDBOX_WORKSPACE_ROOT=/data/workspaces`, `TERMINAL_AUDIT_LOG=/data/terminal_audit.log`, `SANDBOX_DATA_VOLUME=darwin-data`, volumes repo/data/docker.sock, `restart: unless-stopped`); verificação: `docker compose up -d --build` sobe e `curl http://127.0.0.1:8000/api/graph` responde 200 com `GET /` servindo a UI
- [x] 1.3 Implementar o modo container do sandbox em `src/darwin/sandbox.py` (D7): env `SANDBOX_DATA_VOLUME` ativa o modo — código via stdin (`python -I -`), workspace da thread via `-v <volume>:/data` + `--workdir /data/workspaces/<thread>`, efêmero sem mount (`--workdir /tmp`); modo host inalterado; verificação: novos testes unitários (forma do comando em modo container: stdin, volume, workdir; efêmero sem `-v`) e suíte completa verde

## 2. Validação dentro do container

- [x] 2.1 E2E ao vivo com a app em container (script httpx ou curl): (a) `run_python` sandbox via socket → `[sandbox: ok]`; (b) `run_terminal` aprovado → saída reflete ambiente do container (ex.: `pwd` dentro de `/repo` ou caminho do container); (c) persistência: gravar arquivo no workspace da thread → `docker compose restart` → reler o arquivo; (d) auditoria de terminal escrita em `/data`; verificação: todos os checks passam; `docker compose down` ao final

## 3. Não-regressão e docs

- [x] 3.1 Não-regressão no host: `uv run pytest -q` completo verde (inclui teste do bind default — se aplicável) e `uv run darwin --graph` sem erro; verificação: ambos os comandos passam
- [x] 3.2 README: seção "## Docker" (build/compose up, volumes e o que persiste, limites documentados: root no container, socket docker, conflito de porta com a web do host, `run_terminal` no ambiente do container, CLI no host inalterado); verificação: comandos documentados executam como escrito

## Workflow follow-up

- Archive após revisão (nova capability `docker-deployment` com 5 requisitos; MODIFIEDs em `terminal-host` e `web-api`).
- Futuros candidatos: volume de skills persistente, socket proxy restritivo, imagem rootless.