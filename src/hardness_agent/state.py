"""Estado compartilhado entre os nos do grafo."""

from __future__ import annotations

from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    """Estado do agente: historico de mensagens acumulado pelo reducer."""

    messages: Annotated[list[AnyMessage], add_messages]
