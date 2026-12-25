# Darwin - atalhos de desenvolvimento e testes (GNU make).
# No Windows sem make, o equivalente e: .\agent.ps1 <alvo>
#   (ex.: .\agent.ps1 ask "o que e LangGraph?")

UV := uv
PY := $(UV) run python

.DEFAULT_GOAL := help
.PHONY: help setup deps agent ask test smoke image graph studio web web-dev validate audit clean

help: ## Lista os alvos
	@echo Alvos do Darwin:
	@echo   make setup     - deps + imagem da sandbox (primeira vez)
	@echo   make agent     - conversa interativa
	@echo   make ask Q=... - pergunta unica (ex.: make ask Q="o que e LangGraph?")
	@echo   make test      - suite de testes (pytest)
	@echo   make smoke     - smoke ao vivo da sandbox (exige Docker)
	@echo   make image     - constroi a imagem da sandbox
	@echo   make graph     - imprime o grafo do agente
	@echo   make studio    - LangGraph Studio (langgraph dev local)
	@echo   make web       - servidor web (FastAPI + frontend buildado)
	@echo   make web-dev   - frontend em dev (Vite; requer 'make web' ativo)
	@echo   make validate  - valida as specs OpenSpec
	@echo   make audit     - mostra o log de auditoria do terminal
	@echo   make clean     - remove caches (.pytest_cache, __pycache__)

deps: ## Instala/sincroniza dependencias
	$(UV) sync

setup: deps ## Dependencias + imagem da sandbox
	$(PY) scripts/build_sandbox_image.py

agent: ## Conversa interativa com o Darwin
	$(UV) run darwin

ask: ## Pergunta unica: make ask Q="sua pergunta"
	$(UV) run darwin --query "$(Q)"

test: ## Roda a suite de testes
	$(UV) run pytest -q

smoke: ## Smoke ao vivo da sandbox (exige Docker)
	$(PY) scripts/smoke_sandbox.py

image: ## Constroi a imagem da sandbox (darwin-sandbox)
	$(PY) scripts/build_sandbox_image.py

graph: ## Imprime o grafo (Mermaid/ASCII)
	$(UV) run darwin --graph

studio: ## LangGraph Studio (langgraph dev local)
	$(UV) run langgraph dev

web: ## Servidor web (FastAPI + frontend buildado)
	$(UV) run darwin-web

web-dev: ## Frontend em dev (Vite) - requer 'make web' em outro terminal
	cd web && npm run dev

validate: ## Valida as specs OpenSpec
	npx -y @fission-ai/openspec@latest validate --all

audit: ## Log de auditoria do terminal (ultimas linhas)
	$(PY) -c "from pathlib import Path; p = Path.home()/'.darwin'/'terminal_audit.log'; print(p.read_text(encoding='utf-8')[-2000:] if p.exists() else '(sem auditoria ainda)')"

clean: ## Remove caches
	$(PY) -c "import shutil; from pathlib import Path; [shutil.rmtree(x, ignore_errors=True) for x in [Path('.pytest_cache'), *[p for p in Path('.').rglob('__pycache__') if '.venv' not in p.parts]]]"