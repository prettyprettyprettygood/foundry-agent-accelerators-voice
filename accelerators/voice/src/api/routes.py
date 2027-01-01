"""Every page, API route and socket, and who may use it.

Routes for people are plain functions, so FastAPI runs them on worker threads while they wait for storage. Anything
that touches live calls runs on the event loop instead.

Callers and staff have separate entrances: callers come in at /, and staff at /staff, which always needs a sign-in.
Nothing that a caller gets to see leads to the other side.

With one scenario its pages are at /, /desk and so on. With several, each has all of them under its own name, as in
/<scenario>/desk, and at / a caller chooses whom to call.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qsl, quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, WebSocket
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.background import BackgroundTask
from starlette.requests import HTTPConnection

from config import AUTHENTICATED, FOUNDRY, OFF, Config
from core.auth import LOCAL_USER, signed_in
from core.customers import Customers
from core.desk import BY_ITSELF, RESOLUTIONS, Desk
from core.engine import Engine
from core.errors import DeskError
from core.forwarding import Forwarding
from core.line import Line
from core.mcp import McpEndpoint
from core.pack import ASSIST
from core.people import ADMIN, ASSOCIATE, SUPERVISOR, TESTER, User
from core.phone_address import NAME, PhoneAddress
from core.phone_line import PhoneLine
from core.phones import HUNG_UP, NotReached, Phones
from core.profile import profile
from core.report import Report
from core.speech import phone_number
from core.switchboard import Headset, Switchboard
from core.twilio import PhoneCalls
from guards import PHONE

STATIC = Path(__file__).parent / "static"
SIGN_IN = "/.auth/login/aad?post_login_redirect_uri="
STAFF = "/staff"

pages, api, sockets = APIRouter(), APIRouter(prefix="/api"), APIRouter(prefix="/ws")  # every scenario has these
twilio = APIRouter()  # and this one, at `Center.phone_path`
shared = APIRouter()  # and these are there once


@dataclass(frozen=True)
class Center:
    """The call center of one scenario."""

    path: str  # where its pages are: "", or /<scenario> when there are several
    config: Config
    engine: Engine
    desk: Desk
    board: Switchboard
    report: Report
    customers: Customers | None  # none when they're in your own system
    mcp: McpEndpoint
    phone_path: str  # where Twilio reaches it. The scenario is always part of it, or it would change with a second one
    phone_address: PhoneAddress
    phone_calls: PhoneCalls
    forwarding: Forwarding | None  # to people's phone numbers


# ---- who is asking, and for what -------------------------------------------------------------------------------------

def centers(connection: HTTPConnection) -> dict[str, Center]:
    return connection.app.state.centers


def center(connection: HTTPConnection) -> Center:
    every, path = centers(connection), connection.scope["path"]
    start = path.removeprefix(f"{PHONE}/").strip("/").split("/")[0]
    return every.get(f"/{start}") or every[""]


def person(connection: HTTPConnection) -> User | None:
    """Who signed in, if anyone did. On a developer's machine everybody is the local user."""
    return LOCAL_USER if connection.app.state.config.local else signed_in(connection.headers)


def visitor(connection: HTTPConnection) -> User | None:
    """Who they are here. In a demo, somebody with the Tester role can be one of the test users: `?as=` names them.
    From anybody else, it means nothing."""
    user, member = person(connection), connection.app.state.team.get(connection.query_params.get("as"))
    return member.played_by(user) if member and user and TESTER in user.roles else user


def _needs(*roles: str) -> Callable[..., User]:
    def check(connection: HTTPConnection) -> User:
        user = visitor(connection)
        if user is None:
            raise HTTPException(401, "Sign in to continue.")
        if not user.roles.intersection(roles):
            raise HTTPException(403, f"This needs the {' or '.join(roles)} role.")
        return user
    return check


def _caller(connection: HTTPConnection) -> str:
    """Who a call counts against, so that one visitor can't take up every line."""
    access, user = connection.app.state.config.caller_access, person(connection)
    if access == OFF:
        raise HTTPException(403, "This call center doesn't take calls from the browser.")
    if access == AUTHENTICATED and user is None:
        raise HTTPException(401, "Sign in to continue.")
    if user:
        return user.id
    hops = connection.headers.getlist("x-forwarded-for")
    nearest = hops[-1].split(",")[-1].strip() if hops else ""  # added by our own ingress; earlier ones can be made up
    return nearest or (connection.client.host if connection.client else "unknown")


Here = Annotated[Center, Depends(center)]
Everywhere = Annotated[dict[str, Center], Depends(centers)]
CallerId = Annotated[str, Depends(_caller)]
Associate = Annotated[User, Depends(_needs(ASSOCIATE, SUPERVISOR))]
Supervisor = Annotated[User, Depends(_needs(SUPERVISOR))]
Admin = Annotated[User, Depends(_needs(ADMIN))]
SupervisorOrAdmin = Annotated[User, Depends(_needs(SUPERVISOR, ADMIN))]
Hours = Annotated[int, Query(ge=1, le=168)]


# ---- pages -----------------------------------------------------------------------------------------------------------

@pages.get("/")
def caller_page(request: Request) -> Response:
    return _callers_page(request, "index.html")


@pages.get("/desk")
def desk_page(request: Request) -> Response:
    return _staff_page(request, "desk.html", {ASSOCIATE, SUPERVISOR})


@pages.get("/supervisor")
def supervisor_page(request: Request) -> Response:
    return _staff_page(request, "supervisor.html", {SUPERVISOR})


@pages.get("/admin")
def admin_page(request: Request) -> Response:
    return _staff_page(request, "admin.html", {SUPERVISOR, ADMIN})


@pages.get("/customers")
def customers_page(request: Request) -> Response:
    return _staff_page(request, "customers.html", {ADMIN})


@pages.get("/assistant")
def assistant_page(request: Request) -> Response:
    return _staff_page(request, "assistant.html", {SUPERVISOR, ADMIN})


def _callers_page(request: Request, name: str) -> Response:
    access = request.app.state.config.caller_access
    if access == OFF:
        return RedirectResponse(_address(request, STAFF), 302)
    if access == AUTHENTICATED and person(request) is None:
        return _sign_in(request)
    return FileResponse(STATIC / name)


def _staff_page(request: Request, name: str, roles: set[str]) -> Response:
    user = visitor(request)
    if user is None:
        return _sign_in(request)
    if not user.roles & roles:
        return FileResponse(STATIC / "denied.html", 403)
    return FileResponse(STATIC / name)


def _address(request: Request, path: str) -> str:
    """This path with the same query."""
    query = request.scope["query_string"].decode("latin-1")
    return f"{path}?{query}" if query else path


def _sign_in(request: Request) -> Response:
    """And then back to this page."""
    return RedirectResponse(SIGN_IN + quote(_address(request, request.scope["path"])), 302)


# ---- what is there once ----------------------------------------------------------------------------------------------

@shared.get("/")  # with a single scenario, its own page for callers comes first
def choose_page(request: Request) -> Response:
    return _callers_page(request, "choose.html")


@shared.get("/api/companies", dependencies=[Depends(_caller)])
def companies(every: Everywhere) -> list[dict[str, str]]:
    """Whom a caller can call here."""
    return [_company(here, "title", "summary") for here in every.values()]


def _company(here: Center, *more: str) -> dict[str, str]:
    return {"path": here.path, **{k: here.engine.pack.meta[k] for k in ("company", "industry", "assistant", *more)}}


@shared.get(STAFF)
def start_page(request: Request) -> Response:
    return FileResponse(STATIC / "start.html") if person(request) else _sign_in(request)


@shared.get("/start")
def moved(request: Request) -> Response:
    """Where the entrance for staff used to be."""
    return RedirectResponse(_address(request, STAFF), 302)


@shared.get("/api/staff")
def staff(request: Request, every: Everywhere) -> dict[str, Any]:
    """Who signed in, the scenarios that run here, and in a demo the test users for those who may be one."""
    user, config = person(request), request.app.state.config
    if user is None:
        raise HTTPException(401, "Sign in to continue.")
    team = request.app.state.team.values() if TESTER in user.roles else ()
    return {
        "user": _person(user), "signs_in": not config.local, "takes_calls": config.caller_access != OFF,
        "team": [{"id": m.id, "name": m.name, "roles": m.roles, "about": m.about} for m in team],
        "scenarios": [_company(here) for here in every.values()],
    }


def add_slash(request: Request) -> Response:
    """/<scenario> becomes /<scenario>/. The router would do that too, but its redirect leads to http://."""
    return RedirectResponse(_address(request, f"{request.scope['path']}/"), 307)


@shared.get("/healthz")  # the placeholder image of the first deployment has the same path, so one probe fits both
async def alive() -> dict[str, str]:
    return {"status": "alive"}


@shared.get("/readyz")
def ready(request: Request, every: Everywhere) -> dict[str, Any]:
    for here in every.values():
        here.engine.settings.current()  # reads from storage, so this fails when storage does
    return {"status": "ready", "backend": request.app.state.config.backend,
            "scenarios": {here.engine.pack.id: here.path for here in every.values()}}


# ---- the caller's page -----------------------------------------------------------------------------------------------

@api.get("/config")
def config(here: Here, who: CallerId) -> dict[str, Any]:
    pack = here.engine.pack
    meta, foundry = pack.meta, here.config.backend == FOUNDRY
    return {
        **{k: meta[k] for k in ("company", "assistant", "title", "industry", "summary", "greeting")},
        "account": {k: meta["account"][k] for k in ("label", "example")},
        "actions": _labels(pack.actions),
        "speaks": foundry, "phone_number": here.config.phone_number,
        # Foundry's traces contain what was said, whatever the settings say (docs/privacy.md).
        "keeps_words": foundry or here.config.transcript_days > 0,
        "scores_calls": foundry and here.config.scores_calls,
        "remembers_callers": here.config.remembers_callers,
        "demo": _demo(here.engine) if here.config.demo else None,
    }


def _labels(entries: dict[str, dict[str, Any]]) -> dict[str, str]:
    return {name: entry["label"] for name, entry in entries.items()}


def _demo(engine: Engine) -> dict[str, Any]:
    pack = engine.pack
    codes = {account["id"]: account.get("code") for account in pack.seed()[0]}
    callers = [(caller, engine.demo.customer(caller["account"])) for caller in pack.demo["callers"]]
    return {"suggestions": pack.demo["suggestions"], "reasons": _labels(pack.reasons), "resolutions": RESOLUTIONS,
            "callers": [{"id": account["id"], "name": account["name"], "code": codes[account["id"]],
                         "about": caller["about"], "try": caller["try"]} for caller, account in callers if account]}


@sockets.websocket("/call")
async def call_socket(socket: WebSocket, here: Here, who: CallerId) -> None:
    async with Line(socket).open() as line:
        await here.board.answer(line, who)


@sockets.websocket("/call/again", dependencies=[Depends(_caller)])
async def call_again_socket(socket: WebSocket, here: Here) -> None:
    async with Line(socket).open() as line:
        await here.board.again(line)


# ---- a phone call that Twilio brings ---------------------------------------------------------------------------------

@twilio.post("")
async def phone_call(request: Request, here: Here) -> Response:
    """Twilio asks what to do with a call. If it gets no answer, it can have another address to ask."""
    in_thread, address = here.board.services.in_thread, here.phone_address
    secret = await in_thread(address.admits, request.headers.get("authorization", ""))
    if not secret:
        raise HTTPException(401, "Sign in to continue.", {"WWW-Authenticate": 'Basic realm="phone"'})
    form = await _form(request)
    answer = _twiml(await here.phone_calls.answer(secret, _place(request, here), form))
    answer.background = BackgroundTask(in_thread, address.called, secret, phone_number(form.get("To", "")))
    return answer


@twilio.post("/next/{token}")
async def phone_call_goes_on(token: str, request: Request, here: Here) -> Response:
    secret = partial(here.board.services.in_thread, here.phone_address.secret)
    return _twiml(await here.phone_calls.go_on(token, secret, _place(request, here), await _form(request)))


@twilio.websocket("/sound/{key}")
async def phone_sound(key: str, socket: WebSocket, here: Here) -> None:
    phone = here.phone_calls.pick_up(key)
    if phone is None:
        return await socket.close(1008)
    line = PhoneLine(socket, phone, here.phone_calls.say)
    try:
        async with line.open():
            if await line.starts():
                await here.board.by_phone(line, phone)
    finally:
        here.phone_calls.put_down(phone)


@twilio.websocket("/associate/{key}")
async def associates_phone(key: str, socket: WebSocket, here: Here) -> None:
    """Somebody has picked up whom we called."""
    if here.forwarding is None:
        return await socket.close(1008)
    await here.forwarding.dialer.talk(key, socket)


@twilio.post("/associate/{key}/status", status_code=204)
async def associates_phone_is_done(key: str, request: Request, here: Here) -> None:
    status = (await _form(request)).get("CallStatus", "")
    if here.forwarding:
        here.forwarding.dialer.reported(key, status)


async def _form(request: Request) -> dict[str, str]:
    return dict(parse_qsl((await request.body()).decode(errors="replace")))


def _place(request: Request, here: Center) -> str:
    return f"{request.headers['host']}{here.phone_path}"


def _twiml(steps: str) -> Response:
    return Response(steps, media_type="text/xml")


# ---- the desk --------------------------------------------------------------------------------------------------------

class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


Name = Annotated[str, Field(max_length=80)]


class Phone(Body):
    phone: str = Field(max_length=200)


class NewAddress(Body):
    instead_of: str | None = Field(None, max_length=40)  # when the one was made that it replaces


class Claim(Body):
    picked_up: bool = False  # the phone that rings for everybody


class Resolve(Body):
    resolution: str = Field(max_length=40)
    note: str = Field("", max_length=1000)


class Verify(Body):
    account_number: str = Field(max_length=60)
    how: str = Field(max_length=200)


class Approve(Body):
    proposal_id: str = Field(max_length=20)
    note: str = Field("", max_length=1000)


class Discard(Body):
    proposal_id: str = Field(max_length=20)


class Act(Body):
    action: str = Field(max_length=60)
    record_id: str = Field(max_length=60)
    details: dict[str, str | int | float | bool | None] = {}
    note: str = Field("", max_length=1000)


def _person(user: User) -> dict[str, Any]:
    return {"id": user.id, "name": user.name, "supervisor": user.is_supervisor, "roles": sorted(user.roles),
            "tester": user.tester.name if user.tester else None}


@api.get("/desk")
def desk_setup(here: Here, user: Associate) -> dict[str, Any]:
    meta, phones = here.engine.pack.meta, here.board.services.phones
    return {"user": _person(user), "company": meta["company"], "assistant": meta["assistant"],
            "time_zone": meta["timeZone"], "account": meta["account"], "resolutions": RESOLUTIONS,
            "by_itself": sorted(BY_ITSELF), "phones": {"domains": phones.domains} if phones else None,
            "queues": _labels(meta["queues"]), "reasons": _labels(here.engine.pack.reasons), "demo": here.config.demo,
            "actions": {name: {"label": spec["label"], "params": spec.get("params", {})}
                        for name, spec in meta["actions"].items()}}


@api.get("/desk/queue")
def queue(here: Here, user: Associate) -> list[dict[str, Any]]:
    """`on_the_line` says if the caller is still there, `joined` if an associate's page is on the call as well, and
    `ringing` whose phones ring for them."""
    live = here.board.calls.copy()
    return [{**card, "on_the_line": (call := live.get(card["call_id"])) is not None,
             "joined": call is not None and call.joined, "ringing": call.ringing if call else []}
            for card in here.desk.queue()]


def _only_call(here: Center, every: dict[str, Center], user: User, call_id: str) -> None:
    """Nobody can talk to two callers. Whoever takes a second call would leave the first caller with nobody."""
    if call_id not in here.board.calls:
        return
    for other in every.values():
        live = other.board.calls.copy()
        if live and any((card["claimed_by"] or {}).get("id") == user.id and card["call_id"] in live
                        for card in other.desk.queue() if card["call_id"] != call_id):
            where = "" if other is here else f" at {other.engine.pack.meta['company']}"
            raise DeskError(409, f"You're on a call{where}. Finish it or put it back first.")


@api.get("/desk/tickets/{ticket_id}")
def ticket(ticket_id: str, here: Here, user: Associate) -> dict[str, Any]:
    return here.desk.brief(ticket_id)


@api.post("/desk/tickets/{ticket_id}/claim")
def claim(ticket_id: str, here: Here, every: Everywhere, user: Associate, body: Claim | None = None) -> dict[str, Any]:
    _only_call(here, every, user, here.engine.handoffs.get(ticket_id)["call_id"])
    return here.desk.claim(ticket_id, user, picked_up=bool(body and body.picked_up))


@api.post("/desk/phone")
def check_phone(body: Phone, here: Here, user: Associate) -> dict[str, str]:
    """The address of an associate's phone. A typing mistake shows up before a caller waits for it."""
    return {"phone": _phones(here).own(body.phone).removeprefix("sip:")}


def _phones(here: Center) -> Phones:
    if (phones := here.board.services.phones) is None:
        raise HTTPException(404, "No phones are connected to this call center.")
    return phones


@api.post("/desk/tickets/{ticket_id}/ring")
async def ring(ticket_id: str, body: Phone, here: Here, every: Everywhere, user: Associate) -> dict[str, Any] | None:
    """Connect the caller with an associate's phone. This takes until they pick up, and then the ticket is theirs.
    There's no answer if they stopped it."""
    services, address = here.board.services, _phones(here).own(body.phone)
    ticket = await services.in_thread(here.desk.free, ticket_id, user)
    call = here.board.calls.get(ticket["call_id"])
    if call is None:
        raise DeskError(409, "The caller is no longer on the line, so your phone can't take this one.")
    await services.in_thread(_only_call, here, every, user, call.id)
    _stop_ringing(every, user)  # for another caller, say
    try:
        return await call.ring(ticket, user, address, partial(claim, ticket_id, here, every, user))
    except NotReached as missed:
        if missed.why == HUNG_UP:
            return None
        raise DeskError(409, str(missed)) from missed


@api.post("/desk/stop-ringing", status_code=204)
async def stop_ringing(every: Everywhere, user: Associate) -> None:
    _stop_ringing(every, user)


def _stop_ringing(every: dict[str, Center], user: User) -> None:
    for each in every.values():
        for call in tuple(each.board.calls.values()):
            call.stop_ringing(user.id)


@api.post("/desk/tickets/{ticket_id}/release")
def release(ticket_id: str, here: Here, user: Associate) -> dict[str, Any]:
    return here.desk.release(ticket_id, user)


@api.post("/desk/tickets/{ticket_id}/resolve", status_code=204)
def resolve(ticket_id: str, body: Resolve, here: Here, user: Associate) -> None:
    here.desk.resolve(ticket_id, user, body.resolution, body.note)


@api.post("/desk/tickets/{ticket_id}/verify")
def verify(ticket_id: str, body: Verify, here: Here, user: Associate) -> dict[str, Any]:
    return here.desk.verify(ticket_id, user, body.account_number, body.how)


@api.post("/desk/tickets/{ticket_id}/approve")
def approve(ticket_id: str, body: Approve, here: Here, user: Associate) -> dict[str, Any]:
    return here.desk.approve(ticket_id, user, body.proposal_id, body.note)


@api.post("/desk/tickets/{ticket_id}/discard")
def discard(ticket_id: str, body: Discard, here: Here, user: Associate) -> dict[str, Any]:
    return here.desk.discard(ticket_id, user, body.proposal_id)


@api.post("/desk/tickets/{ticket_id}/act")
def act(ticket_id: str, body: Act, here: Here, user: Associate) -> dict[str, Any]:
    return here.desk.act(ticket_id, user, body.action, body.record_id, body.details, body.note)


@sockets.websocket("/desk")
async def desk_socket(socket: WebSocket, here: Here, user: Associate, at_desk: bool = True) -> None:
    async with Line(socket).open() as line:
        await Headset(here.board, line, user, at_desk).run()


# ---- supervising -----------------------------------------------------------------------------------------------------

class Settings(Body):
    ai_calls: bool | None = None
    ai_actions: bool | None = None
    modes: dict[str, str] | None = None
    limits: dict[str, int | float] | None = None  # callers hear them, and "7.0 days" isn't what people say


@api.get("/supervisor")
def supervisor_setup(here: Here, every: Everywhere, user: Supervisor) -> dict[str, Any]:
    meta = here.engine.pack.meta
    return {"user": _person(user), "company": meta["company"], "assistant": meta["assistant"],
            "actions": {name: {"label": spec["label"], "always_assist": spec.get("mode") == ASSIST}
                        for name, spec in meta["actions"].items()},
            "limits": {name: {k: spec.get(k) for k in ("label", "max", "unit")}
                       for name, spec in meta.get("limits", {}).items()},
            "reasons": _labels(here.engine.pack.reasons),
            "resolutions": RESOLUTIONS, "keeps_transcripts": here.config.transcript_days > 0,
            "demo": here.config.demo, "max_live_calls": here.config.max_live_calls, "shares_lines": len(every) > 1,
            "forwards_calls": here.forwarding is not None}


@api.get("/supervisor/live")
async def live_calls(here: Here, user: Supervisor) -> dict[str, Any]:
    return {"calls": here.board.live(), "lines_taken": here.board.lines.taken,
            "associates": sum(open > 0 for open in here.board.associates.values())}


@api.get("/supervisor/overview")
def overview(here: Here, user: Supervisor, hours: Hours = 24) -> dict[str, Any]:
    return here.desk.overview(hours)


@api.get("/supervisor/calls")
def calls(here: Here, user: Supervisor, hours: Hours = 24) -> list[dict[str, Any]]:
    return here.desk.recent_calls(hours)


@api.get("/supervisor/calls/{call_id}")
def call_detail(call_id: str, here: Here, user: Supervisor) -> dict[str, Any]:
    return here.desk.call_detail(call_id)


@api.post("/supervisor/calls/{call_id}/take-over")
def take_over(call_id: str, here: Here, every: Everywhere, user: Supervisor) -> dict[str, Any]:
    _only_call(here, every, user, call_id)
    return here.desk.take_over(call_id, user)


class Check(Body):
    completed: bool | None = None
    sentiment: int | None = Field(None, ge=1, le=5)
    note: str = Field("", max_length=1000)


@api.post("/supervisor/calls/{call_id}/check")
def check_scores(call_id: str, body: Check, here: Here, user: Supervisor) -> dict[str, Any]:
    detail = here.desk.check(call_id, user, **body.model_dump())
    here.report.forget()
    return detail


@api.get("/supervisor/calls/{call_id}/test-call")
def draft_test_call(call_id: str, here: Here, user: Supervisor) -> dict[str, Any]:
    return here.desk.test_call(call_id)


class Run(Body):
    """What the test calls showed, in numbers. What was said in them stays with whoever played them."""

    model_config = ConfigDict(allow_inf_nan=False)
    tier: Name | None = None
    full: bool
    calls: int = Field(ge=1, le=10_000)
    passed: int = Field(ge=0, le=10_000)
    failed: list[Name] = Field([], max_length=200)
    metrics: dict[Name, float | None] = Field(max_length=20)
    missed: dict[Name, float] = Field({}, max_length=20)  # each metric that wasn't good enough, with its threshold


@api.post("/supervisor/test-runs", status_code=204)
def keep_test_run(body: Run, here: Here, user: Supervisor) -> None:
    """evals/run_evals.py sends this after a live run, for the admin page."""
    here.engine.calls.note_change("tests", user.actor, "tested", **body.model_dump())
    here.report.forget()


@api.patch("/supervisor/settings")
def change_settings(body: Settings, here: Here, user: Supervisor) -> dict[str, Any]:
    return here.desk.change_settings(user, body.model_dump(exclude_none=True))


@api.post("/supervisor/reset", status_code=204)
def reset(here: Here, user: SupervisorOrAdmin) -> None:
    """Put the sample data back between demos."""
    if not here.config.demo:
        raise HTTPException(404, "There's no sample data to put back.")
    here.engine.reset_demo(user.acting_as(SUPERVISOR if user.is_supervisor else ADMIN))


# ---- every call, in numbers ------------------------------------------------------------------------------------------

@api.get("/admin")
def admin_setup(here: Here, user: SupervisorOrAdmin) -> dict[str, Any]:
    pack = here.engine.pack
    return {"user": _person(user), "company": pack.meta["company"], "assistant": pack.meta["assistant"],
            "time_zone": pack.meta["timeZone"], "actions": _labels(pack.actions), "reasons": _labels(pack.reasons),
            "resolutions": RESOLUTIONS, **here.report.offers()}


@api.get("/admin/report")
def report(here: Here, user: SupervisorOrAdmin, days: int, samples: bool = False,
           fresh: bool = False) -> dict[str, Any]:
    return here.report.numbers(days, samples, fresh=fresh)


class CallList(Body):
    days: int
    samples: bool = False
    show: str = Field("", max_length=60)
    sentiment: str = Field("", max_length=60)
    channel: str = Field("", max_length=60)
    search: str = Field("", max_length=60)
    sort: str = Field("", max_length=60)
    page: int = Field(0, ge=0)


@api.post("/admin/calls")
def every_call(body: CallList, here: Here, user: SupervisorOrAdmin) -> dict[str, Any]:
    """This only reads. But people search for account numbers, and logs keep the address of a request."""
    return here.report.calls(**body.model_dump())


@api.get("/admin/traces/{trace_id}")
def trace(trace_id: str, here: Here, user: SupervisorOrAdmin) -> dict[str, Any]:
    return here.report.trace(trace_id)


@api.get("/admin/phone")
def phone_line(here: Here, user: SupervisorOrAdmin) -> dict[str, Any]:
    """The address for Twilio, without the password in it, and whose phones ring."""
    admin = ADMIN in user.roles
    return {"path": here.phone_path, "address": here.phone_address.current(), "may_change": admin,
            "numbers": here.forwarding.listed(with_numbers=admin) if here.forwarding else None,
            "queues": _labels(here.engine.pack.queues)}


@api.post("/admin/phone", status_code=201)
def create_phone_address(body: NewAddress, here: Here, user: Admin, afterwards: BackgroundTasks) -> dict[str, str]:
    """Nobody gets to see this password again."""
    password = here.phone_address.create(user, body.instead_of)
    afterwards.add_task(here.phone_calls.prepare)
    return {"path": here.phone_path, "name": NAME, "password": password}


@api.post("/admin/phone/delete", status_code=204)
def remove_phone_address(here: Here, user: Admin) -> None:
    here.phone_address.remove(user)


def _forwarding(connection: HTTPConnection) -> Forwarding:
    if found := center(connection).forwarding:
        return found
    raise HTTPException(404, "This app can't call phone numbers yet. It needs an API key from Twilio.")


TheForwarding = Annotated[Forwarding, Depends(_forwarding)]


class Number(Body):
    name: Name
    number: str = Field(max_length=40)
    queues: list[Name] = Field([], max_length=50)  # all of them if it's empty


class ChangedNumber(Number):
    at: str = Field(max_length=40)  # when it was last changed, as far as the page knows


class Switch(Body):
    on: bool


@api.post("/admin/phone/numbers", status_code=204)
def add_number(body: Number, user: Admin, forwarding: TheForwarding) -> None:
    forwarding.numbers.add(user, **body.model_dump())


@api.post("/admin/phone/numbers/{entry_id}", status_code=204)
def change_number(entry_id: str, body: ChangedNumber, user: Admin, forwarding: TheForwarding) -> None:
    forwarding.numbers.change(user, entry_id, **body.model_dump())


@api.post("/admin/phone/numbers/{entry_id}/delete", status_code=204)
def remove_number(entry_id: str, user: Admin, forwarding: TheForwarding) -> None:
    forwarding.numbers.remove(user, entry_id)


@api.post("/admin/phone/numbers/{entry_id}/up", status_code=204)
def move_number_up(entry_id: str, user: Admin, forwarding: TheForwarding) -> None:
    forwarding.numbers.move_up(user, entry_id)


@api.post("/admin/phone/numbers/{entry_id}/switch", status_code=204)
def switch_number(entry_id: str, body: Switch, user: SupervisorOrAdmin, forwarding: TheForwarding) -> None:
    forwarding.numbers.switch(user, entry_id, body.on)


@api.post("/admin/phone/numbers/{entry_id}/test")
async def test_number(entry_id: str, user: Admin, forwarding: TheForwarding) -> dict[str, Any]:
    """Calls it now. The answer comes when that's over, so within a minute."""
    return await forwarding.test(entry_id)


@api.get("/assistant")
def what_it_can_do(here: Here, user: SupervisorOrAdmin) -> dict[str, Any]:
    meta, config = here.engine.pack.meta, here.config
    return {"user": _person(user), "company": meta["company"], "assistant": meta["assistant"],
            "web_calls": config.caller_access, "phone": config.phone, "phone_number": config.phone_number,
            "phone_line": here.phone_address.current(), "rings": here.forwarding.names() if here.forwarding else {},
            **profile(here.engine)}


# ---- customers and their records -------------------------------------------------------------------------------------
# Logs and traces keep the address of a request, so account numbers are always in its body.

def _customers(connection: HTTPConnection) -> Customers:
    if found := center(connection).customers:
        return found
    raise HTTPException(404, "The customers are in your own system, and that's where you change them.")


TheCustomers = Annotated[Customers, Depends(_customers)]
AccountNumber = Annotated[str, Field(max_length=60)]
Code = Annotated[str | None, Field(max_length=20)]


class Search(Body):
    search: str = Field("", max_length=100)


class Which(Body):
    number: AccountNumber


class NewCustomer(Body):
    customer: dict[str, Any]
    records: list[dict[str, Any]] = []
    code: Code = None


class ChangedCustomer(Body):
    version: str = Field(max_length=100)
    customer: dict[str, Any]


class NewCode(Which):
    code: Code = None


class NewRecord(Which):
    record: dict[str, Any]


class ChangedRecord(NewRecord):
    version: str = Field(max_length=100)


class WhichRecord(Which):
    version: str = Field(max_length=100)
    record_id: str = Field(max_length=60)


@api.get("/customers")
def customers_setup(here: Here, user: Admin) -> dict[str, Any]:
    meta = here.engine.pack.meta
    return {"user": _person(user), "company": meta["company"], "assistant": meta["assistant"],
            "time_zone": meta["timeZone"], "demo": here.config.demo,
            "account": {"label": meta["account"]["label"], "person": meta["account"].get("person", "customer")},
            "forms": here.customers.forms() if here.customers else None}


@api.get("/customers/changes")
def customer_changes(customers: TheCustomers, user: Admin) -> list[dict[str, Any]]:
    return customers.changes()


@api.post("/customers/search")
def find_customers(body: Search, customers: TheCustomers, user: Admin) -> dict[str, Any]:
    return customers.search(body.search)


@api.post("/customers/open")
def open_customer(body: Which, customers: TheCustomers, user: Admin) -> dict[str, Any]:
    return customers.open(body.number)


@api.post("/customers", status_code=201)
def add_customer(body: NewCustomer, customers: TheCustomers, user: Admin) -> dict[str, Any]:
    return customers.create(user, body.customer, body.records, body.code)


@api.put("/customers")
def change_customer(body: ChangedCustomer, customers: TheCustomers, user: Admin) -> dict[str, Any]:
    return customers.change(user, body.version, body.customer)


@api.post("/customers/code")
def give_code(body: NewCode, customers: TheCustomers, user: Admin) -> dict[str, Any]:
    return customers.give_code(user, body.number, body.code)


@api.post("/customers/delete", status_code=204)
def delete_customer(body: Which, customers: TheCustomers, user: Admin) -> None:
    customers.delete(user, body.number)


@api.post("/customers/records", status_code=201)
def add_record(body: NewRecord, customers: TheCustomers, user: Admin) -> dict[str, Any]:
    return customers.add_record(user, body.number, body.record)


@api.put("/customers/records")
def change_record(body: ChangedRecord, customers: TheCustomers, user: Admin) -> dict[str, Any]:
    return customers.change_record(user, body.number, body.version, body.record)


@api.post("/customers/records/delete")
def delete_record(body: WhichRecord, customers: TheCustomers, user: Admin) -> dict[str, Any]:
    return customers.delete_record(user, body.number, body.version, body.record_id)
