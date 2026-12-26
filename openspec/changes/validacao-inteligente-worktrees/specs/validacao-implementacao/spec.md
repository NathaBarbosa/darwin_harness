# Spec Delta

## Purpose

Validar uma implementação git (branch, tag ou commit) contra requisitos extraídos do OpenSpec ou do texto do usuário, usando git worktrees isolados, agentes de papéis definidos, verificações executáveis aprovadas por humano, juiz determinístico por requisito e relatório rastreável.

## ADDED Requirements

### Requirement: Alvo, base e fonte de requisitos resolvidos

A validação SHALL aceitar um pedido com referência de implementação (branch, tag ou commit), base opcional e fonte de requisitos (change/spec do OpenSpec ou texto da mensagem); resolver as referências git de forma determinística antes de criar worktree (rejeitando refs inválidas ou iniciadas por `-`) e usar base padrão configurável com fallback pelo branch padrão. Pedido sem alvo ou fonte resolvível SHALL encerrar o turno com mensagem explicativa, sem criar worktree nem executar nada.

#### Scenario: Alvo, base e fonte resolvidos
- **WHEN** o usuário pede para validar a branch `feature/x` contra a spec `openspec/specs/foo/spec.md`
- **THEN** o sistema resolve o commit da branch, a base (merge-base com a base informada ou padrão) e a fonte de requisitos antes de criar o worktree

#### Scenario: Referência inválida
- **WHEN** a referência de implementação não existe, não aponta para um commit ou começa com `-`
- **THEN** o turno termina com mensagem explicando o problema, nenhum worktree é criado e nenhum comando é executado

#### Scenario: Fonte sem requisitos reconhecíveis
- **WHEN** a fonte de requisitos não existe ou não contém requisitos reconhecíveis
- **THEN** o turno termina com mensagem explicativa e o worktree criado é removido

#### Scenario: Base padrão registrada
- **WHEN** o usuário informa apenas a implementação, sem base
- **THEN** a base é resolvida pela configuração/fallback do branch padrão do repositório e registrada no relatório

#### Scenario: Apenas código commitado é avaliado
- **WHEN** a árvore de trabalho principal tem alterações não commitadas
- **THEN** a validação avalia somente o commit resolvido e registra nas limitações que alterações não commitadas ficaram de fora

### Requirement: Worktree isolado e descartável

A validação SHALL criar um git worktree próprio por execução, em HEAD destacado (`--detach`) no commit exato da implementação, sob raiz gerenciada e sanitizada (`VALIDATION_WORKTREE_ROOT`), sem fazer checkout de branch nem alterar árvore de trabalho, índice ou branches do repositório principal. O worktree SHALL ser removido e os metadados podados ao final (sucesso, falha ou após retomada de aprovação), registrando em limitações se a remoção falhar.

#### Scenario: Working tree principal intacto
- **WHEN** uma validação inicia em repositório com alterações não commitadas na árvore principal
- **THEN** o worktree é criado em HEAD destacado no commit resolvido e a árvore principal permanece inalterada

#### Scenario: Remoção ao final
- **WHEN** a validação termina com sucesso, reprovação, erro ou após aprovação/recusa de checks
- **THEN** o worktree é removido e `git worktree prune` é executado

#### Scenario: Falha na remoção
- **WHEN** a remoção do worktree falha
- **THEN** o relatório conclui normalmente e lista o caminho retido nas limitações

#### Scenario: Execuções sem colisão
- **WHEN** duas validações rodam em threads diferentes
- **THEN** cada uma usa diretório próprio sob a raiz de worktrees, sem colisão

### Requirement: Requisitos atômicos e rastreáveis

A validação SHALL extrair requisitos como itens identificados (`R1..Rn`) com enunciado, fonte e critério de aceitação, com limite configurável. Fontes OpenSpec SHALL ser extraídas deterministicamente dos blocos `### Requirement:`; requisitos em texto livre SHALL ser interpretados pelo agente `requisitos` com validação estrita. Truncamento ou degradação na extração SHALL ser registrado nas limitações e impedir o veredito global `aprovado`.

#### Scenario: Requisitos OpenSpec extraídos
- **WHEN** a fonte é um change/spec do OpenSpec com blocos `### Requirement:`
- **THEN** cada bloco vira um requisito com id estável (`R1..Rn`), enunciado, fonte (arquivo e título) e critério derivado dos cenários

#### Scenario: Requisitos em texto livre
- **WHEN** a fonte são requisitos descritos na mensagem do usuário
- **THEN** o agente `requisitos` os normaliza em itens atômicos com ids únicos e o resultado é validado antes de prosseguir

#### Scenario: Extração degradada
- **WHEN** a saída do agente `requisitos` é inválida ou o modelo falha
- **THEN** a validação degrada para um único requisito com o texto original, registra a degradação nas limitações e não emite `aprovado`

#### Scenario: Limite de requisitos
- **WHEN** a fonte supera `VALIDATION_MAX_REQUIREMENTS`
- **THEN** apenas os primeiros itens são avaliados, o excedente é registrado nas limitações e o veredito global não pode ser `aprovado`

### Requirement: Papéis de validação com ferramentas restritas

O sistema SHALL manter papéis de validação (`requisitos`, `testador`, `inspetor`, `adversario`) com prompt próprio e allowlist de ferramentas somente leitura limitadas à raiz do worktree da execução. Chamadas fora da allowlist SHALL ser recusadas com erro devolvido ao modelo; nenhum papel SHALL receber ferramentas mutantes (`run_terminal`, `write_file`, `edit_file`) nem ferramentas de web/sandbox, e cada papel SHALL respeitar orçamento de chamadas de ferramenta.

#### Scenario: Leitura restrita ao worktree
- **WHEN** um papel de validação tenta ler um arquivo
- **THEN** a ferramenta resolve o caminho dentro do worktree da execução e rejeita caminhos absolutos ou com `..` que escapem da raiz

#### Scenario: Ferramenta fora da allowlist
- **WHEN** um papel pede uma ferramenta fora da sua allowlist (ex.: `run_terminal` para o `inspetor`)
- **THEN** a chamada não é executada e o modelo recebe erro descritivo

#### Scenario: Orçamento de ferramentas esgotado
- **WHEN** o orçamento de chamadas de ferramenta do papel se esgota
- **THEN** nenhuma chamada excedente roda e o papel conclui com o que já coletou

### Requirement: Evidência estática por requisito

O papel `inspetor` SHALL avaliar cada requisito contra o diff e o código do worktree, produzindo resultado estruturado (`supported`, `contradicted` ou `insufficient`) com citações `caminho:linha` válidas dentro do worktree e resumo. Citações inválidas SHALL ser descartadas; afirmação sem citação válida SHALL degradar para `insufficient`. A avaliação SHALL ser paralelizada até o limite configurável e a falha de um requisito SHALL ficar isolada sem derrubar os demais.

#### Scenario: Evidência citada
- **WHEN** o inspetor encontra a implementação do requisito
- **THEN** o resultado traz `supported` com ao menos uma citação `caminho:linha` existente no worktree

#### Scenario: Citação inválida descartada
- **WHEN** o inspetor indica `supported` ou `contradicted` sem citação válida
- **THEN** o resultado é tratado como `insufficient` com limitação registrada

#### Scenario: Falha isolada do inspetor
- **WHEN** o modelo do inspetor falha ou devolve JSON inválido para um requisito
- **THEN** apenas esse requisito fica sem evidência estática e os demais continuam

#### Scenario: Fan-out limitado
- **WHEN** há mais requisitos que o limite de paralelismo
- **THEN** os inspetores são despachados em rodadas sucessivas, sem repetição

### Requirement: Revisão adversarial independente

Após o inspetor, o papel `adversario` SHALL revisar cada requisito tentando refutar a conformidade, recebendo o requisito, as evidências do inspetor e o contexto do diff, e devolvendo `no_gap`, `gap` ou `uncertain` com citações e justificativa. Um `gap` SHALL só contar como evidência contrária se acompanhado de citação válida; caso contrário SHALL degradar para `uncertain`. Falha do adversário SHALL deixar o requisito sem confirmação adversarial, sem derrubar o turno.

#### Scenario: Lacuna identificada
- **WHEN** o adversário identifica uma lacuna real
- **THEN** devolve `gap` com citação `caminho:linha` válida e justificativa

#### Scenario: Nenhuma lacuna
- **WHEN** o adversário não encontra lacuna
- **THEN** devolve `no_gap` com resumo do que verificou

#### Scenario: Lacuna sem citação ou falha
- **WHEN** o adversário devolve `gap` sem citação válida ou falha
- **THEN** o requisito é tratado como não confirmado (`uncertain`/erro), nunca como `no_gap`

#### Scenario: Contexto repassado
- **WHEN** um requisito tem evidência do inspetor
- **THEN** o adversário recebe essa evidência como contexto antes de revisar

### Requirement: Verificações executáveis propostas e aprovadas por humano

O papel `testador` SHALL propor até o limite configurável comandos de verificação associados a ids de requisitos. Nenhum comando SHALL rodar sem aprovação humana explícita via `interrupt` (`validation_approval`) listando comandos, commit e base; uma decisão aprova ou recusa todos. Comandos recusados NÃO SHALL executar, e a execução SHALL rodar no worktree, com timeout que encerra a árvore de processos, ambiente sem segredos, saída truncada e auditoria.

#### Scenario: Gate de aprovação
- **WHEN** o testador propõe comandos válidos
- **THEN** o turno pausa com `validation_approval` contendo a lista exata de comandos, requisitos associados, commit e base, sem executar nada antes da decisão

#### Scenario: Comandos aprovados
- **WHEN** o usuário aprova
- **THEN** os comandos rodam em sequência no worktree e cada resultado registra status (`passed`/`failed`/`timeout`), código de saída e trecho de saída

#### Scenario: Comandos recusados
- **WHEN** o usuário recusa
- **THEN** nenhum comando roda, todos os checks ficam com status `rejected` e o turno continua para a avaliação estática

#### Scenario: Timeout de comando
- **WHEN** um comando excede o timeout configurado
- **THEN** sua árvore de processos é encerrada e o resultado é `timeout`

#### Scenario: Sem checks propostos
- **WHEN** o plano de checks é inválido/vazio ou a execução está desabilitada na configuração
- **THEN** a validação segue somente com evidência estática, sem pausa de aprovação

### Requirement: Veredito determinístico por requisito

Um juiz determinístico SHALL atribuir a cada requisito `conforme`, `nao_conforme` ou `inconclusivo` a partir exclusivamente das evidências registradas, sem participação de LLM: check vinculado com falha/timeout, contradição citada do inspetor ou `gap` citado do adversário implicam `nao_conforme`; `conforme` exige inspetor `supported` com citação válida, adversário `no_gap` e todos os checks vinculados aprovados; ausência, erro, incerteza ou check recusado implicam `inconclusivo`.

#### Scenario: Requisito conforme
- **WHEN** todas as condições de conformidade valem para um requisito
- **THEN** o veredito é `conforme` com citações e checks que o sustentam

#### Scenario: Requisito não conforme
- **WHEN** um check vinculado falha, estoura timeout, o inspetor contradiz com citação ou o adversário aponta `gap` com citação
- **THEN** o veredito é `nao_conforme` com o motivo

#### Scenario: Requisito inconclusivo
- **WHEN** falta resultado do inspetor ou do adversário, o adversário devolve `uncertain`, um check vinculado é recusado/erro ou não há citação válida
- **THEN** o veredito é `inconclusivo`

#### Scenario: Check aprovado isolado não basta
- **WHEN** um requisito tem apenas checks aprovados sem evidência estática `supported` do inspetor
- **THEN** o veredito é `inconclusivo`

### Requirement: Portão global e relatório rastreável

O veredito global SHALL ser `reprovado` se algum requisito for `nao_conforme`; `aprovado` somente se todos forem `conforme` e a extração for completa; caso contrário `inconclusivo`. O turno SHALL gerar um relatório Markdown determinístico com alvo/commit/base, veredito global, vereditos por requisito com evidências e checks, resultados dos checks e limitações, adicioná-lo como única mensagem do assistente e salvá-lo no workspace da thread.

#### Scenario: Aprovado
- **WHEN** todos os requisitos são `conforme` e a extração foi completa
- **THEN** o veredito global é `aprovado`

#### Scenario: Reprovado
- **WHEN** ao menos um requisito é `nao_conforme`
- **THEN** o veredito global é `reprovado`, mesmo que os demais sejam `conforme`

#### Scenario: Inconclusivo por incompletude ou incerteza
- **WHEN** não há `nao_conforme` mas existe requisito `inconclusivo`, truncamento ou degradação de extração
- **THEN** o veredito global é `inconclusivo`

#### Scenario: Relatório no histórico e no workspace
- **WHEN** a validação conclui em uma thread
- **THEN** o relatório completo é salvo no workspace da thread, a resposta é a única mensagem adicionada ao histórico e o relatório lista commits, vereditos, evidências e limitações

#### Scenario: Relatório sem novo julgamento
- **WHEN** o relatório é gerado
- **THEN** ele usa apenas os vereditos e evidências registrados, sem nova chamada de LLM para julgar ou resumir

### Requirement: Progresso da validação observável

A validação SHALL emitir eventos de progresso no stream custom (`type="validation"`) com estágio, status, papel e identificadores de requisito/check quando aplicável, com preview truncado; os eventos SHALL chegar em streaming durante o turno, ser expostos como evento SSE `validation` e registrados no trace da thread, preservando o formato dos eventos existentes.

#### Scenario: Eventos ao vivo
- **WHEN** a validação resolve alvo, extrai requisitos, planeja/executa checks, inspeciona, desafia e julga requisitos
- **THEN** eventos `validation` chegam durante o turno antes do `done`, na ordem de ocorrência

#### Scenario: Evento SSE e trace
- **WHEN** eventos `validation` são emitidos
- **THEN** o SSE os entrega como `event: validation` sem a chave `type`, e o trace da thread registra cada passo como tipo `validation`

#### Scenario: Retomada após aprovação
- **WHEN** o turno é retomado após aprovação/recusa de checks
- **THEN** os eventos seguintes chegam normalmente e o trace mantém a ordem
