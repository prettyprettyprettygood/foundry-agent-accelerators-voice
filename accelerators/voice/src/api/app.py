"""Puts the call center together: one process with the pages, the assistant's tools and the live calls.

    python src/api/app.py          on your machine, then open http://localhost:8000

Without a Foundry project it uses the simulator, keeps everything in memory and needs no sign-in.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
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
from core.pack import Pack, PackError, load
from core.records import Records
from core.relay import Patience, Services
from core.report import Report
from core.samples import Samples
from core.store import ConflictError, MemoryStore, Store, TableStore
from core.switchboard import Switchboard
from core.tools import Toolbox
from core.traces import AppInsights, Traces
from guards import RESPONSE_HEADERS, Guard

log = logging.getLogger("voice")

mimetypes.add_type("text/javascript", ".js")  # Windows can be set up to say text/plain, which browsers won't run

WORKER_THREADS = 64
SHUTDOWN_SECONDS = 20  # to close live calls properly; Container Apps waits 30 before it kills the process

RunInThread = Callable[..., Awaitable[Any]]
MakeBackend = Callable[[Pack, Toolbox, RunInThread], Backend]


def create_app(config: Config, *, records: Records | None = None, store: Store | None = None, pack: Pack | None = None,
               backend: MakeBackend | None = None, gate: AgentGate | None = None, traces: Traces | None = None,
               patience: Patience | None = None) -> FastAPI:
    """`records` connects your own system. Without it, the customers are those of the scenario, in our own table."""
    if records and config.demo:
        raise ConfigError("DEMO_MODE shows the scenario's sample customers, and your own system doesn't have them. Set "
                          "it to false.")
    pack, hub, store = pack or load(), Hub(), store or _store(config)
    engine = Engine(pack, store, records=records, publish=hub.publish, phone=config.phone or config.demo,
                    transfer_target=config.transfer_target)
    tools, in_thread = Toolbox(engine), _on_worker_threads()
    link = (backend or _backend(config))(pack, tools, in_thread)
    services = Services(engine, Desk(engine), link, hub, in_thread, keep_transcripts=config.transcript_days > 0,
                        demo=config.demo, patience=patience or Patience(assistant=config.max_ai_minutes * 60))
    board = Switchboard(services, config.max_live_calls)
    report = Report(engine, traces or _traces(config, pack),
                    Samples(pack, engine.calls.clock) if config.demo else None, longest=config.retention_days)
    mcp = McpEndpoint(tools, in_thread, gate or _gate(config))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        hub.attach(asyncio.get_running_loop())
        if records is None:
            await in_thread(engine.demo.refresh if config.demo else engine.demo.remove)
        async with mcp.manager.run(), anyio.create_task_group() as tasks:
            tasks.start_soon(telemetry.Meters(lambda: len(board.calls)).follow, hub)
            tasks.start_soon(partial(housekeeping.run, engine, in_thread, retention_days=config.retention_days,
                                     transcript_days=config.transcript_days))
            log.info("ready: scenario %s, %s, sign-in %s", pack.id, config.backend, config.sign_in)
            yield
            tasks.cancel_scope.cancel()
        hub.attach(None)
        await link.close()

    app = FastAPI(title="Voice call center", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.center = routes.Center(config, engine, services.desk, board, report,
                                     None if records else Customers(engine, store))
    if config.telemetry:
        telemetry.configure(app, config.telemetry, _credential(config))
    for router in (routes.pages, routes.api, routes.sockets):
        app.include_router(router)
    app.router.routes.append(Route(MCP, mcp))
    app.mount("/static", _Assets(directory=routes.STATIC))
    app.add_middleware(Guard, local=config.local, forwarded=config.forwarded)
    _explain_errors(app)
    return app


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

    credential = ManagedIdentityCredential(client_id=config.client_id) if config.hosted else DefaultAzureCredential()
    return lambda pack, tools, in_thread: Foundry(
        config.project_endpoint, config.agent_name or pack.meta["agentName"], credential)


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
