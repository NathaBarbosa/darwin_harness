# web-ui Spec Delta

## ADDED Requirements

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