# EDITH-X enterprise pilot

The first buyer is an AI platform team with recurring internal IT questions and a mandate to control model access and spend. The first integration is a helpdesk assistant's repeatable, single-turn requests to `/v1/chat/completions`. Ticket-specific requests and conversations need their own quality checks before rollout.

## Market position

LiteLLM offers virtual keys, budgets, routing, and caching. Portkey offers provider controls, budgets, audit logs, and sensitive-data filtering. Cloudflare offers caching and request and response DLP. These features establish the buying category. They also set a baseline for any gateway evaluation. [LiteLLM](https://www.litellm.ai/), [Portkey](https://portkey.ai/), [Cloudflare DLP](https://developers.cloudflare.com/ai-gateway/features/dlp/).

EDITH-X's product hypothesis is that a team will adopt a gateway faster when it can replay one workload and verify answer parity, tenant isolation, and avoided provider usage before moving traffic. The buyer's decision should turn on a side-by-side pilot with their existing gateway or direct model integration.

## Stack and request path

FastAPI exposes the OpenAI-compatible and native routes. Gateway identity, rate limits, policy, and budget checks run before planning. LangGraph coordinates retrieval, context preparation, cache lookup, selection, LiteLLM execution, and evaluation. Qdrant holds knowledge when configured. The built-in dashboard reads recent application telemetry, while SQLite is used by selected policy state. Several services still use process memory, including the key registry, cache, budgets, and telemetry.

Staging and production scope exact replay by tenant, user, role, and policy. Requests with history, retrieved context, or detected PII skip the production response cache. Those environments disable implicit conversational memory and development credentials. Outage responses stay out of the cache and unsubstituted provider outages return HTTP 503. SSE delivers the completed, redacted response after processing.

## Evidence

Run from `edith-x` using the project Python environment.

```powershell
python -m pytest -q -s tests/integration/test_pilot_replay.py
```

The fixture supplies five distinct prompts, four repetitions each, and 150 usage tokens per uncached completion. EDITH-X made five upstream calls for 20 successful responses. Provider tokens fell from 3,000 modeled uncached tokens to 750, and estimated model API cost fell from $0.000900 to $0.000225. The test also verifies that a different tenant and a case-changed prompt miss the cache. The 75% reduction follows from this workload's repetition rate.

In a live NVIDIA smoke test, EDITH-X sent one provider request for four identical IT runbook questions. The provider reported 491 tokens on the first response and the next three requests used the cache with identical answers. Provider billing was unavailable, so this measured call and token avoidance.

The dashboard estimates the dollar value of hits from the stored original completion's priced usage. Unpriced calls currently contribute zero to dollar totals. The estimate excludes local hardware, storage and gateway costs, and provider contract discounts.

## Deployment path

1. Run a single-worker deployment on loopback or a restricted pilot network. Use `EDITH_ENV=production`, disable demo flags, and inject a long random `EDITH_ADMIN_API_KEY` and independent `EDITH_SECRET_KEY` from a secret manager. Configure a provider with a model you can complete against. `NVIDIA_MODEL` selects the current NVIDIA deployment when using that provider.
2. Replay a time-ordered sample through the uncached and gateway paths. Compare provider calls, prompt and output tokens, modeled and invoiced cost, p95 latency, and a blind answer-quality review. Check tenant and role boundaries and provider-outage behavior before enabling live traffic.
3. Before a broader rollout, replace process-local identity, rate limits, budget and telemetry state with durable shared state. Add key rotation, SSO or service identity, concurrent budget reservation, provider-specific billing reconciliation, retention controls, dependency locking, and load and recovery tests. Put TLS and network access controls in front of the gateway.
