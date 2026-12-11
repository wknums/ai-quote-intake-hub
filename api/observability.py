"""Content-free request and dependency telemetry, exported using Entra identity."""

import logging
import os
from contextlib import asynccontextmanager
from importlib.metadata import entry_points

from azure.monitor.opentelemetry import configure_azure_monitor
from opentelemetry import metrics, trace
from opentelemetry._logs import get_logger_provider
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import SpanKind, Status, StatusCode
from starlette.concurrency import run_in_threadpool

from api.config import create_credential, hosted, load_environment, required

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)


@asynccontextmanager
async def lifespan(_app):
    load_environment()
    connection_string = os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING", "").strip()
    if not hosted() and not connection_string:
        logger.info("Application Insights export is disabled for local execution")
        yield
        return
    connection_string = required("APPLICATIONINSIGHTS_CONNECTION_STRING")
    with create_credential() as credential:
        configure_azure_monitor(
            connection_string=connection_string,
            credential=credential,
            logger_name="api",
            resource=Resource.create({"service.name": "quote-intake-api"}),
            instrumentation_options={
                entry.name: {"enabled": False}
                for entry in entry_points(group="opentelemetry_instrumentor")
            } | {"azure_sdk": {"enabled": False}},
            enable_live_metrics=False,
            enable_performance_counters=False,
            disable_offline_storage=True,
        )
        try:
            yield
        finally:
            for provider in (trace.get_tracer_provider(), metrics.get_meter_provider(), get_logger_provider()):
                if isinstance(provider, (TracerProvider, MeterProvider, LoggerProvider)):
                    await run_in_threadpool(provider.shutdown)


class RequestTelemetry:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = scope["method"] if scope["method"] in {"GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"} else "OTHER"
        status = 500
        with tracer.start_as_current_span(
            f"HTTP {method}", kind=SpanKind.SERVER,
            record_exception=False, set_status_on_exception=False,
            attributes={"http.request.method": method},
        ) as span:
            async def observed_send(message):
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                await send(message)

            try:
                await self.app(scope, receive, observed_send)
            finally:
                route = scope.get("route")
                if route is not None:
                    span.set_attribute("http.route", route.path)
                    span.update_name(f"{method} {route.path}")
                span.set_attribute("http.response.status_code", status)
                if status >= 500:
                    span.set_status(Status(StatusCode.ERROR, "API request failed"))
