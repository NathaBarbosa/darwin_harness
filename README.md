# Darwin

Copiloto pessoal implementado como agente **ReAct** com **LangGraph explícito** (`StateGraph` + `ToolNode`), usando o modelo **Qwen 4** via **NVIDIA** (`langchain-nvidia-ai-endpoints` / `ChatNVIDIA`) e tracing no **LangSmith**.

> O domínio (copiloto pessoal) ainda será detalhado; esta base já traz o ciclo ReAct completo, streaming com `reasoning_content` e tracing configurado.

## Estrutura

```
hardness_0.1/
├── .env.example                  # modelo de variáveis de ambiente
├── pyproject.toml                # projeto uv (dependências)
├── src/darwin/
│   ├── config.py                 # Settings lidas do ambiente / .env
│   ├── llm.py                    # build_llm() -> ChatNVIDIA (Qwen 4)
│   ├── state.py                  # AgentState (messages com add_messages)
│   ├── tools.py                  # ferramentas expostas ao agente (TOOLS)
│   ├── sandbox.py                # run_python: executa Python em container Docker isolado
│   ├── graph.py                  # build_graph(): grafo ReAct explícito
│   └── cli.py                    # terminal interativo + streaming
└── tests/
    ├── test_graph.py             # testes de fumaça offline (modelo roteirizado)
    └── test_sandbox.py           # testes da tool run_python (Docker mockado)
```

## Fluxo do grafo

```
START -> agent --(tem tool_calls?)--> tools -> agent -> ... -> END
             \--(não tem)-------------------------------> END
```

- **`agent`**: invoca o `ChatNVIDIA` com as ferramentas vinculadas (`bind_tools`) e prompt de sistema.
- **`tools`**: `ToolNode` executa as chamadas pedidas pelo modelo e devolve as observações.
- **`tools_condition`**: decide a rota (ferramenta ou fim).
- **Checkpointer**: `InMemorySaver`, histórico mantido por `thread_id`.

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

## Testes

```powershell
uv run pytest -q
```

Os testes usam um modelo roteirizado (sem rede) e verificam o ciclo ReAct (chamada de ferramenta → observação → resposta), a memória por `thread_id`, o streaming do CLI e a tool `run_python` (com Docker mockado).

## Próximos passos

1. Detalhar o escopo do copiloto pessoal e substituir/adicionar ferramentas em `src/darwin/tools.py` (basta incluir em `TOOLS`).
2. Ajustar o prompt de sistema em `config.py` (`DEFAULT_SYSTEM_PROMPT` ou `SYSTEM_PROMPT` no `.env`).
3. Se necessário, trocar o `InMemorySaver` por um checkpointer persistente (ex.: SQLite/Postgres).
