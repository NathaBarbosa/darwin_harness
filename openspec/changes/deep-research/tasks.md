# Tasks

## 1. Fundação

- [ ] 1.1 Extrair `sanitize_thread_id()` e `resolve_thread_workspace()` de `src/darwin/sandbox.py` para o novo módulo `src/darwin/workspaces.py` (regras idênticas, sem mudança de comportamento) e fazer `sandbox.py` importá-los; verificação: `uv run pytest -q tests/test_sandbox.py` verde sem alterar asserções dos testes de workspace por thread
- [ ] 1.2 Adicionar setting `RESEARCH_MAX_TOOL_CALLS` (padrão 12) em `src/darwin/config.py` + `.env.example`; verificação: `uv run python -c "from darwin.config import get_settings; print(get_settings().research_max_tool_calls)"` imprime 12 e override do `.env` é respeitado

## 2. Subgrafo e tool `deep_research`

- [ ] 2.1 Criar `src/darwin/research.py` com o subgrafo (D2/D3): `ResearchState` (task, findings, tool_calls, report), nó `researcher` (LLM `build_llm` + `web_search`/`web_fetch` vinculadas, prompt de metodologia), nó `collect` (executa chamadas, registra findings `{url, title, excerpt}` com trecho ≤ 3.000 chars, incrementa orçamento), aresta condicional de orçamento → nó `synthesizer` (relatório Markdown Resumo/Achados/Fontes com citações `[n]`, limitações e idioma da tarefa) e `START/END`; compilar sem checkpointer; verificação: testes unitários com modelo roteirizado cobrindo (a) researcher encerra sozinho → synthesizer, (b) orçamento esgotado → synthesizer mesmo assim, (c) findings registrados com trecho limitado, (d) `recursion_limit` derivado = 2×budget+6
- [ ] 2.2 Implementar a tool `deep_research(task)` em `research.py` (D4/D8): validar task (vazia/whitespace → erro amigável); invocar o subgrafo com config do pai e `recursion_limit` derivado; zero sucesso web → mensagem de falha sem synthesizer; com `thread_id` no contexto (helpers de `workspaces.py`), gravar relatório completo em `relatorio-<slug>-<hex6>.md` e incluir o caminho; inline truncado em 20.000 com aviso; exceções do subgrafo → `Erro: research falhou: ...` (nunca lançar); verificação: testes com modelo roteirizado e `SANDBOX_WORKSPACE_ROOT` em tmp cobrindo sucesso com arquivo, sucesso sem contexto de thread (sem arquivo), task inválida, falha total e truncamento inline

## 3. Registro, docs e integração

- [ ] 3.1 Registrar `deep_research` em `TOOLS` (`src/darwin/tools.py`, agora 6 tools) e atualizar o teste de registro; verificação: `uv run pytest -q` verde e `uv run darwin --graph` imprime o grafo sem erro
- [ ] 3.2 Adicionar seção "Deep research" ao `README.md`: a tool, orçamento `RESEARCH_MAX_TOOL_CALLS`, relatório inline + arquivo no workspace da thread, resiliência (DDG/CAPTCHA) e nota de duração (minutos, sem progresso no CLI); verificação: comandos documentados (`uv run pytest -q`, e2e de 3.3) executam como escrito
- [ ] 3.3 E2E ao vivo com modelo e web reais: `uv run darwin --no-reasoning --query "use deep_research para responder: o que é o LangGraph? resuma e cite as fontes"`; verificação: exit 0, relatório com fontes numeradas (via DDG ou contorno do modelo) e arquivo `relatorio-*.md` criado no workspace da thread; suite completa `uv run pytest -q` verde ao final

## Workflow follow-up

- Archive da mudança `deep-research` após revisão (nova capability `deep-research` com 6 requisitos; nenhuma spec existente muda).
- Próximo passo arquitetural futuro (fora desta mudança): router/supervisor executando subgrafos por tarefa e/ou streaming de progresso do research no CLI.