"""Renders report.md, findings.json, evidence.json and summary.md from final graph state."""
from __future__ import annotations

import json
from collections import Counter

from app.contracts import ExecutionStatus, VerificationStatus
from app.runtime import GraphState, Runtime

STATUS_LABEL = {
    VerificationStatus.DETERMINISTIC: "✔ deterministically verified",
    VerificationStatus.EVIDENCE_SUPPORTED: "◐ AI assessment, evidence verified",
    VerificationStatus.UNVERIFIED: "✖ unverified — needs review",
}


def overall_status(state: GraphState) -> ExecutionStatus:
    if state.get("fatal") or state.get("snapshot") is None:
        return ExecutionStatus.FAILED
    v = state.get("validation")
    if state.get("errors") or state.get("research") is None or state.get("analysis") is None or v is None:
        return ExecutionStatus.PARTIAL
    return ExecutionStatus.SUCCEEDED


def _loc(f) -> str:
    if not f.file_path:
        return "—"
    if f.line_start:
        rng = f"{f.line_start}" + (f"-{f.line_end}" if f.line_end and f.line_end != f.line_start else "")
        return f"`{f.file_path}:{rng}`"
    return f"`{f.file_path}`"


def render(state: GraphState, rt: Runtime) -> dict[str, str]:
    req, snap, research = state["request"], state.get("snapshot"), state.get("research")
    analysis, v, plan = state.get("analysis"), state.get("validation"), state.get("plan")
    status = overall_status(state)
    findings = v.findings if v else []
    router = rt.router
    agents = sorted({s.agent for s in state.get("steps", [])})
    duration_s = round(rt.elapsed_s(), 1)

    findings_json = {
        "execution_id": state["execution_id"],
        "repository": snap.repo.full_name if snap else None,
        "commit_sha": snap.commit_sha if snap else None,
        "findings": [{
            "id": f.id, "category": f.category, "severity": f.severity, "title": f.title,
            "description": f.description, "supporting_evidence": f.evidence, "file": f.file_path,
            "line_start": f.line_start, "line_end": f.line_end,
            "verification_status": f.verification_status.value, "verification_note": f.verification_note,
            "recommended_action": f.recommended_action, "source": f.source, "tool": f.tool,
        } for f in findings],
    }

    evidence = {
        "execution_id": state["execution_id"],
        "status": status.value,
        "started_at": rt.started_at,
        "duration_seconds": duration_s,
        "request": req.model_dump(),
        "caller": state["caller"].model_dump(),
        "repository": {
            "full_name": snap.repo.full_name, "url": snap.repo.url, "commit_sha": snap.commit_sha,
            "requested_ref": req.ref, "default_branch": snap.default_branch, "visibility": snap.visibility,
            "auth_mode": snap.auth_mode, "tree_files": len(snap.tree), "tree_truncated": snap.tree_truncated,
            "files_read": sorted(snap.files), "bytes_read": rt.session.bytes_read,
            "github_requests": rt.session.client.request_count,
        } if snap else {"url": req.repo_url},
        "plan": plan.model_dump() if plan else None,
        "plan_source": state.get("plan_source"),
        "agents_invoked": agents,
        "workflow_route": state.get("route_log", []),
        "workflow_steps": [s.model_dump() for s in state.get("steps", [])],
        "tools_executed": [t.model_dump() for t in state.get("tools", [])],
        "validation": {
            "findings_total": len(findings),
            "deterministically_verified": v.deterministic if v else 0,
            "ai_findings": v.ai_total if v else 0,
            "ai_evidence_supported": v.ai_supported if v else 0,
            "unverified": v.unverified if v else 0,
            "evidence_ratio": v.evidence_ratio if v else None,
            "analysis_attempts": state.get("analysis_attempts", 0),
            "notes": v.notes if v else [],
        },
        "model_usage": {
            "calls": [c.model_dump() for c in router.calls],
            "input_tokens": sum(c.input_tokens for c in router.calls),
            "output_tokens": sum(c.output_tokens for c in router.calls),
            "estimated_cost_usd": router.estimated_cost,
            "models_used": sorted({c.model_id for c in router.calls if c.ok}),
            "cost_basis": "on-demand list prices from config/models.yaml; estimate only",
        },
        "limits": rt.settings.limits.__dict__,
        "errors": state.get("errors", []),
    }

    # ---------------- report.md
    L: list[str] = []
    title = snap.repo.full_name if snap else req.repo_url
    L += [f"# Repository Assessment — {title}", ""]
    L += ["| | |", "|---|---|",
          f"| Repository | {snap.repo.url if snap else req.repo_url} |",
          f"| Commit analysed | `{snap.commit_sha}` |" if snap else "| Commit analysed | not resolved |",
          f"| Execution | `{state['execution_id']}` — **{status.value}** |",
          f"| Request | {req.request} |",
          f"| Categories | {', '.join(plan.categories) if plan else '—'} |",
          f"| Files read | {len(snap.files)} of {len(snap.tree)} |" if snap else "| Files read | 0 |",
          f"| Models | {', '.join(evidence['model_usage']['models_used']) or 'none'} |", ""]
    if status == ExecutionStatus.FAILED:
        L += ["## Execution failed", "", *[f"- {e}" for e in state.get("errors", [])], ""]
    if research:
        L += ["## Architecture summary", "", research.purpose, "", research.architecture_summary, "",
              "**Structure.** " + research.structure_notes, "",
              "**Documentation.** " + research.documentation_quality, "",
              "## Technology inventory", "", "| Technology | Kind | Evidence |", "|---|---|---|"]
        L += [f"| {t.name} | {t.kind} | {('`' + t.evidence_path + '`') if t.evidence_path else 'not cited'} |"
              for t in research.technologies]
        L.append("")
    elif snap:
        L += ["## Architecture summary", "", "_Research summary unavailable (see errors)._",
              "", f"Languages by bytes: {snap.languages}", ""]

    if findings:
        counts = Counter(f.verification_status for f in findings)
        L += ["## Important findings", "",
              f"{len(findings)} findings: {counts[VerificationStatus.DETERMINISTIC]} deterministically verified, "
              f"{counts[VerificationStatus.EVIDENCE_SUPPORTED]} AI assessments with verified evidence, "
              f"{counts[VerificationStatus.UNVERIFIED]} unverified.", "",
              "| ID | Severity | Category | Finding | Location | Verification |", "|---|---|---|---|---|---|"]
        L += [f"| {f.id} | {f.severity} | {f.category} | {f.title} | {_loc(f)} | {STATUS_LABEL[f.verification_status]} |"
              for f in findings]
        L.append("")
        for cat, heading in (("security", "Security observations"), ("architecture", "Architecture observations"),
                             ("maintainability", "Maintainability findings"),
                             ("production_readiness", "Production-readiness findings")):
            items = [f for f in findings if f.category == cat]
            if not items:
                continue
            L += [f"### {heading}", ""]
            for f in items:
                L += [f"**{f.id} · {f.title}** ({f.severity}, {STATUS_LABEL[f.verification_status]})", "",
                      f.description, ""]
                if f.evidence:
                    L += [f"Evidence {_loc(f)}:", "", "```", f.evidence.strip()[:600], "```", ""]
                L += [f"_Verification:_ {f.verification_note}", "", f"_Recommended action:_ {f.recommended_action}", ""]
    if analysis:
        L += ["## Maintainability assessment", "", analysis.maintainability_assessment, "",
              "## Production readiness", "", analysis.production_readiness, "",
              "## Recommended improvements", "", *[f"1. {r}" for r in analysis.recommended_improvements], ""]
    lim = list(analysis.limitations) if analysis else []
    lim += [
        f"Only {len(snap.files) if snap else 0} of {len(snap.tree) if snap else 0} files were read; deterministic checks "
        "that scan content (secret patterns, Dockerfile) cover only fetched files.",
        "No repository code was built, run or tested. Statements about runtime behaviour are inferences from files.",
        "AI findings marked 'evidence verified' have a quote that exists in the cited file; the judgement itself is "
        "the model's and should be reviewed.",
    ]
    if snap and snap.tree_truncated:
        lim.append("The git tree was truncated; some files were not visible.")
    lim += [f"Execution error: {e}" for e in state.get("errors", [])]
    L += ["## Limitations and unverified assumptions", "", *[f"- {x}" for x in lim], ""]
    L += ["---", f"_Generated by Storm Chasers Multi-Agent Platform. Evidence: `evidence.json`. "
               f"Tokens: {evidence['model_usage']['input_tokens']}+{evidence['model_usage']['output_tokens']}, "
               f"estimated cost ${router.estimated_cost:.4f}, duration {duration_s}s._"]

    # ---------------- summary.md
    failed_steps = [s for s in state.get("steps", []) if s.status == "error"]
    S = [f"# Execution summary — `{state['execution_id']}`", "",
         f"**Status:** {status.value}", "",
         f"**Requested:** {req.request} — on {req.repo_url}" + (f" (ref {req.ref})" if req.ref else ""), "",
         "**Executed:** " + " → ".join(s.step for s in state.get("steps", [])), "",
         f"**Agents:** {', '.join(agents)}", "",
         f"**Discovered:** {len(findings)} findings"
         + (f" ({sum(1 for f in findings if f.severity in ('critical', 'high'))} critical/high)" if findings else ""), "",
         f"**Validated:** {v.deterministic if v else 0} deterministic, {v.ai_supported if v else 0}/{v.ai_total if v else 0} "
         f"AI findings with verified evidence (ratio {v.evidence_ratio if v else 'n/a'})", "",
         "**Failed or unverified:** " + ("; ".join(state.get("errors", [])) or "no step errors")
         + (f"; {v.unverified} finding(s) unverified" if v and v.unverified else ""), "",
         "**Next:** " + _next_action(status, v, failed_steps), ""]

    return {
        "report.md": "\n".join(L),
        "findings.json": json.dumps(findings_json, indent=2),
        "evidence.json": json.dumps(evidence, indent=2, default=str),
        "summary.md": "\n".join(S),
    }


def _next_action(status, v, failed_steps) -> str:
    if status == ExecutionStatus.FAILED:
        return "Fix the access or configuration error listed above and rerun."
    if v and v.unverified:
        return "Review the unverified findings in report.md before acting on them; start with critical/high."
    if failed_steps:
        return "Rerun to recover the failed steps, or accept the partial report."
    return "Review critical and high findings and decide which recommendations to act on."
