# deep-research Specification

## Purpose

Pesquisa profunda para o Darwin: a tool `deep_research(task)` invoca um subgrafo iterativo (pesquisar → ler → sintetizar) que produz relatórios Markdown com fontes numeradas, com orçamento de chamadas, isolamento do subgrafo, persistência no workspace da thread e resiliência a falhas web.

## Requirements

### Requirement: Tool deep_research

O sistema SHALL expor a tool `deep_research(task)` que invoca o subgrafo de pesquisa e devolve um relatório Markdown com status (`[research: ok]`) e fontes. Quando `task` for vazia ou apenas whitespace, o sistema SHALL devolver mensagem de erro amigável sem iniciar a pesquisa.

#### Scenario: Chamada devolve relatório
- **WHEN** o modelo chama `deep_research` com uma tarefa de pesquisa válida
- **THEN** a tool devolve `[research: ok]` seguido do relatório Markdown com fontes

#### Scenario: Tarefa inválida
- **WHEN** a `task` é vazia ou só whitespace
- **THEN** a tool devolve mensagem de erro amigável e nenhuma pesquisa é iniciada

### Requirement: Loop de pesquisa com orçamento

O subgrafo SHALL iterar (pesquisar → ler páginas → avaliar se precisa de mais evidências) usando apenas `web_search` e `web_fetch`, dentro do orçamento de `RESEARCH_MAX_TOOL_CALLS` chamadas de ferramentas (padrão 12). Quando o orçamento esgotar, o subgrafo SHALL sintetizar o relatório com o que foi coletado, sem tratar como erro.

#### Scenario: Conclusão dentro do orçamento
- **WHEN** o researcher para de pedir ferramentas antes de esgotar o orçamento
- **THEN** o relatório é sintetizado a partir das fontes coletadas

#### Scenario: Orçamento esgotado
- **WHEN** o researcher atinge `RESEARCH_MAX_TOOL_CALLS` sem encerrar sozinho
- **THEN** o subgrafo para o loop e sintetiza o relatório com o coletado até então

### Requirement: Isolamento do subgrafo

O subgrafo de pesquisa SHALL ter acesso somente às tools `web_search` e `web_fetch` (nunca `run_terminal` ou `run_python` — a pesquisa não SHALL pausar para aprovação) e seu estado interno (mensagens, achados intermediários) SHALL NOT vazar para a conversa do pai, que passa a ver apenas a mensagem de ferramenta com o relatório.

#### Scenario: Pesquisa sem aprovação
- **WHEN** um research completo é executado
- **THEN** nenhum interrupt de aprovação ocorre e o turno segue sem intervenção do usuário

#### Scenario: Pai vê apenas o relatório
- **WHEN** o research termina
- **THEN** as mensagens da conversa do pai contêm a tarefa e o relatório final, sem os passos intermediários do subgrafo

### Requirement: Relatório com fontes

O relatório SHALL ser Markdown com seções de resumo, achados e fontes, com citações numeradas (`[n]`) vinculando achados às URLs consultadas. O resultado da tool SHALL truncar em 20.000 caracteres com aviso do tamanho total.

#### Scenario: Relatório cita as fontes
- **WHEN** a pesquisa coleta páginas
- **THEN** o relatório apresenta os achados com citações `[n]` e a seção de fontes lista título e URL

#### Scenario: Relatório longo
- **WHEN** o relatório excede 20.000 caracteres
- **THEN** o resultado inline é cortado com aviso do tamanho total

### Requirement: Persistência no workspace da thread

Quando houver `thread_id` no contexto de execução, o sistema SHALL gravar o relatório completo em arquivo Markdown no workspace da thread (`SANDBOX_WORKSPACE_ROOT/<thread_id>`, com nome sanitizado derivado da tarefa) e informar o caminho no resultado. Sem contexto de thread, o sistema SHALL NOT gravar arquivo.

#### Scenario: Arquivo gravado com contexto de thread
- **WHEN** o research roda dentro de uma thread e termina com sucesso
- **THEN** o relatório completo existe em arquivo `.md` no workspace da thread e o caminho é informado

#### Scenario: Sem contexto de thread
- **WHEN** a tool é invocada diretamente, sem `thread_id` no contexto
- **THEN** nenhum arquivo é gravado e o relatório é devolvido apenas inline

### Requirement: Resiliência a falhas web

Falhas de busca ou leitura durante a pesquisa (CAPTCHA, timeout, erro HTTP, rede) SHALL NOT derrubar o grafo: o subgrafo SHALL sintetizar com as fontes coletadas e registrar as limitações no relatório. Quando nada for coletado, a tool SHALL devolver mensagem informando a falha, sem exceção para o grafo.

#### Scenario: Falha parcial
- **WHEN** uma das leituras falha durante a pesquisa
- **THEN** o relatório é gerado com as demais fontes e menciona a limitação

#### Scenario: Falha total
- **WHEN** todas as chamadas web falham (ex.: bloqueio generalizado)
- **THEN** a tool devolve mensagem de falha amigável e o grafo continua funcionando