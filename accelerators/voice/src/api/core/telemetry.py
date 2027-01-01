"""Metrics and traces in Application Insights. Off unless a connection string is configured.

The metrics come from the same events the pages see, so nothing else in the app has to think about telemetry. They
carry names of scenarios, tools, outcomes and reasons, and never anything a caller said.

Automatic tracing would record a span for every WebSocket message. A call sends a hundred audio messages a second, so
the call sockets are left out. So are the addresses where Twilio asks how a call goes on, or tells us how one went,
because they contain a key, and our own requests to other services: a storage URL contains the account number.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from opentelemetry import metrics

from .events import Hub

NOT_TRACED = "/ws/,/sound/,/next/,/associate/,/healthz,/readyz"
OUR_REQUESTS = ("azure_sdk", "httpx", "requests", "urllib", "urllib3")


def configure(app: Any, connection_string: str, credential: Any) -> None:
    from azure.monitor.opentelemetry import configure_azure_monitor

    configure_azure_monitor(
        connection_string=connection_string, credential=credential, logger_name="voice", enable_live_metrics=False,
        instrumentation_options={library: {"enabled": False} for library in ("fastapi", *OUR_REQUESTS)})
    trace_requests(app)


def trace_requests(app: Any, provider: Any = None) -> None:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

    FastAPIInstrumentor.instrument_app(app, excluded_urls=NOT_TRACED, exclude_spans=["send", "receive"],
                                       tracer_provider=provider)


class Meters:
    """Turns events into metrics. Harmless without an exporter: OpenTelemetry then drops them."""

    def __init__(self, live_calls: Callable[[], dict[str, int]], provider: metrics.MeterProvider | None = None):
        def observed(options: metrics.CallbackOptions) -> list[metrics.Observation]:
            return [metrics.Observation(count, {"scenario": scenario}) for scenario, count in live_calls().items()]

        meter = metrics.get_meter("voice", meter_provider=provider)
        # We don't hear the calls that Foundry carries, so they don't count for turns, answers, tokens and "now".
        self._tools = meter.create_histogram("voice.tool.duration", "ms", "Time a tool took, by tool and status")
        self._answers = meter.create_histogram("voice.first_audio", "ms", "End of the caller's turn to first sound")
        self._turns = meter.create_counter("voice.turns", "{turn}", "What callers said or typed")
        self._interruptions = meter.create_counter("voice.interruptions", "{time}", "They spoke over the assistant")
        self._failed = meter.create_counter("voice.failed_answers", "{answer}", "Never came or broke off")
        self._calls = meter.create_histogram("voice.call.duration", "s", "Length of a call, by channel and reason")
        self._tokens = meter.create_counter("voice.tokens", "{token}", "Model tokens, by kind")
        self._actions = meter.create_counter("voice.actions", "{action}", "Proposed actions, by status and who decided")
        self._rejected = meter.create_counter("voice.rejected_answers", "{answer}", "Not taken as a yes, by reason")
        self._handoffs = meter.create_counter("voice.handoffs", "{request}", "Requests for a person, by reason")
        self._tickets = meter.create_counter("voice.tickets", "{ticket}", "Changes to those requests, by new status")
        meter.create_observable_up_down_counter("voice.live_calls", [observed], "{call}", "Calls now")

    async def follow(self, hub: Hub, scenario: str) -> None:
        with hub.subscribe() as events:
            async for event in events:
                self.record(event, scenario)

    def record(self, event: dict[str, Any], scenario: str) -> None:
        def about(**attributes: str) -> dict[str, str]:
            return {"scenario": scenario, **attributes}

        match event["type"]:
            case "tool":
                self._tools.record(event["milliseconds"], about(tool=event["tool"], status=event["status"]))
            case "proposal":
                proposal = event["proposal"]
                self._actions.add(1, about(action=proposal["action"], status=proposal["status"], who=event["who"]))
            case "activity" if event["event"] == "confirmation_rejected":
                self._rejected.add(1, about(why=event["detail"]["why"]))
            case "activity" if event["event"] == "handoff_requested":
                self._handoffs.add(1, about(reason=event["detail"]["reason"], queue=event["detail"]["queue"]))
            case "handoff":
                self._tickets.add(1, about(status=event["status"]))
            case "ended":
                measured = event["metrics"]
                self._calls.record(event["seconds"], about(channel=event["channel"], reason=event["reason"]))
                self._turns.add(measured.get("turns", 0), about())
                self._interruptions.add(measured.get("interruptions", 0), about())
                self._failed.add(measured.get("failed_answers", 0), about())
                for milliseconds in measured.get("first_audio_ms", []):
                    self._answers.record(milliseconds, about())
                for kind, count in measured.get("tokens", {}).items():
                    self._tokens.add(count, about(kind=kind))
