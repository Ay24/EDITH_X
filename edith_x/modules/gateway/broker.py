"""M26 — AES-256-GCM Authenticated Key Broker: Agents Never Possess Raw Secrets."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import os
import secrets
import threading
import time
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


_INSECURE_DEFAULTS = {
    "",
    "dev-secret-key-change-in-production",
    "change-me",
    "change-me-to-a-random-32-char-string",
}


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
    """Zero-exposure credential vault backed by PyCA AES-256-GCM with AAD tamper checks.

    Refuses to initialize with missing, short (<16 chars), or known default secrets.
    Agents only hold opaque `kb_ref_...` handles; real secrets are decrypted inside
    the enforcement/tool proxy layer right at authorized tool invocation time.
    """

    def __init__(self, master_secret: str) -> None:
        secret_clean = (master_secret or "").strip()
        if secret_clean in _INSECURE_DEFAULTS or len(secret_clean) < 16:
            raise RuntimeError(
                "KeyBroker refused to start: EDITH_SECRET_KEY must be set to a strong "
                "non-default secret (>= 16 characters)."
            )
        self._lock = threading.RLock()
        self._aes_key = hashlib.sha256(secret_clean.encode("utf-8")).digest()
        self._aesgcm = AESGCM(self._aes_key)
        self._secrets: dict[str, BrokeredSecret] = {}

    def _aad(self, org_id: str, handle: str, name: str) -> bytes:
        return f"{org_id}:{handle}:{name}".encode("utf-8")

    def store_secret(self, org_id: str, owner_user_id: str, name: str, raw_secret: str) -> dict[str, Any]:
        handle = f"kb_ref_{secrets.token_hex(8)}"
        nonce = os.urandom(12)
        aad = self._aad(org_id, handle, name)
        ct = self._aesgcm.encrypt(nonce, raw_secret.encode("utf-8"), aad)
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
            "cipher": "AES-256-GCM",
            "stored_encrypted": True,
        }

    def resolve_secret(self, org_id: str, handle: str, caller_role: str = "member") -> str | None:
        """Decrypt secret strictly for authorized tool-proxy injection; fails closed on tampering."""
        if caller_role not in ("admin", "member"):
            return None
        with self._lock:
            rec = self._secrets.get(handle)
            if not rec or rec.org_id != org_id or rec.revoked:
                return None
            ct = base64.b64decode(rec.ciphertext_b64.encode("ascii"))
            aad = self._aad(rec.org_id, rec.handle, rec.name)
            try:
                plaintext = self._aesgcm.decrypt(rec.nonce, ct, aad).decode("utf-8")
            except InvalidTag:
                return None
            rec.last_leased_at = time.time()
            rec.lease_count += 1
            return plaintext

    def inject_tool_args(self, org_id: str, args: dict[str, Any], caller_role: str = "member") -> tuple[dict[str, Any], int]:
        """Replace opaque kb_ref_* handles inside tool arguments only at the tool proxy boundary."""
        injected_count = 0
        resolved: dict[str, Any] = {}
        for k, v in (args or {}).items():
            if isinstance(v, str) and v.startswith("kb_ref_"):
                secret = self.resolve_secret(org_id, v, caller_role=caller_role)
                if secret is None:
                    raise PermissionError(f"KeyBroker denied or invalid secret handle '{v}'")
                resolved[k] = secret
                injected_count += 1
            else:
                resolved[k] = v
        return resolved, injected_count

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
