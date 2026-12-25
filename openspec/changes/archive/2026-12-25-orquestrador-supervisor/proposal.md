# Proposal

## Why

Hoje o Darwin é um copiloto ReAct com **um** subgrafo roteado (`deep_research`) e um único agente generalista: não existe decomposição de tarefas, especialização de agentes nem execução paralela. Para o objetivo do projeto — ser um **orquestrador de tarefas com múltiplos agentes** — falta o núcleo de orquestração; sem ele, tarefas compostas (ex.: "pesquise X, calcule Y e compare com os arquivos do projeto") caem todas no mesmo agente genérico, de forma sequencial e sem síntese estruturada.

## What Changes

- **Nova rota `orchestrator`** no router (terceira rota, além de `deep_research` e `agent`), com gate por palavras-chave de orquestração e classificação LLM de uma palavra; fallback seguro continua em `agent`.
- **Subgrafo orquestrador** registrado em `SUBGRAPH_REGISTRY`: `planner` (LLM decompõe a tarefa em subtarefas com papel, objetivo e dependências) → `supervisor` (despacha subtarefas prontas em paralelo via `Send`, respeitando dependências e um limite de paralelismo) → `worker` (agente especializado com prompt e allowlist de tools do papel) → `synthesizer` (compõe a resposta final citando as subtarefas e registrando limitações/falhas).
- **Registro de agentes especializados (AgentSpec)**: `pesquisador` (web somente leitura), `analista` (cálculo, sandbox Python e leitura de arquivos) e `generalista` (todas as tools somente leitura, usado no fallback de planejamento). Papéis mutantes (`run_terminal`, `write_file`, `edit_file`) ficam **fora** do escopo desta mudança: nenhum worker paralelo pode pausar em aprovação.
- **Orçamentos e resiliência**: limite de subtarefas, limite de paralelismo e limite de tool calls por worker (configuráveis por ambiente); falha de planejamento degrada para uma única subtarefa `generalista`; falha de um worker vira resultado de erro daquela subtarefa, sem derrubar o turno.
- **Observabilidade ao vivo**: novo evento SSE `subtask` (planejada/start/complete/error, com papel, objetivo, dependências e preview do resultado) emitido em streaming pelo orquestrador, registrado no trace da thread (`type: "subtask"`).
- **UI**: a timeline e o painel de execução exibem as subtarefas ao vivo (linha por subtarefa com papel, status e preview colapsável), no mesmo layout do harness.
- Backend existente, contrato SSE atual (eventos e formatos preservados) e ferramentas permanecem intactos; a rota de pesquisa (`deep_research`) e a tool `deep_research` não mudam.

## Capabilities

### New Capabilities
- `orquestracao`: registro de agentes especializados com allowlist de tools e planejamento/despacho paralelo de subtarefas com dependências, orçamentos, fallback, síntese final e eventos de progresso.

### Modified Capabilities
- `task-router`: terceira rota `orchestrator` no roteamento automático (classificação + gate de palavras-chave de orquestração), preservando as rotas de pesquisa/agente e o fallback seguro.
- `web-api`: contrato SSE ganha o evento `subtask` (sem alterar os existentes) e o trace registra passos de subtarefa.
- `web-ui`: timeline de conversa e painel de execução passam a renderizar as subtarefas ao vivo e no histórico do trace.

## Impact

- Novo: `src/darwin/orchestrator.py`; novos testes `tests/test_orchestrator.py` (e extensões em `test_router.py`, `test_server.py`, `test_graph.py`).
- Alterados: `src/darwin/graph.py` (registro do subgrafo), `src/darwin/router.py` (terceira rota), `src/darwin/config.py` (envs `ORCHESTRATOR_*`), `src/darwin/server.py` (stream custom → evento `subtask`, trace), `src/darwin/state.py` (se necessário, estado do turno).
- Frontend: `web/src/types.ts`, `web/src/App.tsx` (parts de subtarefa), `web/src/components/TraceView.tsx`.
- Docs: `README.md` (seção de orquestração) e `.env.example`.
- Fora de escopo: ferramentas mutantes/aprovação HITL dentro de workers paralelos, checkpointer durável, UI dedicada de planejamento (grafo de subtarefas), novos papéis de agente e persistência do dossiê em arquivo.
