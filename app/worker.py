"""Orchestration worker Lambda: runs the LangGraph workflow for one queued execution."""
from __future__ import annotations

from typing import Any

from app.contracts import AssessmentRequest, CallerContext
from app.logging_setup import configure
from app.service import run_assessment
from app.settings import Settings


def handler(event: dict, context: Any = None) -> dict:
    settings = Settings.from_env()
    if context is not None and hasattr(context, "get_remaining_time_in_millis"):
        # keep the graph deadline inside the Lambda's real remaining time (60s for reporting/storage)
        remaining = context.get_remaining_time_in_millis() / 1000 - 60
        settings.limits.execution_deadline_s = int(min(settings.limits.execution_deadline_s, max(remaining, 30)))
    configure(settings.log_level)
    eid, status, _ = run_assessment(AssessmentRequest.model_validate(event["request"]),
                                    CallerContext.model_validate(event.get("caller") or {}), settings,
                                    execution_id=event["execution_id"])
    return {"execution_id": eid, "status": status.value}
