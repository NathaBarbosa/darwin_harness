# web-api Spec Delta

## ADDED Requirements

### Requirement: Estrutura do grafo do agente

O sistema SHALL expor `GET /api/graph` devolvendo a estrutura do grafo compilado em JSON: nós (identificador e nome) e arestas (origem, destino e flag de aresta condicional), incluindo os nós de entrada e saída. A estrutura SHALL refletir o grafo efetivamente em uso pelo servidor (o mesmo do CLI).

#### Scenario: Estrutura consultada
- **WHEN** o cliente GETa `/api/graph`
- **THEN** a API devolve JSON com os nós do grafo (incluindo `agent` e `tools`) e as arestas, com a condicional de `agent` marcada

#### Scenario: Consistente com o grafo em uso
- **WHEN** o servidor roda com o grafo padrão
- **THEN** a estrutura devolvida corresponde aos nós/arestas de `graph.get_graph()` do grafo compilado

### Requirement: Eventos de execução no stream

Além dos eventos existentes (`token`, `reasoning`, `tool`, `approval`, `done`, `error` — mantidos inalterados), o stream de um turno SHALL emitir eventos `step` para transições de nó (nó, status, timestamp) e SHALL enriquecer os eventos `tool` com previews de entrada (argumentos) e saída (resultado truncado) e timestamp. Falhas na captura de metadados SHALL NOT derrubar o stream.

#### Scenario: Passos de nó no turno
- **WHEN** um turno executa os nós do grafo
- **THEN** eventos `step` chegam com o nome do nó e timestamp, na ordem de execução

#### Scenario: Tool com entrada e saída
- **WHEN** o turno chama uma ferramenta
- **THEN** o evento `tool` traz nome, preview dos argumentos e preview do resultado (truncado)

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