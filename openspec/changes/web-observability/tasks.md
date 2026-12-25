# Tasks

## 1. Backend: grafo, captura e trace

- [x] 1.1 Adicionar `GET /api/graph` em `src/darwin/server.py`: serializa o grafo compilado (`graph.get_graph()`) para `{nodes: [{id, name}], edges: [{source, target, conditional}]}`; verificação: teste TestClient afirmando presença de nós `agent`/`tools`, arestas e marcação de condicional
- [x] 1.2 Migrar `_consume_stream` para `stream_mode=["messages", "updates"]` (D3): preservar `token`/`reasoning`; emitir `step` (start via primeiro chunk por nó em messages; complete via deltas em updates) e `tool` enriquecido (`input_preview`/`output_preview` truncados em 500 chars, casados por `tool_call_id`); toda captura em try/except (falha não derruba o stream); verificação: testes de servidor cobrindo ordem de `step`, `tool` com previews, e eventos `token`/`done` existentes intactos (suíte anterior verde)
- [x] 1.3 Adicionar `TraceStore` (deque por thread, `TRACE_MAX_STEPS=500`) alimentado na emissão dos eventos + `GET /api/threads/{id}/trace` com 404 para thread desconhecida; verificação: testes cobrindo trace após turno com tool (passos em ordem com previews), 404 e estouro do limite (deque)

## 2. Frontend: grafo SVG e timeline

- [x] 2.1 Criar `web/src/components/GraphView.tsx` (D1): fetch de `/api/graph` uma vez no mount do app; SVG próprio com layout BFS em camadas, nós rotulados, setas, condicionais tracejadas e destaque do nó ativo (prop `activeNode`); componentes HeroUI do painel via MCP `get_component_docs` (APIs exatas, não de memória); verificação: `npm run build` verde e componente renderiza estrutura do grafo real (smoke via servidor)
- [x] 2.2 Criar `web/src/components/TraceView.tsx` (D5) + abas no `App.tsx` (D6): timeline com badges por tipo, timestamps, previews expansíveis e estado "em andamento" para tool sem end; abas Conversa/Grafo/Execução com estado do chat preservado; wiring ao vivo (eventos `step`/`tool` → `activeNode`/`traceSteps`) e carregamento de `GET /trace` ao alternar thread; verificação: `npm run build` verde e fluxo completo validado no 3.1

## 3. Integração e docs

- [x] 3.1 Validação de integração: `uv run pytest -q` completo verde; subir `darwin-web` e e2e ao vivo com modelo real — `GET /api/graph` com a estrutura real; chat pedindo uma tool → SSE com `step`/`tool` (previews); `GET /api/threads/{id}/trace` listando os passos em ordem; README (seção Web: painéis Grafo/Execução + nota "observabilidade autônoma, LangSmith segue opcional"); verificação: comandos citados executam sem traceback e os passos aparecem no trace

## Workflow follow-up

- Archive após revisão (`web-api` +3 requisitos → 8; `web-ui` +3 → 7).
- Futuros candidatos: inspector de estado por superpasso (Studio-like), subgrafos aninhados no grafo, zoom/pan, trace persistente.