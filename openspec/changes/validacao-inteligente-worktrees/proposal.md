# Proposal

## Why

Hoje o Darwin sabe pesquisar, orquestrar subtarefas e conversar sobre código, mas não sabe **validar** uma implementação contra requisitos: não há git worktrees, não há papéis dedicados a confrontar requisitos com o código/execução de uma branch e nada impede que um parecer de conformidade seja gerado sem evidência rastreável. Para o projeto evoluir a partir de implementações feitas por agentes, falta um sistema de validação inteligente, isolado do working tree do desenvolvedor, com agentes de papéis definidos, execução de verificações sob aprovação humana e veredito determinístico por requisito.

## What Changes

- **Nova rota `validation`** no router (quarta rota, além de `deep_research`, `orchestrator` e `agent`): a triagem semântica reconhece pedidos de validação de uma implementação (branch, tag ou commit) contra requisitos (spec/change do OpenSpec ou texto da mensagem) e encaminha ao subgrafo `validation_run` registrado em `SUBGRAPH_REGISTRY`.
- **Gestor de worktrees** (`worktrees.py`): resolve git refs com segurança, cria um worktree próprio em HEAD destacado no commit exato da implementação sob raiz gerenciada (`VALIDATION_WORKTREE_ROOT`), calcula base/merge-base e diff, e remove/poda o worktree ao final — sem tocar no working tree, índice ou branches do repositório principal.
- **Subgrafo de validação** com nós e papéis definidos:
  - `intake`/`requisitos`: extração dos requisitos atômicos rastreáveis (parser determinístico de blocos `### Requirement:` do OpenSpec + agente `requisitos` para texto livre, com fallback e registro de degradação);
  - `testador`: propõe de forma limitada comandos de verificação (testes/lint/checks) associados aos requisitos;
  - `approval_gate`/`run_checks`: gate HITL único (`validation_approval`) listando todos os comandos, commit e base; só após aprovação executa em runner limitado (cwd no worktree, timeout com kill da árvore, ambiente sem segredos, saída truncada, auditoria);
  - `inspetor`: coleta evidência estática por requisito no worktree com citações `caminho:linha`;
  - `adversario`: revisão independente que tenta refutar a conformidade;
  - `juiz` determinístico (sem LLM): veredito por requisito (`conforme` / `nao_conforme` / `inconclusivo`) e portão global (`aprovado` / `reprovado` / `inconclusivo`) a partir apenas das evidências registradas;
  - `report`: relatório Markdown determinístico, única mensagem do turno, salvo completo no workspace da thread.
- **Ferramentas com escopo no worktree**: tools de leitura somente leitura limitadas à raiz do worktree da execução para os papéis de validação; nenhum papel recebe ferramentas mutantes, web ou sandbox.
- **Observabilidade**: eventos custom `type="validation"` propagados do subgrafo aninhado para o SSE como evento `validation` e registrados no trace da thread; aprovação `validation_approval` suportada no servidor/CLI e na UI (modal lista os comandos); UI exibe as linhas de validação na timeline e no trace.
- **Configuração**: novas variáveis com padrões seguros (`VALIDATION_WORKTREE_ROOT`, `VALIDATION_DEFAULT_BASE`, `VALIDATION_MAX_REQUIREMENTS`, `VALIDATION_MAX_PARALLEL`, `VALIDATION_MAX_TOOL_CALLS`, `VALIDATION_MAX_CHECKS`, `VALIDATION_COMMAND_TIMEOUT`, `VALIDATION_EXECUTE_CHECKS`, `VALIDATION_MAX_DIFF_CHARS`), documentadas no `.env.example` e README.

## Capabilities

### New Capabilities

- `validacao-implementacao`: validação de uma implementação git contra requisitos usando worktree isolado, agentes de papéis definidos, verificações executáveis aprovadas por humano, juiz determinístico por requisito e relatório rastreável.

### Modified Capabilities

- `task-router`: o roteamento passa a ter quatro rotas, incluindo `validation` com critérios próprios de necessidade/viabilidade e fallback seguro para `agent`.
- `web-api`: eventos SSE `validation`, aprovação `validation_approval`, streaming de subgrafo aninhado no trace e resposta final do relatório de validação no histórico da thread.
- `web-ui`: timeline e trace exibem progresso de validação e o modal de aprovação apresenta a lista de comandos de verificação a aprovar/recusar.

## Impact

- Código: novo `src/darwin/worktrees.py` e `src/darwin/validation.py`; alterações em `src/darwin/files.py` (tools de leitura com escopo), `src/darwin/terminal.py` (runner com cwd reutilizável), `src/darwin/config.py`, `src/darwin/router.py`, `src/darwin/graph.py`, `src/darwin/server.py`, `src/darwin/cli.py`, `web/src/{types.ts,App.tsx,components/ApprovalModal.tsx,components/TraceView.tsx}`, `README.md` e `.env.example`.
- Dependências: nenhuma nova; usa `git` do host (já disponível no ambiente de desenvolvimento/CI) e bibliotecas já existentes.
- Segurança: worktree descartável em HEAD destacado; ferramentas dos papéis de validação somente leitura e restritas ao worktree; nenhum comando de verificação roda sem aprovação humana explícita; ambiente dos comandos sem variáveis de segredo e com timeout/auditoria. Rodar testes de uma implementação executa código daquela implementação no host — risco residual documentado e controlado por aprovação explícita.
- Compatibilidade: eventos, rotas e ferramentas existentes preservados; `validation` e `validation_approval` são acréscimos aditivos; fixtures de teste do router/grafo ajustadas para a quarta rota.
- Fora do escopo inicial: implementar/corrigir a implementação, fazer merge ou push, buscar branches remotas/PRs do GitHub, executar verificações em container Docker e auto-aprovar comandos.
