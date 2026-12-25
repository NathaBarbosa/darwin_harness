# Proposal

## Why

Hoje, para ver o que o agente está fazendo (grafo, chamadas de tool, estado) é preciso o LangSmith — ou o Studio, que também depende dele. O usuário quer **independência**: observabilidade autônoma dentro do próprio Darwin, com visualização do grafo **como no Studio** (nós desenhados do zero, highlight da execução) e trace das chamadas de tool, usando componentes HeroUI v3 (via MCP como fonte da verdade). Decisões confirmadas: (1) nós **custom em SVG**, sem mermaid/bibliotecas de grafo; (2) LangSmith **continua opcional** por env, intocado — a app passa a ser autossuficiente.

## What Changes

- **`web-api` (3 requisitos novos)**:
  - `GET /api/graph` — estrutura do grafo compilado em JSON (nós com id/nome; arestas com origem/destino/flag condicional; inclui `__start__`/`__end__`), servida do mesmo grafo do CLI.
  - Eventos de execução no stream SSE — além dos existentes (`token`/`reasoning`/`tool`/`approval`/`done`/`error`, **inalterados**): eventos `step` (transições de nó com timestamp) e `tool` enriquecidos (previews de entrada/saída + timestamp). Captura via stream multi-modo (`messages` + `updates`) no servidor; CLI não muda.
  - `GET /api/threads/{id}/trace` — trace da thread (passos em ordem: tipo, nome, previews, timestamp), registrado em memória com limite acotado por thread; 404 para thread desconhecida (consistente com o histórico).
- **`web-ui` (3 requisitos novos)**:
  - **Painel Grafo**: SVG próprio — nós rotulados, arestas com setas (condicionais tracejadas), **nó ativo destacado ao vivo** a partir dos eventos `step`; layout em camadas (BFS a partir de `__start__`) calculado no front.
  - **Painel Execução**: linha do tempo de passos (nó/tool/aprovação) com timestamp e previews expansíveis, ao vivo durante o turno + carregada do trace ao alternar de thread.
  - **Navegação entre painéis** (abas HeroUI): Chat/Grafo/Execução na mesma visão, estado do chat preservado, grafo/trace atualizando ao vivo mesmo com outro painel visível.
- **Assunção registrada**: "skills" ainda não existem no Darwin — o trace trata **toda chamada de tool de forma uniforme**; quando o sistema de skills for implementado (mudança futura do usuário), as invocações aparecem no mesmo painel sem retrabalho.
- **Fora de escopo**: inspector completo de estado por superpasso (snapshot navegável como no Studio), subgrafos aninhados no grafo (ex.: interna do `deep_research`), persistência de trace além do processo, remoção do LangSmith.

## Capabilities

### New Capabilities

- Nenhuma.

### Modified Capabilities

- `web-api`: adiciona "Estrutura do grafo do agente", "Eventos de execução no stream" e "Trace de execução por thread" (delta ADDED; requisitos existentes inalterados — eventos atuais mantidos por retrocompatibilidade).
- `web-ui`: adiciona "Visualização do grafo do agente", "Painel de execução (trace)" e "Navegação entre painéis" (delta ADDED).

## Impact

- **Backend**: `src/darwin/server.py` (endpoint do grafo, captura multi-modo, TraceStore, endpoint de trace). `graph.py`/CLI **intactos**.
- **Frontend**: `web/src/` — novo `GraphView.tsx` (SVG + layout), `TraceView.tsx` (timeline), abas em `App.tsx`, parser SSE já existente reaproveitado (novos eventos).
- **Dependências**: nenhuma nova (nem Python nem npm — SVG é DOM puro; componentes HeroUI já presentes; APIs exatas dos componentes via MCP na implementação).
- **LangSmith**: intocado (opcional por env); observabilidade da app não depende mais dele.
- **Testes**: novos testes de servidor (grafo JSON, eventos step/tool, trace endpoint); suíte existente deve continuar verde (eventos atuais preservados).