# Proposal

## Why

O Darwin hoje só acessa arquivos de forma indireta: `run_terminal` (com aprovação por comando, saída não estruturada) e `run_python` (sandbox sem acesso ao host). Ferramentas de arquivos nativas — leitura paginada, escrita, edição, busca de nomes e de conteúdo — são a base de qualquer copiloto que trabalha sobre um repositório (parity com os tools de harnesses de código: read/write/edit/bash/find/grep/ls). Faltam 6 das 7 ferramentas do checklist; só `bash/shell` existe (`run_terminal`).

## What Changes

- **Nova capability `fs-host`**: seis tools nativas de arquivos no host em novo módulo `src/darwin/files.py`:
  - **Somente leitura (sem aprovação)**: `read_file(path, offset?, limit?)` com paginação por linhas; `list_dir(path?)`; `find_files(pattern, path?)` (glob por nome); `grep_files(pattern, path?)` (regex, `arquivo:linha`).
  - **Escrita (com aprovação humana, padrão `terminal-host`)**: `write_file(path, content)` (cria/substitui) e `edit_file(path, old_string, new_string, replace_all?)` (substituição exata) — pausam o grafo via `interrupt` com preview do arquivo/edição antes de executar.
- **Sandbox de caminhos**: todas as tools resolvem o caminho e só operam dentro das raízes permitidas (raiz do projeto + `SANDBOX_WORKSPACE_ROOT`); fora disso, erro amigável sem operação (proteção contra traversal, inclusive via `..` e symlinks).
- **Limites**: resultados de busca limitados (padrão 200), saída truncada em 20.000 chars (padrão das demais tools), leitura paginada, diretórios ignorados em buscas (`.git`, `.venv`, `node_modules`, `__pycache__`, etc.), detecção de binários.
- **`agente-base` ganha "Aprovação de escrita de arquivos no CLI"** (delta ADDED): o fluxo de aprovação existente passa a também tratar interrupts do tipo `file_approval` (imprime operação + caminho, y/n, retoma com `Command(resume=...)`).
- Registro em `TOOLS` (12 tools no total) e seção nova no README.

## Capabilities

### New Capabilities

- `fs-host`: tools nativas de arquivos no host para o Darwin — leitura paginada, listagem, busca de nomes/conteúdo (read-only, sem aprovação) e escrita/edição com aprovação humana, todas restritas às raízes permitidas com proteção de traversal.

### Modified Capabilities

- `agente-base`: adiciona o requisito "Aprovação de escrita de arquivos no CLI" (delta ADDED) — o loop de aprovação do CLI passa a reconhecer interrupts de escrita de arquivos. Nenhum requisito existente muda.

## Impact

- **Código**: novo `src/darwin/files.py`; `src/darwin/cli.py` (filtro de aprovação estendido); `src/darwin/tools.py` (registro); `src/darwin/config.py` (setting opcional `FILE_TOOLS_ROOT`).
- **Configuração**: `FILE_TOOLS_ROOT` (opcional; padrão: raiz do repositório inferida do pacote) — sem breaking change.
- **Dependências**: nenhuma (stdlib: `pathlib`, `fnmatch`/`glob`, `re`, `os`).
- **Segurança**: escrita/edição só após aprovação humana (mesmo padrão de `run_terminal`); leitura/busca read-only sem aprovação (mesma filosofia de `web-fetch`/`deep-research`); raízes restritas.
- **Fora de escopo**: auditoria de escrita em arquivo (futuro, analogamente ao `terminal_audit.log`), operações git, múltiplas raízes configuráveis por tool, file-watcher, tools de remoção/move de arquivos.