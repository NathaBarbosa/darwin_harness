# Proposal

## Why

Hoje a rota de orquestração multiagente só é considerada quando a mensagem contém palavras-chave de orquestração (`compare`, `em etapas`, `orquestre`…) e o classificador LLM devolve uma única palavra. Uma tarefa composta que claramente se beneficiaria de subtarefas especializadas — por exemplo, levantar preços atuais na web, calcular o custo total e comparar com dados do projeto — vai direto ao agente ReAct único se não usar essas palavras. Além disso, a classificação de uma palavra não avalia se a orquestração é **necessária** (ganho real sobre um agente único) nem **possível** (papéis e ferramentas somente leitura disponíveis, decomposição viável); tarefas que exigem terminal/escrita de arquivos com aprovação humana não podem rodar em workers paralelos e deveriam permanecer no agente ReAct.

## What Changes

- **Triagem semântica na entrada**: o `router` passa a decidir por uma triagem LLM estruturada (JSON com `route` + `reason`) entre `agent`, `deep_research` e `orchestrator` para qualquer mensagem de tarefa, sem depender de palavras-chave.
- **Critérios de necessidade e viabilidade**: `orchestrator` somente quando a tarefa se decompõe em ≥2 subtarefas úteis com papéis distintos (ou dependências/paralelismo) e pode ser executada com as ferramentas somente leitura dos papéis registrados; tarefas que precisam de terminal/escrita/edição → `agent` (HITL); pesquisa profunda com fontes → `deep_research`; dúvida ou tarefa simples → `agent`.
- **Atalho sem LLM somente para triviais**: mensagens vazias ou conversa trivial curta (saudações, agradecimentos, confirmações — ex.: "oi", "obrigado", "ok") vão direto ao `agent`; qualquer outra mensagem, mesmo curta e sem palavras-chave, passa pela triagem LLM.
- **Decisão explicada e retrocompatível**: o evento `step` do router (stream e trace) continua com `route` e ganha `reason` opcional (motivo curto truncado); fallback seguro para `agent` em qualquer falha, JSON inválido ou rota desconhecida.
- **Substituição do gate por palavras-chave**: remove o requisito de gate heurístico por palavras-chave e o classificador de uma palavra; `decide_route` permanece como wrapper fino sobre a triagem.
- Documentação (README: Router e Orquestração multiagente) e testes de router/grafo/servidor atualizados.

## Capabilities

### New Capabilities

(nenhuma)

### Modified Capabilities

- `task-router`: o roteamento passa a ser uma triagem semântica LLM com critérios de necessidade e viabilidade da orquestração, com atalho sem LLM somente para conversa trivial e motivo da decisão observável no stream/trace.

## Impact

- Código: `src/darwin/router.py` (triagem, parser e atalho trivial), `src/darwin/graph.py` (nó router grava rota e motivo), `src/darwin/state.py` (`route_reason` opcional), `src/darwin/server.py` (step do router com `reason`), `README.md`.
- Sem novas variáveis de ambiente ou dependências: a triagem usa o mesmo `router_model`/modelo classificador e o limite `ORCHESTRATOR_MAX_SUBTASKS`.
- Custo: uma chamada LLM curta por mensagem de tarefa (sem cap de tokens — o Qwen4 é raciocinante); mensagens triviais continuam sem custo.
- Compatibilidade: eventos SSE e trace existentes preservados (`reason` é campo opcional aditivo); subgrafos e registro extensível inalterados; fixtures de teste que compartilham o modelo do agente com o router precisarão injetar um modelo de router falso.
