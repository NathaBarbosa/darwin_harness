# web-ui Specification

## Purpose

Interface de chat web do Darwin com HeroUI v3 (React 19 + Tailwind v4): mensagens com streaming ao vivo, modal de aprovação HITL com preview, navegação por threads e estados de erro visíveis — o rosto do copiloto pessoal fora do CLI/Studio.

## Requirements

### Requirement: Chat com streaming ao vivo

A interface SHALL exibir a conversa da thread ativa (mensagens do usuário e do agente) e renderizar a resposta do agente **em streaming** a partir dos eventos SSE (`token`, `reasoning`, `tool`): texto crescendo em tempo real, reasoning em estilo distinto/colapsável e indicador de atividade de ferramenta; o turno encerra visualmente no evento `done`.

#### Scenario: Resposta em streaming
- **WHEN** o agente responde à mensagem enviada
- **THEN** o texto aparece progressivamente na interface até completar no `done`

#### Scenario: Reasoning e tools visíveis
- **WHEN** o turno emite eventos `reasoning` e `tool`
- **THEN** a interface mostra o reasoning de forma distinta do texto final e indica qual ferramenta está ativa

### Requirement: Aprovação na interface

Ao receber evento `approval`, a interface SHALL abrir um modal com a operação (comando de terminal ou escrita/edição de arquivo), o alvo (comando/caminho) e o preview, com ações de aprovar e recusar; a decisão SHALL ser enviada à API e a conversa SHALL continuar na mesma visão (stream retomado no mesmo lugar).

#### Scenario: Aprovação de terminal
- **WHEN** o evento `approval` chega com um comando de terminal
- **THEN** o modal mostra o comando e os botões de aprovar/recusar

#### Scenario: Aprovação de arquivo com preview
- **WHEN** o evento `approval` chega com operação de arquivo
- **THEN** o modal mostra operação, caminho e preview do conteúdo/edição

#### Scenario: Continuidade após decisão
- **WHEN** o usuário aprova ou recusa
- **THEN** o stream retoma na mesma tela e o turno continua até `done` (ou novo `approval`)

### Requirement: Navegação por threads

A interface SHALL permitir iniciar uma nova thread, listar/alternar entre as threads da API e carregar o histórico de uma thread ao alternar (GET de histórico); a thread ativa SHALL indicar visualmente qual conversa está em uso.

#### Scenario: Nova thread
- **WHEN** o usuário inicia uma nova conversa
- **THEN** a visão é limpa e as mensagens passam a ir para a thread nova

#### Scenario: Alternar carrega histórico
- **WHEN** o usuário seleciona outra thread na lista
- **THEN** o histórico daquela thread é carregado e exibido

### Requirement: Estados de erro visíveis

Falhas SHALL ser visíveis ao usuário: evento `error` do stream e falhas de rede/HTTP SHALL aparecer como aviso na interface (não silenciosas), com a conversa preservada; o usuário SHALL poder reenviar a mensagem após erro.

#### Scenario: Erro do turno
- **WHEN** o stream emite `error`
- **THEN** a interface exibe aviso de erro e mantém as mensagens anteriores

#### Scenario: Falha de rede
- **WHEN** a requisição de chat falha (servidor fora, rede)
- **THEN** a interface exibe erro claro e permite nova tentativa

### Requirement: Visualização do grafo do agente

A interface SHALL desenhar o grafo do agente com **nós próprios em SVG** (sem biblioteca de renderização de grafos), consumindo `GET /api/graph`: nós rotulados como formas, arestas com setas (arestas condicionais visualmente distintas, ex.: tracejadas) e o **nó ativo destacado durante a execução** a partir dos eventos `step` do stream, com atualização ao vivo.

#### Scenario: Grafo renderizado
- **WHEN** o painel de grafo é aberto com a API disponível
- **THEN** nós e arestas de `/api/graph` são desenhados com rótulos legíveis

#### Scenario: Nó ativo destacado ao vivo
- **WHEN** eventos `step` chegam durante um turno
- **THEN** o nó correspondente é destacado no grafo, seguindo a execução

### Requirement: Painel de execução (trace)

A interface SHALL exibir uma linha do tempo dos passos da thread ativa (nós, tools, aprovações), com timestamp e previews de entrada/saída expansíveis, atualizada ao vivo durante o turno via eventos do stream e carregada de `GET /api/threads/{id}/trace` ao alternar de thread.

#### Scenario: Tool aparece ao vivo
- **WHEN** uma tool é chamada durante o turno
- **THEN** a linha do tempo ganha entrada com nome, horário e previews expansíveis

#### Scenario: Histórico ao alternar thread
- **WHEN** o usuário seleciona outra thread
- **THEN** o trace daquela thread é carregado da API e exibido

### Requirement: Navegação entre painéis

A interface SHALL oferecer chat, grafo e execução na mesma visão (abas ou componente equivalente de HeroUI), preservando o estado do chat ao alternar e mantendo grafo e trace atualizados ao vivo mesmo com outro painel visível.

#### Scenario: Alternar durante turno ativo
- **WHEN** o usuário alterna para o painel de grafo durante um turno em streaming
- **THEN** o grafo continua recebendo eventos e destacando o nó ativo, e o chat preserva sua mensagem ao voltar