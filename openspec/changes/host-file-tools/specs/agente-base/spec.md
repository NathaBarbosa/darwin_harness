# agente-base Spec Delta

## ADDED Requirements

### Requirement: Aprovação de escrita de arquivos no CLI

Quando o grafo pausar com `interrupt` de aprovação de escrita/edição de arquivo (tools `write_file`/`edit_file`), a CLI SHALL imprimir a operação e o caminho alvo (com preview resumido), solicitar confirmação y/n via stdin (nos modos interativo e `--query`) e retomar o grafo com `Command(resume=...)`, continuando o mesmo turno; o fluxo existente de aprovação de comando de terminal SHALL permanecer inalterado.

#### Scenario: Escrita aprovada no modo interativo
- **WHEN** o agente pede `write_file` e o usuário confirma com `s`/`y`
- **THEN** o grafo retoma, o arquivo é gravado e a resposta continua a ser impressa no mesmo turno

#### Scenario: Escrita recusada no modo --query
- **WHEN** em `uv run darwin --query "..."` o usuário responde `n` à aprovação de escrita
- **THEN** o grafo retoma com recusa, o modelo recebe a mensagem de recusa e o CLI encerra após a resposta final