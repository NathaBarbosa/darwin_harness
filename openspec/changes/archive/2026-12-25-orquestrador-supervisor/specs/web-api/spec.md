# Spec Delta

## MODIFIED Requirements

### Requirement: Chat com streaming SSE

POST de mensagem numa thread SHALL produzir uma resposta `text/event-stream` com eventos JSON: `token` (chunks de texto do agente, na ordem), `reasoning` (reasoning do modelo, quando existir), `tool` (início/fim de atividade de ferramenta com nome), `subtask` (progresso de subtarefa da orquestração), `done` (texto final do turno) e `error` (falha, sem derrubar o stream). O turno SHALL usar o mesmo grafo/checkpointer do CLI (memória por thread).

#### Scenario: Tokens em streaming
- **WHEN** o cliente envia uma mensagem numa thread
- **THEN** eventos `token` chegam progressivamente até o evento `done` com o texto final

#### Scenario: Reasoning separado
- **WHEN** o modelo emite `reasoning_content`
- **THEN** os eventos `reasoning` são entregues separados dos `token`

#### Scenario: Subtarefas em streaming
- **WHEN** o turno é roteado para a orquestração e o orquestrador emite progresso de subtarefas
- **THEN** eventos `subtask` chegam durante o turno, antes do `done`, sem alterar o formato dos demais eventos

#### Scenario: Falha do modelo
- **WHEN** a chamada ao modelo falha (ex.: erro do provider)
- **THEN** o stream emite evento `error` com mensagem legível e encerra normalmente (sem traceback nu)

### Requirement: Eventos de execução no stream

Além dos eventos existentes (`token`, `reasoning`, `tool`, `approval`, `done`, `error` — mantidos inalterados), o stream de um turno SHALL emitir eventos `step` para transições de nó (nó, status, timestamp) e eventos `subtask` para progresso de orquestração (id, papel, objetivo, dependências, status e preview do resultado truncado), e SHALL enriquecer os eventos `tool` com previews de entrada (argumentos) e saída (resultado truncado) e timestamp. Falhas na captura de metadados SHALL NOT derrubar o stream.

#### Scenario: Passos de nó no turno
- **WHEN** um turno executa os nós do grafo
- **THEN** eventos `step` chegam com o nome do nó e timestamp, na ordem de execução

#### Scenario: Tool com entrada e saída
- **WHEN** o turno chama uma ferramenta
- **THEN** o evento `tool` traz nome, preview dos argumentos e preview do resultado (truncado)

#### Scenario: Subtarefa no stream e no trace
- **WHEN** um worker de orquestração inicia ou encerra uma subtarefa
- **THEN** o stream emite `subtask` com id, papel, objetivo, dependências, status e preview, e o trace da thread registra o passo correspondente

#### Scenario: Eventos existentes preservados
- **WHEN** um turno simples conclui
- **THEN** os eventos `token`/`done` continuam chegando no formato atual (retrocompatibilidade)
