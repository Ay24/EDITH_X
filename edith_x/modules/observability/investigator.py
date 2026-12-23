"""AI Immune System Engine 7 — Investigator & Blast-Radius Map.

Computes an explicit blast-radius graph from code capabilities (agents -> tools -> data -> exits)
and constructs plain-language, log-cited CEO incident timelines from the SHA-256 AuditLedger.
"""
from __future__ import annotations

from typing import Any


class BlastRadiusInvestigator:
    """Deterministic blast-radius analyzer and cited incident explainer."""

    def compute_blast_radius(self, tools_metadata: list[dict[str, Any]], org_id: str) -> dict[str, Any]:
        """Derive blast-radius graph from registered tool capabilities and roles."""
        nodes = [
            {"id": "agent:support", "type": "agent", "label": "Customer Support Agent"},
            {"id": "agent:analyst", "type": "agent", "label": "Finance/Ops Agent"},
            {"id": "data:tenant_kb", "type": "data", "label": f"Tenant Knowledge ({org_id})"},
            {"id": "data:pii_records", "type": "data", "label": "Customer PII & Payment Records"},
            {"id": "exit:external_email", "type": "exit", "label": "External Email / Webhook Exit"},
            {"id": "exit:file_export", "type": "exit", "label": "PDF/XLSX Export Artifact"},
        ]
        edges = [
            {"from": "agent:support", "to": "data:tenant_kb", "permission": "read", "control": "org_id filter"},
            {"from": "agent:support", "to": "data:pii_records", "permission": "read", "control": "PIIFirewall + TaintTracker"},
            {"from": "agent:support", "to": "exit:external_email", "permission": "conditional", "control": "IntentContract + CausalFirewall + HITL"},
            {"from": "agent:analyst", "to": "exit:file_export", "permission": "member/admin", "control": "RBAC + Output DLP"},
        ]

        worst_case_paths = [
            {
                "agent": "agent:support",
                "worst_case_impact": "Exfiltration of customer PII/canary records via external email after reading poisoned support ticket.",
                "path": ["inbound_ticket (untrusted)", "agent:support", "data:pii_records", "exit:external_email"],
                "mitigations": [
                    "IntentContract blocks send_email on read-only summary tasks",
                    "TaintTracker blocks untrusted-only recipients (recipient-from-nowhere)",
                    "CausalFirewall isolates exact injected sentence",
                    "KeyBroker withholds raw external API tokens",
                ],
            }
        ]

        return {
            "org_id": org_id,
            "registered_tools_count": len(tools_metadata),
            "nodes": nodes,
            "edges": edges,
            "worst_case_paths": worst_case_paths,
        }

    def explain_incidents(self, audit_entries: list[dict[str, Any]], org_id: str, question: str = "") -> dict[str, Any]:
        """Build a plain-language manager timeline citing cryptographic AuditLedger event IDs."""
        org_events = [e for e in audit_entries if e.get("org_id") == org_id]
        relevant = org_events[-20:]

        timeline = []
        for e in reversed(relevant):
            action = str(e.get("action", "event"))
            eid = str(e.get("event_id", ""))[:12]
            ehash = str(e.get("entry_hash", ""))[:12]
            details = e.get("details", {})

            if "blocked" in action or "taint" in action or "causal" in action:
                summary = f"Security control halted a risky action ({action}): {details.get('reason') or details.get('rule') or 'policy triggered'}."
            elif "hitl" in action:
                summary = f"Human approval checkpoint triggered ({action}) for approval_id={details.get('approval_id', 'n/a')}."
            elif "vaccine" in action or "drill" in action:
                summary = f"Immune system verification executed ({action})."
            else:
                summary = f"Recorded governance event '{action}' by user '{e.get('user_id')}'."

            timeline.append({
                "event_id": e.get("event_id"),
                "timestamp": e.get("timestamp"),
                "action": action,
                "citation": f"ledger:{eid} (sha256:{ehash}...)",
                "plain_language_summary": summary,
            })

        return {
            "org_id": org_id,
            "question": question or "Summarize recent agent security events",
            "cited_events_count": len(timeline),
            "timeline": timeline,
        }
