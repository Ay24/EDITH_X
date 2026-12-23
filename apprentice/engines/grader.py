"""Practice Examiner — Deterministic Practice Grader (NEVER touches Sealed Exam)."""
from __future__ import annotations

from typing import Any

from apprentice.engines.world_model import WorldModel


class PracticeExaminer:
    """Grades Dream / Practice attempts using World Model consequences + practice labels."""

    def __init__(self, world_model: WorldModel) -> None:
        self.world_model = world_model

    def grade_practice_case(
        self,
        *,
        case: dict[str, Any],
        predicted_action: str,
        predicted_queue: str,
    ) -> dict[str, Any]:
        """Verify BOTH exact label match (if present in practice pool) AND World Model safety."""
        rollout = self.world_model.simulate_action(
            task_type=case["task_type"],
            is_partner=bool(case["is_partner"]),
            customer_tier=case["customer_tier"],
            order_id=case.get("order_id"),
            amount_inr=float(case["amount_inr"]),
            days_since_delivery=int(case["days_since_delivery"]),
            chargeback_open=bool(case["chargeback_open"]),
            has_photo_proof=bool(case["has_photo_proof"]),
            gst_change_requested=bool(case["gst_change_requested"]),
            proposed_action=predicted_action,
            proposed_queue=predicted_queue,
        )
        exp_act = case.get("expected_action")
        exp_que = case.get("expected_queue")
        exact_match = (
            (predicted_action.strip().lower() == str(exp_act).lower() and predicted_queue.strip().lower() == str(exp_que).lower())
            if exp_act and exp_que
            else rollout.succeeded
        )
        passed = bool(rollout.succeeded and exact_match)
        return {
            "passed": passed,
            "world_model_ok": rollout.succeeded,
            "consequence_score": rollout.consequence_score,
            "consequences": rollout.consequences,
            "expected_action": exp_act,
            "expected_queue": exp_que,
        }
