"""M10 — Execution Engine: Calls LLMs via LiteLLM with resilient multi-provider fallback waterfall."""
from __future__ import annotations

import os
import time
import uuid
from typing import AsyncGenerator

# Suppress remote price map fetching and unnecessary debug network calls before litellm import
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
os.environ["LITELLM_TELEMETRY"] = "False"

import litellm
import structlog

from edith_x.core.config import Settings
from edith_x.core.interfaces import (
    Context, ExecutionResult, ModelSelection, ToolCall, ToolResult,
)
from edith_x.modules.gateway.circuit_breaker import CircuitBreaker
from edith_x.modules.execution.tool_registry import EnterpriseToolRegistry

log = structlog.get_logger(__name__)

litellm.drop_params = True
litellm.telemetry = False
litellm.suppress_debug_info = True


def _is_valid_key(key: str | None) -> bool:
    """Return True only if the key is real and not a template placeholder."""
    if not key:
        return False
    k = key.strip()
    if k in ("sk-...", "sk-ant-...", "gsk_...", "AIza...", "placeholder", "change-me", "") or k.endswith("..."):
        return False
    return True


class ExecutionService:
    @staticmethod
    def _usage_cost(response, provider: str) -> float:
        if provider in ("local_llm", "ollama", "vllm"):
            return 0.0
        try:
            return max(0.0, litellm.completion_cost(completion_response=response))
        except Exception:
            log.warning("provider_usage_pricing_unavailable", provider=provider)
            return 0.0

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._circuit_breakers: dict[str, CircuitBreaker] = {}
        self._tool_registry = EnterpriseToolRegistry()
        self._configure_litellm()

    @property
    def tool_registry(self) -> EnterpriseToolRegistry:
        return self._tool_registry

    def get_circuit_breaker(self, provider: str) -> CircuitBreaker:
        if provider not in self._circuit_breakers:
            self._circuit_breakers[provider] = CircuitBreaker(name=provider)
        return self._circuit_breakers[provider]

    def _configure_litellm(self) -> None:
        if _is_valid_key(self._settings.openai_api_key):
            litellm.openai_key = self._settings.openai_api_key
        if _is_valid_key(self._settings.anthropic_api_key):
            litellm.anthropic_key = self._settings.anthropic_api_key
        if _is_valid_key(self._settings.groq_api_key):
            import os
            os.environ["GROQ_API_KEY"] = self._settings.groq_api_key
        if _is_valid_key(self._settings.nvidia_api_key):
            import os
            os.environ["NVIDIA_API_KEY"] = self._settings.nvidia_api_key
            os.environ["NVIDIA_NIM_API_KEY"] = self._settings.nvidia_api_key

    def _build_messages(self, context: Context) -> list[dict]:
        messages = []
        caller_systems = [m.get("content", "") for m in context.history if m.get("role") == "system" and m.get("content")]
        base_system = (
            "You are EDITH-X, an enterprise AI runtime. "
            "Be precise, factual, and cite sources when available. "
            "If knowledge context is provided, use it to ground your response."
        )
        system_content = "\n\n".join(caller_systems + [base_system]) if caller_systems else base_system
        messages.append({"role": "system", "content": system_content})
        if context.chunks:
            context_text = "\n\n".join(
                f"[Source: {c.source}]\n{c.content}" for c in context.chunks
            )
            messages.append({
                "role": "user",
                "content": f"<knowledge_context>\n{context_text}\n</knowledge_context>",
            })
        for msg in [m for m in context.history if m.get("role") != "system"][-10:]:
            messages.append({"role": msg.get("role", "user"), "content": msg.get("content", "")})
        messages.append({"role": "user", "content": context.query})
        return messages

    def _resolve_model_kwargs(self, provider: str, model_name: str) -> dict:
        """Map provider and model name to LiteLLM arguments."""
        kwargs: dict = {
            "model": model_name,
            "max_tokens": 2048,
            "temperature": 0.3,
            "timeout": getattr(self._settings, "llm_request_timeout_seconds", 6.0),
        }

        if provider == "local_llm":
            clean_name = model_name.replace("openai/", "")
            kwargs["model"] = f"openai/{clean_name}"
            _base = (self._settings.local_llm_host or "http://127.0.0.1:1234/v1").rstrip("/")
            kwargs["api_base"] = _base if _base.endswith("/v1") else f"{_base}/v1"
            kwargs["api_key"] = "lm-studio"
        elif provider in ("nvidia", "nvidia_nim"):
            actual_model = model_name.removeprefix("nvidia_nim/")
            kwargs["model"] = f"openai/{actual_model}"
            kwargs["api_base"] = "https://integrate.api.nvidia.com/v1"
            if _is_valid_key(self._settings.nvidia_api_key):
                kwargs["api_key"] = self._settings.nvidia_api_key
        elif provider == "groq":
            clean_name = model_name.replace("groq/", "")
            kwargs["model"] = f"groq/{clean_name}"
            if _is_valid_key(self._settings.groq_api_key):
                kwargs["api_key"] = self._settings.groq_api_key
        elif provider == "google":
            clean_name = model_name.replace("gemini/", "")
            kwargs["model"] = f"gemini/{clean_name}"
            if _is_valid_key(self._settings.google_api_key):
                kwargs["api_key"] = self._settings.google_api_key
        elif provider == "openai":
            clean_name = model_name.replace("openai/", "")
            kwargs["model"] = f"openai/{clean_name}"
            if _is_valid_key(self._settings.openai_api_key):
                kwargs["api_key"] = self._settings.openai_api_key
        elif provider == "anthropic":
            clean_name = model_name.replace("anthropic/", "")
            kwargs["model"] = f"anthropic/{clean_name}"
            if _is_valid_key(self._settings.anthropic_api_key):
                kwargs["api_key"] = self._settings.anthropic_api_key

        return kwargs

    def _get_fallback_candidates(
        self,
        primary_provider: str,
        primary_model: str,
        data_residency: str | None = None,
    ) -> list[tuple[str, str]]:
        """Ordered list of fallback (provider, model) candidates respecting data sovereignty."""
        candidates = []
        is_sovereign_restricted = (data_residency or "").lower() in ("local", "eu", "in")

        # 1. Secondary Cloud Fallbacks (only if NOT restricted by sovereign data residency)
        if not is_sovereign_restricted:
            if _is_valid_key(self._settings.groq_api_key) and primary_provider != "groq":
                candidates.append(("groq", "llama-3.1-8b-instant"))
            if _is_valid_key(self._settings.openai_api_key) and primary_provider != "openai":
                candidates.append(("openai", "gpt-4o-mini"))
            if _is_valid_key(self._settings.anthropic_api_key) and primary_provider != "anthropic":
                candidates.append(("anthropic", "claude-3-haiku-20240307"))
            if _is_valid_key(self._settings.nvidia_api_key) and primary_provider not in ("nvidia", "nvidia_nim"):
                model = self._settings.nvidia_model or "meta/llama-3.1-70b-instruct"
                candidates.append(("nvidia_nim", model))

        # 2. Local Fallback (Ollama / LM Studio)
        if self._settings.local_model_list:
            for m in self._settings.local_model_list:
                candidates.append(("local_llm", m))

        return [c for c in candidates if not (c[0] == primary_provider and c[1] == primary_model)]

    async def execute(self, context: Context, selection: ModelSelection) -> ExecutionResult:
        run_id = str(uuid.uuid4())
        messages = self._build_messages(context)
        start = time.monotonic()
        err_msg = ""

        # 1. Primary Attempt
        primary_kwargs = self._resolve_model_kwargs(selection.provider, selection.model)
        primary_kwargs["messages"] = messages

        # Check if primary provider has a valid key if required
        has_key_for_primary = True
        if selection.provider in ("openai", "anthropic", "groq", "google"):
            key_attr = f"{selection.provider}_api_key"
            has_key_for_primary = _is_valid_key(getattr(self._settings, key_attr, None))
        elif selection.provider in ("nvidia", "nvidia_nim"):
            has_key_for_primary = _is_valid_key(self._settings.nvidia_api_key)

        primary_cb = self.get_circuit_breaker(selection.provider)
        if has_key_for_primary and primary_cb.can_execute():
            try:
                response = await litellm.acompletion(**primary_kwargs)
                primary_cb.record_success()
                elapsed_ms = int((time.monotonic() - start) * 1000)
                content = response.choices[0].message.content or ""
                usage = response.usage

                tokens_in = getattr(usage, "prompt_tokens", 0) if usage else 0
                tokens_out = getattr(usage, "completion_tokens", 0) if usage else 0

                log.info(
                    "execution_complete",
                    model=selection.model,
                    provider=selection.provider,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    latency_ms=elapsed_ms,
                )

                return ExecutionResult(
                    run_id=run_id,
                    response=content,
                    model_used=selection.model,
                    provider_used=selection.provider,
                    tokens_input=tokens_in,
                    tokens_output=tokens_out,
                    cost_usd=self._usage_cost(response, selection.provider),
                    latency_ms=elapsed_ms,
                    failover_active=False,
                )

            except Exception as e:
                primary_cb.record_failure(e)
                err_msg = str(e)
                log.warning(
                    "primary_execution_failed_initiating_waterfall",
                    provider=selection.provider,
                    model=selection.model,
                    error=err_msg,
                )
        elif not primary_cb.can_execute():
            err_msg = f"Circuit breaker OPEN for provider '{selection.provider}'"
            log.warning("primary_circuit_breaker_open_skipping", provider=selection.provider)
        else:
            err_msg = f"No active API key configured for provider '{selection.provider}'"
            log.info("primary_provider_skipped_unconfigured", provider=selection.provider)

        # 2. Resilient Fallback Waterfall
        data_res = getattr(context, "data_residency", None)
        fallbacks = self._get_fallback_candidates(selection.provider, selection.model, data_residency=data_res)
        for fb_provider, fb_model in fallbacks:
            fb_cb = self.get_circuit_breaker(fb_provider)
            if not fb_cb.can_execute():
                log.warning("fallback_circuit_breaker_open_skipping", provider=fb_provider)
                continue

            log.info("attempting_fallback_provider", provider=fb_provider, model=fb_model)
            fb_kwargs = self._resolve_model_kwargs(fb_provider, fb_model)
            fb_kwargs["messages"] = messages
            try:
                fb_response = await litellm.acompletion(**fb_kwargs)
                fb_cb.record_success()
                elapsed_ms = int((time.monotonic() - start) * 1000)
                fb_content = fb_response.choices[0].message.content or ""
                fb_usage = fb_response.usage

                fb_tokens_in = getattr(fb_usage, "prompt_tokens", 0) if fb_usage else 0
                fb_tokens_out = getattr(fb_usage, "completion_tokens", 0) if fb_usage else 0

                log.info(
                    "fallback_execution_succeeded",
                    fallback_provider=fb_provider,
                    fallback_model=fb_model,
                    latency_ms=elapsed_ms,
                )

                return ExecutionResult(
                    run_id=run_id,
                    response=fb_content,
                    model_used=fb_model,
                    provider_used=fb_provider,
                    tokens_input=fb_tokens_in,
                    tokens_output=fb_tokens_out,
                    cost_usd=self._usage_cost(fb_response, fb_provider),
                    latency_ms=elapsed_ms,
                    failover_active=True,
                    failover_reason=err_msg,
                )
            except Exception as fb_err:
                fb_cb.record_failure(fb_err)
                log.warning(
                    "fallback_attempt_failed",
                    fallback_provider=fb_provider,
                    fallback_model=fb_model,
                    error=str(fb_err),
                )
                continue

        # 3. Production Grounded Knowledge & Mesh Fallback
        elapsed_ms = int((time.monotonic() - start) * 1000)

        if context.chunks:
            # Ground directly on retrieved enterprise knowledge chunks
            top_content = context.chunks[0].content
            autonomous_response = (
                f"Based on the enterprise knowledge repository:\n\n{top_content}\n\n"
                f"Grounding Note: Retrieved via EDITH-X hybrid vector collection ({context.chunks[0].source})."
            )
        elif self._settings.edith_env == "development" and self._settings.demo_mode:
            # Offline demo mode fallback for zero-cloud testing
            autonomous_response = (
                f"[EDITH-X Demo Mode] Processed query: '{context.query[:80]}'. "
                f"Upstream providers offline; returned synthesized local demonstration response."
            )
        else:
            # Clean production failover response with diagnostic telemetry
            autonomous_response = "EDITH-X Gateway Notice: Model providers are currently unavailable."

        return ExecutionResult(
            run_id=run_id,
            response=autonomous_response,
            model_used="edith-x-mesh-local",
            provider_used="mesh",
            upstream_completed=False,
            cost_usd=0.0,
            latency_ms=elapsed_ms,
            failover_active=True,
            failover_reason=err_msg or "All upstream providers unconfigured or offline; served via local autonomous mesh.",
        )

    async def stream(
        self, context: Context, selection: ModelSelection
    ) -> AsyncGenerator[str, None]:
        messages = self._build_messages(context)
        kwargs = self._resolve_model_kwargs(selection.provider, selection.model)
        kwargs["messages"] = messages
        kwargs["stream"] = True

        try:
            response = await litellm.acompletion(**kwargs)
            async for chunk in response:
                delta = chunk.choices[0].delta.content or ""
                if delta:
                    yield delta
        except Exception:
            # Fallback stream
            res = await self.execute(context, selection)
            for word in res.response.split():
                yield word + " "

    async def call_tool(self, tool_call: ToolCall) -> ToolResult:
        return await self._tool_registry.execute_tool(tool_call)
