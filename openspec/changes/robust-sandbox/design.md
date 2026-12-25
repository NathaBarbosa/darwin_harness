# Design

## Context

A sandbox atual (`src/darwin/sandbox.py`) roda `python:3.13-slim` com `--network none`, `--read-only`, limites de CPU/memória/pids e timeout com `docker kill` (corrigido em `67b9d84`). O código é gravado num tempdir efêmero montado `:ro` em `/workspace`. A tool não conhece `thread_id` e a imagem não tem bibliotecas de dados. Ver proposal.md (Why) para motivação e `openspec/specs/agente-base/spec.md` para o comportamento atual extraído.

Restrições do ambiente: Windows + Docker Desktop (alvo primário do usuário), LangGraph 1.3 / langchain-core 1.9 já no projeto (sem novas dependências de runtime), modelo Qwen 4 via tool calling.

## Goals / Non-Goals

**Goals:**
- Sandbox com biblioteca de dados (numpy/pandas) via imagem própria reproduzível.
- Persistência de arquivos por conversa (`thread_id`) com isolamento entre threads.
- Endurecimento adicional do container (não-root, no-new-privileges, cap-drop ALL, tmpfs limitado).
- Permite ao modelo pedir mais tempo/memória por chamada, com tetos.
- Retrocompatibilidade: `run_python.invoke({"code": ...})` direto continua funcionando (workspace efêmero).

**Non-Goals:**
- GC/limpeza automática de workspaces antigos (mudança futura).
- Isolvimento de kernel forte (gVisor/Kata/Firecracker).
- Rede controlada no runtime (pip install via proxy/wheelhouse).
- Exposição de listing/leitura de workspace como tools próprias (domínio do copiloto decidirá depois).

## Decisions

### D1. Capability separada `sandbox-execucao`

O requisito "Sandbox de execução de Python" sai de `agente-base` (REMOVED com migração documentada) e vira capability própria com 8 requisitos. Alternativa considered: manter em `agente-base` e só adicionar requisitos — rejeitada porque a sandbox está deixando de ser "mais uma tool" e virou um subsistema com ciclo de vida próprio (imagem, workspaces, validação), e `agente-base` deve descrever a base ReAct, não infraestrutura de execução.

### D2. Imagem: `docker/sandbox.Dockerfile` + script de build

```
FROM python:3.13-slim
RUN pip install --no-cache-dir "numpy>=2.1,<3" "pandas>=2.2,<3"
RUN useradd -m -u 1000 sandbox
USER sandbox
WORKDIR /workspace
ENV PYTHONUNBUFFERED=1
```

- Tag default: `SANDBOX_IMAGE=darwin-sandbox:0.1.0` (casa com a versão do projeto). Alternativa `:latest` rejeitada: deriva de comportamento entre máquinas.
- `scripts/build_sandbox_image.py`: `docker build -t darwin-sandbox:<tag> docker/` com a tag lida das settings. Build é passo único e explícito (não implícito no runtime) porque build pode levar minutos e exige rede no host.
- Versões com faixa (não pin exato): numpy/pandas já suportam 3.13; faixa major evita quebra vinda de major release.
- **Verificação pré-execução**: `docker image inspect <imagem>` antes do `docker run`; ausente → mensagem com o comando de build. Alternativa (deixar o `docker run` falhar) rejeitada: o daemon tenta pull do hub e devolve erro confuso ("Unable to find image").

### D3. Resolução do `thread_id` dentro da tool

Usar `langgraph.config.ensure_config()` no corpo de `run_python`, lendo `configurable.thread_id`; envolver em `try/except Exception` → `None` (chamada direta, pytest, uso fora do grafo). O `ToolNode` propaga o config automaticamente, então funciona sem mudar `graph.py` nem o schema visível ao modelo.

Alternativas rejeitadas:
- Parâmetro explícito `thread_id` com `InjectedToolArg`: exige fiação extra e polui a assinatura; `ensure_config` é o caminho documentado do LangGraph.
- Passar `thread_id` via `AgentState`: ToolNode não expõe state arbitrário à tool sem custom node.

### D4. Workspace por thread: root no home, sanitização estrita

- Root: `SANDBOX_WORKSPACE_ROOT`, default `Path.home()/".darwin"/"workspaces"`. Default no home (e não no repo) porque sobrevive a mudanças de cwd e não suja o tree do projeto; override por ambiente atende quem quiser no repo.
- Sanitização: permitir apenas `[A-Za-z0-9._-]` (demais caracteres → `_`); rejeitar (fallback efêmero) se o resultado for vazio, `.` ou `..`, ou começar com `..` — `..` passa pelo filtro de caracteres, então a rejeição explícita é necessária para o cenário "identificador malicioso" da spec.
- Montagens: workspace `rw` em `/workspace` (criado no host com `mkdir -p`), código do script em tempdir `:ro` montado em `/code`, `--workdir /workspace`, execução `python /code/main.py`. Script fora do workspace mantém o diretório persistente limpo.
- Sem thread context: tempdir `rw` em `/workspace` (mesmo caminho de código, efêmero) — uma única via de montagem; o comportamento observable (nada persiste) é o da spec.

### D5. Hardening adicional (runtime flags)

- `--security-opt no-new-privileges=true` e `--cap-drop ALL`: Python/numpy/pandas não precisam de capabilities; elimina escalada via setuid e reduz superfície.
- Usuário não-root vem do `USER sandbox` (uid 1000) da imagem; não usar `--user` no runtime para não conflitar com imagens custom (`SANDBOX_IMAGE` override pode ser root — aceitável, documentado).
- tmpfs: `--tmpfs /tmp:rw,size=<SANDBOX_TMPFS_SIZE>` (default `64m`) — hoje o tmpfs não tem limite de tamanho e poderia preencher a RAM do host.
- Mantidas: `--network none`, `--read-only`, `--memory`, `--cpus`, `--pids-limit`, `--rm`, nome `darwin-sandbox-<uuid>` + `docker kill` no timeout.

### D6. Parâmetros por chamada: `timeout_s` e `memory_mb` opcionais

- Expostos ao modelo (schema da tool) com docstring curta — o modelo deve saber que pode pedir mais tempo em vez de falhar silenciosamente no teto.
- Validação **antes** de qualquer container: `timeout_s` inteiro em `1..SANDBOX_MAX_TIMEOUT` (default 120); `memory_mb` inteiro em `64..SANDBOX_MAX_MEMORY_MB` (default 2048). Fora da faixa → mensagem de erro com o teto (mesma filosofia das outras tools: erro amigável, nunca exceção no grafo).
- Efetivos: `timeout = timeout_s ?? SANDBOX_TIMEOUT`; `--memory <memory_mb>m ?? SANDBOX_MEMORY`.
- Alternativa rejeitada: parâmetros ocultos (injected) — o modelo precisaria deles visíveis para pedir ajuste; tetos já limitam abuso.

### D7. Formato de saída inalterado

`[sandbox: ok]` / `[sandbox: falhou (exit code N)]`, stdout+stderr combinados, truncamento em `MAX_OUTPUT_CHARS=20.000` com aviso. Nada na spec delta muda isso; mantém compatibilidade com testes e com o que o modelo já aprendeu a interpretar.

## Risks / Trade-offs

- [Imagem ~250MB e build de vários minutos na primeira vez] → build explícito via script + mensagem clara quando ausente; base slim e `--no-cache-dir`.
- [Workspaces acumulam no home sem GC] → fora de escopo (Non-Goals); documentação no README; mudança futura de limpeza por TTL.
- [uid 1000 no container vs. permissões no host] → Docker Desktop (Windows/macOS) lida com o shared mount; em Linux nativo o diretório pode precisar de `chown`. Risco aceito (alvo do projeto é Windows); mitigação documentada no README.
- [Workspace `rw` + código arbitrário = código pode apagar os próprios arquivos da thread] → aceitável: é o dados do próprio copiloto naquela conversa; isolamento entre threads permanece.
- [`--cap-drop ALL` + não-root podem quebrar libs que tentam algo exótico (ex.: mknod)] → numpy/pandas não usam; se aparecer, é bug de imagem e entra em mudança futura.
- [Mudança visível: `/workspace` era `:ro` efêmero, agora `rw` por thread] → intencional (é o objetivo); cenários da spec cobrem fallback efêmero sem contexto de thread.

## Migration Plan

1. Implementar código, Dockerfile e script de build (tasks.md).
2. Passo único do usuário: `uv run python scripts/build_sandbox_image.py` (uma vez por máquina).
3. `uv run pytest -q` (mocks) + `uv run python scripts/smoke_sandbox.py` (ao vivo, incluindo persistência em duas chamadas da mesma thread via `config={"configurable": {"thread_id": ...}}`).
4. Atualizar `.env.example` e README (novas variáveis, seção de sandbox reescrita).
5. Rollback: reverter o commit; ou, sem reverter código, `SANDBOX_IMAGE=python:3.13-slim` no `.env` restaura comportamento antigo (sem numpy/pandas/persistência), pois todas as novidades são opt-out via config ou exigem a imagem nova.

## Open Questions

- Política de GC de workspaces (TTL, tamanho máximo, comando de limpeza) — decidir quando o domínio do copiloto gerar volume real de arquivos.
- Se o copiloto vai precisar de tool de "listar arquivos do workspace" — decisão de domínio, não de sandbox.