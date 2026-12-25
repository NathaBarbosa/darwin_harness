# Tasks

## 1. Rota e configuração

- [x] 1.1 Adicionar `orchestrator_max_subtasks` (default 6), `orchestrator_max_parallel` (default 3) e `orchestrator_max_tool_calls` (default 6) em `Settings`/`get_settings` com defaults no dataclass e documentar `ORCHESTRATOR_*` no `.env.example`; verificar que os testes existentes que constroem `Settings` continuam passando (`uv run pytest -q tests/test_graph.py tests/test_router.py`)
- [x] 1.2 Implementar a terceira rota `orchestrator` em `src/darwin/router.py` (`ORCHESTRATOR_ROUTE`, keywords de orquestração, gate e classificação de uma palavra com parse defensivo) e atualizar a seção "Router" do `README.md`; verificar com testes novos/atualizados em `tests/test_router.py` cobrindo roteamento, gate com keywords de orquestração, fallback e formato do veredito (`uv run pytest -q tests/test_router.py`)

## 2. Núcleo do orquestrador

- [x] 2.1 Criar `src/darwin/orchestrator.py` com `AgentSpec`, `AGENT_SPECS` (`pesquisador`, `analista`, `generalista`) e resolução de ferramentas por allowlist; verificar com testes em `tests/test_orchestrator.py` que papéis resolvem apenas suas tools, que ferramentas fora da allowlist não são expostas e que nenhum spec inclui `run_terminal`/`write_file`/`edit_file` (`uv run pytest -q tests/test_orchestrator.py -k "registry or allowlist"`)
- [x] 2.2 Implementar o planejador (`PLANNER_PROMPT`, extração de JSON, `validate_plan`, fallback `generalista` com a tarefa original) com DI de modelo; verificar com testes para plano válido, papel desconhecido, id duplicado, dependência inexistente, ciclo, excesso de subtarefas e exceção do modelo (`uv run pytest -q tests/test_orchestrator.py -k plan`)
- [x] 2.3 Implementar o worker ReAct com orçamento de tool calls, recusa de ferramenta fora da allowlist como observação de erro, tratamento de exceção de ferramenta, falha isolada do worker (`status=error`) e resumo textual; verificar com testes de orçamento, ferramenta proibida, exceção e worker concluindo (`uv run pytest -q tests/test_orchestrator.py -k worker`)
- [x] 2.4 Implementar o subgrafo orquestrador (`planner → supervisor` com `Send` para workers prontos respeitando dependências e limite de paralelismo, `worker → supervisor`, `synthesize → END`) e a síntese com citações, seção "Limitações" e relatório determinístico em falha do sintetizador; verificar com testes de despacho (independentes, dependência, dependência com erro, limite de paralelismo), ordem em grafo integrado com modelos falsos, apenas a resposta final e fallback de síntese (`uv run pytest -q tests/test_orchestrator.py -k "dispatch or synthesis or graph or parallel or depend"`)
- [x] 2.5 Emitir eventos custom `type=subtask` (`planned`, `start`, `complete`, `error`, com id, papel, objetivo, dependências, status e preview truncado) pelo stream writer do subgrafo; verificar com teste que consome `stream_mode="custom"` e confere a sequência planejada/início/fim e o preview truncado (`uv run pytest -q tests/test_orchestrator.py -k events`)

## 3. Integração no grafo principal, SSE e trace

- [x] 3.1 Implementar `build_orchestrator_node` (executa o subgrafo em streaming, reemite eventos custom pelo `get_stream_writer()` do nó externo, converte o relatório ou falha em `AIMessage` amigável) e registrar `"orchestrator"` em `SUBGRAPH_REGISTRY`; verificar com testes em `tests/test_graph.py`/`tests/test_orchestrator.py`: rota orquestrada devolve o relatório como única mensagem do assistente, tarefa vazia não quebra, fluxo de eventos chega ao stream do grafo principal e `/api/graph` expõe `orchestrator_run`
- [x] 3.2 Estender `_consume_stream` em `src/darwin/server.py` para `stream_mode=["messages", "updates", "custom"]`, encaminhar chunks custom `type=subtask` como evento SSE `subtask` (sem a chave `type`) e registrá-los no trace como `type: "subtask"`; verificar em `tests/test_server.py` que eventos `subtask` chegam ao SSE, o trace os registra e `token`/`reasoning`/`tool`/`step`/`done`/`error` continuam no formato atual (ajustar fakes de grafo que enumeram modos de stream se necessário) (`uv run pytest -q tests/test_server.py`)
- [x] 3.3 Documentar no `README.md` a seção de orquestração (nova seção "Orquestração multiagente": rota, papéis, limites/`ORCHESTRATOR_*`, exemplo de tarefa composta, evento `subtask` e o que ficou fora de escopo) e conferir que comandos/envs citados batem com `src/darwin/config.py`/`.env.example`

## 4. Interface e verificação final

- [x] 4.1 Adicionar `subtask` à timeline ao vivo em `web/src/App.tsx` (tipo `LivePart` de subtarefa, handler do evento SSE com upsert por id, `SubtaskRow` com papel mono, dot de status e preview expansível) e os campos aditivos em `web/src/types.ts`; verificar com `npm run build` em `web/`
- [x] 4.2 Renderizar passos `subtask` no `web/src/components/TraceView.tsx` (tag no tom info, papel/id, status, objetivo e preview expansível) e mencionar subtarefas na seção "Web" do `README.md`; verificar com `npm run build` e `npm run lint` em `web/` (ambos sem erros)
- [x] 4.3 Verificação integrada: `uv run pytest -q` (todos os testes verdes, incluindo os novos de orquestração; skip de symlink do Windows aceito), `npm run build` + `npm run lint` em `web/`, e `uv run darwin --graph` mostrando `orchestrator_run` e a aresta condicional do router

## Workflow follow-up

- Arquivar a mudança `orquestrador-supervisor` somente após revisão/ok do usuário, sincronizando as specs `orquestracao` (nova), `task-router`, `web-api` e `web-ui`.
