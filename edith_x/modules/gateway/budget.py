"""M18 — FinOps Budget Governor: Hierarchical spend caps with graceful L3->L1 downshift."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Literal


@dataclass
class BudgetPolicy:
    scope_key: str  # "org:<org_id>" or "user:<org_id>:<user_id>"
    daily_limit_usd: float = 50.0
    monthly_limit_usd: float = 1000.0
    soft_warning_pct: float = 0.80
    action_on_limit: Literal["downshift", "block"] = "downshift"
    created_at: float = field(default_factory=time.time)


@dataclass
class SpendTracker:
    daily_spend_usd: float = 0.0
    monthly_spend_usd: float = 0.0
    requests_count: int = 0
    downshifted_requests: int = 0
    blocked_requests: int = 0
    day_bucket: int = field(default_factory=lambda: int(time.time() // 86400))
    month_bucket: int = field(default_factory=lambda: int(time.time() // (86400 * 30)))


@dataclass
class BudgetEvaluation:
    allowed: bool
    soft_cap_reached: bool
    downshift_to_local: bool
    utilization_pct: float
    remaining_daily_usd: float
    remaining_monthly_usd: float
    daily_spend_usd: float
    monthly_spend_usd: float
    status: Literal["ok", "soft_cap_downshift", "hard_limit_downshift", "hard_limit_blocked"]
    reason: str = ""


class BudgetGovernor:
    """Thread-safe hierarchical FinOps budget controller for multi-tenant AI workloads.

    Unlike passive billing dashboards or brittle 429 hard-cutoffs, BudgetGovernor
    supports graceful degradation: once a tenant/user crosses `soft_warning_pct`
    (default 80%), traffic automatically downshifts from L3 frontier cloud models
    to L1 local/fast models so production applications stay online.
    """

    def __init__(self, default_daily_usd: float = 100.0, default_monthly_usd: float = 2000.0) -> None:
        self._lock = threading.RLock()
        self._default_daily = default_daily_usd
        self._default_monthly = default_monthly_usd
        self._policies: dict[str, BudgetPolicy] = {}
        self._spend: dict[str, SpendTracker] = {}

    def _rollover_if_needed(self, tracker: SpendTracker) -> None:
        now = time.time()
        cur_day = int(now // 86400)
        cur_month = int(now // (86400 * 30))
        if tracker.day_bucket != cur_day:
            tracker.daily_spend_usd = 0.0
            tracker.day_bucket = cur_day
        if tracker.month_bucket != cur_month:
            tracker.monthly_spend_usd = 0.0
            tracker.month_bucket = cur_month

    def set_policy(
        self,
        org_id: str,
        user_id: str | None = None,
        daily_limit_usd: float = 50.0,
        monthly_limit_usd: float = 1000.0,
        soft_warning_pct: float = 0.80,
        action_on_limit: Literal["downshift", "block"] = "downshift",
    ) -> BudgetPolicy:
        scope_key = f"user:{org_id}:{user_id}" if user_id else f"org:{org_id}"
        policy = BudgetPolicy(
            scope_key=scope_key,
            daily_limit_usd=max(0.0, float(daily_limit_usd)),
            monthly_limit_usd=max(0.0, float(monthly_limit_usd)),
            soft_warning_pct=min(max(float(soft_warning_pct), 0.1), 1.0),
            action_on_limit=action_on_limit,
        )
        with self._lock:
            self._policies[scope_key] = policy
        return policy

    def _get_effective_policy(self, org_id: str, user_id: str | None) -> BudgetPolicy:
        if user_id and f"user:{org_id}:{user_id}" in self._policies:
            return self._policies[f"user:{org_id}:{user_id}"]
        if f"org:{org_id}" in self._policies:
            return self._policies[f"org:{org_id}"]
        return BudgetPolicy(
            scope_key=f"org:{org_id}",
            daily_limit_usd=self._default_daily,
            monthly_limit_usd=self._default_monthly,
        )

    def _evaluate_scope(self, scope_key: str, policy: BudgetPolicy, estimated_cost_usd: float) -> BudgetEvaluation:
        tracker = self._spend.setdefault(scope_key, SpendTracker())
        self._rollover_if_needed(tracker)

        projected_daily = tracker.daily_spend_usd + max(0.0, estimated_cost_usd)
        projected_monthly = tracker.monthly_spend_usd + max(0.0, estimated_cost_usd)

        daily_util = (projected_daily / policy.daily_limit_usd) if policy.daily_limit_usd > 0 else 1.0
        monthly_util = (projected_monthly / policy.monthly_limit_usd) if policy.monthly_limit_usd > 0 else 1.0
        util = max(daily_util, monthly_util)

        rem_daily = max(0.0, policy.daily_limit_usd - tracker.daily_spend_usd)
        rem_monthly = max(0.0, policy.monthly_limit_usd - tracker.monthly_spend_usd)

        if util >= 1.0:
            if policy.action_on_limit == "block":
                tracker.blocked_requests += 1
                return BudgetEvaluation(
                    allowed=False,
                    soft_cap_reached=True,
                    downshift_to_local=False,
                    utilization_pct=round(util * 100.0, 2),
                    remaining_daily_usd=rem_daily,
                    remaining_monthly_usd=rem_monthly,
                    daily_spend_usd=tracker.daily_spend_usd,
                    monthly_spend_usd=tracker.monthly_spend_usd,
                    status="hard_limit_blocked",
                    reason=f"Budget cap exceeded for {scope_key} ({util * 100:.1f}% used)",
                )
            tracker.downshifted_requests += 1
            return BudgetEvaluation(
                allowed=True,
                soft_cap_reached=True,
                downshift_to_local=True,
                utilization_pct=round(util * 100.0, 2),
                remaining_daily_usd=rem_daily,
                remaining_monthly_usd=rem_monthly,
                daily_spend_usd=tracker.daily_spend_usd,
                monthly_spend_usd=tracker.monthly_spend_usd,
                status="hard_limit_downshift",
                reason=f"Hard cap reached for {scope_key}; gracefully downshifted to L1 local tier",
            )

        if util >= policy.soft_warning_pct:
            tracker.downshifted_requests += 1
            return BudgetEvaluation(
                allowed=True,
                soft_cap_reached=True,
                downshift_to_local=True,
                utilization_pct=round(util * 100.0, 2),
                remaining_daily_usd=rem_daily,
                remaining_monthly_usd=rem_monthly,
                daily_spend_usd=tracker.daily_spend_usd,
                monthly_spend_usd=tracker.monthly_spend_usd,
                status="soft_cap_downshift",
                reason=f"Soft warning threshold ({policy.soft_warning_pct*100:.0f}%) reached; conserving cloud budget via L1 downshift",
            )

        return BudgetEvaluation(
            allowed=True,
            soft_cap_reached=False,
            downshift_to_local=False,
            utilization_pct=round(util * 100.0, 2),
            remaining_daily_usd=rem_daily,
            remaining_monthly_usd=rem_monthly,
            daily_spend_usd=tracker.daily_spend_usd,
            monthly_spend_usd=tracker.monthly_spend_usd,
            status="ok",
        )

    def evaluate_budget(self, org_id: str, user_id: str | None = None, estimated_cost_usd: float = 0.0) -> BudgetEvaluation:
        with self._lock:
            org_policy = self._get_effective_policy(org_id, None)
            org_eval = self._evaluate_scope(f"org:{org_id}", org_policy, estimated_cost_usd)
            if not org_eval.allowed:
                return org_eval

            if user_id and f"user:{org_id}:{user_id}" in self._policies:
                user_policy = self._policies[f"user:{org_id}:{user_id}"]
                user_eval = self._evaluate_scope(f"user:{org_id}:{user_id}", user_policy, estimated_cost_usd)
                if not user_eval.allowed or user_eval.downshift_to_local:
                    return user_eval

            return org_eval

    def record_spend(self, org_id: str, user_id: str | None = None, cost_usd: float = 0.0) -> None:
        amount = max(0.0, float(cost_usd))
        with self._lock:
            org_tracker = self._spend.setdefault(f"org:{org_id}", SpendTracker())
            self._rollover_if_needed(org_tracker)
            org_tracker.daily_spend_usd += amount
            org_tracker.monthly_spend_usd += amount
            org_tracker.requests_count += 1

            if user_id:
                user_tracker = self._spend.setdefault(f"user:{org_id}:{user_id}", SpendTracker())
                self._rollover_if_needed(user_tracker)
                user_tracker.daily_spend_usd += amount
                user_tracker.monthly_spend_usd += amount
                user_tracker.requests_count += 1

    def get_summary(self, org_id: str, user_id: str | None = None) -> dict:
        with self._lock:
            ev = self.evaluate_budget(org_id, user_id, estimated_cost_usd=0.0)
            policy = self._get_effective_policy(org_id, user_id)
            tracker = self._spend.get(f"org:{org_id}", SpendTracker())
            return {
                "org_id": org_id,
                "user_id": user_id,
                "scope_key": policy.scope_key,
                "daily_limit_usd": policy.daily_limit_usd,
                "monthly_limit_usd": policy.monthly_limit_usd,
                "soft_warning_pct": policy.soft_warning_pct,
                "action_on_limit": policy.action_on_limit,
                "daily_spend_usd": round(ev.daily_spend_usd, 6),
                "monthly_spend_usd": round(ev.monthly_spend_usd, 6),
                "remaining_daily_usd": round(ev.remaining_daily_usd, 6),
                "remaining_monthly_usd": round(ev.remaining_monthly_usd, 6),
                "utilization_pct": ev.utilization_pct,
                "status": ev.status,
                "downshift_active": ev.downshift_to_local,
                "requests_count": tracker.requests_count,
                "downshifted_requests": tracker.downshifted_requests,
                "blocked_requests": tracker.blocked_requests,
            }
