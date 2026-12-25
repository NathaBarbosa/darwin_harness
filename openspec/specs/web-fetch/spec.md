# web-fetch Specification

## Purpose

Acesso somente leitura à web para o Darwin: busca de resultados (DuckDuckGo HTML, sem API key) e leitura de páginas com extração de texto — as operações de pesquisa que alimentam o deep research, sem aprovação individual por serem read-only.

## Requirements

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

### Requirement: Leitura de página

A tool `web_fetch` SHALL executar HTTP GET da URL informada, extrair texto legível de HTML (removendo `script`/`style` e marcação), truncar em `WEB_FETCH_MAX_CHARS` (padrão 30.000) caracteres com aviso e devolver o texto com status; conteúdo binário ou não HTML SHALL devolver erro explicativo.

#### Scenario: Página HTML lida
- **WHEN** a URL devolve HTML de texto
- **THEN** a tool devolve `[fetch: ok]` com o texto extraído (sem marcação de script/style)

#### Scenario: Página grande
- **WHEN** o texto extraído excede `WEB_FETCH_MAX_CHARS`
- **THEN** o texto é cortado e um aviso informa o tamanho total

#### Scenario: Conteúdo não textual
- **WHEN** a URL devolve conteúdo binário (ex.: imagem ou PDF)
- **THEN** a tool devolve erro explicativo de tipo de conteúdo não suportado

### Requirement: Restrições de segurança (SSRF)

`web_fetch` SHALL aceitar apenas esquemas `http`/`https` e SHALL bloquear URLs que resolvam para endereços loopback, privados ou link-local, validando também cada salto de redirect (proteção SSRF contra redirecionamento para endereços internos).

#### Scenario: Endereço local bloqueado
- **WHEN** o agente chama `web_fetch` com `http://localhost/...` ou `http://127.0.0.1/...`
- **THEN** a tool devolve erro de URL bloqueada, sem executar a requisição

#### Scenario: Redirect para endereço privado bloqueado
- **WHEN** uma URL pública responde com redirect para um endereço loopback/privado
- **THEN** o redirect não é seguido e a tool devolve erro de URL bloqueada