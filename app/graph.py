"""LangGraph orchestration per the reference architecture (docs/images/reference-architecture.png):
Supervisor -> Research (search & fetch) -> Analysis (reason & plan) -> Execution (act) -> Validation -> Execution (deliver)."""
from __future__ import annotations

import time

from langgraph.graph import END, START, StateGraph

from app.agents.analysis import make_analysis
from app.agents.execution import make_execution
from app.agents.research import make_research
from app.agents.supervisor import WORKERS, make_supervisor
from app.runtime import GraphState, Runtime, now_iso, step
from app.validation import validate


def make_validate(rt: Runtime):
    def validator(state: GraphState) -> dict:
        t0, started = time.monotonic(), now_iso()
        snap = state["snapshot"]
        analysis = state.get("analysis")
        drafts = analysis.findings if analysis else []
        report = validate(drafts, state.get("check_findings", []), snap, rt.settings.limits.max_findings)
        return {"validation": report,
                "steps": [step("validate", "validator", t0, started,
                               detail=f"ai={report.ai_total} supported={report.ai_supported} "
                                      f"deterministic={report.deterministic} ratio={report.evidence_ratio}")]}
    return validator


def build_graph(rt: Runtime):
    g = StateGraph(GraphState)
    g.add_node("supervisor", make_supervisor(rt))
    g.add_node("research", make_research(rt))
    act, deliver = make_execution(rt)
    g.add_node("analysis", make_analysis(rt))
    g.add_node("execution", act)
    g.add_node("validate", make_validate(rt))
    g.add_node("deliver", deliver)
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: s["next"], {w: w for w in WORKERS})
    for worker in ("research", "analysis", "execution", "validate"):
        g.add_edge(worker, "supervisor")
    g.add_edge("deliver", END)
    return g.compile()
