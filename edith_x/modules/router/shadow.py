"""M21 — Shadow Mode / Zero-Risk Traffic Mirroring & Migration Readiness Engine."""
from __future__ import annotations

import asyncio
from collections import deque
import hashlib
import threading
import time
from typing import Any

import structlog

log = structlog.get_logger(__name__)


class ShadowEngine:
    """Asynchronously mirrors a percentage of live production traffic to a challenger model.

    Adds zero latency to the user's primary response while quantifying quality parity,
    latency delta, and net cost savings before migrating workloads off frontier models.
    """

    def __init__(self, max_comparisons: int = 1000) -> None:
        self._lock = threading.RLock()
        self._rules: dict[str, dict[str, Any]] = {}  # org_id -> rule config
        self._comparisons: deque[dict[str, Any]] = deque(maxlen=max_comparisons)

    def configure_rule(
        self,
        org_id: str,
        challenger_model: str = "nvidia_nim/meta/llama-3.1-8b-instruct",
        challenger_provider: str = "nvidia_nim",
        mirror_pct: float = 0.20,
        source_layer: str = "L3_cloud",
        enabled: bool = True,
    ) -> dict[str, Any]:
        rule = {
            "org_id": org_id,
            "challenger_model": challenger_model,
            "challenger_provider": challenger_provider,
            "mirror_pct": min(max(float(mirror_pct), 0.0), 1.0),
            "source_layer": source_layer,
            "enabled": enabled,
            "updated_at": time.time(),
        }
        with self._lock:
            self._rules[org_id] = rule
        return rule

    def get_rule(self, org_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._rules.get(org_id)

    def should_mirror(self, org_id: str, run_id: str, primary_layer: str) -> dict[str, Any] | None:
        with self._lock:
            rule = self._rules.get(org_id)
            if not rule or not rule.get("enabled"):
                return None
            if rule["source_layer"] != "any" and primary_layer != rule["source_layer"]:
                return None
            bucket = int(hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF
            if bucket <= rule["mirror_pct"]:
                return dict(rule)
            return None

    def record_comparison(
        self,
        *,
        org_id: str,
        run_id: str,
        primary_model: str,
        primary_score: float,
        primary_cost_usd: float,
        primary_latency_ms: int,
        challenger_model: str,
        challenger_score: float,
        challenger_cost_usd: float,
        challenger_latency_ms: int,
    ) -> dict[str, Any]:
        parity = (challenger_score / primary_score) if primary_score > 0 else 1.0
        entry = {
            "org_id": org_id,
            "run_id": run_id,
            "primary_model": primary_model,
            "primary_score": round(primary_score, 4),
            "primary_cost_usd": round(primary_cost_usd, 6),
            "primary_latency_ms": primary_latency_ms,
            "challenger_model": challenger_model,
            "challenger_score": round(challenger_score, 4),
            "challenger_cost_usd": round(challenger_cost_usd, 6),
            "challenger_latency_ms": challenger_latency_ms,
            "quality_parity_ratio": round(min(parity, 1.25), 4),
            "cost_reduction_usd": round(primary_cost_usd - challenger_cost_usd, 6),
            "timestamp": time.time(),
        }
        with self._lock:
            self._comparisons.append(entry)
        return entry

    def get_report(self, org_id: str) -> dict[str, Any]:
        with self._lock:
            rule = self._rules.get(org_id)
            items = [c for c in self._comparisons if c["org_id"] == org_id]
            n = len(items)
            if n == 0:
                return {
                    "org_id": org_id,
                    "rule": rule,
                    "samples": 0,
                    "avg_quality_parity_pct": 0.0,
                    "avg_cost_savings_pct": 0.0,
                    "avg_latency_delta_ms": 0.0,
                    "migration_verdict": "INSUFFICIENT_DATA",
                    "recent_comparisons": [],
                }

            avg_parity = (sum(c["quality_parity_ratio"] for c in items) / n) * 100.0
            total_prim_cost = sum(c["primary_cost_usd"] for c in items)
            total_chal_cost = sum(c["challenger_cost_usd"] for c in items)
            cost_savings_pct = (
                ((total_prim_cost - total_chal_cost) / total_prim_cost) * 100.0
                if total_prim_cost > 0 else 0.0
            )
            avg_lat_delta = sum(c["challenger_latency_ms"] - c["primary_latency_ms"] for c in items) / n

            if n >= 3 and avg_parity >= 92.0 and cost_savings_pct > 20.0:
                verdict = "READY_TO_MIGRATE"
            elif avg_parity >= 85.0:
                verdict = "CANDIDATE_PROMISING"
            else:
                verdict = "HOLD_QUALITY_GAP"

            return {
                "org_id": org_id,
                "rule": rule,
                "samples": n,
                "avg_quality_parity_pct": round(avg_parity, 2),
                "avg_cost_savings_pct": round(cost_savings_pct, 2),
                "avg_latency_delta_ms": round(avg_lat_delta, 1),
                "migration_verdict": verdict,
                "recent_comparisons": items[-10:],
            }
