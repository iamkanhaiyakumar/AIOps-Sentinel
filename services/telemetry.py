import json
import logging
import os
import time
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
from opentelemetry._logs import LogRecord, SeverityNumber
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.metrics.view import View
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.trace import NoOpTracerProvider

from services.logs import JsonFormatter

# Keeps processes of the same service apart. Without it their metrics overwrite each other.
INSTANCE = uuid4().hex
# The default attributes include the Host header, which callers can fill with anything.
HTTP_ATTRIBUTES = {"http.method", "http.status_code", "http.target"}
SEVERITY = {
    "debug": SeverityNumber.DEBUG,
    "info": SeverityNumber.INFO,
    "warning": SeverityNumber.WARN,
    "error": SeverityNumber.ERROR,
    "critical": SeverityNumber.FATAL,
}


def describe(service: str) -> Resource:
    return Resource.create({"service.name": service, "service.instance.id": INSTANCE})


def meter_provider(service: str, reader: MetricReader) -> MeterProvider:
    return MeterProvider(
        [reader],
        resource=describe(service),
        views=[View(instrument_name="http.server.*", attribute_keys=HTTP_ATTRIBUTES)],
    )


def metrics_from_env(service: str) -> MeterProvider | None:
    """Send request metrics to the Collector every 10 seconds, or do nothing without one."""
    if not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return None
    return meter_provider(
        service, PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=10_000)
    )


class OtlpLogHandler(logging.Handler):
    """Send the same fields that go to stderr, so nothing private is added on the way."""

    def __init__(self, provider: LoggerProvider, service: str):
        super().__init__()
        self.otlp = provider.get_logger("sentinel")
        self.setFormatter(JsonFormatter(service))
        # The exporter logs its own failures. Exporting those would feed back into itself.
        self.addFilter(lambda record: not record.name.startswith(("opentelemetry", "urllib3")))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = json.loads(self.format(record))
            trace_id, span_id = entry.pop("trace_id", None), entry.pop("span_id", None)
            for known in ("time", "service"):
                entry.pop(known)
            level = entry.pop("level")
            self.otlp.emit(
                LogRecord(
                    timestamp=int(record.created * 1e9),
                    observed_timestamp=time.time_ns(),
                    trace_id=int(trace_id, 16) if trace_id else None,
                    span_id=int(span_id, 16) if span_id else None,
                    severity_text=level,
                    severity_number=SEVERITY.get(level, SeverityNumber.UNSPECIFIED),
                    body=entry.pop("message"),
                    attributes={key: value for key, value in entry.items() if value is not None},
                )
            )
        except Exception:
            self.handleError(record)


def export_logs_from_env(service: str) -> LoggerProvider | None:
    """Also send process logs to the Collector. Call after configure_logging."""
    if not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return None
    provider = LoggerProvider(describe(service))
    provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    logging.getLogger().addHandler(OtlpLogHandler(provider, service))
    return provider


def provider_from_env(service: str) -> TracerProvider | None:
    """Build tracing for one process, or return None when no destination is configured."""
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    directory = os.getenv("SENTINEL_TRACE_DIR")
    if not endpoint and not directory:
        return None
    provider = TracerProvider(resource=describe(service))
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


def observe_app(
    app: FastAPI, tracing: TracerProvider | None, metrics: MeterProvider | None = None
) -> None:
    """Trace and measure incoming requests except health checks and log delivery."""
    if tracing or metrics:
        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=tracing or NoOpTracerProvider(),
            meter_provider=metrics or NoOpMeterProvider(),
            excluded_urls="/health/,/ingest/",
        )
