# Design

## Context

Ver `proposal.md` — Why. Estado atual relevante (verificado no código e em sondas com LangGraph 1.3.6 / langchain-core 1.9.6):

- **Sem worktrees**: não há suporte a git worktree em lugar algum; `terminal.py` executa comandos no `cwd` do processo (`run_terminal` com aprovação por comando, `env` sem variáveis de segredo, timeout com kill da árvore, auditoria); `files.py` restringe caminhos a raiz do projeto + `SANDBOX_WORKSPACE_ROOT` e não aceita raiz alternativa; `sandbox.py` (`run_python`) não monta o repositório/worktrees (imagem Python `--network none`).
- **Padrões existentes**: `router.py` faz triagem LLM estruturada entre 3 rotas (`agent`, `deep_research`, `orchestrator`) com atalho trivial e fallback `agent`; `graph.py` registra subgrafos em `SUBGRAPH_REGISTRY` (nome da rota → fábrica do nó), passando `settings=settings, model=research_model`; `orchestrator.py` usa `AGENT_SPECS` (prompt + allowlist read-only), `Send` com limite de paralelismo, orçamento de tool calls, eventos custom `type="subtask"` reemitidos pelo nó externo via `get_stream_writer()`, e fallback determinístico; `research.py` salva relatório completo no workspace da thread (`resolve_thread_workspace`/`resolve_thread_id`).
- **Servidor/CLI**: `server.py` consome `graph.stream(..., stream_mode=["messages", "updates", "custom"])` (sem `subgraphs=True`), reenvia apenas custom `subtask`, filtra interrupts de aprovação por `APPROVAL_TYPES = {"terminal_approval", "file_approval"}` e usa `graph.get_state(config).interrupts` para detectar pendência; o POST de aprovação retoma com `Command(resume=bool)`. `cli.py` tem o mesmo filtro de tipos de aprovação e prompt próprio; `build_run_config` não define `recursion_limit`.
- **Sondas LangGraph (decisivas para o design)**:
  1. Um `StateGraph` compilado adicionado como **nó** do grafo pai (`add_node("validation_run", child)`) propaga `interrupt` do filho para o estado do pai (`graph.get_state(config).interrupts` contém o payload), e `Command(resume=bool)` no pai retoma o nó do filho (o nó do gate reexecuta e `interrupt()` devolve a decisão, sem reexecutar os nós anteriores).
  2. Eventos custom emitidos pelo subgrafo filho **não** chegam ao stream do pai sem `subgraphs=True`; com `subgraphs=True`, os chunks viram triplas `(namespace, mode, chunk)` e os eventos custom do filho chegam com namespace não vazio.
  3. Os superpassos do subgrafo **contam** no `recursion_limit` do grafo pai (sonda com loop de 6 passos no filho + router + merge falhou com limite 6 e passou com 8) — é preciso elevar o `recursion_limit` das execuções que podem rotear para `validation`.
- **Padrão wrapper do orquestrador não serve aqui**: `build_orchestrator_node` roda o subgrafo manualmente dentro de um nó síncrono; se o subgrafo pausasse em `interrupt`, o nó pai reexecutaria do zero ao retomar (criaria worktree duplicado, repetiria LLM e perderia a decisão). Por isso a validação é montada como nó-subgrafo compilado (D1).

## Goals / Non-Goals

**Goals:**

- Validar uma implementação commitada (ref git resolvida) contra requisitos rastreáveis em um git worktree isolado e descartável, sem tocar no working tree do desenvolvedor.
- Arquitetar papéis de validação com responsabilidades e allowlists distintas (`requisitos`, `testador`, `inspetor`, `adversario`) + juiz determinístico, com falhas isoladas por requisito.
- Garantir que nenhum veredito `conforme` exista sem evidência citada e sem confirmação adversarial; checks aprovados sozinhos não bastam; qualquer falha/incerteza vira `inconclusivo` ou `nao_conforme`, nunca aprovação silenciosa.
- Executar verificações propostas somente após aprovação humana explícita única (`validation_approval`), em runner limitado e auditado.
- Expor progresso ao vivo (SSE `validation` + trace) e retornar relatório Markdown determinístico como única mensagem do turno, salvo no workspace da thread.
- Integrar de forma aditiva ao router/grafo/servidor/CLI/UI existentes, sem novas dependências.

**Non-Goals:**

- Implementar, corrigir, commitar, fazer merge/push ou abrir PR da implementação validada.
- Buscar branches/PRs remotas (`git fetch`, GitHub API) — a ref precisa resolver localmente no repositório configurado.
- Rodar verificações em container Docker ou impor isolamento de rede no host; a mitigação é worktree descartável + aprovação explícita + limites de execução.
- Reprovar/alterar specs ou aplicar mudanças OpenSpec; a validação apenas lê requisitos e emite relatório.
- Loop conversacional de esclarecimento dentro do mesmo turno (pedido sem alvo/fonte claros termina com mensagem explicativa; o usuário reenvia).
- UI dedicada de relatório/validação (apenas linha na timeline/trace e modal de aprovação).
- Tool de validação dentro do agente ReAct (rota dedicada `validation` apenas; avaliação futura).

## Decisions

### D1 — Subgrafo `validation` como nó compilado no grafo pai (com HITL nativo)

- Novo módulo `src/darwin/validation.py` expõe `build_validation_graph(*, model=None, settings=None)` que compila um `StateGraph(ValidationState)` **sem checkpointer próprio** e é registrado em `SUBGRAPH_REGISTRY["validation"]` (nó `validation_run`). O `model` recebido (via `research_model` em `graph.py` ou DI dos testes) é usado por todos os papéis LLM; sem ele, `build_llm(settings)`.
- Topologia:

```
START → intake → create_worktree → requirements → plan_checks
          │            │                │              │
          │ falha      │ falha          │ falha        ├─(sem checks/exec desabilitada)──────────────┐
          └────────────┴────────────────┴──────────────┤                                               │
                                                         ▼                                               ▼
                                                  approval_gate ──recusa──→ (check_results rejected) supervisor
                                                         │ aprova                                              │
                                                         ▼                                                     │
                                                    run_checks ──────────────────────────────────────────────┤
                                                                                                              ▼
                                        supervisor ─Send(prontos)→ inspetor ─┐                                  │
                                            │                               ├─Send→ adversario               │
                                            │                               │                                   │
                                            └──(todas evidências coletadas)──────────────────────────────→ judge
                                                                                                              │
                                                                                    cleanup → report → END ←──┘
```

  - `intake`: agente extrai pedido estruturado + resolução determinística de refs antes de qualquer worktree.
  - `create_worktree`: gestor de worktrees (D2); falha é fatal e leva a `cleanup → report` com mensagem amigável.
  - `requirements`: extração determinística de OpenSpec e/ou agente `requisitos` (D4); falha fatal → `cleanup → report`.
  - `plan_checks`, `approval_gate`, `run_checks`: D5.
  - `supervisor`, `inspetor`, `adversario`, `judge`: D6/D7.
  - `cleanup`, `report`: D8.
- Arestas condicionais de falha: cada nó que pode falhar devolve `failure` (string) e um helper `_continue_or_cleanup(next_node)` roteia `cleanup` quando `failure` está preenchido. `cleanup` é no-op sem worktree e sempre precede `report`.
- **Estado (`ValidationState`)**:
  - `messages: Annotated[list[AnyMessage], add_messages]` — compartilhado com o pai apenas para o nó `report` acrescentar a única `AIMessage` final; nenhum outro nó interno lê/escreve `messages` (o `intake` lê a última mensagem human do estado recebido do pai).
  - `run_id: str` (gerado no `intake`), `request: dict`, `target: dict` (`impl_ref`, `impl_sha`, `base_ref`, `base_sha`, `merge_base`, `source`), `worktree_path: str`, `diff_summary: str` (stat + arquivos alterados + diff truncado), `requirements: list[Requirement]`, `requirements_meta: dict` (`truncated`, `degraded`, `source`), `checks: list[Check]`, `checks_approved: bool | None`, `check_results: list[CheckResult]`, `inspector: Annotated[dict[str, InspectorResult], _merge_results]`, `adversary: Annotated[dict[str, AdversaryResult], _merge_results]`, `verdicts: dict[str, Verdict]`, `outcome: str`, `limitations: Annotated[list[str], _extend]`, `incomplete: bool`, `failure: str`, `report: str`.
  - Chaves não presentes em `AgentState` (`route`/`route_reason`) não vazam para a conversa do pai; `messages` é o único canal compartilhado.
- **Recursion limit**: `validation_recursion_limit(settings)` = `4 * max(1, validation_max_requirements) + 4 * max(1, validation_max_checks) + 40` (ex.: 12 requisitos/5 checks → 108). Aplicado no `_config(thread_id)` do servidor e em `build_run_config` do CLI (config do grafo pai), pois os passos do subgrafo contam no limite do pai. O wrapper do orquestrador continua com seu próprio limite local.
- Alternativas: padrão wrapper (`build_orchestrator_node`) — rejeitado porque `interrupt` em nó síncrono obrigaria reexecutar o turno inteiro na retomada; nó dedicado no grafo pai para o gate — rejeitado por sujar o grafo principal e o roteamento condicional.

### D2 — Gestor de worktrees isolado e determinístico (`src/darwin/worktrees.py`)

Funções puras com `subprocess.run` (sem `shell=True`, `cwd` = raiz do repo, timeout curto, ambiente sem segredos via helper do terminal) e erros amigáveis (`WorktreeError`/retorno `str`):

- `resolve_repo_root(settings) -> Path`: `settings.file_tools_root` ou raiz inferida do pacote; valida `git rev-parse --show-toplevel` e usa o top-level (repositório precisa ser git; senão erro "repositório git não encontrado").
- `resolve_ref(repo, ref) -> str`: recusa vazio, espaços, caracteres de controle e ref iniciada por `-` (evita injeção de opção); `git rev-parse --verify --quiet <ref>^{commit}` → SHA completo de commit; falha → erro explicativo.
- `resolve_base(repo, base_ref, impl_sha, settings) -> (base_ref, base_sha, merge_base)`: se `base_ref` informada, resolve; senão tenta na ordem `settings.validation_default_base` (padrão `origin/develop`), `develop`, `origin/main`, `main`; se nenhuma existir, usa `impl_sha^` (pai); sem pai (commit raiz), usa árvore vazia/`impl_sha` como base com limitação registrada. Calcula `git merge-base base impl_sha`; se não houver ancestral comum, usa `base_sha` como base do diff.
- `create_worktree(repo, impl_sha, run_id, settings) -> Path`: diretório `<VALIDATION_WORKTREE_ROOT>/validation-<run_id-sanitizado>`; a raiz de worktrees **não pode** ficar dentro do working tree do repositório (checagem com `resolve().is_relative_to(repo)`; erro de configuração se estiver, exceto se sob `.git/`); `run_id` sanitizado com `sanitize_thread_id` (workspaces.py) + sufixo hex; `git worktree add --detach --force?` — **sem** `--force`, path novo — `<path> <impl_sha>`. HEAD destacado garante que nenhum branch é movido/checkouted.
- `remove_worktree(repo, path) -> str | None`: `git worktree remove --force <path>`; fallback `shutil.rmtree(path, ignore_errors=True)`; sempre `git worktree prune`; devolve aviso se não conseguiu remover (vira limitação, não invalida relatório).
- `diff_context(repo, merge_base, impl_sha, settings) -> tuple[str, list[str]]`: `git diff --name-status <merge_base> <impl_sha>` + `git diff --stat` + diff unificado truncado em `VALIDATION_MAX_DIFF_CHARS` (corte com aviso); usado nos prompts e no relatório (alvo/base/arquivos).
- `list_changed_files` e `read_git` (helpers de leitura) reutilizados pelo relatório.
- **Limpeza em todos os caminhos terminais**: `cleanup` (D8) roda após sucesso/falha/recusa; na retomada de aprovação o worktree criado antes do `interrupt` permanece (checkpoint do pai) e é removido ao final. Se o processo cair durante uma pausa, o diretório fica sob `~/.darwin/worktrees` e o metadata pode ser podado com `git worktree prune`; o relatório de execuções futuras não depende de limpeza retroativa (risco documentado).
- Só o código **commitado** em `impl_sha` é avaliado; alterações não commitadas na árvore principal ficam de fora (registrado no relatório/limitações).
- Alternativas: `git clone` local por validação — mais lento e duplica objetos; `git archive` em diretório temporário — sem metadata git para diff/prune e sujeito a escapes de path; worktree é o mecanismo nativo e barato.

### D3 — Papéis de validação e ferramentas com escopo no worktree

- Registro `VALIDATION_ROLES: dict[str, ValidationRole]` (dataclass com `name`, `description`, `system_prompt`, `tool_names`) em `validation.py`:
  - `requisitos`: normaliza requisitos de **texto livre** em itens atômicos (`tool_names`: leitura com escopo; na prática só recebe o texto, sem necessidade de tools — allowlist vazia ou leitura apenas quando útil).
  - `testador`: lê manifestos/configs do worktree (`pyproject.toml`, `package.json`, `Makefile`, `openspec/`, etc.) para propor comandos reais; allowlist: leitura com escopo.
  - `inspetor`: lê diff/arquivos citados no codebase do worktree; allowlist: leitura com escopo.
  - `adversario`: mesma allowlist de leitura com escopo.
- **Tools com escopo** (`make_scoped_read_tools(root: Path) -> dict[str, BaseTool]` em `files.py`): quatro tools somente leitura (`read_file`, `list_dir`, `find_files`, `grep_files`) com nomes iguais às globais, porém fechadas sobre `root` (worktree): caminho relativo resolve contra `root`; absoluto só é aceito se resolvido dentro de `root`; `..`/symlink que escape é recusado com erro amigável; reutilizam `IGNORED_DIRS`, `MAX_RESULTS` (200), `MAX_OUTPUT_CHARS` (20 000), `READ_DEFAULT_LIMIT` e helpers de texto/truncamento já existentes (extrair helpers puros se necessário). Nunca expõem `write_file`/`edit_file`/`run_terminal`/`run_python`/web.
- Loop ReAct dos papéis: adaptação do loop do orquestrador (`model.bind_tools(tools)`, orçamento `VALIDATION_MAX_TOOL_CALLS`, padrão 6, chamada fora da allowlist devolve `ToolMessage` de erro, orçamento esgotado força resumo textual sem tools via `_force_summary`, exceções viram resultado de erro do papel). Não reutiliza `AGENT_SPECS`/`TOOLS` globais; workers nunca tocam nas tools globais.
- Saídas estruturadas em JSON com extrator tolerante (primeiro objeto JSON, cercas markdown permitidas) e validação estrita por papel (esquemas em D6/D4/D5); JSON inválido/falha do modelo → fallback/erro isolado documentado, nunca exceção não tratada.
- Alternativa: adicionar `VALIDATION_WORKTREE_ROOT` a `allowed_roots()` — rejeitada: daria ao agente ReAct global acesso de escrita/aprovação dentro de worktrees de validação e misturaria escopos; tools dedicadas encapsulam a raiz.

### D4 — Entrada e extração de requisitos (determinística quando possível)

- **`intake`** (LLM + determinístico):
  - Prompt pede JSON `{"implementation_ref": "<branch/tag/commit>", "base_ref": "<opcional>", "requirements_source": {"kind": "openspec_change"|"openspec_spec"|"files"|"message", "name": "...", "paths": ["..."]}}`; instrui a não inventar refs e usar `message` quando os requisitos estiverem descritos na própria mensagem; `base_ref` vazio quando não mencionada.
  - Deterministicamente: resolve o repo, `resolve_ref(implementation_ref)`, base via D2, valida `requirements_source`: para `openspec_change` procura `openspec/changes/<name>/specs/**/spec.md` e, se não houver mudança ativa, `openspec/changes/archive/*-<name>/specs/**/spec.md`; para `openspec_spec` usa `openspec/specs/<name>/spec.md`; para `files` resolve cada path dentro do worktree (relativo, sem escape); `message` usa o texto da mensagem do turno. Falha de parse do LLM ou ref inválida → `failure` amigável (sem worktree criado se a falha for no intake).
  - Ordem: o intake resolve refs **antes** do worktree; a leitura dos arquivos de requisitos acontece no nó `requirements` já dentro do worktree (garante que a spec lida é a do commit validado).
- **`requirements`**:
  - Fontes OpenSpec (`openspec_change`/`openspec_spec`/`files` markdown): parser determinístico `extract_openspec_requirements(text, source_path)` que localiza blocos `### Requirement: <título>` até o próximo `###`/`##`/fim, captura descrição (linhas entre o título e o primeiro `#### Scenario:`) e cenários (`#### Scenario: ...` com linhas WHEN/THEN), produzindo `{id: "R1..", statement, source: "<path>#Requirement: <título>", acceptance: "Cenários: <títulos/WHEN/THEN resumidos>"}`; se o arquivo não tiver nenhum bloco → falha amigável ("nenhum requisito reconhecido em <fonte>"). Se o arquivo for texto livre (sem headings OpenSpec) ou `kind == "message"`, usa o agente `requisitos`.
  - Agente `requisitos` (texto livre): prompt exige JSON `{"requirements":[{"statement": "...", "acceptance": "...", "source": "..."}]}` sem inventar requisitos fora do texto; validação: lista não vazia, statements não vazios, `source` preenchido ou `"mensagem"`, ids atribuídos determinísticamente `R1..Rn`. Falha/JSON inválido → fallback de **um** requisito `R1` com `statement` = texto original truncado, `acceptance` = "Atender ao texto de requisitos fornecido", marcando `incomplete=True` + limitação "extração de requisitos degradada".
  - Limite `VALIDATION_MAX_REQUIREMENTS` (padrão 12): excedente é cortado, `incomplete=True` + limitação "N requisito(s) não avaliado(s) por limite". Requisitos `R1..Rn` têm ids estáveis e ordem da fonte.

### D5 — Testador, gate HITL único e runner de verificações

- **`plan_checks`** (agente `testador`, somente se `VALIDATION_EXECUTE_CHECKS` verdadeiro; senão `checks=[]` sem chamar LLM): prompt recebe requisitos (ids + enunciados), lista de arquivos alterados e diff resumido, e instrui a usar as tools de leitura para descobrir o runner real do repositório; saída JSON `{"checks": [{"id": "C1", "command": "...", "requirements": ["R1"], "rationale": "..."}]}`.
  - Validação estrita: até `VALIDATION_MAX_CHECKS` (padrão 5); ids únicos `C1..Ck` (ou normalizados); `command` string não vazia, uma linha (sem `\n`/`\r`/`\0`), até 500 caracteres, sem começar com `-`; `requirements` subconjunto de ids existentes (desconhecidos removidos; lista vazia permitida = check geral do repositório); plano inválido → `checks=[]` + limitação "plano de verificações inválido/ausente" (degrada para validação estática).
  - Se não houver checks, `supervisor` é acionado direto (sem pausa de aprovação).
- **`approval_gate`**: nó síncrono que monta o payload determinístico a partir do estado e chama `interrupt(...)`:
  ```json
  {"type": "validation_approval", "commit": "<impl_sha>", "base": "<base_sha>",
   "commands": [{"id": "C1", "command": "...", "requirements": ["R1"], "rationale": "..."}]}
  ```
  - Uma única decisão booleana (POST `/approval` com `{approved}` ou prompt CLI `s/n`) aprova ou recusa **todos** os comandos. No retorno da decisão (retomada), o nó grava `checks_approved`; se recusado, preenche `check_results` com status `rejected` para todos os checks e emite evento `validation` de checks recusados. Emissão de eventos só **depois** do `interrupt` (o nó reexecuta na retomada; emitir antes duplicaria eventos).
  - `APPROVAL_TYPES` do servidor passa a incluir `validation_approval`; `cli.py` idem e `_prompt_approval` lista comandos/requisitos. O payload usa `type` próprio para o modal/CLI diferenciarem de `terminal_approval`.
- **`run_checks`**: executa os checks aprovados em sequência no worktree:
  - Refatorar `terminal.py` para expor `execute_command(command: str, timeout: int, cwd: Path | None = None) -> tuple[int | None, str]` (hoje `_execute`), `child_env()` e `kill_tree()`; `run_terminal` continua com comportamento idêntico (cwd do processo) e os testes existentes devem continuar passando. A validação usa `execute_command(command, settings.validation_command_timeout, cwd=worktree_path)`.
  - Segurança: ambiente do filho via `child_env()` (remove `API_KEY`, `TOKEN`, `SECRET`, `PASSWORD`), timeout `VALIDATION_COMMAND_TIMEOUT` (padrão 120s) com kill da árvore, saída combinada truncada em 20 000 caracteres, `cwd` = worktree (nunca o repo principal). Auditoria: gravar linha JSON no `TERMINAL_AUDIT_LOG` com os campos atuais + `surface: "validation"` e `run_id` (sem logar ambiente nem conteúdo de saída).
  - Resultado por check: `{id, command, requirements, status: "passed"|"failed"|"timeout"|"rejected", exit_code: int|None, output_excerpt: str}`; `passed` ⇔ exit code 0; timeout/exit≠0 → `timeout`/`failed`. Emite evento `validation` de início/fim de cada check (com preview truncado).
- Alternativas: reutilizar o sandbox Docker (`run_python`) — rejeitado: imagem é Python-only, sem rede, não monta worktree e não cobre toolchains (node/uv/etc.); reaproveitar `run_terminal` com cwd injetado sem gate próprio — rejeitado: interromperia em paralelo/serialmente por comando dentro de subgrafo e mostraria payload genérico sem o contexto commit/base/requisitos; gate único é mais claro para o usuário e compatível com o modal atual (uma decisão booleana).

### D6 — Evidência estática e revisão adversarial

- **`supervisor`** (nó de passagem + aresta condicional `_dispatch`): em cada rodada:
  1. se algum requisito ainda não tem resultado em `inspector` → `Send("inspetor", payload)` para até `VALIDATION_MAX_PARALLEL` (padrão 3) requisitos pendentes;
  2. senão, se algum requisito ainda não tem resultado em `adversary` → `Send("adversario", payload)` para até `max_parallel` requisitos pendentes (cujo inspetor já terminou);
  3. senão → `"judge"`.
  Igual ao orquestrador: fan-out em rodadas sucessivas, resultados por reducer `_merge_results`, sem repetição, orçamento de recursão coberto por D1.
- **`inspetor`** (worker via `Send`): payload `{requirement, worktree_path, diff_summary, check_results}`; prompt exige JSON:
  ```json
  {"requirement_id": "R1", "assessment": "supported|contradicted|insufficient",
   "evidence": [{"path": "src/app.py", "line": 42, "detail": "..."}],
   "summary": "..."}
  ```
  Validação: `assessment` no enum; cada citação resolvida dentro do worktree (`path` relativo seguro, arquivo existe; `line` opcional, inteiro > 0 dentro do arquivo); citações inválidas descartadas; `supported`/`contradicted` sem citação válida → degrada para `insufficient` com limitação "evidência sem citação válida (R1)"; `insufficient` pode ter zero citações; exceção/JSON inválido → `{status: "error", assessment: "insufficient", ...}`. Resultado final inclui `status: "complete"|"error"`, `error`. Emite eventos `validation` `stage="inspect"` (`start`/`complete`/`error`).
- **`adversario`** (worker via `Send`, após o inspetor do requisito): payload inclui `requirement`, `inspector_result`, `worktree_path`, `check_results`, `diff_summary`; prompt orienta a tentar refutar (código não cobre o requisito, caminho não testado, contradição com cenário, regressão/edge case) e responder JSON:
  ```json
  {"requirement_id": "R1", "finding": "no_gap|gap|uncertain",
   "evidence": [{"path": "...", "line": 10, "detail": "..."}],
   "summary": "..."}
  ```
  Validação: `gap` sem citação válida → degrada para `uncertain` com limitação; exceção/JSON inválido → `status: "error"`, `finding: "uncertain"`. Emite eventos `validation` `stage="challenge"`.
- Ambos os workers usam o loop ReAct de D3 com tools com escopo no `worktree_path`; falhas ficam isoladas no requisito e o `supervisor` continua (o resultado de erro já foi mesclado no estado, então o requisito não fica pendente para sempre).
- Eventos de progresso: `get_stream_writer()({"type": "validation", ...})` chamado dentro dos nós do subgrafo; com `subgraphs=True` no servidor (D10) eles chegam ao stream do pai com namespace do subgrafo.
- Alternativa: um único inspetor avaliando todos os requisitos — rejeitado: contexto estourado, menos paralelismo e menos isolamento de falhas; papéis separados inspetor/adversario evitam ancoragem de um único parecer.

### D7 — Juiz determinístico e portão global

`judge` é um nó Python puro (sem LLM) que consome `requirements`, `inspector`, `adversary`, `check_results`, `checks_approved` e `limitations`:

- Evidência de check: para cada requisito, `checks_do_req` = checks cujos `requirements` incluem o id; resultados: `failed`/`timeout` = contra; `passed` = a favor; `rejected`/ausente/erro = desconhecido (não conta como aprovado).
- Regras por requisito (primeira que casar):
  1. check vinculado com `failed` ou `timeout` → `nao_conforme` (motivo cita check id e status);
  2. `inspetor.assessment == "contradicted"` (com citação válida por construção) → `nao_conforme`;
  3. `adversario.finding == "gap"` (com citação válida por construção) → `nao_conforme`;
  4. `inspetor.status == "complete"` e `assessment == "supported"` com ≥1 citação válida **e** `adversario.status == "complete"` e `finding == "no_gap"` **e** todo check vinculado com resultado `passed` (ou nenhum check vinculado) → `conforme`;
  5. caso contrário → `inconclusivo` (motivos explícitos: sem resultado do inspetor/adversário, evidência insuficiente, adversário `uncertain`, check recusado/erro, etc.).
- `Verdict`: `{requirement_id, verdict, reasons: [str], citations: [{path, line?, detail}], checks: [ids], adversarial_summary: str}`; emite evento `validation` `stage="verdict"` por requisito.
- **Portão global**:
  - `reprovado` se qualquer requisito for `nao_conforme`;
  - `aprovado` somente se todos forem `conforme` **e** `incomplete == False` (sem truncamento de requisitos e sem extração degradada);
  - senão `inconclusivo`.
- Casos de falha fatal (`failure` preenchido: alvo inválido, worktree falhou, nenhuma fonte reconhecida) pulam o `judge` e vão para `cleanup → report`, que devolve mensagem explicativa (não é veredito de conformidade).
- Alternativa: juiz LLM com prompt de agregação — rejeitada: permitiria "aprovar" sem evidência ou reinterpretar checks falhos; o juiz determinístico garante reprodutibilidade e auditabilidade (mesmo espírito do `build_deterministic_report` do orquestrador).

### D8 — Relatório determinístico e persistência

- `cleanup` remove o worktree (D2); se a remoção falhar, adiciona limitação com o caminho retido. Não altera `outcome`/vereditos.
- `report`: monta Markdown determinístico em português (sem LLM):
  - `# Relatório de validação` — alvo (`impl_ref` → `impl_sha` curto/completo), base (`base_ref`/`base_sha`, merge-base), fonte dos requisitos, data/run id;
  - `## Resultado` — veredito global + contagem (`conforme`/`nao_conforme`/`inconclusivo`) e uma frase explicando o portão;
  - `## Requisitos` — por requisito: título/id, enunciado, critério de aceitação, veredito, motivos, citações (`caminho:linha — detalhe`), trecho do adversário, checks vinculados;
  - `## Verificações` — tabela/lista com id, status, código de saída, comando e trecho truncado da saída (ou "nenhuma verificação executada");
  - `## Limitações` — lista de limitações coletadas (checks recusados, plano inválido, extração degradada/truncada, citações inválidas, falhas de agentes, worktree retido, alterações não commitadas ignoradas).
  - Em falha fatal, o relatório é a mensagem explicativa com o motivo (sem veredito).
- Persistência: se `resolve_thread_id()` devolver thread, grava o relatório completo em `resolve_thread_workspace(settings, thread_id)/validacao-<slug>-<run_id>.md` (mesmo padrão de `save_report` do research; slug sanitizado). A mensagem final (`report` node retorna `{"messages": [AIMessage(content=...)]}`) é a única adição ao histórico; se o relatório exceder `MAX_OUTPUT_CHARS` (20 000), inline é truncado com ponteiro para o arquivo salvo; sem workspace, inline truncado com aviso.
- O relatório é derivado apenas de estado/evidências registradas; nenhuma chamada LLM no `judge`/`report`/`cleanup`.

### D9 — Roteamento e integração no grafo

- `router.py`: `VALIDATION_ROUTE = "validation"`; `build_triage_prompt` passa a listar 4 rotas e inclui critério: `validation` quando o pedido é validar/verificar/auditar uma implementação git (branch/tag/commit identificável) contra requisitos (spec/change OpenSpec no repo ou requisitos descritos na mensagem); revisão genérica de código, conversa ou ausência de alvo/fonte identificável → `agent`; a rota pode pausar para aprovação de checks (diferente de `orchestrator`, que não pausa). Sinônimos em `_ROUTE_SYNONYMS`: `validation`, `validate`, `validacao`, `validação`, `validar`, `verify`, `audit`, `auditoria`, `revisao`, `revisão`, `conferir` → `validation`. Fallback textual (`_fallback_route_from_text`, quando não há JSON válido): tokens `validation`, `validacao`, `validação`, `validar`, `audit`, `auditoria` → `validation` (avaliados depois de research/orquestração, antes de cair em `agent`).
- `graph.py`: `SUBGRAPH_REGISTRY["validation"] = build_validation_graph` (retorna grafo compilado usado como nó `validation_run`); comentário do módulo atualizado; `state.py` inalterado (`route`/`route_reason` já existentes).
- `router.py` não importa `validation.py` (evita ciclo); `validation.py` importa `config`, `llm`, `files`, `terminal`, `workspaces` e `langgraph` apenas.
- Fixtures/testes existentes que compartilham o modelo do agente com o router continuam injetando `router_model` falso; testes do router/grafo ganham casos de rota `validation`, sinônimos e fallback.

### D10 — Observabilidade: stream, trace, servidor, CLI e UI

- **`server.py`**:
  - `_consume_stream`: chamar `graph.stream(..., subgraphs=True)` e normalizar chunks `(namespace, mode, chunk)`; para `namespace != ()` processar somente `mode == "custom"` com `type == "validation"` (reemitir como evento SSE `validation` sem a chave `type`, análogo ao `subtask`); ignorar `messages`/`updates`/outros custom de subgrafos aninhados (mantém tokens/tools/step do grafo principal inalterados e evita vazar tokens internos dos papéis). Para `namespace == ()`, comportamento atual preservado (`messages`, `updates`, `custom` `subtask`).
  - `_event_stream`: registrar também eventos `validation` no `TraceStore` (`event in {"step", "tool", "approval", "subtask", "validation"}`); `approval` continua sendo emitido pós-stream via `_pending_approvals(state)` (que agora reconhece `validation_approval`); `done` usa a última mensagem (relatório de validação).
  - `APPROVAL_TYPES = {"terminal_approval", "file_approval", "validation_approval"}`; `_config(thread_id)` inclui `recursion_limit=validation_recursion_limit(settings)` (para todas as execuções; inofensivo para rotas curtas).
  - `ApprovalRequest` permanece `{approved: bool}` — uma decisão cobre todos os comandos do gate.
- **`cli.py`**: `build_run_config` inclui `recursion_limit=validation_recursion_limit(settings)`; `run_turn` reconhece `validation_approval` em `approvals`; `_prompt_approval` imprime commit/base e cada comando com requisitos/justificativa antes de perguntar `s/n` (mesma semântica booleana). `_stream_segment` continua `stream_mode="messages"` (o relatório final é impresso pelo retorno de `run_turn`).
- **Eventos `validation`** (payload custom; SSE sem `type`): `{stage, status, role?, requirement_id?, check_id?, verdict?, outcome?, detail?/preview truncado em 500 chars, counts?}`. Estágios: `target`, `worktree`, `requirements`, `checks` (propostos/recusados/aprovados), `check` (`start`/`passed`/`failed`/`timeout`/`rejected`), `inspect`, `challenge`, `verdict`, `cleanup` (aviso), `report` (outcome). `detail/preview` truncado; nunca incluir ambiente nem caminhos absolutos do home (usar nome do worktree/run id; caminhos de arquivo relativos ao worktree).
- **UI (`web/`)**:
  - `types.ts`: `ApprovalPayload` ganha `commands?: Array<{id?: string; command: string; requirements?: string[]; rationale?: string}>`, `commit?: string`, `base?: string`; `TraceStep` ganha campos aditivos (`stage`, `requirement_id`, `check_id`, `verdict`, `outcome`, `detail`).
  - `ApprovalModal.tsx`: para `type === "validation_approval"`, título "Aprovação de verificações da validação", mostra commit/base e lista de comandos (`C1: comando` + requisitos/justificativa), mantendo botões Aprovar/Recusar (decisão única).
  - `App.tsx`: trata evento SSE `validation` — atualiza uma linha de validação na timeline ao vivo (por `stage`/`requirement_id`/`check_id`, papel/status/preview colapsável semelhante à linha de subtarefa) e acrescenta ao trace.
  - `TraceView.tsx`: renderiza passos `type === "validation"` com tag de estágio, papel/id e preview expansível.
  - Sem novas dependências; `npm run lint` e `npm run build` devem passar.

### D11 — Configuração

Novos campos em `Settings` (com defaults; lidos de env em `get_settings()`), documentados em `.env.example` e README:

| Campo | Env | Padrão |
| --- | --- | --- |
| `validation_worktree_root` | `VALIDATION_WORKTREE_ROOT` | `~/.darwin/worktrees` |
| `validation_default_base` | `VALIDATION_DEFAULT_BASE` | `origin/develop` |
| `validation_max_requirements` | `VALIDATION_MAX_REQUIREMENTS` | `12` |
| `validation_max_parallel` | `VALIDATION_MAX_PARALLEL` | `3` |
| `validation_max_tool_calls` | `VALIDATION_MAX_TOOL_CALLS` | `6` |
| `validation_max_checks` | `VALIDATION_MAX_CHECKS` | `5` |
| `validation_command_timeout` | `VALIDATION_COMMAND_TIMEOUT` | `120` (s) |
| `validation_execute_checks` | `VALIDATION_EXECUTE_CHECKS` | `true` |
| `validation_max_diff_chars` | `VALIDATION_MAX_DIFF_CHARS` | `20000` |

- Valores inválidos/negativos são normalizados com `max(1, ...)` nos pontos de uso (mesmo padrão de `orchestrator_max_subtasks`).
- `validation_default_base` é uma sugestão: se a ref não existir, o fallback (`develop`/`origin/main`/`main`/`impl^`) é aplicado e registrado no relatório.

### D12 — Estratégia de testes e documentação

- **Testes determinísticos offline** (sem rede/LLM real):
  - `tests/test_worktrees.py`: repositório git temporário real (`git init`, commit, branch) — criar worktree em commit/branch, HEAD destacado, working tree principal intacto (arquivo sujo preservado), ref inválida/`-` rejeitada, base padrão/merge-base, diff summary, remoção + prune, raiz dentro do repo rejeitada, cleanup tolerante; `pytest.mark.skipif(shutil.which("git") is None)`.
  - `tests/test_files.py` (acrescentar): `make_scoped_read_tools` lê dentro da raiz, bloqueia `../`, absoluto fora, symlink quando suportado; limites/truncamento preservados.
  - `tests/test_terminal.py` (acrescentar): `execute_command` com `cwd` customizado e `run_terminal` inalterado; auditoria preservada.
  - `tests/test_validation.py`: modelos roteirizados (fake `BaseChatModel` com respostas programadas, mesmo estilo de `test_orchestrator.py`), repositório git temporário com specs OpenSpec:
    - extração determinística de requisitos OpenSpec (ids/fonte/cenários, arquivo sem blocos → falha, truncamento → `incomplete`);
    - agente `requisitos` para texto livre (válido, inválido → fallback + `incomplete`);
    - intake (JSON válido, ref inválida, fonte inexistente, mensagem sem alvo);
    - `plan_checks` (validação/limite/comando inválido → vazio; execução desabilitada pula testador);
    - gate: payload `validation_approval`, recusa não executa e marca `rejected`, aprovação executa (`echo ok`/comando Python portável), timeout, env sem segredos, auditoria `surface=validation`, saída truncada;
    - inspetor/adversario: JSON válido, citação fora do worktree/arquivo inexistente descartada, `supported` sem citação → `insufficient`, `gap` sem citação → `uncertain`, exceção/JSON inválido isolado;
    - juiz: todas as regras (conforme, não conforme por check/contradição/gap, inconclusivo por evidência ausente/incerteza/check recusado/erro, `incomplete` impede `aprovado`) e portão global;
    - relatório: seções, commits, citações, checks, limitações; salvamento no workspace da thread com `thread_id` no contexto; truncamento inline; cleanup em sucesso/falha; eventos `validation` emitidos (stream custom via grafo pai ou invocação direta capturando writer com fake).
  - `tests/test_router.py`: prompt com 4 rotas e critério de validação, sinônimos, fallback textual, rota `validation` retornada; testes de 3 rotas ajustados.
  - `tests/test_graph.py`: `SUBGRAPH_REGISTRY` inclui `validation`; `/api/graph` (via servidor) contém `validation_run`; roteamento para `validation` com modelo roteirizado.
  - `tests/test_server.py`: streaming com `subgraphs=True` preserva token/tool/subtask; evento `validation` de subgrafo aninhado chega no SSE e no trace; `validation_approval` vira evento `approval`, persiste em `pending_approval`/409, retoma com `Command(resume=bool)` e conclui com o relatório no `done` (usando subgrafo de validação real com modelo fake e repo temp, ou subgrafo fake compilado equivalente para o teste de transporte).
  - `tests/test_cli_approval.py`: `validation_approval` listado (comandos/commit) e decisão booleana retoma.
  - Frontend: sem suíte unitária; verificação por `npm run lint` (oxlint) e `npm run build` (tsc + vite) no `web/`; teste manual/e2e opcional fica fora do CI.
- **Documentação**: README ganha seção de Validação em worktrees (fluxo, papéis, segurança, env vars, estrutura com `worktrees.py`/`validation.py` e testes), diagrama do grafo com `validation_run`, e `.env.example` recebe as novas variáveis comentadas.
- **Validação OpenSpec**: `npx -y @fission-ai/openspec@latest validate validacao-inteligente-worktrees` (sem erros; warnings cosméticos de tamanho são conhecidos).

## Risks / Trade-offs

- **Falso `conforme`/`nao_conforme` por LLM** → juiz determinístico exige citação válida do inspetor, `no_gap` explícito do adversário e todos os checks vinculados aprovados; citação inválida é descartada e rebaixa o parecer; regras fixas e testadas; prompts conservadores.
- **Executar verificações executa código da implementação no host** → aprovação humana explícita única listando comando/commit/base antes de qualquer execução; timeout com kill da árvore; ambiente sem segredos; cwd restrito ao worktree descartável; auditoria; recusa não executa nada; `VALIDATION_EXECUTE_CHECKS=false` desliga a fase. Risco residual: código aprovado roda com privilégios do usuário e pode acessar rede/arquivos fora do worktree — aceito e documentado (sandbox Docker fica como evolução futura).
- **Worktree órfão se o processo morrer durante pausa de aprovação** → limpeza em todos os caminhos terminais (sucesso, falha, recusa, retomada); diretório sob raiz gerenciada e `git worktree prune` na limpeza; caminho retido é reportado nas limitações; diretórios órfãos são seguros de remover manualmente (`git worktree prune` + apagar a pasta).
- **`subgraphs=True` altera o formato dos chunks do stream do servidor** → normalização explícita da tripla `(ns, mode, chunk)` com `ns == ()` preservando todo o comportamento atual; teste de regressão para token/tool/subtask/approval/done; chunks de subgrafos aninhados filtrados.
- **`recursion_limit` insuficiente para validações grandes** → `validation_recursion_limit(settings)` proporcional a `max_requirements`/`max_checks` aplicado no servidor/CLI; testes com múltiplos requisitos e rodadas de fan-out.
- **Extração de ref/fonte pelo LLM erra** → resolução determinística de git rejeita ref inválida e devolve mensagem explicativa; intake pede refs explícitas e não inventa; usuário pode reenviar com ref/fonte claras; specs OpenSpec são localizadas deterministicamente por nome.
- **Parser de requisitos OpenSpec diverge do formato** → parser tolerante a headings extras, limite de requisitos com `incomplete`, fallback para agente `requisitos`/texto; specs existentes do repo usam o formato `### Requirement:`/`#### Scenario:`.
- **Custo/latência** (intake + requisitos + testador + 2 workers por requisito + checks) → orçamento por worker, paralelismo limitado, `VALIDATION_MAX_REQUIREMENTS`/`VALIDATION_EXECUTE_CHECKS` configuráveis; juiz/relatório/limpeza sem LLM; falhas não repetem trabalho.
- **Superfície de UI extra** → mudanças mínimas e aditivas (tipos, modal, linha/trace); build e lint do frontend no CI.
- **Dependência de `git` no host/CI** → `git` presente no ambiente de desenvolvimento e nos runners Ubuntu do CI; testes de worktree fazem skip se `git` ausente; erro amigável em runtime quando não encontrado.
- **README/`.env.example` desatualizados** → atualização faz parte da mesma mudança (tarefas com verificação documental).

## Migration Plan

1. Adicionar settings/config e `.env.example`; criar `worktrees.py` e `make_scoped_read_tools` em `files.py` com testes (D2/D3/D11).
2. Refatorar `terminal.py` para `execute_command`/`child_env`/`kill_tree` mantendo `run_terminal` idêntico; testes de regressão (D5).
3. Implementar `validation.py`: papéis/loop ReAct, intake, worktree, requirements, plan_checks, gate, run_checks, supervisor/workers, judge, cleanup, report, eventos (D3–D8), com testes offline.
4. Integrar no router/grafo (`VALIDATION_ROUTE`, `SUBGRAPH_REGISTRY`, prompt/sinônimos/fallback), servidor (`subgraphs=True`, `validation` SSE/trace, `APPROVAL_TYPES`, `recursion_limit`) e CLI (aprovação + recursion limit); testes de router/grafo/servidor/CLI (D9/D10).
5. Atualizar UI (`types.ts`, `ApprovalModal.tsx`, `App.tsx`, `TraceView.tsx`) e verificar lint/build.
6. Atualizar README e validar a mudança com OpenSpec + suítes completas (`uv run pytest -q`, `uv run ruff check .`, `npm run lint`, `npm run build`, `uv run darwin --graph`).
7. Rollback: reverter o commit da mudança; sem migração de dados, banco ou persistência; worktrees criados são temporários e removíveis. Nenhuma variável nova é obrigatória (todas têm default).

## Open Questions

Nenhuma bloqueante. Itens diferidos para mudanças futuras: validação de PRs remotos (fetch/GitHub), execução de checks em container isolado, correção automática da implementação, tool de validação no agente ReAct e ajuste fino de prompts com e2e real.
