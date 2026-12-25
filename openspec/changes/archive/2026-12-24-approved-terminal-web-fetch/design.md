# Design

## Context

O Darwin é um ReAct chapado (`agent ⇄ tools`) com `calculator` e `run_python` (sandbox Docker sem rede). Ver proposal.md (Why) e as specs `agente-base`/`sandbox-execucao`. Decisões de explore já confirmadas com o usuário: (1) terminal no host **com aprovação humana** por comando via interrupt; (2) deep research acessa a web por **tools read-only** (`web_search`/`web_fetch`) sem aprovação individual. Restrições: Windows + Docker Desktop, Python 3.13, LangGraph 1.3 / langchain-core 1.9, sem novas dependências de runtime.

## Goals / Non-Goals

**Goals:**
- `run_terminal` no host com aprovação y/n por comando, robusto (timeout com kill de árvore, auditoria, higiene de segredos).
- `web_search` + `web_fetch` read-only com proteção SSRF, stdlib only.
- CLI capaz de pausar, perguntar e retomar (`Command(resume=...)`) nos dois modos.
- Base pronta para a mudança 2 (`deep-research`), que usará `web_search`/`web_fetch` num subgrafo sem terminal.

**Non-Goals:**
- Subgrafo de deep research, router por tarefa, visualização de grafo (mudanças futuras).
- Sistema de skills (formato, carregamento no prompt) — o terminal apenas habilita a instalação manual.
- Aprovação de tools read-only (`web_fetch`/`web_search` não pausam o grafo).
- Shell alternativo configurável (bash/pwsh) — fica no semantics do SO.

## Decisions

### D1. Aprovação com `interrupt()` dentro da tool

Padrão HITL documentado do LangGraph: `run_terminal` chama `langgraph.types.interrupt(payload)` antes de executar; na retomada com `Command(resume=valor)` o nó reexecuta e `interrupt()` devolve o valor. Aprovação ⇒ executa; recusa ⇒ devolve mensagem ao modelo. Alternativa rejeitada: nó custom de aprovação antes do `ToolNode` — exigiria separar tools aprováveis das demais no grafo e duplicar lógica do ToolNode; o interrupt na própria tool mantém o `ToolNode` intacto.

### D2. Loop de aprovação no CLI

`run_turn` deixa de ser stream-único: após o `stream_mode="messages"` terminar, consulta `graph.get_state(config)`; se `state.interrupts` não for vazio, imprime o comando do payload do interrupt, lê y/n do stdin (funciona em modo interativo e `--query`, pois ambos têm stdin do usuário) e retoma com `graph.stream(Command(resume=valor), config, stream_mode="messages")` num loop até não haver mais interrupts. O prompt de confirmação vira função injetável (`prompt_approval`) para testes com grafo fake. Alternativa rejeitada: `stream_mode` múltiplo capturando `__interrupt__` — muda o contrato de unpacking do `run_turn` inteiro sem ganho sobre `get_state`.

### D3. Web com stdlib only

`web_fetch`: `urllib.request` com opener custom; extração HTML→texto com `html.parser` (descartar `script`/`style`, concatenar texto). `web_search`: GET em `https://html.duckduckgo.com/html/?q=...` com parsing do HTML de resultados (`html.parser`, seletores `.result__a`/`.result__snippet`). User-Agent identificável (`darwin-copilote/0.1`). O endpoint HTML do DDG muda sem aviso — parsing simples com erro amigável já cobre; upgrade futuro (API de busca dedicada) entra como mudança própria, sem tocar a spec. Alternativa rejeitada: `trafilatura`/`readability` (novas dependências — adiar até a qualidade de extração provar insuficiência).

### D4. SSRF com validação por salto

Resolver o host (`socket.getaddrinfo`) e bloquear com `ipaddress`: loopback, privados, link-local, multicast/reservados; esquemas apenas `http`/`https`. Redirects: `HTTPRedirectHandler` custom que revalida cada Location antes de seguir (senão uma URL pública poderia redirecionar para `127.0.0.1`/metadata interno). Timeout de rede por requisição (10s) via settings própria não exposta (constante).

### D5. Timeout com kill da árvore de processos

`subprocess.run(timeout=...)` mata apenas o shell (`cmd.exe`), deixando filhos vivos (mesma classe de bug do `docker run` já corrigido em `67b9d84`). Solução: `Popen` com `CREATE_NEW_PROCESS_GROUP` (Windows) ou `start_new_session=True` (POSIX); no timeout, `taskkill /PID <p> /T /F` (Windows) ou `os.killpg(os.getpgid(p), SIGKILL)` (POSIX), depois `p.wait()`.

### D6. Higiene de ambiente

O filho herda `os.environ` **exceto** nomes contendo `API_KEY`, `TOKEN`, `SECRET` ou `PASSWORD` (case-insensitive) — `NVIDIA_API_KEY`/`LANGSMITH_API_KEY` vêm do `.env` para o processo do CLI e não devem ser expostos a comandos gerados pelo modelo. Filtro por padrão de nome (não lista fixa) para pegar convenções futuras. Risco aceito: ferramentas legítimas que exigem esses segredos via env precisarão ser executadas fora do Darwin (raro para um copiloto pessoal).

### D7. Auditoria em JSON lines

Cada chamada acrescenta `{"ts", "command", "decision", "result"}` em `TERMINAL_AUDIT_LOG` (default `~/.darwin/terminal_audit.log`); gravação best-effort (falha de disco não bloqueia a tool). Dá rastreabilidade das decisões de aprovação sem capturar conteúdo da saída (evitar vazar dados sensíveis no log).

### D8. Nomes, registro e shell

Tools: `run_terminal(command)`, `web_search(query, max_results=5)`, `web_fetch(url)` — registradas em `TOOLS` (`src/darwin/tools.py`), módulos novos `src/darwin/terminal.py` e `src/darwin/webfetch.py` (separação clara: sandbox ≠ host). cwd do terminal = cwd do processo (o CLI roda na raiz do repo). Windows: `shell=True` ⇒ `cmd.exe /c`; comandos devem ser compatíveis com cmd (o modelo se adapta; documentar no README). Novas settings: `TERMINAL_TIMEOUT` (60), `TERMINAL_AUDIT_LOG`, `WEB_FETCH_MAX_CHARS` (30000).

## Risks / Trade-offs

- [Nó `tools` reexecuta na retomada: dois `run_terminal` no mesmo turno podem reexecutar o primeiro] → padrão aceito do LangGraph; o modelo raramente agrupa múltiplos terminais num turno; mitigação futura: resume por chamada (nota para mudança futura).
- [DDG HTML muda/bloqueia] → parsing defensivo + erro amigável; upgrade para API dedicada é mudança isolada.
- [Extração HTML ingênua (texto sujo em páginas complexas)] → aceitável para research inicial; `trafilatura` fica como upgrade medido por risco.
- [`cmd.exe` no Windows não tem `ls`/`grep`] → documentar no README; o modelo gera comandos compatíveis após a primeira observação.
- [Fadiga de aprovação (usuário aprova no automático)] → comando sempre impresso completo antes do prompt; auditoria registra tudo.
- [Comandos no host podem danificar o sistema] → aprovação humana é a barreira (decisão do usuário); auditoria + timeout de árvore limitam estragos acidentais.

## Migration Plan

1. Implementar `terminal.py`, `webfetch.py`, settings, registro em `TOOLS` e loop de aprovação no CLI.
2. Sem passos operacionais obrigatórios (novas settings têm default; auditoria cria o arquivo sob demanda).
3. Rollback: reverter o commit, ou remover as três tools de `TOOLS` (o restante do agente continua funcionando).

## Open Questions

- Nenhuma bloqueante. (Formato/carregamento de "skills" é decisão da mudança futura que o usuário fornecerá.)