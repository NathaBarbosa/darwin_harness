# sandbox-execucao Spec Delta

## MODIFIED Requirements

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