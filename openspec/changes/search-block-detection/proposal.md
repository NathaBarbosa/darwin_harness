# Proposal

## Why

Operação real (deep research sobre psicologia/saúde mental) expôs a degradação documentada: o DuckDuckGo responde a esta máquina com **desafio anti-bot** (HTTP 202 + página CAPTCHA, sem resultados). Hoje `web_search` interpreta isso como "0 resultados" e devolve "nenhum resultado" — um silêncio enganoso: o modelo não consegue distinguir "não existe nada" de "estou bloqueado". O agente contornou bem (PubMed/Europe PMC via `web_fetch` — a resiliência projetada funcionou), mas a camada de busca precisa reportar a falha com honestidade para que o contorne seja mais rápido e explícito.

## What Changes

- `search_results` (`src/darwin/webfetch.py`) detecta desafio anti-bot: HTTP **202**, marcadores de CAPTCHA/challenge no corpo, ou ausência de marcadores de resultados com sinal de bloqueio → devolve **erro explícito** ("busca bloqueada pelo DuckDuckGo (anti-bot)") com orientação para fontes alternativas via `web_fetch`.
- Resultado legitimamente vazio (HTTP 200, página real sem correspondências) continua devolvendo "nenhum resultado" — comportamento preservado.
- Spec `web-fetch`: requisito "Busca web" **MODIFIED** (bloqueio explícito) + novo cenário.

## Capabilities

### New Capabilities

- Nenhuma.

### Modified Capabilities

- `web-fetch`: o requisito "Busca web" passa a exigir que desafio anti-bot seja reportado como **erro explícito de bloqueio** — nunca como "nenhum resultado" — com orientação para fontes alternativas; novo cenário "Bloqueio anti-bot explícito".

## Impact

- **Código**: `src/darwin/webfetch.py` (detecção em `search_results`); `tests/test_webfetch.py` (novos testes).
- **Comportamento**: o modelo passa a ver erro acionável (troca de fonte mais cedo); caminho de sucesso inalterado.
- **Dependências/migração**: nenhuma.
- **Fora de escopo**: engines alternativos sem chave (Bing/scraper) e API de busca com chave — mudanças futuras (o usuário fornecerá as tools de busca).