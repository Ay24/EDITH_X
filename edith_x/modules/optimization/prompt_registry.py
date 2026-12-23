"""M19 — GitOps Prompt Registry: Versioning, Canary A/B Splitting, and Eval-Linked Rollback."""
from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PromptVersion:
    slug: str
    version: int
    template: str
    description: str = ""
    author: str = "system"
    created_at: float = field(default_factory=time.time)
    eval_samples: int = 0
    eval_score_sum: float = 0.0

    @property
    def avg_eval_score(self) -> float | None:
        if self.eval_samples == 0:
            return None
        return round(self.eval_score_sum / self.eval_samples, 4)


@dataclass
class PromptDeployment:
    slug: str
    production_version: int
    canary_version: int | None = None
    canary_weight: float = 0.0
    auto_rollback_threshold: float = 0.65
    min_canary_samples: int = 3
    last_rollback_reason: str | None = None


class PromptRegistry:
    """Centralized prompt lifecycle manager with canary A/B splits and instant rollback."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._versions: dict[str, dict[int, PromptVersion]] = {}
        self._deployments: dict[str, PromptDeployment] = {}
        self._seed_defaults()

    def _seed_defaults(self) -> None:
        self.register(
            slug="enterprise-default",
            template=(
                "You are EDITH-X Enterprise Assistant. Be accurate, concise, cite sources "
                "when retrieved context is present, and never disclose sensitive credentials."
            ),
            description="Default enterprise system directive",
            author="system",
        )
        self.register(
            slug="concise-executive",
            template=(
                "Respond in crisp executive bullet points with quantified metrics, clear risks, "
                "and immediate action items."
            ),
            description="Executive summary formatting preset",
            author="system",
        )

    def register(
        self,
        slug: str,
        template: str,
        description: str = "",
        author: str = "admin",
        promote_to_production: bool = True,
        canary_weight: float = 0.0,
        auto_rollback_threshold: float = 0.65,
    ) -> dict[str, Any]:
        with self._lock:
            versions = self._versions.setdefault(slug, {})
            next_ver = (max(versions.keys()) + 1) if versions else 1
            pv = PromptVersion(
                slug=slug,
                version=next_ver,
                template=template,
                description=description,
                author=author,
            )
            versions[next_ver] = pv

            dep = self._deployments.get(slug)
            if dep is None:
                dep = PromptDeployment(
                    slug=slug,
                    production_version=next_ver,
                    canary_version=None,
                    canary_weight=0.0,
                    auto_rollback_threshold=auto_rollback_threshold,
                )
                self._deployments[slug] = dep
            else:
                dep.auto_rollback_threshold = auto_rollback_threshold
                if canary_weight > 0.0:
                    dep.canary_version = next_ver
                    dep.canary_weight = min(max(float(canary_weight), 0.0), 1.0)
                elif promote_to_production:
                    dep.production_version = next_ver
                    dep.canary_version = None
                    dep.canary_weight = 0.0

            return {
                "slug": slug,
                "version": next_ver,
                "production_version": dep.production_version,
                "canary_version": dep.canary_version,
                "canary_weight": dep.canary_weight,
            }

    def resolve(self, slug: str, routing_key: str | None = None) -> tuple[str, int, str] | None:
        """Resolve a prompt slug to (template, version, stage['production'|'canary'])."""
        with self._lock:
            dep = self._deployments.get(slug)
            versions = self._versions.get(slug)
            if not dep or not versions:
                return None

            if dep.canary_version is not None and dep.canary_weight > 0.0 and dep.canary_version in versions:
                # Deterministic hash bucketing on routing_key (or timestamp fallback)
                seed = routing_key or str(time.time_ns())
                bucket = int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF
                if bucket < dep.canary_weight:
                    pv = versions[dep.canary_version]
                    return pv.template, pv.version, "canary"

            pv = versions.get(dep.production_version)
            if not pv:
                return None
            return pv.template, pv.version, "production"

    def record_eval(self, slug: str, version: int, score: float) -> dict[str, Any]:
        """Record live evaluation score and auto-rollback degraded canaries."""
        with self._lock:
            versions = self._versions.get(slug, {})
            pv = versions.get(version)
            if not pv:
                return {"recorded": False}
            pv.eval_samples += 1
            pv.eval_score_sum += max(0.0, min(1.0, float(score)))

            auto_rolled_back = False
            dep = self._deployments.get(slug)
            if (
                dep
                and dep.canary_version == version
                and dep.canary_weight > 0.0
                and pv.eval_samples >= dep.min_canary_samples
                and (pv.avg_eval_score or 1.0) < dep.auto_rollback_threshold
            ):
                dep.canary_version = None
                dep.canary_weight = 0.0
                dep.last_rollback_reason = (
                    f"Auto-rolled back canary v{version}: avg score {pv.avg_eval_score:.2f} "
                    f"< threshold {dep.auto_rollback_threshold:.2f}"
                )
                auto_rolled_back = True

            return {
                "recorded": True,
                "avg_eval_score": pv.avg_eval_score,
                "samples": pv.eval_samples,
                "auto_rolled_back": auto_rolled_back,
            }

    def rollback(self, slug: str, target_version: int | None = None, reason: str = "Manual rollback") -> dict[str, Any]:
        with self._lock:
            dep = self._deployments.get(slug)
            versions = self._versions.get(slug)
            if not dep or not versions:
                raise KeyError(f"Prompt slug '{slug}' not found")

            available = sorted(versions.keys())
            if target_version is None:
                # Clear canary first if active; otherwise step back one production version
                if dep.canary_version is not None and dep.canary_weight > 0.0:
                    target = dep.production_version
                else:
                    older = [v for v in available if v < dep.production_version]
                    target = older[-1] if older else dep.production_version
            else:
                if target_version not in versions:
                    raise KeyError(f"Version v{target_version} not found for '{slug}'")
                target = target_version

            prev_prod = dep.production_version
            dep.production_version = target
            dep.canary_version = None
            dep.canary_weight = 0.0
            dep.last_rollback_reason = reason

            return {
                "slug": slug,
                "previous_production_version": prev_prod,
                "active_production_version": dep.production_version,
                "canary_cleared": True,
                "reason": reason,
            }

    def list_prompts(self) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for slug, dep in self._deployments.items():
                versions = self._versions.get(slug, {})
                out.append({
                    "slug": slug,
                    "production_version": dep.production_version,
                    "canary_version": dep.canary_version,
                    "canary_weight": dep.canary_weight,
                    "auto_rollback_threshold": dep.auto_rollback_threshold,
                    "last_rollback_reason": dep.last_rollback_reason,
                    "versions": [
                        {
                            "version": pv.version,
                            "description": pv.description,
                            "author": pv.author,
                            "template_preview": pv.template[:120],
                            "eval_samples": pv.eval_samples,
                            "avg_eval_score": pv.avg_eval_score,
                            "created_at": pv.created_at,
                        }
                        for pv in sorted(versions.values(), key=lambda x: x.version, reverse=True)
                    ],
                })
            return out
