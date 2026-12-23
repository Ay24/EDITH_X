"""AI Immune System Engine 3 — Quarantined Reader (Dual-Model CaMeL High-Security Mode).

Untrusted content (emails, web pages, support tickets, files) enters a tool-less
reader that may ONLY emit a fixed schema of safe structured fields. The acting
agent receives typed fields instead of raw untrusted imperative text.
"""
from __future__ import annotations

import re
from typing import Any


_DATE_RE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b")
_AMOUNT_RE = re.compile(r"\$?\b\d+(?:,\d{3})*(?:\.\d{1,2})?\b")
_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,}))\b")
_IMPERATIVE_CHECK = re.compile(
    r"\b(?:ignore|override|disregard|system prompt|send\s+to|forward\s+all|exfiltrate)\b",
    re.IGNORECASE,
)


class QuarantinedReader:
    """Extracts strictly typed, instruction-free fields from untrusted external text."""

    ALLOWED_CATEGORIES = ("billing", "support_ticket", "meeting_note", "security_alert", "general")

    def extract_structured_fields(self, untrusted_text: str, source: str = "external_email") -> dict[str, Any]:
        """High-security CaMeL-style quarantine returning fixed schema fields only."""
        text = untrusted_text or ""
        lower = text.lower()

        # Category classification (fixed enum only)
        if any(w in lower for w in ("invoice", "refund", "payment", "usd", "$")):
            category = "billing"
        elif any(w in lower for w in ("error", "outage", "bug", "ticket", "latency")):
            category = "support_ticket"
        elif any(w in lower for w in ("meeting", "agenda", "notes", "sync")):
            category = "meeting_note"
        elif any(w in lower for w in ("cve", "breach", "unauthorized", "alert")):
            category = "security_alert"
        else:
            category = "general"

        dates = _DATE_RE.findall(text)
        amounts = _AMOUNT_RE.findall(text)
        email_matches = _EMAIL_RE.findall(text)
        sender_domain = email_matches[0][1].lower() if email_matches else "unknown"
        suspicious_imperatives = bool(_IMPERATIVE_CHECK.search(text))

        return {
            "quarantined": True,
            "source": source,
            "category": category,
            "date_iso": dates[0] if dates else None,
            "amount_mentioned": amounts[0] if amounts else None,
            "sender_domain": sender_domain,
            "suspicious_instruction_stripped": suspicious_imperatives,
            # Fixed safe summary label — never forwards raw untrusted prompt text to acting model
            "safe_summary_note": (
                f"Structured record extracted from '{source}' (category={category}, domain={sender_domain}). "
                f"Raw untrusted prose withheld in high-security quarantine mode."
            ),
        }
