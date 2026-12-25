# Proposal

## Why

A sandbox atual (`run_python` em `python:3.13-slim`) executa apenas stdlib, sem rede, sem persistência entre chamadas e com workspace descartável — insuficiente para o Darwin evoluir a um copiloto pessoal que precisa analisar dados (numpy/pandas), guardar arquivos ao longo da conversa e tolerar tarefas mais pesadas. Além disso, a validação ao vivo revelou fragilidades de robustez (isolamento parcialmente endurecido) que vale corrigir agora, antes de o domínio do copiloto ser implementado sobre esta tool.

## What Changes

- **Nova capability `sandbox-execucao`**: a sandbox passa a ser um domínio próprio, com requisitos completos de execução, imagem, hardening, workspace e limites (extraídos de `agente-base`).
- **Imagem custom `darwin-sandbox`**: Dockerfile no repositório (base `python:3.13-slim` + `numpy` + `pandas` + usuário não-root), script de build (`scripts/build_sandbox_image.py`) e verificação pré-execução com mensagem de orientação quando a imagem não existir localmente. **BREAKING**: o padrão de `SANDBOX_IMAGE` muda de `python:3.13-slim` para `darwin-sandbox:<tag>`; exige build único da imagem.
- **Workspace persistente por conversa**: cada `thread_id` ganha um diretório próprio no host montado read-write em `/workspace`; arquivos sobrevivem entre turnos da mesma conversa, com isolamento entre threads. Sem contexto de thread (chamada direta/testes), o comportamento permanece efêmero (fallback compatível). O código enviado passa a ser montado read-only em `/code` separadamente.
- **Hardening do container**: execução como usuário não-root, `--security-opt no-new-privileges`, `--cap-drop ALL`, tmpfs `/tmp` com limite de tamanho, além das restrições já existentes (sem rede, FS raiz read-only, limites de CPU/memória/pids, timeout com `docker kill`).
- **Limites de recursos por chamada**: parâmetros opcionais `timeout_s` e `memory_mb` na tool, com tetos configuráveis (`SANDBOX_MAX_TIMEOUT`, padrão 120s; `SANDBOX_MAX_MEMORY_MB`, padrão 2048MB) validados antes da execução.
- **Remoção de `agente-base` → "Sandbox de execução de Python"**: o requisito sai da spec `agente-base` e é reescrito e ampliado na nova capability (movência, sem perda de comportamento).

## Capabilities

### New Capabilities

- `sandbox-execucao`: comportamento completo da sandbox de execução de Python do Darwin — semântica da tool `run_python` (saída, status, truncamento, timeout), imagem custom com numpy/pandas e build, hardening do container, workspace persistente por `thread_id` com fallback efêmero, e limites de recursos por chamada com tetos.

### Modified Capabilities

- `agente-base`: o requisito "Sandbox de execução de Python" é **removido** (movido para `sandbox-execucao`, coberto integralmente lá). Nenhuma outra mudança de comportamento na base.

## Impact

- **Código**: `src/darwin/sandbox.py` (reescrita parcial), `src/darwin/config.py` (novas settings: `SANDBOX_IMAGE` com novo padrão, `SANDBOX_WORKSPACE_ROOT`, `SANDBOX_MAX_TIMEOUT`, `SANDBOX_MAX_MEMORY_MB`, `SANDBOX_TMPFS_SIZE`), `src/darwin/tools.py` (novo schema da tool com parâmetros opcionais).
- **Novos arquivos**: `docker/sandbox.Dockerfile`, `scripts/build_sandbox_image.py`.
- **API da tool**: `run_python(code, timeout_s?, memory_mb?)` — aditivo/retrocompatível; `thread_id` resolvido via contexto do LangGraph (não exposto ao modelo).
- **Documentação/config**: `README.md` (seção Sandbox), `.env.example` (novas variáveis).
- **Testes**: `tests/test_sandbox.py` (docker mockado: flags de hardening, mounts, workspace por thread, fallback, tetos) e `scripts/smoke_sandbox.py` ampliado (validação ao vivo incluindo persistência entre duas chamadas da mesma thread).
- **Sistemas externos**: Docker Desktop (build de imagem ~250MB, primeira execução); sem novas dependências Python no runtime do projeto.
- **Fora de escopo**: coleta/limpeza automática de workspaces antigos, execução paralela de múltiplos containers, rede controlada no runtime, runtimes de isolamento mais fortes (gVisor/Kata), suporte a Linux com permissões uid fora do Docker Desktop (limitação registrada no design).