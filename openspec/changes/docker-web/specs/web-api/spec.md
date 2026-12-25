# web-api Spec Delta

## MODIFIED Requirements

### Requirement: Uso local single-user

O servidor SHALL escutar apenas em interfaces locais: bind em `127.0.0.1` por padrão no host (host configurável via `DARWIN_WEB_HOST`, porta via `DARWIN_WEB_PORT`, padrão 8000) e, em implantação containerizada, bind na interface do container com publicação restrita a `127.0.0.1` no host. O servidor SHALL não exigir autenticação no MVP; o uso remoto/exposto SHALL ficar documentado como fora do escopo.

#### Scenario: Bind local no host
- **WHEN** o servidor inicia sem configuração extra (executando no host)
- **THEN** ele escuta apenas em 127.0.0.1 na porta configurada

#### Scenario: Publicação local em container
- **WHEN** o app roda em container via compose
- **THEN** a API é publicada apenas em 127.0.0.1 do host (inalcançável pela LAN)