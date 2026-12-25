# Tasks

## 1. Fundação: escopo e validação de caminhos

- [ ] 1.1 Criar `src/darwin/files.py` com os helpers de raízes e validação (D2): `FILE_TOOLS_ROOT` opcional no `config.py` + `.env.example` (comentado); `allowed_roots()` (raiz do projeto inferida do pacote com fallback para cwd, + `SANDBOX_WORKSPACE_ROOT`) e `resolve_in_scope(raw) -> Path | str` (resolve e valida; devolve mensagem de erro como str); verificação: testes unitários cobrindo caminho relativo válido, traversal (`../../...`) bloqueado, absoluto fora bloqueado, workspace permitido e symlink escapando bloqueado

## 2. Tools somente leitura

- [ ] 2.1 Implementar `read_file(path, offset=0, limit=500)` (D5): paginação por linha com numeração `n: conteúdo`, binário → erro explicativo, truncamento em 20k com aviso, fora do escopo → erro; verificação: testes com árvore em tmp (paginação, numeração, binário, escopo)
- [ ] 2.2 Implementar `list_dir(path=".")` e `find_files(pattern, path=".")` (glob recursivo de nome, `MAX_RESULTS=200` com aviso, `IGNORED_DIRS` podado); verificação: testes com árvore em tmp (ordem estável, tipos, padrão sem match, truncagem de limite, ignorados cortados)
- [ ] 2.3 Implementar `grep_files(pattern, path=".")` (regex por linha, `caminho:linha: trecho`, `MAX_RESULTS=200`, binários pulados, regex inválida → erro amigável); verificação: testes com árvore em tmp (match múltiplo, sem match, regex inválida, ignorados pulados, escopo)

## 3. Tools de escrita com aprovação

- [ ] 3.1 Implementar `write_file(path, content)` (D3/D6): valida escopo e semantics antes, `interrupt` com payload `file_approval` (operação, caminho relativo, preview tamanho+500 chars), aprova → mkdir de pais + gravação utf-8, recusa → mensagem `REJEITADO`; verificação: testes com `interrupt` patcheado (aprovação grava e informa caminho, recusa não grava, fora do escopo erro sem interrupt)
- [ ] 3.2 Implementar `edit_file(path, old_string, new_string, replace_all=False)`: contagem de ocorrências antes do interrupt (0 → erro; >1 sem replace_all → erro com contagem; senão interrupt com preview old/new truncados → substituição); verificação: testes cobrindo os três ramos + aprovação/recusa + arquivo intacto nos erros

## 4. CLI: aprovação de escrita de arquivos

- [ ] 4.1 Estender `run_turn`/`prompt_approval` em `src/darwin/cli.py` para o payload `file_approval` (D3): filtro de interrupts aceita `{"terminal_approval", "file_approval"}`; prompt imprime operação + caminho (+ preview resumido do edit) e mantém y/n com retomada `Command(resume=...)`; verificação: testes em `tests/test_cli_approval.py` com grafo fake emitindo interrupt de arquivo (aprovar, recusar, e o fluxo de terminal inalterado)

## 5. Registro e docs

- [ ] 5.1 Registrar as 6 tools em `TOOLS` (`src/darwin/tools.py`, 12 no total) e atualizar o teste de registro; verificação: `uv run pytest -q` verde e `uv run darwin --graph` imprime o grafo sem erro
- [ ] 5.2 Adicionar seção "Tools de arquivos" ao `README.md` (as 6 tools, raízes permitidas, aprovação para escrita, limites/ignoring) e atualizar a árvore de estrutura com `files.py`; verificação: comandos documentados (`uv run pytest -q`, e2e de 6.1) executam como escrito

## 6. Validação de integração

- [ ] 6.1 E2E ao vivo: `uv run darwin --no-reasoning --query "crie o arquivo teste_agent.md com uma saudação usando write_file; depois edite uma linha com edit_file e leia o arquivo com read_file"` com aprovação via pipe (`Write-Output y`); verificação: exit 0, arquivo criado/editido no projeto, remoção do teste depois; suite completa `uv run pytest -q` verde

## Workflow follow-up

- Archive da mudança `host-file-tools` após revisão (nova capability `fs-host` com 7 requisitos; `agente-base` ganha "Aprovação de escrita de arquivos no CLI", passando a 10 requisitos).