# Proposal

## Why

A visão original é "executar um **subgrafo de acordo com uma tarefa**". Hoje isso só acontece por iniciativa do modelo: a tool `deep_research` existe no registro e o agente *poderia* chamá-la — mas o roteamento é implícito, não observável como decisão de grafo, e não há ponto de extensão para futuros subgrafos de domínio. Um nó `router` explícito (`START → router → {subgrafo | agente}`) materializa a visão: a tarefa decide o subgrafo, a decisão fica visível no grafo/trace, e novos subgrafos pluggam num registro sem tocar a lógica de roteamento. Modelo de roteamento confirmado com o usuário: **automático com fallback seguro**.

## What Changes

- **Nova capability `task-router`**:
  - Nó `router` no grafo principal classifica a última mensagem do usuário (chamada LLM leve, resposta de uma palavra) e roteia: tarefa de pesquisa clara → subgrafo de deep research; qualquer outra coisa, incerteza ou falha de classificação → agente ReAct normal (**fallback seguro**);
  - **Gate heurístico por keywords**: mensagens sem palavras-chave de pesquisa pulam a classificação (zero chamada extra em texto comum, trivial ou longo);
  - **Registro extensível de subgrafos**: o grafo expõe cada subgrafo registrado como nó roteável; hoje `deep_research`, amanhã novos domínios plugam sem alterar o router;
  - Subgrafo roteado responde o turno (resultado como mensagem do assistente; no deep research, relatório salvo no workspace da thread — mesma regra da tool);
  - **Decisão observável**: o evento `step` do nó router carrega a decisão (route), visível no trace/execução.
- **`agente-base` MODIFIED**: "Ciclo ReAct" passa a `START → router → …` (restante do ciclo preservado) + cenário de tarefa roteada.
- **Refatorações de apoio**: `research.py` ganha `run_research()`/`build_research_node()` (subgrafo + salvamento compartilhados entre tool e nó roteado); `AgentState` ganha canal `route` (opcional); `build_graph` ganha `router_model` (DI para testes).
- `deep_research` **permanece como tool** no registro (uso em laço pelo agente) — spec `deep-research` inalterada. Web (api/ui) inalterada: grafo e trace mostram o router automaticamente (o endpoint de grafo já reflete o grafo compilado; o campo extra no `step` é retrocompatível).

## Capabilities

### New Capabilities

- `task-router`: roteamento automático de tarefas para subgrafos registrados — classificação leve com gate heurístico, fallback seguro para o agente ReAct, registro extensível, subgrafo roteado como resposta do turno e decisão observável no stream/trace.

### Modified Capabilities

- `agente-base`: "Ciclo ReAct" MODIFIED — topologia `START → router → {agente | subgrafos registrados}` com fallback; cenários existentes preservados + cenário "Tarefa roteada para subgrafo".

## Impact

- **Código**: `src/darwin/router.py` (novo: `decide_route`, palavras-chave, gate, registro); `src/darwin/research.py` (`run_research` + `build_research_node` + extração do salvamento); `src/darwin/graph.py` (nó router, arestas condicionais, `router_model`); `src/darwin/state.py` (canal `route`); `src/darwin/server.py` (campo `route` no evento `step`).
- **Dependências**: nenhuma nova.
- **Custo/latência**: +1 chamada LLM pequena por mensagem não trivial (gate elimina em triviais); pesquisa roteada mantém o comportamento do subgrafo atual.
- **Testes**: novos em `test_router.py`/`test_graph.py`/`test_server.py`; suíte existente deve continuar verde (mensagens de teste não contêm keywords de pesquisa → gate roteia direto pro agente, sem chamada extra).
- **Fora de escopo**: outros subgrafos de domínio (registram-se no registro quando existirem), modo explícito/confirmação no UI (decisão do usuário: auto), router remoto/outro modelo (DI já preparada), métricas de acurácia do roteamento.