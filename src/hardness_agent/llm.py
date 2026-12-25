"""Fabrica do modelo de linguagem (NVIDIA NIM via ``langchain-nvidia-ai-endpoints``)."""

from __future__ import annotations

from typing import Any

from langchain_nvidia_ai_endpoints import ChatNVIDIA

from .config import Settings, get_settings


def build_llm(settings: Settings | None = None) -> ChatNVIDIA:
    """Cria o ``ChatNVIDIA`` configurado para o modelo Qwen 4.

    Parametros vindos do ambiente: ``MODEL_NAME``, ``MODEL_TEMPERATURE``,
    ``MODEL_TOP_P``, ``MODEL_MAX_COMPLETION_TOKENS`` e ``MODEL_ENABLE_THINKING``
    (quando ativo, envia ``chat_template_kwargs={"enable_thinking": True}`` no
    payload da requisicao, como na referencia de uso).
    """
    settings = settings or get_settings()
    if not settings.nvidia_api_key:
        raise RuntimeError(
            "NVIDIA_API_KEY nao configurada. Copie `.env.example` para `.env` "
            "e preencha a chave da NVIDIA."
        )

    model_kwargs: dict[str, Any] = {}
    if settings.enable_thinking:
        model_kwargs["chat_template_kwargs"] = {"enable_thinking": True}

    kwargs: dict[str, Any] = {
        "model": settings.model_name,
        "api_key": settings.nvidia_api_key,
        "temperature": settings.model_temperature,
        "top_p": settings.model_top_p,
        "max_completion_tokens": settings.model_max_completion_tokens,
        "model_kwargs": model_kwargs,
    }
    if settings.nvidia_base_url:
        kwargs["base_url"] = settings.nvidia_base_url

    return ChatNVIDIA(**kwargs)
