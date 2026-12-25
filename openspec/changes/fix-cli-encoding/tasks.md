# Tasks

## 1. Implementação e verificação

- [x] 1.1 Adicionar helper `configure_output_encoding()` em `src/darwin/cli.py` (aplica `reconfigure(encoding="utf-8", errors="replace")` em stdout/stderr, tolerando streams sem o método) e chamá-lo no início de `main()`; verificação: `uv run pytest -q` verde com novos testes em `tests/test_graph.py` cobrindo (a) `reconfigure` aplicado com os kwargs corretos e (b) stream sem `reconfigure` sem exceção
- [x] 1.2 Reproduzir o cenário original e validar a correção no ambiente que travou (pipe cp1252, sem `PYTHONIOENCODING`): `uv run darwin --no-reasoning --query "responda exatamente com: teste ✅"`; verificação: comando termina sem traceback/`UnicodeEncodeError` e com exit code 0

## Workflow follow-up

- Archive da mudança `fix-cli-encoding` após revisão do usuário (move o delta ADDED para `openspec/specs/agente-base/spec.md`, que passa a 9 requisitos).