# Tasks

## 1. Detecção de bloqueio

- [ ] 1.1 Implementar a detecção de desafio anti-bot em `search_results` (`src/darwin/webfetch.py`): capturar o status HTTP da resposta; devolver `([], "Erro: busca bloqueada pelo DuckDuckGo (anti-bot/CAPTCHA)...")` com orientação para fontes alternativas via `web_fetch` quando houver HTTP 202 ou marcadores de CAPTCHA/challenge no corpo; HTTP 200 sem correspondências continua devolvendo "nenhum resultado"; verificação: novos testes em `tests/test_webfetch.py` (202+CAPTCHA → erro explícito com "bloqueada"; 200 vazio → inalterado; resultados normais → inalterado) e `uv run pytest -q` completo verde
- [ ] 1.2 Validação ao vivo contra o endpoint real: consulta antes bloqueada (ex.: "psicologia saude mental") deve devolver o erro explícito de bloqueio (o DDG continua desafiando esta máquina); verificação: execução one-shot mostrando `Erro: busca bloqueada...` em vez de "nenhum resultado"

## Workflow follow-up

- Archive após revisão (MODIFIED "Busca web" em `web-fetch`).