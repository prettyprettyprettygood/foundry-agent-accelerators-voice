"""Puts the call center together: one process with the pages, the assistant's tools and the live calls.

    python src/api/app.py          on your machine, then open http://localhost:8000

Without a Foundry project it uses the simulator, keeps everything in memory and needs no sign-in.

Several scenarios can run side by side, each under its own path. All they share is the table, the sign-in, the number of
lines, and the test users of a demo.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from functools import partial
from typing import Any

import anyio
import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.routing import Route
from starlette.staticfiles import StaticFiles

import routes
from config import FOUNDRY, Config, ConfigError
from core import housekeeping, telemetry
from core.auth import AgentGate
from core.calls import random_id
from core.customers import Customers
from core.desk import Desk
from core.engine import Engine
from core.errors import DeskError
from core.events import Hub
from core.links import Backend
from core.mcp import PATH as MCP
from core.mcp import McpEndpoint
from core.pack import Pack, PackError, active, load, scenarios_root
from core.records import Records
from core.relay import Patience, Services
from core.report import Report
from core.samples import Samples
from core.store import ConflictError, MemoryStore, Store, TableStore
from core.switchboard import Lines, Switchboard
from core.team import load_team
from core.tools import Toolbox
from core.traces import AppInsights, Traces
from guards import RESPONSE_HEADERS, Guard

log = logging.getLogger("voice")

mimetypes.add_type("text/javascript", ".js")  # Windows can be set up to say text/plain, which browsers won't run

WORKER_THREADS = 64
SHUTDOWN_SECONDS = 20  # to close live calls properly; Container Apps waits 30 before it kills the process

RunInThread = Callable[..., Awaitable[Any]]
MakeBackend = Callable[[Pack, Toolbox, RunInThread], Backend]


def create_app(config: Config, *, packs: Sequence[Pack] = (), records: Records | None = None,
               store: Store | None = None, backend: MakeBackend | None = None, gate: AgentGate | None = None,
               traces: Traces | None = None, patience: Patience | None = None) -> FastAPI:
    """`records` connects your own system. Without it, the customers are those of the scenario, in our own table."""
    packs = packs or [load(name) for name in active()]
    _check(config, records, packs)
    in_thread, store, lines = _on_worker_threads(), store or _store(config), Lines(config.max_live_calls)
    make_backend, gate = backend or _backend(config), gate or _gate(config)

    def open_center(pack: Pack) -> routes.Center:
        own = config if pack is packs[0] else replace(config, phone=False, phone_number="", transfer_target="")
        hub = Hub()
        engine = Engine(pack, store, records=records, publish=hub.publish, phone=own.phone or own.demo,
                        transfer_target=own.transfer_target)
        tools, desk = Toolbox(engine), Desk(engine)
        services = Services(engine, desk, make_backend(pack, tools, in_thread), hub, in_thread, demo=own.demo,
                            keep_transcripts=own.transcript_days > 0,
                            patience=patience or Patience(assistant=own.max_ai_minutes * 60))
        report = Report(engine, traces or _traces(own, pack), Samples(pack, engine.calls.clock) if own.demo else None,
                        longest=own.retention_days)
        return routes.Center(f"/{pack.id}" if len(packs) > 1 else "", own, engine, desk, Switchboard(services, lines),
                             report, None if records else Customers(engine, store), McpEndpoint(tools, in_thread, gate))
    centers = [open_center(pack) for pack in packs]
    meters = telemetry.Meters(lambda: {center.engine.pack.id: len(center.board.calls) for center in centers})

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as closing:  # what comes last is closed first
            for center in centers:
                services = center.board.services
                closing.push_async_callback(services.backend.close)
                services.hub.attach(asyncio.get_running_loop())
                closing.callback(services.hub.attach, None)
                if records is None:
                    await in_thread(center.engine.demo.refresh if config.demo else center.engine.demo.remove)
                await closing.enter_async_context(center.mcp.manager.run())
            async with anyio.create_task_group() as tasks:
                for center in centers:
                    tasks.start_soon(meters.follow, center.board.services.hub, center.engine.pack.id)
                tasks.start_soon(partial(housekeeping.run, [center.engine for center in centers], in_thread,
                                         retention_days=config.retention_days, transcript_days=config.transcript_days))
                log.info("ready: %s, %s, sign-in %s", ", ".join(pack.id for pack in packs), config.backend,
                         config.sign_in)
                yield
                tasks.cancel_scope.cancel()

    app = FastAPI(title="Voice call center", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config, app.state.centers = config, {center.path: center for center in centers}
    app.state.team = load_team(scenarios_root()) if config.demo else {}
    if config.telemetry:
        telemetry.configure(app, config.telemetry, _credential(config))
    for center in centers:
        for router in (routes.pages, routes.api, routes.sockets):
            app.include_router(router, prefix=center.path)
        app.router.routes.append(Route(MCP + center.path, center.mcp))
        if center.path:
            app.add_api_route(center.path, routes.add_slash)
    app.include_router(routes.shared)
    app.mount("/static", _Assets(directory=routes.STATIC))
    app.add_middleware(Guard, local=config.local, forwarded=config.forwarded)
    _explain_errors(app)
    return app


def _check(config: Config, records: Records | None, packs: Sequence[Pack]) -> None:
    if records and config.demo:
        raise ConfigError("DEMO_MODE shows the scenario's sample customers, and your own system doesn't have them. Set "
                          "it to false.")
    if len(packs) > 1 and records:
        raise ConfigError("Your own system has the customers of one business, so only one scenario can run with it.")
    if len(packs) > 1 and config.agent_name:
        raise ConfigError("VOICE_AGENT_NAME names a single voice agent, but every scenario has its own. Remove it, or "
                          "run only one scenario.")


def _on_worker_threads() -> RunInThread:
    limiter = anyio.CapacityLimiter(WORKER_THREADS)

    async def in_thread(work: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return await anyio.to_thread.run_sync(partial(work, *args, **kwargs), limiter=limiter)
    return in_thread


def _credential(config: Config) -> Any:
    from azure.identity import DefaultAzureCredential, ManagedIdentityCredential

    return ManagedIdentityCredential(client_id=config.client_id) if config.hosted else DefaultAzureCredential()


def _store(config: Config) -> Store:
    return TableStore(config.table_endpoint, _credential(config)) if config.table_endpoint else MemoryStore()


def _backend(config: Config) -> MakeBackend:
    if config.backend != FOUNDRY:
        from core.links.simulator import Simulator

        return Simulator
    from azure.identity.aio import DefaultAzureCredential, ManagedIdentityCredential

    from core.links.foundry import Foundry

    def connect(pack: Pack, tools: Toolbox, in_thread: RunInThread) -> Backend:
        credential = (ManagedIdentityCredential(client_id=config.client_id) if config.hosted  # one for each, because
                      else DefaultAzureCredential())                                          # each closes its own
        return Foundry(config.project_endpoint, config.agent_name or pack.meta["agentName"], credential)
    return connect


def _traces(config: Config, pack: Pack) -> Traces | None:
    if not config.insights:
        return None
    agent = config.agent_name or pack.meta["agentName"]
    return AppInsights(config.insights, agent, _credential(config), config.project_id)


def _gate(config: Config) -> AgentGate | None:
    """Without a list of callers this is a developer's machine, where the guard already keeps everyone else out."""
    return AgentGate(config.tenant_id, config.mcp_audiences, config.mcp_callers) if config.mcp_callers else None


class _Assets(StaticFiles):
    def file_response(self, *args: Any, **kwargs: Any) -> Any:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"  # keep a copy, but check that it's current
        return response


def _explain_errors(app: FastAPI) -> None:
    """Every error a page gets is a sentence it can show."""

    @app.exception_handler(DeskError)
    async def turned_down(request: Request, error: DeskError) -> JSONResponse:
        return JSONResponse({"detail": error.message}, error.status)

    @app.exception_handler(ConflictError)
    async def too_busy(request: Request, error: ConflictError) -> JSONResponse:
        return JSONResponse({"detail": "Someone else changed this at the same moment. Try again."}, 409)

    @app.exception_handler(RequestValidationError)
    async def not_valid(request: Request, error: RequestValidationError) -> JSONResponse:
        first = error.errors()[0]
        return JSONResponse({"detail": f"{'.'.join(map(str, first['loc'][1:])) or 'body'}: {first['msg']}"}, 422)

    @app.exception_handler(Exception)
    async def broken(request: Request, error: Exception) -> JSONResponse:
        error_id = random_id(8)
        log.error("%s %s failed, error id %s", request.method, request.url.path, error_id)
        return JSONResponse({"detail": f"Something went wrong on our side. Error id {error_id}."}, 500,
                            headers={**RESPONSE_HEADERS, "Cache-Control": "no-store"})


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for chatty in ("azure", "httpx", "mcp"):
        logging.getLogger(chatty).setLevel(logging.WARNING)
    try:
        config = Config.from_env()
        app = create_app(config)
    except (ConfigError, PackError) as error:
        sys.exit(f"The call center can't start. {error}")
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")), access_log=False,
                ws_max_size=65536, ws_per_message_deflate=False, server_header=False,
                timeout_graceful_shutdown=SHUTDOWN_SECONDS)


if __name__ == "__main__":
    main()
