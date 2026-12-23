"""Engine 7 — Question Engine & Coach (Active Gap Discovery -> Rule + Test + Practice Cases)."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import time
from typing import Any
import uuid

from apprentice.engines.memory import ThreeMemoryStore
from apprentice.engines.skill_forge import SkillForge


@dataclass
class PendingQuestion:
    question_id: str
    cluster_key: str
    prompt_to_human: str
    impact_cases_count: int
    sample_case: dict[str, Any]
    status: str = "pending"  # pending | answered
    human_answer_text: str | None = None
    compiled_skill_id: str | None = None
    created_at: float = field(default_factory=time.time)


class QuestionEngine:
    """Identifies the highest-impact ambiguity cluster and turns human answers into skills + tests."""

    def __init__(self, *, skill_forge: SkillForge, memory: ThreeMemoryStore) -> None:
        self.skill_forge = skill_forge
        self.memory = memory
        self._questions: dict[str, PendingQuestion] = {}

    def find_highest_impact_question(self, uncertain_cases: list[dict[str, Any]]) -> PendingQuestion | None:
        """Cluster uncovered/uncertain cases and surface the ONE gap affecting the most tickets."""
        if not uncertain_cases:
            return None

        clusters: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in uncertain_cases:
            task = c.get("task_type", "unknown")
            if c.get("chargeback_open") or task == "fraud_dispute":
                key = "chargeback_vs_refund_priority"
            elif c.get("is_partner") and float(c.get("amount_inr", 0)) > 25000:
                key = "partner_cap_over_25k"
            elif c.get("is_partner") and float(c.get("amount_inr", 0)) > 5000:
                key = "partner_over_5k_exemption"
            elif task in ("refund", "warranty") and not (c.get("order_id") and str(c.get("order_id")).strip()):
                key = "missing_order_id_handling"
            elif task == "refund" and int(c.get("days_since_delivery", 0)) > 14 and int(c.get("days_since_delivery", 0)) <= 30:
                key = "late_window_15_30d_vip_vs_std"
            elif task == "warranty" and not c.get("has_photo_proof", True):
                key = "warranty_missing_photo"
            else:
                key = f"{task}_edge_policy"
            clusters[key].append(c)

        best_key, best_cases = max(clusters.items(), key=lambda kv: len(kv[1]))
        sample = best_cases[0]

        prompts = {
            "chargeback_vs_refund_priority": (
                f"Affects {len(best_cases)} case(s) (e.g. {sample.get('case_id')}): When a customer has an OPEN BANK CHARGEBACK "
                "and asks for a refund—even if they are a Partner or VIP—should we auto-refund or freeze in risk_compliance?"
            ),
            "partner_cap_over_25k": (
                f"Affects {len(best_cases)} case(s) (e.g. ₹{int(sample.get('amount_inr', 0)):,}): Official partners bypass ₹5,000 finance approval, "
                "but what is the partner upper cap (₹25,000?) and where do partner refunds above that go?"
            ),
            "partner_over_5k_exemption": (
                f"Affects {len(best_cases)} case(s): Should official partner refunds over ₹5,000 still go to finance, or use partner_desk fast-track?"
            ),
            "missing_order_id_handling": (
                f"Affects {len(best_cases)} case(s): When order_id is missing on a refund/warranty ticket, should we hold and ask_customer first?"
            ),
            "late_window_15_30d_vip_vs_std": (
                f"Affects {len(best_cases)} case(s): For days 15-30 refunds <=₹5,000, do VIP customers still get auto_refund while standard customers route to support_manager?"
            ),
            "warranty_missing_photo": (
                f"Affects {len(best_cases)} case(s): If a warranty claim has no defect photo proof attached, should we ask_customer before shipping a replacement?"
            ),
        }
        prompt_text = prompts.get(
            best_key,
            f"Affects {len(best_cases)} case(s): How should '{best_key}' ({sample.get('ticket_text', '')[:100]}) be handled?",
        )

        q = PendingQuestion(
            question_id=f"q_{uuid.uuid4().hex[:8]}",
            cluster_key=best_key,
            prompt_to_human=prompt_text,
            impact_cases_count=len(best_cases),
            sample_case=sample,
        )
        self._questions[q.question_id] = q
        return q

    def answer_question(
        self,
        *,
        question_id: str,
        human_answer: str,
        action: str | None = None,
        queue: str | None = None,
    ) -> dict[str, Any]:
        """Turn ONE human answer into: semantic memory + regression-gated Skill + new practice tests."""
        q = self._questions.get(question_id)
        if not q:
            raise KeyError(f"Unknown question_id '{question_id}'")

        ans_lower = (human_answer or "").lower()
        sample = q.sample_case

        # Resolve target action/queue cleanly from explicit structured fields or human NL answer
        resolved_action = action
        resolved_queue = queue
        if not resolved_action:
            if any(w in ans_lower for w in ("freeze", "risk", "chargeback", "hold payout")):
                resolved_action, resolved_queue = "escalate_risk", "risk_compliance"
            elif any(w in ans_lower for w in ("partner_ops", "partner lead", "partner ops", "above 25")):
                resolved_action, resolved_queue = "escalate_partner_ops", "partner_ops_lead"
            elif any(w in ans_lower for w in ("partner_desk", "partner fast", "partner")):
                resolved_action, resolved_queue = "partner_fast_track", "partner_desk"
            elif "finance" in ans_lower:
                resolved_action, resolved_queue = "route_finance", "finance_approvals"
            elif any(w in ans_lower for w in ("ask", "clarify", "missing", "photo", "order")):
                resolved_action, resolved_queue = "ask_customer", "customer_clarification"
            elif "manager" in ans_lower:
                resolved_action, resolved_queue = "route_manager", "support_manager"
            elif "deny" in ans_lower or "expired" in ans_lower:
                resolved_action, resolved_queue = "deny_expired", "policy_closed"
            else:
                resolved_action, resolved_queue = "auto_refund", "refund_auto"
        elif not resolved_queue:
            resolved_queue = "refund_auto"

        pub = self.skill_forge.synthesize_from_discovered_gap(
            case=sample,
            expected_action=resolved_action,
            expected_queue=resolved_queue,
            source="human_qa",
        )
        q.status = "answered"
        q.human_answer_text = human_answer
        q.compiled_skill_id = pub.get("skill_id") if pub else None

        self.memory.add(
            kind="semantic",
            key=f"rule:{q.cluster_key}",
            content={"question": q.prompt_to_human, "answer": human_answer, "action": resolved_action, "queue": resolved_queue},
            source="human_qa",
        )
        return {
            "question_id": q.question_id,
            "cluster_key": q.cluster_key,
            "compiled_action": resolved_action,
            "compiled_queue": resolved_queue,
            "skill_forge_result": pub,
        }

    def list_questions(self) -> list[dict[str, Any]]:
        return [
            {
                "question_id": q.question_id,
                "cluster_key": q.cluster_key,
                "prompt_to_human": q.prompt_to_human,
                "impact_cases_count": q.impact_cases_count,
                "status": q.status,
                "compiled_skill_id": q.compiled_skill_id,
            }
            for q in self._questions.values()
        ]
