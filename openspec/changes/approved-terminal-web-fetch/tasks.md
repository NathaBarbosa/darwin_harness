# Tasks

## 1. Tool de terminal aprovada (`run_terminal`)

- [x] 1.1 Adicionar settings `TERMINAL_TIMEOUT` (60) e `TERMINAL_AUDIT_LOG` (`~/.darwin/terminal_audit.log`) em `src/darwin/config.py` + `.env.example`; verificação: `uv run python -c "from darwin.config import get_settings; s=get_settings(); print(s.terminal_timeout, s.terminal_audit_log)"` imprime os padrões e overrides do `.env` são respeitados
- [x] 1.2 Criar `src/darwin/terminal.py` com `run_terminal(command)` conforme D1/D5/D6/D7: `interrupt` antes de executar, execução via `Popen` (grupo de processo novo), kill da árvore no timeout (`taskkill /T /F` / `killpg`), status `[terminal: ok]`/`[terminal: falhou (exit code N)]` com truncamento em 20.000, ambiente do filho sem variáveis com `API_KEY`/`TOKEN`/`SECRET`/`PASSWORD`, auditoria JSON lines best-effort; verificação: testes unitários com `subprocess` mockado e `interrupt` patcheado cobrindo aprovação→executa, recusa→não executa, timeout→kill de árvore, segredo ausente do env do filho, auditoria escrita nos dois caminhos
- [x] 1.3 Teste de integração com grafo real: modelo roteirizado chama `run_terminal`, `interrupt` real + `InMemorySaver`; `graph.invoke(Command(resume=True))` executa o comando (subprocess mockado) e `Command(resume=False)` devolve recusa ao modelo; verificação: teste passa com LangGraph real e estado final assertado

## 2. Tools de web somente leitura

- [x] 2.1 Criar `src/darwin/webfetch.py` com `web_fetch(url)` (D3/D4): GET stdlib com opener de redirect validado por salto (bloqueio loopback/privado/link-local via `ipaddress`), extração HTML→texto (`html.parser`, sem `script`/`style`), truncamento em `WEB_FETCH_MAX_CHARS` (nova setting, 30000), erro para conteúdo não textual e para URL bloqueada; verificação: testes com `urllib` mockado (sucesso, truncamento, `localhost` bloqueado, redirect para privado bloqueado, binário)
- [x] 2.2 Implementar `web_search(query, max_results=5)` (D3): GET em `https://html.duckduckgo.com/html/?q=...`, parsing defensivo de título/URL/trecho, erro amigável em falha de rede/parsing; verificação: testes com `urllib` mockado (busca com resultados, `max_results` respeitado, falha de rede)
- [x] 2.3 Registrar `run_terminal`, `web_search` e `web_fetch` em `TOOLS` (`src/darwin/tools.py`); verificação: teste de registro passa com as 5 tools e `uv run darwin --graph` imprime o grafo sem erro

## 3. Aprovação no CLI

- [x] 3.1 Reestruturar `run_turn` (`src/darwin/cli.py`) no loop de D2: após o stream, checar `graph.get_state(config).interrupts`; havendo aprovação pendente, imprimir o comando, pedir y/n via stdin (função `prompt_approval` injetável) e retomar com `graph.stream(Command(resume=...), config, stream_mode="messages")` até esgotar interrupts; verificação: testes com grafo fake que emite interrupts cobrindo aprovar, recusar e turno sem interrupt (comportamento atual preservado)

## 4. Validação de integração

- [x] 4.1 Suite completa e e2e ao vivo: `uv run pytest -q` verde; `(Write-Output y) | uv run darwin --query "use run_terminal para listar os arquivos do diretório atual"` aprova via stdin e mostra a listagem; `uv run darwin --query "use web_search para buscar langgraph e resuma o primeiro resultado"` completa com web real; verificação: comandos terminam sem traceback, exit 0 e `~/.darwin/terminal_audit.log` registra as decisões

## Workflow follow-up

- Archive da mudança `approved-terminal-web-fetch` após revisão (specs novas `terminal-host` e `web-fetch`; `agente-base` ganha "Fluxo de aprovação no CLI", passando a 9 requisitos).
- Mudança 2 `deep-research`: planejar apenas depois desta implementada/arquivada (design depende do mecanismo de aprovação validado).