# Spec Delta

## MODIFIED Requirements

### Requirement: Chat com streaming SSE

POST de mensagem numa thread SHALL produzir uma resposta `text/event-stream` com eventos JSON: `token` (chunks de texto do agente), `reasoning`, `tool` (nome da ferramenta), `subtask` (progresso da orquestração), `validation` (progresso da validação em worktree), `done` (texto final do turno) e `error` (falha, sem derrubar o stream). O turno SHALL usar o mesmo grafo/checkpointer do CLI (memória por thread).

#### Scenario: Tokens em streaming
- **WHEN** o cliente envia uma mensagem numa thread
- **THEN** eventos `token` chegam progressivamente até o evento `done` com o texto final

#### Scenario: Reasoning separado
- **WHEN** o modelo emite `reasoning_content`
- **THEN** os eventos `reasoning` são entregues separados dos `token`

#### Scenario: Subtarefas em streaming
- **WHEN** o turno é roteado para a orquestração e o orquestrador emite progresso de subtarefas
- **THEN** eventos `subtask` chegam durante o turno, antes do `done`, sem alterar o formato dos demais eventos

#### Scenario: Validação em streaming
- **WHEN** o turno é roteado para a validação e o subgrafo emite progresso
- **THEN** eventos `validation` chegam durante o turno, antes do `done`, sem alterar o formato dos demais eventos

#### Scenario: Falha do modelo
- **WHEN** a chamada ao modelo falha (ex.: erro do provider)
- **THEN** o stream emite evento `error` com mensagem legível e encerra normalmente (sem traceback nu)

### Requirement: Aprovação HITL via API

Quando o turno pausar com `interrupt` de aprovação (`terminal_approval`, `file_approval` ou `validation_approval`), o stream SHALL emitir evento `approval` com o payload (tipo, comando/caminho/lista de comandos da validação, commit, base e preview) e encerrar; POST de decisão (`{approved: bool}`) na thread SHALL retomar o grafo com `Command(resume=...)` e continuar o SSE do turno retomado. Decisão sem aprovação pendente SHALL ser rejeitada com 409.

#### Scenario: Comando de terminal pede aprovação
- **WHEN** o agente chama `run_terminal` durante o turno
- **THEN** o stream emite `approval` com o comando e o turno pausa aguardando decisão

#### Scenario: Escrita de arquivo pede aprovação
- **WHEN** o agente chama `write_file` ou `edit_file`
- **THEN** o stream emite `approval` com operação, caminho e preview

#### Scenario: Verificações de validação pedem aprovação
- **WHEN** o subgrafo de validação propõe comandos de verificação
- **THEN** o stream emite `approval` com tipo `validation_approval`, commit, base e a lista de comandos, sem executar nada antes da decisão

#### Scenario: Aprovar retoma o turno
- **WHEN** o cliente POSTa decisão de aprovação (approve)
- **THEN** o grafo retoma com `Command(resume=True)`, o stream continua até `done` (ou novo `approval`)

#### Scenario: Recusar devolve ao modelo
- **WHEN** o cliente POSTa recusa de `terminal_approval` ou `file_approval`
- **THEN** o turno retoma, o modelo recebe a mensagem de recusa e o stream segue

#### Scenario: Recusa de verificações da validação
- **WHEN** o cliente POSTa recusa de `validation_approval`
- **THEN** nenhum comando é executado, os checks ficam com status `rejected` e o turno retoma até `done`

#### Scenario: Decisão sem pendência
- **WHEN** o cliente POSTa aprovação sem interrupt pendente na thread
- **THEN** a API devolve 409 e nada é executado

### Requirement: Eventos de execução no stream

Além dos eventos existentes (`token`, `reasoning`, `tool`, `approval`, `done`, `error` — mantidos inalterados), o stream SHALL emitir `step` para transições de nó, `subtask` para progresso de orquestração e `validation` para progresso da validação (estágio, status, papel, requisito/check e preview truncado), e SHALL enriquecer os eventos `tool` com previews de entrada/saída e timestamp. Falhas na captura de metadados SHALL NOT derrubar o stream.

#### Scenario: Passos de nó no turno
- **WHEN** um turno executa os nós do grafo
- **THEN** eventos `step` chegam com o nome do nó e timestamp, na ordem de execução

#### Scenario: Tool com entrada e saída
- **WHEN** o turno chama uma ferramenta
- **THEN** o evento `tool` traz nome, preview dos argumentos e preview do resultado (truncado)

#### Scenario: Subtarefa no stream e no trace
- **WHEN** um worker de orquestração inicia ou encerra uma subtarefa
- **THEN** o stream emite `subtask` com id, papel, objetivo, dependências, status e preview, e o trace da thread registra o passo correspondente

#### Scenario: Validação no stream e no trace
- **WHEN** o subgrafo de validação emite progresso (alvo, requisitos, checks, inspeção, desafio, veredito)
- **THEN** o stream emite `validation` com estágio, status e identificadores, e o trace da thread registra o passo como tipo `validation`

#### Scenario: Eventos existentes preservados
- **WHEN** um turno simples conclui
- **THEN** os eventos `token`/`done` continuam chegando no formato atual (retrocompatibilidade)

### Requirement: Trace de execução por thread

O servidor SHALL registrar os passos de execução de cada thread em memória, com log acotado por thread (passos mais antigos descartados sob estouro), incluindo passos `validation`, e SHALL expor `GET /api/threads/{id}/trace` devolvendo os passos em ordem (tipo, nome, previews, timestamp). Thread desconhecida SHALL devolver 404, consistente com o histórico.

#### Scenario: Trace após turno com tools
- **WHEN** um turno com chamada de ferramenta conclui
- **THEN** o trace da thread lista os passos (nós e tools) em ordem, com previews

#### Scenario: Passos de validação no trace
- **WHEN** uma validação conclui ou pausa na thread
- **THEN** o trace lista os passos `validation` em ordem com estágio, status e previews

#### Scenario: Thread desconhecida
- **WHEN** o cliente GETa o trace de thread inexistente
- **THEN** a API devolve 404

#### Scenario: Log acotado
- **WHEN** uma thread acumula passos além do limite
- **THEN** os passos mais antigos são descartados e o registro segue funcionando
