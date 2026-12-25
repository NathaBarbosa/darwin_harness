# Agente Base Darwin Specification

## Purpose

Darwin é um copiloto pessoal construído sobre uma base de agente **ReAct** em LangGraph. Esta spec descreve o comportamento atual da base: ciclo ReAct (`agent` ⇄ `tools`), modelo de linguagem via NVIDIA (Qwen 4), memória de conversa por `thread_id`, registro de ferramentas (calculadora e `run_python` em sandbox Docker), CLI interativo com streaming de raciocínio e observabilidade no LangSmith. O domínio do copiloto (ferramentas e prompt específicos) ainda será definido em mudanças futuras.

## Requirements

### Requirement: Ciclo ReAct

O sistema SHALL executar um grafo ReAct explícito (`StateGraph` + `ToolNode`) com roteamento automático: `START → router`; o nó `router` SHALL encaminhar a tarefa ao subgrafo registrado adequado ou ao `agent` (fallback seguro); a partir de `agent`, a aresta condicional SHALL rotear para `tools` quando a última mensagem possuir `tool_calls`, e para `END` caso contrário; o nó `tools` SHALL executar as chamadas pedidas e rotear de volta para `agent` com as observações.

#### Scenario: Modelo pede uma ferramenta
- **WHEN** o nó `agent` produz uma mensagem com `tool_calls`
- **THEN** o grafo roteia para `tools`, executa cada chamada via `ToolNode` e retorna ao nó `agent` com as mensagens de observação

#### Scenario: Resposta final
- **WHEN** o nó `agent` produz uma mensagem sem `tool_calls`
- **THEN** o grafo transiciona para `END` e a última mensagem do estado é a resposta ao usuário

#### Scenario: Tarefa roteada para subgrafo
- **WHEN** o `router` classifica a tarefa como pertencente a um subgrafo registrado (ex.: deep research)
- **THEN** o grafo executa o subgrafo e transiciona para `END` com o resultado do subgrafo como resposta do turno

### Requirement: Prompt de sistema

O sistema SHALL injetar uma `SystemMessage` no início da conversa quando a mensagem do agente for invocada, usando o prompt definido em `SYSTEM_PROMPT` (ambiente) ou o prompt padrão; se a primeira mensagem do estado já for de sistema, o sistema SHALL preservá-la sem duplicação.

#### Scenario: Prompt padrão
- **WHEN** `SYSTEM_PROMPT` não está definido no ambiente
- **THEN** o agente usa o prompt padrão (assistente prestativo e direto, responde no idioma do usuário)

#### Scenario: Prompt personalizado
- **WHEN** `SYSTEM_PROMPT` está definido no `.env`
- **THEN** o agente usa o prompt do ambiente em vez do padrão

### Requirement: Modelo de linguagem

O sistema SHALL criar o modelo via `ChatNVIDIA` (provedor NVIDIA NIM), configurado por ambiente: `MODEL_NAME` (padrão `qwen/qwen4-35b-a3b`), `MODEL_TEMPERATURE` (padrão `0.5`), `MODEL_TOP_P` (padrão `1`), `MODEL_MAX_COMPLETION_TOKENS` (padrão `1024`) e `NVIDIA_BASE_URL` (opcional). Quando `MODEL_ENABLE_THINKING` for verdadeiro, o sistema SHALL enviar `chat_template_kwargs={"enable_thinking": true}` no payload.

#### Scenario: Chave da NVIDIA ausente
- **WHEN** `NVIDIA_API_KEY` não está configurada
- **THEN** o sistema falha com `RuntimeError` orientando o usuário a copiar `.env.example` para `.env` e preencher a chave

#### Scenario: Thinking habilitado
- **WHEN** `MODEL_ENABLE_THINKING=true`
- **THEN** o modelo é construído com `chat_template_kwargs={"enable_thinking": true}`

### Requirement: Memória da conversa

O grafo SHALL ser compilado com um checkpointer (padrão `InMemorySaver`), mantendo o histórico de mensagens por `thread_id` e permitindo continuidade de conversa entre turnos.

#### Scenario: Continuidade na mesma thread
- **WHEN** o usuário envia mensagens sucessivas com o mesmo `thread_id`
- **THEN** o agente acessa o histórico anterior da conversa no estado

#### Scenario: Threads independentes
- **WHEN** mensagens são enviadas com `thread_id` diferentes
- **THEN** cada conversa mantém histórico isolado, sem vazamento entre threads

### Requirement: Calculadora

A ferramenta `calculator` SHALL avaliar expressões aritméticas de forma segura via AST (sem `eval`), suportando `+`, `-`, `*`, `/`, `//`, `%`, `**`, unário e parênteses, e SHALL devolver mensagem de erro amigável (sem exceção) para expressões inválidas ou não suportadas.

#### Scenario: Expressão válida
- **WHEN** o agente chama `calculator` com uma expressão aritmética válida (ex.: `(2 + 3) * 4 / 2`)
- **THEN** a ferramenta retorna o resultado como texto (inteiro quando aplicável)

#### Scenario: Expressão inválida
- **WHEN** a expressão contém sintaxe inválida, divisão por zero ou construção não aritmética
- **THEN** a ferramenta retorna mensagem de erro descritiva, sem lançar exceção para o grafo

### Requirement: CLI interativo

O sistema SHALL prover uma CLI (`uv run darwin`) com conversa interativa em terminal, streaming via `stream_mode="messages"`, impressão do `reasoning_content` em tom esmaecido (quando presente), e flags: `--thread-id` (continuar conversa), `--query` (pergunta única e encerrar), `--no-reasoning` (ocultar raciocínio) e `--graph` (imprimir o grafo em Mermaid/ASCII sem chamar o modelo). Os comandos de saída `/sair`, `/exit` e `/quit` SHALL encerrar a sessão.

#### Scenario: Pergunta única
- **WHEN** o usuário executa `uv run darwin --query "..."`
- **THEN** o agente responde uma única vez e o processo encerra com sucesso

#### Scenario: Sem raciocínio
- **WHEN** a flag `--no-reasoning` é passada
- **THEN** o `reasoning_content` do modelo não é impresso no terminal

#### Scenario: Encerrar sessão
- **WHEN** o usuário digita `/sair` no modo interativo
- **THEN** o CLI encerra o loop e envia os traces pendentes antes de sair

### Requirement: Observabilidade LangSmith

Quando `LANGSMITH_TRACING=true`, o sistema SHALL enviar traces com `run_name="darwin"`, tag do app (`darwin`) e do ambiente, metadados estáveis (`thread_id`, `model`, `environment`) e SHALL descartar/flushar os tracers pendentes ao encerrar (`wait_for_all_tracers` + `Client().flush()`). Quando desativado, o sistema SHALL informar que o tracing está desativado.

#### Scenario: Tracing ativo
- **WHEN** `LANGSMITH_TRACING=true` e as chaves estão configuradas
- **THEN** cada execução gera runs agrupáveis por `thread_id` no LangSmith e o CLI imprime endpoint/agent_id/ambiente

#### Scenario: Tracing desativado
- **WHEN** `LANGSMITH_TRACING` não está ativo
- **THEN** o CLI informa que o tracing está desativado e nenhuma chave é obrigatória para executar

### Requirement: Saída Unicode segura

O sistema SHALL configurar stdout/stderr da CLI para UTF-8 com substituição de caracteres não representáveis antes de imprimir a resposta em streaming; streams sem suporte a essa configuração SHALL ser tolerados sem erro. Respostas do modelo contendo caracteres fora do code page do console (ex.: cp1252 no Windows) SHALL ser impressas ou substituídas sem encerrar o processo com `UnicodeEncodeError`.

#### Scenario: Resposta com emoji em console limitado
- **WHEN** a resposta do modelo contém caractere fora do code page do console (ex.: `✅`) e a saída está redirecionada para um pipe
- **THEN** o CLI imprime o texto (com substituição quando não representável) e encerra com código de saída 0, sem `UnicodeEncodeError`

#### Scenario: Stream sem suporte a reconfigure
- **WHEN** stdout/stderr não expõe `reconfigure` (contexto embarcado)
- **THEN** a configuração de encoding é ignorada sem erro e o CLI continua funcionando

### Requirement: Fluxo de aprovação no CLI

Quando o grafo pausar com `interrupt` de aprovação de comando, a CLI SHALL imprimir o comando pendente, solicitar confirmação y/n via stdin (nos modos interativo e `--query`) e retomar o grafo com `Command(resume=...)`, continuando o streaming da resposta no mesmo turno; a conversa SHALL prosseguir normalmente após a decisão.

#### Scenario: Aprovação no modo interativo
- **WHEN** o agente pede `run_terminal` e o usuário digita `s`/`y` na confirmação
- **THEN** o grafo retoma, o comando é executado e a resposta continua a ser impressa no mesmo turno

#### Scenario: Recusa no modo --query
- **WHEN** em `uv run darwin --query "..."` o usuário responde `n` à confirmação
- **THEN** o grafo retoma com recusa, o modelo recebe a mensagem de recusa e o CLI encerra após a resposta final

### Requirement: Aprovação de escrita de arquivos no CLI

Quando o grafo pausar com `interrupt` de aprovação de escrita/edição de arquivo (tools `write_file`/`edit_file`), a CLI SHALL imprimir a operação e o caminho alvo (com preview resumido), solicitar confirmação y/n via stdin (nos modos interativo e `--query`) e retomar o grafo com `Command(resume=...)`, continuando o mesmo turno; o fluxo existente de aprovação de comando de terminal SHALL permanecer inalterado.

#### Scenario: Escrita aprovada no modo interativo
- **WHEN** o agente pede `write_file` e o usuário confirma com `s`/`y`
- **THEN** o grafo retoma, o arquivo é gravado e a resposta continua a ser impressa no mesmo turno

#### Scenario: Escrita recusada no modo --query
- **WHEN** em `uv run darwin --query "..."` o usuário responde `n` à aprovação de escrita
- **THEN** o grafo retoma com recusa, o modelo recebe a mensagem de recusa e o CLI encerra após a resposta final