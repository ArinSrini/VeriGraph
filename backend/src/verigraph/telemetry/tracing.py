"""OpenTelemetry tracing + Prometheus metrics.

Spans are emitted for every pipeline stage and LLM call. With ``VG_OTEL_EXPORTER=otlp`` they go
to any OTLP collector (Arize Phoenix, Jaeger, Grafana Tempo); with ``console`` they print; with
``none`` the API is a no-op. Independently of OTel, every run streams its own timings to the UI
over SSE, so the glass-box trace needs no SaaS at all.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from prometheus_client import Counter, Histogram

from verigraph.config import Settings

_tracer = trace.get_tracer("verigraph")

QUERIES = Counter("verigraph_queries_total", "Queries served", ["mode", "status", "cached"])
CLAIMS = Counter("verigraph_claims_total", "Claims verified", ["verdict"])
HEALS = Counter("verigraph_heals_total", "Self-healing retries")
FALLBACKS = Counter("verigraph_llm_fallbacks_total", "LLM provider failovers", ["from_provider"])
LATENCY = Histogram(
    "verigraph_query_latency_seconds",
    "End-to-end query latency",
    ["mode"],
    buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 16, 32),
)
STAGE = Histogram(
    "verigraph_stage_latency_seconds",
    "Per-stage latency",
    ["stage"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8),
)
TOKENS = Counter("verigraph_llm_tokens_total", "LLM tokens", ["provider", "kind"])


def configure_tracing(settings: Settings) -> None:
    if settings.otel_exporter == "none":
        return
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

    provider = TracerProvider(resource=Resource.create({"service.name": settings.service_name}))
    if settings.otel_exporter == "console":
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    else:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_endpoint))
        )
    trace.set_tracer_provider(provider)


@contextmanager
def span(name: str, **attrs: Any) -> Iterator[trace.Span]:
    with _tracer.start_as_current_span(name) as s:
        for k, v in attrs.items():
            if v is not None:
                s.set_attribute(
                    f"verigraph.{k}", v if isinstance(v, (str, int, float, bool)) else str(v)
                )
        yield s
