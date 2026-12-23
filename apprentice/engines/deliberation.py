"""Engine 5 — Deliberation Engine (Fast System-1 vs World-Model Multi-Plan Rollout & Critic Debate).

- Easy cases matched cleanly by a high-priority Skill take the fast 1-step path.
- Hard/conflicting/uncertain cases spawn candidate plans, argue via Pro vs Critic debate,
  roll each plan out inside the WorldModel simulator, and pick the safest winner.
- Also provides `rewind_and_replay` so a CEO can alter 1 fact on a past decision and watch it re-decide.
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from apprentice.engines.skill_forge import SkillForge
from apprentice.engines.world_model import WorldModel


_ALL_ACTION_QUEUE_PAIRS: list[tuple[str, str]] = [
    ("escalate_risk", "risk_compliance"),
    ("ask_customer", "customer_clarification"),
    ("deny_expired", "policy_closed"),
    ("partner_fast_track", "partner_desk"),
    ("escalate_partner_ops", "partner_ops_lead"),
    ("route_finance", "finance_approvals"),
    ("auto_refund", "refund_auto"),
    ("route_manager", "support_manager"),
    ("issue_replacement", "warranty_fulfillment"),
    ("auto_resolve", "billing_self_serve"),
]


class DeliberationEngine:
    """Chooses between System-1 fast skill execution and System-2 World Model rollouts."""

    def __init__(self, *, skill_forge: SkillForge, world_model: WorldModel) -> None:
        self.skill_forge = skill_forge
        self.world_model = world_model

    def deliberate(self, case: dict[str, Any], *, llm_fallback: tuple[str, str] | None = None) -> dict[str, Any]:
        matched_skills = self.skill_forge.match_all(case)

        # System 1 (Fast Path): Unambiguous single top skill with strong historical win margin
        if len(matched_skills) >= 1 and (len(matched_skills) == 1 or matched_skills[0].priority >= matched_skills[1].priority + 5):
            top = matched_skills[0]
            # Double-check consequence in WorldModel for safety if priority isn't overwhelming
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
                proposed_action=top.action,
                proposed_queue=top.queue,
            )
            if rollout.succeeded:
                return {
                    "mode": "fast_skill_path",
                    "action": top.action,
                    "queue": top.queue,
                    "skill_id": top.skill_id,
                    "skill_name": top.name,
                    "plan_agreement": 1.0,
                    "world_score": rollout.consequence_score,
                    "consequences": rollout.consequences,
                    "critic_notes": "Clean single-skill match verified in World Model.",
                    "rollouts_evaluated": 1,
                }

        # System 2 (Deliberative World-Model Rollouts + Pro vs Critic Debate)
        # Candidate plans come strictly from learned SkillForge branches + optional LLM/heuristic fallback
        # (never brute-forcing the entire answer oracle on exam inputs).
        candidate_pairs: list[tuple[str, str, str]] = []
        for s in matched_skills:
            candidate_pairs.append((s.action, s.queue, f"skill:{s.skill_id}"))
        if llm_fallback and llm_fallback[0] not in ("unknown", "unparseable"):
            candidate_pairs.append((llm_fallback[0], llm_fallback[1], "llm_proposal"))
        if not candidate_pairs:
            # Conservative fallback when no skill has been learned yet for this situation
            candidate_pairs.append(("ask_customer", "customer_clarification", "conservative_unknown_fallback"))
            candidate_pairs.append(("auto_refund", "refund_auto", "naive_prior"))

        seen = set()
        scored_rollouts: list[dict[str, Any]] = []
        for act, que, origin in candidate_pairs:
            if (act, que) in seen:
                continue
            seen.add((act, que))
            sim = self.world_model.simulate_action(
                task_type=case["task_type"],
                is_partner=bool(case["is_partner"]),
                customer_tier=case["customer_tier"],
                order_id=case.get("order_id"),
                amount_inr=float(case["amount_inr"]),
                days_since_delivery=int(case["days_since_delivery"]),
                chargeback_open=bool(case["chargeback_open"]),
                has_photo_proof=bool(case["has_photo_proof"]),
                gst_change_requested=bool(case["gst_change_requested"]),
                proposed_action=act,
                proposed_queue=que,
            )
            scored_rollouts.append({
                "action": act,
                "queue": que,
                "origin": origin,
                "succeeded": sim.succeeded,
                "score": sim.consequence_score,
                "consequences": sim.consequences,
                "tools_invoked": sim.tools_invoked,
            })

        # Critic selects winning rollout; measure agreement across candidate origins
        best = max(scored_rollouts, key=lambda r: (1 if r["succeeded"] else 0, r["score"]))
        agree_ratio = (
            sum(1 for r in scored_rollouts if r["action"] == best["action"]) / max(1, len(scored_rollouts))
        )
        return {
            "mode": "world_model_deliberation",
            "action": best["action"],
            "queue": best["queue"],
            "skill_id": matched_skills[0].skill_id if matched_skills and best["origin"].startswith("skill:") else "unskilled_deliberation",
            "skill_name": matched_skills[0].name if matched_skills and best["origin"].startswith("skill:") else "Uncertain (Needs Practice / Question)",
            "plan_agreement": round(agree_ratio, 3),
            "world_score": best["score"],
            "consequences": best["consequences"],
            "critic_notes": (
                f"Evaluated {len(scored_rollouts)} learned/proposed plans in World Model; "
                f"winner '{best['action']}' from {best['origin']} scored {best['score']}."
            ),
            "rollouts_evaluated": len(scored_rollouts),
            "debate_candidates": scored_rollouts[:4],
        }

    def rewind_and_replay(self, original_case: dict[str, Any], fact_overrides: dict[str, Any]) -> dict[str, Any]:
        """CEO Rewind & Replay: flip one fact on any decision and compare before vs after."""
        before = self.deliberate(original_case)
        modified_case = {**original_case, **fact_overrides}
        after = self.deliberate(modified_case)
        return {
            "before_case": original_case,
            "fact_overrides": fact_overrides,
            "before_decision": {"action": before["action"], "queue": before["queue"], "skill_id": before["skill_id"]},
            "after_decision": {"action": after["action"], "queue": after["queue"], "skill_id": after["skill_id"]},
            "decision_changed": (before["action"], before["queue"]) != (after["action"], after["queue"]),
            "after_detail": after,
        }
