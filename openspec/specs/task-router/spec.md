# task-router Specification

## Purpose

Roteamento automático de tarefas para subgrafos registrados no Darwin: um nó `router` classifica a mensagem do usuário e encaminha para o subgrafo adequado (hoje, deep research) ou para o agente ReAct normal — com gate heurístico para mensagens triviais, fallback seguro em qualquer incerteza e decisão observável no stream/trace.

## Requirements

### Requirement: Roteamento automático com fallback seguro

O grafo SHALL começar em `START → router`; o nó `router` SHALL classificar a última mensagem do usuário por triagem LLM em uma de três rotas — `deep_research` (pesquisa aprofundada com fontes), `orchestrator` (tarefa composta que se beneficia de subtarefas por múltiplos agentes) ou `agent` (ReAct normal) — e encaminhar ao destino correspondente. Qualquer falha, resposta inválida ou incerteza SHALL rotear para `agent` (fallback seguro).

#### Scenario: Tarefa de pesquisa roteada
- **WHEN** a mensagem pede pesquisa aprofundada com fontes (ex.: "pesquise a fundo sobre X")
- **THEN** o grafo executa o subgrafo de deep research e seu relatório é a resposta do turno

#### Scenario: Tarefa composta roteada para orquestração
- **WHEN** a mensagem pede uma tarefa composta que combina áreas ou etapas (ex.: "pesquise X, calcule Y e compare com os arquivos do projeto")
- **THEN** o grafo executa o subgrafo orquestrador e a síntese final é a resposta do turno

#### Scenario: Tarefa composta sem palavras-chave
- **WHEN** a mensagem descreve uma tarefa composta que se beneficia de subtarefas especializadas sem usar palavras-chave de orquestração (ex.: "avalie se vale mais a pena o plano A ou o B: levante os preços atuais, calcule o custo em 12 meses e compare com o orçamento do projeto")
- **THEN** a triagem julga a orquestração necessária e viável e o grafo executa o subgrafo orquestrador

#### Scenario: Tarefa que exige ferramentas mutantes permanece no agente
- **WHEN** a tarefa exige executar comando de terminal ou escrever/editar arquivos, ferramentas com aprovação humana indisponíveis aos workers em paralelo
- **THEN** a triagem roteia para o `agent` (ReAct com aprovação), mesmo que a tarefa pareça composta

#### Scenario: Tarefa comum roteada ao agente
- **WHEN** a mensagem é uma tarefa simples ou de um único domínio (ex.: "listeme os arquivos") ou a triagem está em dúvida sobre o ganho da orquestração
- **THEN** o grafo roteia para o `agent`, que responde via seu ciclo normal

#### Scenario: Falha de classificação
- **WHEN** a chamada/classificação do router falha (erro de modelo, JSON inválido, resposta inesperada ou rota desconhecida)
- **THEN** o turno segue pelo `agent` (fallback seguro), sem erro para o usuário

### Requirement: Registro extensível de subgrafos

O sistema SHALL manter um registro de subgrafos por tarefa; o grafo compilado SHALL expor cada subgrafo registrado como nó roteável a partir do router. Novos subgrafos SHALL ser plugáveis no registro sem alteração da lógica de roteamento; nome de rota desconhecido SHALL cair no fallback `agent`.

#### Scenario: Subgrafo registrado visível no grafo
- **WHEN** o cliente consulta `GET /api/graph` com o registro contendo o deep research
- **THEN** a estrutura inclui o nó router e o nó do subgrafo de pesquisa, com arestas condicionais a partir do router

#### Scenario: Rota desconhecida
- **WHEN** a classificação devolve um nome de subgrafo não registrado
- **THEN** o turno segue pelo `agent` (fallback), sem erro

### Requirement: Subgrafo roteado responde o turno

Quando o turno for roteado a um subgrafo, o resultado do subgrafo SHALL ser adicionado ao histórico como resposta do assistente e encerrar o turno (`END`). No subgrafo de deep research, o relatório SHALL seguir as regras existentes de persistência no workspace da thread e a pesquisa NÃO SHALL pausar para aprovação (sem interrupts dentro do subgrafo).

#### Scenario: Relatório no histórico e no workspace
- **WHEN** um research roteado conclui dentro de uma thread
- **THEN** o relatório aparece como mensagem do assistente no histórico e o arquivo completo está no workspace da thread

#### Scenario: Research sem aprovação
- **WHEN** o subgrafo de pesquisa roda via router
- **THEN** nenhum evento de aprovação é emitido durante o turno

### Requirement: Decisão de roteamento observável

A decisão do router SHALL ser observável na execução: o evento `step` de conclusão do nó router SHALL carregar a rota escolhida e, quando houver, o motivo da triagem (campos adicionais retrocompatíveis), visíveis no stream e no trace da thread.

#### Scenario: Decisão no stream
- **WHEN** um turno passa pelo router
- **THEN** o stream emite o `step` de conclusão do router com a rota decidida

#### Scenario: Decisão no trace
- **WHEN** o trace da thread é consultado após o turno
- **THEN** os passos do router registram a decisão de roteamento

#### Scenario: Motivo da triagem no stream e no trace
- **WHEN** a triagem decide a rota com um motivo
- **THEN** o `step` do router no stream e no trace trazem `route` e `reason` (motivo truncado), sem alterar o formato dos demais eventos

### Requirement: Triagem semântica com atalho para conversa trivial

O router SHALL pular a triagem LLM somente para mensagens vazias ou conversa trivial curta — saudações, agradecimentos e confirmações (ex.: "oi", "obrigado", "ok") — roteando diretamente para `agent`. Qualquer outra mensagem, inclusive curta e sem palavras-chave, SHALL passar pela triagem LLM antes de rotear.

#### Scenario: Saudação não chama LLM
- **WHEN** o usuário envia uma conversa trivial curta (ex.: "oi", "bom dia!", "obrigado", "ok")
- **THEN** o turno vai direto ao `agent` e nenhuma chamada de triagem é feita

#### Scenario: Mensagem vazia não chama LLM
- **WHEN** a última mensagem do usuário está vazia ou só tem espaços
- **THEN** o turno vai direto ao `agent` sem chamada de triagem

#### Scenario: Tarefa curta sem palavra-chave é triada
- **WHEN** a mensagem é curta e descreve uma tarefa sem palavras-chave de pesquisa ou orquestração (ex.: "compare A e B")
- **THEN** a triagem LLM é executada antes de rotear, podendo escolher `agent`, `deep_research` ou `orchestrator`

#### Scenario: Tarefa longa sem palavra-chave é triada
- **WHEN** a mensagem é longa, descreve uma tarefa e não contém palavras-chave de pesquisa ou orquestração
- **THEN** a triagem LLM é executada antes de rotear, podendo escolher `agent`, `deep_research` ou `orchestrator`
