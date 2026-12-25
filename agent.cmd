@echo off
rem Darwin - atalho para agent.ps1 sem friccao de ExecutionPolicy.
rem Uso: agent.cmd [alvo] [argumento]   (ex.: agent.cmd ask "o que e LangGraph?")
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0agent.ps1" %*