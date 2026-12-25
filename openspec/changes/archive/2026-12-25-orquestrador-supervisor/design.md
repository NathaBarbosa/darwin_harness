# Design

## Context

Ver `proposal.md` (Why) e `specs/` (requisitos). O ponto de partida é o grafo principal em `src/darwin/graph.py` (`START → router → agent ↔ tools` ou `deep_research_run → END`), o registro `SUBGRAPH_REGISTRY`, o roteador em `src/darwin/router.py` (gate por keyword + classificação LLM de uma palavra) e o streaming SSE em `src/darwin/server.py` (`stream_mode=["messages", "updates"]`, eventos `step`/`tool` derivados de updates). O orquestrador precisa de fan-out dinâmico, estado próprio isolado da conversa e eventos de progresso que cheguem ao stream durante a execução — não só ao final do nó.

## Goals / Non-Goals

**Goals:**

- Subgrafo orquestrador isolado e testável, plugado no `SUBGRAPH_REGISTRY` como qualquer outro subgrafo roteado.
- Fan-out paralelo real com dependências, limite de paralelismo, orçamento por worker e falhas isoladas.
- Allowlist de ferramentas por papel, sem expor ferramentas mutantes que pausam em aprovação.
- Eventos `subtask` ao vivo via stream custom do LangGraph, repassados pelo SSE e gravados no trace, sem alterar eventos existentes.
- UI mínima: linhas de subtarefa na timeline e entradas no painel de execução, usando os tokens do tema atual.

**Non-Goals:**

- Ferramentas mutantes (`run_terminal`, `write_file`, `edit_file`) em workers paralelos e retomada de múltiplos interrupts (fica para uma capacidade futura de "executor serial").
- Checkpointer durável, retomada de orquestração após restart, cancelamento manual de workers.
- Persistência do dossiê/plano em arquivo no workspace, UI dedicada de grafo de subtarefas e streaming token a token dos workers (o texto final chega no `done`).

## Decisions

### D1 — Terceira rota no router

`router.py` ganha `ORCHESTRATOR_ROUTE = "orchestrator"` e `ORCHESTRATION_KEYWORDS` (ex.: `orquestr`, `multiagente`, `multi-agente`, `múltiplos agentes`, `em etapas`, `divida`, `decomponha`, `workflow`, `fluxo de trabalho`, `compare`, `pesquise e`, `investigue e`). O gate passa a ser "tem keyword de pesquisa **ou** de orquestração?"; sem nenhuma → `agent` sem LLM (preserva custo zero). Com keyword → classificação LLM de uma palavra, agora com três desfechos (`research`, `orchestrate`, `chat`), parse defensivo: contém `research` → `deep_research`; contém `orchestr`/`orquestr` → `orchestrator`; qualquer outra coisa → `agent`. A ordem de teste do veredito evita que uma resposta composta caia na rota errada; palavras ambíguas continuam decididas pelo LLM.

Alternativa considerada: fazer o agente chamar uma tool `orchestrate` (como `deep_research`). Descartada porque o objetivo é roteamento automático e a rota fica observável no `step` do router; a tool pode ser adicionada depois, sem conflito.

### D2 — Registro de agentes e allowlist

`orchestrator.py` define:

- `AgentSpec` (frozen dataclass): `name`, `description`, `system_prompt`, `tool_names: tuple[str, ...]`.
- `AGENT_SPECS`: `pesquisador` (`web_search`, `web_fetch`), `analista` (`calculator`, `run_python`, `read_file`, `list_dir`, `find_files`, `grep_files`), `generalista` (união das tools somente leitura dos dois).
- `MUTATING_TOOLS = {"run_terminal", "write_file", "edit_file"}` — teste garante que nenhum spec referencia esses nomes; workers resolvem ferramentas exclusivamente pelo nome a partir de `darwin.tools.TOOLS` filtrado pela allowlist do papel. O plano nunca fornece nomes de ferramenta (só o papel), então o LLM não consegue escalar privilégio.

Novos papéis = nova entrada em `AGENT_SPECS` + prompt; `generalista` é o fallback de planejamento.

### D3 — Planejamento validado com fallback

`Task` = `task`, `subtasks`, `results` (reducer de merge por id), `report`. `Subtask` = `id`, `role`, `objective`, `depends_on`. `WorkerResult` = `status` (`complete`/`error`), `summary`, `error`.

O nó `planner` chama o modelo com `PLANNER_PROMPT` (pede JSON estrito, até `orchestrator_max_subtasks` subtarefas, papéis permitidos listados com descrição, dependências só por id, sem ciclos) e faz parse defensivo (extrai do primeiro `{` ao último `}`; tolera cerca de código). `validate_plan` rejeita: JSON inválido, lista vazia/acima do limite, id fora de `^[a-z0-9][a-z0-9_-]{0,15}$` ou duplicado, papel fora de `AGENT_SPECS`, objetivo vazio, dependência inexistente/auto ou ciclo (DFS). Qualquer falha → fallback `[Subtask(id="t1", role="generalista", objective=task)]` (limitando o objetivo a `OBJECTIVE_MAX_CHARS = 2000`). Depois de validado ou fallback, o planner emite `subtask`/`planned` para cada subtarefa (via stream writer, ver D7) e retorna `{"subtasks": [...]}`.

### D4 — Supervisor com `Send`, dependências e limite de paralelismo

Topologia do subgrafo orquestrador:

```
START → planner → supervisor ─┬─(Send p/ cada pronta, até max_parallel)─→ worker ─┐
                               │                                                   │
                               └────────────────→ synthesizer → END ←─── supervisor ┘
```

- `supervisor` é nó de passagem (retorna `{}`); a aresta condicional `dispatch(state)` decide:
  - todas as subtarefas presentes em `results` → `"synthesize"`;
  - `pending = subtasks sem resultado`; `ready = pendentes cujas dependências já estão em results` (dependência com erro conta como terminal e o erro entra no contexto do dependente, conforme spec);
  - `ready` vazio com pendências (só possível em deadlock teórico após plano válido) → `"synthesize"` (pendências viram limitações);
  - senão devolve `[Send("worker", {"task", "subtask", "deps": {...}}), ...]` para `ready[:orchestrator_max_parallel]`.
- `worker` retorna `{"results": {subtask_id: WorkerResult}}` com reducer de merge; a aresta `worker → supervisor` faz o fan-in: o LangGraph só executa o supervisor depois que todas as branches do superstep terminam, e a próxima rodada despacha o restante das prontas ou parte para a síntese.
- Rodadas limitadas por `len(subtasks)`; `recursion_limit` do subgrafo é calculado como `4 * max_subtasks + 8`.

Alternativa considerada: fan-out único de todas as prontas com fan-in direto em `synthesizer`. Não cobre dependências em múltiplos níveis sem recompilar/condicionais extras; o par supervisor/worker em laço é o padrão map-reduce do LangGraph e é facilmente testável.

### D5 — Worker ReAct limitado e isolado

Cada execução de `worker` roda um laço síncrono dentro do nó (não é um subgrafo separado — mais simples de testar e de orçar):

1. Lê `subtask` e `deps` do payload do `Send`; obtém `AgentSpec` do papel; monta `SystemMessage` (prompt do papel + instruções de resumo factual com fontes/números, no idioma da tarefa) e `HumanMessage` com a tarefa, o objetivo, as dependências (resumos/erros truncados) e o orçamento.
2. `messages = [...]`; `tool_map = {name: tool}` da allowlist; `model_with_tools = model.bind_tools(tools)`.
3. Até `orchestrator_max_tool_calls` chamadas de ferramenta: invoca o modelo; se não há `tool_calls`, para; para cada chamada, se o nome não está em `tool_map` → `ToolMessage` de erro ("ferramenta não permitida neste papel"); senão executa `tool.invoke(args)`, captura exceção da ferramenta como `ToolMessage` de erro (o modelo decide o que fazer) e incrementa o contador. Chamadas que excedem o orçamento recebem `ToolMessage` de orçamento esgotado e não executam.
4. Se o laço terminou com `tool_calls` pendentes (orçamento esgotado), faz uma última invocação sem tools pedindo o resumo do que já foi coletado. Se a resposta final falhar, o worker captura tudo em `try/except` e retorna `WorkerResult(status="error", summary="", error=...)`; nunca propaga exceção para o grafo.
5. `summary` é truncado em `WORKER_RESULT_MAX_CHARS = 8000`. Emissão de eventos: `start` ao iniciar, `complete`/`error` ao final, com preview truncado em `EVENT_PREVIEW_CHARS = 500`.

Ferramentas continuam sendo as funções reais do registro (nenhuma cópia); `model` é injetável para testes.

### D6 — Síntese com fallback determinístico

`synthesize` monta o bloco de resultados na ordem do plano (`[id] papel — objetivo — status — resumo/erro`) e chama o modelo com `SYNTHESIZER_PROMPT` (Markdown, idioma da tarefa, citar `[id]`, seção "Limitações" para erros/pendências, não inventar). Exceção na chamada → relatório determinístico: título "## Resultado da orquestração", uma seção por subtarefa com status e resumo/erro, e "## Limitações" listando falhas/pendências. O nó retorna `{"report": texto}` (truncado em `MAX_REPORT_CHARS = 20000`? não: relatório final é a resposta; apenas o resumo dos workers é limitado).

### D7 — Integração no grafo principal e forwarding de eventos

`build_orchestrator_graph(model=..., settings=..., planner_model=None, worker_model=None, synthesizer_model=None)` compila o subgrafo (com DI de modelos; `planner_model`/`worker_model`/`synthesizer_model` default para `model`). Nós usam `get_stream_writer()` para emitir eventos com `"type": "subtask"` e campos `id, role, objective, depends_on, status, preview`.

`build_orchestrator_node(settings=None, model=None)` é a fábrica registrada em `SUBGRAPH_REGISTRY["orchestrator"]` (mesma assinatura de `build_research_node`). O nó externo:

1. extrai a última mensagem human (tarefa) — vazia → `AIMessage` de erro amigável;
2. executa `subgraph.stream(initial_state, config={"recursion_limit": ...}, stream_mode=["custom", "updates"])` dentro de `try/except`; captura `writer = get_stream_writer()` **antes** e, para cada chunk `("custom", evento)`, chama `writer(evento)`, que reemite o evento no stream do grafo principal; para chunks `("updates", delta)`, guarda o `report` do delta de `synthesize`;
3. devolve `{"messages": [AIMessage(content=report)]}` (ou mensagem de erro amigável se o subgrafo falhar sem relatório). Só essa `AIMessage` entra no estado da conversa; o estado interno do orquestrador não vaza.

Alternativa considerada: inserir o subgrafo compilado diretamente como nó do grafo principal (`add_node("orchestrator_run", compiled)`). Funcionaria para execução, mas o forwarding de eventos custom e o `recursion_limit` próprio ficariam menos explícitos e o nó apareceria com nome interno no `/api/graph`; o wrapper com `stream_mode=["custom", "updates"]` mantém o contrato atual dos nós de `SUBGRAPH_REGISTRY` e permite converter qualquer pane em `AIMessage` amigável.

Settings ganham `orchestrator_max_subtasks` (`ORCHESTRATOR_MAX_SUBTASKS`, default 6), `orchestrator_max_parallel` (`ORCHESTRATOR_MAX_PARALLEL`, default 3) e `orchestrator_max_tool_calls` (`ORCHESTRATOR_MAX_TOOL_CALLS`, default 6), com defaults no dataclass para não quebrar os construtores de `Settings` nos testes existentes; uso sempre com `max(1, valor)`.

### D8 — SSE, trace e UI

- `_consume_stream` passa a usar `stream_mode=["messages", "updates", "custom"]`. Para `mode == "custom"`: se o chunk é dict com `type == "subtask"`, remove a chave `type` e enfileira `("subtask", payload)`; outros custom events são ignorados. Eventos existentes (`token`, `reasoning`, `tool`, `step`, `approval`, `done`, `error`) não mudam de formato; `token` continua restrito ao nó `agent`.
- `_record` do trace inclui `"subtask"` no conjunto de eventos registrados → passos com `type: "subtask"` e os demais campos (`id`, `role`, `objective`, `depends_on`, `status`, `preview`), com `seq`/`ts` do `TraceStore`.
- `web/src/types.ts`: `TraceStep` ganha `id?`, `role?`, `objective?`, `depends_on?`, `preview?` (campos aditivos). `App.tsx`: `LivePart` ganha `{kind: "subtask", id, role, objective, dependsOn, status, preview}`; o handler do evento `subtask` faz upsert por `id` (primeiro `planned` cria a linha na ordem do plano; `start`/`complete`/`error` atualizam a mesma linha) e acrescenta ao `traceSteps` (para o painel de execução ao vivo). `done` limpa as parts como hoje.
- Componente `SubtaskRow` segue o visual do `ToolRow`: chevron + dot de status (planejada = dot vazio/neutro; `start` = acento pulsando; `complete` = success; `error` = danger) + papel em mono (`pesquisador`/`analista`/`generalista`) + id mono faint + objetivo truncado; expansão mostra preview em `bg-deep` mono. `TraceView` ganha um caso `step.type === "subtask"` com tag no tom `info` do tema (bg `#021945` / texto `#7698fd`), papel/id, status, objetivo e preview via `Accordion`.

### D9 — Configuração e documentação

`.env.example` e `README.md`: novas envs, rota `orchestrator`, papéis, limites, exemplo de tarefa composta e menção ao evento `subtask` na UI/SSE. Nenhuma migração de dados; threads em memória e contratos antigos preservados.

## Risks / Trade-offs

- **[Latência/custo do planejamento]** Toda rota de orquestração faz 1 chamada de planejamento + N workers + 1 síntese; o gate por keyword limita o acionamento. Mitigação: prompts enxutos, limite de subtarefas/paralelismo/tool calls por env e fallback de uma subtarefa.
- **[Parse do plano em modelo raciocinante]** O Qwen4 pode devolver texto ao redor do JSON (já houve problema de `max_tokens` no task-router). Mitigação: extração do primeiro `{` ao último `}`, validação estrita e fallback `generalista`; sem cap baixo de tokens na chamada do planner.
- **[Concorrência e modelos de teste]** Workers paralelos compartilham o modelo e o registro de tools; modelos scriptados por sequência podem intercalar respostas. Mitigação: testes usam modelo falso roteirizado por conteúdo/papel e/ou `worker_model` injetado; lógica de prontidão/validação fica em funções puras testáveis isoladamente.
- **[Eventos perdidos ou fora de ordem]** O stream custom do subgrafo é reemitido pelo nó externo enquanto itera `subgraph.stream`; `planned` é emitido antes de qualquer `Send`; `start`/`complete` saem do worker que executa. Mitigação: teste de integração do subgrafo com `stream_mode="custom"` verificando a sequência; o trace registra tudo com `seq`.
- **[Interrupts em fan-out]** Não ocorrem nesta mudança porque nenhum spec de worker inclui tools mutantes; um teste garante que `MUTATING_TOOLS` está fora de todos os `AGENT_SPECS` e que a rota orquestrada não emite `approval`. Adicionar executor mutante exigirá desenho específico de HITL serial.
- **[Síntese inventando fatos]** Prompt restringe aos resumos; workers são instruídos a não inventar; fallback determinístico cobre falha do sintetizador.

## Migration Plan

Mudança puramente aditiva: nenhum dado ou endpoint é removido; o roteador passa a reconhecer a terceira rota e o stream ganha um evento novo (clientes antigos o ignoram). Rollout = deploy normal; rollback = reverter o commit (a rota `orchestrator` deixa de ser registrada e o evento deixa de ser emitido). Sem migração de estado.

## Open Questions

Nenhuma bloqueante. Itens deliberadamente adiados (não alteram specs nem o plano de tarefas): executor serial com aprovação para tools mutantes, persistência de dossiê/checkpointer durável e streaming token a token dos workers.
