"""Grafo ReAct explícito em LangGraph com roteamento automático de tarefas.

Estrutura:

    START -> router --(tarefa de pesquisa?)--> deep_research_run -> END
              \\--(tarefa composta?)--> orchestrator_run -> END
               \\--(validação git?)--> validation_run -> END
                \\--(resto)--> agent --(tem tool_calls?)--> tools -> agent -> ... -> END
                         \\--(não tem)--------------------------> END

- no ``router``: triagem da última mensagem human
  (:func:`~darwin.router.triage_task`) e grava a rota e o motivo no estado
  (canais ``route`` e ``route_reason``); nome não registrado ou falha cai no
  ``agent`` (fallback seguro);
- no ``agent``: invoca o LLM (com as ferramentas vinculadas) e devolve a
  mensagem gerada;
- no ``tools``: executa as chamadas de ferramenta pedidas pelo modelo
  (``ToolNode``) e devolve as mensagens de observação;
- ``deep_research_run``: subgrafo de pesquisa roteado (registro
  ``SUBGRAPH_REGISTRY``) — responde o turno com o relatório;
- ``orchestrator_run``: subgrafo orquestrador (registro
  ``SUBGRAPH_REGISTRY``) — planeja, despacha subtarefas em paralelo e
  responde o turno com a síntese;
- ``validation_run``: subgrafo de validação inteligente em worktrees (registro
  ``SUBGRAPH_REGISTRY``) — valida uma implementação git contra requisitos,
  podendo pausar no gate ``validation_approval`` e respondendo com o
  relatório;
- a aresta condicional do ``agent`` usa ``tools_condition``: se a última
  mensagem do agente contém ``tool_calls`` vai para ``tools``; caso
  contrário, ``END``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from .config import Settings, get_settings
from .llm import build_llm
from .orchestrator import build_orchestrator_node
from .research import build_research_node
from .router import AGENT_ROUTE, triage_task
from .state import AgentState
from .tools import TOOLS
from .validation import build_validation_graph

# Registro de subgrafos por tarefa (design D3 do task-router): nome da rota
# -> fábrica do nó. Novos subgrafos plugam aqui sem alterar o roteamento.
SUBGRAPH_REGISTRY: dict[str, Callable[..., Any]] = {
    "deep_research": build_research_node,
    "orchestrator": build_orchestrator_node,
    "validation": build_validation_graph,
}


def build_graph(
    model: BaseChatModel | None = None,
    tools: Sequence[BaseTool] | None = None,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
    system_prompt: str | None = None,
    settings: Settings | None = None,
    router_model: BaseChatModel | None = None,
    research_model: BaseChatModel | None = None,
):
    """Monta e compila o grafo com roteamento automático.

    Args:
        model: chat model a usar; por padrao cria o modelo NVIDIA (`build_llm`).
        tools: ferramentas expostas ao modelo; por padrao ``TOOLS``.
        checkpointer: persistencia do estado por ``thread_id``; por padrao
            ``InMemorySaver`` (memoria do processo).
        system_prompt: instrucoes de sistema; por padrao vem das settings.
        settings: configuracao; por padrao ``get_settings()``.
        router_model: modelo da classificação do router (DI de testes);
            por padrao o modelo principal.
        research_model: modelo do subgrafo de pesquisa roteado (DI de
            testes); por padrao o subgrafo cria o seu via ``build_llm``.
    """
    settings = settings or get_settings()
    tool_list = list(TOOLS) if tools is None else list(tools)
    model = model or build_llm(settings)
    system_prompt = system_prompt if system_prompt is not None else settings.system_prompt
    classifier = router_model or model

    model_with_tools = model.bind_tools(tool_list) if tool_list else model

    def call_model(state: AgentState) -> dict:
        messages = list(state.get("messages", []))
        if system_prompt and not (messages and isinstance(messages[0], SystemMessage)):
            messages.insert(0, SystemMessage(content=system_prompt))
        response = model_with_tools.invoke(messages)
        return {"messages": [response]}

    def route_task(state: AgentState) -> dict:
        """Tria a última mensagem human e grava a rota e o motivo no estado."""
        messages = list(state.get("messages", []))
        text = ""
        for message in reversed(messages):
            if getattr(message, "type", "") == "human":
                content = getattr(message, "content", "")
                text = content if isinstance(content, str) else str(content)
                break
        decision = triage_task(
            text, classifier, max_subtasks=settings.orchestrator_max_subtasks
        )
        route = decision.route
        if route not in SUBGRAPH_REGISTRY:
            route = AGENT_ROUTE  # fallback seguro: só rotas registradas ou agent
        return {"route": route, "route_reason": decision.reason}

    builder = StateGraph(AgentState)
    builder.add_node("router", route_task)
    builder.add_node("agent", call_model)

    subgraph_nodes: dict[str, str] = {}
    for name, factory in SUBGRAPH_REGISTRY.items():
        node_name = f"{name}_run"
        # Subgrafos usam o modelo dedicado de testes quando fornecido; senão o
        # próprio modelo principal (evita segundo build_llm e viabiliza DI).
        builder.add_node(node_name, factory(settings=settings, model=research_model or model))
        subgraph_nodes[name] = node_name

    builder.add_edge(START, "router")
    builder.add_conditional_edges(
        "router",
        lambda state: state.get("route", AGENT_ROUTE),
        {**subgraph_nodes, AGENT_ROUTE: "agent"},
    )
    for node_name in subgraph_nodes.values():
        builder.add_edge(node_name, END)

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