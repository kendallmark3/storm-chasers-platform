"""LangGraph orchestration: Supervisor coordinates Research, Execution and Analysis; Validation gates the result."""
from __future__ import annotations

import time

from langgraph.graph import END, START, StateGraph

from app.agents.analysis import make_analysis
from app.agents.execution import make_execution
from app.agents.research import make_research
from app.agents.supervisor import WORKERS, make_supervisor
from app.report import render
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


def make_report(rt: Runtime):
    def reporter(state: GraphState) -> dict:
        t0, started = time.monotonic(), now_iso()
        rec = step("report", "reporter", t0, started)
        artifacts = render({**state, "steps": state.get("steps", []) + [rec]}, rt)
        return {"artifacts": artifacts, "steps": [rec]}
    return reporter


def build_graph(rt: Runtime):
    g = StateGraph(GraphState)
    g.add_node("supervisor", make_supervisor(rt))
    g.add_node("research", make_research(rt))
    g.add_node("execution", make_execution(rt))
    g.add_node("analysis", make_analysis(rt))
    g.add_node("validate", make_validate(rt))
    g.add_node("report", make_report(rt))
    g.add_edge(START, "supervisor")
    g.add_conditional_edges("supervisor", lambda s: s["next"], {w: w for w in WORKERS})
    for worker in ("research", "execution", "analysis", "validate"):
        g.add_edge(worker, "supervisor")
    g.add_edge("report", END)
    return g.compile()
