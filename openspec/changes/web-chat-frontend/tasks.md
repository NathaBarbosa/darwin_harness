# Tasks

## 1. Fundação backend (FastAPI)

- [ ] 1.1 Adicionar `fastapi` + `uvicorn` às dependências (`pyproject.toml`) e criar `src/darwin/server.py` com `create_app(graph=None, settings=None)` (factory com DI: sem grafo injetado compila `build_graph()` real com InMemorySaver), registro de threads em memória (`POST /api/threads`, `GET /api/threads`), histórico (`GET /api/threads/{id}/messages` via `get_state`), CORS para `http://localhost:5173` e script `darwin-web = "darwin.server:main"` (uvicorn, 127.0.0.1, porta `DARWIN_WEB_PORT` ou 8000); verificação: testes com `TestClient` cobrindo criar/listar threads e histórico vazio, `uv run darwin-web --help` ou start rápido sem erro
- [ ] 1.2 Serving estático + orientação: montar `StaticFiles(web/dist, html=True)` em `/` quando o diretório existir; sem build, `GET /` devolve orientação de build (status/mensagem claros); `.gitignore` com `web/node_modules/` e `web/dist/`; alvos `web` no `agent.ps1` e `Makefile`; verificação: testes TestClient (raiz com e sem dist) e `Get-Content .gitignore` confirmando entradas

## 2. Chat SSE + aprovação

- [ ] 2.1 Implementar `POST /api/threads/{id}/messages` com `StreamingResponse` SSE (eventos `token`/`reasoning`/`tool`/`done`/`error`, contrato D2) usando ponte thread-pool + queue sobre `graph.stream(stream_mode="messages")` com filtro de nó `agent` e exceções → `error`; verificação: testes com grafo roteirizado (tokens em ordem, reasoning separado, done final, falha do modelo → error sem traceback)
- [ ] 2.2 Implementar aprovação: detecção de `state.interrupts` no fim do turno → evento `approval` com payload; `POST /api/threads/{id}/approval {approved}` retoma com `Command(resume=...)` reusando a máquina SSE; sem interrupt pendente → 409; verificação: testes TestClient cobrindo terminal_approval (aprovar executa/recusar devolve ao modelo), file_approval com preview, 409 sem pendência e retomada que emite tokens até done

## 3. Scaffold do frontend (web/)

- [ ] 3.1 Criar `web/` com Vite + React 19 + TS (`npm create vite@latest`), instalar Tailwind v4 (`@tailwindcss/vite`) e HeroUI v3 conforme quick-start do MCP (`npm i @heroui/styles @heroui/react`; CSS com `@import "tailwindcss";` + `@import "@heroui/styles";` na ordem; sem Provider), smoke test com `<Button>` renderizado e proxy Vite `/api` → `http://127.0.0.1:8000`; verificação: `npm run build` em `web/` conclui sem erro e `web/dist/index.html` é servido pelo FastAPI (1.2)

## 4. UI do chat

- [ ] 4.1 Implementar o hook `useChatStream` (fetch + ReadableStream parseando eventos SSE, reducer de turno: tokens/reasoning/tools/approval/done/error) e a visão de chat com HeroUI (`ScrollShadow` mensagens, `Card`/`Surface` bolhas, `Typography`, `TextArea`+`Button` compositor, `Spinner` de carregamento; reasoning colapsável em estilo distinto; indicador de tool ativa) — props exatas dos componentes via MCP `get_component_docs` na implementação; verificação: `npm run build` verde e teste manual documentado (enviar mensagem → tokens aparecem progressivamente → done fecha o turno)

## 5. Aprovação, threads e erros na UI

- [ ] 5.1 Implementar modal de aprovação (HeroUI `Modal` + `ButtonGroup`): payload terminal (comando) e arquivo (operação/caminho/preview), decisão → `POST /approval` e stream retomado na mesma visão; navegação de threads (criar/alternar, histórico via GET, thread ativa indicada, verificação de interrupt pendente ao carregar); estados de erro (`Alert`/`Toast`) para `error` e falhas de rede com reenvio; verificação: `npm run build` verde e teste manual documentado (aprovar/recusar terminal e arquivo; trocar de thread; servidor parado → erro visível)

## 6. Integração e docs

- [ ] 6.1 Validação de integração: `uv run pytest -q` verde (suíte completa + novos testes); `web` buildado servido pelo `darwin-web`; e2e via API com servidor real: `curl -N` no chat (eventos SSE), thread criada, aprovação de terminal decidida via API; suíte pytest final verde; verificação: comandos citados executam sem traceback e eventos `done`/`approval` aparecem no curl
- [ ] 6.2 README: seção "Web" (subir `darwin-web`, dev com Vite + proxy, build, endpoints e eventos SSE, limites: local/sem auth/threads efêmeras) e árvore de estrutura com `server.py`/`web/`; alvos `web` documentados; verificação: comandos documentados executam como escrito

## Workflow follow-up

- Archive da mudança `web-chat-frontend` após revisão (novas capabilities `web-api` e `web-ui`; nenhuma spec existente muda).
- Mudanças futuras candidatas: checkpointer persistente, progresso do deep_research no stream, visualização de grafo na UI, auth para exposição além de localhost.