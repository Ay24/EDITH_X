# EDITH-X — Governed AI Gateway

> **Enterprise Distributed Intelligence Token Handler — eXtended**
> 
> The AI operating layer between enterprise applications and AI models.

[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-green.svg)](https://fastapi.tiangolo.com)
[![LangGraph](https://img.shields.io/badge/LangGraph-0.2+-purple.svg)](https://langchain-ai.github.io/langgraph/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## What is EDITH-X?

EDITH-X gives AI platform teams an OpenAI-compatible gateway for internal applications. It applies policy before inference and shows which requests reached a model, which were served from cache, and how much model API cost the cache avoided.

```
Your App → EDITH-X → [L0 Cache | L1 Local | L2 Compressed | L3 Cloud] → Response
```

Start with repeatable, single-turn internal IT requests that carry no ticket or employee context. In the controlled replay, 15 of 20 requests reused a response and avoided another provider call. See the [enterprise pilot brief](docs/enterprise-pilot.md) for test conditions and rollout criteria.

---

## Architecture

```
Request → Gateway → Identity → Intent → Policy → Planner
                                                    ↓
                              Knowledge ← Context ← ─┤
                                                    ↓
                              Optimization (Cache Check)
                                                    ↓
                              Model Router (4-Layer Cost Firewall)
                                                    ↓
                              Execution (LiteLLM → Any Provider)
                                                    ↓
                              Verification → Reflection → Memory
                                                    ↓
                              Observability → Response
```

### 4-Layer Cost Firewall

| Layer | Provider | Cost | When |
|---|---|---|---|
| L0 | Scoped response cache | No model API call | Exact replay in staging and production |
| L1 | OpenAI-compatible local model | Local infrastructure cost | Local routing and residency policy |
| L2 | Mid-tier provider and context compression | Provider usage | Eligible requests with configurable routing |
| L3 | Frontier provider | Provider usage | Higher-complexity requests |

### Technology Stack

| Component | Technology |
|---|---|
| Agent Orchestration | LangGraph |
| Model Abstraction | LiteLLM |
| Vector DB | Qdrant |
| Memory | Optional Mem0 integration in development |
| Retrieval | Qdrant-backed knowledge service |
| Prompt Optimization | In-repo information-density compressor |
| Local Inference | OpenAI-compatible endpoint, including Ollama, LM Studio, or vLLM |
| REST API | FastAPI |
| CLI | Typer |

---

## Quick Start

### Daily Codex work

EDITH Context is a local, read-only MCP tool for finding code, notes, and log excerpts. It searches an approved workspace with ripgrep and returns the highest-ranked excerpts with file paths and line numbers. It does not call a model. Use it for questions such as locating a budget rule, tracing a failure across modules, or finding the decision recorded in a folder of Markdown notes.

Install with `uv pip install -e ".[daily]"` in an active Python environment with ripgrep on PATH. Register the tool in Codex with your preferred workspace boundary.

```powershell
codex mcp add edith_context -- edith-context --root "C:\path\to\workspace" serve
```

Open a new Codex session after registration. Try **“Use EDITH Context to find where the budget governor downshifts requests, then inspect the cited lines.”** Use an absolute executable path in the registration if Codex launches outside your Python environment. The optional [EDITH Context skill](.agents/skills/edith-context/SKILL.md) teaches Codex when a bounded search is worthwhile.

From a terminal, use `edith-context --root . find "refund escalation" --scope apprentice --max-chars 2800`. The response reports excerpt size and the full size of the selected files. Measuring those two payloads isolates context reduction. Total session tokens also depend on tool overhead, follow-up reads, and model output. Files and paths that look like credential storage are skipped, with additional filtering for likely secret assignments in excerpts. Treat any returned text as ordinary workspace data.

For a repeatable measurement, install `tiktoken` in the same environment and run `python scripts/benchmark_daily_context.py` from this checkout. The benchmark calls MCP over stdio and checks that each excerpt contains the requested definition before counting tokens against full reads of the selected files.

The [daily Codex comparison](docs/daily-codex-comparison.md) measures whole sessions, including follow-up reads, and describes when to invoke the tool automatically.

### Combined gateway and Apprentice

The combined wheel contains both apps. In a development environment, set `APPRENTICE_ALLOW_DEMO=true` explicitly to enable the Apprentice demo without a key. For a restricted deployment, set `EDITH_ENV=production`, configure separate `EDITH_ADMIN_API_KEY` and `APPRENTICE_API_KEY` secrets, and keep demo mode disabled.

```powershell
uv pip install -e ".[dev]"
python -m uvicorn edith_x.interfaces.rest.combined:app --env-file .env --host 127.0.0.1 --port 8000 --workers 1
```

Open the [gateway dashboard](http://127.0.0.1:8000/dashboard) or [Apprentice](http://127.0.0.1:8000/apprentice/). The Apprentice dashboard accepts the operator key and holds it in memory for the current page. The same two routes are available through the combined Docker image.

`APPRENTICE_STATE_DIR` defaults to `storage/apprentice`. Mount it on persistent storage, grant access only to the service account, and back it up. One process owns the directory. Apprentice restores its job map, published skills, pending questions, scores, and autonomy state after restart. The demo reset starts a new session while preserving previous session files.

The built-in helpdesk dataset is a synthetic fixture, and the included grader is an in-process evaluation boundary. For customer data or independent certification, deploy authenticated single-organization instances with TLS, a managed operator identity, a private evaluation corpus and grader, and an agreed backup and recovery procedure. The gateway's multi-replica limits are documented in the [enterprise pilot brief](docs/enterprise-pilot.md).

Run the combined automated tests with `python -m pytest -q`. To run the optional live baseline test, point `APPRENTICE_LLM_BASE_URL` at a running OpenAI-compatible local model and set `APPRENTICE_BASELINE_MODEL` to its model ID.

### Option 1: Docker (Recommended)

```bash
# Clone the repo
git clone <your-repo>
cd edith-x

# Copy and configure environment
cp .env.example .env
# For a loopback demo, set ALLOW_DEMO_KEY=true.
# For local inference, set LOCAL_MODELS=llama3.2:3b and LOCAL_DEFAULT_MODEL=llama3.2:3b.
# For cloud inference, configure a supported provider and model.

# Start everything
docker compose up -d
# For local inference, download the model into the Ollama service.
docker compose exec ollama ollama pull llama3.2:3b

# API: http://localhost:8000
# Dashboard: http://localhost:8000/dashboard
# Docs: http://localhost:8000/docs
```

### Option 2: Local Development

```bash
pip install uv
uv pip install -e ".[dev]"

# Copy env
cp .env.example .env

# Start services (Qdrant, Redis)
docker compose up qdrant redis -d

# Start API server
edith serve

# Open http://localhost:8000/dashboard
```

---

## Usage

### Python SDK

```python
import asyncio
import httpx

async def main():
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            "http://localhost:8000/edith/v1/run",
            json={"goal": "Analyze the top 3 risks in enterprise AI deployment"},
            headers={"Authorization": "Bearer demo-key"},
        )
        result = resp.json()
        print(result["response"])
        print(f"Cost: ${result['cost_usd']:.5f} | Saved: ${result['cost_saved_usd']:.5f}")
        print(f"Layer: {result['layer']} | Model: {result['model']}")

asyncio.run(main())
```

### OpenAI Drop-in Replacement

```python
from openai import OpenAI

client = OpenAI(
    api_key="demo-key",
    base_url="http://localhost:8000/v1",
)

response = client.chat.completions.create(
    model="edith-x-auto",
    messages=[{"role": "user", "content": "What is quantum computing?"}],
)
print(response.choices[0].message.content)
```

### CLI

```bash
# Run a goal
edith run "Summarize key risks in deploying AI in healthcare"

# View metrics
edith metrics --window 24h

# Health check
edith health

# Start demo dashboard
edith demo
```

---

## API Reference

### POST `/edith/v1/run`
Run a goal through the autonomous agent.

```json
{
  "goal": "Your goal or question",
  "autonomy": "autonomous",
  "memory": true
}
```

Response includes `cost_usd`, `cost_saved_usd`, `layer`, `model`, `cache_hit`, `tokens_input/output`.

### POST `/v1/chat/completions`
OpenAI-compatible endpoint. Drop-in replacement.

### GET `/edith/v1/metrics`
Cost, cache hit rate, latency, and model distribution metrics.

### POST `/edith/v1/documents`
Index enterprise documents for knowledge retrieval.

### GET `/edith/v1/health`
Runtime health and provider status.

---

## Module Architecture (14 Modules)

| # | Module | Responsibility |
|---|---|---|
| M1 | Gateway | Auth, rate limiting, streaming |
| M2 | Identity | RBAC, tenant isolation |
| M3 | Intent Engine | Query classification, cost estimation |
| M4 | Policy Engine | Compliance, PII, allowed models |
| M5 | Planner | LangGraph autonomous execution graph |
| M6 | Knowledge | Hybrid retrieval (vector + keyword) |
| M7 | Context Builder | Merge, deduplicate, token budget |
| M8 | Optimization | Semantic cache, prompt compression |
| M9 | Model Router | 4-layer cost-aware routing |
| M10 | Execution | LiteLLM + tool calling |
| M11 | Verification | Confidence scoring, grounding |
| M12 | Reflection | Iterative quality improvement |
| M13 | Memory | Per-user/team/org persistent memory |
| M14 | Observability | Cost, latency, ROI simulator, Prometheus metrics |
| M15 | Document Pipeline | Multi-format upload, chunked PII masking, $0 hash cache |
| M16 | Output Services | DLP-audited PDF, PPTX, XLSX report generation |
| M17 | Streaming & GDPR | SSE live redaction, OpenAI tools, Art. 17 erasure |
| M18 | Budget Governor | Multi-tenant USD caps with graceful L3→L1 downshift |
| M19 | Prompt Registry | GitOps versioning, canary A/B splits, 1-click rollback |
| M20 | Live Eval Engine | Continuous quality scoring & golden dataset harvesting |
| M21 | Shadow Engine | Zero-risk async A/B traffic mirroring & migration readiness |
| M22 | Policy-as-Code | Hot-reloadable declarative governance rules |
| M23 | HITL Approvals | Human sign-off queue (HTTP 202) for high-risk agent actions |
| M24 | Trace Time-Machine | Counterfactual trace replay & PDF compliance certificates |
| M25 | Taint Tracker | Lethal Trifecta session tracking & recipient-from-nowhere guard |
| M26 | Key Broker | Encrypted at-rest secrets with opaque `kb_ref_*` agent handles |
| M27 | Attack Drill | 1-Click sandbox security drill with 4-metric CEO scorecard |

---

## Implementation Roadmap

- ✅ **Phase 0** — Demoable prototype (current)
- 🔲 **Phase 1** — Full optimization engine + DSPy compression
- 🔲 **Phase 2** — LlamaIndex/Haystack retrieval + Qdrant hybrid search
- 🔲 **Phase 3** — JWT auth, RBAC, policy engine, verification loop
- 🔲 **Phase 4** — Plugin system (GitHub, Slack, Notion, Jira) + MCP server
- 🔲 **Phase 5** — Prometheus/Grafana, Kubernetes, Cloud Run, CI/CD

---

## Configuration

See `.env.example` for all configuration options. Key settings:

```env
# Works with zero API keys (local Ollama only)
OLLAMA_DEFAULT_MODEL=llama3.2:3b

# Add cloud keys for cloud routing
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...

# Cost thresholds
MAX_COST_PER_REQUEST_USD=0.10
CACHE_SIMILARITY_THRESHOLD=0.92
```

---

## License

MIT — Built for enterprise, open for all.
