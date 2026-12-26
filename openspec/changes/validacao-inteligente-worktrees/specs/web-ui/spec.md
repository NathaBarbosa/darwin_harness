# Spec Delta

## MODIFIED Requirements

### Requirement: Chat com streaming ao vivo

A interface SHALL exibir a conversa da thread ativa (mensagens do usuário e do agente) e renderizar a resposta do agente **em streaming** a partir dos eventos SSE (`token`, `reasoning`, `tool`, `subtask`, `validation`): texto crescendo em tempo real, reasoning distinto/colapsável, indicador de atividade de ferramenta, linhas de subtarefa da orquestração e linhas de validação com estágio/status e preview; o turno encerra visualmente no evento `done`.

#### Scenario: Resposta em streaming
- **WHEN** o agente responde à mensagem enviada
- **THEN** o texto aparece progressivamente na interface até completar no `done`

#### Scenario: Reasoning e tools visíveis
- **WHEN** o turno emite eventos `reasoning` e `tool`
- **THEN** a interface mostra o reasoning de forma distinta do texto final e indica qual ferramenta está ativa

#### Scenario: Subtarefa ao vivo
- **WHEN** eventos `subtask` chegam durante o turno
- **THEN** a timeline mostra uma linha por subtarefa com id, papel, status e preview colapsável, atualizada no mesmo id a cada mudança de status

#### Scenario: Validação ao vivo
- **WHEN** eventos `validation` chegam durante o turno
- **THEN** a timeline mostra o progresso da validação por estágio/requisito/check com preview colapsável, atualizado a cada evento

### Requirement: Aprovação na interface

Ao receber evento `approval`, a interface SHALL abrir um modal com a operação (comando de terminal, escrita/edição de arquivo ou verificações da validação), o alvo (comando, caminho ou lista de comandos) e o preview; em `validation_approval` SHALL mostrar commit, base e cada comando com requisitos/justificativa, com decisão única para todos. A decisão SHALL ser enviada à API e a conversa SHALL continuar na mesma visão.

#### Scenario: Aprovação de terminal
- **WHEN** o evento `approval` chega com um comando de terminal
- **THEN** o modal mostra o comando e os botões de aprovar/recusar

#### Scenario: Aprovação de arquivo com preview
- **WHEN** o evento `approval` chega com operação de arquivo
- **THEN** o modal mostra operação, caminho e preview do conteúdo/edição

#### Scenario: Aprovação de verificações da validação
- **WHEN** o evento `approval` chega com `type: validation_approval`
- **THEN** o modal mostra commit, base e cada comando com seus requisitos, com botões para aprovar ou recusar todos

#### Scenario: Continuidade após decisão
- **WHEN** o usuário aprova ou recusa
- **THEN** o stream retoma na mesma tela e o turno continua até `done` (ou novo `approval`)

### Requirement: Painel de execução (trace)

A interface SHALL exibir uma linha do tempo dos passos da thread ativa (nós, tools, aprovações, subtarefas de orquestração e passos de validação), com timestamp e previews de entrada/saída expansíveis, atualizada ao vivo durante o turno via eventos do stream e carregada de `GET /api/threads/{id}/trace` ao alternar de thread.

#### Scenario: Tool aparece ao vivo
- **WHEN** uma tool é chamada durante o turno
- **THEN** a linha do tempo ganha entrada com nome, horário e previews expansíveis

#### Scenario: Subtarefa no trace
- **WHEN** o trace da thread contém passos `subtask` (ao vivo ou carregados da API)
- **THEN** o painel de execução mostra papel, objetivo, status e preview do resultado da subtarefa

#### Scenario: Validação no trace
- **WHEN** o trace contém passos `validation` (ao vivo ou carregados da API)
- **THEN** o painel mostra estágio, status e preview do passo de validação

#### Scenario: Histórico ao alternar thread
- **WHEN** o usuário seleciona outra thread
- **THEN** o trace daquela thread é carregado da API e exibido
