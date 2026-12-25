# agente-base Spec Delta

## REMOVED Requirements

### Requirement: Sandbox de execução de Python

**Reason**: Movido integralmente para a nova capability `sandbox-execucao` (mudança `robust-sandbox`), onde a sandbox se torna um domínio próprio com requisitos estendidos: imagem custom com numpy/pandas, hardening adicional (não-root, no-new-privileges, cap-drop ALL, tmpfs limitado), workspace persistente por `thread_id` e limites de recursos por chamada.

**Migration**: Após o archive, o comportamento da tool `run_python` passa a ser especificado em `openspec/specs/sandbox-execucao/spec.md`. Para consumidores não há mudança de uso: a tool permanece registrada em `TOOLS` e o schema da tool continua compatível (apenas parâmetros opcionais são adicionados). Ajuste operacional único: construir a imagem padrão (`scripts/build_sandbox_image.py`) ou definir `SANDBOX_IMAGE=python:3.13-slim` no `.env` para o comportamento antigo (sem numpy/pandas).