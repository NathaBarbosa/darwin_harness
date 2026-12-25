"""Testes do subgrafo orquestrador multiagente (modelos/fakes offline)."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import replace
from typing import Any

os.environ["LANGSMITH_TRACING"] = "false"

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool

from darwin import orchestrator as orch
from darwin.config import get_settings
from darwin.graph import SUBGRAPH_REGISTRY, build_graph


class ScriptedChatModel(BaseChatModel):
    """Modelo falso que devolve respostas pre-definidas em sequencia."""

    responses: list[AIMessage]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
        response = self.responses[self.calls]
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=response)])


class RoutingChatModel(BaseChatModel):
    """Modelo falso cuja resposta e uma funcao das mensagens recebidas."""

    responder: Any
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "routing"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
        self.calls += 1
        message = self.responder(list(messages))
        return ChatResult(generations=[ChatGeneration(message=message)])


class FailingChatModel(BaseChatModel):
    """Modelo falso que sempre lanca excecao."""

    @property
    def _llm_type(self) -> str:
        return "failing"

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):  # noqa: ANN001
        raise RuntimeError("modelo fora do ar")


def _settings(**overrides: Any):
    base = get_settings()
    return replace(base, langsmith_tracing=False, **overrides)


def _plan_json(*subtasks: dict[str, Any]) -> str:
    return json.dumps({"subtasks": list(subtasks)}, ensure_ascii=False)


def _tool_call(name: str, args: dict[str, Any], call_id: str = "c1") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}],
    )


def _subtask(
    sid: str = "t1",
    role: str = "analista",
    objective: str = "Calcular algo",
    depends_on: list[str] | None = None,
):
    return {"id": sid, "role": role, "objective": objective, "depends_on": list(depends_on or [])}


def _worker_payload(subtask, deps=None):
    return {"task": "Tarefa original", "subtask": subtask, "deps": deps or {}}


def _last_human_text(messages) -> str:  # noqa: ANN001
    for message in reversed(messages):
        if getattr(message, "type", "") == "human":
            return str(getattr(message, "content", ""))
    return ""


# ---------------------------------------------------------------------------
# 2.1 Registro de agentes e allowlist
# ---------------------------------------------------------------------------


def test_registry_roles_expose_only_allowlisted_tools() -> None:
    expected = {
        "pesquisador": ["web_search", "web_fetch"],
        "analista": ["calculator", "run_python", "read_file", "list_dir", "find_files", "grep_files"],
        "generalista": [
            "web_search",
            "web_fetch",
            "calculator",
            "run_python",
            "read_file",
            "list_dir",
            "find_files",
            "grep_files",
        ],
    }
    assert set(orch.AGENT_SPECS) == set(expected)
    for role, names in expected.items():
        spec = orch.AGENT_SPECS[role]
        assert list(spec.tool_names) == names
        resolved = [t.name for t in orch.tools_for_role(role)]
        assert resolved == names


def test_registry_no_mutating_tools_in_any_spec() -> None:
    assert orch.MUTATING_TOOLS == {"run_terminal", "write_file", "edit_file"}
    for spec in orch.AGENT_SPECS.values():
        assert not (set(spec.tool_names) & orch.MUTATING_TOOLS), spec.name
        for forbidden in ("run_terminal", "write_file", "edit_file"):
            assert forbidden not in spec.tool_names


def test_allowlist_unknown_role_gets_no_tools() -> None:
    assert orch.tools_for_role("hacker") == []


def test_allowlist_ignores_tools_not_in_registry() -> None:
    @tool
    def web_search(query: str) -> str:
        """Busca fake."""
        return f"ok:{query}"

    # registro parcial: apenas web_search existe; web_fetch e ignorado
    tools = orch.tools_for_role("pesquisador", [web_search])
    assert [t.name for t in tools] == ["web_search"]


# ---------------------------------------------------------------------------
# 2.2 Planejador: validacao e fallback
# ---------------------------------------------------------------------------


def test_plan_validate_accepts_valid_plan_with_dependencies() -> None:
    raw = {
        "subtasks": [
            {"id": "t1", "role": "pesquisador", "objective": " Pesquisar X ", "depends_on": []},
            {"id": "t2", "role": "analista", "objective": "Calcular Y", "depends_on": ["t1"]},
        ]
    }
    plan = orch.validate_plan(raw, 6)
    assert plan == [
        {"id": "t1", "role": "pesquisador", "objective": "Pesquisar X", "depends_on": []},
        {"id": "t2", "role": "analista", "objective": "Calcular Y", "depends_on": ["t1"]},
    ]


def test_plan_validate_rejects_invalid_plans() -> None:
    valid = {"id": "t1", "role": "pesquisador", "objective": "ok", "depends_on": []}
    bad_cases: list[Any] = [
        None,
        "texto",
        {},
        {"subtasks": []},
        {"subtasks": [valid, {**valid, "id": "t2", "role": "inexistente"}]},
        {"subtasks": [valid, {**valid, "id": "t1"}]},
        {"subtasks": [{**valid, "depends_on": ["t9"]}]},
        {"subtasks": [{**valid, "depends_on": ["t1"]}]},
        {
            "subtasks": [
                {**valid, "id": "t1", "depends_on": ["t2"]},
                {**valid, "id": "t2", "depends_on": ["t1"]},
            ]
        },
        {"subtasks": [{**valid, "id": "ID INVALIDO!"}]},
        {"subtasks": [{**valid, "objective": "   "}]},
        {"subtasks": [{**valid, "depends_on": "t1"}]},
        {"subtasks": [valid, {**valid, "id": "t2"}, {**valid, "id": "t3"}]},  # limite 2
    ]
    for raw in bad_cases:
        assert orch.validate_plan(raw, 2) is None, raw


def test_plan_extract_json_tolerates_fences_and_prose() -> None:
    raw = 'Aqui está o plano:\n```json\n{"subtasks":[{"id":"t1"}]}\n```\nFim.'
    assert orch.extract_plan_json(raw) == {"subtasks": [{"id": "t1"}]}
    assert orch.extract_plan_json("sem json") is None
    assert orch.extract_plan_json("{quebrado") is None


def test_plan_planner_emits_valid_plan() -> None:
    planner = orch._make_planner(
        ScriptedChatModel(
            responses=[
                AIMessage(
                    content=_plan_json(
                        {"id": "t1", "role": "pesquisador", "objective": "Pesquisar X", "depends_on": []},
                        {"id": "t2", "role": "analista", "objective": "Calcular Y", "depends_on": ["t1"]},
                    )
                )
            ]
        ),
        _settings(),
    )
    out = planner(orch.initial_state("Tarefa composta"))
    assert [s["id"] for s in out["subtasks"]] == ["t1", "t2"]
    assert out["subtasks"][1]["depends_on"] == ["t1"]


def test_plan_fallback_on_invalid_planner_output() -> None:
    planner = orch._make_planner(
        ScriptedChatModel(responses=[AIMessage(content='{"subtasks":[{"id":"t1","role":"ninja"}]}')]),
        _settings(orchestrator_max_subtasks=2),
    )
    out = planner(orch.initial_state("Tarefa original"))
    assert out["subtasks"] == orch.fallback_plan("Tarefa original")
    assert out["subtasks"][0]["role"] == "generalista"
    assert out["subtasks"][0]["objective"] == "Tarefa original"


def test_plan_fallback_on_model_exception() -> None:
    planner = orch._make_planner(FailingChatModel(), _settings())
    out = planner(orch.initial_state("Fazer algo"))
    assert out["subtasks"][0]["role"] == "generalista"
    assert out["subtasks"][0]["id"] == "t1"


def test_plan_over_limit_falls_back() -> None:
    plan = _plan_json(
        {"id": "t1", "role": "pesquisador", "objective": "A", "depends_on": []},
        {"id": "t2", "role": "analista", "objective": "B", "depends_on": []},
    )
    planner = orch._make_planner(ScriptedChatModel(responses=[AIMessage(content=plan)]), _settings(orchestrator_max_subtasks=1))
    out = planner(orch.initial_state("Fazer A e B"))
    assert len(out["subtasks"]) == 1
    assert out["subtasks"][0]["role"] == "generalista"


# ---------------------------------------------------------------------------
# 2.3 Worker: allowlist, orcamento, excecao e resumo
# ---------------------------------------------------------------------------


def test_worker_executes_allowed_tool_and_summarizes() -> None:
    model = ScriptedChatModel(
        responses=[
            _tool_call("calculator", {"expression": "6 * 7"}, "calc1"),
            AIMessage(content="O resultado e 42."),
        ]
    )
    worker = orch._make_worker(model, _settings())
    out = worker(_worker_payload(_subtask(role="analista", objective="Calcular 6*7")))
    result = out["results"]["t1"]
    assert result["status"] == "complete"
    assert "42" in result["summary"]
    assert model.calls == 2


def test_worker_refuses_tool_outside_allowlist_as_observation() -> None:
    observations: list[str] = []

    def responder(messages):
        tool_messages = [m for m in messages if isinstance(m, ToolMessage)]
        if not tool_messages:
            return _tool_call("calculator", {"expression": "6 * 7"}, "forbidden1")
        observations.extend(str(m.content) for m in tool_messages)
        return AIMessage(content="Resumo sem usar calculator.")

    model = RoutingChatModel(responder=responder)
    worker = orch._make_worker(model, _settings())
    subtask = _subtask(role="pesquisador", objective="Pesquisar algo")
    out = worker(_worker_payload(subtask))
    result = out["results"]["t1"]
    assert result["status"] == "complete"
    assert "Resumo sem usar calculator" in result["summary"]
    assert observations and "não permitida" in observations[0]
    assert "42" not in " ".join(observations)


def test_worker_budget_limits_tool_calls_and_forces_summary() -> None:
    observations: list[str] = []

    def responder(messages):
        tool_messages = [m for m in messages if isinstance(m, ToolMessage)]
        observations.extend(str(m.content) for m in tool_messages)
        if len(tool_messages) == 0:
            return _tool_call("calculator", {"expression": "1 + 1"}, "c1")
        if len(tool_messages) == 1 and "orçamento" not in str(tool_messages[-1].content):
            return _tool_call("calculator", {"expression": "2 + 2"}, "c2")
        return AIMessage(content="Resumo parcial do que foi coletado.")

    model = RoutingChatModel(responder=responder)
    worker = orch._make_worker(model, _settings(orchestrator_max_tool_calls=1))
    out = worker(_worker_payload(_subtask(role="analista", objective="Calcular duas coisas")))
    result = out["results"]["t1"]
    assert result["status"] == "complete"
    assert "Resumo parcial" in result["summary"]
    assert any("orçamento" in obs.lower() for obs in observations)
    # a segunda chamada nao executou: nenhuma observacao com resultado "4"
    assert "4" not in [obs.strip() for obs in observations]


def test_worker_tool_exception_becomes_observation(monkeypatch) -> None:  # noqa: ANN001
    @tool
    def boom(x: str) -> str:
        """Ferramenta que explode."""
        raise RuntimeError("falha interna")

    monkeypatch.setattr(orch, "tools_for_role", lambda role, registry=None: [boom])
    observations: list[str] = []

    def responder(messages):
        tool_messages = [m for m in messages if isinstance(m, ToolMessage)]
        observations.extend(str(m.content) for m in tool_messages)
        if not tool_messages:
            return _tool_call("boom", {"x": "a"}, "b1")
        return AIMessage(content="Resumo apos falha da ferramenta.")

    model = RoutingChatModel(responder=responder)
    worker = orch._make_worker(model, _settings())
    out = worker(_worker_payload(_subtask(role="analista", objective="Usar boom")))
    result = out["results"]["t1"]
    assert result["status"] == "complete"
    assert any("Erro ao executar 'boom'" in obs for obs in observations)
    assert result["summary"] == "Resumo apos falha da ferramenta."


def test_worker_exception_becomes_error_result() -> None:
    worker = orch._make_worker(FailingChatModel(), _settings())
    out = worker(_worker_payload(_subtask(role="analista", objective="Vai falhar")))
    result = out["results"]["t1"]
    assert result["status"] == "error"
    assert "RuntimeError" in result["error"]
    assert result["summary"] == ""


def test_worker_summary_truncated_at_limit() -> None:
    long_summary = "x" * (orch.WORKER_RESULT_MAX_CHARS + 100)
    model = ScriptedChatModel(responses=[AIMessage(content=long_summary)])
    worker = orch._make_worker(model, _settings())
    out = worker(_worker_payload(_subtask(role="pesquisador", objective="Pesquisar X")))
    summary = out["results"]["t1"]["summary"]
    assert len(summary) <= orch.WORKER_RESULT_MAX_CHARS
    assert summary.endswith("...")


# ---------------------------------------------------------------------------
# 2.4 Dispatch, sintese e grafo integrado
# ---------------------------------------------------------------------------


def _planner_model(plan: str) -> ScriptedChatModel:
    return ScriptedChatModel(responses=[AIMessage(content=plan)])


def _synthesizer_model(report: str = "# Relatorio final\n\nSintese [t1]") -> ScriptedChatModel:
    return ScriptedChatModel(responses=[AIMessage(content=report)])


def _worker_by_objective(table: dict[str, str]):
    """Worker falso: escolhe o resumo pela subtarefa corrente no prompt."""

    def responder(messages):
        text = _last_human_text(messages)
        for marker, summary in table.items():
            if f"Sua subtarefa [{marker}]" in text:
                return AIMessage(content=summary)
        return AIMessage(content="Resumo padrao.")

    return RoutingChatModel(responder=responder)


def test_dispatch_select_ready_respects_dependencies_and_limit() -> None:
    subtasks = [
        _subtask("t1", "pesquisador", "A"),
        _subtask("t2", "analista", "B", ["t1"]),
        _subtask("t3", "analista", "C"),
    ]
    assert [s["id"] for s in orch.select_ready(subtasks, {}, 2)] == ["t1", "t3"]
    done_t1 = {"t1": {"status": "complete", "summary": "a", "error": ""}}
    assert [s["id"] for s in orch.select_ready(subtasks, done_t1, 1)] == ["t2"]
    assert [s["id"] for s in orch.select_ready(subtasks, done_t1, 2)] == ["t2", "t3"]
    all_done = {
        **done_t1,
        "t2": {"status": "complete", "summary": "b", "error": ""},
        "t3": {"status": "complete", "summary": "c", "error": ""},
    }
    assert orch.select_ready(subtasks, all_done, 3) == []


def test_dispatch_independent_subtasks_run_in_parallel() -> None:
    barrier = threading.Barrier(2, timeout=5)

    def responder(messages):
        text = _last_human_text(messages)
        if "Sua subtarefa [t1]" in text:
            barrier.wait()
            return AIMessage(content="resultado t1")
        if "Sua subtarefa [t2]" in text:
            barrier.wait()
            return AIMessage(content="resultado t2")
        return AIMessage(content="?")

    plan = _plan_json(
        {"id": "t1", "role": "pesquisador", "objective": "Pesquisar A", "depends_on": []},
        {"id": "t2", "role": "analista", "objective": "Calcular B", "depends_on": []},
    )
    graph = orch.build_orchestrator_graph(
        settings=_settings(orchestrator_max_parallel=2),
        planner_model=_planner_model(plan),
        worker_model=RoutingChatModel(responder=responder),
        synthesizer_model=_synthesizer_model(),
    )
    events = list(graph.stream(orch.initial_state("Tarefa paralela"), stream_mode="custom"))
    statuses = [(e["id"], e["status"]) for e in events if e.get("type") == "subtask"]
    starts = [i for i, (_, st) in enumerate(statuses) if st == "start"]
    completes = [i for i, (_, st) in enumerate(statuses) if st == "complete"]
    assert len(starts) == 2 and len(completes) == 2
    assert max(starts) < min(completes)  # ambos iniciaram antes de qualquer fim
    assert set(statuses) >= {("t1", "start"), ("t2", "start"), ("t1", "complete"), ("t2", "complete")}


def test_dispatch_dependency_waits_and_receives_result() -> None:
    seen_by_t2: list[str] = []

    def responder(messages):
        text = _last_human_text(messages)
        if "Sua subtarefa [t1]" in text:
            tool_messages = [m for m in messages if isinstance(m, ToolMessage)]
            if not tool_messages:
                return _tool_call("calculator", {"expression": "2 + 2"}, "calc1")
            return AIMessage(content="t1 calculou 4.")
        if "Sua subtarefa [t2]" in text:
            seen_by_t2.append(text)
            return AIMessage(content="t2 usou o resultado de t1.")
        return AIMessage(content="?")

    plan = _plan_json(
        {"id": "t1", "role": "analista", "objective": "Calcular 2+2", "depends_on": []},
        {"id": "t2", "role": "analista", "objective": "Usar resultado", "depends_on": ["t1"]},
    )
    graph = orch.build_orchestrator_graph(
        settings=_settings(),
        planner_model=_planner_model(plan),
        worker_model=RoutingChatModel(responder=responder),
        synthesizer_model=_synthesizer_model("# Relatorio\n\nUsou [t1] e [t2]."),
    )
    events = list(graph.stream(orch.initial_state("Tarefa dependente"), stream_mode="custom"))
    statuses = [(e["id"], e["status"]) for e in events]
    assert ("t1", "complete") in statuses and ("t2", "complete") in statuses
    assert statuses.index(("t1", "complete")) < statuses.index(("t2", "start"))
    assert seen_by_t2 and "t1 calculou 4." in seen_by_t2[0]
    assert "[t1] (complete)" in seen_by_t2[0]


def test_dispatch_dependency_with_error_still_runs_dependent() -> None:
    def responder(messages):
        text = _last_human_text(messages)
        if "Sua subtarefa [t1]" in text:
            raise RuntimeError("falha proposital")
        if "Sua subtarefa [t2]" in text:
            assert "[t1] (error)" in text and "falha proposital" in text
            return AIMessage(content="t2 seguiu sem t1.")
        return AIMessage(content="?")

    plan = _plan_json(
        {"id": "t1", "role": "analista", "objective": "Vai falhar", "depends_on": []},
        {"id": "t2", "role": "pesquisador", "objective": "Seguir adiante", "depends_on": ["t1"]},
    )
    graph = orch.build_orchestrator_graph(
        settings=_settings(),
        planner_model=_planner_model(plan),
        worker_model=RoutingChatModel(responder=responder),
        synthesizer_model=_synthesizer_model("# Relatorio\n\n[t2] concluiu; limitacao em [t1]."),
    )
    state = graph.invoke(
        orch.initial_state("Tarefa com falha"),
        config={"recursion_limit": orch.orchestrator_recursion_limit(_settings())},
    )
    results = state["results"]
    assert results["t1"]["status"] == "error"
    assert "RuntimeError" in results["t1"]["error"]
    assert results["t2"]["status"] == "complete"
    assert "t2 seguiu sem t1." in results["t2"]["summary"]


def test_dispatch_respects_max_parallel_across_rounds() -> None:
    active = 0
    peak = 0
    lock = threading.Lock()
    barrier_two = threading.Barrier(2, timeout=5)

    def responder(messages):
        text = _last_human_text(messages)
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        if "Sua subtarefa [t3]" not in text:
            barrier_two.wait()  # com 3 subtarefas e limite 2, so t1 e t2 rodam juntas
        with lock:
            active -= 1
        for sid in ("t1", "t2", "t3"):
            if f"Sua subtarefa [{sid}]" in text:
                return AIMessage(content=f"ok {sid}")
        return AIMessage(content="?")

    plan = _plan_json(
        {"id": "t1", "role": "analista", "objective": "A", "depends_on": []},
        {"id": "t2", "role": "analista", "objective": "B", "depends_on": []},
        {"id": "t3", "role": "analista", "objective": "C", "depends_on": []},
    )
    graph = orch.build_orchestrator_graph(
        settings=_settings(orchestrator_max_parallel=2, orchestrator_max_subtasks=3),
        planner_model=_planner_model(plan),
        worker_model=RoutingChatModel(responder=responder),
        synthesizer_model=_synthesizer_model("# Relatorio\n\n[t1] [t2] [t3]"),
    )
    state = graph.invoke(
        orch.initial_state("Tres tarefas"),
        config={"recursion_limit": orch.orchestrator_recursion_limit(_settings())},
    )
    assert peak == 2
    assert set(state["results"]) == {"t1", "t2", "t3"}
    assert all(r["status"] == "complete" for r in state["results"].values())


def test_synthesis_returns_model_report_with_citations() -> None:
    plan = _plan_json({"id": "t1", "role": "pesquisador", "objective": "Pesquisar X", "depends_on": []})
    report = "# Relatorio\n\nAchado relevante [t1].\n\n## Limitacoes\nNenhuma."
    graph = orch.build_orchestrator_graph(
        settings=_settings(),
        planner_model=_planner_model(plan),
        worker_model=_worker_by_objective({"t1": "Resumo t1"}),
        synthesizer_model=_synthesizer_model(report),
    )
    state = graph.invoke(orch.initial_state("Pesquisar X"))
    assert state["report"] == report


def test_synthesis_failure_uses_deterministic_fallback_with_limitations() -> None:
    plan = _plan_json({"id": "t1", "role": "analista", "objective": "Vai falhar", "depends_on": []})
    graph = orch.build_orchestrator_graph(
        settings=_settings(),
        planner_model=_planner_model(plan),
        worker_model=RoutingChatModel(responder=lambda messages: (_ for _ in ()).throw(RuntimeError("worker boom"))),
        synthesizer_model=FailingChatModel(),
    )
    state = graph.invoke(orch.initial_state("Tarefa que falha"))
    report = state["report"]
    assert "## Resultado da orquestração" in report
    assert "[t1]" in report
    assert "erro" in report
    assert "## Limitações" in report
    assert "RuntimeError: worker boom" in report


def test_graph_invalid_plan_falls_back_to_generalista() -> None:
    graph = orch.build_orchestrator_graph(
        settings=_settings(),
        planner_model=_planner_model("isto nao e um plano"),
        worker_model=_worker_by_objective({"t1": "Resumo generalista"}),
        synthesizer_model=_synthesizer_model("# Relatorio\n\nFallback [t1]."),
    )
    events = list(graph.stream(orch.initial_state("Tarefa qualquer"), stream_mode="custom"))
    planned = [e for e in events if e.get("status") == "planned"]
    assert len(planned) == 1 and planned[0]["role"] == "generalista" and planned[0]["id"] == "t1"
    state = graph.invoke(orch.initial_state("Tarefa qualquer"))
    assert state["results"]["t1"]["status"] == "complete"
    assert state["subtasks"][0]["role"] == "generalista"


# ---------------------------------------------------------------------------
# 3.1 Integracao no grafo principal (rota orchestrator + forwarding)
# ---------------------------------------------------------------------------


def _role_router_model(plan: str | None = None, report: str = "# Relatorio roteado\n\nResposta [t1]"):
    """Modelo unico para planner/worker/synthesizer, roteado pelo SystemMessage."""

    def responder(messages):
        system = next(
            (str(getattr(m, "content", "")) for m in messages if isinstance(m, SystemMessage)),
            "",
        )
        if "Você planeja uma tarefa" in system:
            return AIMessage(
                content=plan
                or _plan_json(
                    {"id": "t1", "role": "pesquisador", "objective": "Pesquisar X", "depends_on": []}
                )
            )
        if "Você sintetiza a resposta final" in system:
            return AIMessage(content=report)
        return AIMessage(content="Resumo do worker.")

    return RoutingChatModel(responder=responder)


def test_registry_includes_orchestrator_subgraph() -> None:
    assert SUBGRAPH_REGISTRY["orchestrator"] is orch.build_orchestrator_node


def test_graph_routes_composed_task_to_orchestrator_and_adds_only_final_answer() -> None:
    router_model = ScriptedChatModel(responses=[AIMessage(content="orchestrate")])
    graph = build_graph(
        model=ScriptedChatModel(responses=[]),  # agent nunca deve ser chamado
        tools=[],
        settings=_settings(),
        router_model=router_model,
        research_model=_role_router_model(),
    )
    out = graph.invoke(
        {"messages": [HumanMessage(content="compare X e Y em etapas")]},
        config={"configurable": {"thread_id": "t-orch-route"}},
    )
    assert out["route"] == "orchestrator"
    assert out["messages"][-1].content == "# Relatorio roteado\n\nResposta [t1]"
    assert [getattr(m, "type", "") for m in out["messages"]] == ["human", "ai"]


def test_graph_stream_forwards_subtask_events_from_orchestrator() -> None:
    router_model = ScriptedChatModel(responses=[AIMessage(content="orchestrate")])
    graph = build_graph(
        model=ScriptedChatModel(responses=[]),
        tools=[],
        settings=_settings(),
        router_model=router_model,
        research_model=_role_router_model(),
    )
    custom_events: list[dict] = []
    for mode, chunk in graph.stream(
        {"messages": [HumanMessage(content="compare X e Y em etapas")]},
        config={"configurable": {"thread_id": "t-orch-events"}},
        stream_mode=["custom", "messages"],
    ):
        if mode == "custom" and isinstance(chunk, dict):
            custom_events.append(chunk)
    subtask_events = [e for e in custom_events if e.get("type") == "subtask"]
    assert [(e["id"], e["status"]) for e in subtask_events] == [
        ("t1", "planned"),
        ("t1", "start"),
        ("t1", "complete"),
    ]
    assert subtask_events[-1]["preview"] == "Resumo do worker."


def test_orchestrator_node_empty_task_returns_friendly_error() -> None:
    node = orch.build_orchestrator_node(settings=_settings())
    out = node({"messages": [HumanMessage(content="   ")]})
    message = out["messages"][0]
    assert getattr(message, "type", "") == "ai"
    assert "vazia" in message.content


def test_orchestrator_node_failure_returns_friendly_error(monkeypatch) -> None:  # noqa: ANN001
    def boom(*args, **kwargs):
        raise RuntimeError("falha ao montar")

    monkeypatch.setattr(orch, "build_orchestrator_graph", boom)
    node = orch.build_orchestrator_node(settings=_settings())
    out = node({"messages": [HumanMessage(content="fazer algo")]})
    message = out["messages"][0]
    assert getattr(message, "type", "") == "ai"
    assert "Erro: a orquestração falhou" in message.content
    assert "falha ao montar" in message.content


# ---------------------------------------------------------------------------
# 2.5 Eventos de progresso (stream custom)
# ---------------------------------------------------------------------------


def test_events_stream_emits_planned_start_complete_in_order_with_truncated_preview() -> None:
    long_summary = "Z" * 900
    plan = _plan_json(
        {"id": "t1", "role": "pesquisador", "objective": "Pesquisar A", "depends_on": []},
        {"id": "t2", "role": "analista", "objective": "Calcular B", "depends_on": ["t1"]},
    )
    graph = orch.build_orchestrator_graph(
        settings=_settings(),
        planner_model=_planner_model(plan),
        worker_model=_worker_by_objective({"t1": long_summary, "t2": "ok t2"}),
        synthesizer_model=_synthesizer_model("# Relatorio"),
    )
    events = list(graph.stream(orch.initial_state("Tarefa"), stream_mode="custom"))
    assert all(e.get("type") == "subtask" for e in events)
    sequence = [(e["id"], e["status"]) for e in events]
    assert sequence == [
        ("t1", "planned"),
        ("t2", "planned"),
        ("t1", "start"),
        ("t1", "complete"),
        ("t2", "start"),
        ("t2", "complete"),
    ]
    first = events[0]
    assert first["role"] == "pesquisador"
    assert first["objective"] == "Pesquisar A"
    assert first["depends_on"] == []
    assert first["preview"] == ""
    t2_planned = events[1]
    assert t2_planned["depends_on"] == ["t1"]
    t1_complete = events[3]
    assert len(t1_complete["preview"]) <= orch.EVENT_PREVIEW_CHARS
    assert t1_complete["preview"].endswith("...")
    assert len(events[5]["preview"]) <= orch.EVENT_PREVIEW_CHARS
    assert events[5]["preview"] == "ok t2"


def test_events_emits_error_for_failed_worker() -> None:
    plan = _plan_json({"id": "t1", "role": "analista", "objective": "Falhar", "depends_on": []})
    graph = orch.build_orchestrator_graph(
        settings=_settings(),
        planner_model=_planner_model(plan),
        worker_model=FailingChatModel(),
        synthesizer_model=_synthesizer_model("# Relatorio"),
    )
    events = list(graph.stream(orch.initial_state("Tarefa"), stream_mode="custom"))
    assert [(e["id"], e["status"]) for e in events] == [
        ("t1", "planned"),
        ("t1", "start"),
        ("t1", "error"),
    ]
    error_event = events[-1]
    assert "RuntimeError" in error_event["preview"]
    assert len(error_event["preview"]) <= orch.EVENT_PREVIEW_CHARS
