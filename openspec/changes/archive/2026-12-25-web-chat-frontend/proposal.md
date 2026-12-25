# Proposal

## Why

O Darwin hoje só é usado pelo CLI/Studio. A visão é um copiloto pessoal que **fornece informações** — e isso pede uma interface web própria: chat com streaming, aprovação HITL visível (terminal e escrita de arquivos) e navegação por conversas, fora do Studio. FastAPI é a ponte escolhida entre o agente Python (LangGraph) e um frontend HTML/React com **HeroUI v3** (MCP `@heroui/react-mcp` já configurado em `opencode.json` como fonte da verdade dos componentes).

## What Changes

- **Nova capability `web-api`**: servidor FastAPI (`src/darwin/server.py`) que expõe o agente via HTTP — criação/listagem/histórico de threads, chat com **streaming SSE** (tokens, reasoning, atividade de tools, done, error), **aprovação HITL** (evento `approval` no stream + endpoint de retomada `Command(resume=...)`) e serving do frontend buildado. Uso local single-user, bind em 127.0.0.1, sem auth.
- **Nova capability `web-ui`**: frontend React 19 + TypeScript + Vite + Tailwind CSS v4 + **HeroUI v3** em `web/` — chat com renderização em streaming, modal de aprovação (comando/arquivo + preview), gestão de threads (nova/alternar/histórico) e estados de erro visíveis.
- **Novas dependências Python**: `fastapi` + `uvicorn` (SSE artesanal com `StreamingResponse` — sem `sse-starlette`); novo script `darwin-web`.
- **Toolchain Node isolada em `web/`** (Vite/React/TS/Tailwind/HeroUI): `node_modules` e `dist` no `.gitignore`; o Python continua sem dependência do Node (o build gera estáticos servidos pelo FastAPI).
- **Launchers**: alvos `web` (servidor) em `agent.ps1`/`Makefile`; README com seção "Web".
- Nenhuma mudança no núcleo do agente: `build_graph()` é reaproveitado in-process; CLI permanece como está.

## Capabilities

### New Capabilities

- `web-api`: contrato HTTP do Darwin — threads (criar/listar/histórico), chat com SSE (eventos `token`/`reasoning`/`tool`/`approval`/`done`/`error`), retomada de aprovação (terminal e arquivos), serving do frontend estático e limites de uso local (127.0.0.1, sem auth).
- `web-ui`: interface de chat com HeroUI v3 — mensagens com streaming ao vivo, modal de aprovação com preview, navegação por threads e estados de erro; consome a `web-api` via fetch/SSE.

### Modified Capabilities

- Nenhuma. O ciclo ReAct, tools e CLI existentes não mudam (a web é uma superfície adicional sobre o mesmo grafo).

## Impact

- **Código**: novo `src/darwin/server.py`; novo diretório `web/` (scaffold Vite + React + TS + Tailwind v4 + HeroUI); `src/darwin/cli.py`/grafos **intactos**.
- **Dependências**: Python `fastapi`, `uvicorn` (runtime); Node em `web/` apenas (dev/build).
- **Configuração**: `DARWIN_WEB_PORT` (opcional, padrão 8000); bind fixo 127.0.0.1 no MVP; CORS liberado para a origem do Vite dev.
- **Infra/repo**: `.gitignore` (web/node_modules, web/dist), `pyproject.toml` (deps + script `darwin-web`), `agent.ps1`/`Makefile` (alvo `web`), README.
- **Limites assumidos**: threads são efêmeras (InMemorySaver morre com o servidor); single-user local sem auth; visualização de grafo fica para mudança futura; refresh durante um turno perde o stream ao vivo (o histórico é recarregado via API).