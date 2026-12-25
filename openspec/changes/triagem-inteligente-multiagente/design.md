# Design

## Context

Ver `proposal.md` — Why. Estado atual relevante:

- `src/darwin/router.py`: `decide_route(text, model)` usa gate por keywords (`RESEARCH_KEYWORDS`/`ORCHESTRATION_KEYWORDS`; sem keyword → `agent` sem LLM) e, com keyword, pede ao LLM uma única palavra (`research`/`orchestrate`/`chat`). Só duas rotas de subgrafo são registradas (`deep_research`, `orchestrator`).
- `src/darwin/graph.py`: `route_task` chama `decide_route`, valida a rota contra `SUBGRAPH_REGISTRY` (fallback `agent`) e grava `{"route": ...}` em `AgentState` (`state.py` só tem `messages` e `route`).
- `src/darwin/server.py`: `_consume_stream` lê `delta.get("route")` do update do router e o coloca no evento `step` (SSE + trace).
- `src/darwin/orchestrator.py`: `AGENT_SPECS` descreve os papéis e suas ferramentas (somente leitura; `MUTATING_TOOLS = {"run_terminal", "write_file", "edit_file"}`); `Settings.orchestrator_max_subtasks` (padrão 6) limita o plano.
- Lição do e2e do `task-router`: o Qwen4 é raciocinante; não impor teto baixo de `max_tokens` na classificação (o thinking consome o teto e a resposta vem vazia).

## Goals / Non-Goals

**Goals:**

- Decidir a rota por uma triagem LLM estruturada que avalie **necessidade** (ganho real de decompor/paralelizar em papéis distintos) e **viabilidade** (papéis/ferramentas somente leitura existentes; tarefas com mutação ficam no agente ReAct com HITL) para qualquer tarefa, sem depender de palavras-chave.
- Manter custo zero de LLM para conversa trivial curta (saudações, agradecimentos, confirmações) e mensagens vazias.
- Preservar fallback seguro (`agent`), o registro extensível de subgrafos e o contrato de eventos existente, adicionando o motivo da triagem (`reason`) de forma retrocompatível no stream/trace.

**Non-Goals:**

- Tool de delegação multiagente dentro do agente ReAct (decidida fora desta mudança).
- Alterar o subgrafo orquestrador (planner `planner → supervisor → worker → synthesize`, fallback `generalista`, eventos `subtask`) ou a UI web.
- Novas variáveis de ambiente/dependências.
- Garantia de acerto da triagem ou benchmark de custo/latência; ajuste fino de prompt fica para e2e manual.

## Decisions

### D1 — Triagem semântica como novo núcleo do router (substitui gate + classificador de uma palavra)

`src/darwin/router.py` ganha:

- `@dataclass(frozen=True) class RouteDecision: route: str; reason: str = ""`
- `triage_task(text, model=None, *, max_subtasks=6) -> RouteDecision` — fluxo:
  1. `stripped = (text or "").strip()`; vazio → `RouteDecision(AGENT_ROUTE)` sem LLM;
  2. conversa trivial (D2) → `RouteDecision(AGENT_ROUTE)` sem LLM;
  3. `model is None` → `RouteDecision(AGENT_ROUTE)`;
  4. `model.invoke([SystemMessage(content=build_triage_prompt(max_subtasks)), HumanMessage(content=stripped[:4000])])`;
  5. `parse_triage_response(_extract_text(response))` (D3).
- `decide_route(text, model=None) -> str` permanece como wrapper (`triage_task(...).route`) para compatibilidade de chamadas/testes.
- Somem `RESEARCH_KEYWORDS`, `ORCHESTRATION_KEYWORDS` e `_looks_routable` (e o prompt de uma palavra). O gate por keywords some porque é justamente o que impede tarefas compostas sem keywords de serem consideradas.

Alternativas: manter keywords como *uma* das entradas do prompt (não: ainda excluiria as sem keyword do LLM); usar apenas heurísticas de tamanho/complexidade (não: não distingue tarefa simples de composta).

### D2 — Atalho sem LLM apenas para conversa trivial curta

- `TRIVIAL_MAX_CHARS = 40` e conjunto normalizado `_TRIVIAL_MESSAGES` (pt/en): saudações (`oi`, `olá`, `ola`, `e ai`, `eai`, `bom dia`, `boa tarde`, `boa noite`, `tudo bem`, `tudo bom`, `td bem`), agradecimentos (`obrigado`, `obrigada`, `muito obrigado`, `muito obrigada`, `valeu`, `vlw`, `thanks`, `thank you`), confirmações (`ok`, `okay`, `blz`, `beleza`, `certo`, `entendi`, `combinado`, `sim`, `nao`, `não`, `hmm`, `hum`), mais variações com pontuação/emoji.
- Normalização: `strip().lower()`, colapsar espaços, remover pontuação/emoji das bordas; a comparação é **full match** contra o conjunto e só se aplica se `len(normalized) <= TRIVIAL_MAX_CHARS` (nunca substring).
- Qualquer mensagem fora disso — inclusive curta, como `"compare A e B"` — vai para a triagem LLM. Rótulos de motivo para o atalho: `""` (não há decisão LLM).

Alternativa: atalho por tamanho sozinho (não: "compare A e B" é curto e é exatamente o caso que queremos triar).

### D3 — Resposta estruturada com parser tolerante e fallback

- Prompt (`build_triage_prompt(max_subtasks)`): montado com o catálogo real de papéis (`AGENT_SPECS` de `orchestrator.py`: nome, descrição e ferramentas) e o limite `max_subtasks`; repetem-se os critérios de decisão (orquestração só com ≥2 subtarefas úteis, viável com ferramentas somente leitura, sem mutação; pesquisa profunda → `deep_research`; dúvida/simples → `agent`); exige **apenas** um objeto JSON `{"route": "agent"|"deep_research"|"orchestrator", "reason": "<frase curta no idioma da tarefa>"}`. Sem menção a `max_tokens` (ver Contexto).
- `parse_triage_response(text) -> RouteDecision` (`REASON_MAX_CHARS = 200`):
  1. extrai o primeiro objeto JSON (tolerante a cercas markdown e texto ao redor, mesma abordagem de `extract_plan_json`);
  2. normaliza `route`: canônicos `agent`, `deep_research`, `orchestrator`; sinônimos `chat`/`single`/`simples` → `agent`, `research`/`pesquisa` → `deep_research`, `orchestrate`/`orchestration`/`multiagent`/`multi_agent` → `orchestrator`; rota desconhecida → `agent`;
  3. `reason` = texto do campo, `strip`, truncado em `REASON_MAX_CHARS` (elipse `...`); ausente → `""`;
  4. sem JSON válido: fallback de veredito de uma palavra sobre o texto cru (contém `research` → `deep_research`; contém `orchestr`/`orquestr`/`multiag`/`multi-agent` → `orchestrator`; senão `agent`; `reason=""`) — mantém robustez e compatibilidade com respostas simples/fakes existentes.
- Decisão com JSON inválido, rota desconhecida, exceção do modelo ou `model is None` → `RouteDecision(AGENT_ROUTE, "")` (fallback seguro; nunca derruba o turno).

Alternativa: veredito de uma só palavra (não: não carrega motivo nem critérios explícitos para o trace/prompt evolutivo); JSON com múltiplos campos (não: mais superfície de parse, sem ganho para o escopo).

### D4 — Critérios de "necessário" e "possível" no prompt

O prompt de triagem instrui explicitamente:

- `orchestrator`: tarefa composta em ≥2 subtarefas úteis e distintas que se beneficiam de papéis diferentes do catálogo (ex.: pesquisador para web + analista para cálculo/sandbox/leitura de projeto), com paralelismo e/ou dependências; **apenas** se todas as ações necessárias couberem nas ferramentas somente leitura do catálogo (web, cálculo, sandbox Python, leitura de arquivos).
- `agent`: tarefa simples/de um domínio, conversa, ou **qualquer** tarefa que exija executar comandos de terminal ou escrever/editar arquivos (`run_terminal`, `write_file`, `edit_file` — ferramentas com aprovação humana indisponíveis nos workers) — mesmo que pareça composta; em dúvida ou sem ganho claro → `agent`.
- `deep_research`: pesquisa profunda/ampla na web que gera relatório com fontes (o fluxo de deep research existente já supre; não precisa de workers).

O catálogo vem de `AGENT_SPECS`/`MUTATING_TOOLS` (fonte única); mudanças de papéis refletem automaticamente no prompt. O planejador do orquestrador continua validando o plano e degradando para `generalista` quando a decomposição falha (comportamento existente, não alterado).

Alternativa: o router não olhar o catálogo e deixar a viabilidade só para o planner (não: rotearia para orquestração tarefas mutantes que iriam falhar ou degradar, gastando planner + síntese à toa).

### D5 — Integração no grafo e observabilidade do motivo

- `state.py`: `AgentState` ganha `route_reason: NotRequired[str]`.
- `graph.py` `route_task`: `decision = triage_task(text, classifier, max_subtasks=settings.orchestrator_max_subtasks)`; `route = decision.route`; se `route not in SUBGRAPH_REGISTRY` → `route = AGENT_ROUTE`; retorna `{"route": route, "route_reason": decision.reason}`.
- `server.py` `_consume_stream` (branch `updates`): além de `route`, se `delta.get("route_reason")` for `str` não vazia → `step_data["reason"] = ...`. O evento `step` do router no SSE e no trace passa a carregar `reason` opcional; `token`/`thinking`/`tool`/`subtask`/`done`/`error` ficam inalterados. Nenhuma mudança em UI é necessária (`TraceStep` já ignora campos extras).
- `GET /api/graph` inalterado (nó `router` + condicionais para `deep_research_run`, `orchestrator_run`, `agent`).

Alternativa: criar um evento novo `triage` (não: mais superfície de contrato/UI para um dado que cabe como campo opcional no `step` já existente do router).

### D6 — Configuração e compatibilidade

- Sem novas variáveis de ambiente: `triage_task` recebe `max_subtasks` do `Settings.orchestrator_max_subtasks` via `graph.py`; `router_model`/modelo classificador continua sendo o mesmo DI de `build_graph`.
- `decide_route` e as constantes de rota (`AGENT_ROUTE`, `RESEARCH_ROUTE`, `ORCHESTRATOR_ROUTE`) permanecem exportadas; só as constantes de keyword saem (uso interno/testes ajustados).
- Eventos SSE/trace: só acréscimo opcional de `reason`; formato dos demais campos preservado.

### D7 — Impacto nas fixtures de teste existentes

Com a triagem valendo para toda mensagem não trivial, testes que compartilham o modelo roteirizado do agente com o router (ex.: `_client` em `tests/test_server.py`, `_terminal_graph` e testes ReAct em `tests/test_graph.py`) passariam a consumir uma resposta do fake na triagem. Solução: injetar `router_model` falso que responda `agent` (ex.: `AIMessage(content='{"route":"agent","reason":"..."}')` ou `"chat"`) nessas fixtures/helpers; testes de rota específicos injetam o veredito desejado. O parser de fallback (D3) mantém válidos os fakes que respondem `"orchestrate"`/`"research"`.

## Risks / Trade-offs

- **Custo/latência** de uma chamada LLM curta por mensagem de tarefa → atalho sem LLM para conversa trivial; prompt enxuto pedindo JSON curto; sem teto de tokens no classificador (Qwen4); mensagens vazias/triviais continuam gratuitas.
- **Triagem errada** (mandar ao agente algo que renderia orquestração, ou orquestrar algo simples) → prompt explícito com "em dúvida → agent"; fallback seguro; a orquestração ainda responde via síntese; o usuário pode pedir o recorte desejado na mensagem. Ajuste de prompt é evolutivo (sem mudança de contrato).
- **Dependência do catálogo de papéis** → importar `AGENT_SPECS`/`MUTATING_TOOLS` de `orchestrator.py` (fonte única, sem ciclo: `orchestrator` não importa `router`).
- **Testes legados quebrariam** por consumir o modelo do router → D7 (fixtures com `router_model` fake); suíte completa deve ficar verde.
- **Parser heurístico** de JSON/fallback → validação estrita de rota + fallback `agent`; cenários de teste cobrindo cercas, prosa, sinônimos, lixo e exceção.
- **README/Orquestração desatualizados** → atualizar as seções Router e Orquestração multiagente na mesma mudança.

## Migration Plan

1. Reescrever `router.py` (D1–D4); manter `decide_route` como wrapper.
2. Integrar em `graph.py`/`state.py` (D5) e `server.py` (`reason` no `step`).
3. Ajustar fixtures/testes e adicionar cobertura de triagem/observabilidade; atualizar README.
4. Rollback: reverter o commit; sem migração de dados, env ou persistência.

## Open Questions

Nenhuma bloqueante. Ajuste fino de prompt/critérios e eventual tool de delegação no agente ReAct ficam para mudanças futuras.
