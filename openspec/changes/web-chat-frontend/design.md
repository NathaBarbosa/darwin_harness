# Design

## Context

O Darwin é um grafo ReAct in-process (`build_graph()` em `src/darwin/graph.py`) com 12 tools, aprovação HITL via `interrupt` já funcionando no CLI (`run_turn` com `Command(resume=...)`) e tracing LangSmith. Ver proposal.md (Why) e as specs delta `web-api`/`web-ui`. Restrições: Python 3.13, LangGraph 1.3, sem auth (uso local), Node v26/npm disponíveis para o frontend; HeroUI v3 exige React 19+ e Tailwind v4 (confirmado via MCP `@heroui/react-mcp`).

## Goals / Non-Goals

**Goals:**
- API FastAPI que conversa com o mesmo grafo do CLI (threads, SSE, aprovação).
- UI HeroUI com chat em streaming + modal de aprovação + threads.
- Build estático servido pelo próprio FastAPI (um processo para tudo).

**Non-Goals:**
- Auth/multi-user/exposição remota; persistência de threads além do processo (checkpointer persistente é mudança futura); visualização de grafo (mudança futura); streaming de progresso interno do `deep_research` (eventos `tool` dão sinalização mínima); mobile-first/responsive avançado.

## Decisions

### D1. Backend: `src/darwin/server.py` + factory com DI

`create_app(graph=None, settings=None)` — sem argumentos, compila `build_graph()` real (InMemorySaver); testes injetam grafo com modelo roteirizado. Deps Python: `fastapi` + `uvicorn` (SSE artesanal com `StreamingResponse(media_type="text/event-stream")` — **sem** `sse-starlette`). Script `darwin-web = "darwin.server:main"` (uvicorn, host `127.0.0.1`, porta `DARWIN_WEB_PORT` ou 8000). Alternativa rejeitada: falar com o servidor do `langgraph dev`/Studio em vez de API própria — o usuário pediu FastAPI explicitamente, e a API própria controla o formato dos eventos de aprovação/preview.

### D2. Contrato SSE + ponte thread-pool

Eventos (uma linha JSON por evento): `token {text}`, `reasoning {text}`, `tool {status: start|end, name}`, `approval {payload do interrupt}`, `done {text}`, `error {message}`. A ponte: `graph.stream(stream_mode="messages")` é síncrono — consumido em `anyio.to_thread`/`run_in_threadpool` escrevendo numa `queue.Queue`; o gerador assíncrono do `StreamingResponse` drena a queue. Filtro `langgraph_node == "agent"` para tokens/reasoning (mesma semântica do CLI); nós `tools` geram eventos `tool` (start ao receber `tool_calls`, end por `ToolMessage`). `reasoning_content` vira evento `reasoning` (separado do texto). Exceções viram `error` + encerramento limpo (spec: falha do modelo não derruba o stream).

### D3. Aprovação: evento + endpoint de retomada

Fim do stream sem `done` → `state.interrupts` pendente → evento `approval` com o payload (`terminal_approval`: comando; `file_approval`: operação/caminho/preview) e encerramento do stream. `POST /api/threads/{id}/approval {approved}` → valida interrupt pendente (senão **409**) → retoma `graph.stream(Command(resume=approved), config, "messages")` com a mesma máquina de eventos SSE (reuso do gerador da D2). Sem interrupt id no MVP: há um único interrupt pendente por thread (limitação documentada; id fica para endurecimento futuro).

### D4. Threads: registro em memória + histórico do checkpointer

Registro `{thread_id: created_at}` no app (criação via `POST /api/threads`, uuid4); histórico via `graph.get_state(config).values["messages"]` (extração de texto reusa padrão do CLI). Threads morrem com o processo (InMemorySaver) — documentado na spec como efêmeras. Sem paginação de histórico no MVP.

### D5. Frontend: `web/` — Vite + React 19 + TS + Tailwind v4 + HeroUI v3

Setup exato do quick-start do MCP (fonte da verdade): `npm create vite@latest web -- --template react-ts`; confirmar React 19+; Tailwind v4 (plugin `@tailwindcss/vite`); `npm i @heroui/styles @heroui/react`; CSS de entrada: `@import "tailwindcss";` **seguido de** `@import "@heroui/styles";` (ordem importa); **sem Provider** (v3). Dev: proxy Vite `/api` → `http://127.0.0.1:8000`. Build: `npm run build` → `web/dist`; FastAPI monta `StaticFiles(directory=web/dist, html=True)` em `/` quando existir (senão, resposta de orientação). `.gitignore`: `web/node_modules/`, `web/dist/`.

### D6. Componentes HeroUI (lista oficial v3 via MCP)

Chat: `ScrollShadow` (área de mensagens), `Card`/`Surface` (bolhas), `Typography` (texto/preview), `TextArea` + `Button` (compositor), `Spinner`/`Skeleton` (carregando), `Badge` (estado da thread/ocupada). Aprovação: `Modal` (comando/preview + `ButtonGroup` aprovar/recusar). Erros: `Alert`/`Toast`. Threads: `ListBox` ou `Tabs`/`Toolbar` na barra lateral. **As APIs exatas (props/compound pattern v3) serão buscadas via MCP `get_component_docs` na implementação** — não confiar em memória (regra do próprio MCP).

### D7. Cliente SSE: fetch + ReadableStream

`EventSource` é GET-only e não cabe no POST de chat — o cliente parseia o stream com `fetch` + `TextDecoder` sobre `response.body` (split por linhas, JSON por evento), montando o estado do turno (tokens concatenados, reasoning colapsável, tools ativas, approval → modal, done/error → fim). Um hook `useChatStream` centraliza parser + reducer; refresh durante turno perde o stream vivo (histórico é recarregado via GET — limitação aceita e documentada).

### D8. Single-user local

Bind `127.0.0.1` (constante + env de porta), sem auth; CORS: origem do Vite dev (`http://localhost:5173`) liberada para `/api` (produção é same-origin via StaticFiles). Documentar no README que exposição remota exige auth/reverse-proxy (fora do escopo).

## Risks / Trade-offs

- [Turno longo (deep_research) segura o worker num thread-pool] → MVP single-user local; uvicorn com 1 worker é suficiente; parallelismo fica para mudança futura.
- [Refresh perde o stream ao vivo] → histórico recarregado via GET; turno interrompido fica pausado no interrupt (retomável pela UI ao recarregar — a UI checa interrupts pendentes ao carregar a thread).
- [HeroUI v3 é novo (Tailwind v4, React Aria, compound pattern)] → MCP é a fonte da verdade durante a implementação; setup validado por smoke test do `<Button>` (passo do próprio quick-start).
- [Corrida de aprovação (dois cliques/abas)] → 409 quando não há interrupt pendente; segundo clique falha visível.
- [Ponte sync→async (queue) vaza task se o cliente desconectar] → gerador SSE com `finally` drenando/cancelando a thread de consumo; desconexão encerra o turno de forma controlada.
- [InMemorySaver: restart apaga threads] → documentado na spec (efêmeras); checkpointer persistente é mudança futura óbvia.

## Migration Plan

1. Backend: deps + `server.py` + script + launchers (testável com TestClient antes do frontend existir).
2. Frontend: scaffold + build → FastAPI passa a servir `/`.
3. Rollback: remover script `darwin-web` e deps Python; `web/` é isolado (não afeta CLI/núcleo).

## Open Questions

- Nenhuma bloqueante. (Persistência de threads e progresso do deep_research no stream são candidatos naturais a mudanças futuras.)