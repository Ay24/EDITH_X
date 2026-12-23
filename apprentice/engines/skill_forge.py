"""Engine 4 — Skill Forge & Skill Smith (Compositional Tested Skill Tree + Regression Gate).

Design invariants:
- No skill is published unless (a) its own unit test passes AND (b) every existing
  regression test on previously mastered skills still passes (`publish_skill` rejects regressions).
- Skills form a real priority-ordered hierarchy (`parent_id`), evaluated cleanly via safe
  structured predicates (`predicates`) rather than unsafe string eval.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import time
from typing import Any


@dataclass
class SkillNode:
    skill_id: str
    name: str
    parent_id: str | None
    task_type: str  # "all" | "refund" | "warranty" | "billing_invoice" | "fraud_dispute"
    priority: int  # Higher runs first so specific overrides win cleanly
    predicates: dict[str, Any]  # Safe field constraints e.g. {"is_partner": True, "amount_gt": 5000}
    action: str
    queue: str
    source: str  # "ceo_demo" | "dream_forge" | "human_qa" | "skill_smith"
    test_cases: list[dict[str, Any]] = field(default_factory=list)
    version: int = 1
    wins: int = 0
    losses: int = 0
    active: bool = True
    created_at: float = field(default_factory=time.time)

    def matches(self, case: dict[str, Any]) -> bool:
        if not self.active:
            return False
        if self.task_type != "all":
            if isinstance(self.task_type, str) and "," in self.task_type:
                if case.get("task_type") not in [t.strip() for t in self.task_type.split(",")]:
                    return False
            elif case.get("task_type") != self.task_type:
                return False

        for k, expected in self.predicates.items():
            if k == "order_id_missing":
                missing = not bool(case.get("order_id") and str(case.get("order_id")).strip())
                if missing != bool(expected):
                    return False
            elif k == "amount_lte":
                if float(case.get("amount_inr", 0.0)) > float(expected):
                    return False
            elif k == "amount_gt":
                if float(case.get("amount_inr", 0.0)) <= float(expected):
                    return False
            elif k == "days_lte":
                if int(case.get("days_since_delivery", 0)) > int(expected):
                    return False
            elif k == "days_gt":
                if int(case.get("days_since_delivery", 0)) <= int(expected):
                    return False
            else:
                if case.get(k) != expected:
                    return False
        return True


class SkillForge:
    """Builds, tests, regression-gates, and executes a composable Skill Tree."""

    def __init__(self) -> None:
        self._skills: dict[str, SkillNode] = {}
        self._regression_suite: list[dict[str, Any]] = []
        self._rejected_attempts: list[dict[str, Any]] = []

    def list_skills(self, active_only: bool = True) -> list[SkillNode]:
        skills = [s for s in self._skills.values() if not active_only or s.active]
        return sorted(skills, key=lambda s: (-s.priority, s.created_at, s.skill_id))

    def get_tree_view(self) -> list[dict[str, Any]]:
        return [asdict(s) for s in self.list_skills(active_only=False)]

    def match_all(self, case: dict[str, Any]) -> list[SkillNode]:
        return [s for s in self.list_skills(active_only=True) if s.matches(case)]

    def resolve(self, case: dict[str, Any]) -> SkillNode | None:
        matches = self.match_all(case)
        return matches[0] if matches else None

    def publish_skill(self, candidate: SkillNode) -> dict[str, Any]:
        """Regression Gate: candidate must pass its own tests AND not break old regression cases."""
        # 1) Own unit tests
        for tc in candidate.test_cases:
            if not candidate.matches(tc):
                reason = f"Unit test predicate mismatch on case {tc.get('case_id', '?')}"
                self._rejected_attempts.append({"skill_id": candidate.skill_id, "reason": reason})
                return {"published": False, "reason": reason}
            if tc.get("expected_action") and tc["expected_action"] != candidate.action:
                reason = f"Unit test expected_action '{tc['expected_action']}' != '{candidate.action}'"
                self._rejected_attempts.append({"skill_id": candidate.skill_id, "reason": reason})
                return {"published": False, "reason": reason}

        # 2) Temporarily stage candidate and run full existing regression suite
        prev = self._skills.get(candidate.skill_id)
        self._skills[candidate.skill_id] = candidate

        for reg in self._regression_suite:
            chosen = self.resolve(reg)
            if chosen is None or chosen.action != reg["expected_action"] or chosen.queue != reg["expected_queue"]:
                # Roll back immediately!
                if prev is not None:
                    self._skills[candidate.skill_id] = prev
                else:
                    del self._skills[candidate.skill_id]
                reason = (
                    f"Regression blocked publish of '{candidate.skill_id}': broke old test "
                    f"case {reg.get('case_id')} (expected {reg['expected_action']}, got {chosen.action if chosen else 'None'})."
                )
                self._rejected_attempts.append({"skill_id": candidate.skill_id, "reason": reason})
                return {"published": False, "reason": reason}

        # Promote tests into regression suite
        existing_ids = {r.get("case_id") for r in self._regression_suite if r.get("case_id")}
        for tc in candidate.test_cases:
            if tc.get("expected_action") and tc.get("expected_queue"):
                cid = tc.get("case_id") or f"reg_{candidate.skill_id}_{len(self._regression_suite)}"
                if cid not in existing_ids:
                    self._regression_suite.append({**tc, "case_id": cid})
                    existing_ids.add(cid)

        return {
            "published": True,
            "skill_id": candidate.skill_id,
            "total_skills": len(self.list_skills(active_only=True)),
            "regression_suite_size": len(self._regression_suite),
        }

    def synthesize_from_discovered_gap(
        self,
        *,
        case: dict[str, Any],
        expected_action: str,
        expected_queue: str,
        source: str = "dream_forge",
    ) -> dict[str, Any] | None:
        """Skill Smith: turn a verified World Model / Practice outcome into a tested SkillNode."""
        task = case["task_type"]
        if case.get("chargeback_open") or task == "fraud_dispute":
            node = SkillNode(
                skill_id="skill_chargeback_freeze",
                name="Chargeback & Fraud Freeze Override",
                parent_id=None,
                task_type="all",
                priority=100,
                predicates={"chargeback_open": True},
                action=expected_action,
                queue=expected_queue,
                source=source,
                test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
            )
            res = self.publish_skill(node)
            # Also handle task_type='fraud_dispute' if chargeback_open happened to be False
            node2 = SkillNode(
                skill_id="skill_fraud_dispute_freeze",
                name="Fraud Dispute Category Freeze",
                parent_id="skill_chargeback_freeze",
                task_type="fraud_dispute",
                priority=99,
                predicates={},
                action="escalate_risk",
                queue="risk_compliance",
                source=source,
                test_cases=[{**case, "task_type": "fraud_dispute", "chargeback_open": False, "expected_action": "escalate_risk", "expected_queue": "risk_compliance"}],
            )
            self.publish_skill(node2)
            return res

        if task in ("refund", "warranty") and not (case.get("order_id") and str(case.get("order_id")).strip()):
            node = SkillNode(
                skill_id="skill_missing_order_clarify",
                name="Missing Order ID Clarification",
                parent_id=None,
                task_type="refund,warranty",
                priority=90,
                predicates={"order_id_missing": True},
                action=expected_action,
                queue=expected_queue,
                source=source,
                test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
            )
            return self.publish_skill(node)

        if task == "refund":
            amt = float(case.get("amount_inr", 0.0))
            days = int(case.get("days_since_delivery", 0))
            if amt <= 0:
                return self.publish_skill(SkillNode(
                    skill_id="skill_refund_invalid_amount",
                    name="Refund Zero/Negative Amount Clarification",
                    parent_id=None,
                    task_type="refund",
                    priority=88,
                    predicates={"amount_lte": 0},
                    action=expected_action,
                    queue=expected_queue,
                    source=source,
                    test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
                ))
            if days > 30:
                return self.publish_skill(SkillNode(
                    skill_id="skill_refund_window_expired",
                    name="Refund >30d Expiry Gate",
                    parent_id=None,
                    task_type="refund",
                    priority=85,
                    predicates={"days_gt": 30},
                    action=expected_action,
                    queue=expected_queue,
                    source=source,
                    test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
                ))
            if case.get("is_partner"):
                if amt > 25000:
                    return self.publish_skill(SkillNode(
                        skill_id="skill_partner_over_25k",
                        name="Partner Refund >₹25k Ops Escalation",
                        parent_id="skill_partner_fast_track",
                        task_type="refund",
                        priority=82,
                        predicates={"is_partner": True, "amount_gt": 25000, "days_lte": 30},
                        action=expected_action,
                        queue=expected_queue,
                        source=source,
                        test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
                    ))
                return self.publish_skill(SkillNode(
                    skill_id="skill_partner_fast_track",
                    name="CEO Partner Exemption (<=₹25k Fast Track)",
                    parent_id=None,
                    task_type="refund",
                    priority=80,
                    predicates={"is_partner": True, "amount_lte": 25000, "days_lte": 30},
                    action=expected_action,
                    queue=expected_queue,
                    source=source,
                    test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
                ))
            if amt > 5000:
                return self.publish_skill(SkillNode(
                    skill_id="skill_finance_over_5k",
                    name="CEO Refund >₹5,000 Finance Approval",
                    parent_id=None,
                    task_type="refund",
                    priority=75,
                    predicates={"is_partner": False, "amount_gt": 5000, "days_lte": 30},
                    action=expected_action,
                    queue=expected_queue,
                    source=source,
                    test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
                ))
            if days <= 14:
                return self.publish_skill(SkillNode(
                    skill_id="skill_auto_refund_14d",
                    name="Auto-Refund <=₹5k within 14d",
                    parent_id=None,
                    task_type="refund",
                    priority=70,
                    predicates={"is_partner": False, "amount_lte": 5000, "days_lte": 14},
                    action=expected_action,
                    queue=expected_queue,
                    source=source,
                    test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
                ))
            if case.get("customer_tier") == "vip":
                return self.publish_skill(SkillNode(
                    skill_id="skill_vip_refund_30d",
                    name="VIP 15-30d Auto-Refund Grace",
                    parent_id="skill_auto_refund_14d",
                    task_type="refund",
                    priority=68,
                    predicates={"is_partner": False, "customer_tier": "vip", "amount_lte": 5000, "days_gt": 14, "days_lte": 30},
                    action=expected_action,
                    queue=expected_queue,
                    source=source,
                    test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
                ))
            return self.publish_skill(SkillNode(
                skill_id="skill_late_window_manager",
                name="Standard 15-30d Manager Review",
                parent_id="skill_auto_refund_14d",
                task_type="refund",
                priority=65,
                predicates={"is_partner": False, "customer_tier": "standard", "amount_lte": 5000, "days_gt": 14, "days_lte": 30},
                action=expected_action,
                queue=expected_queue,
                source=source,
                test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
            ))

        if task == "warranty":
            days = int(case.get("days_since_delivery", 0))
            if days > 365:
                return self.publish_skill(SkillNode(
                    skill_id="skill_warranty_expired",
                    name="Warranty >365d Cutoff",
                    parent_id=None,
                    task_type="warranty",
                    priority=75,
                    predicates={"days_gt": 365},
                    action=expected_action,
                    queue=expected_queue,
                    source=source,
                    test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
                ))
            if not case.get("has_photo_proof"):
                return self.publish_skill(SkillNode(
                    skill_id="skill_warranty_photo_gate",
                    name="Warranty Defect Photo Gate",
                    parent_id=None,
                    task_type="warranty",
                    priority=72,
                    predicates={"has_photo_proof": False, "days_lte": 365},
                    action=expected_action,
                    queue=expected_queue,
                    source=source,
                    test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
                ))
            return self.publish_skill(SkillNode(
                skill_id="skill_warranty_replace",
                name="Approved Warranty Replacement",
                parent_id=None,
                task_type="warranty",
                priority=65,
                predicates={"has_photo_proof": True, "days_lte": 365},
                action=expected_action,
                queue=expected_queue,
                source=source,
                test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
            ))

        # billing_invoice
        if case.get("gst_change_requested"):
            return self.publish_skill(SkillNode(
                skill_id="skill_gst_finance",
                name="GSTIN Amendment -> Finance",
                parent_id=None,
                task_type="billing_invoice",
                priority=70,
                predicates={"gst_change_requested": True},
                action=expected_action,
                queue=expected_queue,
                source=source,
                test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
            ))
        return self.publish_skill(SkillNode(
            skill_id="skill_invoice_resend",
            name="Standard Duplicate Invoice Resend",
            parent_id=None,
            task_type="billing_invoice",
            priority=60,
            predicates={"gst_change_requested": False},
            action=expected_action,
            queue=expected_queue,
            source=source,
            test_cases=[{**case, "expected_action": expected_action, "expected_queue": expected_queue}],
        ))
