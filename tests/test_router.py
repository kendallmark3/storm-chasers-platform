import pytest

from app.contracts import WorkflowPlan
from app.models.router import BudgetExceeded, ModelRouter, NoModelAvailable
from helpers import ScriptedChatModel, default_responder

CFG = {
    "default": "a",
    "models": {
        "a": {"model_id": "model-a", "capabilities": ["structured_output", "long_context"],
              "price_per_mtok": {"input": 3, "output": 15}, "enabled": True},
        "b": {"model_id": "model-b", "capabilities": ["structured_output"], "price_per_mtok": {"input": 1, "output": 5},
              "enabled": True, "latency_rank": 1},
        "c": {"model_id": "model-c", "capabilities": ["structured_output"], "enabled": False},
    },
    "routing": {
        "plan": {"prefer": ["c", "b", "a"], "requires": ["structured_output"]},
        "analysis": {"prefer": ["b", "a"], "requires": ["long_context"]},
        "cheap": {"prefer": ["a", "b"], "strategy": "cheapest"},
    },
}
MSGS = [("human", "plan please")]


def router(factory=None, **kw):
    factory = factory or (lambda s: ScriptedChatModel(responder=default_responder))
    return ModelRouter(factory=factory, max_total_tokens=kw.pop("budget", 10_000), catalogue_cfg=CFG, **kw)


def test_candidates_respect_enabled_and_requirements():
    r = router()
    assert [s.key for s in r.candidates("plan")] == ["b", "a"]  # c disabled
    assert [s.key for s in r.candidates("analysis")] == ["a"]  # b lacks long_context
    assert [s.key for s in r.candidates("cheap")] == ["b", "a"]
    assert [s.key for s in r.candidates("unknown_task")] == ["a"]  # default as last resort


def test_discovery_filters_unavailable_models():
    r = router(available_ids={"model-a"})
    assert [s.key for s in r.candidates("plan")] == ["a"]
    with pytest.raises(NoModelAvailable):
        router(available_ids={"model-b"}).candidates("analysis")


def test_structured_records_usage_and_cost():
    r = router()
    plan = r.structured("supervisor", "plan", MSGS, WorkflowPlan)
    assert isinstance(plan, WorkflowPlan)
    call = r.calls[0]
    assert (call.model_key, call.input_tokens, call.output_tokens) == ("b", 1000, 200)
    assert call.estimated_cost_usd == pytest.approx((1000 * 1 + 200 * 5) / 1e6)


def test_fallback_to_next_model_on_access_denied():
    def factory(spec):
        if spec.key == "b":
            return ScriptedChatModel(responder=default_responder, fail_with="AccessDeniedException: no access")
        return ScriptedChatModel(responder=default_responder)
    r = router(factory)
    r.structured("supervisor", "plan", MSGS, WorkflowPlan)
    assert [(c.model_key, c.ok) for c in r.calls] == [("b", False), ("a", True)]


def test_token_budget_enforced():
    r = router(budget=1200)
    r.structured("supervisor", "plan", MSGS, WorkflowPlan)
    with pytest.raises(BudgetExceeded):
        r.structured("supervisor", "plan", MSGS, WorkflowPlan)


def test_real_config_loads_and_has_default():
    from app.models.router import load_catalogue
    default, specs, routing = load_catalogue()
    assert default in specs and specs[default].enabled
    assert {"plan", "select_files", "research", "analysis"} <= set(routing)
