# agente-base Spec Delta

## MODIFIED Requirements

### Requirement: Ciclo ReAct

O sistema SHALL executar um grafo ReAct explícito (`StateGraph` + `ToolNode`) com roteamento automático: `START → router`; o nó `router` SHALL encaminhar a tarefa ao subgrafo registrado adequado ou ao `agent` (fallback seguro); a partir de `agent`, a aresta condicional SHALL rotear para `tools` quando a última mensagem possuir `tool_calls`, e para `END` caso contrário; o nó `tools` SHALL executar as chamadas pedidas e rotear de volta para `agent` com as observações.

#### Scenario: Modelo pede uma ferramenta
- **WHEN** o nó `agent` produz uma mensagem com `tool_calls`
- **THEN** o grafo roteia para `tools`, executa cada chamada via `ToolNode` e retorna ao nó `agent` com as mensagens de observação

#### Scenario: Resposta final
- **WHEN** o nó `agent` produz uma mensagem sem `tool_calls`
- **THEN** o grafo transiciona para `END` e a última mensagem do estado é a resposta ao usuário

#### Scenario: Tarefa roteada para subgrafo
- **WHEN** o `router` classifica a tarefa como pertencente a um subgrafo registrado (ex.: deep research)
- **THEN** o grafo executa o subgrafo e transiciona para `END` com o resultado do subgrafo como resposta do turno