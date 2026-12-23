"""M22 — Declarative Policy-as-Code Rule Engine (Zero-Restart Governance)."""
from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class DeclarativePolicyRule:
    id: str
    org_id: str
    name: str
    action: Literal["block", "require_local", "require_approval"]
    role: str | None = None
    intent_type: str | None = None
    keyword_pattern: str | None = None
    require_pii: bool | None = None
    min_risk: float | None = None
    reason: str = "Matched enterprise declarative policy rule"
    enabled: bool = True
    created_at: float = field(default_factory=time.time)


class PolicyRuleEngine:
    """Evaluates tenant-scoped declarative governance rules dynamically at runtime."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rules: dict[str, DeclarativePolicyRule] = {}

    def add_rule(
        self,
        *,
        org_id: str,
        name: str,
        action: Literal["block", "require_local", "require_approval"],
        role: str | None = None,
        intent_type: str | None = None,
        keyword_pattern: str | None = None,
        require_pii: bool | None = None,
        min_risk: float | None = None,
        reason: str = "",
    ) -> DeclarativePolicyRule:
        rule_id = f"pol_{uuid.uuid4().hex[:8]}"
        rule = DeclarativePolicyRule(
            id=rule_id,
            org_id=org_id,
            name=name,
            action=action,
            role=role,
            intent_type=intent_type,
            keyword_pattern=keyword_pattern,
            require_pii=require_pii,
            min_risk=min_risk,
            reason=reason or f"Enforced policy '{name}' ({action})",
        )
        with self._lock:
            self._rules[rule_id] = rule
        return rule

    def delete_rule(self, rule_id: str, org_id: str) -> bool:
        with self._lock:
            rule = self._rules.get(rule_id)
            if rule and rule.org_id == org_id:
                del self._rules[rule_id]
                return True
            return False

    def list_rules(self, org_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "id": r.id,
                    "org_id": r.org_id,
                    "name": r.name,
                    "action": r.action,
                    "role": r.role,
                    "intent_type": r.intent_type,
                    "keyword_pattern": r.keyword_pattern,
                    "require_pii": r.require_pii,
                    "min_risk": r.min_risk,
                    "reason": r.reason,
                    "enabled": r.enabled,
                }
                for r in self._rules.values()
                if r.org_id == org_id or r.org_id == "*"
            ]

    def evaluate(
        self,
        *,
        org_id: str,
        role: str,
        intent_type: str,
        risk: float,
        pii_detected: bool,
        query: str,
    ) -> dict[str, Any]:
        matched: list[DeclarativePolicyRule] = []
        with self._lock:
            candidates = [r for r in self._rules.values() if r.enabled and r.org_id in (org_id, "*")]

        for r in candidates:
            if r.role and r.role != role:
                continue
            if r.intent_type and r.intent_type != intent_type:
                continue
            if r.require_pii is not None and r.require_pii != pii_detected:
                continue
            if r.min_risk is not None and risk < r.min_risk:
                continue
            if r.keyword_pattern:
                if not re.search(r.keyword_pattern, query, re.IGNORECASE):
                    continue
            matched.append(r)

        blocked_rules = [r for r in matched if r.action == "block"]
        approval_rules = [r for r in matched if r.action == "require_approval"]
        local_rules = [r for r in matched if r.action == "require_local"]

        return {
            "matched_rule_ids": [r.id for r in matched],
            "matched_rule_names": [r.name for r in matched],
            "blocked": len(blocked_rules) > 0,
            "block_reason": blocked_rules[0].reason if blocked_rules else None,
            "requires_approval": len(approval_rules) > 0,
            "approval_reason": approval_rules[0].reason if approval_rules else None,
            "requires_local": len(local_rules) > 0,
        }
