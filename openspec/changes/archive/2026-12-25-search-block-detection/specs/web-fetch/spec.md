# web-fetch Spec Delta

## MODIFIED Requirements

### Requirement: Busca web

A tool `web_search` SHALL consultar o endpoint HTML do DuckDuckGo (`html.duckduckgo.com/html/?q=...`) e devolver os `max_results` primeiros resultados (padrão 5) com título, URL e trecho. Erros de rede, de parsing e bloqueio anti-bot SHALL devolver mensagem amigável descritiva, sem exceção para o grafo: desafio anti-bot SHALL ser reportado como bloqueio explícito — nunca como "nenhum resultado" — com orientação para fontes alternativas.

#### Scenario: Busca com resultados
- **WHEN** o agente chama `web_search` com uma consulta e a rede responde
- **THEN** a tool devolve até `max_results` itens com título, URL e trecho

#### Scenario: Falha de rede
- **WHEN** o endpoint não responde (sem rede, timeout ou erro HTTP)
- **THEN** a tool devolve mensagem de erro descritiva, sem lançar exceção

#### Scenario: Bloqueio anti-bot explícito
- **WHEN** o endpoint responde com desafio anti-bot (ex.: HTTP 202 com página CAPTCHA, sem marcadores de resultado)
- **THEN** a tool devolve erro explícito informando o bloqueio (não "nenhum resultado") e sugerindo fontes alternativas via web_fetch