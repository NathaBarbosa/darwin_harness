"""Grafo ReAct explicito em LangGraph.

Estrutura:

    START -> agent --(tool calls?)--> tools -> agent -> ... -> END

- no ``agent``: invoca o LLM (com as ferramentas vinculadas) e devolve a
  mensagem gerada;
- no ``tools``: executa as chamadas de ferramenta pedidas pelo modelo
  (``ToolNode``) e devolve as mensagens de observacao;
- a aresta condicional usa ``tools_condition``: se a ultima mensagem do
  agente contem ``tool_calls`` vai para ``tools``; caso contrario, ``END``.
"""

from __future__ import annotations

from collections.abc import Sequence

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from .config import Settings, get_settings
from .llm import build_llm
from .state import AgentState
from .tools import TOOLS


def build_graph(
    model: BaseChatModel | None = None,
    tools: Sequence[BaseTool] | None = None,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
    system_prompt: str | None = None,
    settings: Settings | None = None,
):
    """Monta e compila o grafo ReAct.

    Args:
        model: chat model a usar; por padrao cria o modelo NVIDIA (`build_llm`).
        tools: ferramentas expostas ao modelo; por padrao ``TOOLS``.
        checkpointer: persistencia do estado por ``thread_id``; por padrao
            ``InMemorySaver`` (memoria do processo).
        system_prompt: instrucoes de sistema; por padrao vem das settings.
        settings: configuracao; por padrao ``get_settings()``.
    """
    settings = settings or get_settings()
    tool_list = list(TOOLS) if tools is None else list(tools)
    model = model or build_llm(settings)
    system_prompt = system_prompt if system_prompt is not None else settings.system_prompt

    model_with_tools = model.bind_tools(tool_list) if tool_list else model

    def call_model(state: AgentState) -> dict:
        messages = list(state.get("messages", []))
        if system_prompt and not (messages and isinstance(messages[0], SystemMessage)):
            messages.insert(0, SystemMessage(content=system_prompt))
        response = model_with_tools.invoke(messages)
        return {"messages": [response]}

    builder = StateGraph(AgentState)
    builder.add_node("agent", call_model)
    builder.add_edge(START, "agent")

    if tool_list:
        builder.add_node("tools", ToolNode(tool_list))
        builder.add_conditional_edges(
            "agent",
            tools_condition,
            {"tools": "tools", END: END},
        )
        builder.add_edge("tools", "agent")
    else:
        builder.add_edge("agent", END)

    return builder.compile(checkpointer=checkpointer or InMemorySaver())


def build_agent():
    """Entrypoint sem argumentos para o LangGraph Studio / ``langgraph dev``.

    Usa as configuracoes do ambiente (``.env``) e as ferramentas padrao.
    """
    return build_graph()
