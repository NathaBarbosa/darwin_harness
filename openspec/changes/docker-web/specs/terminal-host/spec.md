# terminal-host Spec Delta

## MODIFIED Requirements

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