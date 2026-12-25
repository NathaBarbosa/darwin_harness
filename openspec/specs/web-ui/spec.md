# web-ui Specification

## Purpose

Interface de chat web do Darwin com HeroUI v3 (React 19 + Tailwind v4): mensagens com streaming ao vivo, modal de aprovação HITL com preview, navegação por threads e estados de erro visíveis — o rosto do copiloto pessoal fora do CLI/Studio.

## Requirements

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

### Requirement: Navegação entre painéis

A interface SHALL oferecer chat, grafo e execução na mesma visão (abas ou componente equivalente de HeroUI), preservando o estado do chat ao alternar e mantendo grafo e trace atualizados ao vivo mesmo com outro painel visível.

#### Scenario: Alternar durante turno ativo
- **WHEN** o usuário alterna para o painel de grafo durante um turno em streaming
- **THEN** o grafo continua recebendo eventos e destacando o nó ativo, e o chat preserva sua mensagem ao voltar

### Requirement: Tema visual OpenCode (harness desktop)

A interface SHALL adotar o tema dark do harness OpenCode Desktop (tokens extraídos do tema oficial "oc-2": fundo `#161616`, camadas `#242424`–`#5c5c5c`, acento azul `#3b5cf6`/`#a2bcff`, estados success/warning/danger/info do tema), aplicado por variáveis CSS sobre as semânticas do HeroUI v3 e tokens próprios `--oc-*`, ativado por `class="dark" data-theme="dark"` no elemento raiz, cobrindo todo o chrome da aplicação com contraste legível.

#### Scenario: Tema aplicado na inicialização
- **WHEN** a interface é carregada
- **THEN** o fundo é carvão `#161616` com acento azul visível na marca, no composer e nos controles, sem flash de tema claro

#### Scenario: Componentes seguem o tema
- **WHEN** o usuário alterna entre os painéis (conversa, grafo, execução) e abre o modal de aprovação
- **THEN** todos os painéis e o modal usam a mesma paleta do harness (camadas, bordas `rgba(255,255,255,0.06/0.12)` e acento coerentes)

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

### Requirement: Tipografia do harness (Inter + OpenMono)

A interface SHALL usar as fontes empacotadas do harness — **Inter** (variável, UI) e **OpenMono** (mono para ids, tools, previews, timestamps e rótulos) — servidas localmente a partir de `web/public/fonts/` com suas licenças (SIL OFL / OFL), sem requisições a CDNs, com fallback para stacks do sistema.

#### Scenario: Fontes locais
- **WHEN** a interface é carregada offline (sem rede externa)
- **THEN** a UI renderiza com Inter e o texto técnico com OpenMono a partir dos arquivos empacotados

#### Scenario: Mono no texto técnico
- **WHEN** a interface exibe ids de thread, nomes de ferramenta, previews ou timestamps
- **THEN** esses textos usam a fonte mono do harness, distintos do texto corrido (Inter)

### Requirement: Acabamento visual polido

A interface SHALL tratar acabamentos visíveis de qualidade: rolagem contida dentro de cada painel (o scroll não vaza para a página), scrollbar discreta e fina, seleção de texto com o acento do tema, estado de foco visível para navegação por teclado e transições de cor sutis que respeitem `prefers-reduced-motion`.

#### Scenario: Scroll contido no painel
- **WHEN** o usuário rola até o fim da lista de mensagens (ou de grafo/trace) e continua o gesto
- **THEN** apenas o painel rola; o resto da página não se move

#### Scenario: Foco visível por teclado
- **WHEN** o usuário navega por controles com Tab
- **THEN** o controle focado exibe um anel de foco no acento do tema

#### Scenario: Movimento reduzido
- **WHEN** o sistema do usuário está com movimento reduzido (`prefers-reduced-motion`)
- **THEN** transições/animações da interface são desligadas ou encurtadas a ponto de serem imperceptíveis