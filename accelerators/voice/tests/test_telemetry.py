"""Live events, and the metrics and traces that come from them."""

from __future__ import annotations

import asyncio
import os
import threading
from concurrent.futures import ProcessPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from multiprocessing import get_context

from azure.core.credentials import AzureNamedKeyCredential
from conftest import KIM
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import create_app
from config import Config
from core.events import BACKLOG, Hub
from core.store import TableStore
from core.telemetry import Meters, configure, trace_requests


async def test_events_from_worker_threads_reach_the_pages_that_want_them():
    hub = Hub()
    hub.publish({"type": "lost"})  # nobody is attached yet
    hub.attach(asyncio.get_running_loop())
    with hub.subscribe(lambda event: event["type"] == "wanted") as events:
        worker = threading.Thread(target=lambda: [hub.publish({"type": kind}) for kind in ("other", "wanted")])
        worker.start()
        assert await asyncio.wait_for(anext(aiter(events)), 2) == {"type": "wanted"}
        worker.join()


async def test_a_page_that_falls_behind_is_told_to_read_again():
    hub = Hub()
    hub.attach(asyncio.get_running_loop())
    with hub.subscribe() as events:
        for number in range(BACKLOG + 2):
            hub.publish({"type": "activity", "number": number})
        await asyncio.sleep(0.05)
        reading = aiter(events)
        assert await anext(reading) == {"type": "refresh"}
        assert await anext(reading) == {"type": "activity", "number": BACKLOG + 1}


def test_metrics_say_what_happened_and_nothing_about_who(center):
    reader = InMemoryMetricReader()
    meters = Meters(lambda: {"retail-orders": 3}, provider=MeterProvider([reader]))
    caller = center.verified_call()
    cancel = caller.tool("propose_action", action="cancel_order", record_id="SO-48215")
    caller.tool("confirm_action", proposal_id=cancel["proposal_id"])  # before anything was read back
    caller.agrees_to(cancel)
    boots = caller.tool("propose_action", action="start_return", record_id="SO-46002",
                        details={"item": "boots", "reason": "changed_mind"})
    ticket = caller.tool("request_handoff", reason="caller_request", summary="Casey wants to talk about boots.")
    center.desk.claim(ticket["ticket"], KIM)
    center.desk.discard(ticket["ticket"], KIM, boots["proposal_id"])
    center.engine.end_call(caller.id, "caller hung up", metrics={
        "turns": 6, "interruptions": 2, "failed_answers": 1, "first_audio_ms": [700, 900], "tokens": {"x": 5}})
    for event in center.events:
        meters.record(event, "retail-orders")
    data = reader.get_metrics_data()
    found = {metric.name: metric.data.data_points for scope in data.resource_metrics[0].scope_metrics
             for metric in scope.metrics}
    everywhere = {"scenario": "retail-orders"}
    assert all(point.attributes.items() >= everywhere.items() for points in found.values() for point in points)
    assert found["voice.live_calls"][0].value == 3
    assert found["voice.first_audio"][0].count == 2 and found["voice.tokens"][0].value == 5
    assert [found[f"voice.{name}"][0].value for name in ("turns", "interruptions", "failed_answers")] == [6, 2, 1]
    done = {tuple(point.attributes[key] for key in ("action", "status", "who")): point.value
            for point in found["voice.actions"]}
    assert done["cancel_order", "executed", "ai"] == done["start_return", "declined", "associate"] == 1
    rejected, = found["voice.rejected_answers"]
    assert rejected.value == 1 and rejected.attributes == {"why": "not_read", **everywhere}
    asked, = found["voice.handoffs"]
    assert asked.value == 1 and asked.attributes == {"reason": "caller_request", "queue": "returns", **everywhere}
    everything = str([point.attributes for points in found.values() for point in points])
    private = ("Casey", "Kim", "AW-10427", "48215", "boots", caller.id, caller.ref)
    assert not any(word in everything for word in private)


def test_requests_are_traced_but_call_sockets_are_not():
    spans, provider = InMemorySpanExporter(), TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    app = create_app(Config())
    trace_requests(app, provider)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/api/config").status_code == 200
        with client.websocket_connect("ws://localhost/ws/call", headers={"origin": "http://localhost"}) as page:
            page.receive_json()
        assert client.post("/phone/retail-orders/next/a-key").text == "<Response />"
        assert client.post("/phone/retail-orders/associate/a-key/status").status_code == 204
    assert [span.name for span in spans.get_finished_spans()] == ["GET /api/config"]


def read_a_record() -> tuple[list[str], list[str]]:
    """The addresses storage was asked for, and everything Application Insights would get to see of that."""
    asked, spans = [], InMemorySpanExporter()

    class Storage(BaseHTTPRequestHandler):
        def do_POST(self):  # the table is there
            self.send_response(204)
            self.end_headers()

        def do_GET(self):
            asked.append(self.path)
            body = b'{"PartitionKey": "p", "RowKey": "r", "data": "{}"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    os.environ["OTEL_TRACES_SAMPLER"] = "always_on"
    configure(FastAPI(), "InstrumentationKey=00000000-0000-0000-0000-000000000000;IngestionEndpoint=http://localhost:9/",
              None)
    trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(spans))
    with HTTPServer(("127.0.0.1", 0), Storage) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        store = TableStore(f"http://127.0.0.1:{server.server_port}", AzureNamedKeyCredential("test", "a2V5"))
        store.get("record:AW10427", "SO48215")
        server.shutdown()
    return asked, [f"{span.name} {dict(span.attributes)}" for span in spans.get_finished_spans()]


def test_reading_a_record_leaves_no_account_number_in_a_trace():
    with ProcessPoolExecutor(1, get_context("spawn")) as another:  # tracing changes the libraries it watches
        asked, traces = another.submit(read_a_record).result(timeout=60)
    assert "AW10427" in str(asked) and traces == []
