# terminal-host Specification

## Purpose

Execução de comandos de shell no host pelo Darwin com aprovação humana por comando: a tool `run_terminal` permite instalar pacotes/skills e operar o sistema, pausando o grafo para confirmação do usuário antes de cada comando, com timeout, higiene de ambiente e auditoria.

## Requirements

### Requirement: Execução de comandos no host

A tool `run_terminal` SHALL executar um comando de shell no host — ou, em implantação containerizada, no ambiente de execução do servidor (o container) — via subprocess (diretório de trabalho: cwd do processo) e devolver stdout+stderr combinados com status (`ok` quando o código de saída for zero, `falhou (exit code N)` caso contrário). A saída SHALL ser truncada em 20.000 caracteres com aviso do tamanho total.

#### Scenario: Comando bem-sucedido
- **WHEN** o usuário aprova um comando que lista arquivos e imprime os nomes
- **THEN** a tool devolve `[terminal: ok]` seguido da saída

#### Scenario: Comando com falha
- **WHEN** o comando aprovado termina com código de saída não zero
- **THEN** a tool devolve `[terminal: falhou (exit code N)]` com o stderr

#### Scenario: Saída grande
- **WHEN** a saída combinada excede 20.000 caracteres
- **THEN** a saída é cortada e um aviso informa o tamanho total

#### Scenario: Comando em implantação containerizada
- **WHEN** a app roda em container (compose) e o usuário aprova um comando
- **THEN** o comando é executado no ambiente do container, com o repositório montado disponível em `FILE_TOOLS_ROOT` (`/repo`)

### Requirement: Aprovação humana por comando

Antes de executar, o sistema SHALL pausar o grafo via `interrupt` exibindo o comando completo; o comando SHALL ser executado somente quando o usuário aprovar a retomada, e SHALL devolver ao modelo mensagem informando a recusa (sem executar) quando for rejeitado. Cada comando SHALL exigir aprovação própria.

#### Scenario: Comando aprovado
- **WHEN** o grafo pausa com `interrupt` e a retomada traz aprovação
- **THEN** o comando é executado e sua saída devolvida ao modelo

#### Scenario: Comando rejeitado
- **WHEN** o grafo pausa com `interrupt` e a retomada traz recusa
- **THEN** nenhum comando é executado e o modelo recebe mensagem de recusa

### Requirement: Timeout com encerramento da árvore de processos

Quando o comando exceder `TERMINAL_TIMEOUT` (padrão 60s), o sistema SHALL encerrar a árvore de processos do comando (`taskkill /T /F` no Windows; `killpg` em POSIX) e devolver mensagem de erro informando o timeout.

#### Scenario: Comando excede o timeout
- **WHEN** o comando aprovado dorme mais que `TERMINAL_TIMEOUT`
- **THEN** a tool devolve mensagem de erro de timeout e nenhum processo do comando permanece vivo

### Requirement: Higiene de ambiente do processo filho

O ambiente do processo filho SHALL herdar as variáveis do processo exceto aquelas cujo nome indique segredo (contendo `API_KEY`, `TOKEN`, `SECRET` ou `PASSWORD`), reduzindo a superfície de exfiltração por comandos gerados pelo modelo.

#### Scenario: Segredos não vazam para o comando
- **WHEN** o processo tem `NVIDIA_API_KEY` no ambiente e o comando aprovado imprime as variáveis de ambiente
- **THEN** a chave da NVIDIA não aparece na saída

### Requirement: Registro de auditoria de comandos

Cada chamada de `run_terminal` SHALL acrescentar uma linha JSON ao arquivo de auditoria (padrão `~/.darwin/terminal_audit.log`, sobrescrevível via `TERMINAL_AUDIT_LOG`) com carimbo de tempo, comando, decisão (aprovado/rejeitado) e resultado (código de saída, timeout ou recusa). Falha ao gravar a auditoria SHALL não impedir a execução.

#### Scenario: Execução aprovada é registrada
- **WHEN** um comando é aprovado e executado
- **THEN** o arquivo de auditoria ganha uma linha JSON com comando, decisão "aprovado" e código de saída

#### Scenario: Recusa é registrada
- **WHEN** um comando é rejeitado pelo usuário
- **THEN** o arquivo de auditoria ganha uma linha JSON com decisão "rejeitado"