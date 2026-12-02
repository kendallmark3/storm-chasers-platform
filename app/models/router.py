"""Multi-LLM routing over Amazon Bedrock (via langchain-aws).

Agents call `router.structured(agent, task, messages, schema)`. The router:
  * picks candidates for the task from config/models.yaml (requirements, strategy, availability),
  * enforces the per-execution token budget,
  * falls back to the next candidate on access/availability/throttling errors (bounded),
  * records every call (tokens, latency, estimated cost) for evidence.json.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Type, TypeVar

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from app.contracts import ModelCall
from app.logging_setup import log
from app.settings import CONFIG_DIR, load_yaml

T = TypeVar("T", bound=BaseModel)


class BudgetExceeded(RuntimeError):
    pass


class NoModelAvailable(RuntimeError):
    pass


@dataclass
class ModelSpec:
    key: str
    model_id: str
    family: str
    capabilities: list[str]
    context_tokens: int
    max_output_tokens: int
    price_in: float
    price_out: float
    latency_rank: int
    enabled: bool

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return round((tokens_in * self.price_in + tokens_out * self.price_out) / 1_000_000, 6)


def load_catalogue(cfg: dict | None = None) -> tuple[str, dict[str, ModelSpec], dict[str, dict]]:
    cfg = cfg or load_yaml("models.yaml")
    specs = {}
    for key, m in cfg["models"].items():
        price = m.get("price_per_mtok", {})
        specs[key] = ModelSpec(
            key=key,
            model_id=m["model_id"],
            family=m.get("family", "unknown"),
            capabilities=m.get("capabilities", []),
            context_tokens=int(m.get("context_tokens", 100_000)),
            max_output_tokens=int(m.get("max_output_tokens", 4096)),
            price_in=float(price.get("input", 0)),
            price_out=float(price.get("output", 0)),
            latency_rank=int(m.get("latency_rank", 2)),
            enabled=bool(m.get("enabled", False)),
        )
    return cfg["default"], specs, cfg.get("routing", {})


def discovered_model_ids(path: Path | None = None) -> Optional[set[str]]:
    path = path or CONFIG_DIR / "available-models.json"
    if not path.exists():
        return None
    return set(json.loads(path.read_text()).get("available", []))


def bedrock_factory(region: str, timeout_s: int) -> Callable[[ModelSpec], BaseChatModel]:
    def make(spec: ModelSpec) -> BaseChatModel:
        from botocore.config import Config
        from langchain_aws import ChatBedrockConverse

        cfg = Config(read_timeout=timeout_s, connect_timeout=10, retries={"max_attempts": 2, "mode": "adaptive"})
        return ChatBedrockConverse(
            model=spec.model_id,
            region_name=region,
            temperature=0,
            max_tokens=spec.max_output_tokens,
            config=cfg,
        )

    return make


_FALLBACK_ERRORS = ("AccessDenied", "ResourceNotFound", "ValidationException", "Throttling", "ServiceUnavailable",
                    "ModelNotReady", "ModelTimeout", "ReadTimeout", "doesn't support tool use", "on-demand throughput")


@dataclass
class ModelRouter:
    factory: Callable[[ModelSpec], BaseChatModel]
    max_total_tokens: int
    max_attempts: int = 2
    default_key: Optional[str] = None
    catalogue_cfg: Optional[dict] = None
    available_ids: Optional[set[str]] = None
    override_key: Optional[str] = None  # per-request model choice, validated by the gateway
    calls: list[ModelCall] = field(default_factory=list)

    def __post_init__(self):
        default, self.specs, self.routing = load_catalogue(self.catalogue_cfg)
        self.default_key = self.default_key or default
        if self.default_key not in self.specs:
            raise NoModelAvailable(f"default model '{self.default_key}' is not in models.yaml")
        self._models: dict[str, BaseChatModel] = {}

    # -- selection ----------------------------------------------------------
    def selectable_keys(self) -> list[str]:
        return [k for k, s in self.specs.items() if self.is_available(s)]

    def is_available(self, spec: ModelSpec) -> bool:
        if spec.key == self.default_key:
            return self.available_ids is None or spec.model_id in self.available_ids
        if not spec.enabled:
            return False
        return self.available_ids is None or spec.model_id in self.available_ids

    def candidates(self, task: str) -> list[ModelSpec]:
        rule = self.routing.get(task, {})
        requires = set(rule.get("requires", []))
        keys = list(rule.get("prefer", []))
        pool = [self.specs[k] for k in keys if k in self.specs]
        strategy = rule.get("strategy", "ordered")
        if strategy == "cheapest":
            pool.sort(key=lambda s: s.price_in + s.price_out)
        elif strategy == "fastest":
            pool.sort(key=lambda s: s.latency_rank)
        if self.default_key not in [s.key for s in pool]:
            pool.append(self.specs[self.default_key])
        if self.override_key and self.override_key in self.specs:
            pool = [self.specs[self.override_key]] + [s for s in pool if s.key != self.override_key]
        chosen = [s for s in pool if self.is_available(s) and requires.issubset(s.capabilities)]
        if not chosen:
            raise NoModelAvailable(f"no available model meets task '{task}' requirements {sorted(requires)}")
        return chosen

    # -- usage ------------------------------------------------------------------
    @property
    def tokens_used(self) -> int:
        return sum(c.input_tokens + c.output_tokens for c in self.calls)

    @property
    def estimated_cost(self) -> float:
        return round(sum(c.estimated_cost_usd for c in self.calls), 6)

    def _model(self, spec: ModelSpec) -> BaseChatModel:
        if spec.key not in self._models:
            self._models[spec.key] = self.factory(spec)
        return self._models[spec.key]

    # -- invocation ---------------------------------------------------------
    def structured(self, agent: str, task: str, messages: list, schema: Type[T]) -> T:
        last_error: Exception | None = None
        for spec in self.candidates(task):
            for attempt in range(self.max_attempts):
                if self.tokens_used >= self.max_total_tokens:
                    raise BudgetExceeded(f"token budget {self.max_total_tokens} exhausted ({self.tokens_used} used)")
                t0 = time.monotonic()
                call = ModelCall(agent=agent, task=task, model_key=spec.key, model_id=spec.model_id)
                try:
                    runnable = self._model(spec).with_structured_output(schema, include_raw=True)
                    out: dict[str, Any] = runnable.invoke(messages)
                    raw = out.get("raw")
                    usage = getattr(raw, "usage_metadata", None) or {}
                    call.input_tokens = int(usage.get("input_tokens", 0))
                    call.output_tokens = int(usage.get("output_tokens", 0))
                    call.estimated_cost_usd = spec.cost(call.input_tokens, call.output_tokens)
                    parsed = out.get("parsed")
                    if parsed is None:
                        raise ValueError(f"structured output did not parse: {out.get('parsing_error')}")
                    return parsed
                except Exception as exc:  # noqa: BLE001 - recorded and re-routed
                    call.ok = False
                    call.error = f"{type(exc).__name__}: {str(exc)[:300]}"
                    last_error = exc
                    if any(tag in f"{type(exc).__name__} {exc}" for tag in _FALLBACK_ERRORS):
                        break  # this model is unusable right now, try next candidate
                finally:
                    call.latency_ms = int((time.monotonic() - t0) * 1000)
                    self.calls.append(call)
                    log.info("model call", extra={"event": "model_call", "agent": agent, "model": spec.key,
                                                  "tokens": call.input_tokens + call.output_tokens,
                                                  "status": "ok" if call.ok else "error",
                                                  "duration_ms": call.latency_ms})
        raise last_error or NoModelAvailable(task)
