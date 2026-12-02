"""Supervisor Agent: interprets intent (model) and routes the workflow (deterministic, auditable)."""
from __future__ import annotations

import time

from app.agents.config import load_agent
from app.contracts import ALL_CATEGORIES, WorkflowPlan
from app.logging_setup import log
from app.runtime import GraphState, Runtime, now_iso, step

WORKERS = ("research", "analysis", "execution", "validate", "deliver")


def make_supervisor(rt: Runtime):
    cfg = load_agent("supervisor")

    def plan(state: GraphState) -> dict:
        req = state["request"]
        t0, started = time.monotonic(), now_iso()
        try:
            msgs = cfg.prompt("plan").format_messages(
                request=req.request, categories=", ".join(req.categories or []) or "none",
                success_criteria=req.success_criteria or "none")
            p = rt.router.structured("supervisor", cfg.meta["model_task"], msgs, WorkflowPlan)
            cats = [c for c in p.categories if c in ALL_CATEGORIES] or list(ALL_CATEGORIES)
            if req.categories:  # caller's explicit choice wins
                cats = list(req.categories)
            p.categories = cats
            return {"plan": p, "plan_source": "model",
                    "steps": [step("plan", "supervisor", t0, started, detail=f"categories={cats}")]}
        except Exception as exc:  # noqa: BLE001
            cats = list(req.categories or ALL_CATEGORIES)
            p = WorkflowPlan(categories=cats, focus=req.request[:300], in_scope=True,
                             rationale="Fallback plan: model planning failed.")
            return {"plan": p, "plan_source": "fallback", "errors": [f"supervisor.plan: {type(exc).__name__}: {exc}"],
                    "steps": [step("plan", "supervisor", t0, started, "error", exc)]}

    def supervisor(state: GraphState) -> dict:
        update: dict = {}
        if state.get("plan") is None:
            update = plan(state)
            state = {**state, **update}
        nxt, why = decide(state, rt)
        log.info("route", extra={"event": "route", "agent": "supervisor", "step": nxt,
                                 "execution_id": state.get("execution_id")})
        if nxt == "analysis" and state.get("validation") is not None:
            v = state["validation"]
            bad = [f"- {f.title} ({f.file_path}): {f.verification_note}" for f in v.findings
                   if f.source == "analysis_agent" and f.verification_status.value == "unverified"]
            update["feedback"] = ("Validation feedback from the previous attempt: these findings could not be verified "
                                  "against the repository. Cite only files shown in the excerpts and copy quotes exactly.\n"
                                  + "\n".join(bad[:20]))
        update["next"] = nxt
        update["route_log"] = [f"supervisor -> {nxt}: {why}"]
        return update

    return supervisor


def decide(state: GraphState, rt: Runtime) -> tuple[str, str]:
    """Conditional routing, following the reference architecture:
    Research (search & fetch) -> Analysis (reason & plan) -> Execution (act) -> Validation -> Execution (deliver).
    Pure function of state, so it is testable; every decision is logged to evidence.json."""
    lim = rt.settings.limits
    if state.get("fatal"):
        return "deliver", "fatal error recorded"
    p = state.get("plan")
    if p is not None and not p.in_scope:
        return "deliver", "request is not a repository assessment"
    if rt.past_deadline():
        return "deliver", "execution deadline reached"
    if not state.get("research_done"):
        return "research", "repository not yet researched"
    attempts = state.get("analysis_attempts", 0)
    if state.get("analysis") is None and attempts <= lim.analysis_retries:
        return "analysis", "analysis and execution plan pending"
    if not state.get("checks_done"):
        return "execution", "execution plan ready; run approved checks"
    if state.get("validation") is None:
        return "validate", "results not yet validated"
    v = state["validation"]
    if v.ai_total and v.evidence_ratio < lim.min_evidence_ratio and attempts <= lim.analysis_retries:
        return "analysis", f"evidence ratio {v.evidence_ratio} below {lim.min_evidence_ratio}; bounded re-analysis"
    return "deliver", "work complete"
