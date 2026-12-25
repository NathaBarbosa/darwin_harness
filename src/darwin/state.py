"""Estado compartilhado entre os nos do grafo."""

from __future__ import annotations

from typing import Annotated, NotRequired, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    """Estado do agente: historico de mensagens + decisão de roteamento."""

    messages: Annotated[list[AnyMessage], add_messages]
    route: NotRequired[str]  # decisão do nó router ("agent" ou nome de subgrafo)
    route_reason: NotRequired[str]  # motivo curto da triagem do router (opcional)
