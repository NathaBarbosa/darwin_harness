# Tasks

## 1. Imagem e configuração

- [x] 1.1 Criar `docker/sandbox.Dockerfile` (base `python:3.13-slim`, `numpy>=2.1,<3` + `pandas>=2.2,<3` com `--no-cache-dir`, usuário não-root `sandbox` uid 1000, `WORKDIR /workspace`, `PYTHONUNBUFFERED=1`) e `scripts/build_sandbox_image.py` (lê a tag de `SANDBOX_IMAGE` e roda `docker build`); verificação: `uv run python scripts/build_sandbox_image.py` conclui e `docker images` lista `darwin-sandbox:0.1.0`
- [x] 1.2 Atualizar `src/darwin/config.py` com as novas settings — `SANDBOX_IMAGE` (novo padrão `darwin-sandbox:0.1.0`), `SANDBOX_WORKSPACE_ROOT` (padrão `~/.darwin/workspaces`), `SANDBOX_MAX_TIMEOUT` (120), `SANDBOX_MAX_MEMORY_MB` (2048), `SANDBOX_TMPFS_SIZE` (`64m`) — e refletir em `.env.example`; verificação: `uv run python -c "from darwin.config import get_settings; s=get_settings(); print(s.sandbox_image, s.sandbox_max_timeout)"` imprime os padrões e overrides do `.env` são respeitados

## 2. Implementação da sandbox (`src/darwin/sandbox.py`)

- [x] 2.1 Verificação pré-execução da imagem (`docker image inspect`; ausente → erro com instrução de build, sem `docker run`) e novas flags de hardening no `_docker_command` (`--security-opt no-new-privileges=true`, `--cap-drop ALL`, `--tmpfs /tmp:rw,size=<SANDBOX_TMPFS_SIZE>`, código montado `:ro` em `/code`, `--workdir /workspace`, `python /code/main.py`); verificação: testes unitários com Docker mockado afirmam cada flag e o caminho do script
- [x] 2.2 Workspace por thread: resolver `thread_id` via `langgraph.config.ensure_config()` (fallback `None` em qualquer exceção), sanitizar (`[A-Za-z0-9._-]`, rejeitar vazio/`.`/`..` → efêmero), `mkdir -p` do diretório e montar `rw` em `/workspace`; sem thread context, tempdir `rw` efêmero; verificação: testes com `config={"configurable": {"thread_id": ...}}` cobrem persistência entre duas chamadas da mesma thread (arquivo gravado lido depois), isolamento entre threads, id malicioso sem escape do root e fallback efêmero
- [x] 2.3 Parâmetros opcionais `timeout_s` e `memory_mb` na tool, validados antes de executar (`timeout_s` 1..`SANDBOX_MAX_TIMEOUT`, `memory_mb` 64..`SANDBOX_MAX_MEMORY_MB`; fora da faixa → mensagem de erro com o teto, sem container); verificação: testes cobrem valor válido aplicado ao comando (`--memory <n>m`, timeout no `subprocess.run`), acima do teto e inválido (0/negativo) sem execução
- [x] 2.4 Manter inalterados o formato de saída (`[sandbox: ok]`/`[sandbox: falhou (exit code N)]`, stdout+stderr, truncamento em 20.000 com aviso), o nome `darwin-sandbox-<uuid>` e o `docker kill` no timeout; verificação: testes existentes de saída/truncamento/timeout passam sem mudança de asserções de formato

## 3. Documentação e smoke ao vivo

- [x] 3.1 Reescrever a seção Sandbox do `README.md`: build único da imagem, novas variáveis de ambiente, workspace por thread (local, isolamento, limpeza manual), parâmetros por chamada e a limitação de permissões uid em Linux nativo; verificação: cada comando documentado (`scripts/build_sandbox_image.py`, `uv run python scripts/smoke_sandbox.py`) executa como escrito
- [x] 3.2 Ampliar `scripts/smoke_sandbox.py` com os novos cenários ao vivo: `import numpy, pandas` OK, uid não-zero e capabilities vazias (`/proc/self/status`), tmpfs limitado, escrita em `/workspace`, persistência entre duas chamadas da mesma thread via `config={"configurable": {"thread_id": "smoke-..."}}`, `timeout_s` acima do teto rejeitado; verificação: execução real com Docker passa em todos os checks

## 4. Verificação de integração

- [x] 4.1 Suite completa: `uv run pytest -q` verde, smoke ao vivo verde, `openspec validate --all` verde e uma chamada de agente real (`uv run darwin --query "use run_python para calcular a média de [1,2,3,4] e salvar o resultado em media.txt; depois leia o arquivo"`) mostrando persistência via tool; verificação: todos os comandos citados passam na sequência

## Workflow follow-up

- Archive da mudança `robust-sandbox` após revisão do usuário (move os deltas para `openspec/specs/`, criando `sandbox-execucao` e removendo o requisito de `agente-base`).
- Confirmar após o archive: `openspec list --specs` mostra `agente-base` (7 requisitos) e `sandbox-execucao` (8 requisitos).