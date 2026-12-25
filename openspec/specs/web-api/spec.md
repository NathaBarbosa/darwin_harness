# web-api Specification

## Purpose

Contrato HTTP do Darwin sobre FastAPI: threads de conversa, chat com streaming SSE (tokens, reasoning, tools), aprovação HITL de terminal/arquivos com retomada, e serving do frontend estático — superfície web local, single-user, sobre o mesmo grafo ReAct do CLI.

## Requirements

### Requirement: Ciclo de vida de threads

A API SHALL criar threads (identificador único), listar as threads criadas no processo e devolver o histórico de mensagens de uma thread a partir do estado do grafo (checkpointer). Threads SHALL ser efêmeras (existem enquanto o servidor roda).

#### Scenario: Criar thread
- **WHEN** o cliente POSTa em `/api/threads`
- **THEN** a API devolve um identificador único de thread

#### Scenario: Listar threads
- **WHEN** o cliente GETa `/api/threads` após criar conversas
- **THEN** a API lista as threads criadas no processo (id e criação)

#### Scenario: Histórico de uma thread
- **WHEN** o cliente GETa o histórico de uma thread que já conversou
- **THEN** a API devolve as mensagens persistidas no checkpointer (usuário e agente)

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

### Requirement: Aprovação HITL via API

Quando o turno pausar com `interrupt` de aprovação (`terminal_approval` ou `file_approval`), o stream SHALL emitir evento `approval` com o payload (tipo, comando ou caminho, preview) e encerrar; POST de decisão (`{approved: bool}`) na thread SHALL retomar o grafo com `Command(resume=...)` e continuar o streaming SSE do turno retomado. Decisão sem aprovação pendente SHALL ser rejeitada com erro 409.

#### Scenario: Comando de terminal pede aprovação
- **WHEN** o agente chama `run_terminal` durante o turno
- **THEN** o stream emite `approval` com o comando e o turno pausa aguardando decisão

#### Scenario: Escrita de arquivo pede aprovação
- **WHEN** o agente chama `write_file` ou `edit_file`
- **THEN** o stream emite `approval` com operação, caminho e preview

#### Scenario: Aprovar retoma o turno
- **WHEN** o cliente POSTa decisão de aprovação (approve)
- **THEN** o grafo retoma com `Command(resume=True)`, o stream continua até `done` (ou novo `approval`)

#### Scenario: Recusar devolve ao modelo
- **WHEN** o cliente POSTa decisão de recusa
- **THEN** o turno retoma, o modelo recebe a mensagem de recusa e o stream segue

#### Scenario: Decisão sem pendência
- **WHEN** o cliente POSTa aprovação sem interrupt pendente na thread
- **THEN** a API devolve 409 e nada é executado

### Requirement: Serving do frontend estático

O app SHALL servir o frontend buildado (`web/dist`) na raiz `/` quando existir, com a API sob `/api`; sem build, a raiz SHALL devolver orientação (instrução de build), não erro opaco. O CORS SHALL aceitar a origem do dev server do Vite para desenvolvimento.

#### Scenario: Build servido
- **WHEN** `web/dist` existe e o cliente GETa `/`
- **THEN** a API devolve o `index.html` do frontend

#### Scenario: Sem build
- **WHEN** `web/dist` não existe
- **THEN** GET `/` devolve orientação de build (status e mensagem claros)

### Requirement: Uso local single-user

O servidor SHALL escutar apenas em interfaces locais: bind em `127.0.0.1` por padrão no host (host configurável via `DARWIN_WEB_HOST`, porta via `DARWIN_WEB_PORT`, padrão 8000) e, em implantação containerizada, bind na interface do container com publicação restrita a `127.0.0.1` no host. O servidor SHALL não exigir autenticação no MVP; o uso remoto/exposto SHALL ficar documentado como fora do escopo.

#### Scenario: Bind local
- **WHEN** o servidor inicia sem configuração extra
- **THEN** ele escuta apenas em 127.0.0.1 na porta configurada

#### Scenario: Publicação local em container
- **WHEN** o app roda em container via compose
- **THEN** a API é publicada apenas em 127.0.0.1 do host (inalcançável pela LAN)

### Requirement: Estrutura do grafo do agente

O sistema SHALL expor `GET /api/graph` devolvendo a estrutura do grafo compilado em JSON: nós (identificador e nome) e arestas (origem, destino e flag de aresta condicional), incluindo os nós de entrada e saída. A estrutura SHALL refletir o grafo efetivamente em uso pelo servidor (o mesmo do CLI).

#### Scenario: Estrutura consultada
- **WHEN** o cliente GETa `/api/graph`
- **THEN** a API devolve JSON com os nós do grafo (incluindo `agent` e `tools`) e as arestas, com a condicional de `agent` marcada

#### Scenario: Consistente com o grafo em uso
- **WHEN** o servidor roda com o grafo padrão
- **THEN** a estrutura devolvida corresponde aos nós/arestas de `graph.get_graph()` do grafo compilado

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

### Requirement: Trace de execução por thread

O servidor SHALL registrar os passos de execução de cada thread em memória, com log acotado por thread (passos mais antigos descartados sob estouro), e SHALL expor `GET /api/threads/{id}/trace` devolvendo os passos em ordem (tipo, nome, previews, timestamp). Thread desconhecida SHALL devolver 404, consistente com o histórico.

#### Scenario: Trace após turno com tools
- **WHEN** um turno com chamada de ferramenta conclui
- **THEN** o trace da thread lista os passos (nós e tools) em ordem, com previews

#### Scenario: Thread desconhecida
- **WHEN** o cliente GETa o trace de thread inexistente
- **THEN** a API devolve 404

#### Scenario: Log acotado
- **WHEN** uma thread acumula passos além do limite
- **THEN** os passos mais antigos são descartados e o registro segue funcionando