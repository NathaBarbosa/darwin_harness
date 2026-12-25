# Design

## Context

A `web-api` já faz streaming SSE (eventos `token`/`reasoning`/`tool`/`approval`/`done`/`error`) sobre `graph.stream(stream_mode="messages")` com ponte thread/queue (`src/darwin/server.py`), e a `web-ui` consome via `fetch`+ReadableStream (`web/src/`). O grafo ReAct é `agent ⇄ tools` com aresta condicional. Ver proposal.md (Why) e as specs delta. Decisões do usuário confirmadas: nós **custom em SVG** ("do zero", estilo Studio, sem mermaid) e **LangSmith permanece opcional** (intocado). Restrições: LangGraph 1.3 (API `get_graph()` e stream multi-modo disponíveis), sem novas dependências em Python ou npm, componentes HeroUI v3 via MCP na implementação.

## Goals / Non-Goals

**Goals:**
- Ver o grafo e a execução (tools com previews, nós ativos ao vivo) **sem LangSmith**, dentro da app.
- Traço por thread consultável após o turno (histórico), ao vivo durante.
- Retrocompatibilidade total: eventos SSE existentes mantidos; CLI e specs anteriores intactos.

**Non-Goals:**
- Inspector de estado por superpasso (snapshots navegáveis como no Studio) — futuro.
- Subgrafos aninhados no grafo (interna do `deep_research`) — futuro.
- Persistência de trace além do processo; zoom/pan no grafo; inspector por clique em nó.
- Qualquer mudança no LangSmith (segue opcional por env).

## Decisions

### D1. Grafo em SVG próprio (sem bibliotecas de grafo)

`GraphView.tsx` desenha o JSON de `/api/graph` em SVG puro: layout em **camadas por BFS** a partir de `__start__` (profundidade → eixo x; posição na camada → eixo y), nós como `<rect rx>` rotulados (`<text>`), arestas como paths com `<marker>` de seta; **condicionais tracejadas**; nó ativo com destaque (fill/stroke de acento). Container com `overflow-auto` e `viewBox` fixo por grafo (sem zoom/pan no MVP — documentado). Alternativas rejeitadas: mermaid.js (decisão do usuário: "nós do zero"; +dependência pesada; re-render para highlight é caro) e libs de grafo (dagre/cytoscape — peso e opacidade para grafos pequenos).

### D2. `GET /api/graph` a partir do grafo compilado

Serializa `graph.get_graph()` do MESMO grafo servido pelas threads: `nodes → [{id, name}]` (inclui `__start__`/`__end__`), `edges → [{source, target, conditional}]` (Edge do LangGraph expõe `conditional`). Endpoint app-level (não por thread) — o grafo é único. Nada de dados de runtime aqui (isso é dos eventos/trace).

### D3. Captura de execução: stream multi-modo + eventos estendidos

`_consume_stream` passa a `stream_mode=["messages", "updates"]` (itens vêm como `(mode, chunk)`):
- **messages** (inalterado): `token`/`reasoning` do nó `agent`; novo — primeiro chunk de cada nó emite `step {node, status:"start", ts}` (dedup por nó no turno).
- **updates** (novo): cada delta de superpasso emite `step {node, status:"complete", ts}`; `AIMessage.tool_calls` do delta do agente emitem `tool {status:"start", name, input_preview}` (args serializados, truncado); `ToolMessage` emitem `tool {status:"end", name, output_preview, ts}` (content truncado, casado por `tool_call_id`).
- Toda extração de metadados em `try/except` — falha de captura loga/ignora, **nunca derruba o stream** (spec).
- Eventos `approval`/`done`/`error` inalterados. CLI não usa este caminho (fica com single-mode).
- `input_preview`/`output_preview`: `str(...)` truncado em 500 chars (constante).

### D4. TraceStore em memória, acotado

`dict[thread_id → deque(maxlen=TRACE_MAX_STEPS=500)]` no app; alimentado no MESMO ponto da emissão SSE (cada `step`/`tool`/`approval` vira registro `{seq, ts, type, name, status?, input_preview?, output_preview?}`). `GET /api/threads/{id}/trace` → `{"steps": [...]}` em ordem; 404 para thread desconhecida (mesmo `_require_thread`). Estouro descarta o mais antigo (spec: log acotado). Sem persistência em disco (Non-Goals).

### D5. Timeline no front (`TraceView.tsx`)

Entradas ordenadas por `seq`/`ts` com **badge por tipo** (nó/tool/aprovação), horário, e previews **expansíveis** (componente de disclosure/accordion do HeroUI v3 — API exata via MCP `get_component_docs` na implementação; candidatos: `Accordion`/`Disclosure` + `Badge`/`Chip` + `ScrollShadow`). Vem de duas fontes fundidas: histórico (`GET /trace` ao abrir/alternar thread) + ao vivo (eventos do stream appended). Entradas de tool "start" sem "end" correspondente renderizam como "em andamento" (spinner).

### D6. Abas e estado compartilhado (`App.tsx`)

HeroUI `Tabs` (API via MCP): **Conversa** (painel de chat atual, estado preservado ao alternar — conteúdo montado e oculto por CSS se o Tabs desmontar, ou estado no App que já sobrevive), **Grafo** (`GraphView`), **Execução** (`TraceView`). Estado compartilhado no App: `activeNode` (do evento `step`) e `traceSteps` (histórico + live). `GraphView` e `TraceView` atualizam mesmo invisíveis (eventos chegam ao App de qualquer forma) — spec: "atualizados ao vivo mesmo com outro painel visível". `GET /api/graph` buscado uma vez no mount do app.

### D7. Sem novas dependências; skills futuras à parte

Nenhum pacote novo (SVG é DOM; HeroUI já instalado). O trace é **agnóstico a tools**: tudo que é chamada de tool vira entrada — quando o sistema de skills existir (mudança futura do usuário), invocações de skills aparecem no mesmo painel sem retrabalho (assunção registrada no proposal).

## Risks / Trade-offs

- [Formato dos deltas em `updates` mode pode variar entre versões do LangGraph] → parsing defensivo (`getattr`/try-except) + testes com grafo roteirizado; suíte existente de servidor protege os eventos antigos.
- [Layout BFS com ciclos (`agent ⇄ tools`)] → camadas por profundidade funcionam para o ReAct; arestas de volta renderizam normalmente (seta); grafos maiores no futuro podem precisar de mais camadas/zoom (documentado).
- [Highlight "start" via primeiro chunk pode atrasar/faltar em nós sem chunks de mensagem] → `updates` emite "complete" de qualquer forma; destaque segue a última informação recebida (degradação suave).
- [Trace consome memória] → deque acotada (500/thread) + threads efêmeras morrem com o processo.
- [Tabs desmontando painel do chat perderiam scroll/draft] → estado do chat vive no App (não no painel); verificação manual no e2e.

## Migration Plan

1. Backend (endpoints/eventos/trace) com testes — nada quebra: eventos antigos preservados.
2. Frontend (GraphView/TraceView/Tabs) — build verde.
3. Rollback: reverter o commit (aditivo; nenhuma spec antiga muda).

## Open Questions

- Nenhuma bloqueante. (Inspector de estado por superpasso e subgrafos aninhados são candidatos futuros naturais.)