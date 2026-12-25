<#
Darwin - launcher de desenvolvimento e testes (Windows).

Uso:
  .\agent.ps1                 conversa interativa
  .\agent.ps1 ask "..."       pergunta unica
  .\agent.ps1 research "..."  deep research direto (relatorio com fontes)
  .\agent.ps1 test            suite de testes (pytest)
  .\agent.ps1 smoke           smoke ao vivo da sandbox (exige Docker)
  .\agent.ps1 image           constroi a imagem da sandbox
  .\agent.ps1 graph           imprime o grafo do agente
  .\agent.ps1 studio          LangGraph Studio (langgraph dev local)
  .\agent.ps1 web             servidor web (FastAPI + frontend buildado)
  .\agent.ps1 deps            sincroniza dependencias (uv sync)
  .\agent.ps1 setup           deps + image (primeira vez)
  .\agent.ps1 validate        valida as specs OpenSpec
  .\agent.ps1 audit           mostra o log de auditoria do terminal
  .\agent.ps1 help            esta ajuda

Dica: use .\agent.cmd como alternativa quando a ExecutionPolicy
bloquear scripts (.cmd aplica Bypass automaticamente).
#>
param(
    [Parameter(Position = 0)]
    [string]$Command = "agent",
    [Parameter(Position = 1)]
    [string]$Arg = ""
)

function Show-Usage {
    Get-Content -Path (Join-Path $PSScriptRoot "agent.ps1") -TotalCount 21
}

switch ($Command.ToLower()) {
    "agent"    { uv run darwin }
    "chat"     { uv run darwin }
    "ask"      {
        if (-not $Arg) { Write-Output 'Uso: .\agent.ps1 ask "sua pergunta"'; break }
        uv run darwin --query $Arg
    }
    "research" {
        if (-not $Arg) { Write-Output 'Uso: .\agent.ps1 research "tema"'; break }
        uv run darwin --query "use deep_research para: $Arg"
    }
    "test"     { uv run pytest -q }
    "smoke"    { uv run python scripts/smoke_sandbox.py }
    "image"    { uv run python scripts/build_sandbox_image.py }
    "graph"    { uv run darwin --graph }
    "studio"   { uv run langgraph dev }
    "web"      { uv run darwin-web }
    "deps"     { uv sync }
    "setup"    { uv sync; uv run python scripts/build_sandbox_image.py }
    "validate" { npx -y "@fission-ai/openspec@latest" validate --all }
    "audit"    {
        $log = Join-Path $env:USERPROFILE ".darwin\terminal_audit.log"
        if (Test-Path $log) { Get-Content $log -Tail 20 -Encoding UTF8 } else { Write-Output "(sem auditoria ainda)" }
    }
    "help"     { Show-Usage }
    default    {
        Write-Output "Alvo desconhecido: $Command"
        Show-Usage
    }
}