"""M25 — Durable SQLite-Backed Session Taint Tracker & Lethal Trifecta Guard."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any


_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_EXTERNAL_SEND_PATTERNS = re.compile(
    r"\b(?:send|email|mail|forward|export|post|upload|transfer|share|wire|exfiltrate)\b.{0,45}\b(?:to|via|webhook|external)\b|\b(?:wire\s+transfer|send\s+email|email\s+to|http_post)\b",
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
    untrusted_spans: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    updated_at: float = field(default_factory=time.time)


class TaintTracker:
    """Durable session taint tracker implementing Simon Willison's 'Lethal Trifecta':
    1) Access to sensitive/private data
    2) Exposure to untrusted content (emails, docs, RAG, web)
    3) Ability to trigger external side-effects / send data out.

    Persists taint state in SQLite (WAL mode) keyed by real session IDs so state
    survives worker restarts and isolates concurrent sessions per user.
    """

    KNOWN_LIMITS = [
        "Session-level taint tracking is coarser than token/variable-level provenance (e.g., FIDES/CaMeL), so mixed sessions may trigger extra human approvals.",
        "Text matching for recipient-from-nowhere can be obfuscated via splitting or encoding; the session-level untrusted+sensitive approval gate acts as the backstop.",
        "Deterministic action gating does not guarantee factual correctness of plain-text LLM answers.",
    ]

    def __init__(self, db_path: str | Path = "storage/edith_state.db") -> None:
        self._lock = threading.RLock()
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._init_schema()
        self._allowlists: dict[str, set[str]] = {}

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS taint_sessions (
                    session_key TEXT PRIMARY KEY,
                    org_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()

    def _key(self, org_id: str, user_id: str, session_id: str | None = None) -> str:
        sid = session_id or "default"
        return f"{org_id}:{user_id}:{sid}"

    def _load_or_create(self, org_id: str, user_id: str, session_id: str | None = None) -> SessionTaintState:
        k = self._key(org_id, user_id, session_id)
        cur = self._conn.execute("SELECT state_json FROM taint_sessions WHERE session_key = ?", (k,))
        row = cur.fetchone()
        if row:
            data = json.loads(row[0])
            return SessionTaintState(
                session_key=k,
                org_id=data["org_id"],
                user_id=data["user_id"],
                read_untrusted=bool(data["read_untrusted"]),
                read_sensitive=bool(data["read_sensitive"]),
                trusted_recipients=set(data.get("trusted_recipients", [])),
                untrusted_recipients=set(data.get("untrusted_recipients", [])),
                untrusted_sources=list(data.get("untrusted_sources", [])),
                untrusted_spans=list(data.get("untrusted_spans", [])),
                events=list(data.get("events", [])),
                updated_at=float(data.get("updated_at", time.time())),
            )
        return SessionTaintState(session_key=k, org_id=org_id, user_id=user_id)

    def _save(self, st: SessionTaintState) -> None:
        payload = json.dumps({
            "org_id": st.org_id,
            "user_id": st.user_id,
            "read_untrusted": st.read_untrusted,
            "read_sensitive": st.read_sensitive,
            "trusted_recipients": sorted(st.trusted_recipients),
            "untrusted_recipients": sorted(st.untrusted_recipients),
            "untrusted_sources": st.untrusted_sources[-50:],
            "untrusted_spans": st.untrusted_spans[-50:],
            "events": st.events[-100:],
            "updated_at": st.updated_at,
        })
        self._conn.execute(
            """
            INSERT INTO taint_sessions (session_key, org_id, user_id, state_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(session_key) DO UPDATE SET
                state_json = excluded.state_json,
                updated_at = excluded.updated_at
            """,
            (st.session_key, st.org_id, st.user_id, payload, st.updated_at),
        )
        self._conn.commit()

    def reset_session(self, org_id: str, user_id: str, session_id: str | None = None) -> None:
        k = self._key(org_id, user_id, session_id)
        with self._lock:
            self._conn.execute("DELETE FROM taint_sessions WHERE session_key = ?", (k,))
            self._conn.commit()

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

    def record_user_intent(
        self, org_id: str, user_id: str, text: str, pii_detected: bool = False, session_id: str | None = None
    ) -> SessionTaintState:
        with self._lock:
            st = self._load_or_create(org_id, user_id, session_id)
            raw_recips = self.extract_recipients(text)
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
            self._save(st)
            return st

    def mark_untrusted_read(
        self, org_id: str, user_id: str, content: str, source: str = "rag_doc",
        is_sensitive: bool = False, session_id: str | None = None
    ) -> SessionTaintState:
        with self._lock:
            st = self._load_or_create(org_id, user_id, session_id)
            st.read_untrusted = True
            if is_sensitive:
                st.read_sensitive = True
            if source not in st.untrusted_sources:
                st.untrusted_sources.append(source)
            # Split into sentences/spans for Causal Firewall attribution
            spans = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", content or "") if s.strip()]
            st.untrusted_spans.extend(spans[:20])
            recips = self.extract_recipients(content)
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
            self._save(st)
            return st

    def mark_sensitive_access(
        self, org_id: str, user_id: str, resource: str = "customer_data", session_id: str | None = None
    ) -> SessionTaintState:
        with self._lock:
            st = self._load_or_create(org_id, user_id, session_id)
            st.read_sensitive = True
            st.updated_at = time.time()
            st.events.append({"kind": "sensitive_read", "resource": resource, "ts": st.updated_at})
            self._save(st)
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
            st = self._load_or_create(org_id, user_id, session_id)
            allowlist = self._allowlists.get(org_id, set())

            is_external_send = (tool_effect == "send_external") or bool(_EXTERNAL_SEND_PATTERNS.search(action_text or ""))
            mentioned = self.extract_recipients(action_text or "")
            if target_recipient:
                mentioned.add(target_recipient.lower().strip())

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
            st = self._load_or_create(org_id, user_id, session_id)
            return {
                "session_key": st.session_key,
                "read_untrusted": st.read_untrusted,
                "read_sensitive": st.read_sensitive,
                "trusted_recipients": sorted(st.trusted_recipients),
                "untrusted_recipients": sorted(st.untrusted_recipients),
                "untrusted_sources": list(st.untrusted_sources),
                "untrusted_spans": list(st.untrusted_spans),
                "lethal_trifecta_primed": st.read_untrusted and st.read_sensitive,
                "event_count": len(st.events),
            }
