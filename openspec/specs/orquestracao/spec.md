# orquestracao Specification

## Purpose

Orquestração de tarefas compostas por múltiplos agentes especializados: planejar subtarefas com dependências, despachá-las em paralelo com orçamento e isolamento de ferramentas, sintetizar a resposta final e expor o progresso ao vivo.

## Requirements

### Requirement: Registro de agentes especializados

O sistema SHALL manter um registro extensível de papéis de agente, cada um com prompt próprio e allowlist de ferramentas. Workers SHALL receber apenas as ferramentas permitidas ao seu papel; chamadas a ferramentas fora da allowlist SHALL ser recusadas com erro devolvido ao modelo. Nenhum papel desta capacidade SHALL expor ferramentas mutantes que exigem aprovação (`run_terminal`, `write_file`, `edit_file`).

#### Scenario: Papel restringe ferramentas
- **WHEN** um worker do papel `pesquisador` é despachado
- **THEN** ele só pode chamar `web_search` e `web_fetch`; as demais ferramentas do registro não ficam disponíveis

#### Scenario: Ferramenta fora da allowlist é recusada
- **WHEN** o modelo de um worker pede uma ferramenta que não pertence ao seu papel (ex.: `run_python` para o `pesquisador`)
- **THEN** a chamada não é executada e o modelo recebe um erro descritivo como observação, podendo continuar

#### Scenario: Nenhum worker mutante em paralelo
- **WHEN** uma tarefa é orquestrada
- **THEN** `run_terminal`, `write_file` e `edit_file` não estão disponíveis nos workers e nenhum evento `approval` é emitido pela orquestração

### Requirement: Planejamento em subtarefas com validação

O orquestrador SHALL decompor a tarefa em subtarefas com identificador único, papel registrado, objetivo e dependências, com limite máximo configurável. O plano SHALL ser validado antes da execução (ids únicos, papéis existentes, dependências existentes, sem ciclos, limite respeitado); plano inválido ou falha do planejador SHALL degradar para uma única subtarefa do papel `generalista` com a tarefa original.

#### Scenario: Plano válido
- **WHEN** o planejador devolve subtarefas bem formadas (ex.: `t1` pesquisar e `t2` calcular, com papéis registrados)
- **THEN** o orquestrador aceita o plano e passa a despachar as subtarefas conforme as dependências

#### Scenario: Plano inválido degrada com segurança
- **WHEN** o planejador devolve papel desconhecido, id duplicado, dependência inexistente, ciclo ou mais subtarefas que o limite máximo
- **THEN** o plano é descartado e o orquestrador executa uma única subtarefa `generalista` com a tarefa original

#### Scenario: Falha do planejador
- **WHEN** a chamada ao modelo que planeja falha ou devolve texto não interpretável como plano
- **THEN** o orquestrador executa o fallback de uma subtarefa `generalista`, sem derrubar o turno

### Requirement: Despacho paralelo com dependências

O orquestrador SHALL despachar em paralelo (fan-out) as subtarefas cujas dependências já alcançaram estado terminal (concluída ou com erro), respeitando um limite configurável de subtarefas simultâneas por rodada. Subtarefas com dependências pendentes SHALL aguardar; quando não houver subtarefa pronta e ainda houver pendências, as pendentes SHALL executar recebendo o registro de erro das dependências. Quando todas as subtarefas estiverem em estado terminal, a síntese SHALL ser acionada.

#### Scenario: Independentes rodam em paralelo
- **WHEN** o plano tem `t1` e `t2` sem dependências
- **THEN** ambas são despachadas na mesma rodada, até o limite de paralelismo configurado

#### Scenario: Dependência respeitada
- **WHEN** `t2` depende de `t1`
- **THEN** `t2` só é despachada depois que `t1` atinge estado terminal, recebendo o resultado de `t1` como contexto

#### Scenario: Dependência com erro
- **WHEN** `t1` falha e `t2` depende de `t1`
- **THEN** `t2` é despachada recebendo o registro de erro de `t1`, e a falha permanece visível na síntese

#### Scenario: Limite de paralelismo
- **WHEN** há mais subtarefas prontas que o limite de paralelismo configurado
- **THEN** apenas o limite é despachado na rodada; as demais são despachadas nas rodadas seguintes, sem repetição

### Requirement: Worker com orçamento e resiliência

Cada worker SHALL executar um ciclo ReAct limitado às ferramentas do seu papel e a um orçamento configurável de chamadas de ferramenta, devolvendo um resumo textual do que produziu. Esgotado o orçamento, o worker SHALL interromper novas chamadas de ferramenta e encerrar com o resumo do que coletou. Exceção no worker SHALL virar resultado de erro daquela subtarefa, sem derrubar o turno nem as demais subtarefas.

#### Scenario: Orçamento limita chamadas
- **WHEN** o worker tenta chamar ferramentas além do orçamento configurado
- **THEN** nenhuma chamada excedente é executada e a subtarefa termina com o resumo do que já coletou

#### Scenario: Falha isolada de um worker
- **WHEN** um worker lança exceção durante sua execução
- **THEN** a subtarefa fica com status `error` e mensagem descritiva, as outras subtarefas continuam e a síntese é executada

#### Scenario: Resumo do worker
- **WHEN** um worker conclui dentro do orçamento
- **THEN** a subtarefa termina com status `complete` e um resumo textual usado pelas dependentes e pela síntese

### Requirement: Síntese final com citações e limitações

Ao final, o orquestrador SHALL compor uma resposta final em Markdown, no idioma da tarefa, baseada apenas nos resultados das subtarefas, citando os ids usados e listando em "Limitações" as subtarefas com erro. Se o modelo de síntese falhar, o orquestrador SHALL devolver um relatório determinístico concatenando os resultados. A resposta final SHALL ser a única mensagem adicionada ao histórico da thread e encerrar o turno.

#### Scenario: Relatório final citando subtarefas
- **WHEN** as subtarefas `t1` e `t2` concluem com sucesso
- **THEN** a resposta final é um relatório Markdown que referencia `t1` e `t2` e é gravada como mensagem do assistente no histórico da thread

#### Scenario: Falhas registradas nas limitações
- **WHEN** uma subtarefa termina com status `error`
- **THEN** a resposta final inclui uma seção "Limitações" citando a subtarefa e o motivo da falha

#### Scenario: Histórico limpo
- **WHEN** o turno orquestrado termina
- **THEN** o histórico da thread contém apenas a resposta final do assistente como acréscimo do turno; nenhum worker grava mensagens diretamente na conversa

#### Scenario: Falha na síntese usa relatório determinístico
- **WHEN** a chamada ao modelo de síntese lança exceção
- **THEN** o turno devolve um relatório montado a partir dos resumos das subtarefas e das limitações, sem erro não tratado

### Requirement: Progresso da orquestração observável

O orquestrador SHALL emitir eventos de progresso por subtarefa — `planned` ao validar o plano, `start` ao despachar, `complete` ou `error` ao encerrar — com id, papel, objetivo, dependências, status e preview truncado do resultado, na ordem de ocorrência. Os eventos SHALL ser entregues em streaming durante o turno e registrados no trace da thread.

#### Scenario: Eventos de subtarefa ao vivo
- **WHEN** um turno orquestrado executa o plano
- **THEN** eventos `subtask` chegam durante o turno: `planned` para cada subtarefa do plano, `start` ao despachar e `complete`/`error` ao encerrar cada uma

#### Scenario: Ordem e campos do evento
- **WHEN** uma subtarefa é despachada e concluída
- **THEN** os eventos trazem id, papel, objetivo, dependências e status correspondentes, com preview do resultado truncado no limite de preview

#### Scenario: Fallback também é observável
- **WHEN** o planejamento degrada para a subtarefa única `generalista`
- **THEN** os eventos `planned`, `start` e `complete`/`error` dessa subtarefa são emitidos normalmente
