# docker-deployment Specification

## Purpose

Empacotamento e execução da app web do Darwin em container: imagem multi-stage reproduzível (frontend buildado + runtime Python), compose com publicação local-only, volumes persistentes (repositório, dados de conversa, auditoria) e sandbox `run_python` funcionando via docker-out-of-docker — com o CLI no host inalterado.

## Requirements

### Requirement: Imagem container multi-stage

O sistema SHALL prover um `Dockerfile` que produza uma imagem com o frontend buildado (estágio Node) e a app Python servida por `darwin-web` (estágio de runtime com dependências fixadas), mais o CLI `docker` para a sandbox. A imagem SHALL iniciar a app escutando na interface do container na porta configurada.

#### Scenario: Build conclui
- **WHEN** o usuário roda `docker build` com o Dockerfile do repositório
- **THEN** a imagem é construída sem erro e contém o frontend buildado e a app

#### Scenario: Imagem serve a UI
- **WHEN** a imagem construída é executada com env mínimo
- **THEN** `GET /` devolve o frontend e `GET /api/graph` responde a estrutura do grafo

### Requirement: Compose com publicação local

`docker compose up` SHALL subir a app publicando a porta **apenas em `127.0.0.1` do host** (padrão 8000, via `DARWIN_WEB_PORT`), injetando variáveis do `.env` e apontando as raízes de arquivos/dados para os volumes do compose.

#### Scenario: API acessível no host
- **WHEN** o compose sobe e o usuário consulta `http://127.0.0.1:8000/api/threads`
- **THEN** a API responde normalmente

#### Scenario: Inalcançável na LAN
- **WHEN** outro dispositivo da rede local tenta acessar a porta da app
- **THEN** a conexão não é aceita (publicação restrita a loopback do host)

### Requirement: Volumes persistentes e de projeto

O compose SHALL montar: o repositório do projeto (apontado por `FILE_TOOLS_ROOT`), um volume de dados para workspaces de conversa (`SANDBOX_WORKSPACE_ROOT`) e auditoria do terminal (`TERMINAL_AUDIT_LOG`), e o socket do Docker do host para a sandbox. Dados em volume SHALL persistir entre `docker compose restart`.

#### Scenario: Workspace sobrevive a restart
- **WHEN** um arquivo é gravado no workspace de uma thread e o container é reiniciado
- **THEN** o arquivo continua presente no volume de dados

#### Scenario: File tools operam no repositório montado
- **WHEN** o agente usa `read_file`/`write_file` com a app em container
- **THEN** as operações ocorrem no repositório montado (`/repo`), não em cópia efêmera

### Requirement: Sandbox via docker-out-of-docker

Com o socket do host montado, a tool `run_python` na app containerizada SHALL executar o sandbox usando o daemon Docker da máquina (imagem `darwin-sandbox`). Sem socket disponível, a tool SHALL devolver erro claro (comportamento existente), sem falhar o turno.

#### Scenario: Sandbox dentro do container
- **WHEN** o agente roda `run_python` com a app em container e o socket montado
- **THEN** a execução devolve `[sandbox: ok]` com a saída do código

#### Scenario: Socket ausente
- **WHEN** a app roda em container sem o socket montado
- **THEN** `run_python` devolve o erro existente de Docker indisponível, sem derrubar o grafo

### Requirement: CLI no host inalterado

A introdução do empacotamento Docker SHALL NOT alterar o comportamento do CLI no host (`uv run darwin`, launchers `agent.ps1`/`Makefile`) nem da suíte de testes; o modo host continua funcionando com os mesmos defaults.

#### Scenario: Sem regressão no host
- **WHEN** o usuário roda `uv run pytest -q` e o CLI após a mudança
- **THEN** a suíte passa integralmente e o CLI opera como antes