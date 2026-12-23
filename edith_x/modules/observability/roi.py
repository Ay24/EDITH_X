"""M14b — Startup Founder ROI & Honest TCO Workload Simulator."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from edith_x.core.interfaces import PipelineEvent


# Published Nov/Dec 2026 baseline rates (USD per 1M tokens)
_GPT4O_INPUT_PER_1M = 2.50
_GPT4O_OUTPUT_PER_1M = 10.00
_CLAUDE_SONNET_INPUT_PER_1M = 3.00
_CLAUDE_SONNET_OUTPUT_PER_1M = 15.00
_LOCAL_L1_GPU_AMORTIZED_PER_1M = 0.08  # Honest amortized local GPU/hosting estimate


class ROICalculator:
    """Computes live & simulated TCO vs direct cloud providers (including prompt caching)."""

    @staticmethod
    def compute_live_roi(events: list[PipelineEvent]) -> dict[str, Any]:
        total_req = len(events)
        if total_req == 0:
            return {
                "total_requests": 0,
                "edith_actual_spend_usd": 0.0,
                "gpt4o_direct_usd": 0.0,
                "gpt4o_with_prompt_cache_usd": 0.0,
                "claude_sonnet_direct_usd": 0.0,
                "net_savings_vs_gpt4o_usd": 0.0,
                "savings_pct_vs_gpt4o": 0.0,
                "cache_deflection_pct": 0.0,
                "local_offload_pct": 0.0,
                "projected_annual_savings_usd": None,
                "estimated_cache_savings_usd": 0.0,
                "reference_pricing_scope": "Recorded provider usage",
            }

        edith_spend = sum(e.cost_usd for e in events)
        gpt4o_direct = 0.0
        gpt4o_cached = 0.0
        claude_direct = 0.0

        cache_hits = 0
        local_hits = 0
        for e in events:
            in_tok = e.tokens_input
            out_tok = e.tokens_output
            req_gpt4o = (in_tok / 1_000_000) * _GPT4O_INPUT_PER_1M + (out_tok / 1_000_000) * _GPT4O_OUTPUT_PER_1M
            # Provider native prompt caching discounts repeated input prefix ~50%
            req_gpt4o_cached = (in_tok / 1_000_000) * (_GPT4O_INPUT_PER_1M * 0.5) + (out_tok / 1_000_000) * _GPT4O_OUTPUT_PER_1M
            req_claude = (in_tok / 1_000_000) * _CLAUDE_SONNET_INPUT_PER_1M + (out_tok / 1_000_000) * _CLAUDE_SONNET_OUTPUT_PER_1M

            gpt4o_direct += req_gpt4o
            gpt4o_cached += req_gpt4o_cached
            claude_direct += req_claude

            if e.cache_hit or e.layer == "L0_cache":
                cache_hits += 1
            elif e.layer == "L1_local":
                local_hits += 1

        saved_vs_gpt4o = gpt4o_direct - edith_spend
        savings_pct = (saved_vs_gpt4o / gpt4o_direct * 100.0) if gpt4o_direct > 0 else 0.0

        return {
            "total_requests": total_req,
            "edith_actual_spend_usd": round(edith_spend, 6),
            "gpt4o_direct_usd": round(gpt4o_direct, 6),
            "gpt4o_with_prompt_cache_usd": round(gpt4o_cached, 6),
            "claude_sonnet_direct_usd": round(claude_direct, 6),
            "net_savings_vs_gpt4o_usd": round(saved_vs_gpt4o, 6),
            "savings_pct_vs_gpt4o": round(savings_pct, 2),
            "cache_deflection_pct": round((cache_hits / total_req) * 100.0, 2),
            "local_offload_pct": round((local_hits / total_req) * 100.0, 2),
            "projected_annual_savings_usd": None,
            "estimated_cache_savings_usd": round(sum(e.cost_saved_usd for e in events), 6),
            "reference_pricing_scope": "Recorded provider usage",
        }

    @staticmethod
    def simulate_workload(
        monthly_requests: int = 1_000_000,
        avg_input_tokens: int = 800,
        avg_output_tokens: int = 300,
        cache_hit_pct: float = 28.0,
        local_offload_pct: float = 45.0,
        compressed_cloud_pct: float = 17.0,
        monthly_infra_hosting_usd: float = 180.0,
    ) -> dict[str, Any]:
        """Interactive Founder What-If TCO Calculator including realistic infra overhead."""
        reqs = max(1, int(monthly_requests))
        c_pct = min(max(cache_hit_pct / 100.0, 0.0), 0.90)
        l_pct = min(max(local_offload_pct / 100.0, 0.0), max(0.0, 1.0 - c_pct))
        l2_pct = min(max(compressed_cloud_pct / 100.0, 0.0), max(0.0, 1.0 - c_pct - l_pct))
        l3_pct = max(0.0, 1.0 - c_pct - l_pct - l2_pct)

        total_in_m = (reqs * avg_input_tokens) / 1_000_000
        total_out_m = (reqs * avg_output_tokens) / 1_000_000

        gpt4o_direct_monthly = total_in_m * _GPT4O_INPUT_PER_1M + total_out_m * _GPT4O_OUTPUT_PER_1M
        gpt4o_prompt_cached_monthly = total_in_m * (_GPT4O_INPUT_PER_1M * 0.50) + total_out_m * _GPT4O_OUTPUT_PER_1M
        claude_direct_monthly = total_in_m * _CLAUDE_SONNET_INPUT_PER_1M + total_out_m * _CLAUDE_SONNET_OUTPUT_PER_1M

        # L0 = $0 variable; L1 = amortized local compute; L2 = 45% compressed GPT-4o-mini/70B; L3 = GPT-4o
        l1_var = (total_in_m + total_out_m) * l_pct * _LOCAL_L1_GPU_AMORTIZED_PER_1M
        l2_var = ((total_in_m * 0.55) * 0.15 + total_out_m * 0.60) * l2_pct
        l3_var = gpt4o_direct_monthly * l3_pct

        edith_api_monthly = l1_var + l2_var + l3_var
        edith_total_tco_monthly = edith_api_monthly + max(0.0, monthly_infra_hosting_usd)

        net_savings_monthly = gpt4o_direct_monthly - edith_total_tco_monthly
        net_savings_pct = (net_savings_monthly / gpt4o_direct_monthly * 100.0) if gpt4o_direct_monthly > 0 else 0.0
        savings_vs_cached_pct = (
            (gpt4o_prompt_cached_monthly - edith_total_tco_monthly) / gpt4o_prompt_cached_monthly * 100.0
            if gpt4o_prompt_cached_monthly > 0 else 0.0
        )

        return {
            "assumptions": {
                "monthly_requests": reqs,
                "avg_input_tokens": avg_input_tokens,
                "avg_output_tokens": avg_output_tokens,
                "tier_split_pct": {
                    "L0_cache": round(c_pct * 100.0, 1),
                    "L1_local": round(l_pct * 100.0, 1),
                    "L2_compressed": round(l2_pct * 100.0, 1),
                    "L3_frontier_cloud": round(l3_pct * 100.0, 1),
                },
                "monthly_infra_hosting_usd": monthly_infra_hosting_usd,
            },
            "monthly_comparison_usd": {
                "gpt4o_direct": round(gpt4o_direct_monthly, 2),
                "gpt4o_with_provider_caching": round(gpt4o_prompt_cached_monthly, 2),
                "claude_sonnet_direct": round(claude_direct_monthly, 2),
                "edith_variable_inference": round(edith_api_monthly, 2),
                "edith_total_tco_with_infra": round(edith_total_tco_monthly, 2),
            },
            "net_monthly_savings_vs_gpt4o_usd": round(net_savings_monthly, 2),
            "net_annual_savings_vs_gpt4o_usd": round(net_savings_monthly * 12.0, 2),
            "net_savings_pct_vs_gpt4o": round(net_savings_pct, 2),
            "net_savings_pct_vs_provider_cached_gpt4o": round(savings_vs_cached_pct, 2),
        }
