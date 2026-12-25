# agente-base Spec Delta

## ADDED Requirements

### Requirement: Saída Unicode segura

O sistema SHALL configurar stdout/stderr da CLI para UTF-8 com substituição de caracteres não representáveis antes de imprimir a resposta em streaming; streams sem suporte a essa configuração SHALL ser tolerados sem erro. Respostas do modelo contendo caracteres fora do code page do console (ex.: cp1252 no Windows) SHALL ser impressas ou substituídas sem encerrar o processo com `UnicodeEncodeError`.

#### Scenario: Resposta com emoji em console limitado
- **WHEN** a resposta do modelo contém caractere fora do code page do console (ex.: `✅`) e a saída está redirecionada para um pipe
- **THEN** o CLI imprime o texto (com substituição quando não representável) e encerra com código de saída 0, sem `UnicodeEncodeError`

#### Scenario: Stream sem suporte a reconfigure
- **WHEN** stdout/stderr não expõe `reconfigure` (contexto embarcado)
- **THEN** a configuração de encoding é ignorada sem erro e o CLI continua funcionando