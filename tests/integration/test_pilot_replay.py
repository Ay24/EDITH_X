"""Replay a fixed workload through the gateway and count priced upstream calls."""

from unittest.mock import AsyncMock, patch

import litellm
import pytest
from fastapi.testclient import TestClient

from edith_x.core.config import Settings
from edith_x.interfaces.rest.app import app, container


def test_priced_replay_and_tenant_isolation():
    settings = Settings(
        _env_file=None,
        edith_env="production",
        allow_demo_key=True,
        edith_admin_api_key="pilot-admin-fixture",
        openai_api_key="pilot-provider-fixture",
        local_models="",
    )
    completion = litellm.ModelResponse(
        model="gpt-4o-mini",
        choices=[{"message": {"role": "assistant", "content": "The policy owner is the IT service desk."}}],
        usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
    )
    prompts = [f"Who owns the policy for service category {n}?" for n in range(5)]
    admin_headers = {"Authorization": "Bearer pilot-admin-fixture"}
    other_headers = {"Authorization": "Bearer pilot-other-tenant-fixture"}
    teammate_headers = {"Authorization": "Bearer pilot-teammate-fixture"}
    upstream = AsyncMock(return_value=completion)

    with container.config.override(settings), container.reset_singletons():
        container.identity().register_api_key("pilot-other-tenant-fixture", tenant_id="other-tenant")
        container.identity().register_api_key("pilot-teammate-fixture", tenant_id="other-tenant")
        with (
            TestClient(app) as client,
            patch.object(container.knowledge(), "retrieve", new=AsyncMock(return_value=[])),
            patch("litellm.acompletion", new=upstream),
        ):
            for fixture_key in ("demo-key", "edx_live_admin_org_01"):
                response = client.get("/edith/v1/metrics", headers={"Authorization": f"Bearer {fixture_key}"})
                assert response.status_code == 401

            def complete(prompt: str, headers: dict) -> dict:
                response = client.post(
                    "/v1/chat/completions",
                    headers=headers,
                    json={"messages": [{"role": "user", "content": prompt}]},
                )
                assert response.status_code == 200, response.text
                return response.json()

            results = [complete(prompt, admin_headers) for prompt in prompts * 4]
            assert upstream.await_count == 5
            assert sum(result["edith_metadata"]["cache_hit"] for result in results) == 15
            assert all(result["choices"][0]["message"]["content"] == completion.choices[0].message.content for result in results)
            total_tokens = sum(result["usage"]["total_tokens"] for result in results)
            spend = sum(result["edith_metadata"]["cost_usd"] for result in results)
            saved = sum(result["edith_metadata"]["cost_saved_usd"] for result in results)
            assert total_tokens == 750
            assert spend > 0
            assert saved == pytest.approx(spend * 3)
            print(f"EDITH-X fixture replay | calls 20 -> 5 | tokens 3000 -> {total_tokens} | "
                  f"modeled USD ${spend + saved:.6f} -> ${spend:.6f}")

            assert not complete(prompts[0], other_headers)["edith_metadata"]["cache_hit"]
            assert not complete(prompts[0].upper(), admin_headers)["edith_metadata"]["cache_hit"]
            metrics = client.get("/edith/v1/metrics", headers=other_headers).json()
            assert metrics["total_requests"] == 1
            assert metrics["cumulative_savings_usd"] == 0.0
            assert {event["org_id"] for event in metrics["recent_events"]} == {"other-tenant"}
            assert not complete(prompts[0], teammate_headers)["edith_metadata"]["cache_hit"]
