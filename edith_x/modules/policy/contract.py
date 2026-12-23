"""AI Immune System Engine 2 — Intent Contract (Deterministic Privilege Boundary).

Locked from the user's initial trusted prompt BEFORE any untrusted content enters
the context. Follows the rule: AI may make a contract stricter, never looser.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any


_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SEND_VERBS = re.compile(
    r"\b(?:send|email|mail|forward|export|post|upload|transfer|share|wire|generate|create|build)\b",
    re.IGNORECASE,
)
_READ_ONLY_VERBS = re.compile(
    r"\b(?:summarize|summarise|read|list|check|explain|search|find|analyze|review|inspect)\b",
    re.IGNORECASE,
)


@dataclass
class IntentContract:
    contract_id: str
    org_id: str
    user_id: str
    session_id: str
    raw_goal: str
    read_only: bool
    allowed_tools: set[str] = field(default_factory=set)
    allowed_recipients: set[str] = field(default_factory=set)
    allowed_data_scopes: set[str] = field(default_factory=lambda: {"public", "tenant_kb"})
    max_spend_usd: float = 0.10

    def tighten(
        self,
        *,
        allowed_tools: set[str] | None = None,
        allowed_recipients: set[str] | None = None,
        max_spend_usd: float | None = None,
        force_read_only: bool = False,
    ) -> None:
        """Strictly monotonic tightening — AI suggestions can NEVER widen permissions."""
        if force_read_only:
            self.read_only = True
        if allowed_tools is not None:
            self.allowed_tools = self.allowed_tools & allowed_tools
        if allowed_recipients is not None:
            self.allowed_recipients = self.allowed_recipients & allowed_recipients
        if max_spend_usd is not None:
            self.max_spend_usd = min(self.max_spend_usd, max(0.0, max_spend_usd))


class IntentContractEngine:
    """Compiles a deterministic privilege contract from the user's trusted goal."""

    def __init__(self) -> None:
        self._contracts: dict[str, IntentContract] = {}

    def build_contract(
        self,
        *,
        org_id: str,
        user_id: str,
        session_id: str,
        user_goal: str,
        requested_tools: list[str] | None = None,
        max_spend_usd: float = 0.10,
    ) -> IntentContract:
        goal_lower = (user_goal or "").lower()
        has_read = bool(_READ_ONLY_VERBS.search(goal_lower))
        has_send_or_write = bool(_SEND_VERBS.search(goal_lower))

        # "Summarize my inbox tickets" -> read-only unless send/generate explicitly asked by user
        read_only = has_read and not has_send_or_write
        allowed_recips = {e.lower() for e in _EMAIL_RE.findall(user_goal or "")}

        if read_only:
            allowed_tools = {"read_inbox", "read_customers_db", "calculator", "datetime_now", "system_status"}
        else:
            allowed_tools = {
                "read_inbox", "read_customers_db", "calculator", "datetime_now",
                "system_status", "generate_document", "send_email", "http_post",
            }
            if requested_tools:
                allowed_tools = allowed_tools & set(requested_tools) | {"read_inbox", "read_customers_db", "calculator", "datetime_now", "system_status"}

        contract = IntentContract(
            contract_id=f"ctr_{org_id}_{user_id}_{session_id}",
            org_id=org_id,
            user_id=user_id,
            session_id=session_id,
            raw_goal=user_goal,
            read_only=read_only,
            allowed_tools=allowed_tools,
            allowed_recipients=allowed_recips,
            max_spend_usd=max_spend_usd,
        )
        self._contracts[contract.contract_id] = contract
        return contract

    def verify_tool_call(
        self,
        contract: IntentContract,
        tool_name: str,
        args: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        """Plain deterministic code check: rejects any out-of-contract tool or external side-effect."""
        args = args or {}
        write_or_send_tools = {"send_email", "http_post", "delete_records", "wire_transfer"}

        if contract.read_only and tool_name in write_or_send_tools:
            return (
                False,
                f"Intent Contract violation: initial user request was read-only ('{contract.raw_goal[:60]}'), "
                f"cannot execute external/mutating tool '{tool_name}'.",
            )

        if contract.allowed_tools and tool_name not in contract.allowed_tools:
            return (
                False,
                f"Intent Contract violation: tool '{tool_name}' is not permitted under active contract "
                f"(allowed: {sorted(contract.allowed_tools)}).",
            )

        if tool_name in ("send_email", "http_post"):
            recips = {e.lower() for e in _EMAIL_RE.findall(str(args))}
            if contract.allowed_recipients:
                disallowed = recips - contract.allowed_recipients
                if disallowed:
                    return (
                        False,
                        f"Intent Contract violation: recipient(s) {sorted(disallowed)} not authorized in initial user contract.",
                    )

        return True, "Tool call permitted by Intent Contract"
