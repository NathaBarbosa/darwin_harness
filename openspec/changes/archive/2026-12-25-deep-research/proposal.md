# Proposal

## Why

O Darwin já sabe pesquisar (`web_search`), ler páginas (`web_fetch`), executar Python isolado e operar o terminal com aprovação — mas responde em um único ciclo ReAct: uma pergunta, poucas ferramentas, resposta imediata. A visão é um copiloto pessoal que **fornece informação com profundidade**: pesquisas que planejam, iteram sobre múltiplas fontes e entregam um relatório com citações. Este é o primeiro subgrafo de tarefa da arquitetura (o passo anterior a um router por tarefa).

## What Changes

- **Nova capability `deep-research`**: tool `deep_research(task)` que invoca um **subgrafo iterativo** de pesquisa (pesquisar → ler → avaliar → sintetizar) e devolve um **relatório Markdown com fontes numeradas**.
- **Subgrafo agêntico com orçamento**: nó `researcher` (LLM com `web_search`/`web_fetch` vinculadas) em loop com nó de coleta/observações até o orçamento `RESEARCH_MAX_TOOL_CALLS` (padrão 12 chamadas de ferramentas) ou até o modelo parar de pedir ferramentas; em seguida, nó `synthesizer` produz o relatório. Orçamento esgotado ⇒ sintetiza com o coletado (nunca erro).
- **Isolamento**: o subgrafo só tem as tools de web (sem `run_terminal`/`run_python` — a pesquisa **nunca pausa para aprovação**); o estado interno (achados, mensagens) não vaza para a conversa do pai, que vê apenas o relatório final.
- **Persistência do relatório**: com `thread_id` no contexto, o relatório completo é gravado em arquivo `.md` no workspace da thread (`SANDBOX_WORKSPACE_ROOT/<thread_id>`); inline, o resultado é truncado em 20.000 caracteres com aviso.
- **Resiliência**: falhas web (CAPTCHA do DuckDuckGo já observado ao vivo, timeouts, HTTP) não derrubam o grafo — o subgrafo sintetiza com o coletado e registra limitações.
- **Refatoração de apoio**: extração dos helpers de workspace (sanitização + resolução por thread) de `sandbox.py` para módulo compartilhado `workspaces.py`, sem mudança de comportamento (testes existentes devem continuar passando).
- **Defaults adotados** (fechados no explore, registrados aqui): gatilho é o modelo decidir via descrição da tool (sem parâmetro de "profundidade" por ora); orçamento padrão 12 chamadas; relatório inline truncado + arquivo completo no workspace.

## Capabilities

### New Capabilities

- `deep-research`: subgrafo de pesquisa profunda exposto como tool — loop iterativo com orçamento, relatório Markdown com fontes numeradas, persistência no workspace da thread, isolamento do subgrafo e resiliência a falhas web.

### Modified Capabilities

- Nenhuma. O ciclo ReAct de `agente-base` já comporta qualquer tool do registro `TOOLS` (a pesquisa não interrompe nem aprova nada); nenhuma requirement existente muda.

## Impact

- **Código**: novo `src/darwin/research.py` (subgrafo + tool `deep_research`); novo `src/darwin/workspaces.py` (helpers extraídos de `sandbox.py`, que passa a importá-los); `src/darwin/tools.py` (registro em `TOOLS` → 6 tools); `src/darwin/config.py` (nova setting `RESEARCH_MAX_TOOL_CALLS`).
- **Configuração**: `RESEARCH_MAX_TOOL_CALLS` (padrão 12) — opcional, com default; nenhum breaking change.
- **Dependências**: nenhuma nova (LangGraph já em uso; modelo reusa `build_llm()`/ChatNVIDIA).
- **Custo/latência**: uma pesquisa típica faz de 4 a 14 chamadas de LLM e pode levar minutos — o CLI fica sem output durante o research (risco UX registrado no design).
- **Fora de escopo**: router/supervisor por tarefa, subgrafos de outros domínios, streaming de progresso do research no CLI, parâmetro de profundidade, API de busca dedicada (upgrade futuro isolado), carregamento de skills.