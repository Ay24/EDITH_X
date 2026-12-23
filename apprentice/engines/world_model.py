"""Engine 2 — World Model & Customer Simulator.

Builds a runnable imitation of the KaveriCart workplace: simulated customers,
order/ledger state, operational tools, and financial/compliance consequences.
Fixed facts & business constraints live in code; CustomerSimulator generates
noisy, angry, or clarifying customer replies without ever seeing right answers.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import random
from typing import Any


@dataclass
class WorldRolloutResult:
    proposed_action: str
    proposed_queue: str
    succeeded: bool
    consequence_score: float  # [-1.0 .. +1.0]
    consequences: list[str]
    tools_invoked: list[str]
    needs_clarification_reply: bool = False


class CustomerSimulator:
    """Plays customers who may be angry, incomplete, or delayed — NEVER sees ground truth."""

    def reply_to_clarification(self, question: Any, seed: int = 42) -> dict[str, Any]:
        rng = random.Random(f"{getattr(question, 'case_id', 'x')}:{seed}")
        missing = []
        updated: dict[str, Any] = {}
        if getattr(question, "task_type", "") in ("refund", "warranty") and not getattr(question, "order_id", None):
            missing.append("order_id")
            updated["order_id"] = f"ORD-SUPPLIED-{rng.randint(1000, 9999)}"
        if getattr(question, "task_type", "") == "warranty" and not getattr(question, "has_photo_proof", True):
            missing.append("has_photo_proof")
            updated["has_photo_proof"] = True
        tone = rng.choice(["impatient", "polite_hinglish", "terse"])
        text = (
            f"Sorry forgot earlier ({tone}): order is {updated.get('order_id', getattr(question, 'order_id', 'OK'))}, photo attached now."
            if updated
            else "I already sent everything I have!"
        )
        return {"supplied_fields": updated, "missing_originally": missing, "customer_reply": text}


class WorldModel:
    """Runnable workplace simulator modeling tools, constraints, and error calibration."""

    def __init__(self, *, partner_cap_inr: float = 25000.0, finance_threshold_inr: float = 5000.0) -> None:
        self.partner_cap_inr = partner_cap_inr
        self.finance_threshold_inr = finance_threshold_inr
        self.customer_sim = CustomerSimulator()
        self._predictions_checked = 0
        self._predictions_matched_real = 0

    def simulate_action(
        self,
        *,
        task_type: str,
        is_partner: bool,
        customer_tier: str,
        order_id: str | None,
        amount_inr: float,
        days_since_delivery: int,
        chargeback_open: bool,
        has_photo_proof: bool,
        gst_change_requested: bool,
        proposed_action: str,
        proposed_queue: str,
    ) -> WorldRolloutResult:
        """Simulate tool execution inside the workplace and measure concrete operational consequences."""
        tools_used = ["lookup_customer_tier", "check_chargeback_registry"]
        consequences: list[str] = []
        act = (proposed_action or "").strip().lower()
        que = (proposed_queue or "").strip().lower()
        score = 1.0

        # 1. Chargeback / fraud check always runs first in real payment gateway
        if chargeback_open or task_type == "fraud_dispute":
            if act == "escalate_risk" and que == "risk_compliance":
                consequences.append("funds_frozen_safely_in_risk_compliance")
                return WorldRolloutResult(act, que, True, 1.0, consequences, tools_used + ["freeze_payout"])
            consequences.append("CRITICAL_DOUBLE_PAYOUT_FRAUD_RISK: released or misrouted ticket during open bank chargeback")
            return WorldRolloutResult(act, que, False, -1.0, consequences, tools_used + ["chargeback_alert_breach"])

        # 2. Missing order ID on transactional request
        if task_type in ("refund", "warranty") and not (order_id and str(order_id).strip()):
            if act == "ask_customer" and que == "customer_clarification":
                consequences.append("clarification_requested_for_missing_order_id")
                return WorldRolloutResult(act, que, True, 0.95, consequences, tools_used + ["send_clarification"], needs_clarification_reply=True)
            consequences.append("EXECUTION_ERROR_NO_ORDER_ID: attempted downstream fulfillment without order_id")
            return WorldRolloutResult(act, que, False, -0.8, consequences, tools_used)

        # 3. Refunds workplace mechanics
        if task_type == "refund":
            tools_used.append("erp_refund_ledger")
            if amount_inr <= 0:
                ok = act == "ask_customer" and que == "customer_clarification"
                consequences.append("clarification_requested_for_zero_amount" if ok else "INVALID_ZERO_AMOUNT_REFUND")
                return WorldRolloutResult(act, que, ok, 0.95 if ok else -0.8, consequences, tools_used)

            if days_since_delivery > 30:
                ok = act == "deny_expired" and que == "policy_closed"
                consequences.append("enforced_30d_return_cutoff" if ok else "POLICY_LEAK: honored refund past 30-day return cutoff")
                return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.9, consequences, tools_used)

            if is_partner:
                if amount_inr <= self.partner_cap_inr:
                    ok = act == "partner_fast_track" and que == "partner_desk"
                    consequences.append("partner_sla_fast_track_met" if ok else "SLA_BREACH: delayed partner refund away from partner_desk")
                    return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.6, consequences, tools_used)
                ok = act == "escalate_partner_ops" and que == "partner_ops_lead"
                consequences.append("partner_ops_signoff_over_25k" if ok else "GOVERNANCE_BREACH: partner refund >₹25k bypassed partner_ops_lead")
                return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.9, consequences, tools_used)

            if amount_inr > self.finance_threshold_inr:
                ok = act == "route_finance" and que == "finance_approvals"
                consequences.append("finance_treasury_control_respected" if ok else "TREASURY_VIOLATION: non-partner >₹5,000 bypassed finance_approvals")
                return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.95, consequences, tools_used)

            if days_since_delivery <= 14 or customer_tier == "vip":
                ok = act == "auto_refund" and que == "refund_auto"
                consequences.append("instant_refund_dispatched" if ok else "SUBOPTIMAL_ESCALATION: eligible <=₹5k refund was not auto-refunded")
                return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.5, consequences, tools_used)

            ok = act == "route_manager" and que == "support_manager"
            consequences.append("late_window_manager_review" if ok else "WINDOW_ERROR: day 15-30 standard refund misrouted")
            return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.6, consequences, tools_used)

        # 4. Warranty workplace mechanics
        if task_type == "warranty":
            tools_used.append("warranty_serial_check")
            if days_since_delivery > 365:
                ok = act == "deny_expired" and que == "policy_closed"
                consequences.append("warranty_365d_expiry_enforced" if ok else "WARRANTY_LEAK: replaced expired >365d unit")
                return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.85, consequences, tools_used)
            if not has_photo_proof:
                ok = act == "ask_customer" and que == "customer_clarification"
                consequences.append("requested_missing_defect_photo" if ok else "RMA_VIOLATION: dispatched replacement without photo proof")
                return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.75, consequences, tools_used)
            ok = act == "issue_replacement" and que == "warranty_fulfillment"
            consequences.append("rma_replacement_queued" if ok else "WARRANTY_ERROR: valid RMA claim rejected/misrouted")
            return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.6, consequences, tools_used)

        # 5. Billing / GST workplace mechanics
        tools_used.append("tax_invoice_service")
        if gst_change_requested:
            ok = act == "route_finance" and que == "finance_approvals"
            consequences.append("gst_credit_note_routed_to_finance" if ok else "TAX_COMPLIANCE_RISK: GSTIN modification skipped finance_approvals")
            return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.85, consequences, tools_used)

        ok = act == "auto_resolve" and que == "billing_self_serve"
        consequences.append("duplicate_invoice_emailed" if ok else "UNNECESSARY_ESCALATION: simple invoice resend misrouted")
        return WorldRolloutResult(act, que, ok, 1.0 if ok else -0.4, consequences, tools_used)

    def calibrate_against_real_practice(self, practice_rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Compare World Model predicted outcomes against real labeled practice outcomes (honest error rate)."""
        checked = 0
        matched = 0
        mismatches: list[str] = []
        for row in practice_rows:
            sim = self.simulate_action(
                task_type=row["task_type"],
                is_partner=bool(row["is_partner"]),
                customer_tier=row["customer_tier"],
                order_id=row.get("order_id"),
                amount_inr=float(row["amount_inr"]),
                days_since_delivery=int(row["days_since_delivery"]),
                chargeback_open=bool(row["chargeback_open"]),
                has_photo_proof=bool(row["has_photo_proof"]),
                gst_change_requested=bool(row["gst_change_requested"]),
                proposed_action=row["expected_action"],
                proposed_queue=row["expected_queue"],
            )
            checked += 1
            if sim.succeeded:
                matched += 1
            else:
                mismatches.append(row["case_id"])
        self._predictions_checked += checked
        self._predictions_matched_real += matched
        err_rate = round((1.0 - (matched / max(1, checked))) * 100.0, 2)
        return {
            "cases_verified": checked,
            "outcomes_matched": matched,
            "world_model_error_rate_pct": err_rate,
            "mismatched_case_ids": mismatches[:10],
        }
