"""Latency, token/audio usage, cost, and event counters for ShiftVoice."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.app.config import get_settings


@dataclass
class MetricsCollector:
    latencies_ms: list[float] = field(default_factory=list)
    noise_overheads_ms: list[float] = field(default_factory=list)
    interruptions: int = 0
    tool_calls: int = 0
    confirmations: int = 0
    rejections: int = 0
    not_found_refusals: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    audio_tokens_in: int = 0
    audio_tokens_out: int = 0

    def record_latency(self, latency_ms: float) -> None:
        self.latencies_ms.append(round(float(latency_ms), 2))

    def record_noise_latency(self, ms: float) -> None:
        self.noise_overheads_ms.append(round(float(ms), 3))

    def record_interruption(self) -> None:
        self.interruptions += 1

    def record_tool_call(self) -> None:
        self.tool_calls += 1

    def record_confirmation(self) -> None:
        self.confirmations += 1

    def record_rejection(self) -> None:
        self.rejections += 1

    def record_not_found(self) -> None:
        self.not_found_refusals += 1

    def record_usage(self, usage_metadata: Any) -> None:
        if usage_metadata is None:
            return
        self.tokens_in += int(getattr(usage_metadata, "prompt_token_count", 0) or 0)
        self.tokens_out += int(getattr(usage_metadata, "response_token_count", 0) or 0)

    def estimated_cost_usd(self) -> float:
        s = get_settings()
        cost = (
            (self.tokens_in / 1_000_000.0) * s.price_text_in_per_1m
            + (self.tokens_out / 1_000_000.0) * s.price_text_out_per_1m
            + (self.audio_tokens_in / 1_000_000.0) * s.price_audio_in_per_1m
            + (self.audio_tokens_out / 1_000_000.0) * s.price_audio_out_per_1m
        )
        return round(cost, 6)

    def snapshot(self) -> dict[str, Any]:
        p50 = round(float(np.percentile(self.latencies_ms, 50)), 1) if self.latencies_ms else None
        p95 = round(float(np.percentile(self.latencies_ms, 95)), 1) if self.latencies_ms else None
        last = self.latencies_ms[-1] if self.latencies_ms else None
        noise_avg = (
            round(float(np.mean(self.noise_overheads_ms)), 3) if self.noise_overheads_ms else 0.0
        )
        return {
            "turns": len(self.latencies_ms),
            "last_latency_ms": last,
            "p50_latency_ms": p50,
            "p95_latency_ms": p95,
            "noise_overhead_ms": noise_avg,
            "interruptions": self.interruptions,
            "tool_calls": self.tool_calls,
            "confirmations": self.confirmations,
            "rejections": self.rejections,
            "not_found_refusals": self.not_found_refusals,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "estimated_cost_usd": self.estimated_cost_usd(),
        }


_global_metrics = MetricsCollector()


def get_metrics() -> MetricsCollector:
    return _global_metrics
