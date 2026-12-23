"""EDITH-X Enterprise Python SDK — Drop-in client for Gateway, FinOps, GitOps Prompts & Evals."""
from __future__ import annotations

from typing import Any
import httpx


class AsyncEdithClient:
    """Async client for EDITH-X Enterprise AI Runtime."""

    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        api_key: str = "demo-key",
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.timeout = timeout

    async def chat(
        self,
        messages: list[dict[str, str]],
        model: str = "edith-x-auto",
        prompt_slug: str | None = None,
        stream: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": stream}
        if prompt_slug:
            payload["edith_options"] = {"prompt_slug": prompt_slug}
        async with httpx.AsyncClient(base_url=self.base_url, headers=self.headers, timeout=self.timeout) as client:
            resp = await client.post("/v1/chat/completions", json=payload)
            resp.raise_for_status()
            return resp.json()

    async def run(self, goal: str, prompt_slug: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"goal": goal}
        if prompt_slug:
            payload["prompt_slug"] = prompt_slug
        async with httpx.AsyncClient(base_url=self.base_url, headers=self.headers, timeout=self.timeout) as client:
            resp = await client.post("/edith/v1/run", json=payload)
            resp.raise_for_status()
            return resp.json()

    async def set_budget(
        self,
        daily_limit_usd: float = 50.0,
        monthly_limit_usd: float = 1000.0,
        soft_warning_pct: float = 0.80,
        action_on_limit: str = "downshift",
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=self.base_url, headers=self.headers, timeout=self.timeout) as client:
            resp = await client.post(
                "/edith/v1/budgets",
                json={
                    "daily_limit_usd": daily_limit_usd,
                    "monthly_limit_usd": monthly_limit_usd,
                    "soft_warning_pct": soft_warning_pct,
                    "action_on_limit": action_on_limit,
                },
            )
            resp.raise_for_status()
            return resp.json()

    async def simulate_roi(self, monthly_requests: int = 1_000_000, **kwargs: Any) -> dict[str, Any]:
        payload = {"monthly_requests": monthly_requests, **kwargs}
        async with httpx.AsyncClient(base_url=self.base_url, headers=self.headers, timeout=self.timeout) as client:
            resp = await client.post("/edith/v1/analytics/simulate", json=payload)
            resp.raise_for_status()
            return resp.json()

    async def get_evals(self) -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=self.base_url, headers=self.headers, timeout=self.timeout) as client:
            resp = await client.get("/edith/v1/evals")
            resp.raise_for_status()
            return resp.json()

    async def erase_user(self, user_id: str, reason: str = "GDPR Art. 17") -> dict[str, Any]:
        async with httpx.AsyncClient(base_url=self.base_url, headers=self.headers, timeout=self.timeout) as client:
            resp = await client.post("/edith/v1/privacy/erasure", json={"user_id": user_id, "reason": reason})
            resp.raise_for_status()
            return resp.json()


class EdithClient:
    """Synchronous convenience wrapper around EDITH-X Enterprise REST API."""

    def __init__(self, base_url: str = "http://localhost:8000", api_key: str = "demo-key", timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.timeout = timeout

    def run(self, goal: str, prompt_slug: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"goal": goal}
        if prompt_slug:
            payload["prompt_slug"] = prompt_slug
        with httpx.Client(base_url=self.base_url, headers=self.headers, timeout=self.timeout) as client:
            resp = client.post("/edith/v1/run", json=payload)
            resp.raise_for_status()
            return resp.json()

    def simulate_roi(self, monthly_requests: int = 1_000_000, **kwargs: Any) -> dict[str, Any]:
        payload = {"monthly_requests": monthly_requests, **kwargs}
        with httpx.Client(base_url=self.base_url, headers=self.headers, timeout=self.timeout) as client:
            resp = client.post("/edith/v1/analytics/simulate", json=payload)
            resp.raise_for_status()
            return resp.json()


__all__ = ["AsyncEdithClient", "EdithClient"]
