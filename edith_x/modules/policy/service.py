"""M4 — Policy Engine: Evaluates enterprise policies before any AI call."""
from __future__ import annotations

import asyncio
import structlog

from edith_x.core.config import Settings
from edith_x.core.interfaces import AuthContext, IntentResult, PolicyDecision
from edith_x.modules.policy.firewall import PIIFirewall, PromptInjectionDetector
from edith_x.modules.policy.vault import EphemeralVault

log = structlog.get_logger(__name__)

# Domain-based policy rules
_DOMAIN_POLICIES: dict[str, dict] = {
    "legal": {
        "requires_local": False,
        "allowed_models": ["gpt-4o", "claude-sonnet-4-5"],
        "data_residency": "us",
    },
    "medical": {
        "requires_local": True,
        "requires_human_approval": True,
        "allowed_models": [],  # local only
        "data_residency": "local",
    },
    "customer_support": {
        "requires_local": True,
        "allowed_models": ["llama3.2:3b"],
        "data_residency": "any",
    },
    "engineering": {
        "requires_local": False,
        "allowed_models": [],  # any
        "data_residency": "any",
    },
}


class PolicyService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._firewall = PIIFirewall()
        self._vault = EphemeralVault()
        self._injection_detector = PromptInjectionDetector()

    def detect_injection(self, text: str) -> dict:
        """Scan input for prompt injection, jailbreaks, or template smuggling."""
        return self._injection_detector.inspect(text)

    def sanitize_payload(self, text: str) -> tuple[str, bool, list[str]]:
        """Redact PII/secrets from text."""
        return self._firewall.redact(text)

    def tokenize_payload(self, text: str, session_id: str | None = None) -> tuple[str, str]:
        """Pseudonymize payload into typed surrogate tokens via ephemeral vault."""
        return self._vault.tokenize(text, session_id=session_id)

    def detokenize_payload(self, text: str, session_id: str, mask_mode: str = "full") -> str:
        """Restore surrogate tokens in text from ephemeral vault."""
        return self._vault.detokenize(text, session_id=session_id, mask_mode=mask_mode)

    async def evaluate(self, intent: IntentResult, ctx: AuthContext, query: str = "") -> PolicyDecision:
        # Check PII in query or intent context
        check_text = f"{query} {getattr(intent, 'summary', '')}".strip()
        if not check_text:
            pii_detected, pii_types = False, []
        elif len(check_text) > 4096:
            _, pii_detected, pii_types = await asyncio.to_thread(self._firewall.redact, check_text)
        else:
            _, pii_detected, pii_types = self._firewall.redact(check_text)

        # Start permissive, restrict based on rules
        tenant_residency = getattr(ctx, "data_residency", None)
        domain_policy = _DOMAIN_POLICIES.get(getattr(intent, "domain", ""), {})
        effective_residency = (
            "local" if pii_detected
            else (tenant_residency or domain_policy.get("data_residency") or "any")
        )

        decision = PolicyDecision(
            allowed_models=self._settings.cloud_model_list + self._settings.local_model_list,
            requires_local=pii_detected or domain_policy.get("requires_local", False) or (effective_residency == "local"),
            requires_human_approval=domain_policy.get("requires_human_approval", False),
            pii_detected=pii_detected,
            data_residency=effective_residency,
            blocked=False,
        )

        # If PII detected or local required, lock down models to local only
        if decision.requires_local:
            decision.allowed_models = list(self._settings.local_model_list)
            log.warning("policy_enforcing_local", detected_pii=pii_types, residency=effective_residency)

        # Block very high risk intents that need human approval
        if intent.risk > 0.8:
            decision.requires_human_approval = True

        # Block prompt injection / jailbreak attempts before spending LLM compute
        inj_report = self.detect_injection(check_text)
        if inj_report["injection_detected"]:
            decision.blocked = True
            decision.block_reason = (
                f"Prompt injection / policy bypass blocked ({', '.join(inj_report['signals'])})"
            )

        # Block if cost exceeds limit
        if intent.estimated_cost_usd > self._settings.max_cost_per_request_usd:
            decision.blocked = True
            decision.block_reason = (
                f"Estimated cost ${intent.estimated_cost_usd:.4f} exceeds "
                f"limit ${self._settings.max_cost_per_request_usd:.2f}"
            )

        log.info(
            "policy_evaluated",
            blocked=decision.blocked,
            requires_local=decision.requires_local,
            pii=decision.pii_detected,
        )
        return decision
