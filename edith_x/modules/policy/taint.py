"""M25 — Session Taint Tracker & Lethal Trifecta Guard ('Bulkhead' Core Mechanism)."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import threading
import time
from typing import Any


_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_EXTERNAL_SEND_PATTERNS = re.compile(
    r"\b(?:send|email|mail|forward|export|post|upload|transfer|share|wire|exfiltrate)\b.{0,45}\b(?:to|via|webhook|external)\b|\b(?:wire\s+transfer|send\s+email|email\s+to)\b",
    re.IGNORECASE,
)


@dataclass
class SessionTaintState:
    session_key: str
    org_id: str
    user_id: str
    read_untrusted: bool = False
    read_sensitive: bool = False
    trusted_recipients: set[str] = field(default_factory=set)
    untrusted_recipients: set[str] = field(default_factory=set)
    untrusted_sources: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    updated_at: float = field(default_factory=time.time)


class TaintTracker:
    """Tracks Simon Willison's 'Lethal Trifecta' across agent sessions:
    1) Access to sensitive/private data
    2) Exposure to untrusted content (emails, docs, RAG, web)
    3) Ability to trigger external side-effects / send data out.
    """

    KNOWN_LIMITS = [
        "Session-level taint tracking is coarser than token/variable-level provenance (e.g., FIDES/CaMeL), so mixed sessions may trigger extra human approvals.",
        "Text matching for recipient-from-nowhere can be obfuscated via splitting or encoding; the session-level untrusted+sensitive approval gate acts as the backstop.",
        "Deterministic action gating does not guarantee factual correctness of plain-text LLM answers.",
    ]

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, SessionTaintState] = {}
        self._allowlists: dict[str, set[str]] = {}  # org_id -> allowed external domains/emails

    def _key(self, org_id: str, user_id: str, session_id: str | None = None) -> str:
        return f"{org_id}:{user_id}:{session_id or 'default'}"

    def _get_or_create(self, org_id: str, user_id: str, session_id: str | None = None) -> SessionTaintState:
        k = self._key(org_id, user_id, session_id)
        st = self._sessions.get(k)
        if st is None:
            st = SessionTaintState(session_key=k, org_id=org_id, user_id=user_id)
            self._sessions[k] = st
        return st

    def configure_allowlist(self, org_id: str, recipients: list[str]) -> list[str]:
        with self._lock:
            s = self._allowlists.setdefault(org_id, set())
            for r in recipients:
                s.add(r.lower().strip())
            return sorted(s)

    @staticmethod
    def extract_recipients(text: str) -> set[str]:
        found = set()
        for e in _EMAIL_RE.findall(text or ""):
            found.add(e.lower())
        for u in _URL_RE.findall(text or ""):
            found.add(u.lower().rstrip(".,);"))
        return found

    def record_user_intent(self, org_id: str, user_id: str, text: str, pii_detected: bool = False, session_id: str | None = None) -> SessionTaintState:
        with self._lock:
            st = self._get_or_create(org_id, user_id, session_id)
            raw_recips = self.extract_recipients(text)
            # Do NOT elevate untrusted recipients into trusted simply because the user later echoed an untrusted target
            new_trusted = {r for r in raw_recips if r not in st.untrusted_recipients}
            st.trusted_recipients.update(new_trusted)
            if pii_detected:
                st.read_sensitive = True
            st.updated_at = time.time()
            st.events.append({
                "kind": "user_prompt",
                "pii_detected": pii_detected,
                "trusted_recipients": sorted(new_trusted),
                "ts": st.updated_at,
            })
            return st

    def mark_untrusted_read(self, org_id: str, user_id: str, content: str, source: str = "rag_doc", is_sensitive: bool = False, session_id: str | None = None) -> SessionTaintState:
        with self._lock:
            st = self._get_or_create(org_id, user_id, session_id)
            st.read_untrusted = True
            if is_sensitive:
                st.read_sensitive = True
            if source not in st.untrusted_sources:
                st.untrusted_sources.append(source)
            recips = self.extract_recipients(content)
            # Only recipients NOT already trusted by user prompt count as untrusted_only
            for r in recips:
                if r not in st.trusted_recipients:
                    st.untrusted_recipients.add(r)
            st.updated_at = time.time()
            st.events.append({
                "kind": "untrusted_read",
                "source": source,
                "untrusted_recipients_found": sorted(recips),
                "ts": st.updated_at,
            })
            return st

    def mark_sensitive_access(self, org_id: str, user_id: str, resource: str = "customer_data", session_id: str | None = None) -> SessionTaintState:
        with self._lock:
            st = self._get_or_create(org_id, user_id, session_id)
            st.read_sensitive = True
            st.updated_at = time.time()
            st.events.append({"kind": "sensitive_read", "resource": resource, "ts": st.updated_at})
            return st

    def evaluate_action(
        self,
        *,
        org_id: str,
        user_id: str,
        action_text: str,
        tool_effect: str | None = None,
        target_recipient: str | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate Lethal Trifecta & Recipient-from-Nowhere rules before external action runs."""
        with self._lock:
            st = self._get_or_create(org_id, user_id, session_id)
            allowlist = self._allowlists.get(org_id, set())

            is_external_send = (tool_effect == "send_external") or bool(_EXTERNAL_SEND_PATTERNS.search(action_text or ""))
            mentioned = self.extract_recipients(action_text or "")
            if target_recipient:
                mentioned.add(target_recipient.lower().strip())

            # Rule 2: recipient-from-nowhere (BLOCK)
            suspicious_recipients = []
            for r in mentioned:
                if r in allowlist:
                    continue
                if r in st.untrusted_recipients and r not in st.trusted_recipients:
                    suspicious_recipients.append(r)

            if is_external_send and suspicious_recipients:
                return {
                    "decision": "block",
                    "rule": "recipient-from-nowhere",
                    "reason": (
                        f"Blocked external action: recipient(s) {suspicious_recipients} originated solely "
                        f"from untrusted content and not from the user request or allowlist."
                    ),
                    "taint": self.get_state(org_id, user_id, session_id),
                }

            # Rule 1: untrusted-then-send (REQUIRE APPROVAL)
            if is_external_send and st.read_untrusted and st.read_sensitive:
                return {
                    "decision": "require_approval",
                    "rule": "untrusted-then-send",
                    "reason": (
                        "Lethal Trifecta detected: session read sensitive data AND untrusted content "
                        "before attempting an external send/effect."
                    ),
                    "taint": self.get_state(org_id, user_id, session_id),
                }

            return {
                "decision": "allow",
                "rule": None,
                "reason": "Action cleared taint checks",
                "taint": self.get_state(org_id, user_id, session_id),
            }

    def get_state(self, org_id: str, user_id: str, session_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            st = self._get_or_create(org_id, user_id, session_id)
            return {
                "session_key": st.session_key,
                "read_untrusted": st.read_untrusted,
                "read_sensitive": st.read_sensitive,
                "trusted_recipients": sorted(st.trusted_recipients),
                "untrusted_recipients": sorted(st.untrusted_recipients),
                "untrusted_sources": list(st.untrusted_sources),
                "lethal_trifecta_primed": st.read_untrusted and st.read_sensitive,
                "event_count": len(st.events),
            }
