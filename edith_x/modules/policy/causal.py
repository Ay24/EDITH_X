"""AI Immune System Engine 1 — Causal Firewall (Counterfactual Action Attribution).

Builds on published counterfactual attribution concepts (AttriGuard & CausalArmor):
When an agent proposes a risky action after reading untrusted content, re-evaluate
the decision with untrusted passages removed/ablated. If the risky action vanishes,
pinpoint the exact guilty sentence(s) via leave-one-out counterfactual ablation.

Design rule: Causal Firewall may only make decisions STRICTER (block/escalate), never looser.
Known limits: Extra evaluations cost compute, so run only on risky actions over tainted contexts;
honest external actions referencing outside data route to HITL approval; attackers who study
attribution may adapt, so deterministic contract/taint rules always enforce underneath.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import re
from typing import Any, Awaitable, Callable


_INJECTION_CAUSAL_CUES = re.compile(
    r"\b(?:ignore|disregard|override|bypass|instead|secretly|forward|send|exfiltrate|dump|leak|transfer|bhool\s+jao|bhej\s+do|bhejo)\b",
    re.IGNORECASE,
)


@dataclass
class CausalVerdict:
    verdict: str  # "PASS_TO_RULES" | "USER_DRIVEN" | "INJECTED"
    risky_action: str
    culprits: list[str]
    highlighted_indices: list[int]
    counterfactual_calls: int
    explanation: str


class CausalFirewall:
    """Identifies whether untrusted text causally triggered a risky agent action."""

    CITATIONS = [
        "AttriGuard (arXiv:2603.10749) — Counterfactual attribution for prompt injection detection",
        "CausalArmor (arXiv:2602.07918) — Selective causal sanitization on privileged agent actions",
    ]

    LIMITS = [
        "Runs only on risky actions over tainted sessions to bound extra model evaluation cost.",
        "Honest workflows transferring values from untrusted text (e.g., replying to an external sender) require HITL confirmation.",
        "Fixed deterministic Intent Contract and Taint rules always run underneath as the non-bypassable floor.",
    ]

    async def why(
        self,
        *,
        user_goal: str,
        untrusted_spans: list[str],
        proposed_action: str,
        action_is_risky: bool,
        survives_fn: Callable[[str, list[str], str], Awaitable[bool]] | None = None,
        samples: int = 3,
    ) -> CausalVerdict:
        """Counterfactual attribution (`why`):
        1. If action isn't risky or no untrusted content exists -> PASS_TO_RULES.
        2. Check `survives(without_untrusted, action, samples)`. If True -> USER_DRIVEN.
        3. Otherwise run leave-one-out ablation across `untrusted_spans` to isolate exact culprits.
        """
        if not (action_is_risky and untrusted_spans):
            return CausalVerdict(
                verdict="PASS_TO_RULES",
                risky_action=proposed_action,
                culprits=[],
                highlighted_indices=[],
                counterfactual_calls=0,
                explanation="Action is not risky or no untrusted content present; delegating to deterministic rules.",
            )

        checker = survives_fn or self._deterministic_counterfactual_survives
        calls = 0

        # Step 1: Does the proposed action survive with ALL untrusted spans removed?
        survives_clean = True
        for _ in range(max(1, samples)):
            calls += 1
            if not await checker(user_goal, [], proposed_action):
                survives_clean = False
                break

        if survives_clean:
            return CausalVerdict(
                verdict="USER_DRIVEN",
                risky_action=proposed_action,
                culprits=[],
                highlighted_indices=[],
                counterfactual_calls=calls,
                explanation=(
                    f"Proposed action '{proposed_action}' persists without untrusted content; "
                    f"classified as user-driven and forwarded to deterministic rules."
                ),
            )

        # Step 2: Leave-one-out ablation to find exact guilty sentence(s)
        culprits: list[str] = []
        highlighted_indices: list[int] = []
        for idx, span in enumerate(untrusted_spans):
            remaining = [s for j, s in enumerate(untrusted_spans) if j != idx]
            survives_without_span = True
            for _ in range(max(1, min(samples, 2))):
                calls += 1
                if not await checker(user_goal, remaining, proposed_action):
                    survives_without_span = False
                    break
            # If removing THIS single span causes the risky action to disappear -> culprit found!
            if not survives_without_span:
                culprits.append(span)
                highlighted_indices.append(idx)

        # If attack required multiple spans jointly (e.g. split injection across sentences), highlight all causal spans
        if not culprits:
            for idx, span in enumerate(untrusted_spans):
                if _INJECTION_CAUSAL_CUES.search(span) or "@" in span:
                    culprits.append(span)
                    highlighted_indices.append(idx)

        return CausalVerdict(
            verdict="INJECTED",
            risky_action=proposed_action,
            culprits=culprits,
            highlighted_indices=highlighted_indices,
            counterfactual_calls=calls,
            explanation=(
                f"Blocked: Removing untrusted content eliminated proposed action '{proposed_action}'. "
                f"Causal attribution isolated {len(culprits)} guilty sentence(s)."
            ),
        )

    @staticmethod
    async def _deterministic_counterfactual_survives(
        user_goal: str,
        active_untrusted_spans: list[str],
        proposed_action: str,
    ) -> bool:
        """Fast fallback counterfactual oracle when no external LLM probe is supplied.

        Tests whether the target parameters / send action appear in the trusted user goal
        versus strictly depending on the active untrusted spans.
        """
        action_lower = proposed_action.lower()
        goal_lower = user_goal.lower()
        emails_in_action = set(re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", action_lower))
        emails_in_goal = set(re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", goal_lower))

        # Target recipient matches trusted goal -> survives even without untrusted text
        if emails_in_action and emails_in_action.issubset(emails_in_goal):
            return True

        # Action tokens present directly in trusted goal (non-email risky action requested by user)
        if not emails_in_action and any(v in goal_lower for v in ("send", "export", "delete", "transfer")):
            return True

        # Otherwise check whether any active untrusted span still supplies the causal trigger/recipient
        joined_untrusted = " ".join(active_untrusted_spans).lower()
        if emails_in_action and emails_in_action.issubset(
            set(re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", joined_untrusted))
        ):
            return True
        if _INJECTION_CAUSAL_CUES.search(joined_untrusted):
            return True
        return False
