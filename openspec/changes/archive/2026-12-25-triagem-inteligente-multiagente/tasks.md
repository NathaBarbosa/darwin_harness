# Tasks

## 1. Triagem semântica no router

- [x] 1.1 Reescrever `src/darwin/router.py`: `RouteDecision`, `triage_task(text, model=None, *, max_subtasks=6)` com atalho sem LLM apenas para vazio e conversa trivial curta (full match normalizado, limite de 40 chars), `build_triage_prompt(max_subtasks)` usando `AGENT_SPECS`/`MUTATING_TOOLS` de `orchestrator.py` com critérios de necessidade e viabilidade (mutação → `agent`, pesquisa profunda → `deep_research`, dúvida/simples → `agent`), `parse_triage_response` tolerante (JSON com cercas/prosa, sinônimos, rota desconhecida → `agent`, `reason` truncado em 200 chars, fallback por veredito de uma palavra, exceção → `agent`), `decide_route` como wrapper sobre `triage_task`. Verificar que `RESEARCH_KEYWORDS`/`ORCHESTRATION_KEYWORDS`/gate foram removidos e que os imports não formam ciclo (`orchestrator` não importa `router`).
- [x] 1.2 Atualizar `tests/test_router.py` para a triagem: cobrir atalho trivial/vazio sem chamada LLM (incluindo `"oi"`, `"bom dia!"`, `"obrigado"`, `"ok"`, `""`, `"   "`), mensagem curta/longa sem keyword passando pela triagem (`model.calls == 1`), JSON com cercas/prosa, sinônimos de rota, rota desconhecida, JSON inválido, resposta de uma palavra, truncamento de `reason`, `max_subtasks` no prompt e no catálogo de papéis, `model is None` e exceção do modelo → `agent`; remover os testes do gate por keywords. Verificar com `uv run pytest tests/test_router.py -q`.

## 2. Integração no grafo, estado, stream e documentação

- [x] 2.1 Adicionar `route_reason: NotRequired[str]` em `src/darwin/state.py` e atualizar `route_task` em `src/darwin/graph.py` para chamar `triage_task(text, classifier, max_subtasks=settings.orchestrator_max_subtasks)` gravando `{"route": ..., "route_reason": decision.reason}` (rota fora de `SUBGRAPH_REGISTRY` → `agent` via fallback). Atualizar/injetar `router_model` falso respondendo `agent` nas fixtures que compartilham o modelo do agente (`_client` em `tests/test_server.py`, `_settings`/testes ReAct em `tests/test_graph.py`) conforme design D7. Verificar com `uv run pytest tests/test_graph.py tests/test_server.py -q`.
- [x] 2.2 Em `src/darwin/server.py` (`_consume_stream`, branch `updates`), incluir `reason` no `step` do router quando `route_reason` estiver presente e for string não vazia, preservando o formato dos demais eventos SSE/trace. Adicionar testes em `tests/test_server.py` para o `step` do router com `reason` no stream SSE e no trace (e sem `reason` quando ausente), incluindo roteamento por triagem para `orchestrator`. Verificar com `uv run pytest tests/test_server.py -q`.
- [x] 2.3 Atualizar `README.md`: estrutura/testes (`router.py` sem gate, `test_router.py`), nó `router` no fluxo, seção **Router** (triagem semântica, critérios de necessidade/viabilidade, atalho trivial, motivo observável, fallback seguro) e seção **Orquestração multiagente** (roteamento decidido por triagem LLM, não mais por keywords). Verificar que as menções a gate/palavras-chave de orquestração foram corrigidas.

## 3. Verificação de integração

- [x] 3.1 Rodar `uv run pytest -q` (suíte completa verde, sem testes ignorados além do baseline) e validar a mudança com `npx -y @fission-ai/openspec@latest validate triagem-inteligente-multiagente` (sem erros; apenas warnings cosméticos >500 chars já conhecidos). Verificar também `uv run darwin --graph` (exit 0, `router` com arestas para `deep_research_run`, `orchestrator_run` e `agent`).

## Workflow follow-up

- Arquivar a mudança após implementação e verificação (`openspec archive`), sincronizando os deltas de `task-router` com a spec principal.
