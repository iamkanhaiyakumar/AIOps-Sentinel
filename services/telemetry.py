import os
from pathlib import Path

from fastapi import FastAPI
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)


def provider_from_env(service: str) -> TracerProvider | None:
    """Build tracing for one process, or return None when no destination is configured."""
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    directory = os.getenv("SENTINEL_TRACE_DIR")
    if not endpoint and not directory:
        return None
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    if endpoint:
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    if directory:
        folder = Path(directory)
        folder.mkdir(parents=True, exist_ok=True)
        # Truncated on start, so local files cover the current run only.
        out = (folder / f"{service}.jsonl").open("w", encoding="utf-8")
        provider.add_span_processor(
            SimpleSpanProcessor(
                ConsoleSpanExporter(
                    out=out, formatter=lambda span: span.to_json(indent=None) + "\n"
                )
            )
        )
    return provider


def trace_app(app: FastAPI, provider: TracerProvider | None) -> None:
    """Trace incoming requests except health checks and log delivery."""
    if provider:
        FastAPIInstrumentor.instrument_app(
            app, tracer_provider=provider, excluded_urls="/health/,/ingest/"
        )
