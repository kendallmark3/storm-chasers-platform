"""Analysis Agent: evidence-backed findings over retrieved repository excerpts."""
from __future__ import annotations

import time

from app.agents.config import load_agent
from app.contracts import AnalysisResult, ToolRecord
from app.runtime import GraphState, Runtime, now_iso, step
from app.tools.github_tools import CATEGORY_TERMS, RepoRetriever, to_documents


def make_analysis(rt: Runtime):
    cfg = load_agent("analysis")
    lim = rt.settings.limits

    def analysis(state: GraphState) -> dict:
        t0, started = time.monotonic(), now_iso()
        attempts = state.get("analysis_attempts", 0) + 1
        snap, plan, req = state["snapshot"], state["plan"], state["request"]
        research = state.get("research")
        docs = to_documents(snap)
        retriever = RepoRetriever(documents=docs, k=30, max_chars=90_000)
        query = " ".join([req.request, plan.focus] + [CATEGORY_TERMS[c] for c in plan.categories]
                         + (research.key_paths if research else []))
        excerpts = retriever.invoke(query)
        tool = ToolRecord(tool="repo_retriever", agent="analysis", ok=True,
                          detail=f"{len(excerpts)} excerpts from {len({d.metadata['path'] for d in excerpts})} files")
        rendered = "\n".join(f'<excerpt path="{d.metadata["path"]}" lines="{d.metadata["line_start"]}-'
                             f'{d.metadata["line_end"]}">\n{d.page_content}\n</excerpt>' for d in excerpts)
        det = "\n".join(f"- [{c.severity}] {c.title}" for c in state.get("check_findings", [])) or "none"
        try:
            msgs = cfg.prompt("analyze").format_messages(
                request=req.request, focus=plan.focus, categories=", ".join(plan.categories),
                research=research.model_dump_json(indent=1) if research else "Research summary unavailable.",
                deterministic=det, feedback=state.get("feedback", ""), excerpts=rendered, max_findings=lim.max_findings)
            result = rt.router.structured("analysis", cfg.meta["model_task"], msgs, AnalysisResult)
            return {"analysis": result, "analysis_attempts": attempts, "validation": None, "tools": [tool],
                    "steps": [step(f"analyze#{attempts}", "analysis", t0, started,
                                   detail=f"findings={len(result.findings)}")]}
        except Exception as exc:  # noqa: BLE001
            return {"analysis": None, "analysis_attempts": attempts, "validation": None, "tools": [tool],
                    "errors": [f"analysis#{attempts}: {type(exc).__name__}: {exc}"],
                    "steps": [step(f"analyze#{attempts}", "analysis", t0, started, "error", exc)]}

    return analysis
