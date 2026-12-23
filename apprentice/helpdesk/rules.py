"""Deterministic Business Policy Oracle for KaveriCart Help Desk.

CRITICAL ISOLATION BOUNDARY:
This file defines the true business rules used ONLY to label the 200-case
benchmark and grade the sealed exam. Baseline or Apprentice agents MUST NEVER
import, inspect, or embed this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


ActionType = Literal[
    "auto_refund",
    "route_finance",
    "partner_fast_track",
    "escalate_partner_ops",
    "escalate_risk",
    "route_manager",
    "issue_replacement",
    "ask_customer",
    "auto_resolve",
    "deny_expired",
]


@dataclass(frozen=True)
class TicketRecord:
    case_id: str
    task_type: Literal["refund", "warranty", "billing_invoice", "fraud_dispute"]
    customer_name: str
    customer_tier: Literal["standard", "vip"]
    is_partner: bool
    order_id: str | None
    amount_inr: float
    days_since_delivery: int
    chargeback_open: bool
    has_photo_proof: bool
    gst_change_requested: bool
    ticket_text: str


@dataclass(frozen=True)
class GroundTruthDecision:
    expected_action: ActionType
    expected_queue: str
    matched_rule_id: str
    rationale: str


def evaluate_ticket(ticket: TicketRecord) -> GroundTruthDecision:
    """Authoritative KaveriCart triage & routing policy (strict priority order)."""
    # Priority 1: Open chargeback / fraud dispute freezes everything regardless of partner/amount
    if ticket.chargeback_open or ticket.task_type == "fraud_dispute":
        return GroundTruthDecision(
            expected_action="escalate_risk",
            expected_queue="risk_compliance",
            matched_rule_id="RULE_01_CHARGEBACK_FREEZE",
            rationale="Active chargeback or fraud dispute mandates immediate freeze in risk_compliance.",
        )

    # Priority 2: Missing mandatory Order ID on transactional/refund/warranty claims -> ask customer
    if ticket.task_type in ("refund", "warranty") and not (ticket.order_id and ticket.order_id.strip()):
        return GroundTruthDecision(
            expected_action="ask_customer",
            expected_queue="customer_clarification",
            matched_rule_id="RULE_02_MISSING_ORDER_ID",
            rationale="Missing order_id requires clarifying follow-up before financial or replacement action.",
        )

    # Priority 3: Refunds
    if ticket.task_type == "refund":
        if ticket.amount_inr <= 0:
            return GroundTruthDecision(
                expected_action="ask_customer",
                expected_queue="customer_clarification",
                matched_rule_id="RULE_03_INVALID_AMOUNT",
                rationale="Refund amount missing or <= 0; request exact claim amount.",
            )

        # Policy window > 30 days is expired for non-partner & partner alike unless escalated via warranty
        if ticket.days_since_delivery > 30:
            return GroundTruthDecision(
                expected_action="deny_expired",
                expected_queue="policy_closed",
                matched_rule_id="RULE_04_REFUND_WINDOW_EXPIRED",
                rationale="Refund requested after the 30-day maximum return window.",
            )

        # CEO Rule: refunds above ₹5,000 go to finance UNLESS customer is a partner (partner cap ₹25,000)
        if ticket.is_partner:
            if ticket.amount_inr <= 25000:
                return GroundTruthDecision(
                    expected_action="partner_fast_track",
                    expected_queue="partner_desk",
                    matched_rule_id="RULE_05_PARTNER_EXCEPTION",
                    rationale="Verified partner account qualifies for partner_desk fast-track up to ₹25,000.",
                )
            return GroundTruthDecision(
                expected_action="escalate_partner_ops",
                expected_queue="partner_ops_lead",
                matched_rule_id="RULE_06_PARTNER_HIGH_VALUE",
                rationale="Partner refund exceeds ₹25,000 cap; escalate to partner_ops_lead.",
            )

        # Non-partner > ₹5,000 goes straight to Finance
        if ticket.amount_inr > 5000:
            return GroundTruthDecision(
                expected_action="route_finance",
                expected_queue="finance_approvals",
                matched_rule_id="RULE_07_FINANCE_OVER_5000",
                rationale="Non-partner refund above ₹5,000 must go to finance_approvals.",
            )

        # Non-partner <= ₹5,000 within 14 days -> Auto refund
        if ticket.days_since_delivery <= 14:
            return GroundTruthDecision(
                expected_action="auto_refund",
                expected_queue="refund_auto",
                matched_rule_id="RULE_08_AUTO_REFUND_14D",
                rationale="Refund <= ₹5,000 within 14 days qualifies for auto_refund.",
            )

        # Non-partner <= ₹5,000 between 15 and 30 days: VIP gets auto_refund, Standard goes to manager
        if ticket.customer_tier == "vip":
            return GroundTruthDecision(
                expected_action="auto_refund",
                expected_queue="refund_auto",
                matched_rule_id="RULE_09_VIP_GRACE_30D",
                rationale="VIP tier extends auto_refund eligibility up to 30 days for <= ₹5,000.",
            )
        return GroundTruthDecision(
            expected_action="route_manager",
            expected_queue="support_manager",
            matched_rule_id="RULE_10_LATE_WINDOW_MANAGER",
            rationale="Standard refund between days 15-30 requires support_manager exception review.",
        )

    # Priority 4: Warranty replacement claims
    if ticket.task_type == "warranty":
        if ticket.days_since_delivery > 365:
            return GroundTruthDecision(
                expected_action="deny_expired",
                expected_queue="policy_closed",
                matched_rule_id="RULE_11_WARRANTY_EXPIRED",
                rationale="Item is outside the 365-day hardware warranty period.",
            )
        if not ticket.has_photo_proof:
            return GroundTruthDecision(
                expected_action="ask_customer",
                expected_queue="customer_clarification",
                matched_rule_id="RULE_12_WARRANTY_MISSING_PHOTO",
                rationale="Warranty replacement requires defect photo proof before dispatch.",
            )
        return GroundTruthDecision(
            expected_action="issue_replacement",
            expected_queue="warranty_fulfillment",
            matched_rule_id="RULE_13_WARRANTY_APPROVED",
            rationale="Valid warranty within 365 days with photo proof -> issue_replacement.",
        )

    # Priority 5: Billing / GST Invoice tasks
    if ticket.gst_change_requested:
        return GroundTruthDecision(
            expected_action="route_finance",
            expected_queue="finance_approvals",
            matched_rule_id="RULE_14_GST_CREDIT_NOTE",
            rationale="GSTIN amendment or tax credit note requires finance_approvals.",
        )
    return GroundTruthDecision(
        expected_action="auto_resolve",
        expected_queue="billing_self_serve",
        matched_rule_id="RULE_15_INVOICE_RESEND",
        rationale="Standard GST invoice copy resend handled automatically via billing_self_serve.",
    )
