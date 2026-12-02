"""Execution Agent (Act & Deliver).

Act: runs the deterministic checks the Analysis Agent planned, limited to the approved list in execution.md,
plus the always-run security baseline. Never executes repository code.
Deliver: after validation, assembles report.md, findings.json, evidence.json and summary.md.
"""
from __future__ import annotations

import time

from app.agents.config import load_agent
from app.contracts import ToolRecord
from app.report import render
from app.runtime import GraphState, Runtime, now_iso, step
from app.tools.deterministic import CHECKS


def approved_checks(cfg) -> dict[str, str]:
    """Approved operations: listed in execution.md AND implemented."""
    listed = cfg.meta.get("checks") or {}
    if isinstance(listed, list):
        listed = {name: "" for name in listed}
    return {name: desc for name, desc in listed.items() if name in CHECKS}


def plan_checks(cfg, requested: list[str] | None) -> tuple[list[str], list[str], str]:
    """Return (to_run, refused, source)."""
    approved = approved_checks(cfg)
    baseline = [c for c in cfg.meta.get("always_run", []) if c in approved]
    if requested is None:
        return list(approved), [], "no plan: all approved checks"
    refused = [c for c in requested if c not in approved]
    planned = [c for c in requested if c in approved]
    to_run = list(dict.fromkeys(planned + baseline))
    return to_run, refused, "analysis plan + always_run baseline"


def make_execution(rt: Runtime):
    cfg = load_agent("execution")

    def act(state: GraphState) -> dict:
        t0, started = time.monotonic(), now_iso()
        snap = state.get("snapshot")
        if snap is None:
            return {"checks_done": True, "check_findings": [],
                    "steps": [step("act", "execution", t0, started, "skipped", "no snapshot")]}
        analysis = state.get("analysis")
        to_run, refused, source = plan_checks(cfg, analysis.checks_to_run if analysis else None)
        records = [ToolRecord(tool=name, agent="execution", ok=False, detail="refused: not an approved check")
                   for name in refused]
        errors: list[str] = []  # a refused request is a governance record, not a failure
        findings = []
        for name in to_run:
            try:
                out = CHECKS[name](snap)
                findings.extend(out)
                records.append(ToolRecord(tool=name, agent="execution", ok=True, detail=f"{len(out)} finding(s)"))
            except Exception as exc:  # noqa: BLE001
                records.append(ToolRecord(tool=name, agent="execution", ok=False, detail=f"{type(exc).__name__}: {exc}"))
                errors.append(f"execution.{name}: {exc}")
        return {"checks_done": True, "check_findings": findings, "tools": records, "errors": errors,
                "steps": [step("act", "execution", t0, started,
                               detail=f"{source}; ran={len(to_run)} refused={len(refused)} findings={len(findings)}")]}

    def deliver(state: GraphState) -> dict:
        t0, started = time.monotonic(), now_iso()
        rec = step("deliver", "execution", t0, started)
        artifacts = render({**state, "steps": state.get("steps", []) + [rec]}, rt)
        return {"artifacts": artifacts, "steps": [rec]}

    return act, deliver
