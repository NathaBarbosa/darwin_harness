# Tasks

## 1. Fundação: router e research reutilizável

- [x] 1.1 Criar `src/darwin/router.py` com `decide_route(text, model) -> str`: `RESEARCH_KEYWORDS` (pt/en), gate por keyword (sem keyword → `"agent"` sem chamar o modelo; mensagem vazia → `"agent"`), classificação LLM de uma palavra quando há keyword (prompt mínimo, **sem cap de `max_tokens`** — Qwen4 raciocina e um teto baixo devolve vazio, descoberto no e2e), parse defensivo (`"research"` → `"deep_research"`, senão `"agent"`) e fallback seguro em qualquer exceção; verificação: testes unitários com modelo roteirizado cobrindo gate sem chamada de LLM (modelo com resposta impossível nunca é consumido — trivial E longa sem keyword), classify→research, classify→chat e exceção→agent
- [x] 1.2 Refatorar `src/darwin/research.py`: extrair `run_research(task, settings, model=None) -> {report, web_ok}` (núcleo da tool) e `save_report(settings, report, task) -> Path | None` (salvamento no workspace da thread); a tool passa a usar ambos sem mudança de comportamento; adicionar `build_research_node(settings=None, model=None)` — nó do grafo pai que extrai a tarefa da última mensagem human, chama `run_research`, salva o relatório e devolve `{"messages": [AIMessage(report)]}` (falha → mensagem amigável, nunca exceção); verificação: testes existentes de research verdes + teste do nó (histórico recebe relatório; arquivo no workspace; task vazia/falha → mensagem)

## 2. Wiring do grafo

- [x] 2.1 `src/darwin/state.py`: `AgentState` ganha `route: NotRequired[str]`; `src/darwin/graph.py`: `build_graph(..., router_model=None, research_model=None)`, nó `router` (usa `decide_route` com `router_model or model`), `SUBGRAPH_REGISTRY = {"deep_research": build_research_node}` com nó por entrada registrada (`f"{name}_run"`), arestas `START → router` + condicional (nome registrado → nó; `agent`/desconhecido → `agent`) e `*_run → END`; verificação: testes de grafo com `router_model`/`research_model` roteirizados (caminho research executa subgrafo e responde o turno; caminho chat segue `agent ⇄ tools`; rota desconhecida → agent) e **suíte existente verde sem alterações** (gate por keyword protege as mensagens de teste)

## 3. Observabilidade da decisão

- [x] 3.1 `src/darwin/server.py`: no `updates` do stream, incluir `route` do delta no evento `step` quando presente (`{"node": "router", "status": "complete", "route": …}`) e registrar no trace; verificação: teste de servidor com grafo roteirizado passando por mensagem com keyword (router decide) afirmando o campo `route` no `step` e no `GET /trace`

## 4. Integração e docs

- [x] 4.1 Validação ao vivo: `uv run pytest -q` completo verde; subir a web e e2e real — (a) `GET /api/graph` mostra `router` + `deep_research_run` + condicionais; (b) chat simples ("oi") não emite chamada de classificação e responde normal; (c) "pesquise a fundo sobre LangGraph e traga fontes" roteia para o subgrafo, relatório no histórico + arquivo no workspace da thread; (d) trace mostra o `step` do router com a decisão; verificação: comandos citados executam sem traceback
- [x] 4.2 README: seção "## Router" (topologia `START → router → {subgrafo | agent}`, gate/keywords, fallback seguro, registro extensível, decisão no trace) + árvore com `router.py`; verificação: seção reflete o comportamento validado em 4.1

## Workflow follow-up

- Archive após revisão (capability nova `task-router` com 5 requisitos; MODIFIED "Ciclo ReAct" em `agente-base`).
- Futuros candidatos: subgrafos de domínio no registro (trazidos pelo usuário), calibração de keywords/limiar, resumo de relatório no histórico.