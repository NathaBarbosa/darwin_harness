# Design

## Context

O Darwin tem 6 tools (`calculator`, `run_python`, `run_terminal`, `web_search`, `web_fetch`, `deep_research`) em `src/darwin/`, com dois precedentes de segurança já especificados e arquivados: mutações no host exigem aprovação humana por comando (`terminal-host`, interrupt + `Command(resume=...)` + CLI em loop) e tools read-only não pausam (`web-fetch`, `deep-research`). Ver proposal.md (Why) para o checklist de gaps. Restrições: Python 3.13, LangGraph 1.3, sem novas dependências, Windows + Docker Desktop.

## Goals / Non-Goals

**Goals:**
- 6 tools nativas de arquivos (read/write/edit/find/grep/ls) com semantics de harness de código.
- Reutilizar o fluxo de aprovação já existente no CLI (generalizar o tipo de interrupt).
- Sandbox de caminhos robusto (traversal, symlinks, raízes explícitas).

**Non-Goals:**
- Auditoria de escrita em arquivo (analogamente a `terminal_audit.log`) — candidato a mudança futura.
- Operações git, remoção/move de arquivos, file-watcher, múltiplas raízes por tool, backup/undo de sobrescrita.

## Decisions

### D1. Módulo único `src/darwin/files.py`

As 6 tools vivem num módulo só (leitura + escrita), registradas em `TOOLS` (12 no total). Alternativa rejeitada: dividir em `files_read.py`/`files_write.py` — o código compartilhado (validação de escopo, truncamento, ignorados) é a maior parte; dois módulos duplicariam isso.

### D2. Raízes permitidas e validação de caminho

Raízes: **raiz do projeto** (setting opcional `FILE_TOOLS_ROOT`; padrão: raiz do repo inferida do location do pacote — `parents[2]` de `src/darwin/files.py` — com fallback para `Path.cwd()`) e **`SANDBOX_WORKSPACE_ROOT`** (sempre permitida, para o agente ler relatórios do `deep_research` etc.). Validação em todas as tools: `Path(raw).expanduser().resolve()` (resolve symlinks e `..`) e só então `is_relative_to(roots...)`; fora → mensagem `Erro: caminho fora do escopo permitido: <raw>`. A verificação acontece **após** resolve, então `..` e symlinks não escapam. O workspace efêmero (sem thread) não é raiz.

### D3. Aprovação de escrita com `interrupt` genérico

`write_file`/`edit_file` chamam `interrupt({"type": "file_approval", "operation": "write"|"edit", "path": <relativo às raízes>, "preview": ...})` antes de gravar; preview: write = tamanho + primeiros ~500 chars do conteúdo; edit = `old_string`/`new_string` truncados. O filtro em `cli.run_turn` passa a aceitar `type in {"terminal_approval", "file_approval"}` (uma mudança de uma linha no predicado) e `prompt_approval` imprime comando OU operação+caminho conforme o payload. Recusa → mensagem `REJEITADO` ao modelo (mesma filosofia do terminal). Validação de semantics (ex.: alvo não encontrado em `edit_file`) acontece **antes** do interrupt — erro sem pausar o grafo à toa.

### D4. Read-only sem aprovação

`read_file`, `list_dir`, `find_files`, `grep_files` não pausam o grafo — mesma filosofia de `web-fetch`/`deep-research` (leitura não modifica nada). Risco aceito: o modelo pode ler qualquer arquivo dentro das raízes sem o usuário ver; mitigado pelo escopo restrito (D2) e pelo tracing LangSmith.

### D5. Limites e filtros de busca

Constantes em `files.py`: `MAX_RESULTS = 200` (find/grep, com aviso de truncagem), `MAX_OUTPUT_CHARS = 20_000` (truncamento de saída, padrão do projeto), `READ_DEFAULT_LIMIT = 500` linhas (paginação `offset`/`limit`), `IGNORED_DIRS = {.git, .venv, venv, node_modules, __pycache__, .pytest_cache, .ruff_cache, dist, build, .langgraph_api}` (podado no walk de find/grep). Binário = `UnicodeDecodeError` ao decodificar utf-8 (read_file devolve erro explicativo; grep/pula). Numeração de linha no read no formato `n: conteúdo` (idêntico ao harness de referência).

### D6. Semantics de `edit_file`

Contagem de ocorrências de `old_string` no conteúdo lido: `0` → erro amigável (sem interrupt); `>1` e `replace_all=False` → erro com a contagem; `1` ou `replace_all=True` → interrupt de aprovação → substituição → escrita. Encoding utf-8 consistente entre leitura e escrita (preserva o resto do arquivo byte a byte).

### D7. Setting `FILE_TOOLS_ROOT`

Opcional via ambiente (`FILE_TOOLS_ROOT`), default `None` → inferência do D2. Adicionar ao `Settings` e ao `.env.example` (comentado). Não há breaking change: sem a setting, o comportamento padrão é a raiz do repo.

## Risks / Trade-offs

- [`write_file` sobrescreve sem backup] → aprovação com preview + mensagem clara; backup/undo é candidato a mudança futura (Non-Goals).
- [Fadiga de aprovação com muitas edições] → preview compacto (operação + caminho + diff resumido); usuário pode recusar em lote mentalmente; auditoria futura ajuda.
- [Walk em árvores grandes é lento] → `IGNORED_DIRS` + `MAX_RESULTS` limitam a saída; `.venv`/`node_modules` cortados na origem; risco aceito para uso pessoal.
- [Símlinks apontando para fora] → `resolve()` antes da checagem de raízes fecha o escape (verificado por teste).
- [Case-insensibilidade do Windows] → `resolve()` normaliza; caminhos relativos são comparados resolvidos, não textualmente.
- [Leitura sem aprovação expõe segredos do projeto ao modelo] → chaves ficam no `.env` (dentro da raiz!) — mitigação: `.env` entra em `IGNORED_DIRS`? Não (é arquivo); decisão: documentar que o `.env` do projeto é legível pelas tools read-only quando dentro da raiz (o modelo já tem a chave no processo de qualquer forma via LangSmith/NVIDIA). Aceitável; alternativa futura: deny-list de sensíveis.

## Migration Plan

1. Implementar `files.py`, setting, CLI (filtro de aprovação) e registro em `TOOLS`.
2. Sem passos operacionais obrigatórios (`FILE_TOOLS_ROOT` opcional).
3. Rollback: reverter o commit ou remover as 6 tools de `TOOLS` (restante intacto).

## Open Questions

- Nenhuma bloqueante. (Auditoria de escrita e backup/undo ficam para mudanças futuras se o uso justificar.)