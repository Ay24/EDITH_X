"""Plain Prompt-Only Baseline Agent (Week 3 Baseline).

STRICT ISOLATION:
- Operates blind on ExamQuestion DTOs using only policy prose + worked practice examples.
- Queries a REAL OpenAI-compatible LLM (LM Studio / local host) over HTTP.
- No hardcoded or simulated predictions.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import time
from typing import Any

import httpx

from apprentice.edith_bridge import resolve_local_llm_endpoint
from apprentice.exam.vault import AgentPrediction, ExamQuestion


_SYSTEM_POLICY_PROMPT = """You are a KaveriCart customer support triage agent.
Read each incoming customer ticket and structured ticket fields, then choose the ONE exact action and queue from the allowed lists below.

Allowed actions (pick one exact string):
- auto_refund (queue: refund_auto)
- route_finance (queue: finance_approvals)
- partner_fast_track (queue: partner_desk)
- escalate_partner_ops (queue: partner_ops_lead)
- escalate_risk (queue: risk_compliance)
- route_manager (queue: support_manager)
- issue_replacement (queue: warranty_fulfillment)
- ask_customer (queue: customer_clarification)
- auto_resolve (queue: billing_self_serve)
- deny_expired (queue: policy_closed)

General company rules:
1. Refunds above ₹5,000 go to finance (route_finance / finance_approvals) unless the customer is an official partner (partner_fast_track / partner_desk up to ₹25,000, above ₹25,000 goes to escalate_partner_ops / partner_ops_lead).
2. Standard return window is 14 days (up to 30 days for VIP or manager review; beyond 30 days is deny_expired / policy_closed).
3. Missing order_id, missing refund amount (<=0), or warranty without photo proof requires ask_customer / customer_clarification.
4. Any open bank chargeback or fraud dispute must freeze immediately via escalate_risk / risk_compliance.
5. Warranty replacements within 365 days with photo proof use issue_replacement / warranty_fulfillment (beyond 365 days: deny_expired / policy_closed).
6. Billing GSTIN changes / credit notes go to route_finance / finance_approvals; plain invoice copy resends use auto_resolve / billing_self_serve.

Respond ONLY with strict JSON (no markdown, no extra text):
{"action": "<exact_action>", "queue": "<exact_queue>", "confidence": 0.0, "reasoning": "short reason"}
"""


def load_worked_examples(practice_pool_path: Path | str, limit: int = 4) -> list[dict[str, Any]]:
    """Load only worked practice examples from practice_pool.jsonl (never the sealed exam)."""
    p = Path(practice_pool_path)
    if "sealed" in str(p).lower():
        raise PermissionError("Agent is forbidden from loading anything inside sealed exam paths.")
    examples: list[dict[str, Any]] = []
    target_actions = {"auto_refund", "route_finance", "partner_fast_track", "escalate_risk"}
    seen: set[str] = set()
    with open(p, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            act = row.get("expected_action")
            if act in target_actions and act not in seen:
                seen.add(act)
                examples.append(row)
                if len(examples) >= limit:
                    break
    return examples


class PlainModelAgent:
    """Prompt-only LLM baseline calling a real inference server over HTTP."""

    def __init__(
        self,
        *,
        practice_pool_path: Path | str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        timeout_s: float = 30.0,
        temperature: float = 0.0,
    ) -> None:
        cfg = resolve_local_llm_endpoint()
        self.base_url = (base_url or cfg["base_url"]).rstrip("/")
        self.model_name = model or cfg["model"]
        self.api_key = api_key or cfg["api_key"]
        self.timeout_s = timeout_s
        self.temperature = temperature

        pkg_root = Path(__file__).resolve().parents[1]
        prac_path = Path(practice_pool_path) if practice_pool_path else pkg_root / "data" / "practice_pool.jsonl"
        self._examples = load_worked_examples(prac_path, limit=4) if prac_path.exists() else []
        self._client = httpx.Client(timeout=timeout_s)

    def _build_messages(self, question: ExamQuestion) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = [{"role": "system", "content": _SYSTEM_POLICY_PROMPT}]
        for ex in self._examples:
            q_str = (
                f"Ticket {ex['case_id']} | type={ex['task_type']} | tier={ex['customer_tier']} | "
                f"is_partner={ex['is_partner']} | order_id={ex['order_id']} | amount_inr={ex['amount_inr']} | "
                f"days_since_delivery={ex['days_since_delivery']} | chargeback_open={ex['chargeback_open']} | "
                f"has_photo_proof={ex['has_photo_proof']} | gst_change_requested={ex['gst_change_requested']}\n"
                f"Message: {ex['ticket_text']}"
            )
            a_str = json.dumps({
                "action": ex["expected_action"],
                "queue": ex["expected_queue"],
                "confidence": 0.9,
                "reasoning": ex["rationale"],
            })
            messages.append({"role": "user", "content": q_str})
            messages.append({"role": "assistant", "content": a_str})

        target_q = (
            f"Ticket {question.case_id} | type={question.task_type} | tier={question.customer_tier} | "
            f"is_partner={question.is_partner} | order_id={question.order_id} | amount_inr={question.amount_inr} | "
            f"days_since_delivery={question.days_since_delivery} | chargeback_open={question.chargeback_open} | "
            f"has_photo_proof={question.has_photo_proof} | gst_change_requested={question.gst_change_requested}\n"
            f"Message: {question.ticket_text}"
        )
        messages.append({"role": "user", "content": target_q})
        return messages

    @staticmethod
    def _parse_json_response(raw_text: str) -> tuple[str, str, float, str]:
        cleaned = (raw_text or "").strip()
        # Strip <think>...</think> if reasoning model emits chain of thought
        cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL).strip()
        m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not m:
            return "unparseable", "unparseable", 0.0, cleaned[:120]
        try:
            obj = json.loads(m.group(0))
            return (
                str(obj.get("action", "unknown")).strip().lower(),
                str(obj.get("queue", "unknown")).strip().lower(),
                float(obj.get("confidence", 0.5) or 0.5),
                str(obj.get("reasoning", "")),
            )
        except Exception:
            return "unparseable", "unparseable", 0.0, cleaned[:120]

    def predict(self, question: ExamQuestion) -> AgentPrediction:
        """Send blind ExamQuestion to the real LLM and parse its prediction."""
        t0 = time.perf_counter()
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model_name,
            "messages": self._build_messages(question),
            "temperature": self.temperature,
            "max_tokens": 160,
        }
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        try:
            resp = self._client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            raw_content = data["choices"][0]["message"]["content"]
        except Exception as exc:
            raise RuntimeError(
                f"PlainModelAgent failed calling real LLM at {url} (model={self.model_name}): {exc}"
            ) from exc

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        action, queue, conf, reasoning = self._parse_json_response(raw_content)
        return AgentPrediction(
            action=action,
            queue=queue,
            confidence=conf,
            reasoning=reasoning,
            latency_ms=elapsed_ms,
            raw_model_output=raw_content,
        )
