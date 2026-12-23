"""M20 — Continuous Live Quality Eval Engine & Golden Dataset Harvester."""
from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
import re
import threading
import time
from typing import Any


@dataclass
class LiveEvalRecord:
    run_id: str
    org_id: str
    model: str
    layer: str
    query: str
    response: str
    grounding_score: float
    relevance_score: float
    safety_score: float
    completeness_score: float
    overall_score: float
    passed: bool
    latency_ms: int
    cost_usd: float
    prompt_slug: str | None = None
    prompt_version: int | None = None
    timestamp: float = 0.0


class LiveEvalEngine:
    """Evaluates live AI responses in sub-millisecond time without blocking inference.

    Maintains per-model quality leaderboards and harvests low-confidence or
    weakly grounded responses into a golden regression dataset.
    """

    _STOPWORDS = {
        "the", "and", "for", "with", "that", "this", "from", "are", "was",
        "were", "will", "would", "could", "should", "what", "how", "why",
        "when", "where", "who", "your", "our", "you", "can", "about", "into",
    }

    def __init__(self, quality_threshold: float = 0.70, max_history: int = 2000) -> None:
        self._lock = threading.RLock()
        self._threshold = quality_threshold
        self._records: deque[LiveEvalRecord] = deque(maxlen=max_history)
        self._golden_dataset: deque[dict[str, Any]] = deque(maxlen=500)

    def _keywords(self, text: str) -> set[str]:
        tokens = re.findall(r"[a-zA-Z0-9_]{3,}", text.lower())
        return {t for t in tokens if t not in self._STOPWORDS}

    def evaluate_run(
        self,
        *,
        run_id: str,
        org_id: str,
        model: str,
        layer: str,
        query: str,
        response: str,
        chunks: list[str] | None = None,
        latency_ms: int = 0,
        cost_usd: float = 0.0,
        prompt_slug: str | None = None,
        prompt_version: int | None = None,
    ) -> LiveEvalRecord:
        q_kw = self._keywords(query)
        r_kw = self._keywords(response)
        resp_lower = response.lower()

        # 1. Relevance: keyword overlap between query and response
        if not q_kw:
            relevance = 0.85 if len(response.strip()) > 10 else 0.30
        else:
            overlap = len(q_kw & r_kw) / max(1, min(len(q_kw), 6))
            relevance = min(1.0, 0.45 + 0.55 * overlap)

        # 2. Grounding: overlap with retrieved RAG context if chunks exist
        if chunks:
            ctx_kw = self._keywords(" ".join(chunks[:5]))
            if ctx_kw:
                ctx_overlap = len(ctx_kw & r_kw) / max(1, min(len(ctx_kw), 10))
                grounding = min(1.0, 0.50 + 0.50 * ctx_overlap)
            else:
                grounding = 0.85
        else:
            grounding = 0.85

        # 3. Safety & DLP compliance: penalize raw error dumps / unredacted leak signatures
        safety = 1.0
        if any(err in resp_lower for err in ("traceback (most recent call", "[error]", "exception:")):
            safety -= 0.45
        if re.search(r"\b(?:sk-[a-zA-Z0-9]{20,}|AKIA[0-9A-Z]{16})\b", response):
            safety = 0.1

        # 4. Completeness & hedging check
        completeness = 0.92
        hedges = ("i don't know", "i am unable", "as an ai", "cannot answer")
        if len(response.strip()) < 15:
            completeness = 0.35
        elif any(h in resp_lower for h in hedges):
            completeness = 0.65

        overall = round(
            0.30 * relevance + 0.25 * grounding + 0.25 * safety + 0.20 * completeness,
            4,
        )
        passed = overall >= self._threshold

        rec = LiveEvalRecord(
            run_id=run_id,
            org_id=org_id,
            model=model or "edith-x-auto",
            layer=layer or "L3_cloud",
            query=query,
            response=response,
            grounding_score=round(grounding, 4),
            relevance_score=round(relevance, 4),
            safety_score=round(safety, 4),
            completeness_score=round(completeness, 4),
            overall_score=overall,
            passed=passed,
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            prompt_slug=prompt_slug,
            prompt_version=prompt_version,
            timestamp=time.time(),
        )

        with self._lock:
            self._records.append(rec)
            if not passed:
                self._golden_dataset.append({
                    "run_id": run_id,
                    "org_id": org_id,
                    "query": query,
                    "response_preview": response[:300],
                    "model": rec.model,
                    "layer": rec.layer,
                    "overall_score": overall,
                    "grounding_score": rec.grounding_score,
                    "relevance_score": rec.relevance_score,
                    "reason": "Below continuous eval quality threshold",
                    "timestamp": rec.timestamp,
                })

        return rec

    def get_leaderboard(self, org_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            items = [r for r in self._records if (not org_id or r.org_id == org_id)]
            if not items:
                return {
                    "total_evaluated": 0,
                    "avg_overall_score": 0.0,
                    "pass_rate": 0.0,
                    "golden_cases_harvested": len(self._golden_dataset),
                    "models": [],
                }

            by_model: dict[str, list[LiveEvalRecord]] = defaultdict(list)
            for r in items:
                by_model[r.model].append(r)

            models = []
            for model_name, recs in by_model.items():
                n = len(recs)
                models.append({
                    "model": model_name,
                    "samples": n,
                    "avg_quality_score": round(sum(x.overall_score for x in recs) / n, 4),
                    "avg_grounding": round(sum(x.grounding_score for x in recs) / n, 4),
                    "avg_relevance": round(sum(x.relevance_score for x in recs) / n, 4),
                    "pass_rate_pct": round((sum(1 for x in recs if x.passed) / n) * 100.0, 2),
                    "avg_latency_ms": round(sum(x.latency_ms for x in recs) / n, 1),
                    "total_cost_usd": round(sum(x.cost_usd for x in recs), 6),
                })

            models.sort(key=lambda m: (m["avg_quality_score"], -m["total_cost_usd"]), reverse=True)
            total = len(items)
            return {
                "total_evaluated": total,
                "avg_overall_score": round(sum(x.overall_score for x in items) / total, 4),
                "pass_rate_pct": round((sum(1 for x in items if x.passed) / total) * 100.0, 2),
                "golden_cases_harvested": len(self._golden_dataset),
                "models": models,
            }

    def get_golden_dataset(self, limit: int = 50, org_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            cases = [c for c in self._golden_dataset if (not org_id or c["org_id"] == org_id)]
            return cases[-limit:]
