# Proposal

## Why

A visão do Darwin é um copiloto pessoal que fornece informações; o primeiro degrau é dar a ele capacidade real de acesso à web (buscar e ler páginas) e de execução de comandos no host (instalar skills/pacotes). Hoje o agente só tem `calculator` e `run_python` (sandbox sem rede) — não instala nada nem consulta a web. O deep research (mudança 2) depende desta base.

## What Changes

- **Nova capability `terminal-host`**: tool `run_terminal(command)` que executa comandos de shell no host. Cada comando pausa o grafo via `interrupt` e aguarda aprovação y/n do usuário (human-in-the-loop); timeout com kill da árvore de processos, truncamento de saída, remoção de variáveis de ambiente sensíveis do processo filho e registro de auditoria (JSON lines) de cada decisão.
- **Nova capability `web-fetch`**: tools somente leitura `web_search(query, max_results?)` (DuckDuckGo HTML, sem API key) e `web_fetch(url)` (HTTP GET com extração de texto de HTML). Sem aprovação por requisição (operações read-only); bloqueio de endereços loopback/privados/link-local em cada salto de redirect (proteção SSRF).
- **`agente-base` ganha o requisito "Fluxo de aprovação no CLI"** (delta ADDED): a CLI imprime o comando pendente, pede confirmação y/n nos modos interativo e `--query`, e retoma o grafo com `Command(resume=...)`.
- As novas tools são registradas em `TOOLS`; o ciclo ReAct não muda (o subgrafo `deep_research` vem na mudança 2).

## Capabilities

### New Capabilities

- `terminal-host`: execução de comandos no host com aprovação humana por comando (interrupt LangGraph), timeout com kill da árvore de processos, higiene de ambiente e auditoria.
- `web-fetch`: acesso somente leitura à web — busca via DuckDuckGo HTML e leitura de páginas com extração de texto — com proteção SSRF e sem novas dependências.

### Modified Capabilities

- `agente-base`: adiciona o requisito "Fluxo de aprovação no CLI" (delta ADDED): tratamento de interrupts de aprovação com retomada via `Command(resume=...)` nos dois modos da CLI. Nenhum requisito existente muda.

## Impact

- **Código**: novos `src/darwin/terminal.py` e `src/darwin/webfetch.py`; `src/darwin/tools.py` (registro em `TOOLS`); `src/darwin/config.py` (novas settings); `src/darwin/cli.py` (loop de interrupt/resume em `run_turn`).
- **Configuração**: `TERMINAL_TIMEOUT` (padrão 60s), `TERMINAL_AUDIT_LOG` (padrão `~/.darwin/terminal_audit.log`), `WEB_FETCH_MAX_CHARS` (padrão 30000) — todas com default; nenhum breaking change.
- **Dependências**: nenhuma (stdlib: `urllib`, `html.parser`, `ipaddress`, `subprocess` com árvore de processos).
- **Sistemas externos**: internet (DuckDuckGo HTML e páginas arbitrárias); shell do host (Windows: `cmd.exe` via `shell=True`).
- **Fora de escopo**: subgrafo de deep research (mudança `deep-research`), sistema de skills/carregamento no prompt, visualização de grafo, router por tarefa, aprovação de `web_fetch`/`web_search` (read-only por desenho).