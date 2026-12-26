"""Configuracao carregada de variaveis de ambiente / arquivo `.env`."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Carrega o .env antes de qualquer leitura do SDK do LangSmith/LangChain,
# pois LANGSMITH_TRACING, LANGSMITH_ENDPOINT, LANGSMITH_AGENT_ID etc. sao
# lidos diretamente do ambiente pelo SDK.
load_dotenv()

DEFAULT_SYSTEM_PROMPT = (
    "Voce e um assistente prestativo e direto. "
    "Use as ferramentas disponiveis quando elas ajudarem a responder com precisao. "
    "Responda no idioma do usuario."
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Configuracao da aplicacao."""

    # NVIDIA (ChatNVIDIA)
    nvidia_api_key: str | None
    nvidia_base_url: str | None
    model_name: str
    model_temperature: float
    model_top_p: float
    model_max_completion_tokens: int
    enable_thinking: bool
    system_prompt: str

    # Sandbox Docker (tool run_python)
    sandbox_image: str
    sandbox_timeout: int
    sandbox_memory: str
    sandbox_cpus: float
    sandbox_pids_limit: int
    sandbox_workspace_root: str
    sandbox_max_timeout: int
    sandbox_max_memory_mb: int
    sandbox_tmpfs_size: str

    # Terminal no host (tool run_terminal, aprovação humana por comando)
    terminal_timeout: int
    terminal_audit_log: str

    # Web (tools web_fetch / web_search, somente leitura)
    web_fetch_max_chars: int

    # Deep research (tool deep_research)
    research_max_tool_calls: int

    # LangSmith
    langsmith_tracing: bool
    langsmith_endpoint: str
    langsmith_agent_id: str | None
    langsmith_agent_environment: str

    # Tools de arquivos no host (fs-host; None = raiz do repo inferida)
    file_tools_root: str | None = None

    # Orquestração multiagente (subgrafo orquestrador; rota `orchestrator`)
    orchestrator_max_subtasks: int = 6
    orchestrator_max_parallel: int = 3
    orchestrator_max_tool_calls: int = 6

    # Validação de implementação em worktrees (subgrafo `validation`)
    validation_worktree_root: str = str(Path.home() / ".darwin" / "worktrees")
    validation_default_base: str = "origin/develop"
    validation_max_requirements: int = 12
    validation_max_parallel: int = 3
    validation_max_tool_calls: int = 6
    validation_max_checks: int = 5
    validation_command_timeout: int = 120
    validation_execute_checks: bool = True
    validation_max_diff_chars: int = 20_000


def get_settings() -> Settings:
    """Le a configuracao atual do ambiente."""
    return Settings(
        nvidia_api_key=os.getenv("NVIDIA_API_KEY"),
        nvidia_base_url=os.getenv("NVIDIA_BASE_URL") or None,
        model_name=os.getenv("MODEL_NAME", "qwen/qwen4-35b-a3b"),
        model_temperature=float(os.getenv("MODEL_TEMPERATURE", "0.5")),
        model_top_p=float(os.getenv("MODEL_TOP_P", "1")),
        model_max_completion_tokens=int(os.getenv("MODEL_MAX_COMPLETION_TOKENS", "1024")),
        enable_thinking=_env_bool("MODEL_ENABLE_THINKING", True),
        system_prompt=os.getenv("SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT),
        sandbox_image=os.getenv("SANDBOX_IMAGE", "darwin-sandbox:0.1.0"),
        sandbox_timeout=int(os.getenv("SANDBOX_TIMEOUT", "30")),
        sandbox_memory=os.getenv("SANDBOX_MEMORY", "512m"),
        sandbox_cpus=float(os.getenv("SANDBOX_CPUS", "1")),
        sandbox_pids_limit=int(os.getenv("SANDBOX_PIDS_LIMIT", "256")),
        sandbox_workspace_root=os.getenv(
            "SANDBOX_WORKSPACE_ROOT", str(Path.home() / ".darwin" / "workspaces")
        ),
        sandbox_max_timeout=int(os.getenv("SANDBOX_MAX_TIMEOUT", "120")),
        sandbox_max_memory_mb=int(os.getenv("SANDBOX_MAX_MEMORY_MB", "2048")),
        sandbox_tmpfs_size=os.getenv("SANDBOX_TMPFS_SIZE", "64m"),
        terminal_timeout=int(os.getenv("TERMINAL_TIMEOUT", "60")),
        terminal_audit_log=os.getenv(
            "TERMINAL_AUDIT_LOG", str(Path.home() / ".darwin" / "terminal_audit.log")
        ),
        web_fetch_max_chars=int(os.getenv("WEB_FETCH_MAX_CHARS", "30000")),
        research_max_tool_calls=int(os.getenv("RESEARCH_MAX_TOOL_CALLS", "12")),
        orchestrator_max_subtasks=int(os.getenv("ORCHESTRATOR_MAX_SUBTASKS", "6")),
        orchestrator_max_parallel=int(os.getenv("ORCHESTRATOR_MAX_PARALLEL", "3")),
        orchestrator_max_tool_calls=int(os.getenv("ORCHESTRATOR_MAX_TOOL_CALLS", "6")),
        validation_worktree_root=os.getenv(
            "VALIDATION_WORKTREE_ROOT", str(Path.home() / ".darwin" / "worktrees")
        ),
        validation_default_base=os.getenv("VALIDATION_DEFAULT_BASE", "origin/develop"),
        validation_max_requirements=int(os.getenv("VALIDATION_MAX_REQUIREMENTS", "12")),
        validation_max_parallel=int(os.getenv("VALIDATION_MAX_PARALLEL", "3")),
        validation_max_tool_calls=int(os.getenv("VALIDATION_MAX_TOOL_CALLS", "6")),
        validation_max_checks=int(os.getenv("VALIDATION_MAX_CHECKS", "5")),
        validation_command_timeout=int(os.getenv("VALIDATION_COMMAND_TIMEOUT", "120")),
        validation_execute_checks=_env_bool("VALIDATION_EXECUTE_CHECKS", True),
        validation_max_diff_chars=int(os.getenv("VALIDATION_MAX_DIFF_CHARS", "20000")),
        file_tools_root=os.getenv("FILE_TOOLS_ROOT") or None,
        langsmith_tracing=_env_bool("LANGSMITH_TRACING", False),
        langsmith_endpoint=os.getenv("LANGSMITH_ENDPOINT", "https://api.smith.langchain.com"),
        langsmith_agent_id=os.getenv("LANGSMITH_AGENT_ID"),
        langsmith_agent_environment=os.getenv("LANGSMITH_AGENT_ENVIRONMENT", "local"),
    )
