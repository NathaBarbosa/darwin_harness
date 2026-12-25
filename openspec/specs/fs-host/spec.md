# fs-host Specification

## Purpose

Tools nativas de arquivos no host para o Darwin: leitura paginada, listagem, busca de nomes e de conteúdo (read-only, sem aprovação) e escrita/edição com aprovação humana — todas restritas às raízes permitidas, com proteção contra path traversal e limites de resultado.

## Requirements

### Requirement: Escopo de caminhos permitido

Todas as tools de arquivos SHALL resolver o caminho informado (incluindo `..` e symlinks) e SHALL operar somente dentro das raízes permitidas: raiz do projeto e workspace de conversa (`SANDBOX_WORKSPACE_ROOT`). Caminhos fora das raízes SHALL devolver erro amigável sem executar operação alguma.

#### Scenario: Caminho relativo dentro do projeto
- **WHEN** uma tool recebe `src/darwin/files.py` (ou equivalente dentro do projeto)
- **THEN** a operação ocorre no arquivo correspondente

#### Scenario: Traversal bloqueado
- **WHEN** o caminho informado tenta sair das raízes (ex.: `../../etc/passwd` ou caminho absoluto fora)
- **THEN** a tool devolve erro informando que o caminho está fora do escopo permitido, sem ler/escrever nada

### Requirement: Leitura de arquivo paginada

A tool `read_file` SHALL ler arquivos de texto com paginação por linha (`offset` e `limit`, opcionais) e devolver o trecho com numeração de linha. Arquivos binários SHALL devolver erro explicativo; a saída SHALL ser truncada em 20.000 caracteres com aviso.

#### Scenario: Leitura com paginação
- **WHEN** `read_file` recebe um arquivo de texto com `offset`/`limit`
- **THEN** devolve apenas as linhas pedidas, numeradas

#### Scenario: Binário recusado
- **WHEN** o alvo é um arquivo binário (ex.: imagem)
- **THEN** a tool devolve erro explicativo de arquivo não textual

### Requirement: Listagem de diretório

A tool `list_dir` SHALL listar as entradas de um diretório (nome e tipo arquivo/diretório), em ordem estável, e devolver erro amigável para caminho inexistente ou que não é diretório.

#### Scenario: Diretório listado
- **WHEN** `list_dir` recebe um diretório válido dentro das raízes
- **THEN** devolve as entradas com nome e tipo

#### Scenario: Caminho inválido
- **WHEN** o caminho não existe ou é um arquivo
- **THEN** a tool devolve erro amigável sem exceção para o grafo

### Requirement: Busca de arquivos por padrão

A tool `find_files` SHALL buscar arquivos por padrão glob de nome dentro de um diretório (recursivo), limitado a `MAX_RESULTS` (200) correspondências com aviso quando truncado, ignorando diretórios de controle de versão, ambientes virtuais e caches.

#### Scenario: Padrão encontrado
- **WHEN** o padrão casa com arquivos existentes (ex.: `*.py`)
- **THEN** devolve os caminhos correspondentes (relativos à raiz), até o limite

#### Scenario: Limite de resultados
- **WHEN** o padrão casa com mais de 200 arquivos
- **THEN** devolve 200 e informa que houve truncagem

### Requirement: Busca de conteúdo por regex

A tool `grep_files` SHALL buscar um padrão regex no conteúdo de arquivos textuais dentro das raízes, devolvendo correspondências como `caminho:linha: trecho` (limitado a `MAX_RESULTS`, com aviso de truncagem), ignorando diretórios de controle de versão/ambientes/caches e arquivos binários.

#### Scenario: Regex com correspondências
- **WHEN** o padrão aparece em um ou mais arquivos
- **THEN** devolve as ocorrências com caminho, número da linha e trecho

#### Scenario: Nenhuma correspondência
- **WHEN** o padrão não aparece em lugar nenhum
- **THEN** devolve mensagem informando que nada foi encontrado (sem exceção)

### Requirement: Escrita de arquivo com aprovação

A tool `write_file` SHALL criar/substituir um arquivo de texto dentro das raízes permitidas, criando diretórios-pai quando necessário, e SHALL executar somente após aprovação humana via `interrupt` com preview (caminho e conteúdo); recusa SHALL devolver mensagem ao modelo sem gravar.

#### Scenario: Escrita aprovada
- **WHEN** o usuário aprova a escrita
- **THEN** o arquivo é gravado (criado ou substituído) e o resultado informa sucesso e caminho

#### Scenario: Escrita recusada
- **WHEN** o usuário recusa a escrita
- **THEN** nenhum arquivo é criado/alterado e o modelo recebe mensagem de recusa

### Requirement: Edição de arquivo com aprovação

A tool `edit_file` SHALL substituir `old_string` por `new_string` em um arquivo existente dentro das raízes, exigindo ocorrência única do texto alvo (a menos que `replace_all` seja verdadeiro), e SHALL executar somente após aprovação humana via `interrupt` com preview da edição; alvo não encontrado ou ocorrências múltiplas sem `replace_all` SHALL devolver erro amigável sem alterar o arquivo.

#### Scenario: Edição única aprovada
- **WHEN** `old_string` ocorre uma única vez e o usuário aprova
- **THEN** a substituição é aplicada e o resultado informa sucesso

#### Scenario: Ocorrências múltiplas sem replace_all
- **WHEN** `old_string` ocorre mais de uma vez e `replace_all` é falso
- **THEN** a tool devolve erro informando a contagem, sem alterar o arquivo

#### Scenario: Alvo não encontrado
- **WHEN** `old_string` não existe no arquivo
- **THEN** a tool devolve erro amigável, sem alterar o arquivo