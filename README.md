# Darwin

[![CI](https://github.com/NathaBarbosa/darwin_harness/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/NathaBarbosa/darwin_harness/actions/workflows/ci.yml)
[![CD](https://github.com/NathaBarbosa/darwin_harness/actions/workflows/cd.yml/badge.svg?branch=main)](https://github.com/NathaBarbosa/darwin_harness/actions/workflows/cd.yml)

Copiloto pessoal implementado como agente **ReAct** com **LangGraph explícito** (`StateGraph` + `ToolNode`), usando o modelo **Qwen 4** via **NVIDIA** (`langchain-nvidia-ai-endpoints` / `ChatNVIDIA`) e tracing no **LangSmith**.

> O domínio (copiloto pessoal) ainda será detalhado; esta base já traz o ciclo ReAct completo, streaming com `reasoning_content` e tracing configurado.

## Estrutura

```
hardness_0.1/
├── .env.example                  # modelo de variáveis de ambiente
├── pyproject.toml                # projeto uv (dependências)
├── Dockerfile                    # imagem multi-stage da app web (node → python)
├── compose.yaml                  # darwin-web: 127.0.0.1:8000 + volumes + docker socket
├── .github/                      # CI (ci.yml), CD no GHCR (cd.yml), Dependabot e template de PR
├── LICENSE                       # licença MIT
├── src/darwin/
│   ├── config.py                 # Settings lidas do ambiente / .env
│   ├── llm.py                    # build_llm() -> ChatNVIDIA (Qwen 4)
│   ├── state.py                  # AgentState (messages com add_messages)
│   ├── tools.py                  # ferramentas expostas ao agente (TOOLS)
│   ├── sandbox.py                # run_python: executa Python em container Docker isolado
│   ├── terminal.py               # run_terminal: terminal no host com aprovação humana
│   ├── webfetch.py               # web_search / web_fetch: web somente leitura (SSRF-safe)
│   ├── research.py               # deep_research: subgrafo iterativo de pesquisa profunda
│   ├── orchestrator.py           # orquestração multiagente: planner → supervisor (Send) → worker → síntese
│   ├── worktrees.py              # git worktrees descartáveis: resolução de refs, criação, diff e remoção
│   ├── validation.py             # validação inteligente: papéis, gate de checks, juiz determinístico e relatório
│   ├── router.py                 # roteamento automático (triagem semântica LLM)
│   ├── workspaces.py             # helpers de workspace por thread (sandbox/research)
│   ├── files.py                  # read/write/edit/find/grep/ls: tools de arquivos com escopo
│   ├── graph.py                  # build_graph(): grafo ReAct explícito
│   ├── cli.py                    # terminal interativo + streaming + aprovação
│   └── server.py                 # darwin-web: FastAPI (SSE + aprovação HITL)
└── tests/
    ├── test_graph.py             # testes de fumaça offline (modelo roteirizado)
    ├── test_sandbox.py           # testes da tool run_python (Docker mockado)
    ├── test_terminal.py          # testes do run_terminal (aprovação, timeout, auditoria)
    ├── test_webfetch.py          # testes das tools de web (urllib mockado)
    ├── test_research.py          # testes do subgrafo/tool deep_research (modelo roteirizado)
    ├── test_orchestrator.py      # testes do subgrafo orquestrador (plano, workers, síntese, eventos)
    ├── test_worktrees.py         # testes do gestor de worktrees (refs, base, diff, remoção)
    ├── test_validation.py        # testes do subgrafo de validação (papéis, gate, juiz, relatório, fluxo completo)
    ├── test_router.py            # testes do roteador automático (triagem semântica, atalho trivial, fallback)
    ├── test_files.py             # testes das tools de arquivos (escopo, paginação, aprovação)
    ├── test_server.py            # testes da API web (SSE, aprovação HITL, trace, validação)
    ├── test_cli_approval.py      # testes do fluxo de aprovação no CLI (terminal, arquivos e validação)
├── web/                          # frontend (Vite + React 19 + TS + HeroUI v3; build → dist servido pelo FastAPI)
└── openspec/                     # specs e mudanças (workflow OpenSpec)
```

## Fluxo do grafo

```
START -> router --(triagem: deep_research)--> deep_research_run -> END
          ├──(triagem: orchestrator)--> orchestrator_run -> END
          ├──(triagem: validation)--> validation_run -> END
          └──(triagem: agent / fallback)--> agent --(tem tool_calls?)--> tools -> agent -> ... -> END
                          \--(não tem)----------------------------------> END
```

- **`router`**: triagem semântica LLM da última mensagem do usuário (necessidade e viabilidade da orquestração; atalho sem LLM só para vazio/conversa trivial) e grava a rota e o motivo no estado; qualquer falha → `agent` (fallback seguro).
- **`agent`**: invoca o `ChatNVIDIA` com as ferramentas vinculadas (`bind_tools`) e prompt de sistema.
- **`tools`**: `ToolNode` executa as chamadas pedidas pelo modelo e devolve as observações.
- **`deep_research_run`**: subgrafo de pesquisa roteado pelo registro `SUBGRAPH_REGISTRY` — responde o turno com o relatório.
- **`orchestrator_run`**: subgrafo orquestrador roteado pelo registro `SUBGRAPH_REGISTRY` — planeja subtarefas, executa workers em paralelo e responde o turno com a síntese.
- **`validation_run`**: subgrafo de validação em worktrees roteado pelo registro `SUBGRAPH_REGISTRY` — pode pausar no gate `validation_approval` e responde o turno com o relatório determinístico.
- **`tools_condition`**: decide a rota (ferramenta ou fim).
- **Checkpointer**: `InMemorySaver`, histórico mantido por `thread_id`.

## Router

O nó `router` na entrada do grafo decide a rota para subgrafos registrados (`SUBGRAPH_REGISTRY` em `src/darwin/graph.py` — `deep_research`, `orchestrator` e `validation`) ou para o agente ReAct (`agent`) por **triagem semântica LLM** — sem depender apenas de palavras-chave:

- **Atalho sem LLM**: mensagens vazias ou conversa trivial curta (`oi`, `obrigado`, `ok`, `bom dia!`…) vão direto ao agente ReAct — **zero chamadas LLM extras**;
- **Triagem LLM estruturada**: qualquer outra mensagem (curta ou longa, mesmo sem palavras-chave) passa por uma chamada curta que devolve `{"route", "reason"}`, avaliando **necessidade** (ganho real de decompor em ≥2 subtarefas com papéis distintos, com paralelismo/dependências), **viabilidade** (todas as ações cabem nas ferramentas somente leitura do catálogo `AGENT_SPECS`) e **validação** (pedido de validar/verificar/auditar uma implementação git — branch, tag ou commit identificável — contra requisitos em spec/change OpenSpec do repositório ou descritos na própria mensagem). Tarefas que exigem terminal ou escrita/edição de arquivos → `agent` (ferramentas mutantes exigem aprovação humana e ficam no agente ReAct); revisão genérica de código sem alvo/fonte identificável → `agent`; pesquisa profunda com fontes → `deep_research`; tarefa composta → `orchestrator`; validação de implementação git → `validation` (pode pausar para aprovação de checks); dúvida ou tarefa simples → `agent`;
- **Fallback seguro**: qualquer falha, JSON inválido, resposta não reconhecida ou rota não registrada → agente ReAct (o turno nunca morre por causa do roteamento). No fallback textual sem JSON válido, a ordem é pesquisa → orquestração → validação (`validation`, `validacao`, `validação`, `validar`, `audit`, `auditoria`) → `agent`; sinônimos aceitos em `_ROUTE_SYNONYMS` incluem `validate`, `verify`, `auditoria`, `revisão`, `conferir`;
- **Observabilidade**: o evento `step` do router no trace/stream carrega a rota (`route`) e, quando houver, o motivo curto da triagem (`reason`, truncado em 200 chars); `GET /api/graph` mostra `router` + nós de subgrafo;
- **Sem cap de tokens na triagem**: o Qwen4 é raciocinante — teto baixo de tokens é consumido pelo thinking e a resposta vem vazia (descoberto no e2e).

Adicionar um subgrafo novo = uma entrada no `SUBGRAPH_REGISTRY` (a lógica de roteamento não muda). A tool `deep_research` permanece disponível no registro de tools para uso em laço pelo agente. As rotas `orchestrator` e `validation` estão detalhadas em [Orquestração multiagente](#orquestração-multiagente) e [Validação de implementação em worktrees](#validação-de-implementação-em-worktrees).

## Configuração

Requer [uv](https://docs.astral.sh/uv/) e Python 3.13.

```powershell
uv sync
Copy-Item .env.example .env
# edite .env com NVIDIA_API_KEY e LANGSMITH_API_KEY
```

Variáveis principais (`.env`):

| Variável | Descrição |
| --- | --- |
| `NVIDIA_API_KEY` | chave da NVIDIA (`nvapi-...`) |
| `MODEL_NAME` | padrão `qwen/qwen4-35b-a3b` |
| `MODEL_TEMPERATURE` | padrão `0.5` |
| `MODEL_TOP_P` | padrão `1` |
| `MODEL_MAX_COMPLETION_TOKENS` | padrão `1024` |
| `MODEL_ENABLE_THINKING` | `true` envia `chat_template_kwargs={"enable_thinking": true}` |
| `LANGSMITH_TRACING` | `true` para enviar traces |
| `LANGSMITH_API_KEY` | chave do LangSmith |
| `LANGSMITH_ENDPOINT` | `https://aws.api.smith.langchain.com` |
| `LANGSMITH_AGENT_ID` | `harnss` |
| `LANGSMITH_AGENT_ENVIRONMENT` | `local` (ou `development`/`staging`/`production`) |
| `ORCHESTRATOR_MAX_SUBTASKS` | máximo de subtarefas aceitas no plano (padrão `6`; acima disso → fallback `generalista`) |
| `ORCHESTRATOR_MAX_PARALLEL` | subtarefas despachadas em paralelo por rodada (padrão `3`) |
| `ORCHESTRATOR_MAX_TOOL_CALLS` | orçamento de chamadas de ferramenta por worker (padrão `6`) |
| `VALIDATION_WORKTREE_ROOT` | raiz dos worktrees descartáveis (padrão `~/.darwin/worktrees`; fora do working tree do repo) |
| `VALIDATION_DEFAULT_BASE` | base sugerida para o diff quando o usuário não informa (padrão `origin/develop`, com fallback por branch padrão/`impl^`) |
| `VALIDATION_MAX_REQUIREMENTS` | máximo de requisitos avaliados (padrão `12`; excedente vira limitação) |
| `VALIDATION_MAX_PARALLEL` | máximo de inspetores/adversários em paralelo por rodada (padrão `3`) |
| `VALIDATION_MAX_TOOL_CALLS` | orçamento de ferramentas por papel de validação (padrão `6`) |
| `VALIDATION_MAX_CHECKS` | máximo de comandos de verificação propostos pelo testador (padrão `5`) |
| `VALIDATION_COMMAND_TIMEOUT` | timeout por comando de verificação em segundos (padrão `120`) |
| `VALIDATION_EXECUTE_CHECKS` | `false` desliga a fase de verificações executáveis (só validação estática) |
| `VALIDATION_MAX_DIFF_CHARS` | máximo de caracteres do diff incluído no contexto (padrão `20000`) |

> Em workspace do LangSmith baseado em agentes, **não** defina `LANGSMITH_PROJECT`/`LANGCHAIN_PROJECT` junto com `LANGSMITH_AGENT_ID` — o SDK rejeita a combinação.

## Uso

```powershell
# modo interativo (thread nova a cada execução)
uv run darwin

# continuar uma conversa específica
uv run darwin --thread-id minha-thread

# pergunta única
uv run darwin --query "Quanto é 17 * 23?"

# sem imprimir o raciocínio (reasoning_content)
uv run darwin --no-reasoning
```

O CLI imprime o `reasoning_content` em tom esmaecido (quando `enable_thinking=true`) e a resposta em seguida, ambos em streaming.

## Tracing (LangSmith)

O tracing do LangGraph/LangChain é automático assim que `LANGSMITH_TRACING=true` e as chaves estão no ambiente. Cada execução:

- usa `run_name="darwin"` no run raiz;
- envia `metadata.thread_id` (mesmo valor do `thread_id` do checkpointer) em todos os runs;
- envia `tags` (`darwin`, ambiente) e metadados estáveis (`app`, `model`, `environment`);
- encerra com `wait_for_all_tracers()` + `Client().flush()` para não perder os últimos traces ao sair.

## Sandbox (run_python)

A tool `run_python` (`src/darwin/sandbox.py`) executa código Python arbitrário gerado pelo agente em um **container Docker isolado e endurecido**, com **numpy** e **pandas** disponíveis.

### Imagem (build único por máquina)

A imagem padrão é `darwin-sandbox:0.1.0`, definida em `docker/sandbox.Dockerfile`. Construa uma vez:

```powershell
uv run python scripts/build_sandbox_image.py
```

Sem a imagem, a tool devolve erro com esse comando em vez de executar o código. `SANDBOX_IMAGE` permite usar outra imagem (ex.: `python:3.13-slim`, sem numpy/pandas).

### Restrições do container

| Restrição | Implementação |
| --- | --- |
| Sem rede | `--network none` |
| Filesystem raiz imutável | `--read-only` + tmpfs `/tmp` com limite de tamanho |
| Limites de recursos | `--memory 512m --cpus 1 --pids-limit 256` |
| Usuário não-root | `USER sandbox` (uid 1000) na imagem |
| Escalada de privilégios | `--security-opt no-new-privileges=true` + `--cap-drop ALL` |
| Tempo máximo | `SANDBOX_TIMEOUT` (padrão 30s; ao exceder, `docker kill` encerra o container) |
| Código imutável | script montado em `/code:ro`, executado a partir de `/workspace` |

### Workspace persistente por conversa

Quando a conversa possui `thread_id` (CLI/grafo), arquivos gravados em `/workspace` **persistem entre chamadas da mesma conversa** em `SANDBOX_WORKSPACE_ROOT/<thread_id>` (padrão `~/.darwin/workspaces/`), com isolamento entre threads. Chamadas sem contexto de thread (uso direto, testes) usam workspace efêmero, descartado ao fim.

> A limpeza é manual: apague `~/.darwin/workspaces/` quando quiser (o agente recria os diretórios sob demanda). Em Linux nativo o uid 1000 do container pode exigir ajuste de propriedade (`chown`) do diretório; no Docker Desktop (Windows/macOS) funciona sem ajuste.

### Parâmetros por chamada

O modelo pode pedir opcionalmente `timeout_s` (segundos, teto `SANDBOX_MAX_TIMEOUT`, padrão 120) e `memory_mb` (megabytes, teto `SANDBOX_MAX_MEMORY_MB`, padrão 2048). Valores fora da faixa devolvem erro sem executar o código.

### Configuração (`.env`)

Requisito: Docker em execução (`docker info` deve responder).

```ini
SANDBOX_IMAGE=darwin-sandbox:0.1.0
SANDBOX_TIMEOUT=30
SANDBOX_MEMORY=512m
SANDBOX_CPUS=1
SANDBOX_PIDS_LIMIT=256
#SANDBOX_WORKSPACE_ROOT=
SANDBOX_MAX_TIMEOUT=120
SANDBOX_MAX_MEMORY_MB=2048
SANDBOX_TMPFS_SIZE=64m
```

Validação ao vivo de todos os cenários acima: `uv run python scripts/smoke_sandbox.py` (sai com código 1 se algum check falhar).

## Terminal e web

Além da sandbox, o Darwin tem tools para o host e a web (registradas em `TOOLS`):

| Tool | O que faz | Aprovação |
| --- | --- | --- |
| `run_terminal(command)` | Comandos de shell no host (instalar pacotes/skills, manipular arquivos) | **y/n por comando**: o grafo pausa (`interrupt`) e o CLI pergunta antes de executar |
| `web_search(query, max_results?)` | Busca via DuckDuckGo HTML (sem API key) | não requer (read-only) |
| `web_fetch(url)` | Leitura de página com extração de texto HTML→texto | não requer (read-only) |

Proteções do `run_terminal`: timeout `TERMINAL_TIMEOUT` (padrão 60s, encerra a **árvore** de processos), saída truncada em 20k caracteres, variáveis de ambiente com `API_KEY`/`TOKEN`/`SECRET`/`PASSWORD` não são passadas ao processo filho e cada decisão (aprovado/rejeitado + resultado) vai para o log de auditoria `TERMINAL_AUDIT_LOG` (padrão `~/.darwin/terminal_audit.log`, JSON lines).

> No Windows os comandos rodam em `cmd.exe` (use `dir` em vez de `ls`, etc.). Recusar a aprovação — ou não haver stdin — significa que nada é executado.

`web_fetch`/`web_search` bloqueiam endereços locais/privados/link-local (proteção SSRF, validada em cada redirect) e truncam o texto em `WEB_FETCH_MAX_CHARS` (padrão 30000).

Configuração (`.env`):

```ini
TERMINAL_TIMEOUT=60
#TERMINAL_AUDIT_LOG=
WEB_FETCH_MAX_CHARS=30000
```

## Deep research

A tool `deep_research(task)` faz **pesquisa agêntica** em um subgrafo: planeja consultas, busca com `web_search`, lê páginas com `web_fetch` dentro do orçamento de `RESEARCH_MAX_TOOL_CALLS` chamadas (padrão 12) e sintetiza um **relatório Markdown com fontes numeradas** (Resumo / Achados / Fontes, com Limitações quando houver falhas).

- O relatório volta inline no resultado da tool (truncado em 20k chars) e, **em conversa com `thread_id`**, o arquivo completo é salvo no workspace da thread (`relatorio-*.md`).
- O subgrafo só tem as tools de web: a pesquisa **nunca pausa para aprovação** e o estado intermediário não vaza para a conversa.
- Falhas web (CAPTCHA, timeouts) não derrubam o research: o relatório é gerado com o coletado e as limitações anotadas; se nada for coletado, devolve mensagem amigável.
- Um research leva **minutos** (várias chamadas de LLM) e não imprime progresso no CLI.

## Orquestração multiagente

A rota `orchestrator` (`src/darwin/orchestrator.py`) atende tarefas compostas — pedidos que combinam áreas ou etapas e se beneficiam de subtarefas executadas por múltiplos agentes. Exemplo: *"avalie se vale mais a pena o plano A ou o B: levante os preços atuais, calcule o custo em 12 meses e compare com o orçamento do projeto"*. A rota é decidida pela **triagem semântica LLM** do `router`: só vai para cá quando a tarefa se decompõe em ≥2 subtarefas úteis com papéis diferentes (ex.: pesquisador para dados atuais na web + analista para cálculo/leitura de arquivos, com paralelismo/dependências) e todas as ações cabem nas ferramentas somente leitura; tarefas que exigem terminal/escrita/edição, simples ou duvidosas seguem no agente ReAct.

Topologia do subgrafo (`build_orchestrator_graph`):

```
START -> planner -> supervisor --(Send por subtarefa pronta)--> worker --┐
                       ↑                                                │
                       └────────────────────────────────────────────────┘
                       └──(nada pronto)--> synthesize -> END
```

- **`planner`**: decompõe a tarefa em subtarefas (`id`, `role`, `objective`, `depends_on`) com validação estrita — JSON válido, ids `^[a-z0-9][a-z0-9_-]{0,15}$` únicos, papel existente, dependências existentes e sem ciclo, no máximo `ORCHESTRATOR_MAX_SUBTASKS` (6). Qualquer violação ou falha do modelo → fallback de uma única subtarefa `generalista` com a tarefa original.
- **`supervisor`/despacho**: aresta condicional devolve `Send` para as subtarefas prontas (dependências já em estado terminal) até `ORCHESTRATOR_MAX_PARALLEL` (3) por rodada; workers independentes rodam em paralelo de verdade, e o resultado de cada dependência (inclusive erros) é passado como contexto aos dependentes.
- **`worker`**: agente ReAct limitado às ferramentas do seu papel e a `ORCHESTRATOR_MAX_TOOL_CALLS` (6) chamadas. Nome fora da allowlist vira observação de erro (nunca executa); exceção de ferramenta vira observação; orçamento esgotado força um resumo final sem ferramentas; exceção do worker fica isolada como `status="error"` daquela subtarefa, sem derrubar o turno. Resumo truncado em 8000 chars.
- **`synthesize`**: compõe a resposta final em Markdown citando as subtarefas usadas pelo id (`[t1]`) e inclui `## Limitações` quando houver erro ou subtarefa sem resultado. Se o modelo falhar ou responder vazio, gera um relatório determinístico com o que houver. Só essa `AIMessage` final entra no histórico da conversa.

| Papel | Ferramentas permitidas | Foco |
| --- | --- | --- |
| `pesquisador` | `web_search`, `web_fetch` | pesquisa na web e achados com URLs |
| `analista` | `calculator`, `run_python`, `read_file`, `list_dir`, `find_files`, `grep_files` | cálculos, Python em sandbox e leitura do projeto |
| `generalista` | união das somente leitura acima | tarefa genérica e fallback do plano |

**Segurança (HITL preservado)**: nenhum papel expõe ferramentas mutantes com aprovação (`run_terminal`, `write_file`, `edit_file`) — workers em paralelo nunca pausam em `interrupt`; mutações continuam exclusivas do agente ReAct com aprovação humana.

**Observável**:

- SSE `subtask` com `{id, role, objective, depends_on, status, preview}` e `status` em `planned` → `start` → `complete` | `error` (`preview` truncado em 500 chars); o trace da thread registra cada um como `{"type": "subtask", ...}`.
- A UI atualiza a linha da subtarefa na timeline ao vivo (upsert por `id`) e mostra os passos `subtask` no painel **Execução** (papel, id, status, objetivo e preview expansível).
- Tokens e passos internos dos workers não vazam para a conversa; o turno termina com um evento `done` contendo o relatório.

**Fora de escopo nesta mudança**: ferramentas mutantes com aprovação dentro de workers paralelos (exigirá executor serial), checkpointer durável para orquestração, dossiê da orquestração em arquivo, UI dedicada de planejamento e streaming token a token dos workers.

## Validação de implementação em worktrees

A rota `validation` (`src/darwin/validation.py`, `src/darwin/worktrees.py`) atende pedidos para **validar/verificar/auditar uma implementação git** (branch, tag ou commit identificável) contra requisitos em uma spec/change do OpenSpec no repositório ou descritos na própria mensagem. Exemplo: *"valide a branch feature/x contra a change foo"*. Revisão genérica de código sem alvo/fonte identificável continua no agente ReAct; o pedido pode pausar para aprovação de verificações executáveis.

**Entrada e worktree**:

- O nó `intake` extrai o pedido estruturado (`implementation_ref`, `base_ref`, `requirements_source`) e resolve deterministicamente as refs git e a fonte **antes** de criar qualquer worktree; ref inválida/iniciada por `-`, fonte inexistente ou pedido não reconhecido encerra o turno com mensagem explicativa, sem worktree e sem executar nada.
- A base padrão configurável (`VALIDATION_DEFAULT_BASE`, padrão `origin/develop`) cai em `develop` → `origin/main` → `main` → commit pai (`impl^`) e é registrada no relatório.
- Worktree próprio por execução em HEAD **destacado** (`git worktree add --detach`) no commit exato, sob `VALIDATION_WORKTREE_ROOT` (não pode ficar dentro do working tree do repo). A árvore principal, branches e índice não são alterados; só o código commitado é avaliado (alterações não commitadas ficam registradas nas limitações).
- Ao final — sucesso, reprovação, erro ou retomada após aprovação/recusa — o worktree é removido com `git worktree remove --force` + `git worktree prune`; se a remoção falhar, o caminho retido vira limitação no relatório.

**Papéis e ferramentas** (`VALIDATION_ROLES`) — todos com allowlist somente leitura fechada sobre o worktree (`make_scoped_read_tools`: `read_file`, `list_dir`, `find_files`, `grep_files`), orçamento `VALIDATION_MAX_TOOL_CALLS` e nenhuma ferramenta mutante, web ou sandbox:

| Papel | Responsabilidade |
| --- | --- |
| `requisitos` | normaliza requisitos de texto livre em itens atômicos (`R1..Rn`), validados estritamente; fontes OpenSpec usam parser determinístico de blocos `### Requirement:`/`#### Scenario:` |
| `testador` | lê manifestos/configs do worktree e propõe até `VALIDATION_MAX_CHECKS` comandos de verificação vinculados a requisitos |
| `inspetor` | avalia cada requisito contra diff/código do worktree e devolve `supported`/`contradicted`/`insufficient` com citações `caminho:linha` válidas |
| `adversario` | após o inspetor, tenta refutar cada requisito devolvendo `no_gap`/`gap`/`uncertain` (um `gap` só vale com citação válida) |

Requisições de tool fora da allowlist viram erro devolvido ao modelo; orçamento esgotado força resumo sem ferramentas; falha de um requisito/agente fica isolada sem derrubar os demais. Truncamento de requisitos, extração degradada ou citações inválidas viram limitações e impedem o veredito global `aprovado`.

**Gate de aprovação e execução de verificações**:

- Se o testador propõe checks, o grafo pausa em um único `interrupt` `validation_approval` com `commit`, `base` e `commands` (`{id, command, requirements, rationale}`); **uma decisão** (modal na web ou prompt `s/n` no CLI) aprova ou recusa todos os comandos. Sem checks (ou `VALIDATION_EXECUTE_CHECKS=false`), a pausa é pulada.
- Aprovados: os comandos rodam em sequência com `cwd` no worktree via `execute_command` (`src/darwin/terminal.py`), timeout `VALIDATION_COMMAND_TIMEOUT` com kill da árvore de processos, ambiente filho sem `API_KEY`/`TOKEN`/`SECRET`/`PASSWORD`, saída truncada em 20 000 chars e auditoria JSON lines em `TERMINAL_AUDIT_LOG` com `surface="validation"` e `run_id`.
- Recusados: nada é executado; todos os checks ficam `rejected` e a validação segue para a análise estática.
- Resultado por check: `passed` (exit 0) / `failed` (exit ≠ 0) / `timeout` / `rejected`.

**Juiz determinístico e relatório**:

- O nó `judge` (sem LLM) classifica cada requisito como `conforme`, `nao_conforme` ou `inconclusivo`: check vinculado com `failed`/`timeout`, inspetor `contradicted` com citação ou adversário `gap` com citação → `nao_conforme`; `conforme` exige inspetor `complete`/`supported` com evidência citada **e** adversário `complete`/`no_gap` **e** todos os checks vinculados `passed`; ausência/erro/incerteza/check recusado → `inconclusivo`.
- Veredito global: `reprovado` se houver qualquer `nao_conforme`; `aprovado` somente se todos forem `conforme` e a extração for completa (`incomplete == False`); caso contrário `inconclusivo`.
- O relatório Markdown determinístico (`# Relatório de validação`, `## Resultado`, `## Requisitos`, `## Verificações`, `## Limitações`) é salvo no workspace da thread como `validacao-<slug>-<run_id>.md`, truncado inline em 20 000 chars com ponteiro para o arquivo, e é a única `AIMessage` adicionada ao histórico do turno.

**Observabilidade**: eventos custom `{"type": "validation", "stage", "status", "role?", "requirement_id?", "check_id?", "verdict?", "outcome?", "detail?", "counts?"}` (estágios `target`, `worktree`, `requirements`, `checks`, `check`, `inspect`, `challenge`, `verdict`, `cleanup`, `report`; `detail` truncado em 500 chars, sem ambiente nem caminhos absolutos do home). O servidor consome o grafo com `subgraphs=True` e reemite apenas esses eventos como SSE `validation` (sem a chave `type`) e no trace da thread; a UI mostra uma linha de progresso por estágio/requisito/check na timeline e no painel **Execução**.

**Fora de escopo**: implementar/corrigir/commitar/mergear/pushar a implementação validada, buscar branches/PRs remotas, isolar em container Docker/rede (mitigação = worktree descartável + aprovação explícita + limites), aplicar specs OpenSpec ou loop conversacional de esclarecimento.

Configuração (`.env`):

```ini
#VALIDATION_WORKTREE_ROOT=
VALIDATION_DEFAULT_BASE=origin/develop
VALIDATION_MAX_REQUIREMENTS=12
VALIDATION_MAX_PARALLEL=3
VALIDATION_MAX_TOOL_CALLS=6
VALIDATION_MAX_CHECKS=5
VALIDATION_COMMAND_TIMEOUT=120
VALIDATION_EXECUTE_CHECKS=true
VALIDATION_MAX_DIFF_CHARS=20000
```

## Tools de arquivos

Seis tools nativas para arquivos no host (`src/darwin/files.py`), com escopo restrito à **raiz do projeto** e ao **workspace de conversas** (`FILE_TOOLS_ROOT` opcional; fora do escopo — inclusive `..` e symlinks — erro amigável sem operação):

| Tool | Função | Aprovação |
| --- | --- | --- |
| `read_file(path, offset?, limit?)` | Leitura de texto paginada, linhas numeradas | não requer (read-only) |
| `list_dir(path?)` | Listagem de diretório (nome e tipo) | não requer (read-only) |
| `find_files(pattern, path?)` | Busca recursiva por glob de nome | não requer (read-only) |
| `grep_files(pattern, path?)` | Busca de conteúdo por regex (`caminho:linha: trecho`) | não requer (read-only) |
| `write_file(path, content)` | Criar/substituir arquivo inteiro | **y/n** (com preview) |
| `edit_file(path, old_string, new_string, replace_all?)` | Substituição exata (ocorrência única, salvo `replace_all`) | **y/n** (com preview) |

Limites: 200 resultados nas buscas (com aviso de truncagem), saída truncada em 20.000 chars, `.git`/`.venv`/`node_modules`/caches ignorados nas buscas, binários recusados. A aprovação de escrita/edição usa o mesmo fluxo do `run_terminal` no CLI.

## Web

Interface web do Darwin: **FastAPI** (`src/darwin/server.py`) + frontend **HeroUI v3** (React 19/TS/Vite) em `web/`.

```powershell
.\agent.ps1 web        # ou: make web — serve http://127.0.0.1:8000
```

Bind em `127.0.0.1` (porta `DARWIN_WEB_PORT`, padrão 8000), sem auth — uso local single-user. Threads são efêmeras (InMemorySaver morre com o servidor).

**API** (docs interativos em `/docs`):

| Endpoint | Função |
| --- | --- |
| `POST /api/threads` · `GET /api/threads` | criar / listar threads |
| `GET /api/threads/{id}/messages` | histórico + `pending_approval` |
| `GET /api/threads/{id}/trace` | trace da thread (passos de nós/tools/subtarefas/validação/aprovações, log acotado) |
| `GET /api/graph` | estrutura do grafo (nós/arestas, condicionais marcadas; inclui `validation_run`) |
| `POST /api/threads/{id}/messages` | chat em **SSE** (`token`, `reasoning`, `tool`, `subtask`, `validation`, `step`, `approval`, `done`, `error`) |
| `POST /api/threads/{id}/approval` | retomar turno HITL (`{"approved": bool}`); 409 sem pendência |
| `/` | frontend buildado (`web/dist`, quando existir) |

Aprovações HITL (terminal, escrita/edição de arquivos e verificações da validação) abrem **modal com preview** na UI — para `validation_approval` o modal mostra título próprio, commit, base e cada comando com requisitos/justificativa em uma única decisão aprovar/recusar; ao recarregar a thread, pendências são reabertas via `pending_approval`.

**Painéis** (abas): **Conversa** (chat com streaming), **Grafo** (visualização SVG própria do grafo do agente — arestas condicionais tracejadas, nó ativo destacado ao vivo) e **Execução** (linha do tempo de passos com previews expansíveis de argumentos/resultados das tools, subtarefas do orquestrador e estágios `validation` da validação — papel/id, status e detalhe expansível).

A observabilidade é **autônoma**: grafo, eventos ao vivo e trace por thread saem do próprio Darwin — o LangSmith segue opcional (`LANGSMITH_TRACING`), não é mais necessário para ver o que o agente está fazendo.

**Tema e layout — harness OpenCode Desktop**: a interface adota o design system do OpenCode Desktop (tema oficial "oc-2", extraído de `packages/desktop/apps/desktop/assets/theme.json` do repositório `anomalyco/opencode`): fundo carvão `#161616`, camadas `#242424`–`#5c5c5c`, acento **azul `#3b5cf6`** (texto `#a2bcff`), raios 10/6px e container de sessão de 744px. Tipografia empacotada localmente (sem CDN): **Inter** (UI) + **OpenMono** (ids, tools, previews) em `web/public/fonts/` com licenças. Estrutura tipo harness: **sidebar** de conversas (ativa destacada com barra de acento), **topbar** com switcher segmentado (Conversa/Grafo/Execução), **timeline de transcript** centralada — durante o turno, partes em ordem (raciocínio colapsável, tool rows com status/preview expansível, linhas de subtarefa do orquestrador com papel, dot de status e preview expansível, texto em streaming) — e **composer** fixo na base. Tudo em blocos únicos de variáveis CSS (`--oc-*` + semânticas HeroUI) em `web/src/index.css`, dark por `class="dark" data-theme="dark"` no `<html>` (trocar de tema = trocar o bloco). Acabamentos: scrollbar fina, seleção/foco com o acento, scroll contido por painel e `prefers-reduced-motion`.

**Dev do frontend** (hot reload; requer `web` ativo em outro terminal):

```powershell
cd web
npm install    # primeira vez
npm run dev    # http://localhost:5173 (proxy /api → 8000)
```

Build de produção: `cd web; npm run build` — o FastAPI serve `web/dist` automaticamente quando existir.

## Docker

A app web roda em container: imagem **multi-stage** (Node builda `web/dist`; runtime Python com `uv`, `docker-ce-cli`, `git`/`curl`) e compose publicando **apenas em `127.0.0.1:8000`** (inalcançável na LAN).

```powershell
docker compose up -d --build   # sobe (http://127.0.0.1:8000)
docker compose logs -f         # logs
docker compose down            # derruba (dados persistem no volume `darwin-data`)
```

**Volumes**: o repositório é montado em `/repo` (`FILE_TOOLS_ROOT` — file tools e terminal operam no repo real); dados persistentes no volume `darwin-data` (`/data`: workspaces de conversa + `terminal_audit.log`); o docker socket permite que a sandbox `run_python` use o daemon da máquina (**docker-out-of-docker** — neste modo o código vai por stdin e o workspace por volume nomeado).

**Limites** (por design): o container roda como root (o socket docker exige; o boundary é o container, em máquina pessoal); `run_terminal` no container opera no ambiente do container (repo em `/repo` rw; instalações de sistema são efêmeras — persiste o que estiver em `/data`); conflito de porta se a web do host (`agent.ps1 web`) e o container rodarem juntos — um ou outro; o **CLI no host permanece inalterado**.

> O volume `darwin-data` tem nome explícito no compose (`name:`) porque o sandbox o monta por nome fora do compose (sem o prefixo de projeto).

## Testes

```powershell
uv run ruff check .
uv run pytest -q
```

Os testes usam um modelo roteirizado (sem rede) e verificam o ciclo ReAct (chamada de ferramenta → observação → resposta), a memória por `thread_id`, o streaming do CLI, a tool `run_python` (com Docker mockado), o orquestrador multiagente (validação do plano, despacho paralelo com `Send` e dependências, allowlist/orçamento dos workers, síntese com fallback e eventos `subtask`) e a validação em worktrees (gestor de worktrees em repo temporário, papéis com escopo/orçamento, gate `validation_approval` aprovado/recusado, check com timeout/ambiente sem segredos/auditoria, inspetor/adversario com citações validadas, juiz determinístico, relatório e eventos SSE/trace).

## Repositório, CI e CD

- **Fluxo de branches**: `feature/*` → PR (squash) → `develop` → PR (merge commit) → `main` → deploy; `hotfix/*` → PR → `main` → PR → `develop`. `develop` é a branch padrão.
- **CI** (`.github/workflows/ci.yml`): em PRs para `develop`/`main`, valida que PRs para `main` vêm de `develop` ou `hotfix/*` e roda `ruff check`, `pytest`, lint e build do frontend e build da imagem Docker (sem push) no job `ci` (check obrigatório).
- **CD** (`.github/workflows/cd.yml`): a cada push em `main`, publica a imagem `ghcr.io/nathabarbosa/darwin_harness` (tags `latest` e `sha-<commit>`) no GitHub Container Registry via `GITHUB_TOKEN` e environment `production`. O deploy no servidor é um passo separado, conforme o ambiente de execução.
- **Proteção**: rulesets em `develop` e `main` exigem PR, check `ci` verde, conversas resolvidas e bloqueiam force push/exclusão; `develop` só aceita squash e `main` só aceita merge commit. Aprovações obrigatórias: `0` (mantenedor solo) — mude para `1` quando houver mais alguém no time.
- **Qualidade**: Dependabot semanal (uv, npm, GitHub Actions e Docker), secret scanning com push protection, Dependabot alerts/security updates e CodeQL default setup.
- **Commits**: `feat:`, `fix:`, `docs:`, `chore:`… e releases marcadas com tags `vX.Y.Z`.

## Próximos passos

1. Detalhar o escopo do copiloto pessoal e substituir/adicionar ferramentas em `src/darwin/tools.py` (basta incluir em `TOOLS`).
2. Ajustar o prompt de sistema em `config.py` (`DEFAULT_SYSTEM_PROMPT` ou `SYSTEM_PROMPT` no `.env`).
3. Se necessário, trocar o `InMemorySaver` por um checkpointer persistente (ex.: SQLite/Postgres).
