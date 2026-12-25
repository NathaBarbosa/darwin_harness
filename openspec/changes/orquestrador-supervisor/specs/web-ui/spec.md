# Spec Delta

## MODIFIED Requirements

### Requirement: Chat com streaming ao vivo

A interface SHALL exibir a conversa da thread ativa (mensagens do usuário e do agente) e renderizar a resposta do agente **em streaming** a partir dos eventos SSE (`token`, `reasoning`, `tool`, `subtask`): texto crescendo em tempo real, reasoning em estilo distinto/colapsável, indicador de atividade de ferramenta e linhas de subtarefa da orquestração com papel e status; o turno encerra visualmente no evento `done`.

#### Scenario: Resposta em streaming
- **WHEN** o agente responde à mensagem enviada
- **THEN** o texto aparece progressivamente na interface até completar no `done`

#### Scenario: Reasoning e tools visíveis
- **WHEN** o turno emite eventos `reasoning` e `tool`
- **THEN** a interface mostra o reasoning de forma distinta do texto final e indica qual ferramenta está ativa

#### Scenario: Subtarefa ao vivo
- **WHEN** eventos `subtask` chegam durante o turno
- **THEN** a timeline mostra uma linha por subtarefa com id, papel, status e preview colapsável, atualizada no mesmo id a cada mudança de status

### Requirement: Painel de execução (trace)

A interface SHALL exibir uma linha do tempo dos passos da thread ativa (nós, tools, aprovações e subtarefas de orquestração), com timestamp e previews de entrada/saída expansíveis, atualizada ao vivo durante o turno via eventos do stream e carregada de `GET /api/threads/{id}/trace` ao alternar de thread.

#### Scenario: Tool aparece ao vivo
- **WHEN** uma tool é chamada durante o turno
- **THEN** a linha do tempo ganha entrada com nome, horário e previews expansíveis

#### Scenario: Subtarefa no trace
- **WHEN** o trace da thread contém passos `subtask` (ao vivo ou carregados da API)
- **THEN** o painel de execução mostra papel, objetivo, status e preview do resultado da subtarefa

#### Scenario: Histórico ao alternar thread
- **WHEN** o usuário seleciona outra thread
- **THEN** o trace daquela thread é carregado da API e exibido

### Requirement: Layout tipo harness (conversas, timeline e composer)

A interface SHALL organizar-se como o harness do OpenCode Desktop: sidebar de conversas (marca, nova conversa, threads com a ativa destacada), barra superior (thread mono + switcher de painéis), timeline de transcript centralada em container de sessão de 744px (estilo documento, sem bolhas) e composer fixo na base. Durante um turno, a timeline SHALL exibir as partes em ordem — raciocínio colapsável, subtarefas da orquestração (papel, status, preview colapsável), tools com status/preview e texto crescente — preservando os requisitos de streaming, aprovação, threads e painéis.

#### Scenario: Thread ativa destacada
- **WHEN** o usuário seleciona uma thread na sidebar
- **THEN** a linha da thread fica com fundo de camada elevada, texto base e indicador de acento, e o histórico dela carrega na timeline

#### Scenario: Partes de ferramenta ao vivo
- **WHEN** eventos `tool` (start/complete) chegam durante o turno
- **THEN** a timeline exibe uma linha por ferramenta (nome mono, status, preview expansível) na ordem em que ocorreram, ao lado do texto em streaming

#### Scenario: Subtarefas da orquestração na timeline
- **WHEN** o turno é orquestrado e eventos `subtask` chegam
- **THEN** a timeline exibe as linhas de subtarefa na ordem em que foram planejadas e despachadas, cada uma com papel em mono, dot de status (acento executando, sucesso concluída, danger em erro) e preview expansível

#### Scenario: Composer fixo
- **WHEN** a thread está ativa
- **THEN** o composer permanece visível na base com a dica de teclado e o botão de envio habilitado apenas com texto e thread ativa
