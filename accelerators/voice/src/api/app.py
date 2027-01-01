"""Puts the call center together: one process with the pages, the assistant's tools and the live calls.

    python src/api/app.py          on your machine, then open http://localhost:8000

Without a Foundry project it uses the simulator, keeps everything in memory and needs no sign-in.

Several scenarios can run side by side, each under its own path. All they share is the table, the sign-in, the number of
lines, and the test users of a demo.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import mimetypes
import os
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import dataclass, replace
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
from core.announcer import Announcer, Say, speechless
from core.auth import AgentGate
from core.calls import Arrivals, random_id
from core.customers import Customers
from core.desk import Desk
from core.dialer import Dialer
from core.engine import Engine
from core.errors import DeskError
from core.events import Hub
from core.forwarding import Forwarding
from core.links import Backend
from core.mcp import PATH as MCP
from core.mcp import McpEndpoint
from core.pack import Pack, PackError, active, load, scenarios_root
from core.phone_address import PhoneAddress
from core.phone_numbers import PhoneNumbers
from core.phones import Phones
from core.records import Records
from core.relay import Patience, Services
from core.report import Report
from core.samples import Samples
from core.store import ConflictError, MemoryStore, Store, StoreError, TableStore
from core.switchboard import Lines, Switchboard
from core.team import load_team
from core.tools import Toolbox
from core.traces import AppInsights, Traces
from core.twilio import PhoneCalls
from guards import PHONE, RESPONSE_HEADERS, Guard

log = logging.getLogger("voice")

mimetypes.add_type("text/javascript", ".js")  # Windows can be set up to say text/plain, which browsers won't run

WORKER_THREADS = 64
SHUTDOWN_SECONDS = 20  # to close live calls properly; Container Apps waits 30 before it kills the process

RunInThread = Callable[..., Awaitable[Any]]
MakeBackend = Callable[[Pack, Toolbox, RunInThread], Backend]


@dataclass(frozen=True)
class _Shared:
    """What all scenarios have in common."""
    config: Config
    store: Store
    lines: Lines
    arrivals: Arrivals
    gate: AgentGate | None
    in_thread: RunInThread
    make_backend: MakeBackend
    records: Records | None
    traces: Traces | None
    patience: Patience | None
    phones: Phones | None
    dialer: Dialer | None
    say: Say | None


def create_app(config: Config, *, packs: Sequence[Pack] = (), records: Records | None = None,
               store: Store | None = None, backend: MakeBackend | None = None, gate: AgentGate | None = None,
               traces: Traces | None = None, patience: Patience | None = None,
               phones: Phones | None = None, dialer: Dialer | None = None, say: Say | None = None) -> FastAPI:
    """`records` connects your own system. Without it, the customers are those of the scenario, in our own table."""
    packs = packs or [load(name) for name in active()]
    _check(config, records, packs)
    in_thread = _on_worker_threads()
    shared = _Shared(config=config, store=store or _store(config), lines=Lines(config.max_live_calls),
                     arrivals=Arrivals(), gate=gate or _gate(config), in_thread=in_thread,
                     make_backend=backend or _backend(config), records=records, traces=traces, patience=patience,
                     phones=phones or _phones(config), dialer=dialer or _dialer(config, in_thread), say=say)
    centers = [_open_center(shared, pack, f"/{pack.id}" if len(packs) > 1 else "", has_phone=pack is packs[0])
               for pack in packs]
    app = FastAPI(title="Voice call center", lifespan=lambda app: _keep_open(shared, centers),
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config, app.state.centers = config, {center.path: center for center in centers}
    app.state.team = load_team(scenarios_root()) if config.demo else {}
    if config.telemetry:
        telemetry.configure(app, config.telemetry, _credential(config))
    for center in centers:
        for router in (routes.pages, routes.api, routes.sockets):
            app.include_router(router, prefix=center.path)
        app.include_router(routes.twilio, prefix=center.phone_path)
        app.router.routes.append(Route(MCP + center.path, center.mcp))
        if center.path:
            app.add_api_route(center.path, routes.add_slash)
    app.include_router(routes.shared)
    app.mount("/static", _Assets(directory=routes.STATIC))
    app.add_middleware(Guard, local=config.local, forwarded=config.forwarded)
    _explain_errors(app)
    return app


def _open_center(shared: _Shared, pack: Pack, path: str, *, has_phone: bool) -> routes.Center:
    config, records, in_thread = shared.config, shared.records, shared.in_thread
    if not has_phone:
        config = replace(config, phone=False, phone_number="", transfer_target="")
    hub = Hub()
    engine = Engine(pack, shared.store, records=records, publish=hub.publish, phone=config.phone or config.demo,
                    phone_keypad=config.phone, transfer_target=config.transfer_target,
                    phone_closes_tickets=config.sip_ring_closes_tickets, remembers=config.remembers_callers,
                    arrivals=shared.arrivals)
    tools, desk, say = Toolbox(engine), Desk(engine), shared.say or _say(config, pack, in_thread)
    phone_path, forwarding = f"{PHONE}/{pack.id}", None
    if shared.dialer:
        numbers = PhoneNumbers(pack.id, shared.store, engine.calls, pack.queues,
                               own=(shared.dialer.number, shared.config.phone_number))
        forwarding = Forwarding(pack, shared.dialer, numbers, desk, say, phone_path, in_thread)
    services = Services(engine, desk, shared.make_backend(pack, tools, in_thread), hub, in_thread, demo=config.demo,
                        keep_transcripts=config.transcript_days > 0, phones=shared.phones, forwarding=forwarding,
                        patience=shared.patience or Patience(assistant=config.max_ai_minutes * 60))
    report = Report(engine, shared.traces or _traces(config, pack), longest=config.retention_days,
                    samples=Samples(pack, engine.calls.clock) if config.demo else None)
    board = Switchboard(services, shared.lines)
    return routes.Center(path, config, engine, desk, board, report,
                         None if records else Customers(engine, shared.store),
                         McpEndpoint(tools, in_thread, shared.gate),
                         phone_path, PhoneAddress(pack.id, shared.store, engine.calls),
                         PhoneCalls(board, say, pack.meta["voice"]["language"], pack.meta.get("phoneNotice", "")),
                         forwarding)


@asynccontextmanager
async def _keep_open(shared: _Shared, centers: Sequence[routes.Center]) -> AsyncIterator[None]:
    """Everything that runs from the start of the process to its end."""
    config, in_thread = shared.config, shared.in_thread
    engines = {center.engine.pack.id: center.engine for center in centers}
    meters = telemetry.Meters(lambda: {center.engine.pack.id: len(center.board.calls) for center in centers})
    async with AsyncExitStack() as closing:  # what comes last is closed first
        for center in centers:
            services = center.board.services
            closing.push_async_callback(services.backend.close)
            services.hub.attach(asyncio.get_running_loop())
            closing.callback(services.hub.attach, None)
            if shared.records is None:
                await in_thread(center.engine.demo.refresh if config.demo else center.engine.demo.remove)
            await closing.enter_async_context(center.mcp.manager.run())
        async with anyio.create_task_group() as tasks:
            for center in centers:
                tasks.start_soon(meters.follow, center.board.services.hub, center.engine.pack.id)
                tasks.start_soon(_expect_phone_calls, center, in_thread)
            tasks.start_soon(partial(housekeeping.run, list(engines.values()), in_thread,
                                     retention_days=config.retention_days, transcript_days=config.transcript_days))
            for calls in filter(None, (shared.phones, shared.dialer)):
                tasks.start_soon(calls.run)
            log.info("ready: %s, %s, sign-in %s", ", ".join(engines), config.backend, config.sign_in)
            yield
            tasks.cancel_scope.cancel()


async def _expect_phone_calls(center: routes.Center, in_thread: RunInThread) -> None:
    with suppress(StoreError):
        if await in_thread(center.phone_address.current):
            await center.phone_calls.prepare()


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


def _say(config: Config, pack: Pack, in_thread: RunInThread) -> Say:
    """Azure Speech comes with the resource that the Foundry project belongs to."""
    if config.backend != FOUNDRY:
        return speechless
    return Announcer(config.project_endpoint, pack.meta["voice"], _credential(config), in_thread).say


def _phones(config: Config) -> Phones | None:
    if not config.sip_account:
        return None
    if importlib.util.find_spec("baresip") is None:
        raise ConfigError("SIP_ACCOUNT needs the package baresip-python from requirements.txt. It runs on Linux and "
                          "macOS, but not on Windows.")
    return Phones(config.sip_account, config.sip_password, domains=config.sip_domains,
                  extension=config.sip_extension_digits, shared=config.sip_ring_address,
                  seconds=config.sip_ring_seconds)


def _dialer(config: Config, in_thread: RunInThread) -> Dialer | None:
    if not config.calls_numbers:
        return None
    if not config.address:
        raise ConfigError("Twilio can only reach this app in Azure, so it can't call anybody's phone number from your "
                          "own machine. Remove the settings that begin with TWILIO_ here.")
    return Dialer(config.twilio_account, config.twilio_key, config.twilio_secret, config.twilio_number, config.address,
                  in_thread, seconds=config.sip_ring_seconds)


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
        error_id, place = random_id(8), request.scope["path"] if "route" in request.scope else "a page"
        for name, value in request.path_params.items():  # one of them can be a key, which has no place in a log
            place = place.replace(str(value), f"{{{name}}}")
        log.error("%s %s failed, error id %s", request.method, place, error_id)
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
    # access_log=False leaves out WebSockets. Their addresses don't belong in the log either: Twilio's has a key in it.
    logging.getLogger("uvicorn.error").addFilter(lambda record: not str(record.msg).startswith('%s - "WebSocket'))
    # The sign-in proxy of Container Apps uses an idle connection again after a minute, or even two. If we closed it
    # first, after uvicorn's five seconds, we could lose the request that's just coming in.
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")), access_log=False,
                ws_max_size=65536, ws_per_message_deflate=False, server_header=False, timeout_keep_alive=130,
                timeout_graceful_shutdown=SHUTDOWN_SECONDS)


if __name__ == "__main__":
    main()
