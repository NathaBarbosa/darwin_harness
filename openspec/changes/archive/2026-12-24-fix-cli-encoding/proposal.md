# Proposal

## Why

A CLI do Darwin morre com `UnicodeEncodeError` quando a resposta do modelo contém caracteres fora do code page do console (ex.: emoji em pipe/console cp1252 do Windows) — observado na validação de integração do `robust-sandbox`, quando a resposta do agente começou com "Feito! ✅". A execução do agente completa, mas o processo morre durante o `print`, perdendo o código de saída e o flush final de traces.

## What Changes

- Configurar a saída do CLI (stdout/stderr) para UTF-8 com `errors="replace"` antes do streaming: respostas com caracteres fora do code page são impressas (ou substituídas) sem crash.
- Streams sem suporte a `reconfigure` (contextos embarcados/testes) são tolerados sem erro.
- Sem mudança de comportamento, flags ou argumentos da CLI: apenas robustez da impressão.

## Capabilities

### New Capabilities

<!-- nenhuma -->

### Modified Capabilities

- `agente-base`: novo requisito **Saída Unicode segura** (delta ADDED) — garantia observável nova: a CLI completa a impressão e encerra com sucesso mesmo quando a resposta contém Unicode além do code page do console.

## Impact

- `src/darwin/cli.py` (novo helper chamado no início de `main()`), `tests/test_graph.py` (testes unitários do helper).
- Sem novas dependências; grafo, tools e config não são afetados.
- Origem: validação de integração do `robust-sandbox` (commit `79ce1b0`), em que `uv run darwin --query ...` morreu ao imprimir `✅` em pipe cp1252.