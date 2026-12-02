"""Execution Agent: runs approved deterministic validation tools; never executes repository code."""
from __future__ import annotations

import time

from app.agents.config import load_agent
from app.contracts import ToolRecord
from app.runtime import GraphState, Runtime, now_iso, step
from app.tools.deterministic import CHECKS


def make_execution(rt: Runtime):
    cfg = load_agent("execution")

    def execution(state: GraphState) -> dict:
        t0, started = time.monotonic(), now_iso()
        snap = state.get("snapshot")
        if snap is None:
            return {"checks_done": True, "check_findings": [],
                    "steps": [step("deterministic_checks", "execution", t0, started, "skipped", "no snapshot")]}
        findings, records, errors = [], [], []
        for name in cfg.meta.get("checks", []):
            fn = CHECKS.get(name)
            if fn is None:
                records.append(ToolRecord(tool=name, agent="execution", ok=False, detail="refused: not an approved check"))
                errors.append(f"execution: unknown check '{name}' refused")
                continue
            try:
                out = fn(snap)
                findings.extend(out)
                records.append(ToolRecord(tool=name, agent="execution", ok=True, detail=f"{len(out)} finding(s)"))
            except Exception as exc:  # noqa: BLE001
                records.append(ToolRecord(tool=name, agent="execution", ok=False, detail=f"{type(exc).__name__}: {exc}"))
                errors.append(f"execution.{name}: {exc}")
        return {"checks_done": True, "check_findings": findings, "tools": records, "errors": errors,
                "steps": [step("deterministic_checks", "execution", t0, started,
                               detail=f"checks={len(records)} findings={len(findings)}")]}

    return execution
