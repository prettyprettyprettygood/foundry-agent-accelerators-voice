"""Who gets in: people, their roles, other websites, and the voice agent."""

from __future__ import annotations

import asyncio
import base64
import http.client
import json
import time
from contextlib import nullcontext

import pytest
from conftest import ALLAN, KIM, SAM
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from running import running, signed_in_as
from stand_in import PROJECT, TENANT, gate, token
from starlette.websockets import WebSocketDisconnect

import routes
from app import create_app
from config import AUTHENTICATED, CONTAINER_APPS, OFF, PUBLIC, Config
from core.auth import NotAllowed, signed_in
from core.pack import load
from core.people import User
from core.records import Records
from core.store import MemoryStore
from guards import MAX_BODY, PHONE, refusal

HERE = "https://voice.example"
PAT = User("pat", "Pat Doe", frozenset())  # signed in, but not on the team
OURS = {"host": "voice.example", "origin": HERE, "x-voice-page": "1", "content-length": "2"}


@pytest.fixture
def site():
    """A deployed app: people sign in at the ingress."""
    def build(**settings) -> TestClient:
        return TestClient(create_app(Config(**{"sign_in": CONTAINER_APPS, **settings})), base_url=HERE,
                          raise_server_exceptions=False, follow_redirects=False)
    return build


# ---- people ----------------------------------------------------------------------------------------------------------

def test_the_sign_in_header_gives_a_person_and_their_roles():
    user = signed_in(signed_in_as(SAM))
    assert (user.id, user.name, user.is_supervisor) == ("sam", "Sam Centrell", True)


@pytest.mark.parametrize("principal", [b"", b"[]", b'{"claims": []}', b'{"claims": [{"typ": "name", "val": "X"}]}'])
def test_a_header_without_a_person_is_nobody(principal):
    assert signed_in({"x-ms-client-principal": base64.b64encode(principal).decode()}) is None
    assert signed_in({"x-ms-client-principal": "%%%"}) is None and signed_in({}) is None


def _endpoints():
    for router in (routes.pages, routes.api, routes.sockets, routes.shared, routes.twilio):
        for route in router.routes:
            for method in getattr(route, "methods", None) or ("WEBSOCKET",):
                yield method, (f"{PHONE}/retail-orders" if router is routes.twilio else "") + route.path


WHO = {"POST /api/admin/phone": {ALLAN}, "POST /api/admin/phone/delete": {ALLAN},
       "POST /api/admin/phone/numbers/{entry_id}/switch": {SAM, ALLAN}, "/api/admin/phone/numbers": {ALLAN},
       "/api/supervisor/reset": {SAM, ALLAN}, "/api/supervisor": {SAM}, "/api/admin": {SAM, ALLAN},
       "/api/assistant": {SAM, ALLAN}, "/api/customers": {ALLAN}, "/api/desk": {KIM, SAM},
       "/ws/desk": {KIM, SAM}}  # the first that fits counts
STAFF = [(method, path) for method, path in _endpoints() if path.startswith(tuple(WHO))]
OPEN = {("GET", path) for path in ("/", "/desk", "/supervisor", "/admin", "/customers", "/assistant", "/staff",
                                   "/start", "/healthz", "/readyz", "/api/config", "/api/companies", "/api/staff")}
CALLS = {("WEBSOCKET", "/ws/call"), ("WEBSOCKET", "/ws/call/again")}
TWILIO = {("POST", "/phone/retail-orders"), ("POST", "/phone/retail-orders/next/{token}"),
          ("WEBSOCKET", "/phone/retail-orders/sound/{key}"),  # test_twilio.py
          ("POST", "/phone/retail-orders/associate/{key}/status"),
          ("WEBSOCKET", "/phone/retail-orders/associate/{key}")}  # test_dialer.py


def test_every_route_is_either_known_to_be_open_or_checked_below():
    assert set(_endpoints()) - set(STAFF) == OPEN | CALLS | TWILIO


@pytest.mark.parametrize(("method", "path"), STAFF)
def test_staff_routes_need_a_role(site, method, path):
    allowed = next(people for start, people in WHO.items() if path.startswith(start) or f"{method} {path}" == start)
    with site() as client:
        path = path.replace("{ticket_id}", "T-00000").replace("{call_id}", "none").replace("{trace_id}", "0" * 32)
        for user in (None, PAT, KIM, SAM, ALLAN):
            headers = {**OURS, **signed_in_as(user)}
            headers.pop("content-length")
            if method == "WEBSOCKET":
                with (nullcontext() if user in allowed else pytest.raises(WebSocketDisconnect),
                      client.websocket_connect(path, headers=headers)):
                    pass
            else:
                body = {} if method == "GET" else {"json": {}}
                status = client.request(method, path, headers=headers, **body).status_code
                assert status not in (401, 403, 500) if user in allowed else status == (403 if user else 401), user


async def test_paths_that_need_no_sign_in_lead_nowhere_else():
    """The ingress lets /mcp and the health checks through as they come, made-up sign-in headers included."""
    def ask(path: str) -> int:  # as written: other clients tidy up a path before they send it
        connection = http.client.HTTPConnection("127.0.0.1", center.port, timeout=10)
        connection.request("GET", path, headers=signed_in_as(SAM))
        return connection.getresponse().status

    async with running() as center:
        assert await asyncio.to_thread(ask, "/api/desk") == 200
        for start in ("/mcp", "/phone", "/phone/retail-orders", "/healthz", "/readyz"):
            for rest in ("/../api/desk", "/%2e%2e/api/desk", "%2f..%2fapi%2fdesk", "/..%5capi/desk", "//api/desk",
                         "/api/desk", "/..;/api/desk"):
                assert await asyncio.to_thread(ask, start + rest) in (401, 404, 405), start + rest


def test_pages_send_people_to_sign_in_or_tell_them_they_lack_a_role(site):
    with site() as client:
        for path, allowed in {"/desk": {KIM, SAM}, "/supervisor": {SAM}, "/admin": {SAM, ALLAN},
                              "/customers": {ALLAN}, "/assistant": {SAM, ALLAN}}.items():
            assert client.get(path).headers["location"] == f"/.auth/login/aad?post_login_redirect_uri={path}"
            for user in (PAT, KIM, SAM, ALLAN):
                answer = client.get(path, headers=signed_in_as(user))
                assert answer.status_code == (200 if user in allowed else 403), (path, user)
                assert ("You don't have access" in answer.text) == (user not in allowed)


@pytest.mark.parametrize("scenarios", [["retail-orders"], ["retail-orders", "card-services"]])
@pytest.mark.parametrize(("access", "leads_to", "answer"), [
    (AUTHENTICATED, "/.auth/login/aad?post_login_redirect_uri=/", 401), (PUBLIC, None, 200), (OFF, "/staff", 403)])
def test_only_the_callers_entrance_can_be_open_to_everybody(access, leads_to, answer, scenarios):
    app = create_app(Config(sign_in=CONTAINER_APPS, caller_access=access), packs=[load(name) for name in scenarios])
    with TestClient(app, base_url=HERE, follow_redirects=False) as client:
        assert client.get("/").headers.get("location") == leads_to
        assert client.get("/api/companies").status_code == answer
        assert client.get("/staff").headers["location"] == "/.auth/login/aad?post_login_redirect_uri=/staff"
        assert client.get("/api/staff").status_code == 401
        assert client.get("/staff", headers=signed_in_as(PAT)).status_code == 200
        assert client.get("/start?as=alex").headers["location"] == "/staff?as=alex"  # where it used to be


@pytest.mark.parametrize(("access", "signed_in_user", "status"), [
    (AUTHENTICATED, None, 401), (AUTHENTICATED, KIM, 200), (PUBLIC, None, 200), (OFF, KIM, 403)])
def test_who_may_call_from_the_browser(site, access, signed_in_user, status):
    with site(caller_access=access) as client:
        assert client.get("/api/config", headers=signed_in_as(signed_in_user)).status_code == status
        for _, path in CALLS:
            with (nullcontext() if status == 200 else pytest.raises(WebSocketDisconnect),
                  client.websocket_connect(path, headers={**OURS, **signed_in_as(signed_in_user)})):
                pass


def test_sample_data_and_codes_are_only_there_in_demo_mode(site):
    with site(caller_access=PUBLIC, demo=False) as client:
        config = client.get("/api/config").json()
        assert config["demo"] is None and "482915" not in json.dumps(config)
        assert client.post("/api/supervisor/reset", json={}, headers={**signed_in_as(SAM), "origin": HERE,
                                                                      "x-voice-page": "1"}).status_code == 404


def test_turning_demo_mode_off_takes_away_the_customers_whose_codes_are_public(monkeypatch):
    monkeypatch.setenv("SCENARIO", "retail-orders")
    store = MemoryStore()
    records = Records(store, "retail-orders")
    records.add({"id": "AW-20981", "name": "Somebody real"}, "111111")
    with TestClient(create_app(Config(sign_in=CONTAINER_APPS), store=store)):
        assert records.check_code("AW-10427", "482915") and records.all("AW-10427")
    with TestClient(create_app(Config(sign_in=CONTAINER_APPS, demo=False), store=store)):
        assert records.check_code("AW-10427", "482915") is None and records.all("AW-10427") == ()
        assert records.check_code("AW-20981", "111111")["name"] == "Somebody real"


def test_the_demo_does_not_offer_a_real_customer_who_has_the_number_of_a_sample(monkeypatch):
    monkeypatch.setenv("SCENARIO", "retail-orders")
    store = MemoryStore()
    Records(store, "retail-orders").add({"id": "AW-20981", "name": "Somebody real"}, "111111")
    config = Config(sign_in=CONTAINER_APPS, caller_access=PUBLIC)
    with TestClient(create_app(config, store=store), base_url=HERE) as client:
        answer = client.get("/api/config")
        assert [caller["id"] for caller in answer.json()["demo"]["callers"]] == ["AW-10427", "AW-31556"]
        assert "Somebody real" not in answer.text


def test_errors_are_sentences_and_never_details(site, monkeypatch):
    with site() as client:
        headers = {**signed_in_as(KIM), "origin": HERE, "x-voice-page": "1"}
        missing = client.get("/api/desk/tickets/T-00000", headers=headers)
        assert missing.status_code == 404 and missing.json()["detail"].endswith(".")
        wrong = client.post("/api/desk/tickets/T-00000/resolve", headers=headers, json={"resolution": "x", "extra": 1})
        assert wrong.status_code == 422 and wrong.json()["detail"].startswith("extra: ")
        monkeypatch.setattr(client.app.state.centers[""].desk, "queue", lambda: 1 / 0)
        broken = client.get("/api/desk/queue", headers=headers)
        assert broken.status_code == 500 and "Error id" in broken.json()["detail"]
        assert "division" not in broken.text and "content-security-policy" in broken.headers


def test_a_test_run_with_a_number_that_is_none_is_refused(site):
    """JSON has no word for it. If we kept it, the admin page would break for everybody."""
    run = '{"full": true, "calls": 1, "passed": 1, "metrics": {"task_success": NaN}}'
    with site() as client:
        headers = {**signed_in_as(SAM), "origin": HERE, "x-voice-page": "1", "content-type": "application/json"}
        answer = client.post("/api/supervisor/test-runs", content=run, headers=headers)
        assert answer.status_code == 422 and answer.json()["detail"].startswith("metrics.task_success: ")
        assert client.get("/api/admin/report?days=1", headers=headers).json()["runs"] == []


# ---- other websites --------------------------------------------------------------------------------------------------

LOCAL = {**OURS, "host": "localhost:8000", "origin": "http://localhost:8000"}


@pytest.mark.parametrize(("kind", "method", "path", "changes", "local", "status"), [
    ("http", "GET", "/", {"origin": None, "x-voice-page": None}, False, None),
    ("http", "POST", "/api/desk/x", {}, False, None),
    ("http", "POST", "/api/desk/x", {"origin": "https://evil.example"}, False, 403),
    ("http", "POST", "/api/desk/x", {"origin": "null"}, False, 403),
    ("http", "POST", "/api/desk/x", {"x-voice-page": None}, False, 403),
    ("http", "POST", "/api/desk/x", {"sec-fetch-site": "cross-site"}, False, 403),
    ("http", "POST", "/api/desk/x", {"content-length": None}, False, 411),
    ("http", "POST", "/api/desk/x", {"content-length": str(MAX_BODY + 1)}, False, 413),
    ("http", "POST", "/mcp", {"origin": None, "x-voice-page": None}, False, None),
    ("http", "POST", "/mcp", {"origin": "https://evil.example"}, False, 403),
    ("http", "POST", "/phone/retail-orders", {"origin": None, "x-voice-page": None}, False, None),
    ("http", "POST", "/phone/insurance-claims", {"origin": "https://evil.example"}, False, 403),
    ("http", "POST", "/phone/shop", {"origin": None, "content-length": str(MAX_BODY + 1)}, False, 413),
    ("http", "POST", "/phones", {"origin": None, "x-voice-page": None}, False, 403),
    ("websocket", "", "/phone/shop/sound/key", {"origin": None}, False, None),
    ("websocket", "", "/phone/shop/sound/key", {"origin": "https://evil.example"}, False, 403),
    ("websocket", "", "/ws/call", {}, False, None),
    ("websocket", "", "/ws/call", {"origin": None}, False, 403),
    ("websocket", "", "/ws/call", {"origin": "https://evil.example"}, False, 403),
    ("http", "GET", "/", {}, True, 403),  # a domain name that points at this machine
    ("http", "GET", "/", LOCAL, True, None),
    ("http", "GET", "/", {**LOCAL, "host": "[::1]:8000"}, True, None),
    ("http", "GET", "/", {"host": None}, True, 403),
])
def test_requests_must_come_from_our_own_pages(kind, method, path, changes, local, status):
    headers = {k: v for k, v in {**OURS, **changes}.items() if v is not None}
    refused = refusal(kind, method, path, headers, local=local)
    assert (refused[0] if refused else None) == status


@pytest.mark.parametrize("host", ["localhost:8000", "fluffy-robot-8000.app.github.dev"])
@pytest.mark.parametrize(("origin", "status"), [
    ("https://fluffy-robot-8000.app.github.dev", 204), ("https://other-robot-8000.app.github.dev", 403),
    ("https://evil.example", 403),
])
def test_the_pages_work_in_a_codespace(host, origin, status):
    """GitHub says which name the browser uses, but not whether its port forwarding puts localhost in the headers."""
    place = {"CODESPACE_NAME": "fluffy-robot", "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN": "app.github.dev"}
    with TestClient(create_app(Config.from_env(place)), headers={"host": host}) as client:
        assert client.get("/").status_code == 200
        assert client.get("/", headers={"host": "other-robot-8000.app.github.dev"}).status_code == 403
        asked = client.post("/api/supervisor/reset", json={}, headers={"origin": origin, "x-voice-page": "1"})
        assert asked.status_code == status
        with (nullcontext() if status == 204 else pytest.raises(WebSocketDisconnect),
              client.websocket_connect("/ws/call", headers={"origin": origin})):
            pass


# ---- the voice agent -------------------------------------------------------------------------------------------------

def test_the_projects_token_is_accepted_in_both_versions():
    assert gate().check(f"Bearer {token()}") == PROJECT
    first_version = token(iss=f"https://sts.windows.net/{TENANT}/", aud="api://app-1")
    assert gate().check(f"Bearer {first_version}") == PROJECT


@pytest.mark.parametrize(("bearer", "status"), [
    (None, 401), ("", 401), ("nonsense", 401),
    (token(key=rsa.generate_private_key(public_exponent=65537, key_size=2048)), 401),
    (token(aud="another-app"), 401),
    (token(iss="https://login.microsoftonline.com/another-tenant/v2.0"), 401),
    (token(exp=int(time.time()) - 600), 401),
    (token(oid=None), 401),
    (token(oid="someone-else"), 403),
    (token(tid="another-tenant"), 403),
])
def test_other_tokens_are_not(bearer, status):
    with pytest.raises(NotAllowed) as refused:
        gate().check(f"Bearer {bearer}" if bearer is not None else None)
    assert refused.value.status == status
