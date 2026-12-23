"""Engine 6 — Self-Knowledge Engine (Calibrated Confidence & Human Handover)."""
from __future__ import annotations

from typing import Any

from apprentice.engines.skill_forge import SkillNode


class SelfKnowledgeEngine:
    """Estimates calibrated probability that a decision is right; hands over below threshold."""

    def __init__(self, *, handover_threshold: float = 0.72) -> None:
        self.handover_threshold = handover_threshold
        self._calibration_scale: float = 1.0

    def update_calibration(self, *, mean_predicted_conf: float, observed_exam_acc: float) -> float:
        """Align confidence estimates against real observed Sealed Exam accuracy."""
        if mean_predicted_conf > 0.05:
            ratio = observed_exam_acc / mean_predicted_conf
            self._calibration_scale = max(0.35, min(1.15, round(ratio, 3)))
        return self._calibration_scale

    def assess_confidence(
        self,
        *,
        matched_skill: SkillNode | None,
        deliberation_result: dict[str, Any],
    ) -> dict[str, Any]:
        # 1) Skill track-record prior (Laplace smoothed wins / total)
        if matched_skill is not None:
            total = matched_skill.wins + matched_skill.losses
            skill_prior = (matched_skill.wins + 2.0) / (total + 3.0)
        else:
            # No learned skill yet -> low prior even if specialist search found a guess
            skill_prior = 0.42

        # 2) Multi-attempt agreement + World Model score
        agreement = float(deliberation_result.get("plan_agreement", 0.5))
        world_score = float(deliberation_result.get("world_score", 0.0))
        world_factor = max(0.0, min(1.0, (world_score + 1.0) / 2.0))

        raw_conf = 0.45 * skill_prior + 0.30 * agreement + 0.25 * world_factor
        calibrated = max(0.05, min(0.99, round(raw_conf * self._calibration_scale, 3)))
        hand_over = calibrated < self.handover_threshold

        return {
            "confidence": calibrated,
            "raw_confidence": round(raw_conf, 3),
            "calibration_scale": self._calibration_scale,
            "threshold": self.handover_threshold,
            "hand_over_to_human": hand_over,
            "reason": (
                f"Confidence {calibrated:.2f} < {self.handover_threshold:.2f} (missing verified skill or ambiguous rule overlap); handing over to human."
                if hand_over
                else f"Confidence {calibrated:.2f} >= {self.handover_threshold:.2f} via verified skill & World Model agreement."
            ),
        }
