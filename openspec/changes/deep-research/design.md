# Design

## Context

O Darwin tem tools prontas para pesquisa: `web_search`/`web_fetch` (read-only, SSRF-safe, capability `web-fetch`) e um ciclo ReAct chapado (`agente-base`). O explore já fechou: subgrafo exposto como tool, sem terminal dentro da pesquisa, relatório Markdown com fontes. Ver proposal.md (Why) para motivação e scope. Restrições: LangGraph 1.3 / langchain-core 1.9, modelo Qwen 4 via `build_llm()` (ChatNVIDIA), sem novas dependências, workspace por thread já existe (`SANDBOX_WORKSPACE_ROOT/<thread_id>`).

## Goals / Non-Goals

**Goals:**
- `deep_research(task)` funcional: loop agêntico com orçamento, relatório com citações, arquivo no workspace da thread.
- Refactor mínimo e seguro: helpers de workspace compartilhados entre `sandbox.py` e `research.py`.
- Falhas web (incluindo o CAPTCHA do DDG já observado ao vivo) degradam graciosamente.

**Non-Goals:**
- Router/supervisor por tarefa e outros subgrafos (próxima mudança arquitetural).
- Streaming de progresso do research no CLI.
- Parâmetro de "profundidade" na tool; API de busca dedicada; chunking inteligente de páginas.

## Decisions

### D1. Subgrafo como tool (padrão tool-invokes-graph)

`deep_research` compila e invoca um `StateGraph` de pesquisa **sincroneamente no corpo da tool**. O grafo pai permanece o ReAct chapado — nenhuma mudança em `graph.py`/`graph` do CLI. O subgrafo é compilado **sem checkpointer** (pesquisa é one-shot) e recebe o config do pai na invocação (tracing LangSmith agrupado). `recursion_limit` derivado do orçamento: `2 * RESEARCH_MAX_TOOL_CALLS + 6` (cada chamada de ferramenta = passo do researcher + passo do coletor, mais folga para síntese). Alternativa rejeitada: nó de subgrafo no grafo pai — exigiria router e mudaria o `Ciclo ReAct` (fora do escopo; a tool-preserva a arquitetura atual).

### D2. Loop agêntico com orçamento (não pipeline fixo)

Estrutura do subgrafo: `START → researcher ⇄ collect → (orçamento esgotado? → synthesizer) ; researcher sem tool_calls → synthesizer → END`. O nó `researcher` é o LLM (via `build_llm`) com `web_search`/`web_fetch` vinculadas e prompt de metodologia (planejar → buscar amplo → ler seletivamente → decidir quando há evidência suficiente → parar de pedir ferramentas). O nó `collect` **não é o ToolNode cru**: executa as chamadas, incrementa o contador de orçamento e registra achados (D3). Guard de orçamento como aresta condicional após `collect`. Alternativa rejeitada: pipeline fixo pesquisar→ler→sintetizar — menos "deep" (sem decisão do modelo sobre quando parar/iterar) e mais rígido.

### D3. Gestão de contexto: registro de achados com trechos limitados

`web_fetch` devolve até 30k chars por página; 12 chamadas estourariam o contexto tanto do researcher quanto do synthesizer. Decisão: a camada de tools **do subgrafo** entrega ao researcher trechos de `RESEARCH_EXCERPT_CHARS` (constante, padrão 3.000) por fonte, e o nó `collect` grava em `ResearchState.findings` uma entrada `{url, title, excerpt}` com o mesmo trecho. O `synthesizer` recebe apenas `task` + lista de findings (não as mensagens do researcher): contexto do synthesizer ≈ 12 × 3k ≈ 36k chars — cabe. As tools originais (`webfetch.py`) **não mudam** — o truncamento happens na envoltória do subgrafo. Trade-off registrado: páginas longas são lidas só no trecho inicial; chunking/re-leitura seletiva fica para mudança futura.

### D4. Relatório: arquivo completo + inline truncado

O `synthesizer` produz Markdown com seções **Resumo / Achados / Fontes**, citações `[n]` ligando achados a URLs e nota de limitações quando houver falhas; idioma = idioma da tarefa. A tool devolve `[research: ok]\n<relatório>` truncado em `MAX_OUTPUT_CHARS` (20.000, mesmo padrão das outras tools) com aviso; **com** `thread_id` no contexto, grava o relatório **completo** (pré-truncamento) em `SANDBOX_WORKSPACE_ROOT/<thread_id>/relatorio-<slug>-<hex6>.md` (slug sanitizado da tarefa, máx. 40 chars) e inclui o caminho no resultado. Sem contexto de thread: só inline.

### D5. `workspaces.py`: helpers de workspace compartilhados

Extrair de `sandbox.py` para o novo módulo `src/darwin/workspaces.py`: `sanitize_thread_id(thread_id) -> str | None` (regras idênticas: `[A-Za-z0-9._-]`, rejeita vazio/`.`/`..`/`..*`) e `resolve_thread_workspace(settings, thread_id) -> Path | None` (mkdir do `SANDBOX_WORKSPACE_ROOT/<thread>`). `sandbox.py` importa os helpers (comportamento inalterado — testes existentes de workspace por thread devem continuar passando sem mudança de asserções); `research.py` usa os mesmos helpers. Alternativa rejeitada: research reimplementar a resolução — drift de sanitização entre sandbox e research seria vetor de escape de caminho.

### D6. Modelo e prompts

Mesmo `ChatNVIDIA`/Qwen 4 do resto do agente (`build_llm(settings)`), mesma temperatura/top_p das settings — sem modelo dedicado por ora. Prompts do researcher e do synthesizer como constantes em `research.py` (versionados no código; env override fica para mudança futura se necessário). O researcher vê o erro amigável das tools web como observação comum (o modelo decide contornar — já observou-se contorno via `web_fetch` no Bing quando o DDG devolve CAPTCHA).

### D7. Sem interrupts dentro do subgrafo

O subgrafo só tem tools read-only ⇒ nenhum `interrupt` ⇒ o fluxo de aprovação do CLI/pai não é tocado e não há interrupt aninhado (decisão do explore). `Ctrl+C` durante um research mata o processo e a chamada de ferramenta se perde (o pai não checkpointa meio research) — risco aceito e documentado.

### D8. Semântica de falha da tool

Falhas web são erros amigáveis das tools (já especificadas) — o loop continua/sintetiza com o coletado (resiliência). Exceções de infraestrutura (API do NVIDIA fora, erro inesperado do LangGraph) são capturadas no corpo da tool → mensagem `Erro: research falhou: ...` (nunca exceção no grafo, filosofia das demais tools). **Zero sucesso web** (nenhum fetch/search com resultado) ⇒ a tool devolve mensagem informando a falha **sem invocar o synthesizer** (evita relatório vazio com aparência de sucesso).

## Risks / Trade-offs

- [CAPTCHA/bloqueio do DDG (já observado ao vivo)] → resiliência por requirement (continua com o coletado + limitações); o modelo contorna com `web_fetch` em buscadores alternativos; upgrade para API de busca dedicada é mudança futura isolada.
- [Research demora (4–14 chamadas de LLM; minutos) sem feedback no CLI] → documentado no README; melhoria futura: streaming de progresso do subgrafo.
- [Trechos de 3k chars limitam leitura de páginas longas] → trade-off de contexto (D3); chunking/re-leitura futura.
- [Budget × `recursion_limit` divergente travaria o subgrafo] → limite derivado em código (`2*budget+6`), coberto por teste.
- [Relatório maior que 20k inline] → arquivo completo no workspace + aviso de truncamento no inline.
- [Synthesizer citar URLs erradas/inventadas] → prompt exige citação apenas de findings registrados; revisões futuras podem validar URLs contra o registro.

## Migration Plan

1. Implementar `workspaces.py` (refactor sem mudança de comportamento), `research.py`, settings, registro em `TOOLS` e README.
2. Sem passos operacionais obrigatórios (`RESEARCH_MAX_TOOL_CALLS` tem default).
3. Rollback: reverter o commit ou remover `deep_research` de `TOOLS` (demais tools seguem funcionando).

## Open Questions

- Nenhuma bloqueante. (Streaming de progresso do research e API de busca dedicada são candidatos naturais a mudanças futuras.)