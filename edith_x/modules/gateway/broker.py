"""M26 — Encrypted Credential Key Broker: Agents Never Possess Raw Secrets."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import secrets
import threading
import time
from typing import Any


@dataclass
class BrokeredSecret:
    handle: str
    org_id: str
    name: str
    owner_user_id: str
    ciphertext_b64: str
    nonce: bytes
    revoked: bool = False
    created_at: float = field(default_factory=time.time)
    last_leased_at: float | None = None
    lease_count: int = 0


class KeyBroker:
    """Zero-exposure credential vault using HMAC-SHA256 stream encryption (stdlib only).

    Agents only hold opaque `kb_ref_...` handles. Real API credentials are never
    exposed inside prompts or agent memory, and are only resolved server-side for
    authorized, non-revoked sessions.
    """

    def __init__(self, master_secret: str = "dev-secret-key-change-in-production") -> None:
        self._lock = threading.RLock()
        self._master_key = hashlib.sha256(master_secret.encode("utf-8")).digest()
        self._secrets: dict[str, BrokeredSecret] = {}

    def _xor_stream(self, data: bytes, nonce: bytes) -> bytes:
        keystream = bytearray()
        counter = 0
        while len(keystream) < len(data):
            block = hmac.new(
                self._master_key,
                nonce + counter.to_bytes(4, "big"),
                hashlib.sha256,
            ).digest()
            keystream.extend(block)
            counter += 1
        return bytes(b ^ k for b, k in zip(data, keystream[:len(data)]))

    def store_secret(self, org_id: str, owner_user_id: str, name: str, raw_secret: str) -> dict[str, Any]:
        handle = f"kb_ref_{secrets.token_hex(8)}"
        nonce = secrets.token_bytes(16)
        ct = self._xor_stream(raw_secret.encode("utf-8"), nonce)
        rec = BrokeredSecret(
            handle=handle,
            org_id=org_id,
            name=name,
            owner_user_id=owner_user_id,
            ciphertext_b64=base64.b64encode(ct).decode("ascii"),
            nonce=nonce,
        )
        with self._lock:
            self._secrets[handle] = rec
        return {
            "handle": handle,
            "name": name,
            "org_id": org_id,
            "owner_user_id": owner_user_id,
            "stored_encrypted": True,
        }

    def resolve_secret(self, org_id: str, handle: str, caller_role: str = "member") -> str | None:
        if caller_role not in ("admin", "member"):
            return None
        with self._lock:
            rec = self._secrets.get(handle)
            if not rec or rec.org_id != org_id or rec.revoked:
                return None
            rec.last_leased_at = time.time()
            rec.lease_count += 1
            ct = base64.b64decode(rec.ciphertext_b64.encode("ascii"))
            return self._xor_stream(ct, rec.nonce).decode("utf-8")

    def revoke_secret(self, org_id: str, handle: str) -> bool:
        with self._lock:
            rec = self._secrets.get(handle)
            if rec and rec.org_id == org_id:
                rec.revoked = True
                return True
            return False

    def list_handles(self, org_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "handle": r.handle,
                    "name": r.name,
                    "owner_user_id": r.owner_user_id,
                    "revoked": r.revoked,
                    "lease_count": r.lease_count,
                    "created_at": r.created_at,
                }
                for r in self._secrets.values()
                if r.org_id == org_id
            ]
