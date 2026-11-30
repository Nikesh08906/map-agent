from app.core.states import AgentRole
from app.orchestration.repair import GraphNode, clean_instructions, plan_repair, repair_key

D, V, A = AgentRole.DATA, AgentRole.VISUALIZATION, AgentRole.ANALYSIS
GRAPH = [
    GraphNode("load", D, []),
    GraphNode("docs", AgentRole.DOCUMENT, []),
    GraphNode("chart", V, ["load"]),
    GraphNode("analyse", A, ["load", "docs"]),
    GraphNode("verify", AgentRole.VERIFICATION, ["load", "docs", "chart", "analyse"]),
    GraphNode("report", AgentRole.REPORT, ["verify"]),
]
LIVE = {n.key for n in GRAPH}


def test_redo_targets_and_everything_downstream() -> None:
    plan = plan_repair(GRAPH, current=LIVE, roles=[D], instructions=["Fix totals."], round_no=1)
    assert plan is not None
    assert plan.targets == ["load"]
    assert plan.clones == {
        "load": "load_r1",
        "chart": "chart_r1",
        "analyse": "analyse_r1",
        "verify": "verify_r1",
        "report": "report_r1",
    }
    # Untouched steps are reused; clones point at clones.
    assert plan.depends_on["analyse_r1"] == ["load_r1", "docs"]
    assert plan.depends_on["verify_r1"] == ["load_r1", "docs", "chart_r1", "analyse_r1"]
    assert plan.depends_on["report_r1"] == ["verify_r1"]


def test_second_round_works_on_the_live_graph() -> None:
    first = plan_repair(GRAPH, current=LIVE, roles=[A], instructions=[], round_no=1)
    assert first is not None
    graph = [
        *GRAPH,
        GraphNode("analyse_r1", A, first.depends_on["analyse_r1"]),
        GraphNode("verify_r1", AgentRole.VERIFICATION, first.depends_on["verify_r1"]),
        GraphNode("report_r1", AgentRole.REPORT, first.depends_on["report_r1"]),
    ]
    live = (LIVE - set(first.clones)) | set(first.clones.values())
    second = plan_repair(graph, current=live, roles=[A], instructions=[], round_no=2)
    assert second is not None
    assert second.clones == {
        "analyse_r1": "analyse_r2",
        "verify_r1": "verify_r2",
        "report_r1": "report_r2",
    }


def test_system_roles_and_absent_roles_do_nothing() -> None:
    assert (
        plan_repair(GRAPH, current=LIVE, roles=[AgentRole.REPORT], instructions=[], round_no=1)
        is None
    )
    assert (
        plan_repair(GRAPH, current=LIVE, roles=[AgentRole.CODING], instructions=[], round_no=1)
        is None
    )


def test_helpers() -> None:
    assert repair_key("load", 1) == "load_r1"
    assert repair_key("load_r1", 2) == "load_r2"
    assert repair_key("step_rate", 1) == "step_rate_r1"
    assert clean_instructions(["  a\n b ", "a b", "", "x" * 900]) == ["a b", "x" * 500]
