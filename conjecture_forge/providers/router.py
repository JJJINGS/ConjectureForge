"""Frugal two-tier model router with strict request/token/USD quota protection & SHA-256 caching."""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass
from typing import Optional, Tuple

from conjecture_forge.config import BudgetPolicy, ForgeConfig
from conjecture_forge.providers.clients import LLMResponse, ProviderInvocationError, invoke_provider
from conjecture_forge.providers.registry import (
    PROVIDERS,
    ProviderSpec,
    find_cli_binary,
    resolve_api_key,
    resolve_provider_name,
)


class BudgetExceededError(RuntimeError):
    """Raised cleanly when per-problem request, token, or USD budget cap is reached."""


@dataclass
class RunLedger:
    requests_used: int = 0
    cache_hits: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    zero_cost_holes_closed: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class FrugalModelRouter:
    """
    Routes tasks across two tiers (`deep` vs `fast`) while protecting user subscription quotas:
    - `deep`: High-intelligence planner/formalizer (e.g. Gemini 2.5 Pro via `gemini-login`, Claude, o3, DeepSeek-R1).
    - `fast`: Low-cost worker for CAS probes & localized Lean tactic fixes (e.g. Gemini 2.5 Flash via `gemini-login`,
      or Chinese high-value APIs like DeepSeek-Chat / Qwen-Plus / GLM-4-Flash).
    """

    def __init__(
        self,
        cfg: ForgeConfig,
        store: Optional[object] = None,
        run_id: Optional[str] = None,
        override_provider: Optional[str] = None,
        override_budget: Optional[BudgetPolicy] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        self.cfg = cfg
        self.store = store
        self.run_id = run_id
        self.override_provider = resolve_provider_name(override_provider) if override_provider else None
        self.budget = override_budget or cfg.budget
        self.cancel_event = cancel_event
        self.start_monotonic = time.monotonic()
        self.ledger = RunLedger()

    def elapsed_sec(self) -> float:
        return max(0.0, time.monotonic() - self.start_monotonic)

    def remaining_time_sec(self) -> float:
        if self.budget.max_time_sec <= 0:
            return 300.0
        return max(0.0, float(self.budget.max_time_sec) - self.elapsed_sec())

    def check_time_and_cancel(self) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise BudgetExceededError("Run cancelled by user; exporting verified partial progress.")
        if self.budget.max_time_sec > 0 and self.elapsed_sec() >= self.budget.max_time_sec:
            raise BudgetExceededError(
                f"Reached max_time_sec wall-clock cap ({self.elapsed_sec():.1f}s/{self.budget.max_time_sec}s). "
                "Stopping cleanly and exporting verified partial progress."
            )

    def detect_available_providers(self) -> list[str]:
        """Priority order: Official subscription CLIs -> Gemini/DeepSeek/Chinese APIs -> US APIs -> Offline."""
        available: list[str] = []
        priority = [
            "gemini-login",
            "deepseek",
            "gemini",
            "qwen",
            "kimi",
            "zhipu",
            "siliconflow",
            "doubao",
            "claude-login",
            "chatgpt-login",
            "anthropic",
            "openai",
            "custom",
        ]
        for name in priority:
            spec = PROVIDERS[name]
            if spec.auth_mode == "cli_login" and find_cli_binary(spec, self.cfg):
                available.append(name)
            elif spec.auth_mode == "api_key" and resolve_api_key(spec, self.cfg):
                available.append(name)
        return available

    def resolve_tier(self, tier: str) -> Tuple[ProviderSpec, str]:
        """Returns `(ProviderSpec, model_name)` for `tier` in `{'deep', 'fast'}`."""
        if self.override_provider:
            pname = self.override_provider
            if pname not in PROVIDERS:
                raise ProviderInvocationError(f"Unknown provider `{pname}`. Run `cforge auth status` to see valid options.")
            spec = PROVIDERS[pname]
            model = spec.default_deep_model if tier == "deep" else spec.default_fast_model
            return spec, model

        configured_p = self.cfg.deep_provider if tier == "deep" else self.cfg.fast_provider
        configured_m = self.cfg.deep_model if tier == "deep" else self.cfg.fast_model
        configured_p = resolve_provider_name(configured_p)

        if configured_p != "auto":
            if configured_p not in PROVIDERS:
                raise ProviderInvocationError(f"Unknown configured provider `{configured_p}`.")
            spec = PROVIDERS[configured_p]
            model = configured_m or (spec.default_deep_model if tier == "deep" else spec.default_fast_model)
            return spec, model

        # Smart `auto` selection:
        # - For `deep`: prefer Gemini Pro login / Gemini API / Claude / DeepSeek-R1 / OpenAI
        # - For `fast`: prefer Chinese frugal API (DeepSeek / Qwen / Zhipu) if present to offload subscription RPD,
        #   otherwise use the fast model (e.g. `gemini-2.5-flash`) of the logged-in provider!
        avail = self.detect_available_providers()
        if not avail:
            spec = PROVIDERS["offline"]
            return spec, spec.default_deep_model

        if tier == "deep":
            deep_pref = [
                "gemini-login",
                "gemini",
                "claude-login",
                "anthropic",
                "chatgpt-login",
                "openai",
                "deepseek",
                "qwen",
                "kimi",
                "siliconflow",
                "zhipu",
                "doubao",
                "custom",
            ]
            chosen = next((p for p in deep_pref if p in avail), avail[0])
            spec = PROVIDERS[chosen]
            return spec, configured_m or spec.default_deep_model

        # Fast tier
        fast_pref = [
            "deepseek",
            "qwen",
            "zhipu",
            "siliconflow",
            "kimi",
            "doubao",
            "gemini-login",
            "gemini",
            "claude-login",
            "anthropic",
            "chatgpt-login",
            "openai",
            "custom",
        ]
        chosen = next((p for p in fast_pref if p in avail), avail[0])
        spec = PROVIDERS[chosen]
        return spec, configured_m or spec.default_fast_model

    @property
    def is_offline(self) -> bool:
        spec, _ = self.resolve_tier("deep")
        return spec.protocol == "offline"

    def remaining_requests(self) -> int:
        return max(0, self.budget.max_requests - self.ledger.requests_used)

    def complete(
        self,
        tier: str,
        stage: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_output_tokens: int = 4096,
    ) -> LLMResponse:
        spec, model = self.resolve_tier(tier)
        if spec.protocol == "offline":
            raise ProviderInvocationError("Router is in `offline` symbolic mode (no LLM provider configured).")

        owner_id = self.cfg.tenant_user_id or "local_cli"
        cache_key = hashlib.sha256(
            f"{owner_id}|{spec.name}|{model}|{temperature}|{system_prompt}\n<<<SEP>>>\n{user_prompt}".encode("utf-8")
        ).hexdigest()

        # 1. Zero-quota response cache check
        if self.budget.enable_response_cache and self.store is not None:
            cached_text = self.store.get_cached_response(cache_key)
            if cached_text is not None:
                self.ledger.cache_hits += 1
                return LLMResponse(
                    text=cached_text,
                    provider=spec.name,
                    model=model,
                    tier=tier,
                    from_cache=True,
                )

        # 2. Enforce strict time, cancellation, request, token, and USD budget caps BEFORE spending a request
        self.check_time_and_cancel()
        if self.ledger.requests_used >= self.budget.max_requests:
            raise BudgetExceededError(
                f"Reached max_requests cap ({self.ledger.requests_used}/{self.budget.max_requests}). "
                "Stopping cleanly and saving all verified partial progress."
            )
        if self.ledger.total_tokens >= self.budget.max_tokens:
            raise BudgetExceededError(
                f"Reached max_tokens cap ({self.ledger.total_tokens}/{self.budget.max_tokens}). "
                "Stopping cleanly and saving all verified partial progress."
            )
        if self.budget.max_cost_usd > 0 and self.ledger.cost_usd >= self.budget.max_cost_usd:
            raise BudgetExceededError(
                f"Reached max_cost_usd cap (${self.ledger.cost_usd:.4f}/${self.budget.max_cost_usd:.4f}). "
                "Stopping cleanly and saving all verified partial progress."
            )

        call_timeout = 180
        if self.budget.max_time_sec > 0:
            call_timeout = max(5, min(180, int(self.remaining_time_sec()) + 1))

        # 3. Invoke provider
        resp = invoke_provider(
            spec=spec,
            cfg=self.cfg,
            model=model,
            tier=tier,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            timeout_sec=call_timeout,
        )

        # 4. Update ledger & persist to SQLite
        self.ledger.requests_used += 1
        self.ledger.prompt_tokens += resp.prompt_tokens
        self.ledger.completion_tokens += resp.completion_tokens
        self.ledger.cached_tokens += resp.cached_tokens
        self.ledger.cost_usd += resp.cost_usd

        if self.store is not None:
            if self.budget.enable_response_cache and resp.text:
                self.store.put_cached_response(cache_key, spec.name, model, resp.text)
            self.store.record_llm_call(self.run_id, stage, resp, owner_user_id=owner_id)

        return resp
