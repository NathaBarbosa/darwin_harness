# sandbox-execucao Specification

## Purpose

Define o comportamento da sandbox de execução de Python do Darwin: a tool `run_python` executa código arbitrário em container Docker isolado e endurecido, com imagem própria (numpy/pandas), workspace persistente por conversa e limites de recursos ajustáveis por chamada.

## Requirements

### Requirement: Execução de Python em container

A tool `run_python` SHALL executar código Python completo em um container Docker e devolver stdout+stderr combinados com status (`ok` quando o código de saída for zero, `falhou (exit code N)` caso contrário). A saída SHALL ser truncada em `MAX_OUTPUT_CHARS` (20.000) caracteres com aviso do tamanho total. O script enviado SHALL ser entregue somente leitura ao container (bind mount `:ro` no modo host; stream stdin no modo container, em que o workspace da thread é compartilhado por volume nomeado) e o diretório de trabalho SHALL ser o workspace aplicável.

#### Scenario: Execução bem-sucedida
- **WHEN** o código executa sem erros e imprime `391`
- **THEN** a tool devolve `[sandbox: ok]` seguido de `391`

#### Scenario: Execução com exceção
- **WHEN** o código levanta uma exceção não tratada
- **THEN** a tool devolve `[sandbox: falhou (exit code 1)]` com o traceback no stderr

#### Scenario: Saída grande
- **WHEN** a saída combinada excede 20.000 caracteres
- **THEN** a saída é cortada e um aviso informa o tamanho total

#### Scenario: Modo container (stdin + volume)
- **WHEN** a app roda em container com `SANDBOX_DATA_VOLUME` definido e o script é entregue via stdin
- **THEN** a execução funciona com o workspace da thread compartilhado pelo volume nomeado (arquivos persistem para a thread)

### Requirement: Timeout com encerramento real

Quando a execução exceder o timeout aplicável, o sistema SHALL interromper a execução e encerrar o container (o processo `docker run` não basta: o container SHALL ser morto via `docker kill`), devolvendo mensagem de erro informando o timeout. Containers mortos SHALL ser removidos pelo `--rm`.

#### Scenario: Timeout excedido
- **WHEN** o código dorme mais que o timeout aplicável
- **THEN** a tool devolve mensagem de erro de timeout e nenhum container da execução permanece rodando

### Requirement: Docker indisponível

Quando o Docker não estiver no PATH do sistema, a tool SHALL devolver mensagem de erro orientando instalar e iniciar o Docker, sem executar nada.

#### Scenario: Sem Docker no PATH
- **WHEN** o binário `docker` não é encontrado
- **THEN** a tool devolve mensagem de erro sobre o Docker ausente

### Requirement: Imagem da sandbox

O sistema SHALL usar por padrão uma imagem custom `darwin-sandbox`, construída a partir de Dockerfile versionado no repositório, baseada em `python:3.13-slim` com `numpy` e `pandas` instalados e usuário não-root. A imagem SHALL ser verificada localmente antes da execução: quando ausente, o sistema SHALL devolver erro com a instrução de build (sem tentar pull ou execução). `SANDBOX_IMAGE` SHALL permitir trocar a imagem.

#### Scenario: Imagem ausente
- **WHEN** a imagem configurada não existe localmente no Docker
- **THEN** a tool devolve erro informando o comando de build necessário, sem executar o código

#### Scenario: numpy e pandas disponíveis
- **WHEN** a imagem padrão está construída e o código importa `numpy` e `pandas`
- **THEN** a execução conclui com sucesso

#### Scenario: Imagem custom via ambiente
- **WHEN** `SANDBOX_IMAGE` aponta para outra imagem local existente
- **THEN** a execução usa essa imagem no lugar do padrão

### Requirement: Hardening do container

O container SHALL ser iniciado com: sem rede (`--network none`), filesystem raiz somente leitura com `/tmp` em tmpfs limitado (`SANDBOX_TMPFS_SIZE`, padrão 64m), usuário não-root, `no-new-privileges`, todas as capabilities descartadas (`--cap-drop ALL`) e limites de CPU, memória e pids (`SANDBOX_CPUS`, `SANDBOX_MEMORY`, `SANDBOX_PIDS_LIMIT`).

#### Scenario: Rede bloqueada
- **WHEN** o código tenta acessar a rede (ex.: `urllib.request.urlopen`)
- **THEN** a tentativa falha com erro de rede

#### Scenario: Filesystem raiz imutável
- **WHEN** o código tenta escrever fora de `/tmp` e do workspace
- **THEN** a escrita falha com erro de permissão/somente-leitura

#### Scenario: Usuário não-root e capabilities mínimas
- **WHEN** o código inspeciona seu próprio uid e as capabilities efetivas
- **THEN** o uid não é zero e as capabilities efetivas são vazias

### Requirement: Workspace persistente por conversa

Quando houver `thread_id` no contexto de execução, o sistema SHALL montar em `/workspace`, com leitura e escrita, um diretório dedicado por thread (`SANDBOX_WORKSPACE_ROOT/<thread_id>`, padrão `~/.darwin/workspaces`): arquivos SHALL persistir entre chamadas da mesma thread e SHALL ficar isolado entre threads. Sem contexto de thread (chamada direta, testes), o sistema SHALL usar workspace efêmero descartado ao fim da chamada.

#### Scenario: Persistência entre turnos
- **WHEN** na mesma thread o código grava `dados.csv` em uma chamada e o lê em outra
- **THEN** a segunda execução encontra o arquivo com o conteúdo gravado

#### Scenario: Isolamento entre threads
- **WHEN** a thread A grava um arquivo e a thread B lista o workspace
- **THEN** a thread B não vê o arquivo da thread A

#### Scenario: Sem contexto de thread
- **WHEN** a tool é invocada diretamente, sem `thread_id` no contexto
- **THEN** o workspace é efêmero e arquivos gravados não existem em chamadas seguintes

### Requirement: Sanitização do identificador de thread

O sistema SHALL sanitizar o `thread_id` antes de compor o caminho do workspace, permitindo apenas caracteres `[A-Za-z0-9._-]`; quando o resultado for vazio, `.` ou `..`, ou começar com `..`, SHALL usar o workspace efêmero. O diretório utilizado SHALL permanecer sempre dentro de `SANDBOX_WORKSPACE_ROOT`.

#### Scenario: Identificador malicioso
- **WHEN** o `thread_id` contém caracteres de caminho (`../`, `/`)
- **THEN** o diretório usado permanece dentro de `SANDBOX_WORKSPACE_ROOT`, sem escape de caminho

### Requirement: Limites de recursos por chamada

A tool SHALL aceitar parâmetros opcionais `timeout_s` (segundos) e `memory_mb` (megabytes) escolhidos pelo modelo. Valores SHALL ser validados antes da execução contra os tetos `SANDBOX_MAX_TIMEOUT` (padrão 120s) e `SANDBOX_MAX_MEMORY_MB` (padrão 2048MB): fora da faixa, a tool SHALL devolver erro sem executar. Sem os parâmetros, SHALL valer `SANDBOX_TIMEOUT` (padrão 30s) e `SANDBOX_MEMORY` (padrão 512m).

#### Scenario: Timeout maior dentro do teto
- **WHEN** o modelo passa `timeout_s=60` com teto de 120s
- **THEN** a execução usa 60s de timeout

#### Scenario: Valor acima do teto
- **WHEN** o modelo passa `timeout_s=9999` ou `memory_mb=99999`
- **THEN** a tool devolve erro informando o teto válido, sem executar o código

#### Scenario: Valor inválido
- **WHEN** o modelo passa `timeout_s=0` ou valor negativo
- **THEN** a tool devolve erro de validação, sem executar o código