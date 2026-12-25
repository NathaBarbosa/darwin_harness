# agente-base Spec Delta

## ADDED Requirements

### Requirement: Fluxo de aprovação no CLI

Quando o grafo pausar com `interrupt` de aprovação de comando, a CLI SHALL imprimir o comando pendente, solicitar confirmação y/n via stdin (nos modos interativo e `--query`) e retomar o grafo com `Command(resume=...)`, continuando o streaming da resposta no mesmo turno; a conversa SHALL prosseguir normalmente após a decisão.

#### Scenario: Aprovação no modo interativo
- **WHEN** o agente pede `run_terminal` e o usuário digita `s`/`y` na confirmação
- **THEN** o grafo retoma, o comando é executado e a resposta continua a ser impressa no mesmo turno

#### Scenario: Recusa no modo --query
- **WHEN** em `uv run darwin --query "..."` o usuário responde `n` à confirmação
- **THEN** o grafo retoma com recusa, o modelo recebe a mensagem de recusa e o CLI encerra após a resposta final