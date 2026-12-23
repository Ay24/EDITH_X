"""Engine 1 — Watcher (Turns Demonstrations & Live CEO Rules into a Structured Job Map)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
import time
from typing import Any

from apprentice.engines.memory import ThreeMemoryStore
from apprentice.engines.skill_forge import SkillForge, SkillNode


@dataclass
class JobMap:
    company: str
    job_name: str
    steps: list[str]
    decision_rules: list[dict[str, Any]]
    exceptions: list[str]
    escalation_owners: dict[str, str]
    demo_examples_count: int
    approved_by_human: bool = False
    updated_at: float = field(default_factory=time.time)


class WatcherEngine:
    """Extracts a structured Job Map from CEO live rules, walkthrough notes, and demonstrations."""

    def __init__(self, *, memory: ThreeMemoryStore, skill_forge: SkillForge) -> None:
        self.memory = memory
        self.skill_forge = skill_forge
        self.current_job_map: JobMap | None = None

    def watch_demonstration(
        self,
        *,
        company: str = "KaveriCart",
        job_name: str = "Customer Support Triage",
        ceo_rule_text: str,
        worked_examples: list[dict[str, Any]],
        approve_job_map: bool = True,
    ) -> dict[str, Any]:
        """Parse CEO natural-language rule + worked demonstrations into a Job Map & seed starter skills."""
        rules_found: list[dict[str, Any]] = []
        lower = (ceo_rule_text or "").lower()

        # Extract ₹/Rs threshold & partner exception cleanly from CEO prompt
        amt_match = re.search(r"(?:above|over|>)\s*(?:₹|rs\.?|inr)?\s*([\d,]+)", lower)
        threshold = float(amt_match.group(1).replace(",", "")) if amt_match else 5000.0
        has_partner_exc = "partner" in lower

        rules_found.append({
            "id": "demo_rule_refund_threshold",
            "statement": ceo_rule_text.strip(),
            "threshold_inr": threshold,
            "partner_exemption": has_partner_exc,
        })

        exceptions = []
        if has_partner_exc:
            exceptions.append("Official partners bypass standard ₹5,000 finance routing.")
        if worked_examples:
            self.memory.add(
                kind="episodic",
                key="ceo_demonstration_batch",
                content={"count": len(worked_examples), "case_ids": [e.get("case_id") for e in worked_examples]},
                source="ceo_demo",
            )

        self.memory.add(
            kind="semantic",
            key="ceo_live_rule",
            content={"rule": ceo_rule_text, "threshold_inr": threshold, "partner_exemption": has_partner_exc},
            source="ceo_demo",
        )

        # Seed ONLY what the CEO directly demonstrated (starter skills) — leaving deeper edge
        # interactions (e.g. partner >25k cap, chargebacks, VIP 15-30d, missing fields) for Night Cycle!
        seeded_skills: list[str] = []
        for ex in worked_examples:
            act = ex.get("expected_action")
            que = ex.get("expected_queue")
            if act and que and self.skill_forge.resolve(ex) is None:
                res = self.skill_forge.synthesize_from_discovered_gap(
                    case=ex,
                    expected_action=act,
                    expected_queue=que,
                    source="ceo_demo",
                )
                if res and res.get("published"):
                    seeded_skills.append(res["skill_id"])
                    self.memory.add(kind="procedural", key=res["skill_id"], content={"action": act, "queue": que}, source="ceo_demo")

        # Also compile the CEO threshold rule directly into finance / partner starter skills if mentioned
        if "finance" in lower and not any(s.skill_id == "skill_finance_over_5k" for s in self.skill_forge.list_skills()):
            pub = self.skill_forge.publish_skill(SkillNode(
                skill_id="skill_finance_over_5k",
                name=f"CEO Rule: Refunds > ₹{int(threshold):,} -> Finance",
                parent_id=None,
                task_type="refund",
                priority=75,
                predicates={"is_partner": False, "amount_gt": threshold, "days_lte": 30},
                action="route_finance",
                queue="finance_approvals",
                source="ceo_demo",
                test_cases=[{
                    "case_id": "CEO_SYNTH_FIN", "task_type": "refund", "is_partner": False,
                    "customer_tier": "standard", "amount_inr": threshold + 500, "days_since_delivery": 5,
                    "chargeback_open": False, "expected_action": "route_finance", "expected_queue": "finance_approvals",
                }],
            ))
            if pub.get("published"):
                seeded_skills.append("skill_finance_over_5k")

        if has_partner_exc and not any(s.skill_id == "skill_partner_fast_track" for s in self.skill_forge.list_skills()):
            pub = self.skill_forge.publish_skill(SkillNode(
                skill_id="skill_partner_fast_track",
                name="CEO Rule: Partner Refund Exemption",
                parent_id=None,
                task_type="refund",
                priority=80,
                predicates={"is_partner": True, "amount_lte": 25000, "days_lte": 30},
                action="partner_fast_track",
                queue="partner_desk",
                source="ceo_demo",
                test_cases=[{
                    "case_id": "CEO_SYNTH_PARTNER", "task_type": "refund", "is_partner": True,
                    "customer_tier": "standard", "amount_inr": threshold + 1500, "days_since_delivery": 6,
                    "chargeback_open": False, "expected_action": "partner_fast_track", "expected_queue": "partner_desk",
                }],
            ))
            if pub.get("published"):
                seeded_skills.append("skill_partner_fast_track")

        jmap = JobMap(
            company=company,
            job_name=job_name,
            steps=[
                "1. Inspect customer chargeback & fraud registry",
                "2. Validate mandatory ticket identifiers (order_id, defect photo, amount)",
                "3. Evaluate refund window, INR threshold, VIP & Partner status",
                "4. Route to queue or request customer clarification",
            ],
            decision_rules=rules_found,
            exceptions=exceptions,
            escalation_owners={
                "high_value_refund": "finance_approvals",
                "partner_high_value": "partner_ops_lead",
                "chargeback_dispute": "risk_compliance",
                "uncertain_case": "human_supervisor",
            },
            demo_examples_count=len(worked_examples),
            approved_by_human=approve_job_map,
        )
        self.current_job_map = jmap
        return {**asdict(jmap), "seeded_skills": seeded_skills}
