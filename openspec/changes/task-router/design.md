# Design

## Context

O grafo atual (`src/darwin/graph.py`) é `START → agent ⇄ tools → END` com `AgentState` (messages). O `deep_research` é o primeiro subgrafo (tool-invokes-graph em `research.py`, com `run_research` a ser extraído). Ver proposal.md (Why) e deltas. Decisão do usuário: roteamento **automático com fallback seguro**. Restrições: LangGraph 1.3, mesmo `ChatNVIDIA`/Qwen 4, sem novas dependências, testes existentes com modelos roteirizados devem continuar verdes.

## Goals / Non-Goals

**Goals:**
- Router explícito no grafo (`START → router → {subgrafo | agent}`), decisão observável.
- Registro extensível de subgrafos (deep research hoje; domínios futuros plugam sem tocar o router).
- Fallback seguro em qualquer falha/incerteza; custo extra zero em mensagens triviais.

**Non-Goals:**
- Outros subgrafos de domínio (existem quando o usuário trouxer).
- Modo explícito/confirmação no UI (decisão do usuário: auto).
- Router com modelo dedicado/remoto (a DI `router_model` já permite).
- Métricas/acurácia de roteamento; re-treinamento de keywords.

## Decisions

### D1. Topologia e canal `route`

`build_graph` passa a: `START → router`; aresta condicional do router lê `state["route"]` e roteia para o nó do subgrafo registrado (hoje `deep_research_run`) ou `agent`. `AgentState` ganha `route: NotRequired[str]` (canal simples, sem reducer — o router escreve, a aresta lê). Nó roteado de deep research → `END` (resultado como resposta do turno). O `agent ⇄ tools` permanece idêntico.

### D2. Classificação em duas camadas (gate por keyword + LLM leve)

`router.py::decide_route(text, model)`:
1. **Gate**: sem keywords de pesquisa (`RESEARCH_KEYWORDS` pt/en: "pesquis", "investig", "deep research", "relatório", "fontes", "research", "report", "a fundo", "em profundidade"…) → `"agent"` **sem chamar o modelo** — zero custo em qualquer mensagem que não sinalize pesquisa (trivial ou longa; evita calls inúteis e protege modelos roteirizados de testes); com keyword → classificação;
2. **LLM**: mesma instância `ChatNVIDIA`, prompt de uma linha ("Classifique: 'research' se a mensagem pede pesquisa profunda com fontes; 'chat' caso contrário. Responda uma palavra."); parse defensivo: saída contém "research" → `"deep_research"`, senão `"agent"`; **sem cap de `max_tokens`** — descoberto no e2e real: o Qwen4 é raciocinante e o teto baixo (16) é consumido pelo thinking, devolvendo conteúdo vazio (o fallback seguro mascarava o erro roteando tudo pro agent); o prompt de uma palavra já basta;
3. **Fallback**: qualquer exceção/parse estranho → `"agent"`.
`build_graph(..., router_model=None)` — sem ele, o modelo principal; testes injetam `router_model` (classificação) e `research_model` (subgrafo roteado) dedicados, para nenhum roteiro consumir a resposta errada.

### D3. Registro de subgrafos

`SUBGRAPH_REGISTRY: dict[str, Callable[..., node_fn]]` — hoje `{"deep_research": build_research_node(...)}`. `build_graph` adiciona um nó por entrada do registro e a aresta condicional do router só conhece nomes registrados (desconhecido → `agent`). Adicionar subgrafo futuro = entrada no registro + builder; router/decisão não mudam. O nome da rota devolvido pela classificação mapeia 1:1 para chaves do registro.

### D4. Nó de research roteado (`research.py`)

`run_research(task, settings, model=None) -> dict` — extração do núcleo atual da tool (invocar subgrafo com `recursion_limit=2*budget+6`, devolver `{report, web_ok}`); a **tool** mantém apresentação/truncamento/salvamento e passa a usar `run_research`; `build_research_node(settings, model=None)` devolve um nó do grafo pai que: extrai a tarefa (última mensagem human), chama `run_research`, salva o relatório no workspace da thread (lógica de salvamento extraída da tool para `save_report(...)` reutilizável) e devolve `{"messages": [AIMessage(content=report)]}` — **texto completo** (mensagem do assistente ≠ resultado de tool; truncamento de tool não se aplica; contexto de turnos futuros aceita o custo, registrado em Riscos). Falha (web_ok=0/sem report) → mensagem de falha amigável como resposta (nunca exceção). Sem interrupts dentro (spec `deep-research` garante).

### D5. Observabilidade da decisão

O nó router não emite mensagens; sua conclusão chega via `updates` no server, que já emite `step`. Extensão retrocompatível: quando o delta do updates contiver `route`, o evento `step` ganha `{"node": "router", "status": "complete", "route": "…"}`. `GET /api/graph` já reflete a nova topologia automaticamente (router + `deep_research_run` + condicionais). Web-api/web-ui: **sem mudança de spec** (campo opcional em evento existente). Trace registra o step com a decisão (payload do registro do server inclui o campo extraído).

### D6. Compatibilidade com testes existentes

Mensagens dos testes atuais não contêm keywords de pesquisa ("Quanto e 17 * 23?", "liste", "anote", "oi", "use run_python/run_terminal…") → gate roteia direto para `agent` **sem chamada de classificação** → respostas roteirizadas não são consumidas pelo router → suíte existente verde sem alteração. Testes novos usam `router_model` dedicado com respostas roteirizadas próprias ("research"/"chat"/boom).

## Risks / Trade-offs

- [Falso positivo de roteamento (tarefa comum vira research de minutos)] → classificação conservadora ("research" só para pedido explícito de pesquisa aprofundada); gate por keyword; fallback em qualquer dúvida; custo do engano limitado a um turno.
- [+1 chamada LLM por mensagem não trivial] → gate elimina triviais; chamada mínima (16 tokens); modelo mesmo do agente (sem infra extra).
- [Relatório completo no histórico infla contexto de turnos seguintes] → aceito no MVP (relatórios típicos ~2-6KB); futuro: resumir ao gravar no histórico.
- [Dualidade tool `deep_research` × nó roteado] → ambos usam `run_research` (fonte única); tool segue existindo para uso em laço (spec `deep-research` inalterada).
- [`route` como canal de estado visível ao modelo] → canal fora das `messages`; system prompt não o menciona; bind_tools não expõe.

## Migration Plan

1. `router.py` + refactor `research.py` (`run_research`/`save_report`/`build_research_node`) + wiring no `graph.py`/`state.py` + campo no server.
2. Sem passos operacionais; defaults inalterados.
3. Rollback: reverter o commit (grafo volta a `START → agent`).

## Open Questions

- Nenhuma bloqueante. (Palavras-chave ideais e limiar do gate serão calibrados no e2e; ajuste fino é mudança futura.)