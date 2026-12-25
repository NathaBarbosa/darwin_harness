# Spec Delta

## MODIFIED Requirements

### Requirement: Roteamento automático com fallback seguro

O grafo SHALL começar em `START → router`; o nó `router` SHALL classificar a última mensagem do usuário em uma de três rotas — `deep_research` (pesquisa aprofundada com fontes), `orchestrator` (tarefa composta que se beneficia de decomposição em subtarefas por múltiplos agentes) ou `agent` (ReAct normal) — e encaminhar ao subgrafo registrado correspondente. Qualquer falha, resposta não reconhecida ou incerteza na classificação SHALL rotear para `agent` (fallback seguro). A tool `deep_research` SHALL permanecer disponível no registro de tools, assim como os subgrafos registrados.

#### Scenario: Tarefa de pesquisa roteada
- **WHEN** a mensagem pede pesquisa aprofundada com fontes (ex.: "pesquise a fundo sobre X")
- **THEN** o grafo executa o subgrafo de deep research e seu relatório é a resposta do turno

#### Scenario: Tarefa composta roteada para orquestração
- **WHEN** a mensagem pede uma tarefa composta que combina áreas ou etapas (ex.: "pesquise X, calcule Y e compare com os arquivos do projeto")
- **THEN** o grafo executa o subgrafo orquestrador e a síntese final é a resposta do turno

#### Scenario: Tarefa comum roteada ao agente
- **WHEN** a mensagem é uma tarefa comum (ex.: "listeme os arquivos")
- **THEN** o grafo roteia para o `agent`, que responde via seu ciclo normal

#### Scenario: Falha de classificação
- **WHEN** a chamada/classificação do router falha (erro de modelo, resposta inesperada)
- **THEN** o turno segue pelo `agent` (fallback seguro), sem erro para o usuário

### Requirement: Gate heurístico por palavras-chave

O router SHALL pular a classificação por LLM quando a última mensagem não contiver palavras-chave de pesquisa nem de orquestração, roteando diretamente para `agent` sem chamada adicional de modelo (trivial ou longa). Mensagens com palavras-chave de pesquisa ou de orquestração SHALL passar pela classificação LLM de uma palavra (pesquisa, orquestração ou conversa) antes de rotear.

#### Scenario: Mensagem trivial sem custo extra
- **WHEN** o usuário envia "oi" (sem keywords de pesquisa ou orquestração)
- **THEN** o turno vai direto ao `agent` e nenhuma chamada de classificação é feita

#### Scenario: Mensagem longa sem keyword
- **WHEN** a mensagem é longa mas não contém keywords de pesquisa ou orquestração
- **THEN** o turno vai direto ao `agent` sem classificação

#### Scenario: Mensagem com keyword classifica
- **WHEN** a mensagem contém keyword de pesquisa ou de orquestração
- **THEN** a classificação por LLM é executada antes de rotear

#### Scenario: Mensagem com keyword de orquestração classifica
- **WHEN** a mensagem contém keyword de orquestração (ex.: "compare", "em etapas", "múltiplos agentes", "orquestre")
- **THEN** a classificação por LLM é executada antes de rotear, podendo escolher `orchestrator`, `deep_research` ou `agent`
